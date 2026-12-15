# Tela principal: o pipeline

```
SMILES → clique nas 2 pontas → [Oligômeros N] → [Campo de força] → [xTB] → [DFTB+] → [DFT] → [sTDA] → [TD-DFT]
                                                                  → [Dinâmica molecular]
```

O sTDA vem depois do DFT para poder usar a geometria otimizada por DFT. As etapas **Multiescala (dispositivo)**
e **Lumerical FDTD** existem no código, mas ficam ocultas nesta versão.

Cada etapa tem um **interruptor** e um painel de parâmetros que abre ao clicar. A tela é gerada a partir de
`src/polycalc/pipeline/schema.py`, que é a fonte única das etapas, opções, padrões e dependências. As listas
do ORCA (funcionais, bases, métodos compostos, solventes) vêm de `src/polycalc/pipeline/catalogs/orca-6.1.json`.

## Ajuda e origem dos valores

Cada campo tem um botão **?** que abre uma explicação curta e as ressalvas de cada opção. O `manifest.json` de cada
pacote registra a origem de **todos** os valores usados (padrão do PolyCalc, padrão do programa, pacote de padrões
instalado ou escolha do pesquisador). Campo sem padrão aparece como **obrigatório**: DFT e TD-DFT não têm funcional
nem base padrão, a escolha é sempre de quem calcula.

### Padrões neutros e pacote de padrões

O código traz só padrões neutros (`src/polycalc/pipeline/schema.py`). Um grupo pode manter os próprios padrões
(valores, origem, textos de ajuda e funcionais recomendados) num arquivo JSON **fora do repositório** e instalá-lo
em cada computador com `polycalc presets install arquivo.json` (ou apontar `POLYCALC_PRESETS_FILE`). O arquivo só
muda o padrão, a origem, a ajuda e as opções de parâmetros que já existem, e os critérios da comparação de padrões
conformacionais (`torsion_patterns`: `threshold_deg` acima de 0 e até 180, `band_deg` de 0 a 45; padrões genéricos 30°
e 5°, veja `tabela-torcoes --comparar` em [`CLI.md`](CLI.md#comparação-entre-padrões-conformacionais)) e o limite
da distância entre os máximos do espectro alargado e o S₁ no estágio 7 (`spectral_flags`: `s1_distance_limit_eV`,
zero ou maior; sem padrão, veja [`PRODUCAO.md`](PRODUCAO.md#estágio-7-polycalc-estagio7)); etapa ou
parâmetro desconhecido invalida o pacote inteiro e o PolyCalc continua com os padrões neutros.

## Etapas

| Etapa | Programa | O que o PolyCalc gera |
|---|---|---|
| Oligômeros | RDKit | estruturas N = … com InChIKey |
| Campo de força | RDKit (UFF, MMFF94, MMFF94s) · Open Babel (GAFF) | `00_ff/geom.xyz` com **todos os H** (extremidades capeadas) |
| xTB | `xtb` / `gxtb` | `01_xtb`: otimização + `--vipea` opcional na geometria final |
| DFTB+ | `dftb+` | `03_dftb/dftb_in.hsd` (3ob com 3ª ordem, Hubbard e HCorrection), célula + pontos k se periódico |
| DFT | ORCA | `04_dft/dft.inp` sobre a geometria do xTB; método composto (3c) dispensa base e dispersão; CPCM ou SMD; blocos `%` livres |
| sTDA | `xtb4stda` + `stda` | `02_stda`: `stda -xtb -e <janela> [-rpa] [-t]` |
| TD-DFT | ORCA | `05_tddft/tddft.inp` |
| Dinâmica molecular | `xtb --md` | `06_md/md.inp` (bloco `$md`) e trajetória `xtb.trj`; uma cadeia, vácuo ou solvente implícito |

Os padrões de cada campo aparecem na própria tela e em `schema.py`.

**g-xTB** é um binário próprio (`gxtb`), roda só em Linux e usa gradiente numérico. A otimização usa
`xtb --driver "gxtb -grad -c xtbdriver.xyz" --opt`.

**Bases** ficam agrupadas em Pople, Karlsruhe (def2) e Dunning. Os funcionais estão separados em GGA,
meta-GGA, híbrido, separação de alcance e duplo-híbrido.

**Lumerical:** os arquivos n,k têm 3 colunas (λ[nm], n, k) e os de espectro têm 2 colunas (λ[nm],
W·m⁻²·nm⁻¹), separadas por espaço. Os espectros ficam na pasta indicada, com o nome da opção (por
exemplo, `AM1.5G.csv`, `LED-4000K.csv`). **O script não foi executado no Lumerical.** Rode uma vez e
confira os nomes de materiais e os monitores.

## Modos de execução

| Modo | Como funciona |
|---|---|
| **Pacote para download** | Gera geometria, entradas e `run.sh` num `.zip`. Você roda onde quiser (`bash run.sh`) e depois usa *Importar resultados* no detalhe da execução. |
| **Executar neste computador** | Roda o `run.sh` com os programas configurados em **Ambiente → Programas** e acompanha cada etapa por oligômero. No fim, importa os resultados. |
| **Enviar ao computador de cálculo** (cluster) | Antes de enviar, confere memória pedida × RAM do nó, input × script de fila e nós down/excluídos ([`CHECAGEM-ENVIO.md`](CHECAGEM-ENVIO.md)); depois envia o pacote por SSH (`scp`), submete com `sbatch`/`qsub` (ou `nohup` sem fila), consulta o andamento em *Atualizar andamento* e, ao terminar, baixa só as saídas leves e importa os resultados. |

O `run.sh` grava `.polycalc_status` em cada etapa e pula etapas cujo pré-requisito falhou. Os resultados
entram no histórico como execuções comuns, com proveniência, checagem de fórmula e SHA-256, e aparecem
nos datasets.

**Etapa morta por sinal.** Uma etapa encerrada por sinal (código de saída de 129 a 192: falta de memória, proteção
contra superaquecimento, tempo esgotado, `kill`) nunca conta como concluída: fica `failed` com o marcador próprio
`polycalc_aborted.log` (`POLYCALC_ABORTED`, com o nome do sinal), aparece como pendência a refazer e roda de novo na
retomada. A última linha do `run.sh` diz quantas etapas foram interrompidas, em vez de "pacote concluído".

**O próprio `run.sh` interrompido.** Se o `run.sh` recebe TERM, INT ou HUP, ele marca a etapa em curso como
interrompida, grava `aborted` (nunca `completed`) no `.polycalc_status` da raiz e sai com o código do sinal. O PolyCalc
trata esse pacote como terminado, importa o que houver e avisa que ele foi interrompido. O `run.ps1` do Windows não tem
essa marcação.

## Credenciais de cluster

- Os perfis ficam em `$POLYCALC_HOME/credentials.json`, com permissão 600: host, porta, usuário, chave,
  fila, partição, núcleos, tempo, pasta remota, módulos e caminhos dos programas.
- **Credenciais nunca são gravadas, em lugar nenhum** (nem nesse arquivo, nem no chaveiro do sistema). A senha, ou a
  frase da chave, é informada a cada sessão (botão *desbloquear* no perfil), fica só na memória do PolyCalc e é apagada
  ao sair ou fechar o app. O vigia usa a credencial da sessão; sem ela, avisa que é preciso desbloquear.
  A API e os logs nunca devolvem credenciais.
- **Chave SSH** usa o `ssh`/`scp` do sistema, em modo não interativo. **Senha** (o modo de um computador
  compartilhado) usa o `paramiko`, que vem na instalação, e só conecta a servidor cuja chave já está no
  `~/.ssh/known_hosts` do computador: servidor desconhecido ou com chave trocada é recusado antes de a senha
  sair (E11-S05).
- *Ambiente → Perfis → testar* confere a conexão e mostra se há `sbatch`/`qsub` no servidor.

## Geometrias e lote

- **XYZ por unidades** (`ff.builder = units`): a unidade é embutida com semente 42 e 50 conformeros; vale a de maior distância entre as pontas de ligação; as unidades são empilhadas ao longo desse eixo (ligação de 1,46 Å) e as ímpares giram 180° (alternância sindiotática). A UFF parte dessas coordenadas, sem novo embedding. Na checagem de sobreposição da construção 3D, pares ligados e geminais (`d_topo < 3`) ficam de fora da distância mínima não-ligada (`min_nonbonded_distance_A`, limite 1,2 Å), evitando falsos positivos em ligações C–H normais. Se o confôrmero da unidade escolhido para a série não servir em algum N, o padrão é **parar** a geração do pacote; só troca com `allow_unit_conformer_switch: true` na configuração (ou `--permitir-troca-conformero` na CLI), deixando a troca registrada na proveniência. `ff.builder = whole` volta ao oligômero inteiro (ETKDG).
- **Validação geométrica pós-otimização:** ao importar geometrias otimizadas (`xtbopt.xyz`, `dft.xyz`) de um pacote, o PolyCalc confere automaticamente: preservação do grafo molecular contra o SMILES; planaridade de anéis aromáticos e sistemas fundidos (desvio máximo fora do plano, padrão `0,10 Å`); variação de comprimentos de ligação intra-anel contra o oligômero vizinho da série (padrão `0,05 Å`); contatos não-ligados curtos (`d_topo ≥ 4`, ex.: `H···H < 1,8 Å`); atravessamento de anel (*ring piercing*); e migração de quadrante de diedro inter-unidades (`syn` ↔ `anti`) quando o protocolo pediu um quadrante alvo. Os limiares podem ser ajustados em `geometry_check` na configuração. Anomalias geram avisos e ficam em `geometry_check` nos metadados, sem reotimizar nem descartar cálculos.
- **Alerta que depende da série comparada:** o alerta de ligação contra o vizinho só vale para a série contra a qual foi calculado. O cálculo que recebe o alerta guarda, em `set_labels`, os itens comparados (`itens`) e o conjunto daquele momento (`conjunto`: todos os cálculos do mesmo molde de unidade no mesmo módulo, sem falha e não substituídos; entra também outro protocolo ou outra terminação do mesmo molde, então um cálculo desses pode pedir recálculo sem precisar); o alerta traz também `itens_comparados` (N e cálculo). Quando a série muda (entra um N novo ou um cálculo é refeito), o alerta passa a `recalcular: true` e o cálculo ganha um aviso para importar a série de novo, sem apagar nada.
- **Consistência de série (`n=1..N`):** ao consolidar datasets por oligômero (`datasets.build_dataset` / `polycalc estudo exportar`) e na análise de convergência (`1/N`), o PolyCalc sinaliza quebras bruscas no incremento de energia por unidade `ΔE(n) − ΔE(n−1)` (padrão `5,0 kcal/mol`) e desvios grandes em relação à tendência `1/n` nas propriedades eletrônicas (padrão `0,15 eV`), indicando possível troca de mínimo conformacional em um dos tamanhos da série (ajustáveis em `series_consistency`).
- **Carga formal e multiplicidade:** se o SMILES contém átomos com carga formal (com soma diferente de zero ou que se compensam em soma zero, como um grupo nitro), a construção avisa e a geração do pacote exige carga e multiplicidade declaradas explicitamente nas etapas quânticas e confirmadas pelo usuário: `charge_declared: true` no topo da configuração (na tela, a caixa "Conferi a carga e a multiplicidade das etapas quânticas", que aparece nesse caso e sempre no modo lote; a lista de SMILES tem caixa própria; a marca se desfaz quando o SMILES, a carga, a multiplicidade, as etapas ou o alvo mudam; na CLI, `--carga-declarada`). Os valores pré-preenchidos sozinhos não contam como declaração. Número ímpar de elétrons com multiplicidade 1 (camada fechada) é recusado com erro.
- **Checagem pós-xTB:** ao importar saídas do xTB, ocupação fracionária na fronteira HOMO/LUMO ou gap HOMO–LUMO abaixo do limite configurável (`xtb_gap_suspect_eV`, padrão 0,3 eV, ou `--gap-suspeito` na CLI) marcam o resultado como suspeito (`xtb_suspect: true` nos metadados e na proveniência) com aviso, sem descartar o cálculo.
- **Saída do ORCA com dois conjuntos de spin (UKS/UHF):** HOMO e LUMO saem de cada spin (`HOMO_alpha_eV`, `LUMO_beta_eV`…) e os globais são o maior ocupado e o menor vazio entre os dois; o gap global pode ser bem menor que o de cada spin. O resultado leva `orbital_spin: irrestrito` nos metadados e um aviso com os três gaps. Nas transições do TD-DFT, cada par é nomeado pelo HOMO do seu spin (`HOMO β → LUMO β`). Camada fechada não muda.
- **Mesma geometria em outra máquina:** a semente fixa só repete o embedding na mesma plataforma. As geometrias de partida ficam guardadas no estudo, com proveniência e hash, e são reaproveitadas ao gerar de novo; veja [`REPRODUTIBILIDADE.md`](REPRODUTIBILIDADE.md).
- **Origem padronizada:** todo `00_ff/geom.xyz` sai com o centro de massa na origem e o eixo de menor momento de inércia (a cadeia) em x. O quadrupolo do xTB depende da origem e da orientação.
- **Quadrupolo e dipolo (confôrmero único):** o parser do xTB acrescenta `quad_q1 ≤ quad_q2 ≤ quad_q3`, `quad_trace`, `quad_anisotropy` = √(((q1−q2)²+(q2−q3)²+(q3−q1)²)/2) e `quad_origin_offset_A` (distância do centro de massa de `xtbopt.xyz` à origem; acima de 0,05 Å avisa). Use os invariantes, não `Qxx..Qzz`. Na exportação de datasets, dipolo e quadrupolo saem marcados como `confôrmero único` (coluna `<prefixo>conformer_scope`, metadado na aba `colunas` e nota em `sobre`), indicando que não são médias de ensemble.
- **Quadrupolo na geometria centrada (`quad_centered`, ligado por padrão no GFN2 e no g-xTB):** o xtb refere dipolo e quadrupolo à origem das coordenadas, não ao centro de massa. Com a opção, a etapa xTB faz um ponto único (`quad/`) numa cópia de `xtbopt.xyz` com o centro de massa na origem e os eixos de inércia nos eixos; geometria, energia, HOMO/LUMO, IP/EA e espectro continuam os da otimização. As componentes (xx, xy…) ficam no referencial de inércia e não se comparam com execuções sem a opção. O |μ| de molécula neutra não depende da origem; os invariantes do quadrupolo também não em neutra apolar, mas dependem em íons e em neutras polares (termo proporcional a μ·d): compare-os só com a mesma referência (`quad_origin_offset_A`). O centrador só conhece as massas de H, B, C, N, O, F, Si, P, S, Cl, Se, Br e I; com outro elemento (ou sem python3, ou XYZ ilegível) não centra, o quadrupolo fica o da otimização e o `xtb.err` diz por quê. Se a energia do ponto único diferir da otimização em mais de 1e-4 Eh (`quad_sp_energy_delta_Eh`), sai uma nota pedindo para conferir a geometria — não rebaixa o estado.
- **Lote:** `POST /api/pipeline/batch` (ou "todos os polímeros do projeto" na tela) cria um pipeline por polímero do projeto na variante escolhida. A variante `truncated` é a capeada com CH3 (coluna `smiles_T*`).
- **Pela linha de comando:** `polycalc estudo` cria o estudo, importa o CSV, gera os pacotes, importa as saídas e exporta a tabela sem abrir a tela (veja [`CLI.md`](CLI.md)).
- **Conjuntos de geometrias:** `polycalc export-geometries PASTA_DO_PACOTE DESTINO` junta `xtbopt/<nome>_N<n>.xyz` e `dftopt/<nome>_N<n>.xyz` e lista o que falta.

## Do SMILES à tabela, sem ficar esperando

- **Uma lista de SMILES:** na tela Novo cálculo, "Ou uma lista de polímeros" (uma linha: `nome, SMILES`, opcionalmente o capeado). A API é `POST /api/pipeline/batch` com `polymers`. A unidade completa e a capeada com CH3 (regra da E02-S01) são criadas no projeto; os cálculos quânticos rodam na capeada (`variant: truncated`) e os descritores na completa.
- **Etapas:** Descritores (RDKit e Mordred, no próprio PolyCalc) → campo de força → xTB → DFT → sTDA → TD-DFT. Cada etapa se desliga na tela.
- **Armazenamento (escolha ao enviar, em "Ao terminar, trazer para este PC"):** os arquivos completos (`.gbw`, densidades, cubos, temporários) ficam no cluster, em `remote_dir`, porque um computador de mesa não comporta tudo. O PolyCalc monta um `tar.gz` lá e traz:
  - **só os resumos (padrão):** as saídas que os parsers leem (`xtb.out`, `props.out`, `xtbopt.xyz`, `dft.out`, `dft.xyz`, `tddft.out`, `*spectrum.dat`/`tda.dat`, `*stda.out`, `detailed.out`, `band.out`, `md.out`, `xtb.trj` e o status);
  - **os mais importantes:** soma entradas, `*.err`, `*.log`, `*.xyz`, `*.dat`, `*.hsd`, `*.json` e trajetórias leves;
  - **os completos:** a pasta inteira, sem limite.

  Nos dois primeiros níveis cada arquivo precisa ter menos de 20 MB (`RESULT_MAX_MB`). Os valores vão para o banco e para a tabela consolidada (Datasets, exportável em CSV). O aviso de término diz onde ficou o restante.
- **Vigia (quando o cluster é consultado):** uma vez ao abrir o app; quando chega o e-mail de término ou falha do job; quando você clica em *Atualizar andamento*; e, se ligada em Ambiente, numa consulta de reserva espaçada: a primeira depois de 50% do tempo pedido à fila (`walltime`), e o intervalo dobra a cada consulta, de 2 h até 12 h. A reserva vem ligada no Linux e desligada no Mac e no Windows. Jobs do mesmo perfil são consultados numa conexão só (no Linux e no Mac o `ssh` reaproveita a conexão por 2 minutos). Se o job saiu da fila sem terminar (Slurm: `squeue`/`sacct`; PBS: `qstat`), o pipeline vira `failed`, o que existe é baixado e importado. Ao terminar, importa sozinho, monta uma tabela consolidada (Datasets) e grava um aviso (lista "Avisos", toast e central de notificações do sistema; `POLYCALC_DESKTOP_NOTIFY=0` desliga). Ao abrir o app ele confere o que ficou pendente. Credencial: o perfil precisa estar desbloqueado na sessão (senha ou frase da chave, só em memória); se não estiver, o vigia avisa em vez de falhar em silêncio.
- **E-mail do Slurm (opcional):** perfil com "E-mail de aviso" faz o script pedir `--mail-type=END,FAIL`. Em Ambiente, "Aviso por e-mail do cluster" liga a leitura da caixa (IMAP): só o assunto das mensagens novas, só o número do job; a senha fica na memória.
- **Gráficos:** a aba Análises do projeto lê os resultados importados.

## Manuais dos programas

**Ambiente → Manuais dos programas** (ou `polycalc manuais baixar`) baixa da fonte oficial os manuais de ORCA, xtb,
g-xTB, std2/stda, xtb4stda, DFTB+, RDKit, Open Babel, Torque, OpenPBS, Slurm e Open MPI para `<dados>/manuais/`, com
a licença de cada um. Nada disso vai no repositório. A busca da tela e `polycalc manuais buscar "texto" --etapa dft`
devolvem o trecho, a seção ou página e o link oficial. Na falha de uma etapa, o diagnóstico já traz os trechos que
tratam do erro, e a consulta à IA os recebe com a fonte, para citar. Um manual que você já tem (PDF, HTML, Markdown,
texto) entra com `polycalc manuais importar arquivo --programa nome`.
