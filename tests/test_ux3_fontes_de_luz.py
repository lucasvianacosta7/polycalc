"""UX v3: Fontes de luz (comparar LEDs com o AM1.5G) e estudo com 5 abas.

Só dados SINTÉTICOS (curvas gaussianas geradas em tests/js/ux3_light.mjs) e a tabela pública ASTM G173-03 embutida no programa.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "src" / "polycalc" / "web"
ASSETS = WEB / "assets"


@pytest.fixture(scope="module")
def light() -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado: a tela de fontes de luz é verificada onde houver node")
    out = subprocess.run([node, str(Path(__file__).parent / "js" / "ux3_light.mjs"), str(WEB)],
                         capture_output=True, text=True, check=True, timeout=60)
    return json.loads(out.stdout)


def test_am15g_table_is_the_public_astm_g173_and_integrates_to_1000(light):
    am = light["am"]
    assert am["n"] == 2002 and am["first"] == 280 and am["last"] == 4000
    assert am["integral"] == pytest.approx(1000.4, abs=1.0)          # valor de referência da norma, W m⁻²
    assert am["peakAt"] == 495 and 1.6 < am["peak"] < 1.7           # pico da tabela global inclinada (alta resolução)
    assert "ASTM G173-03" in am["cite"]
    head = (ASSETS / "am15g.js").read_text(encoding="utf-8")[:1200]
    assert "ASTM G173-03" in head and "NREL" in head and "Não vem de nenhum dado de pesquisa" in head


def test_metrics_match_closed_forms_on_synthetic_gaussian(light):
    m = light["metrics"]
    assert m["peak"] == 450
    assert m["fwhm"] == pytest.approx(2.3548 * 10, abs=0.3)          # FWHM = 2,3548 σ
    assert m["centroid"] == pytest.approx(450, abs=0.01)
    assert m["bandSum"] == pytest.approx(100, abs=1e-9)
    assert m["bands"][0] > 99.9
    assert 90 < m["overlapSame"] <= 100                              # emissão estreita dentro da absorção larga
    assert m["overlapFar"] < 1e-3                                    # LED a 625 nm quase fora da absorção a 450 nm
    assert m["empty"] is True and m["flatFwhm"] is None


def test_csv_reader_accepts_common_formats_and_explains_errors(light):
    p = light["parsing"]
    for key in ("virgula", "pontoVirgulaDecimalVirgula", "espacos", "bom", "comentarios"):
        assert p[key]["n"] == 1 and p[key]["len"] == 201 and p[key]["first"] == [380, 0.38], key
    assert p["tabVariasColunas"]["names"] == ["A", "B"]               # cada coluna vira uma fonte
    assert p["negativos"]["first"][1] == 0 and "negativo" in p["negativos"]["warnings"][0]
    cv = p["celulaVazia"]                                            # célula vazia: a coluna seguinte não se desloca
    assert cv["n"] == 3 and cv["names"] == ["A", "B", "C"] and cv["lens"] == [20, 19, 20]
    assert cv["c500"] == pytest.approx(0.3) and cv["b500"] is None
    assert "vazio" in p["vazio"]["error"]
    assert "10 linhas" in p["curto"]["error"] and "10 linhas" in p["texto"]["error"]
    assert "nanômetros" in p["micrometros"]["error"]


def test_wide_window_model_is_fast_enough(light):
    assert light["wideRows"] == 4 and light["modelMs"] < 3000          # janela 280–4000 nm: antes o desenho passava de 1 s


def test_screen_model_puts_am15g_first_and_validates_the_bands(light):
    mo = light["modelOut"]
    assert mo["amFirst"] and mo["names"][0].startswith("AM1.5G") and len(mo["names"]) == 4
    assert mo["peaks"][1:] == [450, 625, 520]
    assert all(abs(x - 100) < 1e-6 for x in mo["bandSums"])
    assert mo["amWindowIrradiance"] == pytest.approx(mo["amWindowRef"])
    assert mo["rowsWithoutAmOrOff"] == 2                              # AM1.5G desligado e uma fonte desmarcada
    assert light["bands"] == [[380, 500], [500, 580], [580, 780]]
    s = light["settings"]
    assert s["ok"] is None and "ordem" in s["badOrder"] and "280" in s["outOfAm"]


def test_menu_has_light_sources_and_no_private_data_in_the_screen_code():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<a href="#/light" data-nav="light">Fontes de luz</a>', html)
    for name in ("light.js", "lightmath.js", "am15g.js"):
        text = (ASSETS / name).read_text(encoding="utf-8")
        assert "/Users/" not in text and "Desktop" not in text, name   # nenhum caminho local
        assert "fetch(" not in text or name == "light.js"            # só a absorção opcional fala com o servidor
    assert "XMLHttpRequest" not in (ASSETS / "light.js").read_text(encoding="utf-8")
    # os espectros do usuário nunca são enviados: só leituras GET de estudo (opcionais) existem em light.js
    assert "api.post" not in (ASSETS / "light.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def nav() -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node não encontrado")
    out = subprocess.run([node, str(Path(__file__).parent / "js" / "ux2_nav.mjs"), str(WEB)],
                         capture_output=True, text=True, check=True, timeout=60)
    return json.loads(out.stdout)


def test_study_has_five_tabs_and_old_addresses_open_the_new_tab(nav):
    res = nav["results"]
    five = ["Visão geral", "Estrutura1", "Cálculos", "Resultados", "Dados0"]
    for hashed in ("#/p/PRJ-SINT1", "#/p/PRJ-SINT1/structure", "#/p/PRJ-SINT1/units", "#/p/PRJ-SINT1/analysis", "#/p/PRJ-SINT1/results",
                   "#/p/PRJ-SINT1/datasets", "#/p/PRJ-SINT1/data", "#/p/PRJ-SINT1/tracking", "#/p/PRJ-SINT1/oligomers"):
        assert [t[0] for t in res[hashed]["tabs"]] == five, hashed
        assert res[hashed]["hasErrorCallout"] is False, hashed
    assert nav["tabMap"]["units"] == {"tab": "structure", "sub": "units"}
    assert nav["tabMap"]["oligomers"] == {"tab": "structure", "sub": "oligomers"}
    assert nav["tabMap"]["tracking"] == {"tab": "calculations", "sub": "tracking"}
    assert nav["tabMap"]["analysis"] == {"tab": "results", "sub": None}
    assert nav["tabMap"]["datasets"] == {"tab": "data", "sub": None}
    assert nav["tabMap"]["xyz"] == {"tab": "overview", "sub": None}   # endereço desconhecido cai na visão geral
    active = {t[0]: t[2] for t in res["#/p/PRJ-SINT1/analysis"]["tabs"]}
    assert active["Resultados"] == "active" and active["Visão geral"] == ""
    assert [s[0] for s in res["#/p/PRJ-SINT1/oligomers"]["subs"]] == ["#/p/PRJ-SINT1/units", "#/p/PRJ-SINT1/oligomers"]
    assert [s[1] for s in res["#/p/PRJ-SINT1/oligomers"]["subs"]] == ["", "on"]


def test_light_route_and_overview_next_step(nav):
    res = nav["results"]
    assert res["#/light"]["h1"] == ["Fontes de luz"] and res["#/light"]["active"] == ["light"]
    assert res["#/light"]["hasErrorCallout"] is False and res["#/light"]["advancedOpen"] is False
    assert len(res["#/p/PRJ-SINT1"]["nextCard"]) == 1 and "Próximo passo" in res["#/p/PRJ-SINT1"]["nextCard"][0]
    assert nav["nextSteps"] == {"semUnidade": "#/p/P/new-unit", "semOligomero": "#/p/P/oligomers", "semCalculo": "#/",
                                "rodando": "#/p/P/tracking", "comResultado": "#/p/P/results",
                                "soPacote": "#/"}  # sprint leigo: geometria e descritores não contam como resultado


def test_r6_overview_shows_the_last_send_instead_of_missing_results(nav):
    """L-4 (R6): depois de um envio sem resultado, a Visão geral (e Resultados) dizem o estado do envio e abrem a
    execução, em vez de "falta calcular", que mandava enviar de novo um cálculo que podia estar rodando."""
    assert nav["sendStates"] == {"semPasta": "not_sent", "comPasta": "unconfirmed", "recusado": "not_sent",
                                 "antigoTempo": "unconfirmed",
                                 "rodando": "remote", "concluido": None, "outroEstudo": None}
    assert nav["sendStep"] == {"title": "Conferir o último envio", "open": "PIPE-1", "button": "Abrir o envio →"}


def test_r7_g1_overview_and_results_redraw_by_themselves_while_the_send_runs(nav):
    """R7 (G1): "os resultados aparecem aqui" ficava parado sem a janela do envio aberta. Sem fila, o servidor segue o
    envio sozinho e a tela se relê (a lista local, não a máquina) a cada 30 s; com fila, a frase diz quem confere."""
    notes = nav["followNotes"]
    auto, queued, stopped, off = notes["auto"], notes["queue"], notes["stopped"], notes["off"]
    assert "confere o andamento sozinho" in auto and "aparecem aqui quando ele terminar" in auto
    # Venustas (#57 r1): com fila, e-mail e consulta podem estar desligados; e o envio pode já estar rodando.
    # Venustas (#57 r3): não promete a consulta da abertura (senha fora da memória, PolyCalc já aberto pelo ícone).
    assert "Sem o e-mail da fila ou a consulta automática ligados" in queued and "ao ser aberto" not in queued
    assert "Atualizar andamento" in queued and "está na fila" not in queued
    assert "O PolyCalc parou de acompanhar sozinho." in stopped and "Atualizar andamento" in stopped
    # Venustas (#59 r1): a frase começa pelo rótulo do envio, o mesmo da tarefa (com fila e já rodando: "Calculando")
    assert all(n.startswith("Calculando no computador de cálculo. O PolyCalc") for n in (auto, stopped, off))
    # #57 r3 (Venustas): com fila, a cauda é a frase aprovada, depois do mesmo rótulo
    assert queued.startswith("Calculando no computador de cálculo. Sem o e-mail da fila ou a consulta automática ligados")
    # Venustas (#57 r2): perfil apagado e resultados por trazer têm frase própria, sem promessa
    assert notes["noprofile"].startswith("Calculando no computador de cálculo. O PolyCalc não está conferindo este cálculo")
    assert notes["collecting"].startswith("Trazendo resultados. O cálculo terminou; se esta mensagem não mudar")
    assert "sozinho" not in notes["noprofile"] + notes["collecting"]
    assert "não confere sozinho" in off and "Atualizar andamento" in off
    assert notes["undefined"] == off, "sem o campo: não promete seguir sozinho"
    w = nav["watch"]
    assert w["id"] == 77 and w["every"] == 30000 and w["intervals"] == 1
    assert w["whileRunning"] == 0, "rodando: não redesenha"
    assert w["whileModal"] == 0, "janela do envio aberta: espera"
    assert w["after"] == 1, "terminou: redesenha uma vez"
    assert w["cleared"] == [77] * 5, "o laço para a cada redesenho (fim, parada, rótulo e os dois de dois envios)"
    assert w["stopRedraws"] == 1, "Venustas (#57 r2): o vigia parou: a frase muda e a tela se redesenha"
    assert w["nothingToWatch"] is None, "sem envio no computador de cálculo: nenhum laço"
    assert w["movedAway"] is None and w["movedLoops"] == 0, "Censor (#57 r1): trocou de tela na 1ª leitura: nenhum laço"
    two = w["label"].pop("two")
    assert w["label"] == {"overview": 1, "results": 0, "cleared": 1}, "rótulo mudou: Visão geral redesenha (e limpa o laço antigo); Resultados com gráficos não"
    # Venustas (#59 r2): o envio antigo muda: a Visão geral redesenha; o mais novo falhou e o antigo vivo ainda é olhado
    assert two == {"overview": 1, "results": 0, "afterFail": 1, "watchedOld": True}
    app = (Path(__file__).parent.parent / "src" / "polycalc" / "web" / "assets" / "app.js").read_text(encoding="utf-8")
    assert 'body.querySelector?.(":scope > .empty")' in app, "Venustas (#59 r2): o vazio de um gráfico não redesenha Resultados"


def test_r7_m1_m2_m3_one_send_state_on_every_screen(nav):
    """R7 (M1, M2, M3): o envio no computador de cálculo tem um rótulo só, igual em todas as telas: sem "Na fila" sem
    fila nem na coleta; a tarefa que prepara o pacote não diz só "Concluído"; Cálculos e Acompanhamento listam o envio
    em andamento; Dados não manda rodar de novo o que já está rodando."""
    assert nav["sendLabels"] == {"semFila": "No computador de cálculo", "semFilaParado": "No computador de cálculo",
                                 "semVigia": "No computador de cálculo", "semCampo": "No computador de cálculo",
                                 "comFila": "Na fila do computador de cálculo",
                                 "rodando": "Calculando no computador de cálculo", "trazendo": "Trazendo resultados",
                                 "concluido": None, "semJob": None, "local": None}
    pages = nav["livePages"]
    assert nav["liveFilter"] == ["A"]   # só o envio vivo deste estudo, no computador de cálculo
    overview = pages["#/p/PRJ-SINT1"]
    assert "Preparação do envio · Polímero vivo" in overview and "O cálculo: calculando no computador de cálculo" in overview
    tracking = pages["#/p/PRJ-SINT1/tracking"]
    assert "Cálculo no computador de cálculo" in tracking and "Polímero vivo · Calculando no computador de cálculo" in tracking
    # Venustas (#59 r1): não promete que os resultados entram sozinhos; diz como conferir
    assert "Para conferir se já terminou, abra o envio e clique em Atualizar andamento." in tracking
    assert "Os resultados entram aqui" not in tracking
    data = pages["#/p/PRJ-SINT1/data"]
    assert "Calculando no computador de cálculo:" in data and "Abrir o envio" in data and data.count("Rodar em Novo cálculo") == 1   # só o MD, que o envio não calcula
    assert pages["runList"][0].startswith("Polímero vivoCalculando no computador de cálculo")   # lista Execuções
    assert pages["dots"][:5] == ["ff: Concluído", "xtb: Executando", "stda: aguardando", "dft: Falhou", "tddft: Pulada"]       # não "Na fila"
    card, empty = pages["card"]
    assert card.startswith("Cálculo no computador de cálculo") and "Abrir o envio" in card and empty is None
    assets = Path(__file__).parent.parent / "src" / "polycalc" / "web" / "assets"
    app = (assets / "app.js").read_text(encoding="utf-8")
    calc_page = pages["#/p/PRJ-SINT1/calculations"]   # R7 (L8): a aba passou a abrir no DOM mínimo (parentElement)
    assert "Polímero vivo · Calculando no computador de cálculo" in calc_page and "Preparação do envio · Polímero vivo" in calc_page
    # Cálculos: o mesmo bloco, que também relê as tarefas
    calc = app.split("async function tabCalculations", 1)[1].split("\nasync function ", 1)[0]
    assert 'api.get("/api/pipeline?limit=50")' in calc and "jobsTable(jobs.slice(0, 8), pipes)" in calc
    assert "liveSendsBlock(project.uid, pipes, { pollers: state.pollers, onChange: (_s, all) => keepFocus(tasksHost, () => mount(tasksHost, jobsTable(jobs.slice(0, 8), all)))" in calc


def test_r7_m_venustas_59_r1_send_state_follows_the_send_over_time(nav):
    """Venustas (#59 r1): o cartão e as células do envio se releem a cada 30 s sem redesenhar a aba e somem quando o
    envio termina; a tarefa diz também "não confirmado", "não começou", "falhou" e "concluído"; Acompanhamento não diz
    "Na fila" para uma etapa que espera."""
    pages = nav["livePages"]
    data = pages["dataLive"]
    assert 30000 in data["every"]
    assert "Trazendo resultados:" in data["collecting"] and "Polímero vivo · Trazendo resultados" in data["collecting"]
    # Censor e Venustas (#59 r2): terminou com a aba aberta: não manda rodar de novo o que acabou de terminar
    assert "Cálculo no computador de cálculo" not in data["done"]
    assert "Cálculo concluído: recarregue a página para ver.Abrir o envio" in data["done"]
    assert "Envio não confirmado, pode estar rodando.Abrir o envio" in data["unconfirmed"]
    # Venustas (#59 r3): reenvio com correção ("Preparando") não vira "Cálculo null"
    assert "null" not in data["resend"]
    assert "O envio mudou: recarregue a página para ver.Abrir o envio" in data["resend"]
    assert data["unconfirmed"].count("Rodar em Novo cálculo") == 1, "não confirmado: só o MD (fora do envio) manda rodar"
    assert data["done"].count("Rodar em Novo cálculo") == 1, "terminou: só o MD (fora do envio) manda rodar"
    assert data["kept"], "a aba não foi redesenhada: a caixa marcada é a mesma"
    assert data["cellFocus"], "a célula focada é recriada e o foco volta para ela"
    block = pages["block"]
    assert "Calculando" in block["seen"][0] and block["seen"][1] == block["seen"][0]
    assert "Trazendo resultados" in block["seen"][2] and block["seen"][3] == ""
    assert block["changes"] == [1, 0], "só avisa quando muda"
    assert block["stopped"] and block["intervals"] == 2, "terminou: o laço para; sem envio, nenhum laço"
    assert block["offScreen"] == {"reads": 0, "stopped": True}, "fora da tela: para sem ler"
    assert block["noneText"] == ""
    assert block["registered"], "o laço vai para os pollers que a troca de rota limpa"
    assert block["focusKept"], "o botão focado é recriado e o foco volta para ele"
    assert pages["outcomes"] == ["calculando no computador de cálculo", "não confirmado, pode estar rodando", "não começou", "falhou",
                                 "concluído", "concluído com ressalva", None]
    tracking = (Path(__file__).parent.parent / "src" / "polycalc" / "web" / "assets" / "tracking.js").read_text(encoding="utf-8")
    assert 'queued: ["Aguardando", "…"]' in tracking and "rodando ou na fila" not in tracking


def test_exported_csv_never_opens_as_a_formula(light):
    """Nome de fonte vindo de arquivo do usuário, como "=HYPERLINK(...)", sai com o prefixo ' e não vira fórmula."""
    lines = light["exportCsv"]["csv"].split("\n")
    # o espaço antes de "=x" sai no trim, e o prefixo vem depois dele
    assert lines[0] == '"Fonte";"\'=HYPERLINK(""x"")";"\'@soma";"\'-2+3";"\'=x";"LED azul"'
    assert lines[1] == '"Pico (nm)";"450";"-1,5";"2e-3";"—";"1"'
    assert light["exportCsv"]["safe"] == ["-1.5", "+2", "1e-3", "'-", "'-x", "'\rx", "'\tx", "'=1", "abc", "-4", "7"]
