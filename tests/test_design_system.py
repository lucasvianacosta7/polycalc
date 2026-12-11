"""Design system no shell e nos tokens (E13-S01: AC-13-1, AC-13-2, AC-13-4).

Valores esperados escritos à mão a
partir de PDF do design system (p. 3 e 10), não lidos do código.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web"
CSS = (WEB / "assets" / "styles.css").read_text(encoding="utf-8")
HTML = (WEB / "index.html").read_text(encoding="utf-8")
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")


def block(selector: str) -> str:
    match = re.search(re.escape(selector) + r"\s*\{(.*?)\n\}", CSS, re.S)
    assert match, f"bloco {selector} não encontrado"
    return match.group(1)


def tokens(selector: str) -> dict[str, str]:
    return {k: v.strip() for k, v in re.findall(r"--([\w-]+):\s*([^;]+);", block(selector))}


LIGHT = tokens(":root")
DARK = {**LIGHT, **tokens(':root[data-theme="dark"]')}


# ---------------------------------------------------------------- AC-13-1


@pytest.mark.parametrize(("name", "value"), [
    ("brand-cyan", "#178FB9"), ("accent", "#2B5E89"), ("text", "#26303A"), ("muted", "#5D6974"),
    ("surface-2", "#F5F9FB"), ("bg", "#F5F9FB"), ("surface", "#FFFFFF"), ("border", "#DCE7EC"),
    ("ok", "#21845A"), ("warn", "#9A6411"), ("fail", "#B63D42"), ("info", "#178FB9"), ("radius", "8px"),
])
def test_u1_light_tokens_follow_alma(name, value):
    assert LIGHT[name].upper() == value.upper()


def test_u1_fonts_and_spacing():
    assert LIGHT["mono"].startswith('"JetBrains Mono"')
    assert LIGHT["sans"].startswith("Verdana")  # Verdana em vez de Inter
    assert [LIGHT[f"space-{i}"] for i in range(1, 7)] == ["4px", "8px", "12px", "16px", "24px", "32px"]


def test_u2_no_hex_color_outside_theme_blocks():
    rest = CSS.replace(block(":root"), "").replace(block(':root[data-theme="dark"]'), "")
    assert HEX.findall(rest) == []
    offenders = {p.name: HEX.findall(p.read_text(encoding="utf-8")) for p in (WEB / "assets").glob("*.js")}
    assert {k: v for k, v in offenders.items() if v} == {}


# ---------------------------------------------------------------- AC-13-4


def luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    channels = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


PAIRS = [
    ("text", "bg"), ("text", "surface"), ("text", "surface-2"),
    ("muted", "bg"), ("muted", "surface"), ("muted", "surface-2"),
    ("accent", "surface"), ("on-accent", "accent"),
    ("ok", "surface"), ("warn", "surface"), ("fail", "surface"),
    ("ok-text", "ok-soft"), ("warn", "warn-soft"), ("fail", "fail-soft"), ("info-text", "info-soft"),
]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize(("fg", "bg"), PAIRS)
def test_u3_contrast_at_least_4_5(theme, fg, bg):
    t = LIGHT if theme == "light" else DARK
    ratio = contrast(t[fg], t[bg])
    assert ratio >= 4.5, f"{theme}: --{fg} {t[fg]} sobre --{bg} {t[bg]} = {ratio:.2f}"


def test_u4_cyan_is_never_text_color():
    assert not re.search(r"(?<![-\w])color:\s*var\(--brand-cyan\)", CSS)
    assert not re.search(r"(?<![-\w])color:\s*var\(--info\)", CSS)


# ---------------------------------------------------------------- AC-13-2


def test_u5_shell_structure():
    assert re.search(r'<aside[^>]*id="sidebar"', HTML)
    nav = re.search(r'<nav[^>]*aria-label="Navegação principal"[^>]*>(.*?)</nav>', HTML, re.S)
    assert nav
    body = nav.group(1)
    # Lote 3: 1 item principal (Estudos) + grupo recolhido por padrão (Avançado, sem atributo open).
    adv = re.search(r'<details([^>]*)id="nav-advanced"([^>]*)>(.*?)</details>', body, re.S)
    assert adv and not re.search(r'\bopen\b', f"{adv.group(1)} {adv.group(2)}")
    assert re.search(r"<summary>\s*Avançado\s*</summary>", adv.group(3))
    top_links = re.findall(r'data-nav="(\w+)"', body[:adv.start()])
    assert top_links == ["studies", "light"]
    adv_links = re.findall(r'data-nav="(\w+)"', adv.group(3))
    assert adv_links == ["bench", "env", "install", "manuals", "diagnosis", "ai", "updates"]
    toggle = re.search(r'<button[^>]*id="menu-toggle"[^>]*>', HTML)
    assert toggle and 'aria-controls="sidebar"' in toggle.group(0) and "aria-expanded" in toggle.group(0)
    assert 'id="crumbs"' in HTML


def test_u5_breakpoints_declared():
    assert "@media (min-width: 1280px)" in CSS and "@media (max-width: 1279px)" in CSS


def test_u6_active_item_has_aria_current():
    app_js = (WEB / "assets" / "app.js").read_text(encoding="utf-8")
    assert 'aria-current' in app_js


def test_i1_app_serves_shell(tmp_path):
    from fastapi.testclient import TestClient

    from polycalc.api import create_app
    from polycalc.config import load_settings

    app = create_app(load_settings(tmp_path / "polycalc_data"), hosts={"testserver"})
    with TestClient(app) as client:
        body = client.get("/").text
    assert 'id="sidebar"' in body and 'id="menu-toggle"' in body


# ---------------------------------------------------------------- tema 


def test_theme_default_is_light_and_toggle_is_visible():
    app_js = (WEB / "assets" / "app.js").read_text(encoding="utf-8")
    assert "prefers-color-scheme" not in app_js  # padrão claro, independente do sistema
    button = re.search(r'<button[^>]*id="theme"[^>]*>(.*?)</button>', HTML, re.S)
    assert button and 'aria-pressed="false"' in button.group(0)
    assert "Tema escuro" in button.group(1)  # rótulo em texto, não só ícone
    assert "aria-pressed" in app_js


# ---------------------------------------------------------------- E13-S02: estados e componentes

import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402

BACKEND_STATUSES = ["queued", "pending", "preparing", "submitted", "collecting", "running", "ready", "completed",
                    "completed_with_warnings", "ok", "ok_with_warnings", "failed", "skipped", "cancelled"]
SEVEN = {"queued": "Na fila", "preparing": "Preparando", "running": "Executando", "completed": "Concluído",
         "warning": "Atenção", "failed": "Falhou", "cancelled": "Cancelado"}


def states_module() -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado: o módulo states.js é verificado onde houver node")
    path = (WEB / "assets" / "states.js").as_uri()
    out = subprocess.run([node, "--input-type=module", "-e",
                          f'import * as m from "{path}"; console.log(JSON.stringify(m));'],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_s02_u1_seven_states_labels():
    assert states_module()["STATE_LABEL"] == SEVEN


@pytest.mark.parametrize("status", BACKEND_STATUSES)
def test_s02_u2_every_backend_status_is_mapped(status):
    mod = states_module()
    state = mod["STATE_OF"][status]
    assert state in mod["STATE_LABEL"] or state == "skipped"


def test_s02_u3_labels_are_the_seven_plus_declared_extension():
    mod = states_module()
    shown = {mod["STATE_LABEL"].get(mod["STATE_OF"][s], mod["EXTRA_LABEL"].get(mod["STATE_OF"][s])) for s in BACKEND_STATUSES}
    assert shown <= set(SEVEN.values()) | {"Pulada"}
    assert mod["EXTRA_LABEL"] == {"skipped": "Pulada"}


def test_s02_u4_no_screen_builds_its_own_status_label():
    for js in (WEB / "assets").glob("*.js"):
        if js.name == "states.js":
            continue
        text = js.read_text(encoding="utf-8")
        for forbidden in ("STAGE_STATUS_LABEL", "statusLabel", "statusClass", "STATUS_LABEL"):
            assert forbidden not in text, f"{js.name} ainda usa {forbidden}"


def test_s02_u5_badge_uses_state_map():
    ui = (WEB / "assets" / "ui.js").read_text(encoding="utf-8")
    assert 'from "./states.js"' in ui
    assert re.search(r"export function badge\(status, label\)", ui)
    assert "stateOf(" in ui or "STATE_OF" in ui


def test_s02_u6_log_viewer_component_and_contrast():
    ui = (WEB / "assets" / "ui.js").read_text(encoding="utf-8")
    assert "export function logViewer" in ui
    assert 'role: "log"' in ui and "tabindex" in ui
    for theme, t in (("light", LIGHT), ("dark", DARK)):
        for fg in ("log-text", "log-muted"):
            assert contrast(t[fg], t["log-bg"]) >= 4.5, f"{theme}: --{fg} sobre --log-bg"
    assert re.search(r"\.log-viewer\s*\{[^}]*var\(--mono\)", CSS)


def test_s02_u7_tertiary_button_variant():
    assert re.search(r"button\.tertiary[^{]*\{[^}]*var\(--text\)", CSS)


def test_s02_i1_api_states_are_all_mapped():
    mod = states_module()
    src = Path(__file__).resolve().parents[1] / "src" / "polycalc"
    emitted = set()
    for py in src.rglob("*.py"):
        emitted |= set(re.findall(r'status\s*=\s*"([a-z_]+)"', py.read_text(encoding="utf-8")))
    emitted -= {"available", "development"}
    missing = sorted(s for s in emitted if s not in mod["STATE_OF"])
    assert missing == [], f"status do backend sem estado no states.js: {missing}"


# ---------------------------------------------------------------- E14: gráficos (AC-14-7)


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("n", range(1, 7))
def test_e14_series_colors_have_graphic_contrast(theme, n):
    """WCAG 1.4.11: marcas e linhas de gráfico com contraste ≥ 3:1 sobre o fundo do cartão."""
    t = LIGHT if theme == "light" else DARK
    assert contrast(t[f"series-{n}"], t["surface"]) >= 3.0, f"{theme}: --series-{n}"


def test_e14_charts_are_labelled_and_have_table_equivalents():
    charts = (WEB / "assets" / "charts.js").read_text(encoding="utf-8")
    analysis_js = (WEB / "assets" / "analysis.js").read_text(encoding="utf-8")
    assert charts.count('role: "img"') >= 2 and charts.count('"aria-label"') >= 2
    assert 's("title"' in charts                                  # cada marca tem descrição
    for view in ("drawLevels", "drawSpectra", "drawParity", "drawExperimental", "drawConvergence", "drawCost"):
        body = analysis_js[analysis_js.index(f"async function {view}"):]
        body = body[:body.index("\n  }\n")]
        assert "dataTable(" in body or "table([" in body, f"{view} sem tabela equivalente"
        assert "ariaLabel" in body or "levelDiagram(" in body, f"{view} sem resumo acessível"
    assert "origin-note" in analysis_js                            # a origem de cada série é dita em texto


# ---------------------------------------------------------------- UX v2, lote 1A: gráfico (só tela)


def test_ux2_chart_css_and_chip_defined_once():
    """SVG centrado e nunca ampliado além do viewBox; texto de gráfico ≥ 12 px; .chip (seletores) definido uma vez."""
    chart = re.search(r"\.chart\s*\{([^}]*)\}", CSS).group(1)
    assert "max-width" in chart and "margin-inline: auto" in chart and "display: block" in chart
    for sel in (r"\.chart text", r"\.chart \.category"):
        size = re.search(sel + r"\s*\{[^}]*font-size:\s*([\d.]+)px", CSS)
        assert size and float(size.group(1)) >= 12, sel
    charts = (WEB / "assets" / "charts.js").read_text(encoding="utf-8")
    assert charts.count("max-width:${width}px") == 2           # xyChart e levelDiagram
    assert len(re.findall(r"(?m)^\.chip\s*\{", CSS)) == 1
    assert re.search(r"(?m)^\.stage-chip\s*\{", CSS)
    tracking = (WEB / "assets" / "tracking.js").read_text(encoding="utf-8")
    assert "`chip ${" not in tracking and tracking.count("`stage-chip ${") == 3


@pytest.fixture(scope="module")
def ux2_screen() -> dict:
    """Aba Análises aberta num DOM mínimo, com API falsa de dados sintéticos (tests/js/ux2_analysis.mjs)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado: a aba Análises é verificada onde houver node")
    harness = Path(__file__).resolve().parent / "js" / "ux2_analysis.mjs"
    out = subprocess.run([node, str(harness), str(WEB / "assets")], capture_output=True, text=True, check=True, timeout=60)
    return json.loads(out.stdout)


def test_ux2_levels_open_on_the_most_complete_n(ux2_screen):
    """4 polímeros em N = 1 e 1 em N = 2: abre em N = 1 com os 4 (antes: o maior N, com 1 de 4)."""
    lv = ux2_screen["levels"]
    assert lv["n"] == ["1"]
    assert lv["categories"] == ["D18", "P3HT", "PM6", "PTQ10"]
    # Toggle de nível (07/12): abre só no xTB, que os 4 têm; botões vêm dos métodos presentes, com a contagem.
    assert lv["toggle"] == [["xTB4/4 *", "TD-DFT2/4", "Sobrepor níveis"]]
    assert lv["notes"] == [] and lv["chipSwatches"] == 0
    over = ux2_screen["levelsOverlay"]
    assert over["toggle"] == [["xTB4/4", "TD-DFT2/4", "Sobrepor níveis *"]]
    assert over["notes"] == ["Parcial com N = 1: D18 e PM6 sem TD-DFT teste/base."]   # o que falta é dito
    assert lv["legends"] == 0 and over["chipSwatches"] == 2                            # cor no botão, sem legenda repetida


def test_ux2_spectra_open_with_every_polymer_that_has_one(ux2_screen):
    """Abre sobrepondo P3HT e PTQ10 (antes: D18, o 1º em ordem alfabética, com gráfico vazio) e diz quem falta."""
    spec = ux2_screen["spectra"]
    assert spec["curves"] == ["P3HT", "PTQ10"]
    # 1B: quem não tem espectro e ainda roda é dito; o eixo é a janela de exibição do servidor (não 250–1200).
    assert spec["notes"] == ["Sem espectro com N = 1: D18 e PM6 (rodando).",
                             "Fora do eixo (só a cauda aparece): P3HT, 1 de 2 estados (todos com f < 0,01); "
                             "PTQ10, 1 de 2 estados (todos com f < 0,01)."]
    assert spec["xMax"] < 1200                                            # eixo segue a curva, não a grade inteira
    assert spec["table"] == {"head": ["Polímero", "Protocolo", "Estado", "λ (nm)", "E (eV)", "f"], "first": ["P3HT", "TD-DFT teste/base"]}
    assert spec["origin"] == ["Gaussiana, FWHM 25 nm. Eixo ajustado aos estados com f ≥ 0,01. Só para visualização; não é previsão "
                              "experimental. O λmax do resumo (também no CSV baixado dele) usa todos os estados. Já as colunas terminadas "
                              "em _in_window, nas tabelas montadas na aba Dados, usam só 250–1200 nm e podem dar outro número nos "
                              "tamanhos pequenos."]   # THEMIS: nota de origem; R7 (M7, Venustas #61 r1)
    assert ux2_screen["spectraOne"]["aria"].startswith("Espectros calculados de P3HT, N = 1")


def test_ux2_no_fake_curve_without_a_bright_state(ux2_screen):
    """Sem estado de f ≥ 0,01 no eixo a curva seria cauda ou ruído esticado pela normalização: vira aviso, não curva.

    1B (sugestão da THEMIS): o critério deixou de ser "algum estado no eixo" e passou a ser "algum estado com f ≥ 0,01".
    """
    big = ux2_screen["big"]
    assert "A01" not in big["curves"] and len(big["curves"]) == 6          # A01 não ocupa vaga
    assert big["notes"][0] == "A01: nenhum estado com f ≥ 0,01; curva não mostrada."
    assert ux2_screen["blindOnly"]["curves"] == []
    assert ux2_screen["blindOnly"]["empty"] == ["A01: nenhum estado com f ≥ 0,01; curva não mostrada."]


def test_ux2_spectra_reading_stops_at_six_polymers(ux2_screen):
    """10 polímeros com espectro: lê até achar 6 desenháveis (A01…A07), não os 10; e avisa que há mais."""
    assert ux2_screen["big"]["calls"] == 7
    assert ux2_screen["big"]["commonAxisCalls"] == 7                       # 1B: eixo comum pedido para os 7 lidos (THEMIS 4)
    assert ux2_screen["big"]["muted"] == ["Mostrando os 6 primeiros polímeros com espectro. Escolha outros em “Polímeros no gráfico”."]


def test_ux2_charts_are_drawn_at_1x(ux2_screen):
    assert ux2_screen["spectra"]["style"] == "max-width:960px"
    lv = ux2_screen["levels"]
    w = int(lv["viewBox"].split()[2])
    assert w == 760 and lv["style"] == f"min-width:{w}px;max-width:{w}px" and lv["rotated"] == 0   # nomes na horizontal
    assert ux2_screen["single"] == {"viewBox": "0 0 760 400", "style": "min-width:760px;max-width:760px"}
    assert ux2_screen["many"] == {"viewBox": "0 0 2308 400", "rotated": 20}   # 56 + 12 + 20 × (3 × 30 + 22); nomes longos inclinados


def test_ux2_levels_are_read_once_per_n(ux2_screen):
    """A escolha do N padrão lê os níveis de cada N uma vez; o gráfico reaproveita a mesma leitura."""
    assert ux2_screen["calls"].count("levels?n=1") == 1


# ---------------------------------------------------------------- UX v2, lote 1B: gráfico, servidor (tela)


def test_ux2_coverage_strip_says_who_is_still_running(ux2_screen):
    strip = ux2_screen["strip"]
    assert strip["role"] == "status" and "partial" in strip["cls"]
    assert strip["text"].startswith("2 de 4 polímeros concluídos · D18 e PM6 rodando (TD-DFT, N = 1)")
    assert re.search(r"(?m)^\.coverage-strip\s*\{", CSS) and re.search(r"(?m)^\.coverage-strip\.partial\s*\{", CSS)


def test_ux2_levels_missing_comes_with_the_reason(ux2_screen):
    assert ux2_screen["levelsN2"]["notes"] == ["Sem HOMO/LUMO com N = 2: D18 e PM6 (rodando); PTQ10 (sem cálculo neste N)."]


def test_ux2_spectra_read_only_polymers_with_spectrum_and_share_one_axis(ux2_screen):
    """Com a cobertura do servidor, D18 e PM6 (sem espectro) não são lidos; P3HT e PTQ10 voltam num eixo comum."""
    first = [c for c in ux2_screen["calls"] if c.startswith("spectra") and "&w=" not in c]
    common = [c for c in ux2_screen["calls"] if "&w=" in c]
    assert len(first) == 2 and common == ["spectra?n=1&w=250-390"] * 2
    assert ux2_screen["calls"].count("levels?n=1") == 1 and ux2_screen["calls"][:4] == [
        "overview", "external", "experimental-curves", "levels?n=1"]  # CSVs locais em paralelo com o overview


def test_ux2_package_ready_is_not_running(ux2_screen):
    """IRIS (1B): pacote pronto para baixar não é "rodando"; falha e polímero sem cálculo também aparecem na faixa."""
    strip = ux2_screen["pacote"]["strip"]
    assert strip["text"] == ("3 de 7 polímeros concluídos · D18 rodando (DFT, N = 2) · PM6: pacote pronto; execute e importe os "
                             "resultados · PTQ10: o último pipeline falhou · X9 sem cálculo · resultados novos entram quando o "
                             "pipeline do polímero termina")
    assert "partial" in strip["cls"]
    assert ux2_screen["pacote"]["levelNotes"] == ["Sem HOMO/LUMO com N = 1: PM6 (pacote pronto; execute e importe os resultados)."]


def test_ux2_strip_names_polymers_without_any_calculation(ux2_screen):
    """IRIS (1B): polímero sem pipeline e sem resultado não some da conta nem deixa a faixa verde."""
    text = ux2_screen["pacote"]["strip"]["text"]
    assert "X9 sem cálculo" in text and text.startswith("3 de 7 ")


def test_ux2_spectra_say_why_each_polymer_is_missing(ux2_screen):
    """IRIS (1B): nos Espectros, o mesmo motivo dos Níveis (rodando, falhou, sem sTDA/TD-DFT, sem cálculo neste N)."""
    assert ux2_screen["pacote"]["spectra"]["curves"] == ["TD-DFT teste/base"]    # só P3HT tem espectro: a curva leva o protocolo
    assert ux2_screen["pacote"]["spectra"]["notes"][0] == ("Sem espectro com N = 1: D18 (rodando); PTQ10 (o pipeline falhou); "
                                                           "Q1 (sem sTDA nem TD-DFT); Q2 (sem cálculo neste N).")


def test_ux2_bright_state_off_the_axis_is_not_called_dark(ux2_screen):
    """THEMIS (1B): estado claro fora de 50–2000 nm não é "nenhum estado com f ≥ 0,01"; decide n_bright, não o eixo."""
    off = ux2_screen["fora"]
    assert off["curves"] == []
    assert off["empty"] == ["B01: estado com f ≥ 0,01 fora do eixo possível (50–2000 nm); curva não mostrada."]


def test_ux2_second_series_is_dashed(ux2_screen):
    """IRIS: séries 1 e 2 são dois azuis; a 2ª tracejada (curva e legenda) não depende só da cor."""
    assert ux2_screen["spectra"]["dashed"] == [False, True] and ux2_screen["spectra"]["legendDashed"] == 1


# ---------------------------------------------------------------- UX v2, lote 2: ligações e defeitos leves


@pytest.fixture(scope="module")
def ux2_pipeline() -> dict:
    """Lista "Execuções" e janela do pipeline num DOM mínimo, com API falsa de dados sintéticos (tests/js/ux2_pipeline.mjs)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado: a lista e a janela do pipeline são verificadas onde houver node")
    harness = Path(__file__).resolve().parent / "js" / "ux2_pipeline.mjs"
    out = subprocess.run([node, str(harness), str(WEB / "assets")], capture_output=True, text=True, check=True, timeout=60)
    return json.loads(out.stdout)


def test_ux2_runs_list_leaves_no_timer_behind(ux2_pipeline):
    """Antes, cada visita e cada envio somavam um setTimeout(drawRuns) que nunca era cancelado."""
    lst = ux2_pipeline["list"]
    assert lst["timersAfterTwoDraws"] == 1 and lst["pollers"] == 1          # um laço só, registrado na rota
    assert lst["timersAfterRoute"] == 0                                    # trocar de rota limpa
    assert lst["readsAfterDetach"] == 0 and lst["timersAfterDetach"] == 0  # fora da tela, não lê mais


def test_ux2_pipeline_links_to_the_charts(ux2_pipeline):
    # IRIS (lote 2): na janela, a mesma condição da lista: sem execução registrada (ainda rodando), sem link.
    assert ux2_pipeline["modal"]["results"] == []
    assert ux2_pipeline["modal"]["after"]["results"] == [["#/p/PRJ-TESTE/analysis", "Ver resultados de P3HT nos gráficos"]]
    # Na lista, só o pipeline que já tem execuções registradas ganha o link (o que roda ainda não tem resultado).
    assert ux2_pipeline["list"]["links"] == [["Ver resultados", "#/p/PRJ-TESTE/analysis", "Ver resultados de P3HT nos gráficos"]]


def test_r6_failed_send_says_not_sent_only_when_the_package_was_not_copied(ux2_pipeline):
    """Condição da Venustas no #51: com o pacote copiado e o início sem confirmação, a janela não diz "não foi enviado"
    (o cálculo pode estar rodando); sem pacote copiado, continua dizendo."""
    copied, not_copied = ux2_pipeline["r6"]["copied"], ux2_pipeline["r6"]["notCopied"]
    assert copied == {"notSent": False, "unconfirmed": True, "cells": ["não confirmado"]}
    assert not_copied == {"notSent": True, "unconfirmed": False, "cells": ["não começou"]}
    refused = ux2_pipeline["r6"]["refused"]   # Censor (#51 r2): falha definitiva depois da cópia
    assert refused == {"notSent": True, "unconfirmed": False, "cells": ["não começou"]}   # Venustas (#51 r3)
    legacy = ux2_pipeline["r6"]["legacy"]   # versão anterior: erro cru do ssh e sem pasta remota (L-3, L-5, L-6)
    assert legacy["notSent"] is False and legacy["unconfirmed"] is True and legacy["cells"] == ["não confirmado"]
    assert legacy["plainError"] is True and legacy["button"] == 1
    assert ux2_pipeline["r6"]["copiedButton"] == 1   # início sem resposta: o botão fica junto do aviso


def test_leigo_r1_remote_job_polls_and_stops_on_errors(ux2_pipeline):
    """Job no computador de cálculo: consulta a cada 30 s com a janela aberta; chave recusada para na primeira falha
    (repetir pode fazer a máquina bloquear o servidor) e "fora do ar" para depois de 3 seguidas, com o motivo na tela."""
    refused, offline = ux2_pipeline["remote"]["refused"], ux2_pipeline["remote"]["offline"]
    assert refused["delays"] == [30000] and refused["refreshes"] == 1 and refused["timersLeft"] == 0 and refused["stopped"]
    assert offline["refreshes"] == 3 and offline["timersLeft"] == 0 and offline["stopped"] and offline["button"] == 1
    no_server = ux2_pipeline["remote"]["noServer"]           # o próprio PolyCalc sem resposta: como "fora do ar"
    assert no_server["refreshes"] == 3 and no_server["stopped"] and ux2_pipeline["remote"]["noServerText"]


def test_r7_l2_l9_remote_send_hides_results_and_download_until_done(ux2_pipeline):
    """R7 (L2): no envio ao computador de cálculo, o pacote e as execuções registradas existem antes do fim; "Ver
    resultados" e "Baixar pacote" esperam o cálculo terminar (na janela e na lista). R7 (L9): concluído, sem
    "Atualizar andamento"."""
    l2 = ux2_pipeline["l2"]
    busy = {"results": 0, "download": 0, "refresh": 1, "subtitle": True, "listResults": 0}
    done = {"results": 1, "download": 1, "refresh": 0, "subtitle": True, "listResults": 1}  # L3: "nº", não "job"
    assert {s: l2[s] for s in ("preparing", "submitted", "running", "collecting")} == dict.fromkeys(
        ("preparing", "submitted", "running", "collecting"), busy), "todo estado do envio esconde os dois links"
    # Censor (#64): a coleta também termina como "concluído com avisos", e a tela o trata como concluído.
    assert l2["completed"] == done and l2["completed_with_warnings"] == done
    # Censor (#64): com a janela aberta, o envio termina e o link aparece na leitura seguinte, sem reabrir a janela.
    assert ux2_pipeline["l2live"] == {"before": 0, "after": 1, "redrawnWindow": False}


def test_leigo_r1_item4_package_ready_shows_download_without_reopening(ux2_pipeline):
    """Sprint leigo R1, item 4: o pacote fica pronto com a janela aberta; baixar, passos e arquivos chegam pela leitura de 3 s."""
    pkg = ux2_pipeline["pkg"]
    assert pkg["before"] == {"downloads": [], "text": False}
    after = pkg["after"]
    assert not after["reopened"] and after["ready"] and after["downloads"] == ["⬇ Baixar pacote (.zip)"]
    assert after["missing"] == 1 and after["zipInput"] == 1                  # "scan" pendente vira "falta calcular"
    assert "Arquivos do pacote (2)" in after["files"]


def test_ux2_periodic_reading_keeps_keyboard_focus(ux2_pipeline):
    """IRIS (lote 2): a leitura de 2,5–3 s não recria o link focado; se a lista mudou, o foco volta ao link equivalente."""
    lst = ux2_pipeline["focus"]["list"]
    assert lst["sameRedraws"] == 0 and lst["sameFocused"] is True             # nada mudou: nada é redesenhado
    assert lst["changedRedraws"] == 1 and lst["changedFocusKey"] == "results:PIPE-VELHO" and lst["changedFocusIsNew"] is True
    assert ux2_pipeline["focus"]["modal"] == {"linkKept": True, "timers": 1}


def test_ux2_pipeline_table_shows_scan(ux2_pipeline):
    assert ux2_pipeline["modal"]["columns"] == ["Oligômero", "ff", "xtb", "stda", "scan"]


def test_ux2_pipeline_window_updates_in_place(ux2_pipeline):
    """A leitura de 3 s troca só o estado e a tabela; a janela não é reaberta e o laço para quando o pipeline termina."""
    m = ux2_pipeline["modal"]
    assert m["mounts"] == 1 and m["timers"] == 1
    after = m["after"]
    assert after["mounts"] == 1 and after["sameLiveRoot"] is True and after["badge"] == "Concluído"
    assert after["timers"] == 0
    assert m["readsAfterClose"] == 0                                       # janela fechada: não lê mais


def test_ux2_breadcrumb_matches_the_menu():
    app_js = (WEB / "assets" / "app.js").read_text(encoding="utf-8")
    assert 'label: "Projetos", href: "#/projects"' not in app_js
    assert 'label: "Histórico", href: "#/projects"' not in app_js
    assert 'crumbs({ label: "Histórico" })' not in app_js
    assert app_js.count('{ label: "Estudos", href: "#/projects" }') == 5 and 'crumbs({ label: "Estudos" });' in app_js


# ---------------------------------------------------------------- UX v2, lote 3: menu mínimo e "Avançado" recolhido


@pytest.fixture(scope="module")
def ux2_nav() -> dict:
    """Roteador real de app.js num DOM mínimo com o menu de index.html e dados sintéticos (tests/js/ux2_nav.mjs)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado: a navegação do shell é verificada onde houver node")
    harness = Path(__file__).resolve().parent / "js" / "ux2_nav.mjs"
    out = subprocess.run([node, str(harness), str(WEB)], capture_output=True, text=True, check=True, timeout=60)
    return json.loads(out.stdout)


def test_r7_l4_l8_singular_counts_and_calculations_tab_order(ux2_nav):
    """R7 (L4): "1 oligômero" e "1 dataset" no singular, na lista de estudos e no trilho da visão geral. (L8): a aba
    Cálculos começa pelo que está acontecendo (Tarefas, Execuções); importar e o catálogo de módulos vêm depois; o
    exemplo de pasta não é uma pasta pessoal de Mac."""
    light = ux2_nav["light"]
    assert light["plural"] == {"1": {"list": True, "trail": True}, "2": {"list": True, "trail": True}}
    assert light["calcOrder"] == ["Tarefas", "Importar resultados de uma pasta", "Execuções", "Módulos disponíveis"]
    assert light["placeholder"] == ["pasta com as saídas (caminho completo), ex.: ~/resultados/xtb"] and light["macPath"] == 0


def test_ux2_lote3_advanced_group_starts_collapsed_and_follows_active_route(ux2_nav):
    """Grupo Avançado começa recolhido, permanece fechado em Estudos e abre quando uma rota avançada está ativa."""
    assert ux2_nav["initialAdvancedOpen"] is False
    res = ux2_nav["results"]
    for main_route in ("#/projects", "#/studies", "#/", "#/p/PRJ-SINT1", "#/p/PRJ-SINT1/units", "#/p/PRJ-SINT1/analysis", "#/m/MON-SINT1"):
        assert res[main_route]["active"] == ["studies"], main_route
        assert res[main_route]["advancedOpen"] is False, main_route
        assert res[main_route]["hasErrorCallout"] is False, main_route
    expected_adv = {
        "#/benchmark": ("bench", "Benchmark de tempos"),
        "#/env": ("env", "Ambiente"),
        "#/install": ("install", "Instalação"),
        "#/manuals": ("manuals", "Manuais"),
        "#/diagnosis": ("diagnosis", "Diagnóstico"),
        "#/ai": ("ai", "Consulta à IA"),
        "#/updates": ("updates", "Atualizações"),
    }
    for h_route, (nav_id, title) in expected_adv.items():
        assert res[h_route]["active"] == [nav_id], h_route
        assert res[h_route]["advancedOpen"] is True, h_route
        assert res[h_route]["h1"] == [title], h_route
        assert res[h_route]["hasErrorCallout"] is False, h_route


def test_leigo_r1_item5_answer_card(ux2_screen):
    """Sprint leigo R1, item 5: a resposta primeiro. λmax da transição mais forte; níveis de TD-DFT/DFT antes do xTB;
    sem espectro, o λmax diz por quê e a figura não baixa."""
    ans = ux2_screen["answer"]
    assert ans["first"][0] == "Absorve mais em λmax—sem espectro com 1 unidade"
    assert ans["buttons"] == ["Baixar figura (PNG) (desligado)", "Baixar tabela (CSV)"]
    assert ans["p3ht"][0].startswith("Absorve mais em λmax300 nm") and "transição mais forte" in ans["p3ht"][0]
    # R2 (T11): casas fixas, não "-5,5"
    assert ans["p3ht"][1].startswith("HOMO-5,50 eV") and ans["note"] == ["Níveis do TD-DFT teste/base (orbitais)."]
    assert ans["chart"] == 1
    assert "ultravioleta" in ans["p3ht"][0] and "esta cadeia de" in ans["p3ht"][0]   # 300 nm: fora do visível
    # CSV baixado: nome inventado que viraria fórmula na planilha ganha o prefixo '; números, mesmo negativos, não
    assert ans["csv"][0] == "polimero,n_unidades,grandeza,valor,unidade,metodo"
    assert ans["csv"][2] == '"\'=HYPERLINK(""x"")","1","−IP (HOMO)","-5","eV","xTB"'


def test_leigo_r1_png_uses_data_url_allowed_by_the_csp():
    """A CSP da página (img-src 'self' data:) bloqueia imagem de blob:; a figura PNG passa por data:."""
    from pathlib import Path

    src = (Path(__file__).parents[1] / "src" / "polycalc" / "web" / "assets" / "ui.js").read_text(encoding="utf-8")
    body = src[src.index("export async function downloadSvgAsPng"):src.index("export function downloadBlob")]
    assert "data:image/svg+xml" in body and "createObjectURL" not in body


_BG_SCRIPT = """
const bgs = new Map();
globalThis.document = { addEventListener() {} };
globalThis.getComputedStyle = (n) => ({ backgroundColor: bgs.get(n) });
const { backgroundBehind } = await import(process.argv[1]);
const page = { nodeType: 1, parentElement: null }, card = { nodeType: 1, parentElement: page };
const svg = { nodeType: 1, parentElement: card };
bgs.set(svg, "rgba(0, 0, 0, 0)"); bgs.set(card, "rgb(30, 34, 40)"); bgs.set(page, "rgb(0, 0, 0)");
const dark = backgroundBehind(svg);
bgs.set(card, "transparent"); const page_ = backgroundBehind(svg);
bgs.set(page, "rgba(0, 0, 0, 0)"); const none = backgroundBehind(svg);
console.log(JSON.stringify([dark, page_, none]));
"""


def test_png_background_follows_the_theme_and_refresh_toast_is_plain():
    """Venustas (#41 r2, para depois): no tema escuro o PNG saía com rótulos claros sobre fundo branco; agora o fundo é
    o do cartão (ou da página). O aviso de "Atualizar andamento" diz "Andamento atualizado." (antes "Cluster: <status>")."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    ui = (WEB / "assets" / "ui.js").resolve().as_uri()
    out = subprocess.run([node, "--input-type=module", "-e", _BG_SCRIPT, ui], capture_output=True, text=True,
                         check=True, timeout=60)
    assert json.loads(out.stdout) == ["rgb(30, 34, 40)", "rgb(0, 0, 0)", "white"]
    src = (WEB / "assets" / "ui.js").read_text(encoding="utf-8")
    body = src[src.index("export async function downloadSvgAsPng"):src.index("export function downloadBlob")]
    assert "backgroundBehind(svg)" in body and '"white"' not in body
    pipeline = (WEB / "assets" / "pipeline.js").read_text(encoding="utf-8")
    # Venustas (#57 r1): com o vigia já consultando, "Já estou conferindo" no lugar de "Andamento atualizado."
    assert "Cluster: ${" not in pipeline and ': "Andamento atualizado.");' in pipeline


def test_r5_g1_xtb_run_sheet_says_orbital_levels_are_not_the_summary_values(ux2_nav):
    homo, gap, no_vipea, dft, empty_vipea = ux2_nav["resultNotes"]
    assert empty_vipea is None   # Venustas (#49 r1): sem --vipea o parser grava IP/EA vazios; aí não há nota
    assert "não é o HOMO do resumo" in homo and "−IP" in homo
    assert "não é o gap do resumo" in gap and "IP − EA" in gap
    assert no_vipea is None and dft is None   # sem IP/EA no xTB, ou fora do xTB: sem nota


def test_r6_e2_lambda_max_has_one_definition_written_on_the_run_sheet(ux2_nav):
    """E-2 (R6): com N = 1 o resumo mostrava λmax e a ficha, "ausente" (pico abaixo de 250 nm). A ficha escreve a faixa
    das linhas "_in_window" e traz o λmax do resumo (transição mais forte entre todos os estados)."""
    out_of_window, inside, other_key, no_states, xtb = ux2_nav["windowNotes"]
    assert out_of_window == ("só estados entre 250 e 1200 nm; o λmax desta execução, pela regra do resumo (transição "
                             "mais forte entre todos os estados): 210 nm (estado 4), fora da janela")
    # o resumo pode mostrar outro espectro do mesmo N (TD-DFT antes do sTDA): a ficha não diz que o valor é "do resumo"
    assert "λmax do resumo" not in out_of_window + inside + no_states
    assert inside.endswith("481 nm (estado 1), a mesma desta linha")
    assert other_key == "só estados entre 250 e 1200 nm" and "todos os estados" in no_states and xtb is None
    # a faixa escrita na tela é a dos descritores (parsers/spectra.py); se uma mudar, a outra muda junto
    from polycalc.parsers.spectra import DEFAULT_SETTINGS

    app = (WEB / "assets" / "app.js").read_text(encoding="utf-8")
    lo, hi = int(DEFAULT_SETTINGS.wavelength_min_nm), int(DEFAULT_SETTINGS.wavelength_max_nm)
    assert f"export const SPECTRUM_WINDOW_NM = [{lo}, {hi}];" in app
    assert "strongestState(states)" in app   # a mesma função do cartão do resumo: uma definição só
    from polycalc.modules.registry import MODULES

    window = [o.label for o in MODULES["stda"].outputs if o.key.endswith("_in_window") and o.key.startswith("strongest")]
    assert len(window) == 3 and all(f"{lo}–{hi} nm" in x for x in window)   # descrições do registro amarradas à faixa
    analysis = (WEB / "assets" / "analysis.js").read_text(encoding="utf-8")
    assert "transição mais forte entre todos os estados calculados, sem limite de faixa" in analysis


def test_leigo_r1_item3_plain_progress(ux2_nav):
    """Falha parcial diz o que ficou pronto; o tempo típico só aparece nas etapas rápidas do primeiro uso."""
    pr = ux2_nav["progress"]
    assert "orbitais prontos; espectro não terminou" in pr["parcial"]
    assert "Costuma levar" in pr["rapido"] and "Costuma levar" not in pr["comDft"]
    assert pr["padroes"].startswith("P: calculando 2 unidades · syn (3 de 3)")
    assert "✓ 1 unidade✓ 2 unidades · anti● 2 unidades · syn: achando a forma da molécula…" in pr["padroes"]


def test_selo_do_metodo_efetivo_some_sem_aviso_e_esconde_caminho(ux2_nav):
    """Pedido 0320, item 3: sem aviso não há selo; com aviso, o selo diz o que houve e a dica não mostra o caminho."""
    badges = ux2_nav["methodBadges"]
    assert badges["none"] is None and badges["missing"] is None
    assert badges["text"] == "método efetivo ≠ pedido"
    assert badges["title"].startswith("O programa avisou que mudou o que foi pedido: WARNING: synthetic option")
    assert "/home" not in badges["title"] and "scratch" not in badges["title"]


def test_rotulo_da_geometria_selo_so_quando_nao_e_minimo(ux2_nav):
    """Pedido 0320, itens 4 a 6: selo "não é mínimo" na lista e no detalhe; mínimo e não caracterizada só no detalhe."""
    g = ux2_nav["geometry"]
    assert g["none"] is None and g["min"] is None and g["unchar"] is None
    assert g["text"] == "não é mínimo"
    assert g["title"] == "Esta geometria não é mínimo — otimizada por xTB, 1 modo imaginário além de 50 cm⁻¹"
    assert g["detail"] == ("Não é mínimo: otimizada por xTB, 1 modo imaginário além de 50 cm⁻¹. Geometria recebida de: "
                           "campo de força, SHA-256 aaaaaaaaaaaa…")
    assert g["shaTitle"] == [f"SHA-256 do arquivo de entrada: {'a' * 64}"]   # o hash inteiro, na dica
    assert g["detailNone"] == "—"
    assert g["detailNoOrigin"] == "Mínimo: x"   # Censor (#96 r2): sem a origem, só o rótulo
    assert g["detailNoSha"] == ("Ponto estacionário não caracterizado: otimizada por DFT, sem frequências. Geometria "
                                "recebida de: xTB")
    # Censor (#96 r1): recomeço da última geometria não é a saída da etapa de origem; a tela não diz que veio dela
    assert g["detailRestart"] == ("Ponto estacionário não caracterizado: otimizada por DFT, sem frequências. Geometria "
                                  "recebida: não é a saída de xTB (recomeço da última geometria ou pré-otimização)")


def test_fechamento_da_otimizacao_no_detalhe(ux2_nav):
    """Pedido 1616, item 1: classe lida da saída, texto literal do ORCA e resíduos em valor e múltiplo da tolerância."""
    c = ux2_nav["closure"]
    assert c["none"] is None and c["noMeta"] is None and c["nullLabel"] is None
    assert c["label"] == "overachieved (passo)" and c["plain"] == "tudo menos a energia"
    assert c["title"] == ["Fechamento da otimização"] and c["text"] is True and c["emptyText"] is True
    assert c["strong"] == ["overachieved (passo)"] and c["meaning"] is True and c["meaningAll"] is True
    assert c["units"] is True
    assert c["cells"] == [["Energy change", "−2,00e-6", "5,00e-6", "0,40", "sim"],
                          ["MAX step", "6,00e-3", "4,00e-3", "1,50", "não"]]


def test_estruturas_do_mesmo_nivel_selo_e_tabela(ux2_nav):
    """Pedido 0320, 4b e 5b: selo cinza só na estrutura que não é a mais baixa; no detalhe, as duas lado a lado."""
    s = ux2_nav["sameLevel"]
    assert s["none"] is None and s["lowest"] is None and s["tableNone"] is None
    assert s["text"] == "há estrutura de menor energia" and s["cls"] == "badge"   # informação, não alerta
    assert s["title"] == ("Mesmo oligômero, mesmo nível: a estrutura syn tem energia 1,25 kcal/mol mais baixa que esta "
                          "(anti). Veja as duas lado a lado no detalhe.")
    assert s["cells"] == [["syn (este cálculo)", "0 (mais baixa)", "3,900", "—"], ["anti", "+1,25", "—", "—"]]
    assert s["negCells"] == [["syn", "0 (mais baixa)", "4,000", "—"], ["anti (este cálculo)", "0,00", "3,900", "−0,100"],
                             ["syn", "+2,00", "4,000", "0,000"]]   # Censor (#97 r1, item 4)


def test_rotulo_da_geometria_ligado_a_lista_e_ao_detalhe(ux2_nav):
    """Censor (#96 r1, item 4): selo na coluna Status da lista e no cabeçalho do detalhe, e a linha "Geometria"."""
    w = ux2_nav["geometryWiring"]
    assert w["listBadge"] == 1 and w["detailBadge"] == 1
    assert w["sameLevelListBadge"] == 1 and w["sameLevelDetailBadge"] == 1   # pedido 0320, 4b e 5b: selo e tabela ligados
    assert w["sameLevelRows"] == [["syn", "0 (mais baixa)", "3,900", "—"], ["anti (este cálculo)", "+0,63", "4,000", "+0,100"]]
    assert w["detailRow"] == ("Não é mínimo: otimizada por xTB, 1 modo imaginário além de 50 cm⁻¹. Geometria recebida de: "
                              f"xTB, SHA-256 {'b' * 12}…")


def test_sensibilidade_a_partida_no_detalhe(ux2_nav):
    """Pedido 0320, item 7: a linha do detalhe compara sempre a deslocada com o controle; incompleto mostra o motivo."""
    s = ux2_nav["sensitivity"]
    assert s["none"] is None
    assert s["ok"] == ("Partida deslocada 20° nas 2 torções do esqueleto, reotimizada ao lado de um controle (a geometria "
                       "aceita reotimizada na mesma máquina e versão). Diedros do esqueleto: diferença média 1,25° "
                       "(máxima 2,5°). Deslocada − controle: energia +0,123 kcal/mol, gap −0,0123 eV.")
    assert "energia −1,5 kcal/mol, gap +0,02 eV." in s["negative"]                  # Venustas (#98 r1): vírgula e "−"
    assert s["tiny"].startswith("Partida deslocada 12,5°")                         # Censor (#98 r1): sem expoente
    assert "energia 0 kcal/mol" in s["tiny"] and "gap +0,0005 eV." in s["tiny"] and "e-" not in s["tiny"]
    assert "na torção do esqueleto" in s["one"]
    assert "energia — kcal/mol" in s["noEnergy"]
    assert s["incomplete"] == "Não concluído: a deslocada não convergiu."
    assert s["noNote"] == "Não concluído: sem relatório."
    assert s["okTip"][0] == s["ok"] and s["reading"] in s["okTip"][2]                # Venustas (#98 r1): "como ler"
    assert "mesma forma" in s["reading"] and "menor energia" in s["reading"]
    w = ux2_nav["geometryWiring"]
    assert w["sensRow"] == "Não concluído: o controle não convergiu." and w["sensAfterGeometry"] is True
    assert w["sensTip"] == 0                                                         # incompleto: sem "como ler"


def test_ux3_new_calculation_opens_on_step_one_of_three(ux2_nav):
    """Maquete 01 aprovada (07/12): três passos, só o primeiro visível, e os três atalhos de etapas."""
    home = ux2_nav["results"]["#/"]
    assert home["steps"] == ["1Estrutura *", "2Etapas", "3Executar"]
    assert home["panesShown"] == ["sec-estrutura"]
    assert [p.removesuffix(" *") for p in home["presets"]] == ["Rápido", "Padrão", "Completo"]
    # Sprint leigo R1, item 1: sem rascunho, abre no caminho rápido (atalho "Padrão": sem DFT, nada pede funcional ou
    # base), com as duas perguntas marcadas e N = 1, 2 e 3. Os atalhos ficam em "Opções para especialista".
    assert home["presets"] == ["Rápido", "Padrão *", "Completo"]
    assert home["goals"] == ["Espectro de absorção *", "Orbitais de fronteira *"]
    assert "1, 2 e 3 unidades" in home["goalText"][0] and "Método rápido (aproximado), já escolhido." in home["goalText"][0]


def test_ux2_lote3_legacy_routes_keep_opening_their_screens(ux2_nav):
    """Rotas antigas (#/, #/projects, #/env, #/install, #/benchmark, #/p/..., #/m/...) seguem abrindo as mesmas telas."""
    res = ux2_nav["results"]
    assert res["#/"]["h1"] == ["Novo cálculo"] and "Qual é a unidade repetitiva?" in res["#/"]["h2"]
    assert res["#/projects"]["h1"] == ["Estudos"] and res["#/projects"]["h2"] == ["Novo estudo"]
    assert res["#/env"]["h1"] == ["Ambiente"] and "Perfis de acesso" in res["#/env"]["h2"]
    assert res["#/install"]["h1"] == ["Instalação"] and "1. PolyCalc" in res["#/install"]["h2"]
    assert res["#/benchmark"]["h1"] == ["Benchmark de tempos"]
    assert res["#/p/PRJ-SINT1"]["h1"] == ["Estudo Sintético"]
    assert res["#/p/PRJ-SINT1/units"]["h2"] == ["Importar unidades de CSV"]
    assert res["#/m/MON-SINT1"]["h2"] == ["Oligômeros"]
    assert ux2_nav["aiAutoCalled"] is False  # abrir Consulta à IA não dispara chamada externa sozinho


_NAME_SCRIPT = """
globalThis.document = { addEventListener() {}, querySelector: () => null, getElementById: () => null };
globalThis.window = { addEventListener() {}, dispatchEvent() {} };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
const { suggestName, nameForDraft: draftName } = await import(process.argv[1]);
console.log(JSON.stringify([suggestName([]), suggestName([{ name: "Polímero 1" }, { name: "polímero 2 (Ana)" },
  { name: "Outro" }]), suggestName(null), draftName("Polímero 1", "Polímero 1"), draftName("P3HT", "Polímero 1"),
  suggestName([{ name: draftName("Polímero 1", "Polímero 1") || "Polímero 1" }])]));
"""


def src_persist(js) -> str:
    src = js.read_text(encoding="utf-8")
    return src[src.index("const persist = () =>"):src.index("const persist = () =>") + 300]


def test_leigo_r2_item1_name_never_blocks():
    """Sprint leigo R2, item 1: o Nome vem preenchido com o primeiro "Polímero N" livre e, apagado, o envio usa o mesmo
    nome (antes: "✓ Pronto" no passo 1 e Calcular travado no passo 3 com "Dê um nome/código ao material")."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    js = (WEB / "assets" / "pipeline.js").resolve()
    out = subprocess.run([node, "--input-type=module", "-e", _NAME_SCRIPT, js.as_uri()], capture_output=True, text=True,
                         check=True, timeout=60)
    # Censor (#44 r1): o nome automático não vai para o rascunho; com o estudo "Polímero 1" criado, sugere "Polímero 2".
    assert json.loads(out.stdout) == ["Polímero 1", "Polímero 3", "Polímero 1", "", "P3HT", "Polímero 2"]
    assert "name: nameForDraft(state.name, autoName)" in src_persist(js)
    src = js.read_text(encoding="utf-8")
    body = src[src.index("function payload()"):src.index("function payload()") + 600]
    assert "name: nameOf()" in body and "project_name: state.project ? null : nameOf()" in body
    assert "state.name.trim()" not in src.replace("state.name.trim() || autoName", "")


def test_leigo_r2_item2_refresh_button_follows_the_job(ux2_pipeline):
    """Sprint leigo R2, item 2: janela aberta antes de o job existir: sem botão e sem a frase; quando o job aparece, os
    dois chegam juntos pela leitura de 3 s (antes a frase mandava clicar num botão que só reabrindo a janela aparecia)."""
    late = ux2_pipeline["remote"]["lateJob"]
    assert late == {"before": 0, "phraseBefore": False, "after": 1, "phraseAfter": True}


def test_leigo_r2_new_calculation_screen_opens_and_takes_typing(tmp_path):
    """Venustas (#44 r2): a tela Novo cálculo aberta de verdade (viewPipeline, DOM mínimo, schema real). Digitar no Nome
    não quebra a tela (antes, uma constante local encobria a função do rascunho: TypeError), o nome digitado vai para o
    rascunho e o automático não; com rascunho sem nome, a pergunta é "Continuar o rascunho anterior?"."""
    from polycalc.pipeline.schema import default_config, schema

    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    schema_file = tmp_path / "schema.json"
    schema_file.write_text(json.dumps({**schema(), "default_config": default_config()}), encoding="utf-8")
    harness = Path(__file__).resolve().parent / "js" / "leigo_wizard.mjs"
    out = json.loads(subprocess.run([node, str(harness), str(WEB / "assets"), str(schema_file)], capture_output=True,
                                    text=True, check=True, timeout=60).stdout)
    assert out["errors"] == []
    assert out["fresh"]["value"] == "Polímero 2"                     # "Polímero 1" já é um estudo visível
    assert out["typed"]["draft"] == "Meu material" and out["auto"]["draft"] == ""
    assert out["reopen"] == {"value": "Polímero 2", "banner": True, "semNome": False}
    # Venustas (#45 r1): rascunho de molécula já enviada começa vazio e calado (sem SMILES, sem nome, sem pergunta).
    assert out["sentDraft"] == {"name": "Polímero 2", "smiles": "", "banner": False}
    # Venustas (#46 r1): rascunho v5 não segura o quad_centered=false antigo; o resto do rascunho (vipea) vale.
    assert out["oldDraft"] == {"quad": True, "vipea": False}
    assert out["newDraft"] == {"quad": False, "vipea": False}
    assert out["sent"] == {"banner": False, "changed": True}   # R4, item 5: rascunho de cálculo já enviado não volta
    # R7 (G2): sugestão das pontas com botão; usada, aparece a prévia com 2 unidades e "✓ Pronto"; pontas vizinhas no
    # anel trazem o aviso do servidor e o passo deixa de dizer "✓ Pronto".
    g2 = out["g2"]
    assert g2["suggestion"] and g2["button"] and not g2["dimerBefore"]
    assert g2["afterUse"] == {"dimer": True, "warn": False, "status": ["✓ Pronto para o próximo passo"], "button": False}
    assert g2["wrong"] == {"warn": True, "status": ["Pontas definidas: confira o aviso e a prévia com 2 unidades antes de seguir."]}
    # Venustas (#58 r1): foco no "⇄ inverter" depois de usar a sugestão; o aviso traz a sugestão em um clique; com
    # aviso, o passo 1 não fica concluído e o passo 3 manda conferir em vez de "✓ Pronto".
    assert g2["focus"] == "swap"
    assert g2["wrongMore"] == {"warnButton": True, "step1Done": False, "step3": True, "step3Pronto": False, "verPontas": True}
    assert "Sugestão automática, confira: átomos ${sug.tail} e ${sug.head}, em anel ou ligação dupla ou tripla." in \
        (WEB / "assets" / "pipeline.js").read_text(encoding="utf-8"), "Venustas (#58 r2): sem \"o par mais afastado\""
    assert g2["fixed"] == {"warn": False, "status": ["✓ Pronto para o próximo passo"], "step1Done": True, "step3Pronto": True}
    assert g2["stale"] == {"mine": True, "old": False}, "resposta atrasada de um SMILES anterior é ignorada"
    pronto = "✓ Pronto para o próximo passo"
    assert g2["failed"] == {"before": pronto, "status": "Não consegui conferir a estrutura. Mude o SMILES ou tente de novo.",
                            "dimer": False, "continueOff": True}
    assert g2["retry"] == {"issue": True, "pronto": False, "button": "Tentar de novo",
                           "after": "Pontas definidas: confira o aviso e a prévia com 2 unidades antes de seguir."}, \
        "Venustas (#58 r2): prévia falhou: passo 3 sem Pronto; Tentar de novo refaz a prévia (as pontas 2 e 1 avisam)"
    assert g2["empty"] == {"before": pronto, "status": "Cole o SMILES da unidade.", "dimer": False, "continueOff": True}
    assert g2["ambiguous"] is True
    assert g2["methyl"] == {"warn": True, "status": "Pontas definidas: confira o aviso e a prévia com 2 unidades antes de seguir."}
    assert g2["dimerFail"] == "Não consegui montar a unidade com estas pontas. Escolha outras."
    assert g2["typing"] == {"before": pronto, "status": "Conferindo a estrutura…", "swap": False, "continueOff": True}
    # Censor (#58 r2): com aviso, "Continuar" segue habilitado; clique no desenho antigo, com a prévia nova a caminho, é
    # ignorado (nenhum pedido com o índice antigo, nenhuma ponta marcada na molécula nova).
    assert out["censor"]["continueOnWarn"] is True
    assert out["censor"]["sentWithOldAtom"] == 0 and out["censor"]["finalBadge"] is False
    assert out["censor"]["staleError"] == {"mine": True, "oldError": False}, "erro atrasado de um SMILES anterior é ignorado"
    # Censor (#58 r3): o Calcular desativado pela prévia que falhou volta depois de "Tentar de novo" ou de outro SMILES;
    # unidade que não se monta desativa o Calcular e o passo 3 não diz "pode calcular".
    c3 = out["censor3"]
    assert c3["failed"]["runOff"] is True and c3["failed"]["issue"] is True
    assert c3["afterRetry"]["runOff"] is False and c3["afterNewSmiles"]["runOff"] is False
    assert c3["dimerFail"] == {"runOff": True, "podeCalcular": False, "issue": False, "dimerMsg": True}


def test_r7_m3_send_window_badge_and_stage_cells(ux2_pipeline):
    """R7 (M3): na janela, o selo é o rótulo do envio e a etapa que não rodou é "Aguardando", sem esconder falha nem pulada."""
    m3 = ux2_pipeline["m3"]
    assert m3["badge"] == "Calculando no computador de cálculo"
    assert {"Aguardando", "Falhou", "Pulada"} <= set(m3["cells"]) and "Na fila" not in m3["cells"]


# Textos entre aspas, crases ou apóstrofos (sem atravessar linha), fora das linhas de comentário.
JS_TEXT = re.compile(r'"(?:[^"\\\n]|\\.)*"|`(?:[^`\\\n]|\\.)*`|\'(?:[^\'\\\n]|\\.)*\'')


def test_screens_say_computador_de_calculo_not_cluster():
    """R7 (L3) e Venustas #64: a tela fala em "computador de cálculo"; "cluster" fica só em nomes internos e comentários.
    O exemplo de endereço do campo Host é a única exceção (é o que a auditoria de publicação aceita)."""
    found = []
    for js in sorted((WEB / "assets").glob("*.js")):
        for n, line in enumerate(js.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("//"):
                continue
            for text in JS_TEXT.findall(line):
                if "cluster" in text.lower() and text.strip("\"'`") != "cluster.universidade.br":
                    found.append(f"{js.name}:{n}: {text[:80]}")
    assert not found, found
    assert "enviar ao computador de cálculo" in (WEB / "assets" / "pipeline.js").read_text(encoding="utf-8")


def test_etapa_com_aviso_na_janela_e_na_lista(ux2_pipeline):
    """Pedido 1350: a etapa com aviso diz "Concluído com aviso" com o selo do pacote; um clique abre os avisos."""
    w = ux2_pipeline["stageWarn"]
    assert w["head"] == "P3HT: tudo calculado, 1 com aviso"
    assert w["items"] == [["span", "pp-item done"], ["details", "pp-item warning"]]   # N1 sem aviso: como antes
    assert w["summary"] == ["! 2 unidades: concluído com aviso"]
    assert w["list"] == [["xTB: A geometria final do xTB ficou com o centro de massa fora da origem.Afeta só o quadrupolo."]]
    assert ["Concluído com aviso", "badge warning"] in w["cells"] and w["packageBadge"] == "badge warning"
    assert [c for c in w["cells"] if c[1] == "badge warning"] == [["Concluído com aviso", "badge warning"]]
    assert w["noText"] == ["xTB: o cálculo terminou com um aviso; para ler o detalhe, abra o estudo na aba Cálculos e "
                           "clique no cálculo."]
    assert w["failedRow"] == [
        ["pp-item failed", "✕ 1 unidade: orbitais prontos; espectro não terminou",
         ["sTDA: Espectro não encontrado em …"]],                                       # sem o caminho do pacote
        ["pp-item warning", "! 2 unidades: concluído com aviso",
         ["xTB: Ocupação fracionária no HOMO.Refaça com mais iterações."]]]           # o que fazer aparece
    assert w["keptOpen"] == [False, True]
    assert w["dots"] and set(w["dots"]) == {"xtb: Concluído com aviso"}
    css = (WEB / "assets" / "styles.css").read_text(encoding="utf-8")
    assert ".dot.completed_with_warnings { background: var(--warn); }" in css.replace(".dot.skipped, ", "")
    assert "details.pp-item.warning > summary { color: var(--warn);" in css           # a linha tem a cor de aviso
    assert "details.pp-item > summary { cursor: pointer;" in css
