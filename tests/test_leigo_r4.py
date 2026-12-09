"""Sprint leigo R4: o selo "Atenção" diz o motivo, o cartão separa gap fundamental e gap óptico e mostra os tamanhos,
a Convergência com N abre no λmax e a faixa nunca fica "—" sem motivo. Dados SINTÉTICOS (números inventados)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from polycalc.parsers.xtb import parse_xtb_run
from polycalc.pipeline import service as P
from polycalc.services import analysis

from .test_analysis import client  # noqa: F401  (fixture: API com login)
from .test_quadrupole import DIAG, write, xyz

WEB = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web"


# --------------------------------------------------------------------------- item 2: "Atenção" com motivo


def quad_origin_warning(tmp_path) -> str:
    """Uma execução do xTB cuja geometria final ficou 1 Å fora da origem: o parser grava o aviso do quadrupolo."""
    out = write(tmp_path, DIAG)
    (tmp_path / "xtbopt.xyz").write_text(xyz((1.0, 0.0, 0.0)))
    result = parse_xtb_run(out, opt_xyz=tmp_path / "xtbopt.xyz")
    assert result.status == "completed_with_warnings"
    return next(w for w in result.warnings if "centro de massa" in w)


def test_quad_origin_warning_has_a_plain_reason_and_says_what_it_affects(tmp_path):
    raw = quad_origin_warning(tmp_path)
    plain = P.plain_warning(raw)
    assert plain["kind"] == "quad_origin" and plain["detail"] == raw
    assert "centro de massa" in plain["text"] and "Å" not in plain["text"]          # frase simples, sem número técnico
    assert "só o quadrupolo" in plain["affects"]
    for quantity in ("λmax", "espectro", "HOMO", "LUMO", "gap"):
        assert quantity in plain["affects"]
    assert "Quadrupolo na geometria centrada" in plain["fix"]                       # a opção que existe no xTB
    assert "não deu para centrar" in plain["fix"] and "xtb.err" in plain["fix"]   # #46 r2: opção ligada, sem centrar
    assert "versão anterior do PolyCalc" in plain["fix"]                          # R6: remoto coletado sem quad.out
    other = P.plain_warning("Ocupação fracionária no HOMO.")
    assert other == {"kind": "other", "text": "Ocupação fracionária no HOMO.", "affects": None, "fix": None,
                     "detail": "Ocupação fracionária no HOMO."}


def test_pipeline_with_the_warning_in_two_sizes_returns_one_grouped_reason(client, tmp_path):  # noqa: F811
    from polycalc.db import CalculationRun, Oligomer, PipelineRun, Project

    from .test_api import new_project, seed

    raw = quad_origin_warning(tmp_path)
    uid = new_project(client)
    olig = seed(client, uid, "Teste", "truncated", {1: "C4H4S", 2: "C8H6S2", 3: "C12H8S3"})
    db = client.app.state.db
    with db.session() as s:
        project = s.query(Project).filter_by(uid=uid).one()
        run_uids = []
        for n, warnings in ((1, []), (2, [raw]), (3, [raw])):
            oligo = s.query(Oligomer).filter_by(uid=olig[n]).one()
            run = CalculationRun(oligomer_id=oligo.id, module="xtb", mode="computed",
                                 status="completed_with_warnings" if warnings else "completed", warnings=warnings)
            s.add(run)
            s.flush()
            run_uids.append(run.uid)
        monomer_id = s.query(Oligomer).filter_by(uid=olig[1]).one().template.monomer_id
        pipe = PipelineRun(project_id=project.id, monomer_id=monomer_id, name="Teste", mode="package",
                           status="completed_with_warnings", run_uids=run_uids)
        s.add(pipe)
        s.flush()
        pipe_uid = pipe.uid
    data = client.get(f"/api/pipeline/{pipe_uid}").json()
    assert data["status"] == "completed_with_warnings" and data["warnings"] == []   # antes: nada dizia o motivo
    assert len(data["run_warnings"]) == 1
    reason = data["run_warnings"][0]
    assert reason["kind"] == "quad_origin" and reason["where"] == ["xTB · 2 unidades", "xTB · 3 unidades"]
    assert reason["details"] == [raw]
    assert "only" not in json.dumps(reason)                                         # tudo em português


# --------------------------------------------------------------------------- item 3: λmax na Convergência com N


def test_lambda_max_energy_is_a_quantity_for_the_convergence_tab():
    q = analysis.quantities_of("stda", {"strongest_energy_eV_in_window": 3.1, "first_allowed_energy_eV": 3.3})
    assert q["e_lmax"]["value"] == 3.1 and q["e_opt"]["value"] == 3.3
    assert "e_lmax" not in analysis.quantities_of("xtb", {"IP_eV": 6.0, "EA_eV": 2.0})
    assert analysis.QUANTITIES["e_lmax"]["unit"] == "eV"
    records = [{"polymer": "A", "variant": "truncated", "label": "sTDA", "n_units": n, "run_uid": f"R{n}",
                "quantities": {"e_lmax": {"value": 2.0 + 2.0 / n}}} for n in (1, 2, 3, 4)]
    four = analysis.convergence(records, "e_lmax", "sTDA")["polymers"][0]
    assert four["fit"]["intercept"] == pytest.approx(2.0, abs=1e-9) and four["range"] == pytest.approx([2.0, 2.0], abs=1e-9)
    three = analysis.convergence(records[:3], "e_lmax", "sTDA")["polymers"][0]
    assert three["fit"] is not None and three["range"] is None                     # a tela diz "precisa de 4 tamanhos"


# --------------------------------------------------------------------------- tela (node)


@pytest.fixture(scope="module")
def r4_screen() -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado: as telas do R4 são verificadas onde houver node")
    harness = Path(__file__).resolve().parent / "js" / "leigo_r4.mjs"
    out = subprocess.run([node, str(harness), str(WEB / "assets")], capture_output=True, text=True, check=True, timeout=60)
    return json.loads(out.stdout)


def test_r4_item1_card_shows_fundamental_and_optical_gap_side_by_side(r4_screen):
    items = r4_screen["card"]["items"]
    assert items[3].startswith("Gap fundamental (IP − EA)4,30 eV")
    # Venustas (#45 r1): o gap óptico é a 1ª excitação permitida (460 nm → 2,70 eV), não o pico λmax (400 nm → 3,10 eV).
    assert items[4].startswith("Gap óptico2,70 eV") and "não é o pico λmax" in items[4]
    assert items[0].startswith("Absorve mais em λmax400 nm")
    explain = r4_screen["card"]["explain"]
    assert explain and "borda" in explain[0] and "não no pico" in explain[0]
    assert r4_screen["optical"][:3] == [pytest.approx(1239.84193 / 400), 2.5, None]   # limiar do espectro respeitado
    assert r4_screen["optical"][3] is None                                              # só estado escuro: sem gap óptico


def test_r6_card_names_ip_ea_states_the_f_cut_and_what_was_calculated(r4_screen):
    """R6: E-1 (cartões −IP/−EA no xTB), E-6 (corte de f do gap óptico), E-16 (frase do gap fundamental) e E-4 (linha
    "o que foi calculado": fórmula, cadeias laterais, pontas, fase e métodos)."""
    items = r4_screen["card"]["items"]
    assert items[1].startswith("−IP (HOMO)-6,00 eV") and items[2].startswith("−EA (LUMO)")
    assert "o negativo da energia ganha ao pôr um elétron" in items[2]   # Censor (#55 r1): o sentido do −EA também
    assert "energia para tirar um elétron menos a energia ganha ao pôr um" in items[3]
    assert "1º estado com f ≥ 0,01" in items[4]
    assert r4_screen["card"]["calcLine"] == [
        "O que foi calculado: C15H14S3 (3 unidades) · cadeias laterais alquílicas, se houver, trocadas por CH3 · pontas da"
        " cadeia com H · níveis em gás (sem solvente) · espectro com solvente implícito ALPB (chloroform) · xTB + sTDA-xTB."]


def test_r6_calculated_line_states_whose_phase_it_is(r4_screen):
    same, only_levels, cpcmx = r4_screen["phases"]
    assert same == "O que foi calculado: 2 unidades · em gás (sem solvente)."
    assert only_levels == "O que foi calculado: 2 unidades · níveis em gás (sem solvente)."
    assert cpcmx == "O que foi calculado: 2 unidades · com solvente implícito CPCM-X (water)."   # Venustas (#55 r2)


def test_r4_item3_card_lists_one_two_and_three_units_and_explains_the_limit(r4_screen):
    card = r4_screen["card"]
    # R6 (E-8): HOMO e LUMO por tamanho, com o nome do cartão (no xTB, −IP e −EA)
    assert card["sizeHead"] == ["Tamanho", "λmax (nm)", "−IP (HOMO), eV", "−EA (LUMO), eV", "Gap óptico, eV",
                                "Gap fundamental (IP − EA), eV"]
    assert [[r[0], r[1], r[4]] for r in card["sizeRows"]] == [["1 unidade", "300", "3,44"], ["2 unidades", "360", "2,95"],
                                                              ["3 unidades", "400", "2,70"]]
    assert all(r[2] == "-6,00" for r in card["sizeRows"])
    assert "pedaços curtos, não o valor do polímero" in card["limit"] and "Abrir Convergência com N" in card["limit"]


def test_r4_item3_convergence_opens_on_lambda_with_line_inside_and_range_explained(r4_screen):
    c3, c4 = r4_screen["conv3"], r4_screen["conv4"]
    assert c3["asked"] == "e_lmax" and c3["aria"].startswith("λmax")                 # antes abria em HOMO
    assert "N → ∞ (nm)" in c3["head"] and c3["row"][4] == "496"                      # 1239,84193 / 2,5 eV
    assert c3["row"][5] == "a faixa precisa de 4 tamanhos (há 3)"                    # nunca "—" sem motivo
    assert c4["row"][5] == "2,4–2,6 eV (477–517 nm)"
    assert c3["yMin"] <= 2.5 <= c3["yMax"] and c3["clip"].startswith("url(#plot-")  # reta até o intercepto, dentro
    xy = r4_screen["xy"]
    assert xy["yMin"] <= 3.0 and xy["yMax"] >= 5.0 and xy["clipPaths"] == 1


def test_r4_item4_spectrum_axes_are_numbered(r4_screen):
    sp = r4_screen["spectrum"]
    assert len(sp["x"]) >= 4 and sp["x"][:2] == [250, 275]                         # antes: só "300" nesta janela
    assert sp["y"][0] == "0" and len(sp["y"]) >= 3


def test_r7_l5_l6_spectrum_axis_and_positive_lumo_note(r4_screen):
    """R7 (L5): o eixo y do espectro diz que é a força do oscilador, não "f / intensidade". (L6): com o LUMO do xTB
    acima de zero, a tabela por tamanho traz a mesma ressalva do gráfico de níveis; abaixo de zero, nada."""
    assert r4_screen["spectrum"]["yLabel"] == ["força do oscilador (f)"]
    assert r4_screen["lumoNote"] == {"below": 0, "above": 1, "dftAbove": 0}, "no DFT, LUMO não é −EA: sem a ressalva"


def test_r7_l4_folder_names_drop_accents_instead_of_turning_them_into_underscores():
    from polycalc.services.structures import safe_name

    assert safe_name("Polímero 1") == "Polimero_1"                 # antes: "Pol_mero_1"
    assert safe_name("Açaí/ç?*") == "Acai_c" and safe_name("ñ-ü.x") == "n-u.x"
    assert safe_name("αβγ") == "item" and safe_name("") == "item"


def test_r4_item4_png_reads_the_styles_with_the_light_theme():
    src = (WEB / "assets" / "ui.js").read_text(encoding="utf-8")
    body = src[src.index("export async function downloadSvgAsPng"):src.index("export function downloadBlob")]
    assert "delete root.dataset.theme" in body and "root.dataset.theme = theme" in body and "finally" in body


def test_r4_item5_file_names_keep_accents_and_minor_fixes(r4_screen):
    assert r4_screen["names"] == ["Polímero_1_N3_resultados.csv", "Açaí_ç__N1_espectro.png"]
    src = (WEB / "assets" / "analysis.js").read_text(encoding="utf-8")
    assert "[^\\w.-]" not in src                                                     # acento não vira "_"
    pipe = (WEB / "assets" / "pipeline.js").read_text(encoding="utf-8")
    assert "draft.smiles !== draft.sent" in pipe and pipe.count("markSent()") == 2   # rascunho enviado não volta
    assert "visited.has(2)" in pipe                                                  # visto só em passo visitado
    css = (WEB / "assets" / "styles.css").read_text(encoding="utf-8")
    rule = css[css.index(".tr-f em {"):].split("}", 1)[0]
    assert "background: var(--surface)" in rule                                      # número legível sobre a barra


def test_r4_item2_window_says_why_attention(r4_screen):
    r = r4_screen["reason"]
    assert r["text"].startswith("Por que “Atenção”:") and "xTB" in r["text"] and "quadrupolo" in r["text"]
    assert r["role"] == "note" and r["details"] == 1
    assert r4_screen["reasonEmpty"].startswith("Por que “Atenção”:")
    assert r4_screen["reasonOk"] is None


def test_r4_convergence_lambda_uses_the_card_definition_over_all_states(client, tmp_path):  # noqa: F811
    """Venustas (#45 r1): um tamanho com o pico abaixo de 250 nm saía calado da Convergência em λmax (a energia vinha
    do resumo na janela 250–1200 nm). Agora vale a transição mais forte entre todos os estados, a mesma do cartão."""
    from polycalc.db import CalculationRun, ExcitedState, Oligomer, Project

    from .test_api import new_project, seed

    uid = new_project(client)
    olig = seed(client, uid, "Teste", "truncated", {1: "C4H4S", 2: "C8H6S2", 3: "C12H8S3"})
    peaks = {1: 220.0, 2: 300.0, 3: 340.0}                                            # nm, inventados; 220 < 250
    db = client.app.state.db
    with db.session() as s:
        for n, lam in peaks.items():
            oligo = s.query(Oligomer).filter_by(uid=olig[n]).one()
            run = CalculationRun(oligomer_id=oligo.id, module="stda", mode="computed", status="completed")
            s.add(run)
            s.flush()
            for i, (wl, f) in enumerate(((lam + 40, 0.05), (lam, 0.9), (lam - 30, 0.9)), start=1):  # empate: o de menor energia
                s.add(ExcitedState(run_id=run.id, state=i, energy_eV=1239.84193 / wl, wavelength_nm=wl, oscillator_strength=f))
    with db.session() as s:
        project = s.query(Project).filter_by(uid=uid).one()
        records = analysis.collect(s, project)
    lmax = {r["n_units"]: r["quantities"]["e_lmax"]["value"] for r in records if "e_lmax" in r["quantities"]}
    assert sorted(lmax) == [1, 2, 3]
    for n, lam in peaks.items():
        assert lmax[n] == pytest.approx(1239.84193 / lam, rel=1e-9)


def test_r5_transition_shares_are_weight_times_100_with_the_rest(r4_screen):
    """R5 (G2): pesos 0,5/0,2/0,1 (fictícios) mostram 50/20/10 % e 20 % não listado, não 63/25/13 reescalados."""
    listed, over, empty, rounded = r4_screen["shares"]
    assert listed == {"total": 1, "rest": 20, "shares": [50, 20, 10]}
    assert over["shares"] == [67, 33] and over["rest"] == 0       # soma 1,05: normaliza, sem resto
    assert empty == {"total": 1, "rest": 0, "shares": []}          # estado sem pares: nada, nem "resto 100 %"
    assert sum(rounded["shares"]) + rounded["rest"] == 100          # maiores restos: 28,5 + 28,5 + 42,5 não vira 101 %


def test_unrestricted_pairs_keep_the_colour_of_the_pair(r4_screen):
    """Irrestrito: "HOMO β→LUMO β" pinta como HOMO→LUMO, e não cai em "outros pares" só pelo rótulo do spin."""
    assert r4_screen["pairCats"] == [0, 0, 3, 4, 4]


def test_mixed_wavefunction_note_is_a_warning_callout(r4_screen):
    """Pedido 0820 A3: o texto do servidor vira nota de aviso; sem texto, nenhuma nota."""
    assert r4_screen["wfNote"] == {"text": "Mistura tipos de função de onda: teste.", "cls": "callout warn small",
                                   "role": "note", "none": [None, None, None]}


def test_scale_note_is_a_warning_callout(r4_screen):
    """Pedido 1205: o aviso de escala de referência do servidor vira nota de aviso; sem texto, nenhuma nota."""
    assert r4_screen["scNote"] == {"text": "Escalas misturadas: teste.", "cls": "callout warn small", "role": "note",
                                   "none": [None, None, None]}


def test_import_report_warns_on_refused_reference_alone(r4_screen):
    """Venustas (#91 r1): referência recusada sozinha também deixa o relatório amarelo e diz como corrigir."""
    refused, clean, old, unmatched = r4_screen["importReports"]
    assert refused["cls"] == "callout warn" and "P1" in refused["text"] and "ref_vs_vacuo_eV" in refused["text"]
    assert clean["cls"] == old["cls"] == "callout " and "Referência" not in clean["text"] + old["text"]
    assert unmatched["cls"] == "callout warn" and "Referência" not in unmatched["text"]


def test_r5_optical_gap_says_when_it_coincides_with_the_peak(r4_screen):
    """R5 (menor 1): "(não é o pico λmax)" só quando não é; quando a 1ª permitida é o pico, o texto diz que coincide."""
    assert r4_screen["coincide"].startswith("Gap óptico3,10 eV")
    assert "aqui coincide com o pico λmax, mas nem sempre coincide" in r4_screen["coincide"]
    assert "não é o pico" not in r4_screen["coincide"]
    assert "1º estado com f ≥ 0,02" in r4_screen["coincide"]   # Censor (#55 r1): o corte vem do espectro (aqui 0,02)


def test_unrestricted_transition_note_shows_the_homo_of_each_spin(r4_screen):
    """Venustas (#84 r1): irrestrito mostra o HOMO α e o β; sem o β lido, um traço; restrito segue com um HOMO só."""
    assert r4_screen["homoTexts"] == ["HOMO = orbital 2.", "HOMO α = orbital 2, HOMO β = orbital 1.",
                                      "HOMO α = orbital 2, HOMO β = orbital —."]
