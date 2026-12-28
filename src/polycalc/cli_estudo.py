"""``polycalc estudo``: o fluxo de um estudo pela linha de comando, sem abrir a interface.

    polycalc estudo criar NOME [--codigo C]                  # cria ou localiza (por nome ou código)
    polycalc estudo listar
    polycalc estudo importar-polimeros ESTUDO arquivo.csv [--n 1 2 3]
    polycalc estudo pacote ESTUDO [--config config.json] [--n 1 2 3] [--variante full] [--nome A --nome B]
    polycalc estudo selecionar REGRA.json --saida SELECAO.json [--tabela SELECAO.csv]  # quem recebe o 2º cálculo
    polycalc estudo pacote ESTUDO --selecao REGRA.json …  # só os selecionados; a regra vai no manifesto
    polycalc estudo conferir-selecao REGRA.json --tabela T.csv --coluna NOME  # todo selecionado está na tabela?
    polycalc estudo importar-saidas ESTUDO PASTA_DO_PACOTE
    polycalc estudo exportar ESTUDO --saida PASTA [--formato csv|xlsx|ambos] [--modulo xtb]
    polycalc estudo geometrias exportar|importar|conferir …   # geometrias de partida (reprodutíveis entre máquinas)
    polycalc estudo envio checar --entrada dft.inp [--fila job.pbs] --nos estado.txt [--no ALVO]  # memória e nós
    polycalc estudo envio checar … [--passadas N --tempo-por-passada HH:MM:SS | --saida-referencia dft.out]
    polycalc estudo comparar-execucoes a.out b.out [c.out …] [--entrada a.inp --entrada b.inp]  # repetibilidade
    polycalc estudo andamento-tddft tddft.out  # Davidson do TD-DFT do ORCA: estado e estimativa do que falta
    polycalc estudo girar-diedros ENTRADA.xyz --base 1 --diedro a,b,c,d=GRAUS --saida SAIDA.xyz  # XYZ pronto
    polycalc estudo tabela-torcoes a.xyz [b.xyz …] --base 1 [--saida tabela.csv]  # torções entre anéis
    polycalc estudo mapa-fragmentos o.xyz --unidade SMILES --base 1 --saida mapa.json [--por-aneis --conferencia C]
    polycalc estudo conferir-mapa-aneis o.xyz --unidade SMILES --base 1 --saida conf.json  # antes de --por-aneis
    polycalc estudo partida-da-referencia PASTA_DA_VARREDURA --saida PASTA [--pontos 3 4]  # 2ª partida (histerese)

Tudo reaproveita os serviços da interface (importação de CSV, lote do pipeline em modo pacote, importação de
resultados e datasets). Nada aqui pede senha, conecta a cluster ou roda cálculo: o pacote é gerado para rodar
fora (``bash run.sh`` ou fila do cluster) e a pasta com as saídas volta por ``importar-saidas``.

``--json`` imprime um único objeto JSON no stdout (erro: ``{"ok": false, "erro": ...}`` no stderr).
Códigos de saída: 0 sucesso · 1 recusado ou erro (nada ou quase nada feito) · 2 uso incorreto · 3 concluído com
pendências (linhas recusadas, pacotes que falharam, etapas importadas com falha, selecionado fora da tabela) ·
4 geometria de partida diferente da salva no estudo (``pacote --regerar-geometrias`` ou ``geometrias conferir``)
ou execuções comparadas diferentes.
"""

from __future__ import annotations

import math

import argparse
import json
import os
import re
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_ERRO = 1
EXIT_PARCIAL = 3
EXIT_DIVERGENTE = 4

CSV_MAX_BYTES = 5 * 1024 * 1024
FORMATOS = {"csv": ("csv",), "xlsx": ("xlsx",), "ambos": ("csv", "xlsx")}
ESTUDO_HELP = "código PRJ-…, código curto ou nome do estudo"
PIPELINE_UID = re.compile(r"^PIPE-[A-Za-z0-9]{4,40}$")


class Recusado(Exception):
    """Erro com mensagem para quem chamou (caminho inválido, estudo inexistente, CSV grande demais…)."""


# --------------------------------------------------------------------------- #
# Argumentos
# --------------------------------------------------------------------------- #

def add_parser(sub: Any) -> None:
    est = sub.add_parser("estudo", help="estudos pela linha de comando: criar, importar polímeros, pacote, saídas, exportar",
                         description="Fluxo completo de um estudo sem a interface web (bom para scripts e agentes). "
                                     "Códigos de saída: 0 sucesso, 1 recusado/erro, 2 uso incorreto, "
                                     "3 concluído com pendências, 4 geometria de partida diferente da salva ou "
                                     "execuções comparadas diferentes.")
    est.add_argument("--home", default=None, help="diretório de dados do PolyCalc (padrão: POLYCALC_HOME ou ./polycalc_data)")
    est_sub = est.add_subparsers(dest="estudo_command", required=True)

    def json_flag(p: argparse.ArgumentParser) -> None:
        p.add_argument("--json", action="store_true", help="saída em JSON (um objeto no stdout)")

    criar = est_sub.add_parser("criar", help="cria o estudo ou localiza o que já existe com o mesmo nome ou código")
    criar.add_argument("nome")
    criar.add_argument("--codigo", default=None, help="código curto do estudo (procurado antes do nome)")
    criar.add_argument("--descricao", default=None)
    json_flag(criar)

    listar = est_sub.add_parser("listar", help="lista os estudos com o número de polímeros")
    json_flag(listar)

    imp = est_sub.add_parser("importar-polimeros", help="importa polímeros de um CSV (mol_name, smiles_F*, smiles_T*)")
    imp.add_argument("estudo", help=ESTUDO_HELP)
    imp.add_argument("csv", help="CSV com o nome na 1ª coluna e SMILES com [*:1]/[*:2]")
    imp.add_argument("--n", type=int, nargs="+", default=None, metavar="N", help="já gera os oligômeros com estes N")
    json_flag(imp)

    pac = est_sub.add_parser("pacote", help="gera a pasta de entradas (uma por polímero) para rodar fora do PolyCalc")
    pac.add_argument("estudo", help=ESTUDO_HELP)
    pac.add_argument("--config", default=None,
                     help="configuração do pipeline em JSON ({\"stages\": …}); sem ela, valem os padrões ativos "
                          "(neutros ou o pacote instalado com 'polycalc presets install')")
    pac.add_argument("--n", type=int, nargs="+", default=None, metavar="N", help="tamanhos N dos oligômeros")
    pac.add_argument("--variante", default="full", help="full, truncated ou truncated_h (padrão: full)")
    pac.add_argument("--nome", action="append", default=None, help="só estes polímeros (repita a opção)")
    pac.add_argument("--selecao", default=None, metavar="REGRA.json",
                     help="seleção por regra: gera pacote só para os selecionados e grava a medida, o limiar e o valor de "
                          "cada caso no manifesto (formato em 'estudo selecionar --help'); não combina com --nome")
    pac.add_argument("--regerar-geometrias", action="store_true",
                     help="gera as geometrias de partida de novo em vez de usar as salvas no estudo e compara com elas "
                          "(código 4 se alguma diferir)")
    pac.add_argument("--permitir-troca-conformero", action="store_true",
                     help="permite trocar o confôrmero da unidade em algum N da série quando o da série não servir "
                          "(por padrão a geração para)")
    pac.add_argument("--carga-declarada", action="store_true",
                     help="confirma a carga e a multiplicidade das etapas quânticas no --config; exigida quando o "
                          "SMILES tem átomos com carga formal")
    json_flag(pac)

    regra = ("Regra em JSON: medida {nome, definicao, unidade}; limiar (número, sempre informado por quem usa); "
             "comparacao (abaixo, abaixo_ou_igual, acima ou acima_ou_igual: diz também se o valor igual ao limiar "
             "entra); casos [{nome, valor} ou {nome, sem_valor: motivo}]; e, se houver inclusão fora da regra, "
             "manuais [{nome, data AAAA-MM-DD, motivo}].")
    sel = est_sub.add_parser("selecionar", help="aplica uma regra com limiar e diz quais casos recebem o segundo cálculo",
                             description=regra)
    sel.add_argument("regra", help="arquivo JSON da regra")
    sel.add_argument("--saida", required=True, help="grava a seleção em JSON (a mesma que vai no manifesto do pacote)")
    sel.add_argument("--tabela", default=None, help="grava também a tabela pronta em CSV, uma linha por caso")
    sel.add_argument("--sobrescrever", action="store_true", help="substitui os arquivos de saída que já existirem")
    json_flag(sel)

    cse = est_sub.add_parser("conferir-selecao", help="confere se todo selecionado pela regra aparece numa tabela de saída",
                             description="Compara os selecionados com os nomes de uma coluna da tabela CSV. Se faltar "
                                         "algum, avisa com o nome e sai com código 3. " + regra)
    cse.add_argument("regra", help="arquivo JSON da regra")
    cse.add_argument("--tabela", required=True, help="tabela de saída em CSV")
    cse.add_argument("--coluna", required=True, help="coluna da tabela com o nome do caso")
    json_flag(cse)

    sai = est_sub.add_parser("importar-saidas", help="importa as saídas de um pacote já executado")
    sai.add_argument("estudo", help=ESTUDO_HELP)
    sai.add_argument("pasta", help="pasta do pacote (com manifest.json) depois de rodar")
    sai.add_argument("--gap-suspeito", type=float, default=None, metavar="EV",
                     help="limite de gap HOMO–LUMO (eV) abaixo do qual o xTB é marcado como suspeito sem descartar")
    json_flag(sai)

    exp = est_sub.add_parser("exportar", help="exporta a tabela do estudo (CSV e/ou XLSX, sempre com o <nome>.sobre.json)")
    exp.add_argument("estudo", help=ESTUDO_HELP)
    exp.add_argument("--saida", required=True, help="pasta onde os arquivos serão gravados")
    exp.add_argument("--formato", choices=sorted(FORMATOS), default="ambos")
    exp.add_argument("--modulo", action="append", default=None, help="módulos da tabela (padrão: todos com resultado)")
    exp.add_argument("--formato-linha", choices=("oligomer", "polymer"), default="oligomer", dest="linha",
                     help="uma linha por oligômero (padrão) ou por polímero")
    exp.add_argument("--nome", default=None, help="nome do dataset (padrão: cli)")
    exp.add_argument("--sobrescrever", action="store_true", help="substitui arquivos de mesmo nome na pasta de saída")
    json_flag(exp)

    geo = est_sub.add_parser("geometrias", help="geometrias de partida do estudo: exportar, importar e conferir",
                             description="A semente fixa só repete a geometria na mesma plataforma. Estes comandos "
                                         "levam as geometrias de partida de um estudo para outra máquina e conferem "
                                         "se um pacote partiu delas (hash SHA-256 das coordenadas).")
    geo_sub = geo.add_subparsers(dest="geometrias_command", required=True)
    g_exp = geo_sub.add_parser("exportar", help="grava as geometrias salvas do estudo num arquivo JSON")
    g_exp.add_argument("estudo", help=ESTUDO_HELP)
    g_exp.add_argument("--saida", required=True, help="arquivo .json a gravar")
    g_exp.add_argument("--sobrescrever", action="store_true")
    json_flag(g_exp)
    g_imp = geo_sub.add_parser("importar", help="importa um arquivo exportado (de outra máquina) para o estudo")
    g_imp.add_argument("estudo", help=ESTUDO_HELP)
    g_imp.add_argument("arquivo", help="arquivo .json exportado por 'geometrias exportar'")
    g_imp.add_argument("--substituir", action="store_true", help="troca geometrias salvas que forem diferentes")
    json_flag(g_imp)
    g_chk = geo_sub.add_parser("conferir", help="confere se um pacote partiu das geometrias salvas (código 4 se não)")
    g_chk.add_argument("estudo", help=ESTUDO_HELP)
    g_chk.add_argument("pasta", help="pasta do pacote (com manifest.json)")
    json_flag(g_chk)
    g_cut = geo_sub.add_parser("cortar", help="gera N a partir de um XYZ otimizado de N+1 preservando diedros (sem sobrescrever)")
    g_cut.add_argument("estudo", help=ESTUDO_HELP)
    g_cut.add_argument("polimero", help="nome do polímero no estudo")
    g_cut.add_argument("--de-n", type=int, required=True, dest="de_n", help="tamanho N+1 da geometria-mãe (>= 2)")
    g_cut.add_argument("--xyz", required=True, help="arquivo XYZ da geometria-mãe")
    g_cut.add_argument("--saida", required=True, help="pasta onde será criada uma subpasta versionada")
    g_cut.add_argument("--ponta", choices=("tail", "head"), default="tail", help="unidade terminal a remover (padrão: tail)")
    g_cut.add_argument("--tampa", choices=("H", "CH3"), default="H", help="grupo terminal na valência aberta (padrão: H)")
    g_cut.add_argument("--variante", default="full", help="variante do polímero no estudo (padrão: full)")
    g_cut.add_argument("--salvar-no-estudo", action="store_true",
                       help="registra também no arquivo de geometrias do estudo preservando versões anteriores")
    json_flag(g_cut)
    g_ext = geo_sub.add_parser("estender", help="estende rigidamente um XYZ otimizado de N−1 para N preservando diedros")
    g_ext.add_argument("estudo", help=ESTUDO_HELP)
    g_ext.add_argument("polimero", help="nome do polímero no estudo")
    g_ext.add_argument("--de-n", type=int, required=True, dest="de_n", help="tamanho N−1 da geometria-mãe (>= 1)")
    g_ext.add_argument("--xyz", required=True, help="arquivo XYZ da geometria-mãe")
    g_ext.add_argument("--saida", required=True, help="pasta onde será criada uma subpasta versionada")
    g_ext.add_argument("--diedro", choices=("anti", "syn"), default="anti", help="quadrante alvo da nova junção (padrão: anti)")
    g_ext.add_argument("--ponta", choices=("tail", "head"), default="tail", help="ponta onde anexar +1 unidade (padrão: tail)")
    g_ext.add_argument("--variante", default="full", help="variante do polímero no estudo (padrão: full)")
    g_ext.add_argument("--salvar-no-estudo", action="store_true",
                       help="registra também no arquivo de geometrias do estudo preservando versões anteriores")
    json_flag(g_ext)

    tab = est_sub.add_parser("tabelas", help="tabelas versionadas de estruturas e junção validada por InChIKey",
                             description="Junta tabelas exclusivamente por InChIKey (falhando alto em qualquer perda ou "
                                         "sobra) e versiona tabelas de estruturas com regressão automática.")
    tab_sub = tab.add_subparsers(dest="tabelas_command", required=True)
    t_join = tab_sub.add_parser("juntar", help="junta estruturas e alvos por InChIKey falhando alto se faltar/sobrar")
    t_join.add_argument("--estruturas", required=True, help="CSV com estruturas e coluna de InChIKey")
    t_join.add_argument("--alvos", required=True, help="CSV com alvos e coluna de InChIKey")
    t_join.add_argument("--saida", required=True, help="arquivo CSV unido a gravar")
    t_join.add_argument("--chave", default="inchikey", help="nome da coluna InChIKey em estruturas (padrão: inchikey)")
    t_join.add_argument("--chave-alvos", default=None, dest="chave_alvos", help="coluna InChIKey em alvos (padrão: igual --chave)")
    t_join.add_argument("--coluna-nome", default="polymer", dest="coluna_nome", help="coluna de nome para diagnóstico")
    t_join.add_argument("--esperado-sistemas", type=int, default=None, dest="esperado_sistemas",
                        help="número esperado de sistemas (InChIKeys únicos) após a junção")
    t_join.add_argument("--esperado-linhas", type=int, default=None, dest="esperado_linhas",
                        help="número esperado de linhas após a junção")
    t_join.add_argument("--obrigatorio", action="append", default=None,
                        help="sistema obrigatório (InChIKey ou nome); repita a opção")
    t_join.add_argument("--permitir-extras-estruturas", action="store_true", dest="permitir_extras_estruturas")
    t_join.add_argument("--permitir-extras-alvos", action="store_true", dest="permitir_extras_alvos")
    t_join.add_argument("--permitir-multiplos-alvos", action="store_true", dest="permitir_multiplos_alvos")
    t_join.add_argument("--sobrescrever", action="store_true")
    json_flag(t_join)

    t_ver = tab_sub.add_parser("versionar", help="valida e grava nova versão (v1, v2, …) da tabela de estruturas")
    t_ver.add_argument("--csv", required=True, help="CSV com nomes e SMILES")
    t_ver.add_argument("--saida", required=True, help="pasta raiz onde as versões serão gravadas")
    t_ver.add_argument("--nome", required=True, help="nome da tabela versionada")
    t_ver.add_argument("--deve-ser-identico", action="append", default=None, dest="deve_ser_identico",
                       help="sistema (nome ou InChIKey) que não pode ter mudado em relação à versão anterior")
    t_ver.add_argument("--permitir-regressao", action="store_true", dest="permitir_regressao",
                       help="grava a nova versão mesmo se houver violação em --deve-ser-identico (ainda registra no manifesto)")
    t_ver.add_argument("--permitir-radicais", action="store_true", dest="permitir_radicais")
    json_flag(t_ver)

    t_cmp = tab_sub.add_parser("comparar", help="regressão entre duas versões de tabela de estruturas")
    t_cmp.add_argument("--anterior", required=True, help="CSV da versão anterior")
    t_cmp.add_argument("--atual", required=True, help="CSV da versão atual")
    t_cmp.add_argument("--deve-ser-identico", action="append", default=None, dest="deve_ser_identico")
    t_cmp.add_argument("--falhar-regressao", action="store_true", dest="falhar_regressao")
    json_flag(t_cmp)

    t_cln = tab_sub.add_parser("limpar-2d", help="limpeza auditada de descritores 2D (RDKit + Mordred)")
    t_cln.add_argument("--csv", required=True, help="CSV com descritores 2D")
    t_cln.add_argument("--saida", required=True, help="arquivo CSV limpo a gravar")
    t_cln.add_argument("--relatorio", required=True, help="arquivo JSON de auditoria a gravar")
    t_cln.add_argument("--correlacao", type=float, default=0.95, help="limiar |r| para grupos correlacionados (padrão: 0.95)")
    t_cln.add_argument("--escala-extrema", type=float, default=1.0e6, dest="escala_extrema",
                       help="limiar de magnitude para sinalizar/transformar escala extrema (padrão: 1e6)")
    t_cln.add_argument("--log", action="append", default=None, help="coluna declarada para transformação signed_log1p")
    t_cln.add_argument("--auto-log", action="store_true", dest="auto_log",
                       help="aplica signed_log1p automaticamente às colunas acima de --escala-extrema")
    t_cln.add_argument("--sobrescrever", action="store_true")
    json_flag(t_cln)

    t_frz = tab_sub.add_parser("congelar", help="congelamento único (2D + quânticos) com SHA-256 e diff numérico")
    t_frz.add_argument("--descritores", required=True, help="CSV com descritores 2D (por InChIKey)")
    t_frz.add_argument("--quanticos", required=True, help="CSV com propriedades quânticas (por InChIKey)")
    t_frz.add_argument("--saida", required=True, help="pasta raiz onde as versões congeladas serão gravadas")
    t_frz.add_argument("--nome", required=True, help="nome do congelamento")
    t_frz.add_argument("--chave", default="inchikey", help="coluna de chave canônica (padrão: inchikey)")
    t_frz.add_argument("--coluna-energia", default=None, dest="coluna_energia",
                       help="coluna usada na regra de menor energia quando há múltiplos candidatos")
    t_frz.add_argument("--esperado-sistemas", type=int, default=None, dest="esperado_sistemas")
    t_frz.add_argument("--obrigatorio", action="append", default=None)
    t_frz.add_argument("--permitir-mudanca-numerica", action="store_true", dest="permitir_mudanca_numerica")
    json_flag(t_frz)

    t_rec = tab_sub.add_parser("reconsolidar", help="substitui só sistemas refeitos preservando antigos em pasta própria")
    t_rec.add_argument("--atual", required=True, help="CSV do lote consolidado atual")
    t_rec.add_argument("--refeitos", required=True, help="CSV apenas com os sistemas refeitos")
    t_rec.add_argument("--saida", required=True, help="pasta raiz onde a versão reconsolidada será gravada")
    t_rec.add_argument("--nome", required=True, help="nome do lote reconsolidado")
    t_rec.add_argument("--chave", default="inchikey")
    t_rec.add_argument("--permitir-novos", action="store_true", dest="permitir_novos")
    json_flag(t_rec)

    env_p = est_sub.add_parser("envio", help="checagem de memória e de nó antes de enviar um job ao cluster",
                               description="Compara nprocs × %%maxcore do input do ORCA com o script de fila (PBS/Slurm) "
                                           "e com a RAM do nó, recusa nós down/offline e os da lista de exclusão "
                                           "local e imprime o resumo de dimensionamento. Código 1 = envio bloqueado.")
    env_sub = env_p.add_subparsers(dest="envio_command", required=True)
    e_chk = env_sub.add_parser("checar", help="confere memória, coerência input × fila e estado dos nós")
    e_chk.add_argument("--entrada", action="append", required=True, help="input do ORCA (repita para vários)")
    e_chk.add_argument("--fila", default=None, help="script de fila (#PBS ou #SBATCH) que vai ser enviado")
    e_chk.add_argument("--nos", default=None,
                       help="saída salva de 'pbsnodes -a', 'sinfo -N -h -o \"%%N %%c %%m %%T\"', "
                            "'scontrol show node' ou 'free'")
    e_chk.add_argument("--formato", default="auto", choices=["auto", "pbsnodes", "sinfo", "scontrol", "free"])
    e_chk.add_argument("--unidade-free", default="k", choices=["b", "k", "m", "g"], dest="unidade_free",
                       help="unidade da saída do free (padrão k = free sem opção; m = free -m)")
    e_chk.add_argument("--no", default=None, help="nó alvo (sem ele, basta um nó apto)")
    e_chk.add_argument("--ram-no", default=None, dest="ram_no", help="RAM do nó sem a saída dos nós (ex.: 64gb)")
    e_chk.add_argument("--limite", default=None, help="fração máxima da RAM do nó (padrão: config local ou 0.75)")
    e_chk.add_argument("--folga-mb", default=None, dest="folga_mb", help="folga de memória por processo, em MB")
    e_chk.add_argument("--excluidos", default=None,
                       help="arquivo com nós a recusar (um por linha), somado ao checagem_envio.json local")
    e_chk.add_argument("--passadas", type=int, default=None,
                       help="quantas vezes o job repete o cálculo: avisa se o limite de tempo da fila não cobre todas")
    e_chk.add_argument("--tempo-por-passada", default=None, dest="tempo_por_passada",
                       help="duração de uma passada (HH:MM:SS, D-HH:MM:SS ou minutos)")
    e_chk.add_argument("--saida-referencia", default=None, dest="saida_referencia",
                       help="saída de uma passada já rodada (ORCA ou xtb): o tempo de uma passada sai dela")
    json_flag(e_chk)

    cmp_p = est_sub.add_parser(
        "comparar-execucoes", help="compara execuções do mesmo cálculo, sub-cálculo por sub-cálculo",
        description="Compara duas ou mais saídas do mesmo cálculo (ORCA ou xtb) com a primeira: estado de convergência "
                    "(SCF do ORCA, SCC do xtb, otimização) e energias em todas as casas impressas, por job e por ciclo "
                    "de otimização. Com --entrada, compara também as entradas depois de normalizar o fim de linha "
                    "(CRLF × LF, quebra no fim do arquivo) e tirar a marca BOM. Código 4 = diferentes.")
    cmp_p.add_argument("saidas", nargs="*", help="saídas do programa; a primeira é a referência")
    cmp_p.add_argument("--entrada", action="append", default=[], help="entrada do cálculo (repita; a 1ª é a referência)")
    cmp_p.add_argument("--limite-energia", type=float, default=0.0, dest="limite_energia",
                       help="maior diferença aceita entre energias, em Eh (padrão 0: todas as casas iguais)")
    cmp_p.add_argument("--limite-ciclos-scf", type=int, default=None, dest="limite_ciclos_scf",
                       help="maior diferença aceita no número de ciclos do SCF (padrão: não reprova, só tira o 'iguais')")
    json_flag(cmp_p)

    dav_p = est_sub.add_parser(
        "andamento-tddft", help="andamento do Davidson do TD-DFT do ORCA e estimativa (faixa) do que falta",
        description="Lê uma saída do ORCA 6, terminada ou ainda sendo escrita, e mostra o estado do Davidson do "
                    "TD-DFT (TDA ou RPA; com tripletos, os dois blocos): convergiu, não convergiu, interrompido ou em "
                    "andamento. Em andamento, estima uma faixa de iterações e de tempo que faltam, contando os vetores "
                    "processados em cada iteração e a queda do resíduo; o tempo é o que o ORCA informa (TOTAL de cada "
                    "iteração), sem saber se é de parede ou de CPU. Sem a linha Generation of triplets, o 2º bloco só "
                    "é reconhecido quando aparece. Código de saída 0 em todos os estados. Só lê o arquivo: não abre o "
                    "banco.")
    dav_p.add_argument("saida", help="saída do ORCA (.out), pode estar sendo escrita")
    json_flag(dav_p)

    rot_p = est_sub.add_parser(
        "girar-diedros", help="gira diedros escolhidos de um XYZ pronto (rotação rígida do lado menor)",
        description="Gira cada diedro a-b-c-d pedido até o ângulo-alvo, movendo em bloco o lado menor da ligação b-c "
                    "(empate: o lado de c). Recusa ligação central em anel e rotação que muda as ligações (átomos que "
                    "encostam). Confere cada ângulo no arquivo gravado com a medida de diedro do PolyCalc e grava, ao "
                    "lado da saída, SAIDA.origem.json com o SHA-256 da entrada e da saída, as ligações giradas e os "
                    "ângulos antes e depois. Só lê e grava arquivos: não abre o banco.")
    rot_p.add_argument("entrada", help="XYZ da molécula (contagem, título e uma linha por átomo)")
    rot_p.add_argument("--base", type=int, choices=[0, 1], required=True,
                       help="base dos índices dos átomos: 1 = o 1º átomo do XYZ é o 1; 0 = é o 0")
    rot_p.add_argument("--diedro", action="append", required=True, metavar="a,b,c,d=GRAUS",
                       help="diedro e ângulo-alvo em graus, ex.: 5,4,6,10=30 (repita para girar vários)")
    rot_p.add_argument("--saida", required=True, help="XYZ girado a gravar")
    rot_p.add_argument("--sobrescrever", action="store_true", help="substitui a saída e a origem se já existirem")
    json_flag(rot_p)

    tor_p = est_sub.add_parser(
        "tabela-torcoes", help="tabela (CSV) das torções entre anéis do esqueleto de vários XYZ",
        description="Para cada XYZ, uma linha por ligação direta entre dois sistemas de anéis do esqueleto (o caminho "
                    "mais longo de anel em anel): os 4 átomos, φ, |φ|, desvio do plano e quadrante (syn até 90°, anti "
                    "acima), com o SHA-256 do arquivo. Sem --saida, o CSV sai no terminal. Só lê e grava arquivos: "
                    "não abre o banco.")
    tor_p.add_argument("xyz", nargs="+", help="arquivos XYZ (um por molécula)")
    tor_p.add_argument("--base", type=int, choices=[0, 1], required=True, help="base dos índices escritos na tabela")
    tor_p.add_argument("--saida", default=None, help="CSV a gravar (sem ela, o CSV vai para o terminal)")
    tor_p.add_argument("--sobrescrever", action="store_true", help="substitui o CSV se já existir")
    tor_p.add_argument("--incluir-laterais", action="store_true", dest="incluir_laterais",
                       help="inclui as torções de anéis pendurados fora do esqueleto (parte = lateral)")
    tor_p.add_argument("--comparar", action="store_true",
                       help="padrões conformacionais do mesmo oligômero: compara cada XYZ com o 1º (a referência) e "
                            "avisa (código 4) quando mudou outra torção além da escolhida")
    tor_p.add_argument("--escolhida", default=None, metavar="a,b,c,d",
                       help="com --comparar: a torção que deve mudar entre os padrões (átomos na --base; vale a "
                            "ligação central b-c); sem ela, o aviso sai quando mais de uma torção muda")
    tor_p.add_argument("--limiar", type=float, default=None, metavar="GRAUS",
                       help="com --comparar: |Δφ| acima disso conta como mudança (padrão: torsion_patterns do pacote "
                            "de padrões, senão 30)")
    tor_p.add_argument("--faixa-plana", type=float, default=None, dest="faixa_plana", metavar="GRAUS",
                       help="com --comparar: φ a até isso de 0°/±180° não tem lado, então a troca de sinal não conta "
                            "(padrão: torsion_patterns do pacote de padrões, senão 5)")
    json_flag(tor_p)

    unidade_help = "unidade repetitiva de referência, com [*:1] e [*:2] (ex.: [*:1]c1ccc([*:2])s1)"
    map_p = est_sub.add_parser(
        "mapa-fragmentos", help="mapa de fragmentos de um oligômero (XYZ pronto): os átomos de cada unidade",
        description="Corta o XYZ nas pontes do grafo que separam unidades inteiras (k unidades + 1 H da ponta) e "
                    "confere que cada pedaço tem o grafo da unidade de referência (regra oficial, elo-ponte). Se a "
                    "unidade não casa, recusa; com --por-aneis e uma conferência que concordou, usa os sistemas de "
                    "anéis (k por unidade, no sentido que repete a assinatura conferida). Grava MAPA.json com a "
                    "regra, o SHA-256 da entrada e do mapa e, no caminho por anéis, a conferência usada. Só lê e "
                    "grava arquivos: não abre o banco.")
    map_p.add_argument("entrada", help="XYZ do oligômero (pontas com H)")
    map_p.add_argument("--unidade", required=True, help=unidade_help)
    map_p.add_argument("--base", type=int, choices=[0, 1], required=True, help="base dos índices escritos no mapa")
    map_p.add_argument("--saida", required=True, help="mapa a gravar (JSON)")
    map_p.add_argument("--por-aneis", action="store_true", dest="por_aneis",
                       help="se a unidade não casar, usa o caminho por sistemas de anéis (pede --conferencia)")
    map_p.add_argument("--conferencia", default=None, metavar="CONF.json",
                       help="conferência gravada por conferir-mapa-aneis que concordou, com a mesma unidade")
    map_p.add_argument("--sobrescrever", action="store_true", help="substitui o mapa se já existir")
    json_flag(map_p)

    conf_p = est_sub.add_parser(
        "conferir-mapa-aneis", help="confere o caminho por anéis contra o mapa oficial num XYZ em que os dois saem",
        description="No mesmo XYZ, faz o mapa oficial (elo-ponte) e o mapa por sistemas de anéis e diz se k sistemas "
                    "seguidos dão exatamente as unidades oficiais e se o caminho por anéis, só com k e a assinatura "
                    "(elementos sem H de cada sistema), refaz o mapa oficial. Grava CONF.json com o resultado "
                    "(concorda ou discorda, com o motivo) e o seu SHA-256; mapa-fragmentos --por-aneis só aceita "
                    "uma conferência que concordou. Discorda: código 4. Só lê e grava arquivos: não abre o banco.")
    conf_p.add_argument("entrada", help="XYZ do oligômero em que o mapa oficial sai")
    conf_p.add_argument("--unidade", required=True, help=unidade_help)
    conf_p.add_argument("--base", type=int, choices=[0, 1], required=True,
                        help="base dos índices escritos na conferência")
    conf_p.add_argument("--saida", required=True, help="conferência a gravar (JSON)")
    conf_p.add_argument("--sobrescrever", action="store_true", help="substitui a conferência se já existir")
    json_flag(conf_p)

    ref_p = est_sub.add_parser(
        "partida-da-referencia", help="segunda partida de pontos da varredura a partir da geometria de referência",
        description="Na varredura relaxada cada ponto parte do anterior; outra torção do esqueleto pode trocar de "
                    "ramo no caminho. Para cada ponto escolhido (sem --pontos: os que trocaram de ramo), grava em "
                    "SAIDA/ponto_NNN/ a geometria de referência da varredura (dimero.xyz) com só o diedro varrido "
                    "girado até o ângulo do ponto (partida.xyz), o bloco $constrain do xtb que fixa esse diedro "
                    "(restricao.inp) e origem.json (SHA-256 da referência e da varredura, ângulos e as outras "
                    "torções do ponto). Não roda cálculo: otimize cada partida.xyz com o mesmo método e nível da "
                    "varredura, usando o xtb com a opção --input restricao.inp. Só lê e grava arquivos: não abre o banco.")
    ref_p.add_argument("varredura", help="pasta da etapa de varredura (xtbscan.log, dihedral.json e dimero.xyz)")
    ref_p.add_argument("--saida", required=True, help="pasta onde gravar ponto_NNN/ (criada se não existir)")
    ref_p.add_argument("--pontos", type=int, nargs="+", default=None, metavar="N",
                       help="números dos pontos, na ordem do xtbscan.log, a começar em 1 (padrão: os que trocaram "
                            "de ramo)")
    ref_p.add_argument("--limite-ramo", type=float, default=0.0, dest="limite_ramo", metavar="GRAUS",
                       help="variação das outras torções acima disso também é troca de ramo (padrão 0 = só a troca "
                            "de lado do plano)")
    ref_p.add_argument("--faixa-plana", type=float, default=5.0, dest="faixa_plana", metavar="GRAUS",
                       help="torção a até isso de 0° ou 180° não tem lado (padrão 5)")
    ref_p.add_argument("--constante-forca", type=float, default=None, dest="constante_forca",
                       help="constante de força da restrição do diedro, unidades do xtb (padrão: a do scan.inp da "
                            "pasta; sem ele, 0,5)")
    ref_p.add_argument("--sobrescrever", action="store_true", help="substitui ponto_NNN/ se já existir")
    json_flag(ref_p)


# --------------------------------------------------------------------------- #
# Saída
# --------------------------------------------------------------------------- #

def _emit(args: argparse.Namespace, data: dict, lines: list[str], code: int = EXIT_OK) -> int:
    """Sucesso (0), pendências (3) e divergência (4) vão para o stdout; recusa (1) vai inteira para o stderr."""
    stream = sys.stderr if code == EXIT_ERRO else sys.stdout
    if getattr(args, "json", False):
        doc = {"ok": code != EXIT_ERRO, **data}
        if code == EXIT_ERRO:
            doc = {"ok": False, "erro": lines[0] if lines else "recusado", **data}
        print(json.dumps(doc, ensure_ascii=False, indent=2, default=str), file=stream)
    else:
        for line in lines:
            print(line, file=stream)
    return code


def _fail(args: argparse.Namespace, message: str, detail: list[str] | None = None) -> int:
    if getattr(args, "json", False):
        print(json.dumps({"ok": False, "erro": message, "detalhes": detail or []}, ensure_ascii=False), file=sys.stderr)
    else:
        print(f"Recusado: {message}", file=sys.stderr)
        for item in detail or []:
            print(f"  - {item}", file=sys.stderr)
    return EXIT_ERRO


# --------------------------------------------------------------------------- #
# Caminhos
# --------------------------------------------------------------------------- #

def _input_file(path: str, max_bytes: int, what: str) -> Path:
    p = Path(path).expanduser()
    if not p.is_file():
        raise Recusado(f"{what} não encontrado ou não é um arquivo: {p}")
    if p.stat().st_size > max_bytes:
        raise Recusado(f"{what} maior que {max_bytes // (1024 * 1024)} MB: {p}")
    return p.resolve()


def _package_dir(path: str) -> Path:
    """Pasta de pacote aceita: existe, tem manifest.json e nenhum link aponta para fora dela."""
    root = Path(path).expanduser()
    if not root.is_dir():
        raise Recusado(f"Pasta não encontrada: {root}")
    root = root.resolve()
    if not (root / "manifest.json").is_file():
        raise Recusado(f"{root} não é um pacote do PolyCalc (falta manifest.json).")
    for item in root.rglob("*"):
        if item.is_symlink():
            target = item.resolve()
            if not target.is_relative_to(root):
                raise Recusado(f"Link para fora da pasta do pacote: {item.relative_to(root)}. "
                               "Copie o arquivo para dentro do pacote ou apague o link.")
    return root


def _output_dir(path: str) -> Path:
    out = Path(path).expanduser()
    if out.exists() and not out.is_dir():
        raise Recusado(f"A saída precisa ser uma pasta: {out}")
    return out.resolve()


# --------------------------------------------------------------------------- #
# Estudos
# --------------------------------------------------------------------------- #

def _find_study(s: Any, ref: str) -> Any | None:
    from sqlalchemy import select

    from .db import Project

    ref = (ref or "").strip()
    if not ref:
        return None
    for column in (Project.uid, Project.code, Project.name):
        found = list(s.scalars(select(Project).where(column == ref)))
        if len(found) > 1:
            raise Recusado(f"Mais de um estudo com '{ref}': " + ", ".join(p.uid for p in found) + ". Use o código PRJ-….")
        if found:
            return found[0]
    return None


def _study(s: Any, ref: str) -> Any:
    project = _find_study(s, ref)
    if project is None:
        raise Recusado(f"Estudo não encontrado: {ref}. Veja 'polycalc estudo listar'.")
    return project


def _study_row(p: Any) -> dict:
    from .services.structures import project_dict

    d = project_dict(p)
    return {k: d.get(k) for k in ("uid", "name", "code", "description", "n_monomers", "n_oligomers") if k in d}


# --------------------------------------------------------------------------- #
# Comandos
# --------------------------------------------------------------------------- #

# Comandos que só leem arquivos: não criam a pasta --home nem abrem o banco
_SEM_BANCO = frozenset({"comparar-execucoes", "andamento-tddft", "girar-diedros", "tabela-torcoes", "mapa-fragmentos",
                        "conferir-mapa-aneis", "partida-da-referencia", "selecionar", "conferir-selecao"})


def run(args: argparse.Namespace) -> int:
    from .config import load_settings
    from .db import Database
    from .db.migrate import MigrationError, ensure_schema
    from .services.errors import ServiceError

    settings: Any = None
    db: Any = None
    try:
        if args.estudo_command not in _SEM_BANCO:
            settings = load_settings(Path(args.home) if args.home else None)
            db = Database(settings.db_url)
            ensure_schema(settings, db.engine)
        handler = {"criar": _criar, "listar": _listar, "importar-polimeros": _importar_polimeros, "pacote": _pacote,
                   "importar-saidas": _importar_saidas, "exportar": _exportar,
                   "selecionar": _selecionar, "conferir-selecao": _conferir_selecao,
                   "geometrias": _geometrias, "tabelas": _tabelas, "envio": _envio,
                   "comparar-execucoes": _comparar_execucoes, "andamento-tddft": _andamento_tddft,
                   "girar-diedros": _girar_diedros,
                   "tabela-torcoes": _tabela_torcoes, "mapa-fragmentos": _mapa_fragmentos,
                   "conferir-mapa-aneis": _conferir_mapa_aneis,
                   "partida-da-referencia": _partida_da_referencia}[args.estudo_command]
        return handler(args, settings, db)
    except Recusado as exc:
        return _fail(args, str(exc))
    except ServiceError as exc:
        detail = exc.detail if isinstance(exc.detail, list) else ([exc.detail] if exc.detail else None)
        return _fail(args, str(exc), [str(d) for d in detail or []])
    except (MigrationError, OSError, ValueError) as exc:
        return _fail(args, str(exc))


def _criar(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from .services import structures as S

    with db.session() as s:
        existing = (_find_study(s, args.codigo) if args.codigo else None)
        if existing is None:
            existing = _find_study(s, args.nome)
            if existing is not None and args.codigo and existing.code and existing.code != args.codigo:
                raise Recusado(f"Já existe o estudo '{args.nome}' ({existing.uid}) com o código {existing.code}, "
                               f"não {args.codigo}. Use outro nome ou o código certo.")
        created = existing is None
        project = existing or S.create_project(s, {"name": args.nome, "code": args.codigo, "description": args.descricao})
        row = _study_row(project)
    verb = "criado" if created else "já existia"
    return _emit(args, {"criado": created, "estudo": row}, [f"{row['uid']}  {row['name']}  ({verb})"])


def _listar(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from sqlalchemy import select

    from .db import Project

    with db.session() as s:
        rows = [_study_row(p) for p in s.scalars(select(Project).order_by(Project.name))]
    lines = [f"{r['uid']}  {r['name']}" + (f"  [{r['code']}]" if r.get("code") else "")
             + (f"  {r['n_monomers']} polímero(s)" if r.get("n_monomers") is not None else "") for r in rows]
    return _emit(args, {"estudos": rows}, lines or ["Nenhum estudo. Crie com: polycalc estudo criar NOME"])


def _importar_polimeros(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from .services import structures as S

    path = _input_file(args.csv, CSV_MAX_BYTES, "CSV")
    try:
        content = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise Recusado(f"O CSV precisa estar em UTF-8: {path.name}") from exc
    with db.session() as s:
        project = _study(s, args.estudo)
        result = S.import_units_csv(s, project, content, args.n)
        study = project.uid
    data = {"estudo": study, "importados": len(result["created"]), "ja_existiam": len(result["skipped"]),
            "erros": len(result["errors"]), "itens": result["created"], "recusados": result["errors"],
            "repetidos": result["skipped"]}
    lines = [f"{study}: {data['importados']} importado(s), {data['ja_existiam']} já existia(m), {data['erros']} com erro."]
    lines += [f"  linha {e['line']} {e['name'] or '?'} ({e['variant']}): {e['error']}" for e in result["errors"]]
    if not result["created"] and not result["skipped"]:
        code = EXIT_ERRO
    else:
        code = EXIT_PARCIAL if result["errors"] else EXIT_OK
    return _emit(args, data, lines, code)


def _load_config(path: str | None) -> dict:
    if not path:
        return {}
    p = _input_file(path, 1024 * 1024, "Arquivo de configuração")
    try:
        doc = json.loads(p.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise Recusado(f"Configuração inválida ({p.name}): {exc}") from exc
    if not isinstance(doc, dict):
        raise Recusado("A configuração precisa ser um objeto JSON com 'stages'.")
    return doc.get("config", doc) if isinstance(doc.get("config"), dict) else doc


def _rule(source: Any, *, from_file: bool = True) -> dict[str, Any]:
    """Regra de seleção conferida: do arquivo ou do campo ``selection`` de uma configuração (só o objeto, nunca um caminho)."""
    from .pipeline import rule_selection as RS

    try:
        return RS.load_rule(source) if from_file else RS.validate(source)
    except RS.SelectionError as exc:
        raise Recusado(str(exc)) from exc


def _selecionar(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from .files import atomic_write_text
    from .pipeline import rule_selection as RS

    selection = RS.evaluate(_rule(args.regra))
    out = _output_file(args.saida, args.sobrescrever, [args.regra])
    table = _output_file(args.tabela, args.sobrescrever, [args.regra, args.saida], "A tabela") if args.tabela else None
    if table is not None and str(table.resolve()).casefold() == str(out.resolve()).casefold():
        raise Recusado("--saida e --tabela apontam para o mesmo arquivo.")
    atomic_write_text(out, json.dumps(selection, ensure_ascii=False, indent=2) + "\n")
    if table is not None:
        atomic_write_text(table, RS.table_csv(selection))
    lines = _selection_lines(selection)
    lines += [f"  gravado: {p}" for p in (out, table) if p is not None]
    return _emit(args, {"selecao": selection, "arquivos": [str(p) for p in (out, table) if p is not None]}, lines)


def _selection_lines(selection: dict[str, Any]) -> list[str]:
    from .pipeline import rule_selection as RS

    count = selection["contagem"]
    ties = [c["nome"] for c in selection["casos"] if c["igual_ao_limiar"]]
    lines = [f"Regra: {selection['regra']}. {len(selection['selecionados'])} selecionado(s) de {count['casos']} caso(s): "
             f"{count[RS.BY_RULE]} pela regra, {count[RS.BY_HAND]} à mão. {count[RS.NO_VALUE]} sem valor."]
    lines += [f"  selecionado: {c['nome']}" + (f" (à mão em {c['data_inclusao']}: {c['motivo_inclusao']})"
                                             if c["situacao"] == RS.BY_HAND else "")
              for c in selection["casos"] if c["selecionado"]]
    lines += [f"  sem valor: {c['nome']} ({c['motivo_sem_valor']})" for c in selection["casos"]
              if c["situacao"] == RS.NO_VALUE]
    if ties:
        lines.append(f"  valor igual ao limiar ({selection['valor_igual_ao_limiar']} por esta comparação): {', '.join(ties)}")
    return lines


def _conferir_selecao(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from .pipeline import rule_selection as RS

    selection = RS.evaluate(_rule(args.regra))
    try:
        gone = RS.missing(selection["selecionados"], RS.table_names(args.tabela, args.coluna))
    except RS.SelectionError as exc:
        raise Recusado(str(exc)) from exc
    total = len(selection["selecionados"])
    lines = [f"{total - len(gone)} de {total} selecionado(s) na coluna «{args.coluna}» de {Path(args.tabela).name}."]
    lines += [f"  FALTA na tabela: {name}" for name in gone]
    return _emit(args, {"selecionados": selection["selecionados"], "faltando": gone,
                        "regra_sha256": selection["regra_sha256"]}, lines, EXIT_PARCIAL if gone else EXIT_OK)


def _pacote(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from . import presets
    from .pipeline import rule_selection as RS
    from .pipeline import service as P
    from .runners import InlineRunner
    from .services.updates import source_root

    active = presets.load(settings.home, repo_root=source_root())
    config = _load_config(args.config)
    if args.n:
        config.setdefault("stages", {}).setdefault("oligomer", {}).setdefault("params", {})["n_units"] = args.n
    config["reuse_geometries"] = not args.regerar_geometrias
    if args.permitir_troca_conformero:
        config["allow_unit_conformer_switch"] = True
    if args.carga_declarada:
        config["charge_declared"] = True
    if args.selecao:
        if args.nome:
            raise Recusado("Use --selecao ou --nome, não os dois. Para incluir um caso fora da regra, use «manuais» no "
                           "arquivo da regra, com data e motivo.")
        config["selection"] = _rule(args.selecao)
    selection = (RS.evaluate(_rule(config["selection"], from_file=False)) if config.get("selection") is not None
                 else None)
    names = args.nome
    if selection is not None and not names:
        names = selection["selecionados"]
        if not names:
            raise Recusado(f"Nenhum caso selecionado pela regra ({selection['regra']}): nenhum pacote gerado.")
    with db.session() as s:
        study = _study(s, args.estudo)
        project_uid = study.uid
        outside = [] if selection is None else _names_outside_rule(s, study, args.variante, selection)
    payload = {"project_uid": project_uid, "variant": args.variante, "mode": "package", "config": config,
               "names": names}
    result = P.start_batch(db, settings, InlineRunner(db), payload)
    pacotes: list[dict[str, Any]] = []
    falhas = list(result["failed"])
    with db.session() as s:
        for item in result["created"]:
            pipe = P.get_pipeline(s, item["uid"])
            if pipe.status == "ready" and pipe.package_dir:
                pacotes.append({"pipeline": pipe.uid, "nome": pipe.name, "pasta": pipe.package_dir, "zip": pipe.zip_path,
                                "oligomeros": sorted(pipe.molecule_dirs), "avisos": list(pipe.warnings or []),
                                "geometrias": _package_geometries(Path(pipe.package_dir))})
            else:
                falhas.append({"name": pipe.name, "reason": "; ".join(pipe.errors or []) or f"status {pipe.status}"})
    data = {"estudo": project_uid, "padroes": active.get("message"), "pacotes": pacotes,
            "falhas": [{"nome": f["name"], "motivo": f["reason"]} for f in falhas]}
    lines = [f"{project_uid}: {len(pacotes)} pacote(s) pronto(s), {len(falhas)} com falha."]
    lines += [f"  {p['nome']}: {p['pasta']}" for p in pacotes]
    lines += [f"  FALHOU {f['name']}: {f['reason']}" for f in falhas]
    if not args.carga_declarada and any("marque a confirmação" in str(f["reason"]) for f in falhas):
        dica = ("Na CLI, a confirmação de carga é --carga-declarada (ou charge_declared: true no --config), "
                "depois de declarar carga e multiplicidade das etapas quânticas no --config.")
        data["dica"] = dica
        lines.append(f"Dica: {dica}")
    divergent = [f"{p['nome']}/{d}" for p in pacotes for d, g in p["geometrias"].items() if g.get("divergent")]
    data["divergencias"] = divergent
    lines += [f"  DIVERGE {d}: geometria de partida diferente da salva (veja os avisos do pacote)" for d in divergent]
    gone: list[str] = []
    if selection is not None:
        # Selecionado conta como presente só com geometria de partida: pacote sem ela não calcula nada.
        gone = RS.missing(names, [p["nome"] for p in pacotes if p["geometrias"]])
        data["selecao"] = {**selection, "faltando": gone, "fora_da_regra": outside}
        lines += _selection_lines(selection)
        lines += [f"  FALTA pacote do selecionado: {name}" for name in gone]
        if outside:
            lines.append(f"  AVISO: no estudo, mas não em «casos» da regra: {', '.join(outside)}")
    if pacotes:
        lines.append("Rode 'bash run.sh' em cada pasta (ou envie ao cluster) e depois: polycalc estudo importar-saidas")
    code = EXIT_ERRO if not pacotes else (EXIT_PARCIAL if falhas or gone else (EXIT_DIVERGENTE if divergent else EXIT_OK))
    return _emit(args, data, lines, code)


def _names_outside_rule(s: Any, study: Any, variant: str, selection: dict[str, Any]) -> list[str]:
    """Polímeros do estudo (na variante) que a regra não avaliou: nem valor, nem «sem_valor»."""
    from sqlalchemy import select

    from .db import MonomerUnit

    evaluated = {c["nome"] for c in selection["casos"]}
    return [name for name in s.scalars(select(MonomerUnit.name).where(
        MonomerUnit.project_id == study.id, MonomerUnit.variant == variant).order_by(MonomerUnit.name))
        if name not in evaluated]


def _package_geometries(root: Path) -> dict:
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    geometries = manifest.get("geometries") if isinstance(manifest, dict) else None
    return geometries if isinstance(geometries, dict) else {}


def _geometrias(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from .pipeline import geometry_store as G

    with db.session() as s:
        study = _study(s, args.estudo).uid
    try:
        if args.geometrias_command == "exportar":
            target = Path(args.saida).expanduser()
            if target.is_dir() or target.is_symlink():
                raise Recusado(f"A saída precisa ser um arquivo (não pasta nem link): {target}")
            if target.exists() and not args.sobrescrever:
                raise Recusado(f"Já existe (use --sobrescrever): {target}")
            bundle = G.export_bundle(settings.home, study)
            if not bundle["entries"]:
                raise Recusado(f"O estudo {study} ainda não tem geometrias de partida salvas (gere um pacote antes).")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(bundle, ensure_ascii=False, indent=1), encoding="utf-8")
            n = sum(len(e["oligomers"]) for e in bundle["entries"])
            data = {"estudo": study, "arquivo": str(target.resolve()), "receitas": len(bundle["entries"]), "oligomeros": n}
            return _emit(args, data, [f"{study}: {len(bundle['entries'])} receita(s), {n} geometria(s) → {target}"])
        if args.geometrias_command == "importar":
            path = Path(args.arquivo).expanduser()
            if path.is_symlink():
                raise Recusado(f"O arquivo não pode ser um link: {path}")
            result = G.import_bundle(settings.home, study, G.read_bundle(path), replace=args.substituir)
            data = {"estudo": study, **result}
            return _emit(args, data, [f"{study}: {result['receitas']} receita(s) gravada(s), {result['oligomeros']} "
                                      f"geometria(s); {result['iguais']} já eram iguais."])
        if args.geometrias_command in ("cortar", "estender"):
            return _geometrias_vizinho(args, settings, db, study)
        rows = G.check_package(settings.home, study, _package_dir(args.pasta))
    except G.GeometryStoreError as exc:
        raise Recusado(str(exc)) from exc
    counts = {k: sum(1 for r in rows if r["situacao"] == k)
              for k in ("igual", "quase_igual", "divergente", "sem_registro", "sem_geometria")}
    data = {"estudo": study, "oligomeros": rows, **counts}
    lines = [f"{study}: {counts['igual']} igual(is), {counts['quase_igual']} quase igual(is), {counts['divergente']} "
             f"divergente(s), {counts['sem_registro']} sem registro, {counts['sem_geometria']} sem geometria."]
    lines += [f"  {r['oligomero']}: {r['situacao']}" + (f" (RMSD {r['rmsd_A']} Å)" if r.get("rmsd_A") else "")
              for r in rows if r["situacao"] != "igual"]
    if counts["divergente"]:
        return _emit(args, data, lines, EXIT_DIVERGENTE)
    return _emit(args, data, lines, EXIT_PARCIAL if counts["sem_registro"] or counts["sem_geometria"] else EXIT_OK)


def _geometrias_vizinho(args: argparse.Namespace, settings: Any, db: Any, study: str) -> int:
    from sqlalchemy import select

    from .db import MonomerUnit
    from .pipeline import geometry_neighbor as GN
    from .pipeline import geometry_store as G
    from .pipeline.geometry import GeometryError
    from .services import structures as S

    is_cut = args.geometrias_command == "cortar"
    parent_n = int(args.de_n)
    if is_cut and not (2 <= parent_n <= 50):
        raise Recusado("--de-n para cortar precisa ficar entre 2 e 50.")
    if not is_cut and not (1 <= parent_n <= 49):
        raise Recusado("--de-n para estender precisa ficar entre 1 e 49.")
    xyz_path = Path(args.xyz).expanduser()
    if xyz_path.is_symlink():
        raise Recusado(f"O arquivo XYZ não pode ser um link simbólico: {xyz_path}")
    xyz_file = _input_file(str(xyz_path), 20 * 1024 * 1024, "Arquivo XYZ")
    try:
        parent_xyz = xyz_file.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise Recusado(f"O XYZ precisa estar em UTF-8: {xyz_file.name}") from exc

    with db.session() as s:
        project = _study(s, study)
        mon = s.scalar(select(MonomerUnit).where(
            MonomerUnit.project_id == project.id,
            MonomerUnit.name == args.polimero,
            MonomerUnit.variant == args.variante,
        ))
        if mon is None or not mon.templates:
            raise Recusado(f"Polímero '{args.polimero}' ({args.variante}) não encontrado no estudo {study}.")
        template = mon.templates[0].template_smiles
        poly_name = mon.name

    try:
        if is_cut:
            geo, meta = GN.cut_oligomer(template, parent_xyz, parent_n, end=args.ponta, cap=args.tampa)
            rec = G.recipe(template, {"builder": "neighbor_cut", "method": "corte", "dihedral": "none"})
            op = "corte"
        else:
            geo, meta = GN.extend_oligomer(template, parent_xyz, parent_n, dihedral=args.diedro, end=args.ponta)
            rec = G.recipe(template, {"builder": "neighbor_extend", "method": "extensao", "dihedral": args.diedro})
            op = "extensao"
        target_n = int(meta["target_n_units"])
        prov = G.provenance(geo, rec, target_n, source=op, derived_meta=meta)
        stem = S.safe_name(f"{poly_name}_N{target_n}_{op}")
        written = G.write_derived_output(Path(args.saida), stem, geo, prov)
        preserved_prev: str | None = None
        if args.salvar_no_estudo:
            entry = G.load_entry(settings.home, study, G.recipe_key(rec)) or G.new_entry(rec)
            prev = G.set_oligomer_preserve(entry, target_n, geo, prov)
            if prev is not None:
                preserved_prev = prev["sha256"]
            G.save_entry(settings.home, study, entry)
    except (GeometryError, G.GeometryStoreError, ValueError) as exc:
        raise Recusado(str(exc)) from exc

    data = {
        "estudo": study,
        "polimero": poly_name,
        "variante": args.variante,
        "origem": op,
        "n_mae": parent_n,
        "n_alvo": target_n,
        "parent_sha256": meta["parent_sha256"],
        "coords_sha256": prov["coords_sha256"],
        "diedros": geo.dihedrals,
        "pasta": written["dir"],
        "xyz": written["xyz"],
        "proveniencia": written["provenance"],
        "versao": written["version"],
        "anterior_preservada_sha256": preserved_prev,
        "avisos": geo.warnings,
    }
    lines = [
        f"{study}: {poly_name} N={parent_n}→{target_n} ({op}, v{written['version']}) → {written['xyz']}",
        f"  hash mãe: {meta['parent_sha256'][:12]} · hash novo: {prov['coords_sha256'][:12]}",
    ]
    lines += [f"  AVISO: {w}" for w in geo.warnings]
    return _emit(args, data, lines)


def _read_csv_safe(path_str: str, what: str) -> Any:
    import pandas as pd

    raw = Path(path_str).expanduser()
    if raw.is_symlink():
        raise Recusado(f"{what} não pode ser um link simbólico: {raw}")
    p = _input_file(str(raw), CSV_MAX_BYTES, what)
    try:
        return pd.read_csv(p, encoding="utf-8-sig")
    except (UnicodeDecodeError, ValueError, pd.errors.EmptyDataError, pd.errors.ParserError) as exc:
        raise Recusado(f"{what} ilegível ({p.name}): {exc}") from exc


def _tabelas(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from .files import atomic_write_text
    from .services import tables as T

    cmd = args.tabelas_command
    if cmd == "juntar":
        df_s = _read_csv_safe(args.estruturas, "CSV de estruturas")
        df_t = _read_csv_safe(args.alvos, "CSV de alvos")
        target = Path(args.saida).expanduser()
        if target.is_symlink() or target.is_dir():
            raise Recusado(f"A saída precisa ser um arquivo comum (não pasta nem link): {target}")
        if target.exists() and not args.sobrescrever:
            raise Recusado(f"Já existe (use --sobrescrever): {target}")
        res = T.join_by_inchikey(
            df_s,
            df_t,
            key_col=args.chave,
            targets_key_col=args.chave_alvos,
            name_col=args.coluna_nome,
            expected_systems=args.esperado_sistemas,
            expected_rows=args.esperado_linhas,
            required_systems=args.obrigatorio,
            allow_extra_structures=args.permitir_extras_estruturas,
            allow_extra_targets=args.permitir_extras_alvos,
            allow_many_targets=args.permitir_multiplos_alvos,
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(target, res["data"].to_csv(index=False, lineterminator="\n"))
        rep = res["report"]
        data = {"arquivo": str(target.resolve()), **rep}
        lines = [f"Junção concluída ({rep['n_systems']} sistema(s), {rep['n_rows']} linha(s)) → {target}"]
        lines += [f"  AVISO: {w}" for w in rep["warnings"]]
        return _emit(args, data, lines)

    if cmd == "versionar":
        raw_df = _read_csv_safe(args.csv, "CSV de estruturas")
        res = T.save_structure_table_version(
            Path(args.saida),
            args.nome,
            raw_df,
            strict_radicals=not args.permitir_radicais,
            must_be_identical=args.deve_ser_identico,
            fail_on_regression=not args.permitir_regressao,
        )
        lines = [
            f"{args.nome} v{res['version']} gravada ({res['report']['n_rows']} linha(s), sha256 {res['sha256'][:12]}) → {res['csv']}"
        ]
        if res["regression"]:
            reg = res["regression"]
            lines.append(
                f"  regressão contra v{res['previous_version']}: {reg['n_unchanged']} igual(is), "
                f"{len(reg['changed'])} alterado(s), {len(reg['added'])} novo(s), "
                f"{len(reg['removed'])} removido(s), {len(reg['renamed'])} renomeado(s)"
            )
        lines += [f"  AVISO: {w}" for w in res["report"]["warnings"]]
        return _emit(args, res, lines)

    if cmd == "comparar":
        prev_df = _read_csv_safe(args.anterior, "CSV anterior")
        curr_df = _read_csv_safe(args.atual, "CSV atual")
        reg = T.compare_structure_versions(prev_df, curr_df, must_be_identical=args.deve_ser_identico)
        lines = [
            f"Comparação: {reg['n_unchanged']} igual(is), {len(reg['changed'])} alterado(s), "
            f"{len(reg['added'])} novo(s), {len(reg['removed'])} removido(s), {len(reg['renamed'])} renomeado(s)."
        ]
        lines += [f"  VIOLAÇÃO: {v['item']} ({v['reason']})" for v in reg["regression_violations"]]
        code = EXIT_ERRO if (args.falhar_regressao and not reg["regression_ok"]) else EXIT_OK
        return _emit(args, reg, lines, code)

    if cmd == "limpar-2d":
        from .descriptors.cleaning import clean_descriptors_2d

        raw_df = _read_csv_safe(args.csv, "CSV de descritores 2D")
        out_csv = Path(args.saida).expanduser()
        out_rep = Path(args.relatorio).expanduser()
        for label, p in (("saída", out_csv), ("relatório", out_rep)):
            if p.is_symlink() or p.is_dir():
                raise Recusado(f"O arquivo de {label} precisa ser um arquivo comum (não pasta nem link): {p}")
            if p.exists() and not args.sobrescrever:
                raise Recusado(f"Já existe (use --sobrescrever): {p}")
        res = clean_descriptors_2d(
            raw_df,
            corr_threshold=args.correlacao,
            extreme_scale_threshold=args.escala_extrema,
            log_columns=args.log,
            auto_log_extreme=args.auto_log,
        )
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        out_rep.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(out_csv, res["data"].to_csv(index=False, lineterminator="\n"))
        atomic_write_text(out_rep, json.dumps(res["audit"], ensure_ascii=False, indent=2, allow_nan=False))
        aud = res["audit"]
        data = {"arquivo": str(out_csv.resolve()), "relatorio": str(out_rep.resolve()), "auditoria": aud}
        lines = [
            f"Descritores 2D limpos: {aud['n_features_retained']}/{aud['n_features_input']} coluna(s) retida(s), "
            f"{aud['n_dropped_quality']} removida(s) por qualidade, {aud['n_duplicates_dropped']} duplicada(s), "
            f"posto {aud['matrix_rank']}, {len(aud['correlated_groups'])} grupo(s) correlacionado(s) → {out_csv}"
        ]
        return _emit(args, data, lines)

    if cmd == "congelar":
        from .services.freeze import freeze_dataset

        df_2d = _read_csv_safe(args.descritores, "CSV de descritores 2D")
        df_q = _read_csv_safe(args.quanticos, "CSV de propriedades quânticas")
        res = freeze_dataset(
            df_2d,
            df_q,
            Path(args.saida),
            args.nome,
            key_col=args.chave,
            energy_col=args.coluna_energia,
            expected_systems=args.esperado_sistemas,
            required_systems=args.obrigatorio,
            allow_numeric_changes=args.permitir_mudanca_numerica,
        )
        lines = [
            f"{args.nome} v{res['version']} congelada ({res['n_rows']}×{res['n_columns']}, "
            f"sha256 {res['sha256'][:12]}) → {res['csv']}"
        ]
        return _emit(args, res, lines)

    from .services.freeze import reconcile_partial_batch

    df_curr = _read_csv_safe(args.atual, "CSV do lote atual")
    df_rep = _read_csv_safe(args.refeitos, "CSV de sistemas refeitos")
    res = reconcile_partial_batch(
        df_curr,
        df_rep,
        Path(args.saida),
        args.nome,
        key_col=args.chave,
        allow_new_systems=args.permitir_novos,
    )
    lines = [
        f"{args.nome} v{res['version']} reconsolidada: {len(res['replaced_keys'])} substituído(s), "
        f"{len(res['preserved_keys'])} preservado(s), {len(res['added_keys'])} novo(s) → {res['csv']}"
    ]
    return _emit(args, res, lines)


def _importar_saidas(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from sqlalchemy import select

    from .db import CalculationRun
    from .pipeline import service as P

    root = _package_dir(args.pasta)
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise Recusado(f"manifest.json ilegível: {exc}") from exc
    uid = manifest.get("pipeline_uid") if isinstance(manifest, dict) else None
    if not isinstance(uid, str) or not PIPELINE_UID.match(uid):
        raise Recusado("manifest.json sem um código de pipeline válido.")
    with db.session() as s:
        project = _study(s, args.estudo)
        pipe = P.get_pipeline(s, uid)
        if pipe.project_id != project.id:
            raise Recusado(f"O pacote {uid} não é do estudo {project.uid}.")
        study = project.uid
    if args.gap_suspeito is not None and (not math.isfinite(args.gap_suspeito) or args.gap_suspeito <= 0):
        raise Recusado("--gap-suspeito precisa ser um número positivo (em eV).")
    result = P.import_results(db, settings, uid, root, xtb_gap_suspect_eV=args.gap_suspeito)
    with db.session() as s:
        runs = list(s.scalars(select(CalculationRun).where(CalculationRun.uid.in_(result["imported"]))))
        by_status = {st: sum(1 for r in runs if r.status == st) for st in ("completed", "completed_with_warnings", "failed")}
        suspects = sum(1 for r in runs if (r.run_metadata or {}).get("xtb_suspect"))
        failures = [{"etapa": r.module, "erros": list(r.errors or [])} for r in runs if r.status == "failed"]
    geom_warnings = list(result.get("geometry_warnings") or [])
    version_warnings = list(result.get("version_warnings") or [])
    data = {"estudo": study, "pipeline": uid, "status": result["status"], "importados": len(runs),
            "com_avisos": by_status["completed_with_warnings"], "suspeitos": suspects,
            "com_falha": by_status["failed"], "falhas": failures, "avisos_geometria": geom_warnings,
            "avisos_versao": version_warnings,
            "interrompidas": list(result.get("aborted") or []), "sem_resultado": list(result.get("no_result") or []),
            "pacote_interrompido": result.get("package_signal") or None}
    # run.sh interrompido, etapas interrompidas por sinal ou sem resultado. Na CLI não há "este cálculo" para abrir:
    # a frase das etapas é sempre a do pacote (rodar o run.sh e trazer de volta).
    ending = P.end_text({**result, "package_pending": True})
    lines = [f"{uid}: {len(runs)} resultado(s) importado(s) · {by_status['completed']} ok · "
             f"{by_status['completed_with_warnings']} com aviso"
             + (f" ({suspects} suspeito(s))" if suspects else "")
             + f" · {by_status['failed']} com falha · status {result['status']}"]
    lines += [f"  GEOMETRIA: {w}" for w in geom_warnings]
    lines += [f"  VERSÃO: {w}" for w in version_warnings]
    if ending and not (result.get("aborted") or result.get("no_result")):  # só o run.sh interrompido: sem a ação
        ending += " Rode `bash run.sh` de novo e importe outra vez."
    lines += [f"  PENDENTE: {ending}"] if ending else []
    if not runs:
        lines.append("Nenhuma etapa concluída encontrada (as etapas têm .polycalc_status = completed?).")
        return _emit(args, data, lines, EXIT_PARCIAL)
    return _emit(args, data, lines, EXIT_PARCIAL if by_status["failed"] or ending else EXIT_OK)


def _exportar(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from .modules.registry import MODULES
    from .services import datasets as D
    from .services import structures as S

    out = _output_dir(args.saida)
    with db.session() as s:
        project = _study(s, args.estudo)
        modules = args.modulo or sorted(m for m in D.available_protocols(s, project.uid)
                                        if m in MODULES and MODULES[m].mode != "planned")
        if not modules:
            raise Recusado(f"O estudo {project.uid} ainda não tem resultados importados para exportar.")
        name = args.nome or "cli"
        # Mesmo nome que export_dataset dá aos arquivos: a saída é conferida antes de o dataset existir.
        stem = S.safe_name(f"{project.name}_{name}")
        targets = {fmt: out / f"{stem}.{fmt}" for fmt in FORMATOS[args.formato]}
        # As linhas da aba "sobre" vão junto em qualquer formato, como na tela: quem pede só o CSV também as recebe.
        targets["sobre"] = out / f"{stem}.sobre.json"
        links = [str(t) for t in targets.values() if t.is_symlink()]
        if links:
            raise Recusado("Na pasta de saída há um link com o nome do arquivo; apague-o antes: " + ", ".join(links))
        clash = [str(t) for t in targets.values() if t.exists()]
        if clash and not args.sobrescrever:
            raise Recusado("Já existe na pasta de saída (use --sobrescrever): " + ", ".join(clash))
        config: dict = {"mode": args.linha, "modules": [{"module": m} for m in modules]}
        dataset = D.export_dataset(s, settings, project.uid, name, config)
        files = {k: Path(v) for k, v in (dataset.files or {}).items()}
        series_alerts = ((dataset.report or {}).get("alerts") or {}).get("series") or {"energy": [], "trend": []}
        series_msgs = [a["message"] for a in (*series_alerts.get("energy", []), *series_alerts.get("trend", []))]
        info = {"dataset": dataset.uid, "linhas": dataset.n_rows, "colunas": dataset.n_columns, "estudo": project.uid}
        checks = _selection_checks(s, project, dataset, files["csv"], modules, bool(args.modulo))
    out.mkdir(parents=True, exist_ok=True)
    for fmt, target in targets.items():
        shutil.copyfile(files[fmt], target)
    data = {**info, "modulos": modules, "arquivos": {fmt: str(t) for fmt, t in targets.items()},
            "avisos_serie": series_msgs, "selecoes": checks}
    lines = [f"{info['estudo']}: {info['linhas']} linha(s) × {info['colunas']} coluna(s) ({', '.join(modules)})"]
    lines += [f"  {fmt}: {t}" for fmt, t in targets.items()]
    lines += [f"  SERIE: {m}" for m in series_msgs]
    for check in checks:
        lines += [f"  FALTA na tabela: {name}, selecionado por «{check['regra']}», sem resultado de {module} vindo dos pacotes dela"
                  for module, names in check["faltando"].items() for name in names]
        if check["nao_conferidos"]:
            lines.append(f"  Seleção «{check['regra']}» ficou sem conferir em {', '.join(check['nao_conferidos'])} "
                         "(fora do --modulo pedido)")
    return _emit(args, data, lines, EXIT_PARCIAL if any(c["faltando"] for c in checks) else EXIT_OK)


def _selection_checks(s: Any, project: Any, dataset: Any, table: Path, modules: list[str],
                      chosen_modules: bool) -> list[dict[str, Any]]:
    """Cada seleção por regra do estudo contra a tabela exportada: todo selecionado precisa ter resultado das etapas
    pedidas vindo de um pacote dela (o de um pacote anterior, sem a regra, não conta). Regra revista (mesma medida, na
    mesma variante) vale a do pacote mais recente."""
    import csv

    from sqlalchemy import select

    from .db import CalculationRun, MonomerUnit, Oligomer, PipelineRun, RepeatUnitTemplate
    from .modules.registry import MODULES
    from .pipeline import rule_selection as RS
    from .pipeline.service import EXEC_STAGES
    from .services.datasets import VALID_RUN_STATUS

    latest: dict[tuple[str, str], tuple[dict[str, Any], set[str]]] = {}
    packages: dict[str, tuple[str, str, str]] = {}   # pacote com seleção → regra, variante e polímero
    for pipe, variant, polymer in s.execute(select(PipelineRun, MonomerUnit.variant, MonomerUnit.name).join(
            MonomerUnit, PipelineRun.monomer_id == MonomerUnit.id).where(PipelineRun.project_id == project.id)
            .order_by(PipelineRun.created_at, PipelineRun.id)):
        rule = (pipe.config or {}).get("selection")
        if not rule:
            continue
        selection = RS.evaluate(rule)
        packages[pipe.uid] = (selection["regra_sha256"], variant, polymer)
        key = (rule["medida"]["nome"], variant)
        asked = pipe.config.get("stages") or {}
        stages = {sid for sid in EXEC_STAGES if (asked.get(sid) or {}).get("enabled")
                  and sid in MODULES and MODULES[sid].mode != "planned"}
        before = latest.get(key)
        same = before is not None and before[0]["regra_sha256"] == selection["regra_sha256"]
        latest[key] = (selection, stages | (before[1] if same and before else set()))
    if not latest:
        return []
    # Substituída também vale: a tabela mostra a execução mais recente do polímero, que pode ser de outro pacote.
    ran: dict[tuple[str, str, str], set[str]] = {}
    for module, params in s.execute(
            select(CalculationRun.module, CalculationRun.parameters)
            .join(Oligomer, CalculationRun.oligomer_id == Oligomer.id)
            .join(RepeatUnitTemplate, Oligomer.template_id == RepeatUnitTemplate.id)
            .join(MonomerUnit, RepeatUnitTemplate.monomer_id == MonomerUnit.id)
            .where(MonomerUnit.project_id == project.id, CalculationRun.status.in_(VALID_RUN_STATUS))):
        if (package := packages.get(str((params or {}).get("pipeline")))) is not None:
            ran.setdefault((package[0], package[1], module), set()).add(package[2])
    with table.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    prefixes = {m["module"]: m["prefix"] for m in (dataset.report or {}).get("modules") or []}
    out = []
    for (_measure, variant), (selection, stages) in sorted(latest.items()):
        checked = sorted(m for m in stages if m in modules or not chosen_modules)
        gone = {}
        for m in checked:
            shown = [r["polymer"] for r in rows if r["variant"] == variant and r.get(f"{prefixes.get(m)}run_uid")]
            absent = {*RS.missing(selection["selecionados"], shown),
                      *RS.missing(selection["selecionados"], ran.get((selection["regra_sha256"], variant, m), ()))}
            gone[m] = [name for name in selection["selecionados"] if name in absent]
        out.append({"regra": selection["regra"], "regra_sha256": selection["regra_sha256"], "variante": variant,
                    "selecionados": selection["selecionados"], "conferidos": checked,
                    "nao_conferidos": sorted(stages - set(checked)),
                    "faltando": {m: names for m, names in gone.items() if names}})
    return out


# --------------------------------------------------------------------------- #
# Envio: checagem de memória e de nó
# --------------------------------------------------------------------------- #

ENVIO_MAX_BYTES = 2 * 1024 * 1024
NOS_MAX_BYTES = 20 * 1024 * 1024
SAIDA_MAX_BYTES = 1024 * 1024 * 1024
MAX_PASSADAS = 100_000


def _read_text_safe(path_str: str, max_bytes: int, what: str) -> tuple[Path, str]:
    raw = Path(path_str).expanduser()
    if raw.is_symlink():
        raise Recusado(f"{what} não pode ser um link simbólico: {raw}")
    p = _input_file(str(raw), max_bytes, what)
    try:
        return p, p.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise Recusado(f"{what} não é texto UTF-8 ({p.name}).") from exc


def _envio(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from .pipeline import sizing

    config = sizing.load_local_config(settings.home)
    limit = sizing.validate_limit(args.limite) if args.limite is not None else config.limit
    overhead = sizing.validate_overhead(args.folga_mb) if args.folga_mb is not None else config.overhead_mb_per_proc
    excluded = list(config.excluded)
    if args.excluidos:
        excluded += sizing.parse_exclusions(_read_text_safe(args.excluidos, ENVIO_MAX_BYTES, "Lista de exclusão")[1])
    jobs = []
    for entry in args.entrada:
        p, text = _read_text_safe(entry, ENVIO_MAX_BYTES, "Input")
        job = sizing.parse_orca_resources(text, p.name)
        if job is None:
            raise Recusado(f"{p.name} não parece input do ORCA (sem linha '!' nem %pal/%maxcore).")
        jobs.append(job)
    queue = None
    if args.fila:
        p, text = _read_text_safe(args.fila, ENVIO_MAX_BYTES, "Script de fila")
        queue = sizing.parse_queue_script(text, p.name)
        if queue is None:
            raise Recusado(f"{p.name} não tem diretivas #PBS nem #SBATCH.")
    nodes = None
    if args.nos:
        _p, text = _read_text_safe(args.nos, NOS_MAX_BYTES, "Estado dos nós")
        nodes = sizing.parse_node_states(text, args.formato, free_unit=args.unidade_free,
                                         local_name=args.no or "maquina")
    ram = None
    if args.ram_no is not None:
        if nodes is not None:
            raise Recusado("Use --nos ou --ram-no, não os dois.")
        ram = sizing.mem_to_mb(args.ram_no, "g")
        if ram is None or ram <= 0:
            raise Recusado(f"--ram-no ilegível: {args.ram_no!r} (ex.: 64gb).")
    passes, pass_s = _passadas(args)
    report = sizing.evaluate(jobs, queue=queue, nodes=nodes, target=args.no, node_ram_mb=ram, excluded=excluded,
                             limit=limit, overhead_mb_per_proc=overhead, passes=passes, pass_s=pass_s)
    lines = report.lines()
    if not report.ok:
        return _emit(args, report.as_dict(), ["Envio bloqueado: " + report.errors[0], *lines], EXIT_ERRO)
    return _emit(args, report.as_dict(), lines)


def _read_output(path_str: str, what: str) -> tuple[Path, str]:
    """Saída de programa: pode ser grande e ter bytes fora do UTF-8 (trocados por �); link simbólico é recusado."""
    raw = Path(path_str).expanduser()
    if raw.is_symlink():
        raise Recusado(f"{what} não pode ser um link simbólico: {raw}")
    p = _input_file(str(raw), SAIDA_MAX_BYTES, what)
    return p, p.read_bytes().decode("utf-8", errors="replace")


def _passadas(args: argparse.Namespace) -> tuple[int | None, float | None]:
    from .pipeline import gates, sizing

    if args.passadas is None:
        if args.tempo_por_passada or args.saida_referencia:
            raise Recusado("--tempo-por-passada e --saida-referencia só valem com --passadas.")
        return None, None
    if not 1 <= args.passadas <= MAX_PASSADAS:
        raise Recusado(f"--passadas precisa ser 1 ou mais (no máximo {MAX_PASSADAS}).")
    if args.tempo_por_passada and args.saida_referencia:
        raise Recusado("Use --tempo-por-passada ou --saida-referencia, não os dois.")
    if args.tempo_por_passada:
        seconds = sizing.duration_s(args.tempo_por_passada)
        if seconds is None:
            raise Recusado(f"--tempo-por-passada ilegível: {args.tempo_por_passada!r} (ex.: 02:30:00).")
        return args.passadas, seconds
    if args.saida_referencia:
        p, text = _read_output(args.saida_referencia, "Saída de referência")
        seconds = gates.orca_walltime_s(text) or gates.xtb_walltime_s(text)
        if not seconds or not math.isfinite(seconds):
            raise Recusado(f"{p.name} não traz o tempo total da execução (TOTAL RUN TIME do ORCA ou wall-time do xtb).")
        return args.passadas, seconds
    return args.passadas, None


def _comparar_execucoes(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from .services import run_compare as rc

    if len(args.saidas) == 1:
        raise Recusado("Compare pelo menos duas saídas (a primeira é a referência).")
    if len(args.entrada) == 1:
        raise Recusado("--entrada precisa aparecer pelo menos duas vezes (a primeira é a referência).")
    if not args.saidas and not args.entrada:
        raise Recusado("Informe as saídas a comparar (e, se quiser, as entradas com --entrada).")
    try:
        limits = rc.Limits(args.limite_energia, args.limite_ciclos_scf)
    except ValueError as exc:
        raise Recusado(str(exc)) from exc
    # O nome é o caminho como foi digitado: repetições ficam em pastas diferentes e quase sempre com o mesmo nome
    inputs = rc.compare_inputs([(e, _read_output(e, "Entrada")[1]) for e in args.entrada]) if args.entrada else None
    outputs = rc.compare_runs([(o, _read_output(o, "Saída")[1]) for o in args.saidas], limits) if args.saidas else None
    verdicts = [r["veredito"] for r in (inputs, outputs) if r is not None]
    verdict = rc.DIFERENTES if rc.DIFERENTES in verdicts else (rc.DENTRO if rc.DENTRO in verdicts else rc.IGUAIS)
    lines = [f"Resultado: {verdict}", *rc.report_lines(outputs, inputs)]
    data = {"veredito": verdict, "entradas": inputs, "execucoes": outputs}
    return _emit(args, data, lines, EXIT_DIVERGENTE if verdict == rc.DIFERENTES else EXIT_OK)


def _duration(seconds: float) -> str:
    if seconds < 90:   # até 89,99 s: "90 s", nunca "1 min"
        return f"{seconds:.0f} s"
    minutes = round(seconds / 60)   # arredonda antes de separar as horas: nunca "1 h 60 min"
    if minutes < 90:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60:02d} min"


def _duration_range(low: float, high: float) -> str:
    """``5 a 15 min`` (unidade uma vez quando é a mesma), ``90 s a 2 min`` ou um valor só quando os dois coincidem."""
    a, b = _duration(low), _duration(high)
    if a == b:
        return a
    for unit in (" s", " min"):
        if a.endswith(unit) and b.endswith(unit) and " h " not in a + b:
            return f"{a[: -len(unit)]} a {b}"
    return f"{a} a {b}"


_ESTADOS = {"convergiu": "convergiu", "nao_convergiu": "não convergiu", "interrompido": "interrompido",
            "em_andamento": "em andamento"}


def _andamento_tddft(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from .parsers import davidson as D

    path, text = _read_output(args.saida, "Arquivo de saída")
    st = D.status(D.parse(text.splitlines()))
    if st["estado"] == "sem_davidson":
        raise Recusado(f"{path.name}: nenhum bloco do Davidson do TD-DFT do ORCA (DAVIDSON-DIAGONALIZATION ou "
                       "RPA-DIAGONALIZATION) nesta saída.")
    kind = "TD-DFT/TDA" if st["metodo"] == "TDA" else "TD-DFT (RPA)"
    roots = f", {_plural(st['raizes'], 'raiz', 'raízes')}" if st["raizes"] else ""
    if st["aguardando_proximo_bloco"]:
        state = (f"o bloco {st['bloco']} ({st['tipo_do_bloco']}) terminou; o bloco {st['bloco'] + 1} (tripletos) ainda "
                 "não começou")
    else:
        state = _ESTADOS[st["estado"]] + {
            "convergiu": f" pelo critério de {st['convergencia']}" if st["convergencia"] else "",
            "nao_convergiu": (f" (o ORCA chegou ao limite de {_plural(st['limite_de_iteracoes'], 'iteração', 'iterações')}"
                              " deste bloco sem convergir)" if st["limite_de_iteracoes"] else " (o ORCA parou este bloco sem convergir)"),
            "interrompido": " (o ORCA terminou com erro, error termination, antes de acabar este bloco)",
        }.get(st["estado"], "")
    lines = [f"{path.name}: {kind}{roots}; bloco {st['bloco']} de {st['blocos_esperados']} ({st['tipo_do_bloco']}).",
             f"Estado: {state}."]
    last = st["ultima_iteracao"]
    if last:
        res = f", resíduo {last['residuo']:.2e}" if last["residuo"] is not None else ""
        tol = st["tolerancias"]["tol_residual"]
        lines.append(f"Última iteração lida: {last['iteracao']} (espaço {last['tamanho_do_espaco']}{res}"
                     + (f"; tolerância {tol:.1e}" if tol is not None and res else "") + ").")
    so_far = "até aqui" if st["estado"] == "em_andamento" else "no Davidson"
    lines.append(f"Tempo informado pelo ORCA {so_far}: {_duration(st['tempo_informado_total_s'])} (soma dos TOTAL "
                 "das iterações; parede ou CPU, o ORCA não diz).")
    est = st["estimativa"]
    if est is not None:
        if est["faltam_s"] and est["sem_teto"]:
            n_min, t_min = est["faltam_iteracoes"][0], est["faltam_s"][0]
            lines.append(f"Estimativa do que falta no bloco: pelo menos {_plural(n_min, 'iteração', 'iterações')} e "
                         f"{_duration(t_min)}; o máximo não dá para estimar (nas últimas iterações a queda não segue "
                         "uma tendência).")
        elif est["faltam_s"]:
            n_min, n_max = est["faltam_iteracoes"]
            t_min, t_max = est["faltam_s"]
            n_text = (_plural(n_min, "iteração", "iterações") if n_min == n_max else f"{n_min} a {n_max} iterações")
            rebuild = (f"; inclui {_plural(est['reconstrucoes_previstas'], 'reconstrução', 'reconstruções')} do espaço"
                       if est["reconstrucoes_previstas"] else "")
            lines.append(f"Estimativa do que falta no bloco: {n_text}, {_duration_range(t_min, t_max)}{rebuild}.")
        else:
            lines.append("Estimativa do que falta: ainda sem base (são precisas 2 iterações completas com o resíduo "
                         "caindo, num ritmo que chegue à tolerância).")
        if est["limite_de_iteracoes"]:
            lines.append(f"Atenção: o limite de iterações ({st['limite_de_iteracoes']}) pode chegar antes da "
                         "convergência.")
        lines.append("É uma estimativa grosseira: o custo por iteração varia e a queda do resíduo não é regular.")
    return _emit(args, {"arquivo": path.name, **st}, lines)


def _plural(k: int, one: str, many: str) -> str:
    return f"{k} {one if k == 1 else many}"


# --------------------------------------------------------------------------- #
# Torções de um XYZ pronto
# --------------------------------------------------------------------------- #

XYZ_MAX_BYTES = 16 * 1024 * 1024
_DIEDRO = re.compile(r"[ \t]*(\d{1,6})[ \t]*,[ \t]*(\d{1,6})[ \t]*,[ \t]*(\d{1,6})[ \t]*,[ \t]*(\d{1,6})[ \t]*=[ \t]*"
                     r"([-+]?\d{1,4}(?:\.\d{1,9})?)[ \t]*", re.ASCII)


def _read_xyz_file(path_str: str) -> Any:
    from .chem import torsions as T

    raw = Path(path_str).expanduser()
    if raw.is_symlink():
        raise Recusado(f"XYZ não pode ser um link simbólico: {raw}")
    p = _input_file(str(raw), XYZ_MAX_BYTES, "XYZ")
    try:
        return T.read_xyz(p.read_bytes())
    except T.TorsionError as exc:
        raise Recusado(f"{p.name}: {exc}") from exc


def _output_file(path_str: str, overwrite: bool, inputs: Sequence[str], what: str = "A saída") -> Path:
    """Arquivo a gravar: pasta já existente, sem link simbólico, nunca um dos arquivos de entrada (nem pelo mesmo arquivo
    com outra caixa ou por link físico: ``samefile``) e sem substituir nada sem --sobrescrever."""
    p = Path(path_str).expanduser()
    if p.is_symlink():
        raise Recusado(f"{what} não pode ser um link simbólico: {p}")
    if p.exists():
        if p.is_dir():
            raise Recusado(f"{what} é uma pasta: {p}")
        for item in inputs:
            src = Path(item).expanduser()
            if src.exists() and os.path.samefile(p, src):
                raise Recusado(f"{what} cairia em cima do arquivo de entrada {src.name}: escolha outro nome.")
        if not overwrite:
            raise Recusado(f"Já existe (use --sobrescrever): {p}")
    if not p.parent.resolve().is_dir():
        raise Recusado(f"Pasta da saída não existe: {p.parent}")
    return p


def _girar_diedros(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from . import __version__
    from .chem import torsions as T

    base = args.base
    requests = []
    for item in args.diedro:
        m = _DIEDRO.fullmatch(item)
        if not m:
            raise Recusado(f"--diedro ilegível: {item!r} (use a,b,c,d=GRAUS, ex.: 5,4,6,10=30).")
        atoms = [int(g) - base for g in m.groups()[:4]]
        if min(atoms) < 0:
            raise Recusado(f"--diedro {item}: com --base 1 o primeiro átomo é o 1, não o 0.")
        requests.append(T.Request((atoms[0], atoms[1], atoms[2], atoms[3]), float(m.group(5))))
    geo = _read_xyz_file(args.entrada)
    out = _output_file(args.saida, args.sobrescrever, [args.entrada])
    origin = _output_file(str(out.with_suffix(".origem.json")), args.sobrescrever, [args.entrada], "A origem")
    try:
        text, done = T.rotated_xyz(geo, requests, f"PolyCalc girar-diedros; entrada sha256 {geo.sha256}", base)
    except T.TorsionError as exc:
        raise Recusado(str(exc)) from exc
    data = text.encode("utf-8")
    rows = [{"atomos": [i + base for i in r["atomos"]], "ligacao": [i + base for i in r["ligacao"]],
             "antes_graus": T.round_deg(r["antes_graus"]), "alvo_graus": T.round_deg(r["alvo_graus"]),
             "depois_graus": T.round_deg(r["depois_graus"]), "atomos_movidos": r["atomos_movidos"]} for r in done]
    record = {"programa": "PolyCalc", "versao": __version__, "comando": "estudo girar-diedros",
              "medida": "geometry_check.dihedral_deg: convenção do RDKit, graus em (-180, 180], relida no XYZ gravado",
              "lado_girado": "o menor lado da ligação central (empate: o lado do 3º átomo), em bloco",
              "base_indices": base,
              "entrada": {"arquivo": Path(args.entrada).name, "sha256": geo.sha256},
              "saida": {"arquivo": out.name, "sha256": T.sha256_bytes(data)},
              "diedros": rows}
    out.write_bytes(data)
    origin.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [f"Girado: {out} (origem em {origin.name})", f"Índices na base {base}."]
    lines += [f"  {'-'.join(map(str, r['atomos']))}: {T.fmt_deg(r['antes_graus'])}° → {T.fmt_deg(r['depois_graus'])}° "
              f"(alvo {T.fmt_deg(r['alvo_graus'])}°; {T.plural(r['atomos_movidos'], 'átomo movido', 'átomos movidos')})"
              for r in rows]
    return _emit(args, {**record, "arquivo_saida": str(out), "arquivo_origem": str(origin)}, lines)


def _tabela_torcoes(args: argparse.Namespace, settings: Any, db: Any) -> int:
    import csv
    import io

    from .chem import torsions as T
    from .files import spreadsheet_rows, write_spreadsheet_header

    given = [f"--{k.replace('_', '-')}" for k in ("escolhida", "limiar", "faixa_plana") if getattr(args, k, None) is not None]
    if given and not getattr(args, "comparar", False):
        named = given[0] if len(given) == 1 else f"{', '.join(given[:-1])} e {given[-1]}"
        raise Recusado(f"{named} só {'vale' if len(given) == 1 else 'valem'} com --comparar "
                       "(--escolhida, --limiar e --faixa-plana são da comparação entre padrões).")
    check, criteria = _pattern_check(args) if getattr(args, "comparar", False) else (None, {})
    out = _output_file(args.saida, args.sobrescrever, args.xyz) if args.saida else None
    rows: list[dict] = []
    empty: list[str] = []
    geos = []
    for item in args.xyz:
        # Só o nome, sem a pasta: a tabela vai para fora (tese, colegas); o sha256_xyz desfaz nomes repetidos.
        geo = _read_xyz_file(item)
        geos.append(geo)
        found = T.table_rows(Path(item).name, geo, args.base, include_lateral=args.incluir_laterais)
        if not found:
            empty.append(item)
        rows += found
    comparisons, warnings = _compare_patterns(args, geos, check) if check is not None else ([], [])
    code = EXIT_DIVERGENTE if warnings else EXIT_OK
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(T.CSV_COLUMNS), lineterminator="\n")
    write_spreadsheet_header(writer)
    writer.writerows(spreadsheet_rows(rows))
    notes = [f"Sem torção entre anéis: {e}" for e in empty]
    if check is not None:
        notes += [f"Comparação: limiar {T.fmt_deg(check.threshold_deg)}°, faixa plana {T.fmt_deg(check.band_deg)}° "
                  f"({criteria['texto_origem']})."]
        notes += [criteria["nota"]] if criteria["nota"] else []
        none_changed = not any(t["mudou"] for c in comparisons for t in c["torcoes"])
        notes += [f"AVISO: {w}" for w in warnings] or [
            f"Padrões comparados com {Path(args.xyz[0]).name}: "
            + ("só a torção escolhida mudou." if check.chosen is not None
               else "nenhuma torção mudou." if none_changed else "no máximo uma torção mudou em cada padrão.")]
    data = {"colunas": list(T.CSV_COLUMNS), "linhas": rows, "sem_torcao": [Path(e).name for e in empty]}
    if check is not None:
        data["criterio_comparacao"] = {"limiar_graus": check.threshold_deg, "faixa_plana_graus": check.band_deg,
                                       "origem": criteria["origem"], "nota": criteria["nota"]}
        data["comparacoes"] = comparisons
    if out is not None:
        with open(out, "w", encoding="utf-8", newline="") as fh:
            fh.write(buffer.getvalue())
        return _emit(args, {**data, "arquivo_saida": str(out)},
                     [f"Tabela: {T.plural(len(rows), 'torção', 'torções')} de "
                      f"{T.plural(len(args.xyz), 'arquivo', 'arquivos')} em {out} (índices na base {args.base}).",
                      *notes], code)
    if getattr(args, "json", False):
        return _emit(args, data, [], code)
    for note in notes:
        print(note, file=sys.stderr)
    sys.stdout.write(buffer.getvalue())
    return code


def _pattern_check(args: argparse.Namespace) -> tuple[Any, dict]:
    """Opções de --comparar validadas antes de ler os XYZ. Limiar e faixa: a opção, senão o pacote de padrões local,
    senão os genéricos."""
    from . import presets
    from .chem import conformer_patterns as CP
    from .services.updates import source_root

    if len(args.xyz) < 2:
        raise Recusado("--comparar precisa de pelo menos dois XYZ: o 1º é a referência.")
    home = Path(getattr(args, "home", None) or os.environ.get("POLYCALC_HOME", "polycalc_data")).expanduser()
    values, origin, note = presets.torsion_patterns(home, repo_root=source_root())
    for opt, key in (("limiar", "threshold_deg"), ("faixa_plana", "band_deg")):
        given = getattr(args, opt)
        if given is None:
            continue
        try:
            presets._validate_torsion_patterns({key: given})
        except presets.PresetsError:
            low, high, closed = presets.TORSION_PATTERNS_RANGE[key]
            name = f"--{opt.replace('_', '-')}"
            raise Recusado(f"{name} precisa estar entre {low:g} e {high:g} graus." if closed else
                           f"{name} precisa ser maior que {low:g} e no máximo {high:g} graus.") from None
        values[key], origin = float(given), "opcao"
    chosen = None
    if args.escolhida is not None:
        m = re.fullmatch(r"[ \t]*(\d{1,6})[ \t]*,[ \t]*(\d{1,6})[ \t]*,[ \t]*(\d{1,6})[ \t]*,[ \t]*(\d{1,6})[ \t]*",
                         args.escolhida, re.ASCII)
        if not m:
            raise Recusado(f"--escolhida ilegível: {args.escolhida!r} (use a,b,c,d, ex.: 5,4,6,10).")
        atoms = [int(g) - args.base for g in m.groups()]
        if min(atoms) < 0:
            raise Recusado(f"--escolhida {args.escolhida}: com --base 1 o primeiro átomo é o 1, não o 0.")
        chosen = (atoms[0], atoms[1], atoms[2], atoms[3])
    texts = {"opcao": "opções da linha de comando", "pacote": "pacote de padrões local", "generico": "padrões genéricos"}
    check = CP.PatternCheck(threshold_deg=values["threshold_deg"], band_deg=values["band_deg"], chosen=chosen)
    return check, {"origem": origin, "texto_origem": texts[origin], "nota": note}


def _compare_patterns(args: argparse.Namespace, geos: list, check: Any) -> tuple[list[dict], list[str]]:
    """Cada XYZ depois do 1º contra o 1º: torções do esqueleto com φ nas duas, trocas e aviso."""
    from .chem import conformer_patterns as CP
    from .chem import torsions as T

    names = [Path(x).name for x in args.xyz]
    comparisons, warnings = [], []
    for name, geo in zip(names[1:], geos[1:]):
        try:
            result = CP.compare(geos[0], geo, check, args.base)
        except T.TorsionError as exc:
            raise Recusado(f"{name} × {names[0]}: {exc}") from exc
        text = CP.warning_text(names[0], name, result, args.base, check.chosen is not None)
        if text:
            warnings.append(text)
        comparisons.append({
            "referencia": names[0], "arquivo": name, "aviso": result["aviso"], "texto_aviso": text,
            "torcoes": [{"atomos": [i + args.base for i in r["atomos"]],
                         "phi_ref_graus": T.round_deg(r["phi_ref_graus"]), "phi_graus": T.round_deg(r["phi_graus"]),
                         "delta_graus": T.round_deg(r["delta_graus"]), "acima_do_limiar": r["acima_do_limiar"],
                         "troca_de_sinal": r["troca_de_sinal"], "troca_de_quadrante": r["troca_de_quadrante"],
                         "escolhida": r["escolhida"], "mudou": r["mudou"]} for r in result["torcoes"]]})
    return comparisons, warnings


# --------------------------------------------------------------------------- #
# Mapa de fragmentos de um oligômero (XYZ pronto)
# --------------------------------------------------------------------------- #

CONFERENCIA_MAX_BYTES = 1024 * 1024
CMD_CONFERIR = "estudo conferir-mapa-aneis"
CMD_MAPA = "estudo mapa-fragmentos"


def _unidade(smiles: str) -> Any:
    from .chem import fragments as F

    try:
        return F.unit_reference(smiles)
    except F.FragmentError as exc:
        raise Recusado(str(exc)) from exc


def _conferir_mapa_aneis(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from . import __version__
    from .chem import fragments as F
    from .chem import torsions as T

    geo = _read_xyz_file(args.entrada)
    unit = _unidade(args.unidade)
    out = _output_file(args.saida, args.sobrescrever, [args.entrada], "A conferência")
    try:
        found = F.confer(geo, unit)
    except F.FragmentError as exc:
        raise Recusado(f"{exc} A conferência precisa de um XYZ de pelo menos {F.MIN_CONFER_UNITS} unidades em que o "
                       "mapa oficial e o caminho por anéis saiam."
                       ) from exc
    base = args.base
    record: dict[str, Any] = {
        "programa": "PolyCalc", "versao": __version__, "comando": CMD_CONFERIR,
        "unidade": {"smiles": unit.smiles, "canonico": unit.canonical},
        "regra_oficial": F.RULE_BRIDGE, "regra_alternativa": F.RULE_RINGS, "base_indices": base,
        "entrada": {"arquivo": Path(args.entrada).name, "sha256": geo.sha256},
        **{k: v for k, v in found.items() if k != "atomos_divergentes"},
        "atomos_divergentes": [a + base for a in found["atomos_divergentes"]],
    }
    record["sha256_conferencia"] = F.digest(record)
    out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    agree = found["resultado"] == F.AGREE
    lines = [f"Conferência: {found['resultado']} ({out})"]
    if agree:
        lines.append(f"{T.plural(found['unidades'], 'unidade', 'unidades')}, "
                     f"{T.plural(found['sistemas_por_unidade'], 'sistema', 'sistemas')} de anéis por unidade; "
                     f"assinatura {' + '.join(found['assinatura'])}.")
    else:
        lines.append(f"Motivo: {found['motivo']} O caminho por anéis não vale para esta unidade.")
    return _emit(args, {**record, "arquivo_saida": str(out)}, lines, EXIT_OK if agree else EXIT_DIVERGENTE)


def _ler_conferencia(path_str: str, unit: Any) -> dict[str, Any]:
    """Conferência gravada por ``conferir-mapa-aneis``: íntegra (SHA-256), que concordou e da mesma unidade."""
    from .chem import fragments as F

    p = _input_file(path_str, CONFERENCIA_MAX_BYTES, "Conferência")
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:  # JSONDecodeError é ValueError; aninhado demais
        raise Recusado(f"Conferência ilegível ({p.name}): não é um JSON.") from exc
    if not isinstance(doc, dict) or doc.get("comando") != CMD_CONFERIR:
        raise Recusado(f"{p.name} não é uma conferência gravada por polycalc {CMD_CONFERIR}.")
    stored = doc.pop("sha256_conferencia", None)
    if stored != F.digest(doc):
        raise Recusado(f"{p.name} foi alterada depois de gravada (o SHA-256 não confere): refaça a conferência.")
    if doc.get("resultado") != F.AGREE:
        raise Recusado(f"A conferência {p.name} discordou do mapa oficial: o caminho por anéis não vale para esta "
                       "unidade.")
    if not isinstance(doc.get("unidade"), dict) or doc["unidade"].get("canonico") != unit.canonical:
        raise Recusado(f"A conferência {p.name} é de outra unidade de referência.")
    per_unit, signature = doc.get("sistemas_por_unidade"), doc.get("assinatura")
    if (not isinstance(per_unit, int) or isinstance(per_unit, bool) or per_unit < 1 or not isinstance(signature, list)
            or len(signature) != per_unit or not all(isinstance(s, str) for s in signature)):
        raise Recusado(f"A conferência {p.name} não traz o número de sistemas por unidade e a assinatura.")
    units = doc.get("unidades")
    if not isinstance(units, int) or isinstance(units, bool) or units < F.MIN_CONFER_UNITS:
        raise Recusado(f"A conferência {p.name} não foi feita num XYZ de pelo menos {F.MIN_CONFER_UNITS} unidades: "
                       "refaça a conferência.")
    return {**doc, "sha256_conferencia": stored, "arquivo": p.name}


def _mapa_fragmentos(args: argparse.Namespace, settings: Any, db: Any) -> int:
    from . import __version__
    from .chem import fragments as F
    from .chem import torsions as T

    if args.conferencia and not args.por_aneis:
        raise Recusado("--conferencia só vale com --por-aneis.")
    if args.por_aneis and not args.conferencia:
        raise Recusado("--por-aneis pede --conferencia CONF.json (gravada por polycalc estudo conferir-mapa-aneis "
                       "num XYZ em que o mapa oficial também sai).")
    geo = _read_xyz_file(args.entrada)
    unit = _unidade(args.unidade)
    conference = _ler_conferencia(args.conferencia, unit) if args.por_aneis else None
    out = _output_file(args.saida, args.sobrescrever, [args.entrada, *([args.conferencia] if args.conferencia else [])],
                       "O mapa")
    official_failure = None
    try:
        found = F.map_by_unit(geo, unit)
    except F.FragmentError as exc:
        if conference is None:
            raise Recusado(f"{exc} Caminho alternativo: --por-aneis --conferencia CONF.json (gravada por polycalc "
                           "estudo conferir-mapa-aneis num XYZ em que os dois caminhos saem).") from exc
        official_failure = str(exc)
        try:
            found = F.map_by_rings(geo, conference["sistemas_por_unidade"], conference["assinatura"])
        except F.FragmentError as exc2:
            raise Recusado(f"Mapa oficial: {exc} Por anéis: {exc2}") from exc2
    base = args.base
    record: dict[str, Any] = {
        "programa": "PolyCalc", "versao": __version__, "comando": CMD_MAPA, "regra": found.rule,
        "unidade": {"smiles": unit.smiles, "canonico": unit.canonical}, "base_indices": base,
        "entrada": {"arquivo": Path(args.entrada).name, "sha256": geo.sha256},
        "n_unidades": len(found.fragments),
        "fragmentos": [{"unidade": k + 1, "atomos": [a + base for a in frag]} for k, frag in enumerate(found.fragments)],
    }
    if conference is None or official_failure is None:
        record["pontes_cortadas"] = [[a + base, b + base] for a, b in found.cuts]
    else:
        record["mapa_oficial"] = official_failure
        record["atomos_em_empate"] = found.ties
        record["conferencia"] = {"arquivo": conference["arquivo"], "sha256_conferencia": conference["sha256_conferencia"],
                                 "entrada_sha256": (conference.get("entrada") or {}).get("sha256"),
                                 "sistemas_por_unidade": conference["sistemas_por_unidade"],
                                 "assinatura": conference["assinatura"]}
    record["sha256_mapa"] = F.digest(record)
    out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    how = "pela regra oficial (elo-ponte)" if official_failure is None else "pelo caminho por sistemas de anéis"
    lines = [f"Mapa: {T.plural(len(found.fragments), 'unidade', 'unidades')} {how} em {out} (índices na base {base})."]
    if conference is not None and official_failure is not None:
        lines.append(f"O mapa oficial não saiu. {official_failure} Usada a conferência {conference['arquivo']}.")
    elif args.por_aneis:
        lines.append("O mapa oficial saiu: o caminho por anéis não foi usado.")
    lines += [f"  unidade {k + 1}: {len(frag)} átomos" for k, frag in enumerate(found.fragments)]
    return _emit(args, {**record, "arquivo_saida": str(out)}, lines)


# --------------------------------------------------------------------------- #
# Segunda partida da varredura a partir da referência (troca de ramo, histerese)
# --------------------------------------------------------------------------- #

SCAN_LOG_MAX_BYTES = 64 * 1024 * 1024
SCAN_META_MAX_BYTES = 1024 * 1024


def _scan_file(folder: Path, name: str, max_bytes: int, what: str) -> Path:
    p = folder / name
    if p.is_symlink():
        raise Recusado(f"{what} não pode ser um link simbólico: {p}")
    return _input_file(str(p), max_bytes, what)


SCAN_INP_MAX_BYTES = 64 * 1024
FORCE_CONSTANT_DEFAULT = 0.5  # o mesmo padrão do scan.inp do pacote


def _scan_force_constant(folder: Path) -> tuple[float, str]:
    """A constante de força da restrição da varredura (``force constant=`` do scan.inp da pasta), com a origem."""
    inp = folder / "scan.inp"
    try:
        if inp.is_symlink() or not inp.is_file() or inp.stat().st_size > SCAN_INP_MAX_BYTES:
            return FORCE_CONSTANT_DEFAULT, "padrão (sem scan.inp legível)"
        found = re.search(r"force constant\s*=\s*([-+0-9.eE]+)", inp.read_text(encoding="utf-8", errors="replace"))
        value = float(found.group(1)) if found else math.nan
    except (OSError, ValueError):
        value = math.nan
    if math.isfinite(value) and value > 0:
        return value, "scan.inp"
    return FORCE_CONSTANT_DEFAULT, "padrão (scan.inp sem force constant)"


def _write_replacing(path: Path, text: str) -> None:
    """Grava num arquivo novo ao lado e troca pelo nome: nunca escreve através de um link (simbólico ou físico)."""
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.unlink(missing_ok=True)
    with open(tmp, "x", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _range(value: float, low: float, high: float, flag: str) -> float:
    if not (math.isfinite(value) and low <= value <= high):
        raise Recusado(f"{flag} precisa estar entre {low:g} e {high:g} graus.")
    return value


def _partida_da_referencia(args: argparse.Namespace, settings: Any, db: Any) -> int:
    import numpy as np

    from . import __version__
    from .chem import scan_branch as SB
    from .chem import torsions as T
    from .parsers import scan as S

    folder = Path(args.varredura).expanduser()
    if folder.is_symlink() or not folder.is_dir():
        raise Recusado(f"Pasta da varredura não encontrada (ou é um link simbólico): {folder}")
    folder = folder.resolve()
    threshold = _range(args.limite_ramo, 0.0, 180.0, "--limite-ramo")
    band = _range(args.faixa_plana, 0.0, 90.0, "--faixa-plana")
    if args.constante_forca is None:
        force, force_origin = _scan_force_constant(folder)
    elif math.isfinite(args.constante_forca) and args.constante_forca > 0:
        force, force_origin = float(args.constante_forca), "--constante-forca"
    else:
        raise Recusado("--constante-forca precisa ser um número positivo.")
    log = _scan_file(folder, "xtbscan.log", SCAN_LOG_MAX_BYTES, "xtbscan.log")
    meta_file = _scan_file(folder, "dihedral.json", SCAN_META_MAX_BYTES, "dihedral.json")
    ref_file = folder / S.REFERENCE_XYZ
    if ref_file.is_symlink():
        raise Recusado(f"{S.REFERENCE_XYZ} não pode ser um link simbólico: {ref_file}")
    reference = _read_xyz_file(str(ref_file))
    try:
        atoms = [int(i) for i in json.loads(meta_file.read_text(encoding="utf-8"))["atoms"]]
    except RecursionError as exc:  # aninhado demais (cabe no teto de bytes)
        raise Recusado("dihedral.json ilegível: não é um JSON.") from exc
    except (ValueError, KeyError, TypeError) as exc:  # JSONDecodeError e UnicodeDecodeError são ValueError
        raise Recusado(f"dihedral.json sem a lista de átomos do diedro varrido (atoms): {exc}") from exc
    if len(atoms) != 4 or min(atoms) < 0 or max(atoms) >= len(reference.symbols):
        raise Recusado(f"dihedral.json: o diedro varrido precisa de 4 átomos da referência (0 a "
                       f"{len(reference.symbols) - 1}), veio {atoms}.")
    parsed = S.parse_xtb_scan(folder, branch_threshold_deg=threshold, branch_sign_band_deg=band)
    if parsed.errors:
        raise Recusado(" ".join(parsed.errors))
    log_bytes = log.read_bytes()
    frames = S._frames(log_bytes.decode("utf-8", errors="replace"))
    by_point = {p["ponto"]: p for p in parsed.metadata["profile"]}
    flagged = sorted(k for k, p in by_point.items() if p.get("troca_de_ramo"))
    conflict = list(parsed.metadata["thermal_average"].get("pontos_em_conflito") or [])
    chosen = sorted(set(args.pontos)) if args.pontos else flagged
    unknown = [k for k in chosen if k not in by_point]
    if unknown:
        raise Recusado(f"--pontos: {', '.join(map(str, unknown))} não é ponto legível da varredura (1 a {len(frames)}; "
                       "pontos sem energia ou sem diedro ficam de fora).")
    out_root = Path(args.saida).expanduser()
    if out_root.is_symlink() or (out_root.exists() and not out_root.is_dir()):
        raise Recusado(f"--saida precisa ser uma pasta (sem link simbólico): {out_root}")
    if out_root.exists() and os.path.samefile(out_root, folder):
        raise Recusado("--saida não pode ser a própria pasta da varredura: escolha outra pasta.")
    if not out_root.parent.resolve().is_dir():
        raise Recusado(f"Pasta da saída não existe: {out_root.parent}")
    targets = [(k, out_root / f"ponto_{k:03d}") for k in chosen]
    for _, sub in targets:
        if (sub.exists() or sub.is_symlink()) and not args.sobrescrever:
            raise Recusado(f"Já existe (use --sobrescrever): {sub}")
        if sub.is_symlink() or (sub.exists() and not sub.is_dir()):
            raise Recusado(f"{sub} existe e não é uma pasta: escolha outra --saida.")
    common = {"programa": "PolyCalc", "versao": __version__, "comando": "estudo partida-da-referencia",
              "base_indices": 1,
              "referencia": {"arquivo": S.REFERENCE_XYZ, "sha256": reference.sha256},
              "varredura": {"arquivo": log.name, "sha256": T.sha256_bytes(log_bytes)},
              "diedro_varrido": [i + 1 for i in atoms],
              "troca_de_ramo": {"limiar_graus": threshold, "faixa_plana_graus": band},
              "constante_forca": force, "constante_forca_origem": force_origin, "pontos_em_conflito": conflict,
              "uso": "otimize partida.xyz com o mesmo método e nível da varredura, usando o xtb com a opção --input restricao.inp; "
                     "compare a energia com a do ponto da varredura (partida encadeada)"}
    written = []
    lines = [f"Varredura: {T.plural(len(by_point), 'ponto legível', 'pontos legíveis')}; trocaram de ramo: "
             f"{', '.join(map(str, flagged)) or 'nenhum'}."]
    if conflict and not flagged:
        lines.append(f"Em ramos diferentes entre si: {T.plural(len(conflict), 'ponto', 'pontos')} "
                     f"({', '.join(map(str, conflict))}), sem troca em relação à partida.")
    if not chosen and conflict:
        lines.append("Nada gravado: os pontos se contradizem e não dá para saber qual lado refazer. Escolha os "
                     "pontos de um dos lados com --pontos.")
        return _emit(args, {**common, "pontos_com_troca": flagged, "pontos": []}, lines)
    if not chosen:
        lines.append("Nenhum ponto a refazer: nada gravado (escolha pontos com --pontos).")
        return _emit(args, {**common, "pontos_com_troca": flagged, "pontos": []}, lines)
    # Tudo calculado e conferido antes de gravar o primeiro arquivo: uma recusa não deixa pontos pela metade.
    sources = [str(log), str(meta_file), str(ref_file)]
    planned = []
    for k, sub in targets:
        coords = np.asarray(frames[k - 1][1], dtype=float)
        if len(coords) != len(reference.symbols):
            raise Recusado(f"Ponto {k}: o quadro tem {len(coords)} átomos e a referência, {len(reference.symbols)}.")
        try:
            target = T.measure(coords, atoms)
            text, done = SB.reference_start(reference, atoms, target,
                                            f"PolyCalc partida-da-referencia; ponto {k}; referencia sha256 "
                                            f"{reference.sha256}")
        except T.TorsionError as exc:
            raise Recusado(f"Ponto {k}: {exc}") from exc
        point = by_point[k]
        record = {**common, "ponto": k, "motivo": "troca de ramo" if k in flagged else "escolhido",
                  "alvo_graus": T.round_deg(target), "referencia_graus": T.round_deg(done[0]["antes_graus"]),
                  "partida_graus": T.round_deg(done[0]["depois_graus"]),
                  "atomos_movidos": done[0]["atomos_movidos"],
                  "partida": {"arquivo": "partida.xyz", "sha256": T.sha256_bytes(text.encode("utf-8"))},
                  "outras_torcoes_no_ponto": [{**t, "atomos": [i + 1 for i in t["atomos"]]}
                                              for t in point.get("torcoes", [])]}
        files = {"partida.xyz": text, "restricao.inp": SB.restraint_input(atoms, target, force),
                 "origem.json": json.dumps(record, ensure_ascii=False, indent=2) + "\n"}
        if sub.is_dir():  # só com --sobrescrever: nenhum dos 3 pode ser link nem um dos arquivos de entrada
            for name in files:
                _output_file(str(sub / name), True, sources, f"ponto_{k:03d}/{name}")
        planned.append((k, sub, target, record, files))
    out_root.mkdir(exist_ok=True)
    for k, sub, target, record, files in planned:
        sub.mkdir(exist_ok=True)
        for name, content in files.items():
            _write_replacing(sub / name, content)
        written.append({"ponto": k, "pasta": str(sub), "alvo_graus": record["alvo_graus"], "motivo": record["motivo"]})
        lines.append(f"  ponto {k} ({record['motivo']}): diedro {T.fmt_deg(target)}° → {sub}")
    lines.append("Otimize cada partida.xyz com o mesmo método e nível da varredura, usando o xtb com a opção "
                 "--input restricao.inp.")
    return _emit(args, {**common, "pontos_com_troca": flagged, "pontos": written}, lines)
