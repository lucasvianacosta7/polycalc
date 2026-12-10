# PolyCalc

**Suíte de modelagem computacional de polímeros.**

O fluxo do PolyCalc parte do SMILES da unidade monomérica e segue até um dataset exportável, com
rastreabilidade em cada etapa:

```
SMILES do monômero → clique nos 2 átomos de conexão → unidade repetitiva [*:1]/[*:2]
  → oligômeros (N) → InChIKey → RDKit / Mordred / xTB / sTDA / DFT / TD-DFT → dataset CSV/XLSX
```

## Tela principal

A tela inicial é o **pipeline**: cole o SMILES, clique nas duas pontas, ligue as etapas e ajuste os
parâmetros. O fluxo vai de Oligômeros e Campo de força até xTB/g-xTB, DFTB+, DFT, sTDA, TD-DFT e
Dinâmica molecular (Multiescala e Lumerical ficam ocultos nesta versão). A página **Instalação** mostra
como instalar cada programa. Depois, escolha como executar:
**pacote para download**, **neste computador** ou **no cluster** (SSH + SLURM/PBS, com perfis de acesso).
Detalhes e parâmetros estão em [`docs/PIPELINE.md`](docs/PIPELINE.md).

O código traz só padrões neutros. DFT e TD-DFT não têm funcional nem base padrão: a escolha é de quem calcula.
Um grupo pode instalar os próprios padrões num arquivo fora do repositório (`polycalc presets install`).

O histórico (projetos, oligômeros, execuções e datasets) fica no menu **Estudos**; as telas técnicas ficam no grupo **Avançado** do menu (recolhido por padrão).

## Recursos

| Etapa | Situação |
|---|---|
| Projetos e metadados | ✅ |
| Entrada por SMILES, validação com mensagens claras e desenho 2D | ✅ |
| Seleção visual dos átomos de conexão (cauda `[*:1]` e cabeça `[*:2]`) | ✅ |
| Importação em lote de CSV (`mol_name, smiles_*` / `smiles_F*`, `smiles_T*`) | ✅ |
| Oligômeros N = 1..50 + InChIKey com status | ✅ |
| Descritores RDKit (≈217) e Mordred 2D (≈1613), com motivo de cada ausência | ✅ calculados no app |
| xTB, sTDA, DFT e TD-DFT | ✅ **importação** e interpretação das saídas |
| Geometria 3D por unidades (esticada, alternada) ou oligômero inteiro, UFF/MMFF94/MMFF94s/GAFF, centrada no centro de massa | ✅ |
| Execução de xTB/g-xTB, sTDA, DFTB+ (molécula ou célula periódica, com pontos k) e ORCA (pacote, local ou cluster) | ✅ entradas geradas a partir dos parâmetros escolhidos |
| Dinâmica molecular de uma cadeia (xtb, vácuo ou solvente implícito) | ✅ executada pelo pipeline |
| Varredura torsional do dímero (xtb), para a partida anti ou syn das cadeias | ✅ executada pelo pipeline |
| Script Lumerical FDTD (absorção da camada ativa, Jsc sob AM1.5G e LEDs) | ✅ gerado (conferir no Lumerical) |
| Datasets por oligômero ou por polímero (N por módulo) | ✅ CSV + XLSX |
| Dinâmica clássica de várias cadeias em caixa, multiescala completa e modelos de ML | 🗓 planejados |

## Exemplo

[`exemplos/polimeros_teste.csv`](exemplos/polimeros_teste.csv) traz quatro polímeros conhecidos da literatura
(P3HT, PTQ10, PM6 e D18), cada um com o SMILES da unidade repetitiva. Importe em *Unidades → Importar CSV* para
experimentar o fluxo. O arquivo não traz resultados de cálculo.

## Instalação (macOS e Linux)

Windows não é suportado nesta versão.

**Instalado, com atualização por versões assinadas:** veja [`docs/ATUALIZACAO-LAB.md`](docs/ATUALIZACAO-LAB.md)
(instalador stand-alone da camada runtime + código buscado por tag assinada) e
[`docs/INSTALACAO.md`](docs/INSTALACAO.md) (o que vai no instalador e como gerá-lo).

**Para desenvolver**, com o ambiente conda, no terminal:

```bash
conda env create -f environment.yml     # Python 3.11 + RDKit 2025.09.3
conda activate polycalc
pip install -e ".[dev]"
polycalc check                          # sistema, RDKit, Mordred e programas de cálculo encontrados
```

Sem a interface, `polycalc estudo` faz o fluxo inteiro pela linha de comando, com `--json` para scripts e agentes ([`docs/CLI.md`](docs/CLI.md)).

Cluster com senha: o `paramiko` já vem na instalação. A senha é digitada a cada sessão e fica só
na memória; o PolyCalc não grava credenciais. Antes do primeiro envio, confirme a chave do servidor uma vez pelo
terminal (`ssh -p PORTA usuario@host`, conferindo a impressão digital); sem isso o PolyCalc não manda a senha.

Opcionais:
- `conda install -c conda-forge openbabel`: campo de força GAFF na pré-otimização.
- `pip install -e ".[ia]"`: segunda opinião da IA sobre falhas de cálculo ([`docs/DIAGNOSTICO.md`](docs/DIAGNOSTICO.md)).

Os programas de cálculo (xTB, ORCA, sTDA, DFTB+) são instalados à parte. O `polycalc check` e a página
**Instalação** do programa mostram o que falta e como instalar. O xtb4stda e o stda só têm executável oficial para
Linux: no macOS, essas etapas rodam no cluster.

Ao atualizar o código, o banco é migrado sozinho na abertura, com backup antes.

## Uso

```bash
polycalc serve                          # http://127.0.0.1:8765
polycalc serve --home ~/polycalc_data   # escolhe onde ficam o banco e os arquivos
```

1. **Crie um projeto.**
2. **Cadastre unidades**: cole o SMILES e clique na cauda e depois na cabeça (a prévia do dímero aparece na
   hora), ou importe um CSV em *Unidades → Importar CSV*.
3. **Oligômeros**: escolha os N. O InChIKey é calculado na geração.
4. **Descritores**: na aba *Oligômeros*, selecione as estruturas e escolha RDKit e/ou Mordred.
5. **Cálculos**: rode pelo pipeline ou use *Importar resultados de uma pasta*, escolhendo o módulo, a pasta
   raiz e o padrão de pastas; confira as correspondências e importe. Casos ambíguos não são importados.
6. **Datasets**: escolha *uma linha por oligômero* ou *por polímero* (com o N de cada módulo), o
   protocolo e se quer a *matriz limpa*. Depois pré-visualize e exporte.

A API é documentada automaticamente em `http://127.0.0.1:8765/docs`.

## Rastreabilidade

- O SMILES original fica guardado como foi digitado; as formas canônicas são registradas à parte.
- Cada execução guarda módulo, modo (calculado ou importado), parâmetros, versões, assinatura de
  protocolo, avisos, arquivos (copiados, com SHA-256) e a checagem de fórmula da geometria.
- Resultados ausentes ficam `NULL`, com status e motivo, e nunca viram zero.
- Nem a leitura nem a exportação arredondam: o CSV traz o valor completo de cada célula (o que o programa de
  cálculo imprimiu, ou a conta feita sobre esses valores). O XLSX guarda 16 algarismos significativos (limite do
  openpyxl na versão atual); só valores de 17 algarismos perdem a última casa. Arredonde uma vez só, na hora de
  apresentar.
- No XLSX exportado: `dataset`, `colunas` (dicionário com unidade e módulo), `proveniencia`
  (execução de cada célula), `auditoria_features` e `sobre`. As linhas da aba `sobre` (data, versão, configuração,
  avisos e, quando há colunas `_in_window`, a faixa do λmax) também saem em `<nome>.sobre.json`, ao lado do CSV,
  para quem usa só o CSV. A exportação pela tela e a CLI `polycalc estudo exportar` gravam esse arquivo em qualquer
  formato.
- Proveniência por cálculo: a aba `proveniencia` e o arquivo irmão `<nome>.proveniencia.csv` trazem, para cada
  cálculo, a versão do PolyCalc que o importou, o programa e a versão dele, o nível de convergência (`opt_level`,
  `acc`, `scf`, `grid`, `scc_tolerance` ou as palavras do ORCA como `TightSCF`; sem nada, "não registrado") e a
  identidade da estrutura: fórmula esperada (n × unidade + terminais) × fórmula do arquivo de saída, com `ok`,
  `falha` ou `não conferida`. Uma falha também vira aviso na exportação. Para conferir uma pasta antiga, só lendo:
  `polycalc auditar-identidade PASTA` (veja [`docs/PRODUCAO.md`](docs/PRODUCAO.md#identidade-da-estrutura-polycalc-auditar-identidade)).

## Testes

```bash
python -m pytest -q     # nenhum teste roda cálculo; os que exigem RDKit/Mordred são pulados se faltarem
```

O repositório não traz saídas reais de cálculo: os testes de parsers que precisam delas são pulados sozinhos.
Lint, tipos e a catraca do mypy estão em [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md).

## Configuração

| Variável | Padrão | Função |
|---|---|---|
| `POLYCALC_HOME` | `./polycalc_data` | banco SQLite, arquivos importados, exportações |
| `POLYCALC_DB_URL` | SQLite em `POLYCALC_HOME` | qualquer URL SQLAlchemy (ex.: PostgreSQL) |
| `POLYCALC_WORKERS` | `2` | tarefas simultâneas no executor local |
| `POLYCALC_PRESETS_FILE` | — | pacote de padrões de um grupo (JSON fora do repositório) |

## Estrutura

```
src/polycalc/  chem · descriptors · parsers · pipeline · modules · runners · db · services · api · web
tests/         química, parsers (trechos sintéticos), API, datasets, segurança e atualização
installer/     instalador runtime (macOS e Linux), atualização por tag assinada e auditoria de conteúdo
docs/          PIPELINE · CLI · REPRODUTIBILIDADE · INSTALACAO · ATUALIZACAO-LAB · ARQUITETURA · BACKUP · PRIVACIDADE · DIAGNOSTICO · ZENODO
exemplos/      CSV com 4 polímeros da literatura (só nomes e SMILES)
```

## Como citar

Os metadados de citação estão em [`CITATION.cff`](CITATION.cff); o arquivamento no Zenodo está descrito em
[`docs/ZENODO.md`](docs/ZENODO.md).
