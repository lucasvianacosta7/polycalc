"""Liberação à mão de uma geometria reprovada no portão de frequências (pedido do Nexus sobre o #66).

Um protocolo pode manter de propósito uma geometria com imaginária pequena depois de uma tentativa de reotimização.
A liberação é por oligômero e etapa, só com motivo escrito, e vale só para os modos que o portão reprovou; não há
liberação por configuração. O motivo fica no arquivo da etapa, no histórico de reenvios, nos metadados do cálculo,
no manifesto e na exportação. A etapa roda de novo reaproveitando o cálculo já feito.

Moléculas, frequências e motivos são fictícios; nenhum programa de química roda.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from polycalc.db import PipelineRun
from polycalc.pipeline import gates, inputs, service
from polycalc.pipeline.schema import default_config
from polycalc.services.datasets import release_reason
from polycalc.services.errors import ServiceError

from .conftest import requires_bash
from .test_portao_freq import _gate_file, _package, biphenyl_like, orca_text, toluene_like, g98_text, methyl_mode
from . import test_watcher
from .test_watcher import remote_pipeline

world = test_watcher.world  # fixture do cluster falso

REASON = "Protocolo fictício: imaginária pequena mantida depois de uma tentativa de reotimização."


def _release_file(folder: Path, values: str, reason: str = REASON) -> None:
    (folder / gates.RELEASE_FILE).write_text(f"at=2026-01-01T00:00:00+00:00\nimaginary_cm={values}\nreason={reason}\n")


def _rerun(root: Path, tmp_path: Path, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    """Roda o run.sh de novo com um xtb que só registra a chamada e falha: reaproveitar não chama o programa."""
    fake = tmp_path / "fake"
    xtb = fake / "xtb"
    xtb.write_text('#!/usr/bin/env bash\necho "$*" >> "$FAKE_DIR/calls"\nexit 1\n')
    xtb.chmod(xtb.stat().st_mode | stat.S_IEXEC)
    for item in ("01_xtb", "02_next"):
        (root / "A_N1" / item / ".polycalc_status").unlink(missing_ok=True)
    return subprocess.run(["bash", str(root / "run.sh")], capture_output=True, text=True, check=True,
                          env={**os.environ, "XTB": str(xtb), "FAKE_DIR": str(fake), **(extra_env or {})})


# --------------------------------------------------------------------------- run.sh


@requires_bash
def test_released_geometry_reuses_the_calculation_and_seeds_the_next_stage(tmp_path):
    # o xtb de mentira não mexe na geometria: sem o limiar, o aviso de "não andou" do hess2 também sairia
    root, _ = _package(tmp_path, [-45.1234, -2.0], [-40.0], tol=None, maxn=None, extra={"displaced_rmsd_min_A": 0})
    stage = root / "A_N1" / "01_xtb"
    assert gates.read_freq_gate(stage)["verdict"] == "reject"
    _release_file(stage, "-45.1234")
    out = _rerun(root, tmp_path)
    assert (stage / ".polycalc_status").read_text().strip() == "completed", out.stdout
    assert (root / "A_N1" / "02_next" / "semeada.xyz").is_file(), "liberada, a geometria semeia a etapa seguinte"
    assert not (tmp_path / "fake" / "calls").exists(), "reaproveita a otimização e a hessiana: o xtb não roda"
    assert "reaproveitando" in out.stdout
    assert gates.read_freq_gate(stage)["verdict"] == "released"
    assert "POLYCALC_FREQ_RELEASED: 1 modo(s)" in (stage / "polycalc_freq.log").read_text()
    gate = gates.gate_xtb(stage, {}, {})
    assert gate["passed"], gate["failures"]
    assert gate["checks"]["freq_release"]["reason"] == REASON
    assert len(gate["warnings"]) == 1 and "liberada à mão" in gate["warnings"][0] and REASON in gate["warnings"][0]
    assert "rotação de metila" in gate["warnings"][0], "o aviso diz o que foi liberado"


@requires_bash
def test_release_for_other_values_does_not_release(tmp_path):
    root, _ = _package(tmp_path, [-45.1234, -2.0], [-40.0], tol=None, maxn=None)
    stage = root / "A_N1" / "01_xtb"
    _release_file(stage, "-12.0")
    out = _rerun(root, tmp_path)
    assert (stage / ".polycalc_status").read_text().strip() == "failed", out.stdout
    assert (root / "A_N1" / "02_next" / ".polycalc_status").read_text().strip() == "skipped"
    assert gates.read_freq_gate(stage)["verdict"] == "reject"
    log = (stage / "polycalc_freq.log").read_text()
    assert "valia para outros valores" in log and "POLYCALC_FREQ_REJECT: 1 modo(s)" in log


@requires_bash
def test_without_release_the_stage_is_computed_again(tmp_path):
    """Controle do teste acima: sem a liberação, o reenvio chama o xtb (que aqui falha)."""
    root, _ = _package(tmp_path, [-45.1234], None, tol=None, maxn=None)
    _rerun(root, tmp_path)
    assert (tmp_path / "fake" / "calls").is_file()
    assert (root / "A_N1" / "01_xtb" / ".polycalc_status").read_text().strip() == "failed"


@requires_bash
def test_release_without_the_hessian_marker_computes_again(tmp_path):
    """Liberação sem o registro da hessiana anterior: não há o que reaproveitar, e o xtb roda."""
    root, _ = _package(tmp_path, [-45.1234], None, tol=None, maxn=None)
    stage = root / "A_N1" / "01_xtb"
    _release_file(stage, "-45.1234")
    (stage / ".polycalc_hessian").unlink()
    _rerun(root, tmp_path)
    assert (tmp_path / "fake" / "calls").is_file()


def _dft_package(tmp_path: Path, release: bool, terminated: bool = True) -> tuple[Path, subprocess.CompletedProcess]:
    syms, xyz = biphenyl_like()
    n3 = 3 * len(syms)
    root = tmp_path / "pkg"
    stage = root / "A_N1" / inputs.STAGE_DIRS["dft"]
    stage.mkdir(parents=True)
    (root / "A_N1" / "01_xtb").mkdir()
    (root / "A_N1" / "01_xtb" / ".polycalc_status").write_text("completed\n")
    (root / "A_N1" / "01_xtb" / "xtbopt.xyz").write_text("1\nx\nH 0 0 0\n")
    freqs = [0.0] * 6 + [-30.0] + [100.0 + i for i in range(n3 - 7)]
    (stage / "dft.out").write_text(orca_text(syms, xyz, freqs, {}) + ("\n****ORCA TERMINATED NORMALLY****\n" if terminated else ""))
    (stage / "dft.xyz").write_text("1\nx\nH 0 0 0\n")
    (stage / "dft.inp").write_text("! B3LYP def2-SVP Opt Freq\n* xyzfile 0 1 geom.xyz\n")
    if release:
        _release_file(stage, "-30.00")
    orca = tmp_path / "orca"
    orca.write_text(f'#!/usr/bin/env bash\necho call >> "{tmp_path}/orca_calls"\nexit 1\n')
    orca.chmod(orca.stat().st_mode | stat.S_IEXEC)
    prm = default_config()["stages"]["dft"]["params"]
    body = inputs.RUN_HEADER.format(uid="PIPE-X", version="0", created="agora")
    body += "stage_dft() {\n" + inputs._indent_stage(inputs.orca_stage_script("dft", prm)) + "\n}\n"
    body += f'run_stage A_N1 {stage.name} "01_xtb" stage_dft\n'
    (root / "run.sh").write_text(body)
    out = subprocess.run(["bash", str(root / "run.sh")], capture_output=True, text=True, check=True,
                         env={**os.environ, "ORCA": str(orca)})
    return stage, out


@requires_bash
def test_released_dft_geometry_does_not_run_orca_again(tmp_path):
    stage, out = _dft_package(tmp_path, release=True)
    assert (stage / ".polycalc_status").read_text().strip() == "completed", out.stdout
    assert not (tmp_path / "orca_calls").exists(), "a otimização e as frequências já feitas valem"
    assert gates.read_freq_gate(stage)["verdict"] == "released"


@requires_bash
def test_dft_without_release_runs_orca(tmp_path):
    stage, _ = _dft_package(tmp_path, release=False)
    assert (tmp_path / "orca_calls").is_file()


@requires_bash
def test_released_dft_without_a_normal_end_runs_orca(tmp_path):
    stage, _ = _dft_package(tmp_path, release=True, terminated=False)
    assert (tmp_path / "orca_calls").is_file(), "saída que não terminou normalmente não é reaproveitada"


# --------------------------------------------------------------------------- leitura do portão


def _xtb_folder(tmp_path: Path) -> Path:
    syms, xyz = toluene_like()
    stage = tmp_path / "01_xtb"
    (stage / "hess").mkdir(parents=True)
    (stage / "xtb.out").write_text("   *** GEOMETRY OPTIMIZATION CONVERGED AFTER 3 ITERATIONS ***\n")
    (stage / "hess" / "g98.out").write_text(g98_text(syms, xyz, [(-45.1234, methyl_mode(len(syms)))]))
    return stage


@pytest.mark.parametrize("reason, values", [("", "-45.1234"), (REASON, "-12.0"), (None, None)])
def test_release_without_reason_or_for_other_values_is_a_failure(tmp_path, reason, values):
    stage = _xtb_folder(tmp_path)
    _gate_file(stage, "released", "hess/g98.out")
    if reason is not None:
        _release_file(stage, values, reason)
    checks: dict = {}
    failures: list[str] = []
    warnings: list[str] = []
    gates.freq_gate(stage, checks, failures, warnings)
    assert failures and "sem ela, a geometria fica reprovada" in failures[0]
    assert not warnings and "freq_release" not in checks


def test_manifest_and_export_carry_the_reason(tmp_path):
    import csv
    import json

    stage = _xtb_folder(tmp_path)
    _gate_file(stage, "released", "hess/g98.out")
    _release_file(stage, "-45.1234")
    gate = gates.gate_xtb(stage, {}, {})
    (stage / "gate_C.json").write_text(json.dumps(gate))
    cfg = default_config()
    root = tmp_path
    (root / "A_N1").mkdir()
    stage.rename(root / "A_N1" / "01_xtb")
    path = service.write_calc_manifest(root, cfg, {"A_N1": "x"})
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    xtb = next(r for r in rows if r["etapa"] == "xtb")
    assert xtb["liberacao_manual_motivo"] == REASON and xtb["portao_passou"] == "True"
    assert release_reason({"gates": [gate]}) == REASON
    assert release_reason({"gates": [{"checks": {}}]}) is None and release_reason({}) is None


def test_gate_warning_reaches_the_imported_calculation(tmp_path):
    from polycalc.parsers.common import ParseResult

    stage = _xtb_folder(tmp_path)
    _gate_file(stage, "released", "hess/g98.out")
    _release_file(stage, "-45.1234")
    parsed = ParseResult(module="xtb")
    service._apply_gate(parsed, stage, gates.gate_xtb(stage, {}, {}))
    assert not parsed.errors and any("Portão C: Geometria liberada à mão" in w and REASON in w for w in parsed.warnings)
    assert parsed.metadata["gates"][0]["checks"]["freq_release"]["reason"] == REASON


# --------------------------------------------------------------------------- serviço e rota


def _rejected(world, uid, *, downstream: bool = True) -> dict:
    """Pipeline remoto em que o portão reprovou a geometria do xTB; com ``downstream``, o DFT foi pulado."""
    with world["db"].session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        cfg = dict(pipe.config)
        cfg["stages"] = {**cfg["stages"], "dft": {**cfg["stages"]["dft"], "enabled": downstream}}
        pipe.config = cfg
        root, mol = Path(pipe.package_dir), next(iter(pipe.molecule_dirs))
    stage = root / mol / "01_xtb"
    stage.mkdir(parents=True, exist_ok=True)
    (stage / ".polycalc_status").write_text("failed\n")
    _gate_file(stage, "reject", "hess/g98.out", values="-45.1234")
    (stage / "polycalc_freq.log").write_text("POLYCALC_FREQ_REJECT: 1 modo(s) imaginário(s) além de 5 cm-1 (-45.1234)\n")
    if downstream:
        dft = root / mol / inputs.STAGE_DIRS["dft"]
        dft.mkdir(parents=True, exist_ok=True)
        (dft / ".polycalc_status").write_text("skipped\n")
    world["conn"].status = f"completed\n{mol}/01_xtb/.polycalc_status failed\n"
    service.refresh_remote(world["db"], world["settings"], uid)
    return {"root": root, "mol": mol, "stage": stage}


def test_diagnosis_offers_the_release_only_for_a_rejected_geometry(world):
    _, uid = remote_pipeline(world)
    info = _rejected(world, uid)
    diag = world["client"].get(f"/api/pipeline/{uid}/diagnosis").json()
    item = next(d for d in diag["diagnoses"] if d["rule"] == "freq_reject")
    assert item["releasable"] is True and item["mol_dir"] == info["mol"] and item["stage"] == "xtb"
    assert item["fix"].endswith(service.RELEASE_HINT), "o texto aponta o formulário que aparece logo abaixo"
    assert not diag["plan"]["fixed"], "liberar é decisão do pesquisador, nunca correção automática"
    _gate_file(info["stage"], "missing", "hess/g98.out", count="", values="")
    diag = world["client"].get(f"/api/pipeline/{uid}/diagnosis").json()
    item = next(d for d in diag["diagnoses"] if d["rule"] == "freq_reject")
    assert item["releasable"] is False, "sem as frequências não há o que liberar"
    assert "Liberar esta geometria" not in item["fix"], "sem formulário, o texto não aponta para ele"


def test_release_needs_a_written_reason(world):
    _, uid = remote_pipeline(world)
    info = _rejected(world, uid)
    c = world["client"]
    for reason in ("", "   ", "curto\n\n", " " * 20 + "curto" + "\x07" * 10):  # espaço e controle não contam
        r = c.post(f"/api/pipeline/{uid}/release-geometry", json={"mol_dir": info["mol"], "stage": "xtb", "reason": reason})
        assert r.status_code == 400 and r.json()["error"]["code"] == "REASON_REQUIRED"
    r = c.post(f"/api/pipeline/{uid}/release-geometry", json={"mol_dir": info["mol"], "stage": "xtb"})
    assert r.status_code == 422, "sem o campo do motivo a rota nem aceita o pedido"
    with pytest.raises(ServiceError) as exc:
        service.release_geometry(world["db"], world["settings"], uid, mol_dir=info["mol"], stage="xtb",
                                 reason="x" * (service.RELEASE_REASON_MAX + 1))
    assert exc.value.code == "REASON_TOO_LONG"
    assert not (info["stage"] / gates.RELEASE_FILE).exists()


@pytest.mark.parametrize("mol, stage, code", [("OUTRO", "xtb", "BAD_MOLECULE"), (None, "tddft", "BAD_STAGE"),
                                              (None, "dft", "NOT_REJECTED")])
def test_release_only_where_the_gate_rejected(world, mol, stage, code):
    _, uid = remote_pipeline(world)
    info = _rejected(world, uid)
    with pytest.raises(ServiceError) as exc:
        service.release_geometry(world["db"], world["settings"], uid, mol_dir=mol or info["mol"], stage=stage,
                                 reason=REASON)
    assert exc.value.code == code


def test_release_needs_the_stage_to_have_failed(world):
    _, uid = remote_pipeline(world)
    info = _rejected(world, uid)
    (info["stage"] / ".polycalc_status").write_text("completed\n")
    with pytest.raises(ServiceError) as exc:
        service.release_geometry(world["db"], world["settings"], uid, mol_dir=info["mol"], stage="xtb", reason=REASON)
    assert exc.value.code == "NOT_REJECTED"


def test_releasing_the_dft_does_not_run_the_finished_xtb_again(world):
    """Só a etapa liberada e as puladas por causa dela rodam; o xTB concluído fica como está."""
    _, uid = remote_pipeline(world)
    with world["db"].session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        cfg = dict(pipe.config)
        cfg["stages"] = {**cfg["stages"], **{sid: {**cfg["stages"][sid], "enabled": True} for sid in ("dft", "tddft")}}
        pipe.config = cfg
        root, mol = Path(pipe.package_dir), next(iter(pipe.molecule_dirs))
    status = {"xtb": "completed", "dft": "failed", "tddft": "skipped"}
    for sid, st in status.items():
        (root / mol / inputs.STAGE_DIRS[sid]).mkdir(parents=True, exist_ok=True)
        (root / mol / inputs.STAGE_DIRS[sid] / ".polycalc_status").write_text(f"{st}\n")
    dft = root / mol / inputs.STAGE_DIRS["dft"]
    _gate_file(dft, "reject", "dft.out", values="-30.5")
    (dft / "polycalc_freq.log").write_text("POLYCALC_FREQ_REJECT: 1 modo(s) imaginário(s) além de 0 cm-1 (-30.5)\n")
    world["conn"].status = f"completed\n{mol}/{dft.name}/.polycalc_status failed\n"
    service.refresh_remote(world["db"], world["settings"], uid)
    service.release_geometry(world["db"], world["settings"], uid, mol_dir=mol, stage="dft", reason=REASON)
    with world["db"].session() as s:
        record = s.query(PipelineRun).filter_by(uid=uid).one().config["corrections"][-1]
    assert record["rerun"] == [f"{mol}/{dft.name}", f"{mol}/{inputs.STAGE_DIRS['tddft']}"]
    assert (root / mol / inputs.STAGE_DIRS["xtb"] / ".polycalc_status").read_text().strip() == "completed"


def test_release_records_the_reason_and_resends_the_stage_and_the_skipped_ones(world):
    _, uid = remote_pipeline(world)
    info = _rejected(world, uid)
    sent = sum("sbatch" in c for c in world["conn"].commands)
    (info["root"] / ".polycalc_status").write_text("completed\n")  # o run.sh grava o fim do pacote na raiz
    r = world["client"].post(f"/api/pipeline/{uid}/release-geometry",
                             json={"mol_dir": info["mol"], "stage": "xtb", "reason": f"  {REASON}\n\tfim\x07 "})
    assert r.status_code == 202, r.text
    reason = f"{REASON} fim"
    text = (info["stage"] / gates.RELEASE_FILE).read_text()
    assert f"imaginary_cm=-45.1234\nreason={reason}\n" in text, "uma linha só, sem caracteres de controle"
    dft = f"{info['mol']}/{inputs.STAGE_DIRS['dft']}"
    with world["db"].session() as s:
        pipe = s.query(PipelineRun).filter_by(uid=uid).one()
        record, status = pipe.config["corrections"][-1], pipe.status
    assert record["auto"] is False and record["rules"] == ["freq_release"]
    assert record["rerun"] == [f"{info['mol']}/01_xtb", dft]
    assert record["release"] == {"mol_dir": info["mol"], "stage": "xtb", "imaginary_cm": "-45.1234", "reason": reason}
    assert status == "submitted" and sum("sbatch" in c for c in world["conn"].commands) == sent + 1
    assert not (info["stage"] / ".polycalc_status").exists()
    assert not (info["root"] / dft / ".polycalc_status").exists()
    assert not (info["root"] / ".polycalc_status").exists(), "o run.sh volta a rodar o pacote"
    archived = info["stage"] / "tentativas" / record["attempt"]
    assert (archived / ".polycalc_freq_gate").is_file() and not (archived / gates.RELEASE_FILE).exists()
    assert any("tentativas" in c and "rm -f" in c for c in world["conn"].commands), "no cluster, arquiva e limpa"
    notes = [n for n in world["client"].get("/api/notifications").json() if "liberada à mão" in n["title"]]
    assert notes and reason in notes[0]["message"]
    assert "a etapa que tinha sido pulada vai rodar agora" in notes[0]["message"]
    # Venustas #67: no histórico de reenvios aparece o motivo, não o nome interno da regra.
    assert service.correction_text(record) == f"geometria liberada à mão ({info['mol']} · xtb), motivo: {reason}"


def test_resend_history_uses_rule_titles_and_keeps_unknown_rules():
    """O texto de cada reenvio usa o título da regra; regra que o diagnóstico não conhece aparece como veio."""
    assert service.correction_text({"rules": ["no_result", "busy"]}) == (
        "Etapa terminou sem resultado; " + service_rule_title("busy"))
    assert service.correction_text({"rules": ["regra_ficticia"]}) == "regra_ficticia"
    assert service.correction_text({"rules": []}) == ""


def service_rule_title(rule: str) -> str:
    from polycalc.pipeline import diagnose

    return diagnose.RULES_BY_ID[rule].title


def test_release_in_package_mode_points_to_run_sh(world):
    """No modo pacote nada roda no PolyCalc: o aviso manda rodar o run.sh, sem prometer execução."""
    _, uid = remote_pipeline(world)
    info = _rejected(world, uid)
    with world["db"].session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().mode = "package"
    with pytest.raises(ServiceError) as exc:  # a pasta lida é a que voltou (ou a original): não há o que avisar dela
        service.release_geometry(world["db"], world["settings"], uid, mol_dir=info["mol"], stage="dft", reason=REASON)
    assert exc.value.code == "NOT_REJECTED" and str(exc.value).endswith("portão de frequências.")
    service.release_geometry(world["db"], world["settings"], uid, mol_dir=info["mol"], stage="xtb", reason=REASON)
    with world["db"].session() as s:
        assert s.query(PipelineRun).filter_by(uid=uid).one().status == "ready"
    note = next(n for n in world["client"].get("/api/notifications").json() if "liberada à mão" in n["title"])
    assert "rode `bash run.sh`" in note["message"] and "rodar agora" not in note["message"]
    assert REASON.endswith(".") and ".." not in note["message"], "o ponto final do motivo não dobra"


def test_release_text_says_what_runs():
    assert service._release_body("motivo fictício", "remote", 0, "t1").startswith(
        "Motivo: motivo fictício. A etapa liberada aproveita o cálculo já feito. A tentativa")
    assert "as 2 etapas que tinham sido puladas vão rodar agora" in service._release_body("m", "local", 2, "t1")


def test_release_on_a_running_pipeline_is_refused(world):
    _, uid = remote_pipeline(world)
    info = _rejected(world, uid)
    with world["db"].session() as s:
        s.query(PipelineRun).filter_by(uid=uid).one().status = "running"
    with pytest.raises(ServiceError) as exc:
        service.release_geometry(world["db"], world["settings"], uid, mol_dir=info["mol"], stage="xtb", reason=REASON)
    assert exc.value.code == "NOT_FAILED"


# --------------------------------------------------------------------------- tela


def test_screen_asks_for_the_reason_before_releasing():
    """Formulário do diagnóstico num DOM mínimo (tests/js/liberar_geometria.mjs), com API falsa de dados fictícios."""
    import json
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado: o formulário é verificado onde houver node")
    js = Path(__file__).resolve().parent / "js"
    assets = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web" / "assets"
    def run(mode: str, rule: str = "freq_reject") -> dict:
        return json.loads(subprocess.run([node, str(js / "liberar_geometria.mjs"), str(assets), mode], capture_output=True,
                                         text=True, check=True, timeout=60, env={**os.environ, "RULE": rule}).stdout)

    out = run("remote")
    assert f"const REASON_MIN = {service.RELEASE_REASON_MIN};" in (assets / "diagnosis.js").read_text(encoding="utf-8")
    assert out["forms"] == 1, "só a geometria que o servidor marca como liberável ganha o formulário"
    assert out["textarea"] == {"id": "release-MOL_FICT_N1-xtb", "maxlength": str(service.RELEASE_REASON_MAX),
                               "label": f"Motivo da liberação (obrigatório, de {service.RELEASE_REASON_MIN} a "
                                        f"{service.RELEASE_REASON_MAX} caracteres)",
                               "labelFor": "release-MOL_FICT_N1-xtb", "undo": True}, "rótulo visível ligado ao campo"
    assert out["hint"]["start"] == "Escreva o motivo para liberar: faltam 10 caracteres."
    assert out["hint"]["short"] == "Escreva o motivo para liberar: faltam 5 caracteres." and out["hint"]["long"] == ""
    assert out["hint"]["one"] == "Escreva o motivo para liberar: falta 1 caractere."
    assert out["summary"] == ["Liberar esta geometria mesmo assim"]
    assert out["placeholder"] == "Por que esta geometria segue mesmo com o modo imaginário"
    assert len(out["intro"]) == 1 and "estes modos" in out["intro"][0]
    swap = run("remote", "swap_reject")
    assert swap["summary"] == ["Seguir com a geometria anterior mesmo assim"], "liberar a troca é seguir na anterior"
    assert swap["placeholder"] == "Por que o cálculo segue com a geometria anterior"
    assert len(swap["intro"]) == 1 and "troca_recusada" in swap["intro"][0] and "modo" not in swap["intro"][0]
    assert swap["posts"][-1]["body"]["stage"] == "xtb", "o mesmo pedido de liberação"
    assert out["disabled"] == {"start": True, "short": True, "long": False}, "sem motivo de verdade, o botão não acende"
    assert out["afterError"] == {"disabled": False, "toast": "Sem motivo escrito", "role": "alert", "reopened": 0,
                                 "button": "Liberar e seguir"}
    assert out["posts"][-1] == {"url": "/api/pipeline/PIPE-FICT/release-geometry",
                                "body": {"mol_dir": "MOL_FICT_N1", "stage": "xtb", "reason": "  Motivo fictício do protocolo  "}}
    assert out["afterSuccess"] == {"reopened": 1, "toast": "Geometria liberada. A etapa liberada aproveita o cálculo "
                                   "já feito; a etapa que tinha sido pulada vai rodar agora."}
    toast = run("package")["afterSuccess"]["toast"]
    assert "rode `bash run.sh`" in toast and "rodar agora" not in toast, "no modo pacote nada roda no PolyCalc"
