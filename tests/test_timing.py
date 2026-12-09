"""Tempos de cálculo e estimativa por nível de teoria (E09-S01: AC-09-3, AC-09-4, AC-09-5; D5).

Valores esperados lidos à mão das saídas reais em ``tests/fixtures`` e de séries sintéticas com lei conhecida.
"""

from __future__ import annotations

import math

import pytest

from .conftest import FIXTURES

TDDFT = FIXTURES / "tddft" / "dftopt_PTQ10_1_tddft.out"
XTB = FIXTURES / "xtb" / "PTQ10_4.out"


# ---------------------------------------------------------------- leitura de uma saída


def test_u1_failed_or_unknown_outputs_give_no_sample(tmp_path):
    from polycalc.parsers.timing import extract_timing

    failed = extract_timing(FIXTURES / "tddft" / "xtbopt_PTQ10_1_tddft_failed.out")
    assert failed is None or failed["normal_termination"] is False
    other = tmp_path / "nota.out"
    other.write_text("isto não é saída de programa nenhum\n")
    assert extract_timing(other) is None


@pytest.mark.parametrize(("line", "method", "basis", "task"), [
    ("! CAM-B3LYP def2-TZVP RIJCOSX TightSCF", "CAM-B3LYP", "def2-TZVP", "sp"),
    ("! wB97M-V def2-TZVP RIJCOSX TightSCF DefGrid3 KeepDens Hirshfeld OPT", "wB97M-V", "def2-TZVP", "opt"),
    ("! B97-3c TightOPT", "B97-3c", None, "opt"),
    ("! B3LYP D3BJ def2-SVP def2/J RIJCOSX", "B3LYP", "def2-SVP", "sp"),
    ("! r2SCAN-3c Opt Freq", "r2SCAN-3c", None, "opt"),
    ("! PBE0 cc-pVDZ", "PBE0", "cc-pVDZ", "sp"),
])
def test_u2_method_basis_task_from_keywords(line, method, basis, task):
    from polycalc.parsers.timing import classify_keywords

    assert classify_keywords([line], has_tddft_block=False) == (method, basis, task)


def test_u2_tddft_block_makes_the_task_tddft():
    from polycalc.parsers.timing import classify_keywords

    assert classify_keywords(["! CAM-B3LYP def2-TZVP"], has_tddft_block=True)[2] == "tddft"


def test_xtb_walltime_is_read_and_forged_text_neither_hangs_nor_crashes(tmp_path):
    """Censor, #77 r1: o tempo do xtb na importação tem a mesma leitura linear do portão (saídas sintéticas)."""
    import time

    from polycalc.parsers.timing import extract_timing

    def timing(body: str) -> dict:
        out = tmp_path / "x.out"
        out.write_text("      xtb version 0.0.0 (ficticio)\n" + body, encoding="utf-8")
        result = extract_timing(out)
        assert result is not None
        return result

    wall = " total:\n * wall-time:     0 d,  1 h,  2 min,  3.400 sec\n"
    assert timing(wall)["walltime_s"] == pytest.approx(3723.4)
    assert timing(wall.replace("\n", "\r\n\n", 1))["walltime_s"] == pytest.approx(3723.4)
    for bad in ("9" * 5000 + " d", "0 d,  0 h,  0 min,  1.2.3 sec"):
        assert timing(" total:\n * wall-time: " + bad + ",  0 h,  0 min,  1 sec\n")["walltime_s"] is None
    start = time.perf_counter()
    assert timing("\n" * 200_000)["walltime_s"] is None
    assert timing(" total:" + "\n" * 200_000 + "x")["walltime_s"] is None
    assert time.perf_counter() - start < 1.0


# ---------------------------------------------------------------- ajuste e estimativa


def samples(law, sizes, **key):
    base = dict(program="ORCA", method="CAM-B3LYP", basis="def2-TZVP", task="sp", nprocs=16)
    base.update(key)
    return [dict(base, n_atoms=n, walltime_s=law(n), source="teste", source_ref=f"s{i}-{n}-{key}") for i, n in enumerate(sizes)]


def test_u3_fit_recovers_a_known_power_law():
    from polycalc.services import timing

    fit = timing.fit_group(samples(lambda n: 2.0 * n ** 2.5, [20, 40, 80, 160]))
    assert fit["exponent"] == pytest.approx(2.5, abs=1e-9)
    assert math.exp(fit["log_prefactor"]) == pytest.approx(2.0, rel=1e-9)
    assert fit["n_samples"] == 4 and fit["r2"] == pytest.approx(1.0)
    est = timing.estimate_from_fit(fit, 100)
    assert est["seconds"] == pytest.approx(2.0 * 100 ** 2.5, rel=1e-9)
    assert est["low"] == pytest.approx(est["seconds"]) and est["high"] == pytest.approx(est["seconds"])


def test_u3_band_is_one_residual_standard_deviation():
    from polycalc.services import timing

    data = samples(lambda n: n ** 2.0, [10, 20, 40, 80])
    for row, factor in zip(data, (1.2, 0.8, 1.25, 0.85)):
        row["walltime_s"] *= factor
    fit = timing.fit_group(data)
    est = timing.estimate_from_fit(fit, 50)
    assert est["low"] < est["seconds"] < est["high"]
    assert est["high"] / est["seconds"] == pytest.approx(math.exp(fit["residual_std"]))


@pytest.mark.parametrize("sizes", [[50], [50, 50], [50, 50, 50], [30, 60]])
def test_u4_too_few_samples_or_sizes_means_no_fit(sizes):
    from polycalc.services import timing

    assert timing.fit_group(samples(lambda n: n ** 2, sizes)) is None


# ---------------------------------------------------------------- banco, varredura e API


@pytest.fixture()
def db(settings):
    from polycalc.db import Database
    from polycalc.db.migrate import ensure_schema

    database = Database(settings.db_url)
    ensure_schema(settings, database.engine)
    return database


def test_i2_benchmark_csv_with_decimal_comma(db, tmp_path):
    from polycalc.services import timing

    csv = tmp_path / "bench.csv"
    csv.write_text(
        "Molecule,Functional,Basis,N_Atoms,N_Basis_Functions,Wall_Time_s,ORCA_Version,N_Cores,Calculation_Status,Geometry_File\n"
        'D18,camb3lyp,def2-TZVP,73.0,1817.0,621.0,6.1.1,16.0,Success,dftopt_D18_1_camb3lyp.xyz\n'
        'D18,camb3lyp,def2-TZVP,146.0,3600.0,"4000,5",6.1.1,16.0,Success,dftopt_D18_2_camb3lyp.xyz\n'
        'D18,camb3lyp,def2-TZVP,219.0,5400.0,,6.1.1,16.0,Failed,dftopt_D18_3_camb3lyp.xyz\n', encoding="utf-8")
    with db.session() as s:
        report = timing.import_benchmark_csv(s, csv)
        rows = timing.list_samples(s)
    assert report["added"] == 2 and report["skipped_failed"] == 1
    assert sorted(r["walltime_s"] for r in rows) == [621.0, 4000.5]
    assert {r["method"] for r in rows} == {"camb3lyp"} and {r["nprocs"] for r in rows} == {16}


def test_i3_summary_and_estimate_or_no_data(db):
    from polycalc.services import timing

    with db.session() as s:
        timing.add_samples(s, samples(lambda n: 3.0 * n ** 2, [25, 50, 100, 200]))
        timing.add_samples(s, samples(lambda n: n, [25], method="TPSS"))
    with db.session() as s:
        groups = {g["method"]: g for g in timing.summary(s)}
        good = timing.estimate(s, program="ORCA", method="CAM-B3LYP", basis="def2-TZVP", task="sp", nprocs=16, n_atoms=150)
        none = timing.estimate(s, program="ORCA", method="TPSS", basis="def2-TZVP", task="sp", nprocs=16, n_atoms=150)
        other_cores = timing.estimate(s, program="ORCA", method="CAM-B3LYP", basis="def2-TZVP", task="sp", nprocs=64, n_atoms=150)
    assert groups["CAM-B3LYP"]["fit"]["exponent"] == pytest.approx(2.0) and groups["TPSS"]["fit"] is None
    assert good["seconds"] == pytest.approx(3.0 * 150 ** 2) and good["n_samples"] == 4
    assert none["seconds"] is None and "sem dados" in none["reason"]
    assert other_cores["seconds"] is None  # nunca extrapola para outro número de núcleos em silêncio


def test_i5_estimate_endpoint_says_no_data(settings):
    from fastapi.testclient import TestClient

    from polycalc.api import create_app

    from .conftest import login

    with TestClient(create_app(settings, hosts={"testserver"})) as client:
        login(client)
        r = client.get("/api/timing/estimate", params={"program": "ORCA", "method": "X", "basis": "Y", "task": "sp",
                                                       "nprocs": 16, "n_atoms": 100})
    assert r.status_code == 200 and r.json()["seconds"] is None and "sem dados" in r.json()["reason"]


def test_u5_fit_without_trend_gives_no_estimate(db):
    """Tempos que não acompanham o tamanho (R² baixo) não viram estimativa: seria um número sem base (AC-09-4)."""
    from polycalc.services import timing

    noisy = samples(lambda n: 100.0, [20, 40, 80, 160])
    for row, factor in zip(noisy, (1.0, 9.0, 0.2, 3.0)):
        row["walltime_s"] *= factor
    fit = timing.fit_group(noisy)
    assert fit["r2"] < timing.MIN_R2 and fit["usable"] is False
    with db.session() as s:
        timing.add_samples(s, noisy)
    with db.session() as s:
        out = timing.estimate(s, program="ORCA", method="CAM-B3LYP", basis="def2-TZVP", task="sp", nprocs=16, n_atoms=100)
    assert out["seconds"] is None and "R²" in out["reason"]
    good = timing.fit_group(samples(lambda n: n ** 2.0, [10, 20, 40]))
    assert good["usable"] is True
