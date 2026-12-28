"""Etapas do pipeline e seus parâmetros.

Este arquivo é a **fonte única** da tela do pipeline: a interface renderiza os
controles a partir daqui, e a validação/geração de entradas usa as mesmas
definições.

Regra de padrões (documento inicial, §10): todo valor padrão declara a origem em
``source``:

- ``padrão do <programa>``  — o próprio programa usa esse valor se nada for informado;
- ``sugestão``              — escolha razoável e genérica: o usuário deve confirmar;
- ``None``                  — sem padrão: o campo é obrigatório.

Os padrões de um laboratório (valores, proveniência e textos de ajuda) **não ficam neste arquivo**:
vêm de um pacote de padrões assinado, carregado em tempo de execução por :mod:`polycalc.presets`
(``apply_presets``). Sem o pacote, valem os padrões neutros abaixo.
"""

from __future__ import annotations

import json
import math
import shlex
from copy import deepcopy
from pathlib import Path

def opt(value, label=None, group=None, note=None, available=True):
    return {"value": value, "label": label or str(value), "group": group, "note": note, "available": available}


def p(key, label, type_, default=None, source=None, **extra):
    spec = {"key": key, "label": label, "type": type_, "default": default, "source": source}
    spec.update(extra)
    return spec


def _load_catalog(version: str = "6.1") -> dict:
    path = Path(__file__).resolve().parent / "catalogs" / f"orca-{version}.json"
    return json.loads(path.read_text(encoding="utf-8"))


ORCA = _load_catalog()
COMPOSITES = list(ORCA["composites"])


def _functionals(recommended=(), group_label: str | None = None) -> list[dict]:
    """Funcionais por família; um pacote de padrões pode pôr um grupo de recomendados no topo."""
    label = ORCA["labels"].get
    out = [opt(v, label(v), group=group_label) for v in recommended]
    seen = set(recommended)
    for group, values in ORCA["functionals"].items():
        out += [opt(v, label(v), group=group) for v in values if v not in seen]
    return out


FUNCTIONALS = _functionals()
BASIS_SETS = [opt(v, group=group) for group, values in ORCA["basis_sets"].items() for v in values]
ORCA_RI = [opt(v, label) for v, label in ORCA["ri"]]
ORCA_SCF = [opt(v) for v in ORCA["scf"]]
ORCA_GRID = [opt(v) for v in ORCA["grids"]]
ORCA_DISPERSION = [opt(v, label) for v, label in ORCA["dispersion"]]
ORCA_TASKS = [opt(v, label) for v, label in ORCA["tasks"]]
ORCA_SOLVATION = [opt("none", "gás (sem solvente)"), opt("CPCM"), opt("SMD")]
ORCA_SOLVENTS = list(ORCA["solvents"])
# Solventes parametrizados no ALPB do xtb (o GBSA e o CPCM-X aceitam um subconjunto).
XTB_SOLVENTS = ["chloroform", "toluene", "thf", "ch2cl2", "benzene", "acetone", "acetonitrile", "aniline", "benzaldehyde", "cs2",
                "dioxane", "dmf", "dmso", "ether", "ethylacetate", "furane", "hexadecane", "hexane", "methanol", "nitromethane",
                "octanol", "phenol", "water"]

H_IMAG_TOL = ("Modos imaginários com módulo até este valor contam como ruído numérico e não reprovam a geometria. "
              "O valor do laboratório vem do pacote de padrões local.")
H_IMAG_COUNT = ("Quantos modos imaginários acima da tolerância a geometria pode ter e ainda seguir adiante. "
                "Acima disso, a etapa falha, a geometria não é usada e o motivo aparece no cálculo, com o caráter de "
                "cada modo (rotação de metila, torção entre anéis ou outro).")
XTB_IMAG_ONLY = " Só vale com “Frequências (--ohess) até N” maior que 0."
DFT_IMAG_ONLY = " Só vale com “Frequências até N” maior que 0."
H_GEOMETRY = "De qual etapa vem a geometria usada aqui. A etapa escolhida precisa estar ligada."
H_FUNCTIONAL = ("Aproximação do DFT. Funcionais com correção de longo alcance (ex.: CAM-B3LYP, ωB97X-V) são os usuais para "
                "níveis e excitações em sistemas doador–aceitador. Métodos 3c já trazem base e dispersão.")
# Base padrão de todos os cálculos com base atômica (DFT, TD-DFT e módulos futuros). Sem pacote de padrões: obrigatória.
DEFAULT_BASIS = None
DEFAULT_BASIS_SOURCE = None

H_BASIS = ("Conjunto de funções que descreve os orbitais. def2-SVP é rápido (triagem); def2-TZVP é mais preciso e bem mais caro; cc-pVDZ é uma alternativa comum. "
           "Bases com difusas (…D, ma-, aug-) ajudam em ânions e estados excitados difusos.")
H_RI = "Aproximação que acelera as integrais sem perda relevante. RIJCOSX é a indicada para funcionais híbridos; RI-J para GGA."
H_SCF = "Quão apertado é o critério de convergência da energia. TightSCF é o usual; mais apertado custa mais tempo."
H_SOLVATION = ("Solvente implícito (contínuo). CPCM usa só a constante dielétrica; SMD acrescenta termos não eletrostáticos. "
               "Sem solvente = molécula isolada (gás).")
H_SOLVENT = "Nome do solvente como o programa conhece (em inglês, ex.: chloroform, toluene). Escolha da lista ou digite."
H_CHARGE = "Carga total da molécula. Oligômeros neutros: 0."
H_MULT = "Multiplicidade de spin (2S+1). Camada fechada: 1. Um elétron desemparelhado: 2."
H_NPROCS = "Núcleos usados pelo ORCA neste cálculo. Deve caber na máquina ou na fila do computador de cálculo."
H_MAXCORE = "Memória por núcleo, em MB. O total é núcleos × este valor; deixe folga em relação à memória da máquina."
H_EXTRA_KW = "Palavras-chave adicionais da linha '!' do ORCA, separadas por espaço. Vão para o .inp exatamente como escritas."
H_EXTRA_BLOCKS = "Blocos '%' completos do ORCA (ex.: %scf … end). Vão para o .inp exatamente como escritos."
H_AUX = ("Base auxiliar do RI/RIJCOSX. def2/J é a indicada para as bases def2; 'automática' deixa o ORCA escolher. "
         "Métodos 3c já trazem a sua.")
H_STAB = ("Roda a análise de estabilidade do SCF (STABPerform). SCF instável ou gap de Kohn–Sham nulo em camada fechada "
          "bloqueia o cálculo, que fica fora das análises.")
H_STAB_DROP = ("Uma mensagem por linha, copiada exatamente da saída do ORCA (maiúsculas contam), de 8 a 200 caracteres, até "
               "20 linhas. Se uma aparecer na saída de uma etapa que falhou, a correção a repete sem a análise de "
               "estabilidade, da entrada original, e guarda a mensagem. Sem ela, nada é retirado. Vazio: nunca retira.")
STABILITY_DROP_PARAM = "stability_drop_messages"
STABILITY_DROP_REASON = "stability_dropped_because"
MAX_DROP_MESSAGES = 20
MIN_DROP_MESSAGE = 8     # mensagem curta demais casaria com qualquer saída
MAX_DROP_MESSAGE = 200


def drop_messages(value: object) -> list[str]:
    """Mensagens literais (uma por linha) da lista da etapa; linhas vazias ficam de fora."""
    return [line.strip() for line in str(value or "").splitlines() if line.strip()]


def drop_message_errors(value: object) -> list[str]:
    """O que impede usar a lista: mensagem curta demais (casaria com qualquer saída), longa demais ou lista grande.
    Cada linha errada sai com o número dela no campo (contando as em branco), para a pessoa achar qual corrigir."""
    numbered = [(i, line.strip()) for i, line in enumerate(str(value or "").splitlines(), 1) if line.strip()]
    errors = []
    if len(numbered) > MAX_DROP_MESSAGES:
        errors.append(f"a lista tem {len(numbered)} linhas; o máximo é {MAX_DROP_MESSAGES}")
    bad = [(i, len(text)) for i, text in numbered if not MIN_DROP_MESSAGE <= len(text) <= MAX_DROP_MESSAGE]
    if bad:
        shown = ", ".join(f"a linha {i} tem {n} caractere{'' if n == 1 else 's'}" for i, n in bad[:3])
        more = f" (e mais {len(bad) - 3})" if len(bad) > 3 else ""
        errors.append(f"{shown}{more}; cada linha precisa ter de {MIN_DROP_MESSAGE} a {MAX_DROP_MESSAGE} caracteres")
    return errors


ORCA_AUX = [opt("none", "automática (do ORCA)"), opt("def2/J"), opt("def2/JK"), opt("AutoAux")]
H_THREADS = "Núcleos usados pelo programa (OMP_NUM_THREADS)."
H_THRESHOLD = "Força de oscilador mínima para uma transição contar como 'permitida' nos resumos. Critério operacional, não universal."

STAGES: list[dict] = [
    {
        "id": "oligomer",
        "title": "Oligômeros",
        "summary": "Propagação da unidade repetitiva em N unidades (extremidades com H).",
        "status": "available",
        "always_on": True,
        "params": [
            p("n_units", "Valores de N", "chips-multi", [1], "sugestão",
              options=[opt(n) for n in range(1, 11)],
              help="Tamanhos de cadeia calculados. Cada N gera uma estrutura e uma linha de cálculos; N maior custa mais."),
        ],
    },
    {
        "id": "desc",
        "title": "Descritores (RDKit, Mordred)",
        "summary": "Descritores 2D da cadeia completa (nunca da capeada); roda no PolyCalc, não vai ao computador de cálculo.",
        "status": "available",
        "default_enabled": True,
        "program": "RDKit / Mordred",
        "params": [
            p("modules", "Descritores", "chips-multi", ["rdkit"], "sugestão",
              options=[opt("rdkit", "RDKit", note="cerca de 200 descritores; rápido"),
                       opt("mordred", "Mordred", note="mais de 1.600 descritores; mais lento, sobretudo em N maior")],
              help="Famílias de descritores moleculares calculadas a partir do SMILES de cada oligômero da cadeia completa. Os descritores usam a estrutura completa porque as cadeias laterais fazem parte do que se quer descrever."),
        ],
    },
    {
        "id": "ff",
        "title": "Pré-otimização por campo de força",
        "summary": "Geometria 3D a partir do SMILES (unidade esticada e alternada, todos os H) + minimização clássica; XYZ centrado no centro de massa.",
        "status": "available",
        "default_enabled": True,
        "program": "RDKit / Open Babel",
        "params": [
            p("builder", "Construção do XYZ", "select", "whole", "sugestão", options=[
                opt("units", "por unidades (esticada)",
                    note="a unidade sai com semente fixa na conformação mais esticada e as unidades são empilhadas, as ímpares girando 180° (alternância sindiotática): mantém a cadeia plana e os orbitais π empilhados"),
                opt("whole", "oligômero inteiro (ETKDG)", note="gera o oligômero de uma vez e fica o de menor energia; a cadeia pode sair enovelada"),
              ],
              help="Como o primeiro XYZ é montado a partir do SMILES. Por unidades dá cadeias esticadas e planas, as melhores para conjugação. Em qualquer opção o XYZ sai com o centro de massa na origem e os eixos principais nos eixos, para o quadrupolo do xTB não depender de onde a molécula estava."),
            p("method", "Campo de força", "select", "MMFF94", "sugestão",
              options=[
                  opt("MMFF94", group="RDKit"), opt("MMFF94s", group="RDKit", note="variante para geometrias médias no tempo (mais planar em N conjugado)"),
                  opt("UFF", group="RDKit", note="cobre toda a tabela periódica; menos preciso para orgânicos"),
                  opt("GAFF", group="Open Babel", note="precisa do Open Babel instalado; usa o oligômero inteiro, sem a construção por unidades"),
              ],
              help="Modelo clássico que pré-otimiza a geometria montada, só como ponto de partida para o xTB."),
            p("fallback_uff", "UFF quando faltar parâmetro", "toggle", False, "sugestão",
              show_if={"method": ["MMFF94", "MMFF94s"]},
              help="Se o MMFF não tiver parâmetro para algum átomo, usa UFF em vez de parar (a troca fica registrada no manifesto)."),
            p("dihedral", "Diedro entre unidades", "select", "none", "sugestão", show_if={"builder": ["units"]}, options=[
                opt("none", "o que o empilhamento der", note="comportamento das versões anteriores"),
                opt("anti", "anti (165°)", note="todas as ligações entre unidades começam anti, fora do plano exato"),
                opt("syn", "syn (15°)"),
                opt("tabela", "pela tabela de ligações", note="anti ou syn por tipo de ligação (varredura no dímero); o que faltar vai anti"),
                opt("anti+syn", "anti e syn (os dois padrões)",
                    note="cada N a partir de 2 sai duas vezes, uma pasta por padrão (todas as ligações anti numa, todas syn na outra), com cálculo e linha próprios no manifesto. N = 1 não tem ligação entre unidades: fica numa pasta só e é uma série própria nos gráficos, sem anti nem syn")],
              help="Diedro de partida em torno da ligação nova entre unidades, medido entre os heteroátomos de referência dos dois "
                   "anéis (S antes de N, de O). 165° e 15° evitam a partida plana exata. A pré-otimização é livre; o PolyCalc confere "
                   "se o diedro final ficou no mesmo quadrante."),
            p("rotate_second", "Girar só o diedro na segunda conformação", "toggle", False, "sugestão",
              show_if={"builder": ["units"], "dihedral": ["anti+syn"]},
              help="Ligado: a syn é a anti pronta com cada diedro entre unidades girado para 15°, sem nova minimização; "
                   "ligações, ângulos e unidades não mudam. Se o giro encostar átomos, a syn daquele N falha com aviso "
                   "(em todos os N, não há pacote). Desligado: a syn é feita e minimizada do zero."),
            p("dihedral_table", "Tabela de ligações", "textarea", "", None, optional=True,
              show_if={"builder": ["units"], "dihedral": ["tabela"]},
              placeholder='{"tiofeno|tiofeno": "anti", "fundido:benzeno+tiofeno|tiofeno": "syn"}',
              help="JSON: tipo de ligação → anti ou syn. O tipo é o par de anéis das duas pontas, em ordem alfabética, como aparece no "
                   "relatório da pré-otimização (ff_report.json)."),
            p("same_unit_conformer", "Mesma unidade em toda a série", "toggle", True, "sugestão", show_if={"builder": ["units"]},
              help="O confôrmero da unidade escolhido para o maior N é reaproveitado nos outros N do mesmo pacote; o número fica no manifesto."),
            p("n_conformers", "Conformeros gerados", "number", 10, "sugestão", min=1, max=500, step=1,
              help="Quantas geometrias de partida são geradas (ETKDGv3). Por unidades: da unidade, e fica a mais esticada. Oligômero inteiro: do oligômero, e fica a de menor energia."),
            p("max_iters", "Máx. iterações de minimização", "number", 2000, "sugestão", min=100, max=100000, advanced=True,
              help="Limite de passos da minimização clássica."),
            p("seed", "Semente aleatória", "number", 42, "sugestão", advanced=True,
              help="Fixa a geração de conformeros, para o resultado se repetir."),
        ],
    },
    {
        "id": "xtb",
        "title": "Otimização xTB",
        "summary": "Otimização semiempírica e propriedades eletrônicas (IP/EA verticais).",
        "status": "available",
        "default_enabled": True,
        "program": "xtb / gxtb",
        "requires": [["ff"]],
        "params": [
            p("method", "Método", "select", "gfn2", "padrão do xtb", options=[
                opt("gfn2", "GFN2-xTB"), opt("gfn1", "GFN1-xTB"), opt("gfn0", "GFN0-xTB", note="sem ciclo autoconsistente; rápido e menos preciso"),
                opt("gfnff", "GFN-FF", note="campo de força; não dá níveis eletrônicos (sem IP/EA)"),
                opt("gxtb", "g-xTB", note="precisa do programa gxtb, que só existe para Linux; gradiente numérico, bem mais lento"),
                opt("gxtb_tblite", "g-xTB (xtb --gxtb)", note="xtb 6.7.1 ou mais novo, compilado com tblite e g-xTB; "
                    "mesmo fluxo do GFN2, sem IP/EA verticais"),
              ],
              help="Método semiempírico da família xTB. GFN2-xTB é o padrão do próprio xtb."),
            p("opt_level", "Nível de otimização", "select", "normal", "padrão do xtb", options=[
                opt(x) for x in ("crude", "sloppy", "loose", "lax", "normal", "tight", "vtight", "extreme")],
              help="Quão apertados são os critérios de convergência da geometria, do mais frouxo (crude) ao mais apertado (extreme)."),
            p("charge", "Carga", "number", 0, "padrão do xtb", step=1, help=H_CHARGE),
            p("uhf", "Elétrons desemparelhados", "number", 0, "padrão do xtb", min=0, step=1,
              help="Número de elétrons desemparelhados (--uhf). Camada fechada: 0."),
            p("etemp", "Temperatura eletrônica (K)", "number", 300, "padrão do xtb", min=0, unit="K",
              help="Suaviza a ocupação dos orbitais para ajudar a convergência. Valor alto dá ocupação fracionária em gap pequeno."),
            p("solvation", "Solvatação implícita", "select", "none", "padrão do xtb (gás)", options=[
                opt("none", "gás (sem solvente)"), opt("alpb", "ALPB"), opt("gbsa", "GBSA", note="lista menor de solventes que o ALPB"),
                opt("cpcmx", "CPCM-X", note="precisa do xtb compilado com a biblioteca CPCM-X")],
              help="Solvente implícito no xTB. ALPB é o modelo recomendado; sem solvente = molécula isolada."),
            p("solvent", "Solvente", "text", None, None, show_if={"solvation": ["alpb", "gbsa", "cpcmx"]},
              placeholder="ex.: chloroform", suggestions=XTB_SOLVENTS, help=H_SOLVENT),
            p("vipea", "IP/EA verticais na geometria final", "toggle", False, "sugestão",
              help="Calcula o potencial de ionização e a afinidade eletrônica verticais (--vipea). O PolyCalc usa −IP e −EA como HOMO e LUMO do xTB."),
            p("vipea_method", "Método do IP/EA", "select", "same", "sugestão", show_if={"vipea": [True]}, options=[
                opt("same", "o mesmo da otimização", note="com GFN2 o xtb usa o hamiltoniano GFN2 e o deslocamento empírico de 4,8455 eV"),
                opt("ipea", "IPEA-xTB (GFN1 reparametrizado)", note="o que a documentação do xtb indica para --vipea; precisa do arquivo de parâmetros IPEA no XTBPATH")],
              help="Com qual parametrização o xtb calcula IP e EA verticais. O --vipea foi desenvolvido com a IPEA-xTB (uma GFN1 reparametrizada); "
                   "a opção 'o mesmo da otimização' usa o método escolhido acima. Os valores mudam de uma para a outra: não misture as duas na mesma tabela."),
            p("acc", "Precisão numérica (--acc)", "number", 1.0, "padrão do xtb", advanced=True, min=0.0001, max=1000, step=0.1,
              help="Fator dos limiares numéricos do xTB: menor = mais preciso e mais lento. Padrão 1."),
            p("iterations", "Máx. iterações SCC", "number", 250, "padrão do xtb", advanced=True,
              help="Limite de iterações do ciclo autoconsistente de cargas (--iterations)."),
            p("cycles", "Máx. ciclos de otimização", "number", 0, "padrão do xtb (automático)", advanced=True, min=0, step=1,
              help="Limite de passos da otimização de geometria (--cycles). 0 deixa o xtb decidir (de 200 a 10000, conforme o tamanho da molécula). "
                   "Limites baixos podem deixar otimizações sem convergir."),
            p("gfnff_preopt_min_n", "GFN-FF antes, a partir de N", "number", 0, "sugestão", min=0, step=1, advanced=True,
              help="Para N maior ou igual a este valor, roda uma otimização GFN-FF antes do método escolhido (reduz os ciclos em cadeias "
                   "longas). 0 desliga."),
            p("max_restarts", "Tentativas até convergir", "number", 1, "sugestão", min=1, max=10, step=1,
              help="Se a otimização terminar sem a mensagem de convergência, recomeça da última geometria, até este número de tentativas. "
                   "O que não convergir na última falha a etapa e fica fora da análise."),
            p("hessian_max_n", "Frequências (--ohess) até N", "number", 0, "sugestão", min=0, step=1,
              help="Para N até este valor, confere a geometria final com --ohess tight. Com frequência imaginária relevante, reotimiza a "
                   "partir da geometria distorcida que o xtb grava. 0 desliga."),
            p("imag_tol_cm", "Portão de frequências: tolerância (cm⁻¹)", "number", 5.0, "corte do xtb para modo imaginário", min=0,
              step=0.1, advanced=True, help=H_IMAG_TOL + XTB_IMAG_ONLY),
            p("imag_max_count", "Portão de frequências: imaginárias aceitas", "number", 0, "sugestão", min=0, step=1,
              advanced=True, help=H_IMAG_COUNT + XTB_IMAG_ONLY),
            p("swap_energy_tol_kcal", "Troca de geometria: tolerância de energia (kcal/mol)", "number", 0.0, "sugestão",
              # passo de 0,0001 kcal/mol: a tolerância fica na escala da precisão do otimizador
              min=0, max=100, step=0.0001, advanced=True,
              help="Só age com reotimização. A geometria nova só fica se mantiver as ligações, sem torção entre anéis "
                   "trocando de lado e com energia até este valor acima (ou o critério de energia do otimizador, se "
                   "maior). Se uma falhar, fica a anterior e a etapa espera a sua decisão." + XTB_IMAG_ONLY),
            p("swap_dihedral_band_deg", "Troca de geometria: faixa indefinida perto de 90° (graus)", "number", 0.0,
              "sugestão", min=0, max=45, step=0.1, advanced=True,
              help="Só age com reotimização. Torção entre anéis a menos deste valor de 90°, antes ou depois, fica sem "
                   "lado (nem syn nem anti): não conta como troca de lado e vira aviso. 0: sem faixa (de 89° para 91° "
                   "conta como troca)." + XTB_IMAG_ONLY),
            p("displaced_rmsd_min_A", "Reotimização deslocada: RMSD mínimo (Å)", "number", 0.01, "sugestão", min=0,
              max=1, step=0.001, advanced=True,
              help="Só age com reotimização. Avisa se o RMSD entre a partida deslocada e o fim ficar abaixo deste "
                   "valor (a otimização quase não andou) ou se o fim voltar à geometria de antes. Os RMSD ficam sempre "
                   "no registro; 0 desliga o aviso." + XTB_IMAG_ONLY),
            p("quad_centered", "Quadrupolo na geometria centrada", "toggle", True, "sugestão",
              show_if={"method": ["gfn2", "gxtb_tblite"]},
              help="Já vem ligado; não precisa mexer. Não muda geometria, espectro, HOMO, LUMO nem gap: refaz dipolo e "
                   "quadrupolo com a molécula centrada (quad.out). Íons e polares (μ·d): compare só com o mesmo "
                   "quad_origin_offset_A. Centra só H, B, C, N, O, F, Si, P, S, Cl, Se, Br, I."),
            p("sensitivity_shift_deg", "Teste de sensibilidade à partida: deslocamento (graus)", "number", 0, "sugestão",
              min=0, max=90, step=1, advanced=True, show_if={"method": ["gfn0", "gfn1", "gfn2", "gfnff", "gxtb_tblite"]},
              help="0 desliga. Reotimiza a geometria aceita com as torções entre anéis do esqueleto deslocadas deste "
                   "ângulo, ao lado de um controle sem deslocamento. O detalhe mostra o desvio dos diedros e ΔE e Δgap "
                   "contra o controle. Não muda a etapa; custa duas otimizações. Só no run.sh, não no run.ps1."),
            p("vipea_solvents", "IP/EA também em solvente (ALPB)", "text", "", None, optional=True, show_if={"vipea": [True]},
              placeholder="ex.: chloroform", suggestions=XTB_SOLVENTS,
              help="Solventes ALPB, separados por vírgula, para repetir o --vipea na mesma geometria (a otimização continua em gás)."),
            p("threads", "Núcleos", "number", 8, "sugestão", advanced=True, min=1, help=H_THREADS),
            p("extra_args", "Argumentos extras", "text", "", None, advanced=True, placeholder="ex.: --norestart",
              help="Opções adicionais da linha de comando do xtb. Passam como texto, sem interpretação do shell."),
        ],
    },
    {
        "id": "dftb",
        "title": "DFTB+ (estado sólido)",
        "summary": "Tight-binding com Slater–Koster; molécula isolada ou célula periódica.",
        "status": "available",
        "default_enabled": False,
        "program": "dftb+",
        "requires": [["xtb", "ff"]],
        "params": [
            p("geometry", "Geometria de entrada", "select", "xtb", "sugestão", options=[
                opt("xtb", "otimizada por xTB"), opt("ff", "campo de força")], help=H_GEOMETRY),
            p("sk_set", "Conjunto Slater–Koster", "select", "3ob-3-1", "sugestão", options=[
                opt("3ob-3-1", note="orgânicos e biomoléculas (H C N O F P S Cl Br I …); 3ª ordem"),
                opt("mio-1-1", note="orgânicos H C N O S P; 2ª ordem"),
                opt("ob2-1-1", note="orgânicos H C N O; melhor para ligações de hidrogênio"),
                opt("matsci-0-3", note="materiais (inclui Si, Al, Ti …)"),
                opt("pbc-0-3", note="sólidos e superfícies (Si, C, O, F, H, N, Fe)")],
              help="Tabela de parâmetros do DFTB. Precisa cobrir todos os elementos da molécula; 3ob-3-1 é a indicada para polímeros orgânicos."),
            p("sk_path", "Pasta dos arquivos .skf", "text", None, None, placeholder="/caminho/slakos/3ob-3-1/",
              help="Pasta, na máquina onde o cálculo roda, com os arquivos .skf do conjunto escolhido (baixados de dftb.org)."),
            p("task", "Tarefa", "select", "opt", "sugestão", options=[
                opt("opt", "otimização de geometria"), opt("sp", "ponto único")],
              help="Otimizar a geometria ou só calcular a energia e os níveis na geometria recebida."),
            p("scc_tolerance", "Tolerância SCC", "number", 1e-5, "padrão do DFTB+", step=1e-6, advanced=True,
              help="Critério de convergência das cargas autoconsistentes. Menor = mais apertado."),
            p("periodic", "Sistema periódico", "toggle", False, "sugestão",
              help="Ligue para calcular um cristal ou filme com célula unitária. Desligado = molécula isolada."),
            p("lattice", "Vetores da célula a, b, c (Å)", "vector3", None, None, show_if={"periodic": [True]}, unit="Å",
              help="Comprimentos das três arestas da célula unitária, em Å."),
            p("angles", "Ângulos α, β, γ (°)", "vector3", [90, 90, 90], "sugestão", show_if={"periodic": [True]},
              help="Ângulos entre as arestas da célula. Célula ortorrômbica: 90, 90, 90."),
            p("kpoints", "Malha de pontos k", "vector3", None, None, show_if={"periodic": [True]}, step=1,
              help="Divisões da zona de Brillouin em cada direção. Células grandes pedem menos pontos (1 1 1 pode bastar)."),
            p("lattice_opt", "Otimizar a célula", "toggle", False, "padrão do DFTB+", show_if={"periodic": [True]},
              help="Deixa os parâmetros da célula relaxarem junto com os átomos."),
            p("dispersion", "Dispersão", "select", "none", "padrão do DFTB+", options=[
                opt("none", "nenhuma"), opt("lj_uff", "Lennard-Jones (UFF)"),
                opt("d3bj", "DFT-D3(BJ)", note="exige os quatro parâmetros de amortecimento do conjunto SK"),
                opt("d4", "DFT-D4", note="exige os quatro parâmetros de amortecimento do conjunto SK")],
              help="Correção de van der Waals. Importante para empilhamento π–π entre cadeias."),
            p("disp_params", "s6, s8, a1, a2 da dispersão", "vector4", None, None, show_if={"dispersion": ["d3bj", "d4"]},
              help="Parâmetros de amortecimento da dispersão, específicos do conjunto Slater–Koster (ver a documentação do conjunto)."),
            p("filling_temp", "Temperatura de Fermi (K)", "number", 0, "padrão do DFTB+", advanced=True,
              help="Temperatura eletrônica da ocupação. 0 = ocupação inteira; aumente se o SCC não convergir."),
        ],
    },
    {
        "id": "dft",
        "title": "DFT",
        "summary": "Otimização ou ponto único em ORCA.",
        "status": "available",
        "default_enabled": True,
        "program": "ORCA",
        "requires": [["xtb", "ff"]],
        "params": [
            p("geometry", "Geometria de entrada", "select", "xtb", "sugestão", options=[
                opt("xtb", "otimizada por xTB"), opt("ff", "campo de força")], help=H_GEOMETRY),
            p("task", "Tarefa", "select", "Opt", "sugestão", options=ORCA_TASKS,
              help="O que o ORCA faz: otimizar a geometria, só calcular a energia (ponto único) ou também as frequências (confirma mínimo; caro)."),
            p("functional", "Método / funcional", "select", None, None,
              options=FUNCTIONALS,
              help=H_FUNCTIONAL + " Ponto único: sem padrão — o funcional é sempre escolha do usuário."),
            p("basis", "Base", "select", DEFAULT_BASIS, DEFAULT_BASIS_SOURCE, options=BASIS_SETS,
              hide_if={"functional": COMPOSITES}, help=H_BASIS),
            p("dispersion", "Correção de dispersão", "select", "none", "padrão do ORCA", options=ORCA_DISPERSION,
              hide_if={"functional": COMPOSITES},
              help="Correção de van der Waals somada ao funcional. Funcionais com -D3, -D4 ou -V no nome já a incluem: deixe 'nenhuma'."),
            p("ri", "Aproximação RI", "select", "RIJCOSX", "sugestão", options=ORCA_RI, help=H_RI),
            p("aux_basis", "Base auxiliar", "select", "none", "padrão do ORCA", options=ORCA_AUX,
              hide_if={"functional": COMPOSITES}, help=H_AUX),
            p("scf", "Convergência SCF", "select", "TightSCF", "sugestão", options=ORCA_SCF, help=H_SCF),
            p("stability", "Análise de estabilidade do SCF", "toggle", False, "padrão do ORCA", help=H_STAB),
            p(STABILITY_DROP_PARAM, "Retirar a análise de estabilidade quando a saída disser", "textarea", "", None,
              advanced=True, optional=True, show_if={"stability": [True]}, placeholder="uma mensagem literal por linha",
              help=H_STAB_DROP),
            p("geom_maxiter", "Máx. ciclos da otimização", "number", 0, "padrão do ORCA", min=0, step=1, advanced=True,
              help="MaxIter do bloco %geom. 0 deixa o padrão do ORCA."),
            p("freq_max_n", "Frequências até N", "number", 0, "sugestão", min=0, step=1,
              help="Para N até este valor, a otimização vira 'Opt Freq' e passa pelo portão de frequências (limites em Avançado). 0 desliga."),
            p("imag_tol_cm", "Portão de frequências: tolerância (cm⁻¹)", "number", 0.0, "o ORCA marca toda negativa", min=0,
              step=0.1, advanced=True, help=H_IMAG_TOL + DFT_IMAG_ONLY),
            p("imag_max_count", "Portão de frequências: imaginárias aceitas", "number", 0, "sugestão", min=0, step=1,
              advanced=True, help=H_IMAG_COUNT + DFT_IMAG_ONLY),
            p("grid", "Grade de integração", "select", "DefGrid2", "padrão do ORCA", options=ORCA_GRID,
              help="Finura da grade numérica do DFT. DefGrid2 é o padrão do ORCA; DefGrid3 é mais fina e mais lenta."),
            p("solvation", "Solvatação", "select", "none", "sugestão (gás)", options=ORCA_SOLVATION, help=H_SOLVATION),
            p("solvent", "Solvente", "text", None, None, show_if={"solvation": ["CPCM", "SMD"]}, placeholder="ex.: chloroform",
              suggestions=ORCA_SOLVENTS, help=H_SOLVENT),
            p("charge", "Carga", "number", 0, "sugestão", step=1, help=H_CHARGE),
            p("multiplicity", "Multiplicidade", "number", 1, "sugestão", min=1, step=1, help=H_MULT),
            p("print_orbitals", "Imprimir energias orbitais", "toggle", True, "sugestão", advanced=True,
              help="Garante a tabela de orbitais na saída (Print[P_OrbEn]), de onde o PolyCalc lê HOMO e LUMO."),
            p("extra_keywords", "Palavras-chave extras (!)", "text", "", None, advanced=True,
              placeholder="ex.: KeepDens Hirshfeld", optional=True, help=H_EXTRA_KW),
            p("extra_blocks", "Blocos extras (%)", "textarea", "", None, advanced=True, optional=True,
              placeholder="%scf\n  MaxIter 300\nend", help=H_EXTRA_BLOCKS),
            p("nprocs", "Núcleos", "number", 4, "sugestão", advanced=True, min=1, help=H_NPROCS),
            p("maxcore", "Memória por núcleo (MB)", "number", 2000, "sugestão", advanced=True, min=500, help=H_MAXCORE),
        ],
    },
    {
        "id": "stda",
        "title": "Estados excitados sTDA",
        "summary": "Espectro de excitações sTDA-xTB (xtb4stda + stda): rápido, para triagem.",
        "status": "available",
        "default_enabled": True,
        "program": "xtb4stda + stda",
        "requires": [["xtb", "dft"]],
        "params": [
            p("geometry", "Geometria de entrada", "select", "xtb", "sugestão", options=[
                opt("xtb", "otimizada por xTB"), opt("dft", "otimizada por DFT")], help=H_GEOMETRY),
            p("method", "Método", "select", "stda", "sugestão", options=[
                opt("stda", "sTDA-xTB"), opt("rpa", "sTD-DFT-xTB", note="resposta completa (-rpa); forças de oscilador melhores, um pouco mais lento"),
                opt("both", "os dois (sTDA e sTD-DFT)", note="mesma função de onda do xtb4stda; gera dois cálculos")],
              help="Aproximação simplificada para estados excitados sobre a função de onda do xTB. sTDA é a mais rápida."),
            p("energy_window", "Janela de excitações (eV)", "number", 7, "sugestão", unit="eV",
              help="Energia máxima das excitações calculadas (-e). 7 eV cobre o UV-Vis com folga."),
            p("triplets", "Calcular tripletos", "toggle", False, "padrão do stda",
              help="Calcula estados tripleto em vez de singleto (-t). Tripletos não aparecem no espectro de absorção."),
            p("threshold_f", "Limiar f da 1ª transição permitida", "number", 0.01, "sugestão", step=0.001, help=H_THRESHOLD),
            p("threads", "Núcleos", "number", 8, "sugestão", advanced=True, min=1, help=H_THREADS),
        ],
    },
    {
        "id": "tddft",
        "title": "Estados excitados TD-DFT",
        "summary": "Estados excitados e espectro de absorção em ORCA.",
        "status": "available",
        "default_enabled": True,
        "program": "ORCA",
        "requires": [["dft", "xtb"]],
        "params": [
            p("geometry", "Geometria de entrada", "select", "dft", "sugestão", options=[
                opt("dft", "otimizada por DFT"), opt("xtb", "otimizada por xTB")], help=H_GEOMETRY),
            p("nroots", "Número de estados", "number", 10, "sugestão", min=1, step=1,
              help="Quantos estados excitados calcular (nroots). Mais estados cobrem mais do espectro e custam mais."),
            p("tda", "Aproximação de Tamm–Dancoff", "toggle", True, "padrão do ORCA",
              help="Simplificação usual do TD-DFT (TDA): mais estável e rápida. Desligue para o TD-DFT completo (RPA)."),
            p("triplets", "Calcular tripletos", "toggle", False, "padrão do ORCA",
              help="Inclui estados tripleto. Úteis para T1 e separação singleto–tripleto; não entram na absorção."),
            p("functional", "Método / funcional", "select", None, None, options=FUNCTIONALS, help=H_FUNCTIONAL),
            p("basis", "Base", "select", DEFAULT_BASIS, DEFAULT_BASIS_SOURCE, options=BASIS_SETS,
              hide_if={"functional": COMPOSITES}, help=H_BASIS),
            p("ri", "Aproximação RI", "select", "RIJCOSX", "sugestão", options=ORCA_RI, help=H_RI),
            p("aux_basis", "Base auxiliar", "select", "none", "padrão do ORCA", options=ORCA_AUX,
              hide_if={"functional": COMPOSITES}, help=H_AUX),
            p("scf", "Convergência SCF", "select", "TightSCF", "sugestão", options=ORCA_SCF, help=H_SCF),
            p("grid", "Grade de integração", "select", "DefGrid2", "padrão do ORCA", options=ORCA_GRID,
              help="Finura da grade numérica do DFT. DefGrid2 é o padrão do ORCA; DefGrid3 é mais fina e mais lenta."),
            p("stability", "Análise de estabilidade do SCF", "toggle", False, "padrão do ORCA", help=H_STAB),
            p(STABILITY_DROP_PARAM, "Retirar a análise de estabilidade quando a saída disser", "textarea", "", None,
              advanced=True, optional=True, show_if={"stability": [True]}, placeholder="uma mensagem literal por linha",
              help=H_STAB_DROP),
            p("orca_mode", "Modo", "select", "tddft", "padrão do ORCA", options=[
                opt("tddft", "TD-DFT / TDA"),
                opt("sTDA", "sTDA sobre o SCF do ORCA", note="aproximação simplificada; custo de sTDA, mesmo SCF do TD-DFT"),
                opt("sTDDFT", "sTD-DFT sobre o SCF do ORCA")],
              help="TD-DFT completo (ou TDA) ou as aproximações simplificadas do próprio ORCA sobre o mesmo SCF."),
            p("ethresh", "Janela de energia (eV)", "number", 7.0, "sugestão", unit="eV", show_if={"orca_mode": ["sTDA", "sTDDFT"]},
              help="EThresh do modo simplificado: energia máxima das configurações."),
            p("nto", "Orbitais naturais de transição", "toggle", False, "padrão do ORCA", show_if={"orca_mode": ["tddft"]},
              help="DoNTO: caráter das excitações (fração no doador e no aceitador; detecta estado de ponta de cadeia)."),
            p("nto_states", "Estados com NTO", "text", "1,2,3", "sugestão", show_if={"orca_mode": ["tddft"], "nto": [True]},
              help="Lista de estados (NTOStates), separados por vírgula."),
            p("nto_thresh", "Limiar dos NTO", "number", 1e-4, "sugestão", advanced=True, show_if={"orca_mode": ["tddft"], "nto": [True]},
              help="NTOThresh: peso mínimo de um par de NTO para ser impresso."),
            p("large_from_n", "Cadeia maior a partir de N", "number", 0, "sugestão", min=0, step=1,
              help="A partir deste N, usa a base e o número de estados da cadeia maior (abaixo). 0 desliga."),
            p("basis_large", "Base da cadeia maior", "select", None, "sugestão", options=BASIS_SETS, optional=True,
              hide_if={"large_from_n": [0, None]}, help="Base usada a partir do N acima (ex.: def2-SVP em N = 3–4, por custo)."),
            p("nroots_large", "Estados da cadeia maior", "number", None, "sugestão", min=1, step=1, optional=True,
              hide_if={"large_from_n": [0, None]}, help="Número de estados a partir do N acima (ex.: 40–60 em N = 3–4)."),
            p("solvation", "Solvatação", "select", "none", "sugestão (gás)", options=ORCA_SOLVATION, help=H_SOLVATION),
            p("solvent", "Solvente", "text", None, None, show_if={"solvation": ["CPCM", "SMD"]}, placeholder="ex.: chloroform",
              suggestions=ORCA_SOLVENTS, help=H_SOLVENT),
            p("charge", "Carga", "number", 0, "sugestão", step=1, help=H_CHARGE),
            p("multiplicity", "Multiplicidade", "number", 1, "sugestão", min=1, step=1, help=H_MULT),
            p("threshold_f", "Limiar f da 1ª transição permitida", "number", 0.01, "sugestão", step=0.001, advanced=True, help=H_THRESHOLD),
            p("extra_keywords", "Palavras-chave extras (!)", "text", "", None, advanced=True, optional=True,
              placeholder="ex.: DefGrid3", help=H_EXTRA_KW),
            p("extra_blocks", "Blocos extras (%)", "textarea", "", None, advanced=True, optional=True,
              placeholder="%scf\n  MaxIter 300\nend", help=H_EXTRA_BLOCKS),
            p("nprocs", "Núcleos", "number", 4, "sugestão", advanced=True, min=1, help=H_NPROCS),
            p("maxcore", "Memória por núcleo (MB)", "number", 2000, "sugestão", advanced=True, min=500, help=H_MAXCORE),
        ],
    },
    {
        "id": "md",
        "title": "Dinâmica molecular",
        "summary": "Dinâmica de uma cadeia com o xtb (GFN-FF ou GFN-xTB): flexibilidade e conformações.",
        "status": "available",
        "default_enabled": False,
        "program": "xtb",
        "requires": [["xtb", "ff"]],
        "params": [
            p("geometry", "Geometria de partida", "select", "xtb", "sugestão", options=[
                opt("xtb", "otimizada por xTB"), opt("ff", "campo de força")], help=H_GEOMETRY),
            p("engine", "Modelo de forças", "select", "gfnff", "sugestão", options=[
                opt("gfnff", "GFN-FF", note="campo de força; indicado para cadeias longas e tempos maiores"),
                opt("gfn2", "GFN2-xTB", note="quântico semiempírico; bem mais lento, para cadeias curtas"),
                opt("gfn1", "GFN1-xTB", note="quântico semiempírico; alternativa ao GFN2")],
              help="De onde vêm as forças entre os átomos durante a dinâmica. GFN-FF é rápido; GFN2-xTB é mais fiel e muito mais caro."),
            p("temperature", "Temperatura (K)", "number", 298.15, "padrão do xtb", unit="K", min=1,
              help="Temperatura do termostato. 298,15 K = ambiente; temperaturas maiores exploram mais conformações."),
            p("time_ps", "Duração (ps)", "number", 50, "padrão do xtb", unit="ps", min=0.1,
              help="Tempo total simulado, em picossegundos. 50 ps mostra torções locais; dobras de cadeia pedem centenas de ps."),
            p("step_fs", "Passo de tempo (fs)", "number", 4, "padrão do xtb", unit="fs", min=0.1, max=10,
              help="Intervalo entre passos. 4 fs só é estável com SHAKE em todas as ligações e massa de H aumentada; sem isso use 1 fs ou menos."),
            p("dump_fs", "Gravar a cada (fs)", "number", 50, "padrão do xtb", unit="fs", min=1,
              help="Intervalo entre os quadros gravados na trajetória (xtb.trj)."),
            p("nvt", "Termostato (NVT)", "toggle", True, "padrão do xtb",
              help="Mantém a temperatura média (ensemble NVT). Desligado = energia constante (NVE)."),
            p("shake", "Restrição de ligações (SHAKE)", "select", "2", "padrão do xtb", options=[
                opt("2", "todas as ligações"), opt("1", "só ligações com H"), opt("0", "desligado")],
              help="Congela o comprimento das ligações para permitir passo de tempo maior."),
            p("hmass", "Massa dos hidrogênios (u)", "number", 4, "padrão do xtb", min=1, max=10, advanced=True,
              help="Aumentar a massa do H (padrão 4) desacelera as vibrações X–H e permite passo de 4 fs. Use 1 para a massa real."),
            p("solvation", "Solvatação implícita", "select", "none", "sugestão", options=[
                opt("none", "gás (sem solvente)"), opt("alpb", "ALPB"), opt("gbsa", "GBSA", note="lista menor de solventes que o ALPB")],
              help="Solvente implícito durante a dinâmica. Em vácuo a cadeia tende a colapsar sobre si mesma."),
            p("solvent", "Solvente", "text", None, None, show_if={"solvation": ["alpb", "gbsa"]}, placeholder="ex.: chloroform",
              suggestions=XTB_SOLVENTS, help=H_SOLVENT),
            p("charge", "Carga", "number", 0, "sugestão", step=1, help=H_CHARGE),
            p("uhf", "Elétrons desemparelhados", "number", 0, "sugestão", min=0, step=1, advanced=True,
              help="Número de elétrons desemparelhados (--uhf). Camada fechada: 0."),
            p("threads", "Núcleos", "number", 8, "sugestão", advanced=True, min=1, help=H_THREADS),
        ],
        "notes": ["Uma cadeia por vez, em vácuo ou solvente implícito. Dinâmica clássica de várias cadeias em caixa "
                  "(GROMACS, OpenMM, LAMMPS) não faz parte desta versão."],
    },
    {
        "id": "scan",
        "title": "Varredura torsional do dímero",
        "summary": "Diedro entre as duas unidades do dímero (N = 2) de 0° a 180°, otimizando o resto: decide anti ou syn por tipo de ligação.",
        "status": "available",
        "default_enabled": False,
        "program": "xtb",
        "requires": [["ff"]],
        "params": [
            p("method", "Método", "select", "gfn2", "sugestão", options=[
                opt("gfn2", "GFN2-xTB"), opt("gfnff", "GFN-FF", note="para comparar a curva do GFN-FF com a do GFN2 antes de usar dinâmica")],
              help="Hamiltoniano da varredura. O mínimo da curva decide a partida anti ou syn da tabela de ligações."),
            p("opt_level", "Nível de otimização em cada ponto", "select", "normal", "padrão do xtb", options=[
                opt(x) for x in ("loose", "normal", "tight")],
              help="Critério da otimização do resto da molécula em cada ponto da varredura."),
            p("charge", "Carga", "number", 0, "sugestão", step=1, help=H_CHARGE),
            p("uhf", "Elétrons desemparelhados", "number", 0, "sugestão", min=0, step=1, advanced=True,
              help="Número de elétrons desemparelhados (--uhf). Camada fechada: 0."),
            p("etemp", "Temperatura eletrônica (K)", "number", 300, "padrão do xtb", advanced=True, unit="K",
              help="Temperatura eletrônica do xtb (--etemp)."),
            p("iterations", "Máx. iterações SCC", "number", 250, "padrão do xtb", advanced=True,
              help="Limite de iterações do ciclo autoconsistente (--iterations)."),
            p("force_constant", "Constante de força da restrição", "number", 0.5, "sugestão", step=0.05, advanced=True,
              help="Força da restrição harmônica no diedro (unidades do xtb)."),
            p("start_deg", "Diedro inicial (°)", "number", 0.0, "sugestão", advanced=True, help="Início da varredura (syn plano = 0°)."),
            p("end_deg", "Diedro final (°)", "number", 180.0, "sugestão", advanced=True, help="Fim da varredura (anti plano = 180°)."),
            p("steps", "Pontos", "number", 19, "sugestão", min=3, step=1, advanced=True, help="19 pontos = passo de 10°."),
            p("threads", "Núcleos", "number", 4, "sugestão", advanced=True, min=1, help=H_THREADS),
            p("branch_switch_deg", "Troca de ramo: limite de variação das outras torções (°)", "number", 0.0, "sugestão",
              min=0, max=180, advanced=True, unit="°",
              help="Ao ler o resultado: um ponto em que outra torção do esqueleto andou mais que isso, em relação à "
                   "partida da varredura, conta como troca de ramo. 0 = desligado (só a troca de lado do plano conta)."),
            p("branch_sign_band_deg", "Troca de ramo: faixa plana (°)", "number", 5.0, "sugestão", min=0, max=90,
              advanced=True, unit="°",
              help="Ao ler o resultado: torção a até isso de 0° ou de 180° não tem lado; passar de um lado ao outro do plano só "
                   "conta fora dessa faixa."),
            p("boltzmann_T_K", "Temperatura da média térmica (K)", "number", 298.15, "sugestão", min=1, advanced=True,
              unit="K", help="Ao ler o resultado: média de Boltzmann de |φ| sobre os pontos, só quando todos estão no mesmo ramo."),
        ],
        "notes": ["Precisa da construção por unidades (o PolyCalc sabe quais átomos formam o diedro entre as unidades). "
                  "A sintaxe dos blocos $constrain e $scan segue a documentação do xtb; confira o primeiro resultado."],
    },
    {
        "id": "device",
        "title": "Multiescala: dispositivo",
        "summary": "Arquitetura, aceitador, camadas e pixel (alimenta o Lumerical).",
        "status": "hidden",
        "default_enabled": False,
        "params": [
            p("architecture", "Arquitetura", "select", "conventional", "sugestão", options=[
                opt("conventional", "convencional"), opt("inverted", "invertida")]),
            p("acceptor", "Aceitador", "select", None, None, options=[
                opt("Y6"), opt("L8-BO"), opt("BTP-eC9"), opt("IT-4F"), opt("ITIC"), opt("PC71BM"), opt("PC61BM"),
                opt("outro")]),
            p("da_ratio", "Proporção D:A (massa)", "text", None, None, placeholder="ex.: 1:1.2"),
            p("layers", "Camadas (de onde a luz entra até o eletrodo de topo)", "layers", None, None),
            p("annealing_temp", "Recozimento (°C)", "number", None, None, unit="°C"),
            p("annealing_time", "Tempo de recozimento (min)", "number", None, None, unit="min"),
            p("pixel_area", "Área do pixel (mm²)", "number", None, None, unit="mm²"),
        ],
    },
    {
        "id": "lumerical",
        "title": "Lumerical FDTD",
        "summary": "Absorção do empilhamento e Jsc máximo sob AM1.5G e LEDs (gera script .lsf).",
        "status": "hidden",
        "default_enabled": False,
        "program": "Ansys Lumerical FDTD",
        "requires": [["device"]],
        "params": [
            p("dimension", "Simulação", "select", "2D", "sugestão", options=[opt("2D"), opt("3D")]),
            p("sources", "Espectros de iluminação", "chips-multi", ["AM1.5G"], "sugestão", options=[
                opt("AM1.5G"), opt("LED-2700K"), opt("LED-4000K"), opt("LED-6500K"), opt("custom", "arquivo próprio")]),
            p("spectrum_dir", "Pasta com os espectros (W·m⁻²·nm⁻¹)", "text", None, None, placeholder="/caminho/espectros/"),
            p("wl_min", "λ mínimo (nm)", "number", 300, "sugestão", unit="nm"),
            p("wl_max", "λ máximo (nm)", "number", 1100, "sugestão", unit="nm"),
            p("n_freq", "Pontos de frequência", "number", 200, "sugestão", advanced=True),
            p("mesh_accuracy", "Precisão da malha", "number", 2, "padrão do Lumerical", min=1, max=8, advanced=True),
            p("sim_time_fs", "Tempo de simulação (fs)", "number", 1000, "padrão do Lumerical", advanced=True),
        ],
    },
]

DEFAULT_LAYERS = {
    "conventional": [
        {"role": "substrato", "material": "SiO2 (Glass) - Palik", "thickness_nm": None, "nk": "db"},
        {"role": "anodo", "material": "ITO", "thickness_nm": None, "nk": "file"},
        {"role": "HTL", "material": "PEDOT:PSS", "thickness_nm": None, "nk": "file"},
        {"role": "ativa", "material": "doador:aceitador", "thickness_nm": None, "nk": "file"},
        {"role": "ETL", "material": "PDINN", "thickness_nm": None, "nk": "file"},
        {"role": "catodo", "material": "Ag (Silver) - CRC", "thickness_nm": None, "nk": "db"},
    ],
    "inverted": [
        {"role": "substrato", "material": "SiO2 (Glass) - Palik", "thickness_nm": None, "nk": "db"},
        {"role": "catodo", "material": "ITO", "thickness_nm": None, "nk": "file"},
        {"role": "ETL", "material": "ZnO", "thickness_nm": None, "nk": "file"},
        {"role": "ativa", "material": "doador:aceitador", "thickness_nm": None, "nk": "file"},
        {"role": "HTL", "material": "MoO3", "thickness_nm": None, "nk": "file"},
        {"role": "anodo", "material": "Ag (Silver) - CRC", "thickness_nm": None, "nk": "db"},
    ],
}

STAGE_ORDER = [s["id"] for s in STAGES]
STAGES_BY_ID = {s["id"]: s for s in STAGES}


def schema() -> dict:
    """O que a tela mostra: as etapas não ocultas, na ordem de execução."""
    return {"stages": deepcopy([s for s in STAGES if s["status"] != "hidden"]), "default_layers": deepcopy(DEFAULT_LAYERS)}


def _visible(param: dict, values: dict) -> bool:
    hide = param.get("hide_if")
    if hide and any(values.get(k) in blocked for k, blocked in hide.items()):
        return False
    cond = param.get("show_if")
    if not cond:
        return True
    return all(values.get(k) in allowed for k, allowed in cond.items())


# O que baixar do cluster ao terminar (E16): o padrão é o menor, porque o PC da estação não comporta os arquivos completos.
FETCH_LEVELS = ("summary", "important", "full")
FETCH_DEFAULT = "summary"


def default_config() -> dict:
    stages: dict[str, dict] = {}
    for stage in STAGES:
        stages[stage["id"]] = {
            "enabled": bool(stage.get("always_on") or stage.get("default_enabled")),
            "params": {prm["key"]: deepcopy(prm["default"]) for prm in stage["params"]},
        }
    stages["device"]["params"]["layers"] = deepcopy(DEFAULT_LAYERS["conventional"])
    return {"stages": stages, "fetch": FETCH_DEFAULT}


SCAN_READING_KEYS = ("branch_switch_deg", "branch_sign_band_deg", "boltzmann_T_K")


def _scan_reading_errors(title: str, params: list[dict], values: dict) -> list[str]:
    """Os parâmetros da leitura da varredura (troca de ramo e média térmica) são números dentro da faixa."""
    errors = []
    for prm in params:
        if prm["key"] not in SCAN_READING_KEYS or values.get(prm["key"]) in (None, ""):
            continue
        value = values[prm["key"]]
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        if not ok or value < prm.get("min", -math.inf) or value > prm.get("max", math.inf):
            limits = f"de {prm['min']:g}" + (f" a {prm['max']:g}" if "max" in prm else " para cima")
            errors.append(f"{title}: '{prm['label']}' precisa ser um número {limits}.")
    return errors


def validate_config(config: dict) -> tuple[dict, list[str], list[str]]:
    """Completa padrões e devolve (config normalizada, erros, avisos)."""

    errors: list[str] = []
    warnings: list[str] = []
    normalized = default_config()
    incoming = (config or {}).get("stages", {})
    provenance = (config or {}).get("provenance")
    if isinstance(provenance, dict):  # ex.: SHA-256 do CSV de SMILES congelado (estágio 0); só texto e números
        normalized["provenance"] = {str(k)[:64]: v for k, v in provenance.items() if isinstance(v, (str, int, float))}
    fetch = (config or {}).get("fetch", FETCH_DEFAULT)
    if fetch not in FETCH_LEVELS:
        errors.append(f"Nível de extração desconhecido: {fetch}.")
    else:
        normalized["fetch"] = fetch
    for stage in STAGES:
        sid = stage["id"]
        got = incoming.get(sid, {})
        target = normalized["stages"][sid]
        if "enabled" in got and not stage.get("always_on") and stage["status"] != "hidden":
            target["enabled"] = bool(got["enabled"])  # etapa oculta (multiescala, Lumerical) nunca liga nesta versão
        for prm in stage["params"]:
            if prm["key"] in got.get("params", {}):
                target["params"][prm["key"]] = got["params"][prm["key"]]
        # DFT de ponto único não tem funcional padrão: um padrão de otimização (ex.: método 3c) não vale para ele.
        if sid == "dft" and target["params"].get("task") == "SP" and "functional" not in got.get("params", {}):
            target["params"]["functional"] = None

    enabled = {sid for sid, st in normalized["stages"].items() if st["enabled"]}
    for stage in STAGES:
        sid = stage["id"]
        if sid not in enabled:
            continue
        values = normalized["stages"][sid]["params"]
        for group in stage.get("requires", []):
            if not enabled.intersection(group):
                names = " ou ".join(STAGES_BY_ID[g]["title"] for g in group)
                errors.append(f"{stage['title']} depende de: {names}.")
        for prm in stage["params"]:
            if not _visible(prm, values):
                continue
            value = values.get(prm["key"])
            empty = value is None or value == "" or value == [] or (
                isinstance(value, list) and any(v is None or v == "" for v in value))
            # Etapas em desenvolvimento só registram o que foi preenchido (o dispositivo
            # tem validação própria abaixo quando alimenta o Lumerical).
            if (empty and prm["source"] is None and prm["type"] != "toggle"
                    and prm["key"] != "extra_args" and not prm.get("optional")):
                errors.append(f"{stage['title']}: informe '{prm['label']}'.")
            if prm["type"] == "select" and value is not None:
                option = next((o for o in prm["options"] if o["value"] == value), None)
                if option is None:
                    errors.append(f"{stage['title']}: valor inválido para '{prm['label']}': {value}.")
                elif not option["available"]:
                    errors.append(f"{stage['title']}: '{option['label']}' ainda não está disponível ({option['note']}).")
            if prm["key"] == "extra_args" and value:
                try:
                    shlex.split(value)
                except ValueError:
                    errors.append(f"{stage['title']}: '{prm['label']}' tem aspas sem fechar.")
            if prm["source"] == "sugestão" and value == prm["default"]:
                pass  # registrado no manifesto como 'sugestão'
        # regras específicas
        if sid == "dft" and values.get("task") == "SP" and not values.get("functional"):
            errors.append("DFT (ponto único): escolha o método/funcional — não há padrão para single point.")
        if sid == "stda" and values.get("geometry") not in enabled:
            errors.append(f"sTDA usa geometria '{values.get('geometry')}', mas essa etapa está desligada.")
        if sid in ("dft", "dftb", "md") and values.get("geometry") not in enabled:
            errors.append(f"{stage['title']} usa geometria '{values.get('geometry')}', mas essa etapa está desligada.")
        if sid == "tddft" and values.get("geometry") not in enabled:
            errors.append(f"TD-DFT usa geometria '{values.get('geometry')}', mas essa etapa está desligada.")
        if sid == "dft" and values.get("geometry") == "xtb" and values.get("task") == "SP":
            pass
        if sid == "scan":
            errors.extend(_scan_reading_errors(stage["title"], stage["params"], values))
        if sid in ("dft", "tddft") and values.get("stability") and (bad := drop_message_errors(values.get(STABILITY_DROP_PARAM))):
            errors.append(f"{stage['title']}: na lista de mensagens que retiram a análise de estabilidade, "
                          f"{'; '.join(bad)}.")
        if sid == "ff" and values.get("builder") == "units" and values.get("dihedral") == "tabela":
            try:
                table = json.loads(values.get("dihedral_table") or "{}")
                if not isinstance(table, dict) or any(str(v).lower() not in ("anti", "syn") for v in table.values()):
                    raise ValueError
            except ValueError:
                errors.append("Pré-otimização: a tabela de ligações precisa ser JSON {\"tipo\": \"anti\" ou \"syn\"}.")
        if sid == "xtb" and values.get("vipea_solvents"):
            bad = [x for x in str(values["vipea_solvents"]).split(",") if x.strip() and x.strip().lower() not in XTB_SOLVENTS]
            if bad:
                errors.append(f"xTB: solvente ALPB desconhecido para o IP/EA: {', '.join(b.strip() for b in bad)}.")
        if sid == "xtb" and values.get("method") == "gxtb_tblite" and values.get("vipea"):
            warnings.append("g-xTB (xtb --gxtb): sem IP/EA verticais; o --vipea do xtb não foi validado com o g-xTB.")
        if sid == "xtb" and values.get("method") == "gxtb":
            warnings.append("g-xTB: gradiente numérico (lento) e binário só para Linux; a otimização usa 'xtb --driver'.")
        if sid == "md" and values.get("step_fs", 0) > 2 and values.get("shake") != "2":
            warnings.append("Dinâmica molecular: passo acima de 2 fs só é estável com SHAKE em todas as ligações.")
        if sid == "device" and "lumerical" in enabled:
            layers = values.get("layers") or []
            if not values.get("pixel_area"):
                warnings.append("Dispositivo: sem área do pixel, o script reporta só densidade de corrente (mA/cm²).")
            if not any(l.get("role") == "ativa" for l in layers):
                errors.append("Dispositivo: inclua uma camada 'ativa'.")
            for i, layer in enumerate(layers):
                if layer.get("role") != "substrato" and not layer.get("thickness_nm"):
                    errors.append(f"Dispositivo: informe a espessura da camada {i + 1} ({layer.get('role')}).")
                if layer.get("nk") == "file" and not layer.get("nk_file"):
                    errors.append(f"Dispositivo: informe o arquivo n,k da camada {i + 1} ({layer.get('material')}).")
    if not normalized["stages"]["oligomer"]["params"]["n_units"]:
        errors.append("Escolha ao menos um valor de N.")
    elif _both_patterns(normalized) and max(int(n) for n in normalized["stages"]["oligomer"]["params"]["n_units"]) < 2:
        errors.append("Pré-otimização: os dois padrões (anti e syn) precisam de algum N a partir de 2. Com N = 1 não há "
                      "ligação entre unidades, e nenhum padrão teria cálculo. Inclua um N a partir de 2 ou escolha anti ou syn.")
    ff = normalized["stages"]["ff"]["params"]
    if _both_patterns(normalized) and ff.get("rotate_second") is True and ff.get("method") == "GAFF":
        errors.append("Pré-otimização: «Girar só o diedro na segunda conformação» precisa da construção por unidades, que o "
                      "GAFF não faz. Desligue a opção ou escolha outro campo de força.")
    return normalized, errors, warnings


def _both_patterns(config: dict) -> bool:
    from .patterns import requested

    return bool(requested(config))


def parameter_sources(config: dict) -> list[dict]:
    """Lista, para o manifesto, de onde veio cada valor efetivamente usado."""

    rows = []
    for stage in STAGES:
        st = config["stages"][stage["id"]]
        if not st["enabled"]:
            continue
        for prm in stage["params"]:
            if not _visible(prm, st["params"]):
                continue
            value = st["params"].get(prm["key"])
            origin = prm["source"] if value == prm["default"] else "escolha do usuário"
            rows.append({"stage": stage["id"], "param": prm["key"], "value": value, "origin": origin or "escolha do usuário"})
    return rows
