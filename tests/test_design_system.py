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
    assert nav and {"home", "projects", "env"} <= set(re.findall(r'data-nav="(\w+)"', nav.group(1)))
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
