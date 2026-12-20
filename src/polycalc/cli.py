"""Linha de comando do PolyCalc.

    polycalc serve [--host 127.0.0.1] [--port 8765] [--home ./polycalc_data]
    polycalc check            # verifica RDKit/Mordred, versões e programas deste computador
    polycalc db upgrade       # atualiza o banco (com backup, no SQLite)
    polycalc timing scan PASTA   # lê os tempos de parede das saídas de uma pasta (base da estimativa)
    polycalc user reset-password NOME   # redefine a senha de um pesquisador (pede a nova duas vezes)
    polycalc limpar-retornos [--apagar]   # pastas de retorno (.zip extraídos) que nenhum cálculo usa e quanto liberam
    polycalc auditar-identidade PASTA [--unidade C4H2S --terminais H2] [--saida rel.csv]   # fórmula esperada × obtida
    polycalc casar-geometria ALVO PASTA [--tol-A 1e-5] [--saida rel.csv]   # que saída tem esta geometria (conteúdo)
    polycalc mesma-funcao-de-onda ALVO PASTA [--tol-E-Eh X] [--tol-E-iter-Eh Z] --tol-orb-eV Y [--saida rel.csv]   # SCF de referência × alvo
    polycalc ligar-estabilidade ESTAB ALVO --receita estab.inp [--tol-A 1e-5] [--ignorar PALAVRA]   # veredito × alvo (conteúdo)
    polycalc conferir-celulas MANIFESTO.json [--tol-A X] [--saida rel.csv]   # geometria de cada célula × referência do nível
    polycalc manifesto-termino PASTA... [--saida M.json]   # prova de término por cálculo (linha, stderr, código, SHA-256)
    polycalc recontar PASTA... --antes M.json [--saida novo.json]   # recontagem do conjunto: antes × depois
    polycalc manifesto-tempo PASTA... [--saida T.json]   # tempo de parede, tentativas, núcleos e máquina por cálculo
    polycalc validar-bandeiras ARQ.csv --coluna C [--coluna D]   # bandeira vazia é erro
    polycalc lista-si SI.md|.tex|.docx [--principal TEXTO ...] [--formato md|tex] [--saida LISTA]   # conteúdo da SI + refs
    polycalc marcadores ARQ... [--raiz PASTA] [--hoje AAAA-MM-DD]   # [vira X quando <condição>] já vencidos
    polycalc portao status|referencia|esquecer   # portão de reprodutibilidade (job 0 antes do 1º lote num perfil)
    polycalc estudo …         # fluxo de um estudo sem a interface (criar, importar, pacote, saídas, exportar)
"""

from __future__ import annotations

import argparse
import os
import sys


LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def serve_warnings(host: str) -> list[str]:
    if host in LOOPBACK:
        return []
    return [f"Aviso: com --host {host}, o PolyCalc ficará acessível na rede, sem senha. "
            "Use só em rede confiável e acesse pelo endereço exato informado em --host."]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="polycalc", description="PolyCalc — modelagem computacional de polímeros")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="inicia a interface web e a API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--home", default=None, help="diretório de dados (padrão: ./polycalc_data)")
    serve.add_argument("--reload", action="store_true")

    sub.add_parser("check", help="verifica dependências científicas")

    user_cmd = sub.add_parser("user", help="pesquisadores")
    user_sub = user_cmd.add_subparsers(dest="user_command", required=True)
    reset = user_sub.add_parser("reset-password", help="define uma senha nova para um pesquisador")
    reset.add_argument("name", help="nome do pesquisador, como aparece na tela de entrada")
    maint = user_sub.add_parser("maintainer", help="marca quem mantém o PolyCalc (pode atualizar o programa pela tela)")
    maint.add_argument("name", help="nome do pesquisador, como aparece na tela de entrada")
    maint.add_argument("--remove", action="store_true", help="tira a marcação")

    timing_cmd = sub.add_parser("timing", help="tempos de cálculo (base da estimativa)")
    timing_sub = timing_cmd.add_subparsers(dest="timing_command", required=True)
    scan = timing_sub.add_parser("scan", help="lê os tempos das saídas (ORCA, xtb) de uma pasta")
    scan.add_argument("folder")
    bench = timing_sub.add_parser("import-csv", help="importa uma tabela de benchmark (Functional, Basis, N_Atoms, Wall_Time_s...)")
    bench.add_argument("csv")

    export = sub.add_parser("export-geometries", help="junta as geometrias otimizadas de um pacote em xtbopt/ e dftopt/")
    export.add_argument("package", help="pasta do pacote do pipeline")
    export.add_argument("dest", help="pasta de destino")

    db_cmd = sub.add_parser("db", help="banco de dados")
    db_sub = db_cmd.add_subparsers(dest="db_command", required=True)
    db_sub.add_parser("upgrade", help="atualiza o banco para a versão desta instalação")

    limpar = sub.add_parser("limpar-retornos", help="pastas de retorno (.zip extraídos) que nenhum cálculo usa")
    limpar.add_argument("--apagar", action="store_true", help="apaga de fato (sem isto, só mostra quanto liberaria)")
    limpar.add_argument("--home", default=None, help="diretório de dados do PolyCalc")

    presets_cmd = sub.add_parser("presets", help="pacote de padrões do laboratório (fora do git)")
    presets_sub = presets_cmd.add_subparsers(dest="presets_command", required=True)
    presets_sub.add_parser("status", help="mostra qual pacote de padrões está ativo")
    p_install = presets_sub.add_parser("install", help="valida e instala o pacote de padrões do laboratório")
    p_install.add_argument("file", help="presets.json levado ao PC (pen drive ou scp)")

    portao = sub.add_parser("portao", help="portão de reprodutibilidade: job 0 antes do primeiro lote num perfil")
    portao_sub = portao.add_subparsers(dest="portao_command", required=True)
    pt_status = portao_sub.add_parser("status", help="referência instalada, o que ela cobre e perfis já aprovados")
    pt_ref = portao_sub.add_parser("referencia", help="instala a referência a partir de uma entrada e saída do ORCA")
    pt_ref.add_argument("--entrada", required=True, help="entrada do ORCA (.inp, coordenadas dentro do arquivo)")
    pt_ref.add_argument("--saida", required=True, help="saída do ORCA já conferida do mesmo cálculo")
    pt_ref.add_argument("--tol-energia", type=float, default=None, help="tolerância de energia (Eh; padrão 1e-5)")
    pt_ref.add_argument("--tol-rmsd", type=float, default=None, help="tolerância de RMSD (Å; padrão 0,01)")
    pt_ref.add_argument("--tol-freq", type=float, default=None, help="tolerância de frequência (cm⁻¹; padrão 2)")
    pt_ref.add_argument("--descricao", default=None, help="texto curto que identifica a referência")
    pt_ref.add_argument("--substituir", action="store_true", help="troca a referência já instalada")
    pt_forget = portao_sub.add_parser("esquecer", help="tira perfis do registro: o próximo lote roda o job 0 de novo")
    pt_forget.add_argument("--perfil", default=None, help="só este perfil (sem isto: todos)")
    for p in (pt_status, pt_ref, pt_forget):
        p.add_argument("--home", default=None, help="diretório de dados do PolyCalc")

    val = sub.add_parser("validar-smiles", help="estágio 0: confere o CSV de SMILES antes de qualquer cálculo")
    val.add_argument("csv", help="CSV com mol_name, smiles_F* e (opcional) smiles_T*")
    val.add_argument("--saida", default=None, help="relatório CSV (padrão: <csv>_estagio0.csv ao lado do arquivo)")

    ident = sub.add_parser("auditar-identidade",
                           help="confere, só lendo, a fórmula esperada × a do arquivo de saída numa pasta de resultados")
    ident.add_argument("pasta", help="pacote do PolyCalc (com manifest.json) ou pasta com vários pacotes")
    ident.add_argument("--unidade", default=None, help="fórmula da unidade de repetição (ex.: C4H2S); sem ela, usa o "
                       "manifest.json")
    ident.add_argument("--terminais", default=None, help="soma dos dois terminais (ex.: H2), junto com --unidade")
    ident.add_argument("--saida", default=None, help="relatório CSV, fora da pasta auditada (padrão: só na tela)")

    casar = sub.add_parser("casar-geometria",
                           help="procura, só lendo, as saídas de uma pasta com a mesma geometria do alvo (pelo "
                                "conteúdo: mesmos átomos na mesma ordem e desvio máximo, não pelo nome)")
    casar.add_argument("alvo", help="geometria a procurar: .xyz ou saída do ORCA (.out, usa a última geometria)")
    casar.add_argument("pasta", help="pasta onde procurar (.xyz e .out, em todas as subpastas)")
    casar.add_argument("--tol-A", type=float, default=None, dest="tol_A",
                       help="desvio máximo por coordenada, em Å (padrão 1e-5; nunca abaixo do arredondamento das "
                            "casas impressas)")
    casar.add_argument("--saida", default=None, help="relatório CSV, fora da pasta procurada (padrão: só na tela)")

    wfn = sub.add_parser("mesma-funcao-de-onda",
                         help="confere, só lendo, se o estado fundamental de uma saída do ORCA é o mesmo das outras "
                              "saídas da pasta (energia SCF e energias orbitais), comparando primeiro com a que "
                              "partiu do zero")
    wfn.add_argument("alvo", help="saída do ORCA a conferir (ex.: o cálculo de estados excitados)")
    wfn.add_argument("pasta", help="pasta da mesma cadeia (todas as subpastas; .out do ORCA)")
    wfn.add_argument("--tol-E-Eh", type=float, default=None, dest="tol_E_Eh",
                     help="diferença máxima da energia SCF total, em Eh (sem padrão; esta, --tol-E-iter-Eh ou as duas)")
    wfn.add_argument("--tol-E-iter-Eh", type=float, default=None, dest="tol_E_iter_Eh",
                     help="diferença máxima da energia da última iteração do SCF, sem a reintegração pós-SCF, em Eh "
                          "(sem padrão)")
    wfn.add_argument("--tol-orb-eV", type=float, required=True, dest="tol_orb_eV",
                     help="diferença máxima de cada energia orbital, em eV (obrigatória, sem padrão)")
    wfn.add_argument("--tol-A", type=float, default=None, dest="tol_A",
                     help="desvio máximo por coordenada, em Å, na lista de mesma geometria da marca de estabilidade "
                          "(padrão o do casar-geometria)")
    wfn.add_argument("--saida", default=None, help="relatório CSV, fora da pasta procurada (padrão: só na tela)")

    lig = sub.add_parser("ligar-estabilidade",
                         help="liga, só lendo, o veredito de uma análise de estabilidade do SCF ao cálculo-alvo pelo "
                              "conteúdo (eco da entrada × receita, geometria e versão do ORCA), nunca pelo nome da "
                              "pasta")
    lig.add_argument("estabilidade", help="saída do ORCA com a análise de estabilidade (STABPerform)")
    lig.add_argument("alvo", help="saída do ORCA do cálculo a que o veredito deve valer")
    lig.add_argument("--receita", required=True,
                     help="entrada esperada da análise (.inp); a geometria dela não conta (obrigatória)")
    lig.add_argument("--tol-A", type=float, default=None, dest="tol_A",
                     help="desvio máximo por coordenada entre as geometrias, em Å (padrão o do casar-geometria)")
    lig.add_argument("--ignorar", action="append", default=[], metavar="PALAVRA",
                     help="palavra-chave (ou %%bloco) que pode diferir entre o eco e a receita; repita para várias "
                          "(PALn, %%pal e %%maxcore já são ignorados)")

    cel = sub.add_parser("conferir-celulas",
                         help="confere, só lendo, a geometria das saídas de cada célula (sistema × nível × método) "
                              "contra a referência declarada para o nível e entre as cópias; célula que não bate sai "
                              "sinalizada, sem marca")
    cel.add_argument("manifesto", help="JSON com tol_A, niveis {nível: {referencia}} e celulas [{sistema, nivel, "
                     "metodo, saidas, marca}]")
    cel.add_argument("--tol-A", type=float, default=None, dest="tol_A",
                     help="desvio máximo por coordenada, em Å; troca o tol_A geral do manifesto (o de um nível vale "
                          "mais). Sem padrão: sem tolerância declarada, nada é conferido")
    cel.add_argument("--saida", default=None, help="relatório CSV por célula (padrão: só na tela)")

    mt = sub.add_parser("manifesto-termino",
                        help="prova de término de cada cálculo de um conjunto de pacotes (linha literal da saída com "
                             "arquivo:linha, stderr, código de saída, SHA-256 de cada arquivo); só lê")
    mt.add_argument("pastas", nargs="+", metavar="PASTA", help="pasta de um pacote (com <molécula>/<etapa>)")
    mt.add_argument("--saida", default=None, help="grava o manifesto em JSON (padrão: só a contagem na tela)")
    rc = sub.add_parser("recontar",
                        help="refaz o manifesto de término do conjunto com as mesmas funções e compara com o anterior")
    rc.add_argument("pastas", nargs="+", metavar="PASTA", help="pastas dos pacotes do conjunto, já com o item novo")
    rc.add_argument("--antes", required=True, help="manifesto anterior (JSON do manifesto-termino ou do recontar)")
    rc.add_argument("--saida", default=None, help="grava o manifesto novo em JSON")
    mtt = sub.add_parser("manifesto-tempo",
                         help="tempo de parede de cada cálculo de um conjunto de pacotes, lido da saída do programa "
                              "(arquivo:linha), com a soma das tentativas, os núcleos, a máquina e os temporários; só lê")
    mtt.add_argument("pastas", nargs="+", metavar="PASTA", help="pasta de um pacote (com <molécula>/<etapa>)")
    mtt.add_argument("--saida", default=None, help="grava o manifesto em JSON (padrão: só a contagem na tela)")
    vb = sub.add_parser("validar-bandeiras",
                        help="confere as colunas de bandeira de um CSV: vazio ou valor fora de sim/não é erro")
    vb.add_argument("arquivo", help="tabela CSV")
    vb.add_argument("--coluna", action="append", required=True, metavar="NOME",
                    help="coluna de bandeira (convergiu, ajustavel, marcado...); repita para várias")

    lsi = sub.add_parser("lista-si",
                         help="lista de conteúdo do material suplementar (títulos de seção, legendas de tabela e figura) "
                              "e checagem das referências cruzadas; lê Markdown, LaTeX ou .docx, só lê")
    lsi.add_argument("si", help="material suplementar (.md, .tex ou .docx)")
    lsi.add_argument("--principal", action="append", default=[], metavar="TEXTO",
                     help="texto principal (.md, .tex ou .docx); repita se for mais de um arquivo. Com ele, também "
                          "confere legendas nunca citadas e se a última tabela/figura citada é a última legenda")
    lsi.add_argument("--formato", choices=("md", "tex"), default="md", help="formato da lista (padrão md)")
    lsi.add_argument("--saida", default=None, help="grava a lista neste arquivo (padrão: só na tela); nunca .docx")
    mk = sub.add_parser("marcadores",
                        help="acha marcadores [vira X quando <condição>] cuja condição já vale (vencidos); só lê")
    mk.add_argument("arquivos", nargs="+", metavar="ARQ", help="manuscrito (.md, .tex ou .docx)")
    mk.add_argument("--raiz", default=None,
                    help="pasta de onde partem os caminhos de contagem(...) e existe(...) (padrão: a pasta de cada "
                         "arquivo); nada fora dela conta")
    mk.add_argument("--hoje", default=None, metavar="AAAA-MM-DD", help="data usada em data <op> ... (padrão: hoje)")

    e7 = sub.add_parser("estagio7", help="estágio 7: espectro alargado, descritores, J do LED, extrapolação e calibração")
    e7.add_argument("projeto", help="código PRJ-… do projeto")
    e7.add_argument("--saida", required=True, help="pasta onde ficam as quatro tabelas CSV")
    e7.add_argument("--fwhm", type=float, default=0.40, help="largura das gaussianas em eV (padrão 0,40)")
    e7.add_argument("--fonte", action="append", default=[], metavar="NOME=arquivo.csv",
                    help="espectro de uma fonte (λ em nm, irradiância espectral); repita para LED 2700 K, AM1.5G etc.")
    e7.add_argument("--fluxo-fotons", action="store_true", help="os arquivos de fonte já estão em fluxo de fótons")
    e7.add_argument("--n-min-linear", type=int, default=5, help="menor n da reta em 1/n (padrão 5)")
    e7.add_argument("--limiar-empate", type=float, default=0.90,
                    help="bandas empatadas: a segunda maior altura chega a esta fração da maior (padrão 0,90)")
    e7.add_argument("--janela-eV", type=float, nargs=2, default=None, metavar=("MIN", "MAX"),
                    help="descritor de janela: máximo do espectro alargado entre MIN e MAX eV e a transição dominante "
                    "na mesma faixa (sem padrão; sem a opção, não sai)")
    e7.add_argument("--limite-s1-eV", type=float, default=None, metavar="EV",
                    help="marca cada máximo da curva alargada (banda, global e, com --janela-eV, o da janela) que fica "
                    "a mais que EV do S₁ (sem padrão; sem a opção, vale spectral_flags.s1_distance_limit_eV do pacote "
                    "de padrões local; sem nenhum dos dois, a distância sai e a bandeira fica vazia)")
    e7.add_argument("--limiar-troca-eV", type=float, default=None, metavar="EV",
                    help="com --janela-eV: marca band_switch quando (máximo da janela − S₁) varia mais que EV entre "
                    "tamanhos vizinhos da mesma série (sem padrão)")
    e7.add_argument("--home", default=None, help="diretório de dados do PolyCalc")

    man = sub.add_parser("manuais", help="biblioteca de manuais dos programas (baixar, importar, buscar)")
    man.add_argument("--home", default=None, help="diretório de dados do PolyCalc")
    man_sub = man.add_subparsers(dest="manuais_command", required=True)
    man_sub.add_parser("status", help="o que está baixado e indexado")
    m_dl = man_sub.add_parser("baixar", help="baixa da fonte oficial e indexa (sem nomes: todos)")
    m_dl.add_argument("ids", nargs="*", help="ex.: orca-6.1 xtb-docs std2")
    m_imp = man_sub.add_parser("importar", help="importa um manual que você já tem (PDF, HTML, Markdown, texto)")
    m_imp.add_argument("arquivo")
    m_imp.add_argument("--programa", required=True, help="ex.: orca, xtb, stda")
    m_imp.add_argument("--nome", default=None)
    m_imp.add_argument("--versao", default=None)
    man_sub.add_parser("indexar", help="refaz o índice de busca de tudo que está baixado")
    m_bus = man_sub.add_parser("buscar", help="busca nos manuais")
    m_bus.add_argument("texto")
    m_bus.add_argument("--programa", default=None)
    m_bus.add_argument("--etapa", default=None, help="xtb, stda, dft, tddft, dftb, ff, scan, cluster")
    m_bus.add_argument("-n", type=int, default=5)

    from . import cli_estudo

    cli_estudo.add_parser(sub)

    args = parser.parse_args(argv)

    if args.command == "estudo":
        return cli_estudo.run(args)

    if args.command == "manuais":
        from pathlib import Path

        from . import manuals as M
        from .config import load_settings

        home = load_settings(Path(args.home) if args.home else None).home
        cmd = args.manuais_command
        if cmd == "status":
            for m in M.status(home):
                state = f"{m['files']} arquivo(s), {m['bytes'] / 1e6:.1f} MB, {m['chunks']} trechos" if m["downloaded"] else "não baixado"
                print(f"{m['id']:14} {m['program']:10} {state:40} {m['license']}")
            return 0
        if cmd == "baixar":
            def show(eid: str, state: str) -> None:
                print(f"  {eid}: {state}", flush=True)
            done = M.download(home, args.ids or None, progress=show)
            for r in done:
                print(f"{r['id']}: " + (f"{r['files']} arquivo(s), {r['bytes'] / 1e6:.1f} MB, {r['chunks']} trechos" if r["ok"]
                                        else f"FALHOU — {r['error']}"))
            return 0 if all(r["ok"] for r in done) else 1
        if cmd == "importar":
            try:
                r = M.import_file(home, args.arquivo, args.programa, args.nome, args.versao)
            except (ValueError, RuntimeError) as exc:
                print(f"Recusado: {exc}", file=sys.stderr)
                return 1
            print(f"{r['id']}: {r['chunks']} trechos indexados.")
            return 0
        if cmd == "indexar":
            for eid, n in M.rebuild_index(home).items():
                print(f"{eid}: {n} trechos")
            return 0
        programs = [args.programa] if args.programa else list(M.STAGE_PROGRAMS.get(args.etapa, ())) if args.etapa else None
        hits = M.search(home, args.texto, programs, args.n)
        if not hits:
            print("Nada encontrado (os manuais estão baixados? polycalc manuais status).")
            return 1
        for h in hits:
            print(f"[{h['title']} · {h['location'] or h['section']}]  {h['link'] or ''}")
            print("   " + h["snippet"].replace("[[", "«").replace("]]", "»").replace("\n", " "))
        return 0

    if args.command == "estagio7":
        from pathlib import Path

        from .config import load_settings
        from .db import Database
        from .services import estagio7, structures
        from .services.errors import ServiceError

        settings = load_settings(Path(args.home)) if args.home else load_settings()
        s1_limit, s1_origin = args.limite_s1_eV, "opção --limite-s1-eV"
        if s1_limit is None:
            from . import presets
            from .parsers.execution import clean_text
            from .services.updates import source_root

            s1_limit, origin, note = presets.spectral_s1_limit(settings.home, repo_root=source_root())
            s1_origin = "pacote de padrões" if origin == "pacote" else ""
            if note:
                print(clean_text(note), file=sys.stderr)
        db = Database(settings.db_url)
        sources = dict(item.split("=", 1) for item in args.fonte if "=" in item)
        try:
            with db.session() as s:
                project = structures.get_project(s, args.projeto)
                res = estagio7.project_report(s, project, out_dir=args.saida, fwhm_eV=args.fwhm, sources=sources,
                                              n_min_linear=args.n_min_linear, tie_ratio=args.limiar_empate,
                                              window_eV=tuple(args.janela_eV) if args.janela_eV else None,
                                              s1_limit_eV=s1_limit, switch_limit_eV=args.limiar_troca_eV,
                                              source_kind="photon_flux" if args.fluxo_fotons else "irradiance")
        except (ServiceError, ValueError, OSError) as exc:
            print(f"Recusado: {exc}", file=sys.stderr)
            return 1
        print(f"{res['n_spectra']} espectros, {res['n_series']} séries extrapoladas, {res['n_calibrations']} calibrações.")
        if res["n_tied"]:
            print(f"  {res['n_tied']} espectro(s) com bandas empatadas (tied_bands): o máximo pode trocar de banda entre "
                  "tamanhos; veja local_maxima e s1_eV.")
        if res["n_window_edge"]:
            print(f"  {res['n_window_edge']} espectro(s) com o máximo na borda da janela (window_max_at_edge): a banda "
                  "continua fora da janela.")
        if s1_limit is None:
            print("  Distância ao S₁: sem limite (bandeiras vazias); use --limite-s1-eV ou "
                  "spectral_flags.s1_distance_limit_eV no pacote de padrões local.")
        else:
            print(f"  Limite de distância ao S₁: {s1_limit:g} eV ({s1_origin}).")
        for key, what in (("band_max", "da banda de menor energia"), ("global_max", "global")):
            if res[f"n_{key}_far_from_s1"]:
                print(f"  {res[f'n_{key}_far_from_s1']} espectro(s) com o máximo {what} longe do S₁ "
                      f"({key}_far_from_s1); veja {key}_minus_s1_eV e local_maxima.")
        if res["n_far_from_s1"]:
            print(f"  {res['n_far_from_s1']} espectro(s) com o máximo da janela longe do S₁ (far_from_s1); veja "
                  "window_max_minus_s1_eV e dominant_state.")
        if res["n_band_switch"]:
            print(f"  {res['n_band_switch']} espectro(s) com troca de banda em relação ao tamanho anterior (band_switch); "
                  "veja switch_delta_eV e switch_prev_n_units.")
        if res["n_identity_failed"]:
            print(f"  {res['n_identity_failed']} cálculo(s) com fórmula diferente da esperada (identity = falha); veja "
                  "estagio7_proveniencia.csv.")
        for name, path in res["files"].items():
            print(f"  {name}: {path}")
        return 0

    if args.command == "validar-smiles":
        from pathlib import Path

        from .chem.validation import validate_csv, write_report

        result = validate_csv(args.csv)
        out = write_report(result, args.saida or Path(args.csv).with_name(Path(args.csv).stem + "_estagio0.csv"))
        print(f"{result['file']}  sha256 {result['sha256']}")
        print(f"{result['n']} polímeros: {result['n_ok']} passam, {result['n'] - result['n_ok']} com erro, "
              f"{result['n_review']} para revisar à mão.")
        for c in result["checks"]:
            for msg in c.errors:
                print(f"  ERRO    {c.name}: {msg}")
            for msg in c.review:
                print(f"  REVISAR {c.name}: {msg}")
        print(f"Relatório: {out}")
        return 0 if result["n_ok"] == result["n"] else 1

    if args.command == "auditar-identidade":
        from .pipeline import identity as ID

        if args.terminais and not args.unidade:
            print("Use --terminais junto com --unidade.", file=sys.stderr)
            return 2
        try:
            result = ID.audit_folder(args.pasta, unit=args.unidade, terminals=args.terminais)
        except (ID.IdentityError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if not result["rows"]:
            print("Nenhum resultado para conferir nesta pasta. Aponte para um pacote do PolyCalc (com pastas como "
                  "01_xtb) ou para a pasta que reúne vários.", file=sys.stderr)
            return 2
        if args.unidade and not args.terminais:
            print("Atenção: sem --terminais, a fórmula esperada é só n × unidade (os terminais não entram).")
        for row in result["rows"]:
            if row["resultado"] != ID.OK:
                detail = (f"esperada {row['formula_esperada']}, obtida {row['formula_obtida']}"
                          if row["resultado"] == ID.FAIL else row["motivo"])
                print(f"  {row['resultado'].upper():14} {row['pasta']} · {row['arquivo']}: {detail}")
        print(f"{len(result['rows'])} arquivo(s): {result['ok']} ok, {result['falha']} com falha, "
              f"{result['nao_conferida']} não conferido(s). Nada foi alterado na pasta.")
        if args.saida:
            try:
                print(f"Relatório: {ID.write_report(result, args.saida)}")
            except ID.IdentityError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            except OSError:
                print(f"Não consegui gravar o relatório em {args.saida}. Informe o nome de um arquivo .csv.",
                      file=sys.stderr)
                return 2
        return 1 if result["falha"] else 0

    if args.command == "casar-geometria":
        from .pipeline import geometry_match as GM

        try:
            result = GM.scan_folder(args.alvo, args.pasta,
                                    GM.DEFAULT_TOLERANCE_A if args.tol_A is None else args.tol_A)
        except (GM.GeometryMatchError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(f"Alvo: {result['alvo_tipo']}, hash {result['alvo_sha256'][:16]}…; tolerância pedida "
              f"{result['tolerancia_pedida_A']:g} Å.")
        for row in result["rows"]:
            if row["resultado"] == GM.MATCH:
                print(f"  CASA           {row['arquivo']} ({row['tipo']}): desvio máximo {row['desvio_max_A']:.2e} Å "
                      f"≤ {row['tolerancia_A']:.2e} Å{'; mesmo hash' if row['mesmo_hash'] else ''}")
        print(f"{len(result['rows'])} arquivo(s): {result[GM.MATCH]} casa(m), {result[GM.NO_MATCH]} não casa(m), "
              f"{result[GM.OTHER_MOLECULE]} de outra molécula ou ordem, {result[GM.COARSE]} com precisão "
              f"insuficiente, {result[GM.UNREAD]} não lido(s). "
              "Nada foi alterado na pasta.")
        if result["truncado"]:
            print(f"Parei em {GM.MAX_FILES} arquivos .xyz/.out: o resultado não é completo. Aponte para uma "
                  "subpasta menor.", file=sys.stderr)
        if args.saida:
            try:
                print(f"Relatório: {GM.write_report(result, args.saida)}")
            except GM.GeometryMatchError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            except OSError:
                print(f"Não consegui gravar o relatório em {args.saida}. Informe o nome de um arquivo .csv.",
                      file=sys.stderr)
                return 2
        if result[GM.MATCH]:
            return 0
        return 2 if result["truncado"] else 1

    if args.command == "ligar-estabilidade":
        from .pipeline import stability_link as SL

        try:
            result = SL.link(args.estabilidade, args.alvo, args.receita, args.tol_A, tuple(args.ignorar))
        except (SL.StabilityLinkError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        for k, analysis in enumerate(result["analises"], 1):
            print(f"Análise de estabilidade {k}: {analysis['veredito'] or 'sem veredito'} ({analysis['em']})")
        if result["reiniciou"]:
            print("O ORCA reiniciou o SCF depois da análise: vale o veredito da última.")
        for key in result["chaves"]:
            detail = f": {key['motivo']}" if key["motivo"] else ""
            where = f" ({key['em']})" if key["em"] else ""
            print(f"  {key['chave']:<9} {key['resultado'].upper():<9}{detail}{where}")
        if result["ligado"]:
            print(f"LIGADO: o veredito ({result['veredito_ligado']}) vale para {result['alvo']}.")
        else:
            print(f"NÃO LIGADO (sem decisão): {result['motivo']}.")
        print("Nada foi alterado.")
        return 0 if result["ligado"] else 1 if result["nao_bate"] else 2

    if args.command in ("manifesto-termino", "recontar"):
        from .parsers.execution import clean_text
        from .pipeline import termination_manifest as TM

        try:
            if args.command == "recontar":
                report = TM.recount(args.pastas, args.antes)
                manifest = report["manifesto"]
            else:
                manifest, report = TM.build(args.pastas), None
        except (TM.ManifestError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        for calc in manifest["calculos"]:   # nomes de pasta e texto das saídas: sem sequência de controle na tela
            proof = calc["proof"]
            where = (f"{clean_text(proof['file'])}:{proof['line']} «{clean_text(proof['text'])}»" if proof
                     else "sem linha de término")
            code = "—" if calc["exit_code"] is None else calc["exit_code"]
            why = f" — {'; '.join(clean_text(r) or '' for r in calc['reasons'])}" if calc["reasons"] else ""
            print(f"  {calc['verdict'].upper():<10} {clean_text(calc['id'])}: {where}; código {code}; "
                  f"{len(calc['files'])} arquivo(s), {len(calc['stderr'])} .err{why}")
        if report is None:
            print(f"Contagem: {TM.summary(manifest['contagem'])}.")
        else:
            print(f"Antes: {TM.summary(report['antes'])}.")
            print(f"Depois: {TM.summary(report['depois'])}.")
            for label, key in (("Entraram", "entraram"), ("Saíram", "sairam"), ("Arquivos mudaram", "arquivos_mudaram")):
                if report[key]:
                    print(f"{label}: {', '.join(clean_text(i) or '' for i in report[key])}")
            for item in report["mudaram"]:
                print(f"Mudou: {clean_text(item['id'])}: {item['antes']} → {item['depois']}")
        print("Nada foi alterado nas pastas.")
        if args.saida:
            try:
                print(f"Manifesto: {TM.write(manifest, args.saida)}")
            except OSError:
                print(f"Não consegui gravar o manifesto em {args.saida}.", file=sys.stderr)
                return 2
        totals = manifest["contagem"]
        return 0 if totals["terminaram"] == totals["total"] else 1   # 1: algum cálculo sem prova ou que falhou

    if args.command == "manifesto-tempo":
        from .parsers.execution import clean_text
        from .pipeline import termination_manifest as TM
        from .pipeline import time_manifest as TT

        try:
            manifest = TT.build(args.pastas)
        except (TM.ManifestError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        for calc in manifest["calculos"]:   # nomes de pasta e texto das saídas: sem sequência de controle na tela
            cost = "—" if calc["custo_s"] is None else f"{calc['custo_s']:g} s"
            used = "/".join(str(n) for n in calc["nucleos_programa"]) or "—"
            given = calc["nucleos_alocados"]
            given_text = f"{given['valor']} ({given['fonte']})" if given else "—"
            machine = calc["maquina"]
            machine_text = ", ".join(clean_text(h) or "" for h in machine["valor"]) if machine else "—"
            why = f" — {'; '.join(clean_text(r) or '' for r in calc['reasons'])}" if calc["reasons"] else ""
            print(f"  {calc['verdict'].upper():<13} {clean_text(calc['id'])}: {calc['program'] or '—'}, custo {cost} "
                  f"em {calc['tentativas']} tentativa(s), {len(calc['execucoes'])} execução(ões); núcleos "
                  f"{used} no programa, {given_text} alocados; máquina {machine_text}; temporários "
                  f"{calc['temporarios'] or '—'}{why}")
        print(f"Contagem: {TT.summary(manifest['contagem'])}.")
        print("Nada foi alterado nas pastas.")
        if args.saida:
            try:
                print(f"Manifesto: {TM.write(manifest, args.saida)}")
            except OSError:
                print(f"Não consegui gravar o manifesto em {args.saida}.", file=sys.stderr)
                return 2
        totals = manifest["contagem"]
        return 0 if totals["com_tempo"] == totals["total"] else 1   # 1: algum cálculo sem tempo ou com tempo parcial

    if args.command == "validar-bandeiras":
        from .services import flags as F

        try:
            errors = F.check_csv(args.arquivo, args.coluna)
        except (F.FlagError, OSError, UnicodeDecodeError) as exc:
            print(str(exc) if isinstance(exc, F.FlagError) else f"Não consegui ler {args.arquivo} como CSV.",
                  file=sys.stderr)
            return 2
        for error in errors:
            print(f"  ERRO  {error}")
        print(f"{len(errors)} bandeira(s) com erro." if errors else "Todas as bandeiras preenchidas com sim ou não.")
        return 1 if errors else 0

    if args.command == "lista-si":
        from pathlib import Path

        from .parsers.execution import clean_text
        from .services import documento as D
        from .services import lista_si as L

        try:
            si_doc = D.read(args.si)
            main_docs = [D.read(m) for m in args.principal]
        except (D.DocumentError, OSError) as exc:
            print(clean_text(str(exc)) if isinstance(exc, D.DocumentError) else "Não consegui ler um dos arquivos.",
                  file=sys.stderr)
            return 2
        si_res = L.build(si_doc, main_docs)
        lsi_text = (L.render_latex if args.formato == "tex" else L.render_markdown)(si_res["toc"])
        if args.saida:
            lsi_out = Path(args.saida)
            lsi_why = L.output_path_ok(lsi_out, [Path(args.si), *(Path(m) for m in args.principal)])
            if lsi_why:
                print(f"Saída recusada: {lsi_why}", file=sys.stderr)
                return 2
            try:
                lsi_out.write_text(lsi_text, encoding="utf-8")
            except OSError:
                print("Não consegui gravar a lista.", file=sys.stderr)
                return 2
            print(f"Lista gravada ({len(si_res['toc'])} entrada(s)).")
        else:
            print(lsi_text, end="")
        for problem in si_res["problems"]:
            print(f"  PROBLEMA  {L.printable(problem)}")
        if not si_res["checked_main"]:
            print("  Sem --principal: legendas nunca citadas e a última tabela/figura citada não foram conferidas.")
        n = len(si_res["problems"])
        print(f"{n} problema(s) nas referências da SI." if n else "Referências da SI sem problemas.")
        return 1 if n else 0

    if args.command == "marcadores":
        import datetime as dt
        from pathlib import Path

        from .parsers.execution import clean_text
        from .services import documento as D
        from .services import marcadores as MK

        try:
            mk_today = dt.date.fromisoformat(args.hoje) if args.hoje else dt.date.today()
        except ValueError:
            print("--hoje precisa ser uma data AAAA-MM-DD.", file=sys.stderr)
            return 2
        mk_found: list[MK.Marker] = []
        for arq in args.arquivos:
            try:
                mk_doc = D.read(arq)
                mk_root = MK.check_root(Path(args.raiz) if args.raiz else Path(arq).resolve().parent)
            except (D.DocumentError, MK.MarkerError, OSError) as exc:
                print(clean_text(str(exc)) if isinstance(exc, ValueError) else f"Não consegui ler {Path(arq).name}.",
                      file=sys.stderr)
                return 2
            mk_found += MK.check(mk_doc, mk_root, mk_today)
        mk_label = {"vencido": "VENCIDO ", "pendente": "pendente", "ilegivel": "ILEGÍVEL"}
        for marker in mk_found:
            print(f"  {mk_label[marker.status]}  {clean_text(marker.source)} {marker.where}: {clean_text(marker.text)} ({clean_text(marker.detail)})")
        mk_bad = [marker for marker in mk_found if marker.status != "pendente"]
        print(f"{len(mk_found)} marcador(es): {sum(marker.status == 'vencido' for marker in mk_found)} vencido(s), "
              f"{sum(marker.status == 'ilegivel' for marker in mk_found)} ilegível(is).")
        return 1 if mk_bad else 0

    if args.command == "conferir-celulas":
        from .pipeline import cell_reference as CR

        try:
            result = CR.check_cells(args.manifesto, args.tol_A)
        except (CR.CellReferenceError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2

        def angstrom(value: float | None) -> str:
            return "—" if value is None else f"{value:.2e} Å"

        for row in result["rows"]:
            cell = f"{row['sistema']} × {row['nivel']} × {row['metodo']}"
            ref = f"«{row['referencia']}»" if row["referencia"] else "nenhuma"
            if row["referencia_sha256"]:
                ref += f" (hash {row['referencia_sha256'][:16]}…)"
            numbers = (f"referência {ref}; desvio máximo {angstrom(row['desvio_max_A'])}, entre cópias "
                       f"{angstrom(row['desvio_entre_copias_A'])}; tolerância "
                       f"{'—' if row['tolerancia_A'] is None else format(row['tolerancia_A'], 'g') + ' Å'}")
            if row["estado"] == CR.ACCEPTED:
                mark = "" if row["marca"] is None else f"; marca {row['marca']}"
                print(f"  ACEITA      {cell}: {numbers}{mark}")
            else:
                print(f"  SINALIZADA  {cell} (sem marca): {row['motivo']}. {numbers}")
        print(f"{len(result['rows'])} célula(s): {result[CR.ACCEPTED]} aceita(s), {result[CR.FLAGGED]} "
              "sinalizada(s). Nada foi alterado nas pastas das saídas.")
        if args.saida:
            try:
                print(f"Relatório: {CR.write_report(result, args.saida)}")
            except CR.CellReferenceError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            except OSError:
                print(f"Não consegui gravar o relatório em {args.saida}. Informe o nome de um arquivo .csv.",
                      file=sys.stderr)
                return 2
        return 1 if result[CR.FLAGGED] else 0

    if args.command == "mesma-funcao-de-onda":
        from .pipeline import wavefunction_match as WM

        try:
            result = WM.scan_chain(args.alvo, args.pasta, args.tol_E_Eh, args.tol_orb_eV, args.tol_E_iter_Eh,
                                   args.tol_A)
        except (WM.WavefunctionMatchError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2

        def eh(value: float | None) -> str:
            return "—" if value is None else f"{value:.2e} Eh"

        tols = [f"energia total {result['tol_E_Eh']:g} Eh"] if result["tol_E_Eh"] is not None else []
        if result["tol_iter_Eh"] is not None:
            tols.append(f"última iteração do SCF {result['tol_iter_Eh']:g} Eh")
        print(f"Alvo: SCF {result['alvo_partida_scf']}; tolerâncias: {', '.join(tols)}, orbitais "
              f"{result['tol_orb_eV']:g} eV.")
        for row in result["rows"]:
            if row["resultado"] == WM.UNREAD:
                continue
            mark = "REFERÊNCIA " if row["referencia"] else "           "
            dorb = "—" if row["max_dOrb_eV"] is None else f"{row['max_dOrb_eV']:.2e} eV"
            print(f"  {mark}{row['resultado'].upper():<11} {row['arquivo']} (SCF {row['partida_scf']}): "
                  f"ΔE {eh(row['dE_Eh'])}, ΔE última iteração {eh(row['dE_ultima_iteracao_Eh'])}, "
                  f"Δorbital máx. {dorb}{'; ' + row['motivo'] if row['motivo'] else ''}")
        if result["nota"]:
            print(f"Atenção: {result['nota']}.")
        print("Reintegração da troca depois do SCF (Exchange energy change after final integration), à parte:")
        for row in [result["alvo_linha"], *result["rows"]]:
            if row["resultado"] == WM.UNREAD:
                continue
            change = row["reintegracao_pos_scf_Eh"]
            where = f" ({row['reintegracao_em']})" if row["reintegracao_em"] else ""
            last = f"; última iteração em {row['ultima_iteracao_em']}" if row["ultima_iteracao_em"] else ""
            print(f"  {row['arquivo']}{' (alvo)' if row['resultado'] == WM.TARGET else ''}: "
                  f"{'não impressa' if change is None else f'{change:+.3e} Eh'}{where}{last}")
        if result["marca_estabilidade"]:
            family = result["mesma_geometria_e_funcional"]
            print(f"Marca de estabilidade fechada com {result['marca_estabilidade']}. Saídas com a mesma geometria e o "
                  f"mesmo funcional: {len(family)}" + ("; confira cada uma com polycalc mesma-funcao-de-onda:"
                                                        if family else "."))
            by_file = {r["arquivo"]: r for r in result["rows"]}
            for name in family:
                r = by_file[name]
                charge = "?" if r["carga"] is None else r["carga"]
                mult = "?" if r["multiplicidade"] is None else r["multiplicidade"]
                print(f"  {name}: {r['calculo']}, carga {charge}, multiplicidade {mult} (resultado: {r['resultado']})")
        if result["truncado"]:
            print(f"Parei em {WM.MAX_FILES} arquivos .out: o resultado não é completo. Aponte para uma subpasta menor.",
                  file=sys.stderr)
        print("Nada foi alterado na pasta.")
        if args.saida:
            try:
                print(f"Relatório: {WM.write_report(result, args.saida)}")
            except WM.WavefunctionMatchError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            except OSError:
                print(f"Não consegui gravar o relatório em {args.saida}. Informe o nome de um arquivo .csv.",
                      file=sys.stderr)
                return 2
        if result["mesma"] is None or (result["truncado"] and not result["referencia_do_zero"]):
            return 2   # sem decisão, ou busca cortada antes de achar uma referência do zero (ela pode vir depois)
        return 0 if result["mesma"] else 1

    if args.command == "check":
        import platform as py_platform

        from . import __version__
        from . import platform as plat
        from .chem import RDKIT_AVAILABLE, rdkit_version
        from .config import load_settings
        from .descriptors.mordred_descriptors import MORDRED_AVAILABLE, software
        from .pipeline import environment as env

        system = plat.os_name()
        print(f"PolyCalc {__version__}")
        print(f"Sistema: {system} ({py_platform.platform()}) · scripts locais em {plat.local_script_name()}")
        print(f"Python:  {py_platform.python_version()}")
        print(f"RDKit:   {'OK ' + str(rdkit_version()) if RDKIT_AVAILABLE else 'NÃO INSTALADO'}")
        print(f"Mordred: {'OK ' + str(software().get('version')) if MORDRED_AVAILABLE else 'NÃO INSTALADO'}")
        if RDKIT_AVAILABLE and rdkit_version() != "2025.09.3":
            print("Aviso: os CSVs de referência foram gerados com RDKit 2025.09.3; "
                  "SMILES canônicos podem diferir em outras versões (InChIKeys não devem mudar).")
        print("Programas de cálculo (instalados no PATH deste computador):")
        for tool in env.tool_report(load_settings(), system):
            if tool["state"] == "found":
                print(f"  ✓ {tool['label']}: encontrado em {tool['path']}")
            elif tool["state"] == "unavailable":
                print(f"  – {tool['label']}: indisponível neste sistema (só {', '.join(tool['only_on'])})")
            else:
                print(f"  ✗ {tool['label']}: {tool['note'] or 'não encontrado'}")
        if not RDKIT_AVAILABLE:
            print("O RDKit é obrigatório. Crie o ambiente com:  conda env create -f environment.yml")
        return 0 if RDKIT_AVAILABLE else 1

    if args.command == "export-geometries":
        from pathlib import Path

        from .pipeline.service import export_geometries

        package = Path(args.package)
        if not package.is_dir():
            print(f"Pasta do pacote não encontrada: {package}", file=sys.stderr)
            return 1
        report = export_geometries(package, Path(args.dest))
        for name, r in report.items():
            print(f"{name}: {len(r['copied'])} geometria(s) copiada(s) para {Path(args.dest) / name}")
            if r["missing"]:
                print(f"  faltam em {name}: {', '.join(r['missing'])}")
        return 0

    if args.command == "user":
        import getpass

        from .config import load_settings
        from .db import Database
        from .db.migrate import ensure_schema
        from .services import users
        from .services.errors import ServiceError

        settings = load_settings()
        db = Database(settings.db_url)
        ensure_schema(settings, db.engine)
        with db.session() as s:
            found = users.find(s, args.name)
            if found is None:
                print(f"Pesquisador não encontrado: {args.name}", file=sys.stderr)
                return 1
            user_uid = found.uid
        if args.user_command == "maintainer":
            from .services import updates

            updates.set_maintainer(settings, user_uid, not args.remove)
            print(f"{args.name} {'não é mais' if args.remove else 'agora é'} mantenedor do PolyCalc neste computador.")
            return 0
        first = getpass.getpass(f"Nova senha para {args.name}: ")
        if first != getpass.getpass("Repita a nova senha: "):
            print("As senhas não conferem.", file=sys.stderr)
            return 1
        try:
            with db.session() as s:
                users.reset_password(s, args.name, first)
        except ServiceError as exc:
            print(exc, file=sys.stderr)
            return 1
        print(f"Senha de {args.name} redefinida.")
        return 0

    if args.command == "timing":
        from .config import load_settings
        from .db import Database
        from .db.migrate import ensure_schema
        from .services import timing

        settings = load_settings()
        db = Database(settings.db_url)
        ensure_schema(settings, db.engine)
        try:
            with db.session() as s:
                if args.timing_command == "scan":
                    r = timing.scan_folder(s, args.folder)
                    print(f"{r['files_seen']} arquivos lidos · {r['added']} tempos novos · {r['already_known']} já conhecidos · "
                          f"{r['skipped_failed']} sem terminação normal · {r['skipped_unknown']} não reconhecidos")
                else:
                    r = timing.import_benchmark_csv(s, args.csv)
                    print(f"{r['added']} tempos novos · {r['already_known']} já conhecidos · {r['skipped_failed']} linhas sem sucesso ou sem tempo")
        except (ValueError, OSError) as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0

    if args.command == "db":
        from .config import load_settings
        from .db.migrate import MigrationError, ensure_schema

        try:
            backup = ensure_schema(load_settings())
        except MigrationError as exc:
            print(exc, file=sys.stderr)
            return 1
        print(f"Banco atualizado. Backup em {backup}" if backup else "O banco já está na versão mais recente.")
        return 0

    if args.command == "limpar-retornos":
        from pathlib import Path

        from sqlalchemy.exc import SQLAlchemyError

        from .config import load_settings
        from .db import Database
        from .pipeline import service as P

        settings = load_settings(Path(args.home)) if args.home else load_settings()
        try:
            db = Database(settings.db_url)
            leftovers = P.unused_returns(db, settings)
        except SQLAlchemyError as exc:  # banco antigo, sem returned_dir
            print(f"Recusado: o banco não pôde ser lido ({exc}). Se o PolyCalc foi atualizado, rode polycalc db upgrade.",
                  file=sys.stderr)
            return 1
        except OSError as exc:
            print(f"Recusado: {exc}", file=sys.stderr)
            return 1
        for folder, size in leftovers:
            print(f"  {folder.name}  {size / 1e6:.1f} MB")
        total = sum(size for _, size in leftovers)
        if not leftovers:
            print("Nenhuma pasta de retorno sem uso (as de menos de 24 h ficam).")
        elif args.apagar:
            removed = freed = 0
            for folder, _size in leftovers:  # uma por vez: se parar no meio, diz o que já saiu
                try:
                    n, size = P.remove_returns(db, settings, [folder])
                except (SQLAlchemyError, OSError) as exc:
                    print(f"Parei no meio: {removed} pasta(s) apagada(s), {freed / 1e6:.1f} MB liberados; "
                          f"a pasta {folder.name} deu erro ({exc}). Rode sem --apagar para ver o que sobrou.",
                          file=sys.stderr)
                    return 1
                removed, freed = removed + n, freed + size
            print(f"{removed} pasta(s) apagada(s): {freed / 1e6:.1f} MB liberados.")
        else:
            print(f"{len(leftovers)} pasta(s) sem uso: liberaria {total / 1e6:.1f} MB. Nada foi apagado; "
                  "rode com --apagar para apagar.")
        return 0

    if args.command == "presets":
        from pathlib import Path

        from . import presets
        from .config import load_settings
        from .services.updates import source_root

        settings = load_settings()
        try:
            if args.presets_command == "install":
                info = presets.install(Path(args.file), settings.home)
                print(f"Pacote de padrões '{info['name']}' {info['version']} instalado. "
                      "Reinicie o PolyCalc para usar.")
            st = presets.load(settings.home, repo_root=source_root())
        except (presets.PresetsError, OSError) as exc:
            print(f"Recusado: {exc}", file=sys.stderr)
            return 1
        print(st["message"])
        return 0 if st["active"] or args.presets_command == "status" else 1

    if args.command == "portao":
        return _portao(args)

    if args.command == "serve":
        import uvicorn

        if args.home:
            os.environ["POLYCALC_HOME"] = args.home
        os.environ["POLYCALC_HOST"] = args.host
        os.environ["POLYCALC_PORT"] = str(args.port)
        for warning in serve_warnings(args.host):
            print(warning, file=sys.stderr)
        print(f"PolyCalc em http://{args.host}:{args.port}  (dados: {os.environ.get('POLYCALC_HOME', './polycalc_data')})")
        uvicorn.run("polycalc.api.app:create_app", factory=True, host=args.host, port=args.port, reload=args.reload)
        return 0
    return 1

def _portao(args) -> int:
    """``polycalc portao``: referência do job 0 e registro dos perfis aprovados (pedido 0830, item 1)."""
    from pathlib import Path

    from .config import load_settings
    from .pipeline import repro_gate
    from .services.errors import ServiceError

    home = load_settings(Path(args.home) if args.home else None).home
    try:
        if args.portao_command == "referencia":
            tol = {k: v for k, v in (("energia_Eh", args.tol_energia), ("rmsd_A", args.tol_rmsd),
                                      ("frequencia_cm1", args.tol_freq)) if v is not None}
            repro_gate.make_reference(home, Path(args.entrada), Path(args.saida), tol, replace=args.substituir,
                                      description=args.descricao)
            print("Referência instalada. O próximo lote em cada perfil roda o job 0 antes.")
        elif args.portao_command == "esquecer":
            n = repro_gate.forget(home, args.perfil)
            print(f"{n} aprovação(ões) removida(s): o próximo lote nesse(s) perfil(is) roda o job 0 de novo.")
            return 0
        ref = repro_gate.load_reference(home)
    except ServiceError as exc:
        print(f"Recusado: {exc}", file=sys.stderr)
        return 1
    if ref is None:
        print("Portão de reprodutibilidade desligado: nenhuma referência instalada "
              "(crie com 'polycalc portao referencia').")
        return 0
    tol = ref.tolerances
    covers, leaves = repro_gate.coverage(ref.expected)
    print(f"Referência: {ref.input_name} (ORCA {ref.expected.get('versao_referencia') or 'versão não informada'})"
          + (f" — {ref.expected['descricao']}" if ref.expected.get("descricao") else ""))
    print(f"Tolerâncias: energia {tol['energia_Eh']:g} Eh; RMSD {tol['rmsd_A']:g} Å; "
          f"frequências {tol['frequencia_cm1']:g} cm⁻¹")
    print("Cobre: " + "; ".join(covers) + ".")
    print("Não cobre: " + "; ".join(leaves) + ".")
    entries = [e for e in repro_gate.load_registry(home) if e.get("referencia") == ref.sha256]
    if not entries:
        print("Nenhum perfil aprovado ainda para esta referência.")
    for e in entries:
        print(f"Aprovado: {e.get('perfil')} (ORCA {e.get('versao_programa') or '?'}, {e.get('quando')})")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

