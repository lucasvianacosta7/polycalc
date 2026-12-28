# Mudanças

Formato inspirado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/); versões no padrão
[SemVer](https://semver.org/lang/pt-BR/). A versão está em `pyproject.toml`.

## [Não lançado]

### Adicionado
- **Seleção por regra no manifesto** (pedido 2026-12-28_1622): quando uma medida com limiar escolhe quais polímeros
  recebem um segundo cálculo, `polycalc estudo pacote --selecao REGRA.json` gera pacote só para os selecionados e grava
  no `manifest.json` (`selecao`) a medida com a definição, o limiar, a comparação, o valor e a situação de cada caso, e
  a tabela pronta em `selecao.csv`. Limiar e comparação são obrigatórios, sem padrão; a comparação diz se o valor igual
  ao limiar entra. Caso sem a medida aparece como "sem valor", com o motivo; inclusão fora da regra tem campo próprio
  (`manuais`), com data e motivo. `estudo selecionar` só aplica a regra; `estudo conferir-selecao`, `estudo pacote` e
  `estudo exportar` avisam pelo nome (código 3) o selecionado que falta na saída.
- **Girar só o diedro na segunda conformação** (pedido 2026-12-28_1622, item 4): com `anti+syn`, a opção
  `rotate_second` (desligada por padrão) faz a syn a partir da anti já pronta, girando cada diedro entre unidades sem
  nova minimização: ligações, ângulos e a geometria de cada unidade não mudam. O manifesto registra a geometria de
  origem, e o giro que encosta átomos é recusado.
- **Manifesto de tempo por etapa** (pedido 2026-12-20_0242): `polycalc manifesto-tempo PASTA... [--saida T.json]`
  guarda, para cada cálculo de um conjunto de pacotes, o tempo de parede lido da saída do programa com
  `arquivo:linha` (ORCA `TOTAL RUN TIME`, xtb `total:` / `* wall-time`), os núcleos do programa e os alocados
  (`.polycalc_cores`, novo no run.sh), a máquina, o programa com a versão e onde ficaram os temporários. O custo soma
  todas as tentativas e execuções auxiliares (cópia idêntica conta uma vez), também as das rodadas anteriores que um
  reinício sobrescreveu (diário `.polycalc_runs`, novo no run.sh), com o número de tentativas. Custo que se sabe que
  falta (rodada interrompida, por exemplo) dá "tempo parcial". sTDA e DFTB+ ficam "sem tempo" (linha de tempo
  desconhecida, nada inventado). Só lê. A etapa sTDA roda no disco local do nó quando o perfil define
  `POLYCALC_LOCAL_TMP`, e traz as saídas de volta.
- **Lista da SI e marcadores vencidos** (pedido 2026-12-14_1621, itens 2 e 3): `polycalc lista-si SI [--principal
  TEXTO ...] [--formato md|tex] [--saida ARQ]` monta a lista de conteúdo do material suplementar com os títulos de
  seção e as legendas de tabela e figura, e aponta numeração S repetida, fora de ordem ou com buraco, referência sem
  alvo (inclusive `\ref` sem `\label`), legenda nunca citada no texto principal e se a última tabela/figura citada
  no texto principal é a última legenda. `polycalc marcadores ARQ... [--raiz PASTA] [--hoje AAAA-MM-DD]` acha
  `[vira X quando <condição>]` cuja condição já vale, com condições de lista fechada (`contagem("padrão") <op> N`,
  `existe("caminho")`, `data <op> AAAA-MM-DD`), sem `eval`, com o padrão preso à raiz. Os dois leem Markdown, LaTeX e
  `.docx`; o `.docx` é lido da memória com `zipfile` e `xml.etree`, só as partes esperadas, recusando caminho
  estranho, bomba de compressão e XML com `DOCTYPE`/`ENTITY`. Só leem; a lista sai em Markdown ou LaTeX.
- **Distância ao S₁ em todo máximo do espectro alargado** (pedido 2026-12-14_1621, item 1): a tabela de espectros do
  `polycalc estagio7` traz, em toda linha de toda série, `band_max_minus_s1_eV` e `global_max_minus_s1_eV` e as
  bandeiras `band_max_far_from_s1` e `global_max_far_from_s1` (|máximo − S₁| > limite), com o limite usado em
  `s1_limit_eV`. O limite vem de `--limite-s1-eV` (agora também sem `--janela-eV`) ou do pacote de padrões local
  (`spectral_flags.s1_distance_limit_eV`); sem nenhum, a distância sai e as bandeiras ficam vazias. O mesmo limite
  marca `far_from_s1` da janela.
- **Prova de término por cálculo e recontagem** (pedido 2026-12-13_1905): `polycalc manifesto-termino PASTA...
  [--saida M.json]` guarda, para cada cálculo (`<molécula>/<etapa>`) de um conjunto de pacotes, a linha literal da
  saída principal da etapa que prova o término normal com `arquivo:linha` (ORCA e xtb; saída auxiliar não vale; DFTB+
  e sTDA ficam "sem prova", com o motivo), os
  `.err` (tamanho, SHA-256 e últimas linhas), o código de saída e o SHA-256 de cada arquivo. "N de M terminaram" sai
  só do manifesto: conta quem tem a linha **e** código 0 (etapa sem o resultado esperado nunca conta; pasta sem
  cálculo é erro; varredura fora do dímero é "não se aplica" e fica fora do M; código 1 quando nem tudo foi
  provado). `polycalc recontar PASTA... --antes M.json` refaz o
  manifesto com as mesmas funções e mostra o antes e o depois (entraram, saíram, mudaram de veredito ou de arquivos).
  O run.sh passa a gravar `.polycalc_exit_code` em cada etapa. Só lê as pastas; não segue links.
- **Bandeira vazia é erro**: `polycalc validar-bandeiras ARQ.csv --coluna C` falha (código 1) com `arquivo:linha`
  quando uma coluna de bandeira está vazia ou fora de sim/não; o manifesto de término recusa `terminou` vazio ou sem
  prova.
- **Solvente implícito usado de fato** (pedido 2026-12-13_1845): a importação do ORCA (DFT e TD-DFT/CIS) copia do
  último bloco `CPCM SOLVATION MODEL` o modelo (CPCM/SMD), o solvente, ε, o índice de refração, Rsolv e a função ε,
  e do último cabeçalho `LR-CPCM (...)` o regime do TD-DFT (equilíbrio/não equilíbrio), cada um com a linha da saída.
  Ausente = `não lido (motivo)`, nunca um padrão. Vai para a proveniência (`solvation`), o
  `manifesto_calculos.csv` (`solvente_implicito`) e os portões D e E/F, sem mudar veredito.
- **Teste do fechamento da otimização** com o gradiente cumprido além da conta e o passo acima da tolerância: os
  cinco critérios e as razões valor/tolerância ficam registrados.
- **Geometria de cada célula contra a referência do nível** (pedido 2026-12-13_1650): `polycalc conferir-celulas
  MANIFESTO.json [--tol-A Å] [--saida rel.csv]` compara, só lendo, a geometria das saídas de cada célula (sistema ×
  nível × método) com a referência declarada do nível e entre as cópias, pelo conteúdo (`geometry_match`, bohr → Å
  pela constante única). Tolerância sem padrão (geral, do nível ou `--tol-A`). Falha fechada: sem referência,
  referência discordante, cópias discordantes ou marcas diferentes deixam a célula sinalizada, sem marca. Relatório
  por célula com a referência usada e o hash dela, o desvio máximo e o motivo.
- **Veredito da estabilidade ligado ao alvo pelo conteúdo** (sugestão do Nexus de 13/12, item 2): `polycalc
  ligar-estabilidade ESTAB ALVO --receita estab.inp` liga o veredito da análise de estabilidade do SCF ao cálculo-alvo
  por três chaves, nunca pelo nome da pasta: eco da entrada × receita (palavras-chave como conjunto, blocos como
  sequência de palavras, sem geometria, comentários e recursos da máquina; `--ignorar` para outras), geometria pelo
  conteúdo e hash (`casar-geometria`, `--tol-A`) e versão do ORCA. Chave que não bate ou falta deixa o veredito
  "não ligado (sem decisão)", com o motivo e `arquivo:linha`. Só lê. Novo módulo `pipeline/stability_link.py`.
- **Última iteração do SCF, reintegração à parte e lista da marca de estabilidade** (pedido 2026-12-13):
  `polycalc mesma-funcao-de-onda` lê também a energia da última iteração do SCF (a última linha da tabela de
  iterações do SCF que deu a energia final) e compara com a tolerância própria `--tol-E-iter-Eh`, sem padrão. As
  tolerâncias de energia ficam assim: `--tol-E-Eh` (total, como antes), `--tol-E-iter-Eh` ou as duas, pelo menos uma.
  Saída sem a tabela de iterações fica "sem decisão" quando a última iteração é pedida. A parcela da reintegração da
  troca depois do SCF (`Exchange energy change after final integration`) de cada saída aparece à parte, na tela e no
  CSV, com `arquivo:linha`. Quando a referência tem teste de estabilidade e o alvo tem a mesma função de onda (a marca
  fecha), o comando lista todas as saídas da pasta com a mesma geometria (pelo conteúdo, como `casar-geometria`;
  `--tol-A`) e o mesmo bloco do funcional, com o tipo de cálculo (estados excitados singletos/tripletos, teste de
  estabilidade, SCF), a carga e a multiplicidade. As citações `arquivo:linha` contam só `\n` (arquivo lido em binário):
  um `\r` solto não desloca a linha em relação ao editor. A tabela de iterações vale nos dois formatos: com o título
  `SCF ITERATIONS` (ORCA 5) e só com o cabeçalho `Iteration    Energy (Eh)` dos blocos DIIS/SOSCF (ORCA 6, energias
  com até 20 casas); sem tabela, vale o último `Total Energy :` das caixas `ITERATION` (impressão detalhada do ORCA 5).
  "Mesmo funcional" compara só o bloco do funcional: as linhas da aproximação RI (base auxiliar) ficam de fora.
- **Partida do SCF e conferência "mesma função de onda"** (pedido 1616, adendo 3): cada cálculo do ORCA registra se o
  SCF partiu do zero (com o chute inicial literal) ou de orbitais lidos (`MORead`, `%moinp`, AutoStart), na
  proveniência (`scf_start`) e no `manifesto_calculos.csv` (`scf_partida`). O novo
  `polycalc mesma-funcao-de-onda ALVO PASTA --tol-E-Eh X --tol-orb-eV Y` compara, só lendo, o estado fundamental de
  um cálculo com as saídas da mesma cadeia: referência de preferência uma execução que partiu do zero (mesmo
  interrompida depois do SCF), tipo da função de onda, ocupações, energia SCF e energias orbitais. As duas tolerâncias
  são obrigatórias, sem padrão (veja [`docs/PRODUCAO.md`](docs/PRODUCAO.md#mesma-função-de-onda-polycalc-mesma-funcao-de-onda)).
- **Classe de fechamento da otimização do ORCA** (pedido 1616, item 1): além de "convergiu sim/não", a importação
  grava como a otimização fechou, lido da mensagem literal do ORCA (todos os critérios / `overachieved` de gradiente
  ou de passo / tudo menos a energia), e os resíduos do último ciclo de cada critério, em valor e em múltiplo da
  tolerância. Aparece numa tabela no detalhe do cálculo, na proveniência da exportação (`opt_closure`,
  `opt_residuals`) e no `manifesto_calculos.csv` (`fechamento_otimizacao`, `residuos_ultimo_ciclo`). Só informa: o
  portão e o estado do cálculo não mudam.
- **Descritor de janela e transição dominante no estágio 7** (pedido 1616, item 2): `polycalc estagio7 --janela-eV
  MIN MAX` acrescenta à tabela de espectros o máximo do espectro alargado dentro da janela, a bandeira de máximo na
  borda, a transição dominante procurada na mesma janela (maior força do oscilador ali) e a diferença ao S₁;
  `--limite-s1-eV` liga a bandeira `far_from_s1`. Nenhum dos dois tem padrão; sem eles, a tabela não muda.
  Itens 3–5: a razão entre o 2º e o 1º máximo do espectro alargado na janela (`window_peak_ratio`, quase empate), a
  variação de (máximo da janela − S₁) entre tamanhos vizinhos da mesma série (`switch_delta_eV`) com a bandeira
  `band_switch` acima de `--limiar-troca-eV` (sem padrão), e uma regra única de janela (`in_window`) para o espectro e
  para a transição dominante (antes, um estado em cima da borda podia entrar e o ponto da grade na mesma energia não).
- **Casar pelo conteúdo, constantes únicas e par marcado** (pedido 1616, adendo 2): a origem de uma geometria
  (importação ou otimização) passa a ser conferida pelo conteúdo: mesmos átomos na mesma ordem e desvio máximo dentro
  da tolerância, nunca abaixo da precisão impressa, com o desvio registrado. Novo comando
  `polycalc casar-geometria ALVO PASTA [--tol-A] [--saida rel.csv]` acha, só lendo, a saída que produziu uma geometria
  sem depender de nome de arquivo ou pasta. As constantes físicas (bohr→Å, hartree→eV e kcal/mol, eV→kcal/mol, hc,
  R) moram num lugar só, `polycalc.constants`, com os valores do CODATA 2018 citados; as 13 cópias espalhadas saíram,
  e um teste recusa cópia nova. Alguns valores mudaram nas últimas casas, todos abaixo de 5 × 10⁻⁸ relativo:
  hartree→eV era 27,211386 no DFTB+ (≈ 9 × 10⁻⁹ relativo; muda o nível de Fermi, a única energia absoluta afetada);
  hartree→kcal/mol era 627,509474 na varredura, na sensibilidade, na troca de geometria e nos cálculos (≈ 10⁻¹⁰);
  hc era 1239,84198 eV·nm no estágio 7 (≈ 3 × 10⁻⁹) e 1239,84193 na tela (≈ 4 × 10⁻⁸, conversão λ ↔ E). Abaixo de
  10⁻⁹ relativo, também mudaram: hc 1239,841984 eV·nm em `parsers/common.py` (≈ 3 × 10⁻¹⁰); hartree→kcal/mol
  627,5094740631 em `services/series_consistency.py` e no Δ da análise de estabilidade em `parsers/orca.py`
  (≈ 7 × 10⁻¹⁴); eV→kcal/mol 23,0605478306 em `services/series_consistency.py` (≈ 8 × 10⁻¹³); R
  1,98720425864083 × 10⁻³ kcal/(mol·K) em `chem/scan_branch.py` (≈ 9 × 10⁻¹⁶). O
  `HARTREE_TO_EV` de `parsers/orca.py` e o `EH_TO_EV` de `pipeline/gates.py` eram definidos e não eram usados: nenhum
  número em eV do ORCA nem dos portões muda. A busca de `casar-geometria` lê no máximo 20 000 arquivos e avisa
  quando parou (código 2 sem nenhum `casa`). Na comparação método × método, o par fica marcado quando qualquer um dos dois lados
  tem bandeira (concluído com aviso, fórmula da saída que não confere), e o resumo estatístico sai com e sem os pares
  marcados.
- **Proveniência por cálculo e portão de identidade** (pedido 0812): a aba `proveniencia` do XLSX e o novo arquivo
  irmão `<nome>.proveniencia.csv` (também na tela, ao lado de "Sobre (JSON)") trazem, por cálculo, a versão do
  PolyCalc que o importou, o programa e a versão, o nível de convergência ("não registrado" quando não há) e a
  identidade da estrutura: fórmula esperada (n × unidade + terminais) × fórmula do arquivo de saída, com `ok`,
  `falha` ou `não conferida`. Falhas viram aviso na exportação e um resumo na aba `sobre`. As colunas do CSV do
  dataset não mudam. O estágio 7 grava também `estagio7_proveniencia.csv` (um cálculo por linha). Novo comando `polycalc auditar-identidade PASTA [--unidade U --terminais T] [--saida rel.csv]`
  confere pastas antigas só lendo (código 1 quando há falha). A importação passa a ler a geometria de cada etapa pelo
  mesmo código: uma pasta importada com geometria por atalho (symlink) ou XYZ acima de 20 MB passa a ter a identidade
  "não conferida" em vez de lida, e do `dft.out` só se lê o começo (onde fica o eco da entrada).
- **Portão de reprodutibilidade (job 0)** (pedido 0830, item 1): antes do primeiro lote num perfil de computador de
  cálculo (ou com ORCA, módulos ou variáveis novos), o PolyCalc envia um cálculo de referência e compara energia,
  geometria (RMSD) e frequências com o resultado conhecido, com tolerâncias configuráveis. O lote depende do job 0 no
  escalonador (`afterok`; sem fila, o `run.sh` espera o job 0) e só começa se ele passar; reprovado, o lote sai da
  fila e o cálculo termina com o motivo. A referência fica fora do git (`polycalc portao referencia`); o relatório diz
  o que o portão cobre e o que não cobre (por exemplo, TD-DFT). O veredito é gravado de uma vez, e um veredito
  ilegível só reprova depois que o job 0 sai da fila. Veja `docs/REPRODUTIBILIDADE.md`.
- **Admissão no lançador local** (pedido 0830, item 3a): antes de iniciar o `run.sh` na própria máquina, o PolyCalc
  confere quantos cálculos locais já rodam (`max_locais`, padrão 1), os núcleos pedidos contra os da máquina e a
  carga, e a temperatura (`temperatura_max_C`, padrão 90 °C, onde houver sensor). Com a vaga ocupada, o novo espera o
  outro terminar (sem teto); com a máquina quente, espera esfriar até 1 h. Pipelines rodam em threads próprias:
  quem calcula ou espera a vaga não segura importações, descritores e outras tarefas curtas; montar o pacote e enviar
  por SSH seguem limitados a `workers` de cada vez. Núcleos demais viram aviso na execução, sem
  mudar o estado final; a carga de fundo vai só para o log. Limites no `checagem_envio.json`; ver
  `docs/CHECAGEM-ENVIO.md`.
- **S₁ e bandas empatadas no estágio 7** (pedido 0830, item 2): `estagio7_espectros.csv` traz o S₁ (energia,
  comprimento de onda e força), o máximo global, a lista dos máximos locais e a bandeira `tied_bands` quando a segunda
  maior altura chega a `--limiar-empate` × a maior (padrão 0,90); a CLI avisa quantos espectros têm a bandeira.
  Só contam máximos internos: um espectro que ainda sobe na borda da grade (estado acima de 7 eV) não ganha máximo
  ali, e as alturas ficam relativas ao maior máximo local interno.
- **Etapa com aviso** (pedido 1350): a etapa herda o pior estado dos seus cálculos. Quando a leitura dos resultados
  levanta aviso, a etapa deixa de aparecer como "Concluído" e mostra "Concluído com aviso", com o mesmo selo e a mesma
  cor do pacote. Isso vale na janela da execução, na tabela técnica e nas bolinhas da lista. No andamento, a linha do
  tamanho afetado abre com um clique a lista dos avisos em frase simples, com a etapa e o que afetam. O estado gravado
  da etapa não muda: o pior estado é calculado na leitura (`stage_status` e `stage_warnings` da API). Etapas sem aviso
  ficam como estavam. Vale só a importação mais recente de cada etapa (depois de um reenvio que deu certo, a falha
  antiga não conta; cálculo substituído também não). A linha que falhou ou ficou pela metade também abre as frases
  coletadas, e a lista aberta continua aberta quando a janela se atualiza.
- **Extrapolação "não determinada"** (pedido 0320, item 11): no `estagio7_extrapolacao.csv`, a forma que satura com
  n₀ no limite da grade de busca não relata E∞ e diz o motivo (`saturating_note`). Erro do ajuste (erro-padrão
  de E∞ pela pseudo-inversa: `linear_inf_fit_error`, `saturating_inf_fit_error`), rotulado como tal e vazio quando a
  matriz do ajuste é mal condicionada; a incerteza do limite continua sendo a diferença entre as formas. As colunas
  novas mudam a posição das seguintes no CSV: leia pelo nome da coluna.
- **Mesmo oligômero no mesmo nível** (pedido 0320, itens 4b e 5b): num pacote com anti e syn, os cálculos de xTB
  e DFT das duas estruturas saem lado a lado no detalhe (energia relativa em kcal/mol, gap e Δgap contra a de
  energia mais baixa); na lista, a que não é a mais baixa ganha o selo "há estrutura de menor energia". Na API, `same_level`.
  A escada automática do SCF não separa o par; DFTB+ fica de fora (a assinatura não separa a parametrização).
- **Teste de sensibilidade à partida** (pedido 0320, item 7): opção avançada `sensitivity_shift_deg` na etapa xTB.
  Depois da otimização aceita, a etapa reotimiza uma cópia com todas as torções entre anéis do esqueleto deslocadas do
  ângulo pedido e um controle sem deslocamento, na mesma máquina e versão. O detalhe do cálculo mostra o desvio médio e
  máximo dos diedros e as diferenças de energia e gap (deslocada − controle), com uma dica de como ler; o relatório fica em `start_sensitivity`
  nos metadados. Extra: não muda a geometria, não derruba a etapa e fica fora do tempo de parede. Só no `run.sh`. Lista de
  torções vazia fica incompleta; diferença que estoura vira vazia; diedro espelhado (φ e −φ) conta como desvio (`docs/PRODUCAO.md`).
- **Rótulo da geometria** (pedido 0320, itens 4 a 6): cada cálculo de xTB, DFTB+, DFT, sTDA e TD-DFT diz se a
  geometria em que foi feito é mínimo (frequências sem imaginária além da tolerância), não é mínimo, ponto
  estacionário não caracterizado (otimizada sem frequências) ou não caracterizada, vindo da etapa que a otimizou.
  O rótulo e a geometria recebida (etapa, SHA-256 da entrada e se ela é a saída daquela etapa, o que não vale no
  recomeço da última geometria) ficam nos metadados, na proveniência do dataset, no
  `manifesto_calculos.csv` e no detalhe do cálculo; "não é mínimo" vira selo na lista e aviso em quem usa a geometria.
- **Escada do SCF, retirada da estabilidade e método efetivo** (pedido 0320, itens 1 a 3): a escada de convergência
  do SCF no reenvio automático não desce quando a mesma etapa (ou o log do job) mostra outra causa do término anormal
  (memória, entrada, multiplicidade, disco, programa ausente, falha de segmentação); a correção para com a causa na
  tela. Nova lista opcional, no DFT e no TD-DFT, de mensagens literais que retiram a análise de estabilidade: só com
  uma delas na saída (o código de saída não basta) a etapa roda de novo sem `STABPerform`, a partir da entrada
  original, e a mensagem fica em `stability_dropped_because`. Avisos do ORCA que trocam ou desligam algo pedido vão
  para `method_warnings` nos metadados do cálculo, com aviso, selo "método efetivo ≠ pedido" na lista e no detalhe
  das execuções e coluna na proveniência do dataset.
- **Os dois padrões conformacionais num pacote** (pedido 2012, item 1a): diedro entre unidades `anti+syn` (construção
  por unidades). Cada N a partir de 2 vira uma pasta por padrão (`_N<n>_anti`, `_N<n>_syn`) com geometria, entradas,
  linha no `manifesto_calculos.csv` e cálculo importado próprios; o padrão entra nos parâmetros e na assinatura do
  protocolo (anti e syn não se substituem) e no rótulo das séries. Só N = 1 é recusado; um padrão sem nenhuma
  geometria de partida trava o pacote antes de gravar arquivos. O manifesto ganha `padrao_conformacional` e
  `diedros_partida`, e `diedros_finais` passa a trazer todas as torções entre anéis do esqueleto, com sinal e átomos
  (base 1, declarada na coluna `base_indices_diedros`), depois de cada otimização (pré-otimização, xTB e DFT); antes era só o ângulo das junções na
  pré-otimização. No plano de trabalho, a célula fica com o padrão menos adiantado.
- **Andamento do TD-DFT** (pedido 2012, item 2): `polycalc estudo andamento-tddft SAIDA.out` lê o Davidson do ORCA 6
  (TDA, RPA e os dois blocos com tripletos), terminado ou em andamento, e diz se convergiu, não convergiu, foi
  interrompido ou segue. Em andamento, estima uma faixa de iterações e de tempo que faltam pelos vetores processados
  em cada iteração (a iteração 0 e a reconstrução do espaço processam mais) e pela queda do resíduo, limitada pelo
  máximo de iterações; sem tendência de queda, só o mínimo. O tempo é o que o ORCA informa por iteração.
- **Comparação entre padrões conformacionais** (pedido 2012, item 1b): `polycalc estudo tabela-torcoes --comparar`
  compara cada XYZ com o 1º, torção do esqueleto por torção, e avisa (código 4) quando outra torção além da escolhida
  (`--escolhida`) mudou, ou mais de uma sem ela. Mudou = |Δφ| circular acima do limiar, ou troca de sinal fora da
  faixa plana (+178° → −178° não conta). Limiar e faixa no pacote de padrões local (`torsion_patterns`), com padrões
  genéricos 30° e 5°. Oligômeros diferentes ou listas de torções diferentes são recusados.
- **Escala de referência dos HOMO/LUMO experimentais** (pedido 1205): o CSV experimental aceita, por linha,
  `escala_referencia` e `ref_vs_vacuo_eV` (opcionais; referência que não é número negativo é ignorada e listada no
  relatório). Níveis de energia, Cálculo × experimento e Custo × precisão avisam, sem bloquear, quando juntam escalas
  diferentes ou valores sem escala. Conversão opcional para uma escala-alvo do pacote de padrões
  (`experimental_target_scale`), só de HOMO/LUMO absolutos e só de fontes com referência: `E_alvo = E_fonte +
  (ref_alvo − ref_fonte)`; gap não muda. Sem escala-alvo, nada é convertido. Migração `0007` (duas colunas novas,
  vazias nos valores já importados). A nota cita o polímero cuja média junta repetições de escalas diferentes e
  diz como informar a escala. O CSV experimental passa a aceitar o sinal tipográfico de menos (−) nas colunas
  numéricas.
- **Scratch estimado antes do envio** (ORCA, só no envio pela tela): piso grosseiro, sem calibração, pelo número
  de funções de base (geometria inicial e tabela pública de bases, H–Kr) e pela tarefa (SCF, `Freq`, TD-DFT, com
  tripletos), conferido contra o espaço livre da pasta do pacote no cluster (`df -Pk`). Conta só as matrizes N×N:
  as integrais RI de 3 índices do TD-DFT e da Hessiana (≈ N³) e os arquivos por processo ficam de fora. Pouco espaço
  bloqueia o envio, com as saídas na mensagem; com `POLYCALC_SCRATCH`, o `run.sh` confere o disco do nó e, sem
  espaço, roda o ORCA na pasta da etapa. Fator de ajuste `fator_scratch` no `checagem_envio.json` local.
- **Troca de ramo na varredura torsional** (pedido 0820, parte B): a leitura do `xtbscan.log` mede, em cada ponto,
  as outras torções do esqueleto e compara com a partida (`dimero.xyz`); troca de sinal fora da faixa plana, ou
  variação acima de um limite configurável (padrão desligado), conta como troca de ramo e gera aviso com os pontos.
  A média de Boltzmann de |φ| (`scan_boltzmann_mean_abs_dihedral_deg`) só sai com todos os pontos no mesmo ramo
  entre si e a grade completa (todos juntos fora do ramo da partida ainda é um ramo só, com a marca); senão, o
  resultado leva o rótulo `ramos misturados` (ou `ramo não conferido`) sem número, e pontos em ramos diferentes entre
  si geram aviso mesmo quando nenhum trocou em relação à partida. Três parâmetros novos da
  etapa, só de leitura. `polycalc estudo partida-da-referencia` grava a segunda partida dos pontos escolhidos a partir
  da geometria de referência (partida, restrição do diedro e origem com SHA-256), contra a histerese (a diferença
  entre ir e voltar na varredura).
- **Registro da análise de estabilidade do SCF** (ORCA, `STABPerform`): menor autovalor de cada análise (com
  sinal) e veredito; quando o ORCA reinicia o SCF, também o menor autovalor da 1ª análise, a energia antes e depois do
  reinício, ⟨S²⟩ e o tipo final da função de onda, nos metadados do cálculo, no `gate_*.json` e em colunas novas do
  `manifesto_calculos.csv`, com aviso no cálculo. Lê o formato do ORCA 6 e o antigo.
- **Tipo da função de onda em cada cálculo do ORCA** (camada fechada, restrita de camada aberta, irrestrita ou
  irrestrita com simetria quebrada) e aviso quando uma comparação junta simetria quebrada com outro tipo: Níveis de energia,
  Método × método, Cálculo × experimento, Custo × precisão, Convergência com N e datasets (aviso no relatório e coluna
  `funcao_de_onda`).
- **Valores por spin em saída irrestrita do ORCA (UKS/UHF)**: HOMO, LUMO e gap de cada spin (`HOMO_alpha_eV`,
  `gap_beta_eV`…), com o global (maior ocupado e menor vazio entre os dois spins) e a origem declarada; o portão do
  SCF grava `ks_gap_alfa_Eh` e `ks_gap_beta_Eh`, e o `manifesto_calculos.csv` ganha a coluna `orbitais_spin`. Na aba
  de transições, cada par é nomeado pelo HOMO do seu spin e a nota mostra o HOMO α e o β.
- **Alerta que depende de um conjunto de comparação**: o alerta de ligação intra-anel contra o vizinho da série guarda
  os itens comparados e a série em vigor (`set_labels` nos metadados do cálculo, `itens_comparados` no alerta); quando
  a série muda (N novo ou cálculo refeito, por qualquer importação), o alerta é marcado `recalcular` e o cálculo recebe
  um aviso. Nada é apagado. O conjunto vigiado são todos os cálculos do mesmo molde de unidade no módulo: um cálculo de
  outro protocolo ou de outra terminação do mesmo molde também marca o alerta (a mais, nunca a menos).
- **Versão do programa no manifesto e aviso de versões diferentes no estudo**: o `manifesto_calculos.csv` ganha as
  colunas `programa` e `versao_programa` (lida da saída da etapa como o parser a lê; vazia se a saída não diz). Quando o
  mesmo programa aparece em mais de uma versão entre os cálculos em vigor de um estudo, o cálculo novo recebe um aviso
  com as versões, e a importação lista uma linha por programa nos avisos do pipeline, no registro da importação por
  pasta e em `importar-saidas` (`avisos_versao`, linha `VERSÃO:`). A versão vai limpa ao banco e à tela (sem caracteres de
  controle, até 200 caracteres).
  Um cálculo que falhou não gera o aviso de versão do cálculo (o resumo do estudo continua contando as versões em
  vigor). A importação por pasta passa a gravar o DFTB+ com nome e versão como o pipeline já fazia: a assinatura de
  protocolo dos cálculos DFTB+ importados por pasta muda (de `dftb ?` para `DFTB+ <versão>`): reimportar um cálculo
  DFTB+ antigo não substitui o que já estava no banco (ficam os dois, como protocolos diferentes).
- **Mapa de fragmentos de um oligômero** (`polycalc estudo mapa-fragmentos` e `conferir-mapa-aneis`): diz que átomos
  de um XYZ pronto pertencem a cada unidade repetitiva. Regra oficial (elo-ponte): cortes nas pontes do grafo que
  separam unidades inteiras, cada pedaço conferido contra o grafo da unidade de referência (`[*:1]`/`[*:2]`); a
  unidade que não casa é recusada. Caminho alternativo por sistemas de anéis, só com uma conferência registrada
  (JSON com SHA-256) que concordou com o mapa oficial num XYZ em que os dois saem. O mapa grava a regra, o SHA-256 do
  XYZ e o do próprio mapa e, no caminho alternativo, a conferência usada.
- **Reotimização deslocada, andou?**: o portão do xTB mede o RMSD (depois do alinhamento) entre a partida deslocada
  (`hess/xtbhess.xyz`) e o fim (`hess2/xtbopt.xyz`), e entre a geometria de antes e o fim, e avisa quando a
  otimização praticamente não andou ou voltou para a de antes (`displaced_rmsd_min_A`, padrão 0,01 Å; 0 desliga).
- **Torção perto de 90° = lado indefinido** no guarda de troca (`swap_dihedral_band_deg`, padrão 0, desligado): o
  par não conta como troca e o portão avisa.
- **Torções de um XYZ pronto** (`polycalc estudo girar-diedros` e `tabela-torcoes`): gira diedros escolhidos de um
  XYZ (rotação rígida do lado menor da ligação central, recusa de ligação em anel e de rotação que muda as ligações,
  conferida no arquivo gravado com a medida de diedro do PolyCalc) e grava a origem (SHA-256 da entrada e da saída,
  ligações e ângulos antes e depois); e tabela em CSV, de vários XYZ, das torções entre anéis do esqueleto, com a base
  dos índices declarada, os 4 átomos, φ, |φ|, desvio do plano, quadrante e o SHA-256 de cada arquivo (só o nome do
  arquivo, sem a pasta). Recusa XYZ com mais de um quadro, átomos sobrepostos ou com ligações demais, e saída ou
  origem que cairia em cima de uma entrada (mesmo com outra caixa ou link físico).
- **Comparador de execuções** (`polycalc estudo comparar-execucoes`): compara duas ou mais execuções do mesmo cálculo
  com a primeira, sub-cálculo por sub-cálculo (job e ciclo de otimização), no estado de convergência e nas energias em
  todas as casas impressas, com limites configuráveis (`--limite-energia`, padrão 0, e `--limite-ciclos-scf`). As
  entradas (`--entrada`) são comparadas depois de normalizar o fim de linha (CRLF × LF) e tirar a marca BOM. `envio
  checar` ganha `--passadas` com `--tempo-por-passada` ou `--saida-referencia` e avisa quando o limite de tempo do job
  não cobre as passadas.
- **Metadados de execução em cada cálculo**: máquina, sistema operacional, biblioteca numérica, processos simultâneos
  e threads por processo, lidos do cabeçalho da saída do programa e, no que ela não imprime, do registro do `run.sh`
  (que agora grava também `.polycalc_os`) ou dos parâmetros da etapa. Ficam no cálculo (`execution`, com a fonte de
  cada campo) e em colunas novas do `manifesto_calculos.csv` (`sistema_operacional`, `biblioteca_numerica`,
  `processos`, `threads_por_processo`). O parser do ORCA separa a energia final (`final_energy_Eh`, que num TD-DFT
  pode incluir a excitação da raiz seguida) da energia SCF do estado fundamental (`scf_ground_energy_Eh`), no DFT e
  no TD-DFT, com rótulos diferentes.
- **Troca de geometria com três guardas**: depois da reotimização a partir da geometria distorcida (xTB com
  `--ohess`), a geometria nova só substitui a anterior se as ligações forem as mesmas, se nenhuma torção entre anéis
  trocar de lado (syn ↔ anti) e se a energia final não passar a anterior por mais que a tolerância (parâmetro
  avançado `swap_energy_tol_kcal`, padrão neutro 0; o pacote de padrões local define o do laboratório). Se uma falhar,
  fica a geometria anterior, a nova vai para `troca_recusada/`, a etapa para e o diagnóstico "Troca de geometria
  recusada" diz qual falhou e oferece "Seguir com a geometria anterior mesmo assim", com motivo. Um reenvio sem a
  hessiana esquece o registro da troca antiga. Os scripts Python do run.sh rodam com `python3 -I` (sem pegar módulos
  da pasta da etapa) e a guarda grava em UTF-8 seja qual for o locale. O que roda na geometria anterior sai marcado como
  provisório no aviso do cálculo, nos metadados (`geometry_provisional`), no manifesto (`geometria_provisoria`) e na
  exportação (planilha de proveniência).
- **Diagnóstico da falha no meio da etapa**: quando a etapa sai com erro depois de gravar o resultado principal (um
  passo intermediário falhou, por exemplo o IP/EA verticais depois da otimização do xTB, ou o programa foi
  interrompido no meio de um resultado escrito aos poucos), o `run.sh` grava o aviso `polycalc_step_failed.log` com o
  código e a ordem das saídas (da mais recente). O diagnóstico, antes "Falha sem assinatura conhecida", agora diz que
  a etapa parou no meio, mostra a última linha útil da saída e lista as etapas puladas por dependerem dela. Sem
  correção automática; qualquer regra mais específica da etapa vale antes. Pacotes gerados antes desta versão
  continuam como antes.
- **`<nome>.sobre.json` ao lado do CSV e do XLSX** (R7, M7 opção a): cada exportação de dataset grava também as
  linhas da aba `sobre` (data, versão, configuração, avisos e, quando há colunas `_in_window`, a faixa do λmax) num
  JSON, para quem usa só o CSV. Em Dados → Datasets exportados, o link "Sobre (JSON)" aparece ao lado de
  "CSV · XLSX" (datasets antigos não têm o arquivo). O formato do CSV não muda.
- **Portão de frequências**: quando a etapa roda análise vibracional (xTB `--ohess`, DFT `Opt Freq`), a geometria só
  segue para as etapas seguintes se o número de modos imaginários além da tolerância não passar do aceito. Os dois
  limites são parâmetros da etapa (o pacote de padrões local define os do laboratório; sem ele, o critério do
  programa). Reprovada, a etapa falha com o motivo, as dependentes ficam puladas e o diagnóstico explica. Saída sem
  frequências não libera a geometria e não esconde a causa: memória, SCF ou SCC seguem com a correção automática
  (na fila remota, o `hess.out` do xTB volta com os logs de erro).
- **Caráter do modo imaginário**: cada modo imaginário vem com os átomos que mais se movem e um rótulo (rotação de
  metila, torção entre anéis ou outro), no portão, na falha e no `manifesto_calculos.csv`.
- **Liberação à mão de uma geometria reprovada no portão de frequências**: no diagnóstico, por oligômero e etapa
  (xTB ou DFT), só com motivo escrito e só para os mesmos modos imaginários. A etapa roda de novo reaproveitando o
  cálculo feito e o motivo segue no aviso do cálculo, nos metadados, no manifesto (`liberacao_manual_motivo`), na
  exportação (`geometry_release_reason`) e no histórico de reenvios. Sem liberação por configuração.
- **Modo apresentação** (`?apresentacao=1` no endereço; `?apresentacao=0` desliga; fica guardado no navegador):
  esconde da navegação o que é de operação (Avançado, Novo cálculo, Tarefas recentes, Calcular descritores) e as
  análises que pedem vários valores experimentais (Método × método, Cálculo × experimento, Custo × precisão).
  O topo mostra "Modo apresentação · Sair"; os atalhos para Novo cálculo somem ou levam a Importar resultados.
  É só visual: não é controle de acesso.
- **Séries ocultas por estudo**: `series_ocultas.json` na pasta de dados (`{"código do estudo": ["rótulo", ...]}`)
  tira rótulos dos gráficos sem apagar nenhuma execução; apagar a linha volta a mostrar. O filtro vale só nas rotas de
  exibição (a exportação e o estágio 7 continuam com tudo), e a aba Análise diz quantas e quais séries estão ocultas.
- **Outras grandezas** (sub-aba de Resultados, só aparece com dados): lê `grandezas_externas.csv` da pasta de dados,
  com estudo, polímero, N, método, grandeza, valor, unidade, arquivo de origem e SHA-256 — para valores calculados
  fora do PolyCalc (ΔSCF, tripletos, análise de transferência de carga). Linhas inválidas do estudo são recusadas e listadas.
- **Curvas experimentais nos espectros**: `curvas_experimentais.csv` (estudo, polímero, curva, λ, intensidade, origem,
  SHA-256) aparece tracejado e normalizado sobre o espectro calculado do mesmo polímero, com caixa para esconder e uma
  nota de que oligômeros curtos absorvem mais no UV que o polímero.
- `series_ocultas.json` aceita também `{"ocultar": [...], "renomear": {rótulo: nome}}` para dar a uma série um nome
  que diga de onde ela veio (só na tela; renomear para um rótulo que já existe é recusado e a aba avisa). Níveis de
  energia avisa quais protocolos xTB do N não têm HOMO/LUMO (ex.: sem IP/EA). "ocultar" usa o rótulo original.
- Nos três arquivos locais (`grandezas_externas.csv`, `curvas_experimentais.csv`, `series_ocultas.json`) o estudo é
  achado pelo identificador (uid); o código só vale quando nenhum outro estudo do banco usa o mesmo código. Com código
  repetido, as linhas marcadas com ele não aparecem em nenhum estudo e a aba avisa para usar o uid. CSV quebrado
  (campo grande demais, aspas) vira aviso em vez de erro; recusas de `curvas_experimentais.csv` aparecem em Espectros.
- Convergência com N: coluna **Faixa N → ∞**, entre a reta em 1/N com todos os pontos e a reta sem o menor N, com uma
  linha explicando que o valor extrapolado depende da forma.
- Sprint do primeiro uso (itens 1, 3 e 5 da rodada 1):
  - **Passo 2 "O que você quer descobrir?"**: duas caixas, "Espectro de absorção" (sTDA) e "Orbitais de fronteira"
    (xTB com IP/EA verticais), os tamanhos de cadeia com [mudar] e "Método rápido (aproximado), já escolhido". Atalhos
    e etapas ficam em "Opções para especialista". Sem rascunho, o primeiro uso abre com campo de força, xTB (com
    IP/EA) e sTDA para 1, 2 e 3 unidades: escolhas de fluxo, não de funcional ou base (padrões científicos continuam
    no `presets.json` local).
  - **Andamento em linguagem simples** na janela do pipeline ("P3HT: calculando N unidades (i de n)", uma linha por
    etapa e quanto costuma levar); a tabela técnica fica em "Detalhes técnicos (etapas)".
  - **Cartão de resposta** no topo de Análise: comprimento de onda da transição mais forte, HOMO, LUMO e gap com o
    que cada um quer dizer (no xTB, −IP e −EA, dito na tela), chips de tamanho de cadeia, o espectro, "Baixar figura
    (PNG)" e "Baixar tabela (CSV)". Sem resultados: "Ainda não há resultados: falta calcular." com "Calcular agora".
  - Envio ao computador de cálculo: com o job ainda não terminado, a janela aberta consulta a máquina a cada 30 s e
    diz isso ("↻ Atualizar andamento" no lugar de "consultar cluster"); para no primeiro erro que não é "fora do ar"
    (ex.: chave recusada, que repetida pode fazer a máquina bloquear o servidor) e depois de 3 "fora do ar" seguidos,
    dizendo o motivo. A consulta do andamento responde em português e sem usuário, host nem IP ("fora do ar",
    "recusou o acesso" ou "não consegui ler o andamento"; o texto do ssh vai só para o log local). Envio que falhou sem job: sem andamento em
    frases, sem "Ver resultados" e pontos "não enviado" na barra Execuções. O texto do perfil padrão diz que ele vale
    mesmo com os programas neste computador.
  - "Baixar figura (PNG)" funciona com a política de segurança da página (imagem por `data:`); CSV com texto que
    começa com `=`, `+`, `-` ou `@` ganha `'` na frente.
  - Visão geral do estudo: geometria inicial e descritores (feitos ao gerar o pacote) não contam mais como
    resultado; antes, um estudo só com o pacote dizia "Ver os resultados · 2 de 2 cálculos concluídos".
- Novo cálculo, sprint do primeiro uso (itens 4, 6 e 7 da rodada 1):
  - **Pacote de volta por .zip**: na janela do pacote, "Pacote pronto: falta calcular" com três passos (baixar, rodar
    o `run.sh` onde há os programas, trazer de volta escolhendo o .zip). A extração recusa caminho fora da pasta, link
    simbólico e arquivos grandes demais; qualquer falha (inclusive de disco) apaga a pasta de retorno e vira mensagem.
    O .zip que volta sem nada rodado é recusado ("Este .zip ainda não tem resultados…"), e o pacote trazido com
    etapas ainda por rodar continua "Pacote pronto: falta calcular", não "Concluído". O caminho de pasta continua em
    "Importar de uma pasta deste computador".
  - O botão de baixar e a lista de arquivos aparecem sozinhos quando o pacote fica pronto (antes, só reabrindo a janela);
    etapas do pacote que ainda não rodaram aparecem como "falta calcular", não "Na fila", também na barra Execuções
    (selo "Falta calcular", sem "Ver resultados").
  - O cálculo vai para um **estudo com o nome da molécula** (reaproveita só o do próprio pesquisador; se outra pessoa
    já tem um estudo com esse nome, cria "<nome> (<pesquisador>)"); o projeto
    "Pipeline" continua para a API sem nome. Estudo sem dono não mostra mais "criado por —".
  - Rascunho anterior: o Novo cálculo pergunta "Continuar o rascunho de …?" com "Começar do zero".
  - Passo 1 diz para que serve o PolyCalc (também na tela de entrada); desenho com altura máxima, sem índices de átomo
    quando as pontas vêm no SMILES (rótulos [*:n] na mesma escala de leitura), "✓ Encontramos as duas pontas de
    ligação" e "Continuar" sempre à vista.
- Novo cálculo, sprint do primeiro uso (itens 2 e 3 da rodada 1): **botão único "Calcular"**. O PolyCalc escolhe
  onde rodar o caminho padrão (xTB + sTDA): no perfil marcado como padrão, se houver (a marca vence os programas
  deste computador); senão neste computador, se os programas estão aqui; senão no primeiro perfil com xTB, xtb4stda e
  sTDA apontados; senão gera o pacote. Pacote, execução local e cluster ficam em "Outras formas de executar" (escolher
  ali, inclusive outro perfil, fica valendo até "voltar ao automático"). Sem programas e sem computador de cálculo,
  o passo 1 já avisa. Rota `GET /api/environment/where-to-run`; campo `default` no perfil (um só por vez).
- Computador de cálculo ocupado: etapa que sai com o código 75 (o programa esperou a vez e não rodou) deixa
  `polycalc_busy.log`; o diagnóstico mostra "Computador de cálculo ocupado" e o botão "Tentar de novo" reenvia sem
  mudar nada (o que terminou não roda de novo). Cada chamada de programa nos scripts das etapas repassa o 75,
  inclusive as que antes seguiam com `|| true`.
- Máquina sem resposta no envio (rede, VPN, máquina desligada): "Computador de cálculo fora do ar", sem host na
  mensagem, com a dica de escolher outro perfil; vale também para a conexão por senha. A janela do pipeline mostra
  as etapas como "não enviado", sem "consultar cluster", e diz como tentar de novo; a mensagem sai sem o nome da
  classe do erro.
- **Fontes de luz** (novo item do menu): carregue espectros de LEDs (CSV/TXT, nm e intensidade; cada coluna vira uma
  fonte) e compare as curvas lado a lado com o **AM1.5G de referência** (ASTM G173-03, irradiância global em plano
  inclinado a 37°, tabela pública do NREL embutida; a integral de 280 a 4000 nm confere ≈ 1000 W m⁻²), que se liga e
  desliga. A tabela traz uma coluna por fonte: pico, largura a meia altura, centroide, energia por faixa (azul, verde e
  vermelho, com janela e cortes ajustáveis) e, se quiser, a sobreposição com a absorção calculada de um polímero de um
  estudo. Escala "Pico = 1", "Área = 1" ou "Como no arquivo"; exportação das métricas em CSV. Tudo no navegador: os
  espectros não são enviados ao servidor.
- xTB: opção **Quadrupolo na geometria centrada** (`xtb.quad_centered`, desligada por padrão; GFN2-xTB e g-xTB via
  xtb). Depois da otimização, copia a geometria final com o centro de massa na origem e os eixos principais de inércia
  nos eixos (sinal fixo pelo terceiro momento de massa) e calcula dipolo e quadrupolo num ponto único em `quad/`
  (`quad.out`). O parser passa a usar esses valores e mede a origem na cópia centrada. Motivo: o xtb refere o
  quadrupolo à origem das coordenadas e a otimização desloca a molécula (até 0,67 Å no teste do P3HT), então as
  componentes não eram comparáveis entre moléculas. Desligada, o script da etapa não muda.
- **Biblioteca de manuais** dos programas do pipeline (ORCA 6.1, xtb e CREST/CENSO, g-xTB, std2/stda, xtb4stda,
  DFTB+, RDKit, Open Babel, Torque, OpenPBS, Slurm e Open MPI): `polycalc manuais baixar|importar|indexar|buscar|status`
  e cartão em **Ambiente**. Os manuais são baixados da fonte oficial para a pasta de dados (nunca vão no repositório) e
  indexados por seção ou página (SQLite FTS5). O diagnóstico de falhas mostra os trechos do manual que tratam do erro,
  pelo programa da etapa e pelo escalonador do perfil, e a consulta à IA recebe esses trechos com a fonte. Manual
  que você já tem: `polycalc manuais importar arquivo --programa nome`. PDF precisa do `pypdf` (`pip install
  polycalc[manuais]`).
- Perfil de cluster: **variáveis de ambiente** (uma por linha, `NOME=valor`, podendo citar `$HOME` e outras
  variáveis; sem espaços, aspas, `;` ou `$(`), exportadas no script de submissão.

### Alterado
- **Formato de `diedros_finais` no `manifesto_calculos.csv`** (pedido 2012, item 1a): antes, só o ângulo das junções
  na pré-otimização; agora, todas as torções entre anéis do esqueleto no formato `a-b-c-d:φ` (átomos na base 1, φ com
  sinal, separadas por `;`), depois de cada otimização. Quem lê manifestos antigos deve tratar os dois formatos.
  `padrao_conformacional` fica vazio quando nenhum diedro foi pedido.
- **`polycalc estudo importar-saidas` sai com código 3 quando há pendência**: etapa interrompida por sinal, etapa sem
  arquivo de resultado ou `run.sh` interrompido. Antes saía com 0 nesses casos. O texto ganha a linha `PENDENTE:` (com
  o que fazer) e o `--json` ganha `interrompidas`, `sem_resultado` e `pacote_interrompido` (texto ou `null`).
- **Portão do SCF com análise instável:** continua reprovando, e a falha agora diz quando o ORCA reiniciou o SCF e
  qual função de onda saiu (o autovalor, as energias e ⟨S²⟩ ficam no registro).
- **Empate de energia na troca de geometria**: a faixa passa a ser o maior entre `swap_energy_tol_kcal` e o critério
  de energia do otimizador lido na saída do xtb (`energy convergence`, teto 100 kcal/mol). Com tolerância 0, uma
  diferença dentro do critério do otimizador já conta como empate; a recusa diz qual faixa valeu.
- xTB (GFN2 e g-xTB): "Quadrupolo na geometria centrada" vem ligado por padrão. O xtb refere dipolo e quadrupolo à
  origem das coordenadas; com a cópia centrada, o cálculo padrão deixa de terminar em "Atenção" pelo centro de massa
  fora da origem. Energia, HOMO/LUMO, IP/EA e espectro não mudam; as componentes do quadrupolo passam ao referencial
  de inércia. Nova grandeza `quad_sp_energy_delta_Eh` e nota (sem rebaixar o estado) se o ponto único não bater com a
  otimização.
- **Estudo com 5 abas** (Visão geral, Estrutura, Cálculos, Resultados, Dados): Unidades e Oligômeros ficam em Estrutura;
  Cálculos e Acompanhamento em Cálculos; Análises vira Resultados e Datasets vira Dados. Os endereços das abas antigas
  continuam abrindo a aba nova. A visão geral mostra um único próximo passo (com botão grande), a trilha do estudo e as
  tarefas recentes.
- **Telas falam "computador de cálculo"**, não "cluster": Ambiente ("Perfis de acesso"), avisos, Diagnóstico e
  ajuda. O endereço de exemplo e os textos da linha de comando não mudam.
- `polycalc estudo exportar` grava sempre o `<nome>.sobre.json` ao lado do CSV ou do XLSX, como a exportação pela
  tela; com ele já na pasta, recusa sem `--sobrescrever`.
- Histórico de reenvios e aviso de reenvio dizem o que foi feito pelo título da regra (ou "geometria liberada à mão
  (…), motivo: …"), não pelo nome interno. No modo pacote, os botões dizem "Corrigir e gerar o pacote".

### Corrigido
- **H na ponta escrita entre colchetes** (pedido 2026-12-28_1818, item 1): numa unidade como
  `[*:1]CC[Si](C)(C)[*:2]`, o oligômero saía sem o hidrogênio da extremidade (radical), e com `n` aromático na ponta a
  montagem falhava. Agora a ponta recebe o H que falta no SMILES, na unidade cadastrada, na geometria 3D, no corte e na
  extensão. Quando a valência do átomo deixa dúvida (metal, vizinho faltando), a montagem para e diz qual átomo
  conferir. O centro quiral ligado à unidade vizinha também não inverte mais. A contagem de H das pontas sem colchete
  não muda. Oligômero salvo por versão antiga com a molécula errada não é reaproveitado: o aviso pede para cadastrar o
  material com outro nome.
- **`mesma-funcao-de-onda` sem "diferente" entre sistemas diferentes** (pareceres do #109): saída com outro número de
  orbitais por spin (outra base) ou átomos diferentes ou em outra ordem (outra molécula, quando as duas trazem a geometria)
  fica "sem decisão" e não serve de referência; sem nenhuma compatível, não há linha `REFERÊNCIA` na tela nem
  `referencia` verdadeira no CSV. O teste de estabilidade conta só com a análise impressa na saída, agora com teste
  (`STABPerform` só no eco da entrada não conta). As frases de SCF não convergido vêm de uma constante do `diagnose`
  (`ORCA_SCF_FAILED`), lidas sem diferenciar maiúsculas, e não do nome de uma regra. A evidência do diagnóstico quebra
  linhas só em `\n`, como a contagem que a localiza.
- **Partida do SCF em otimizações do ORCA 6** (parecer do #110): o ORCA 6 não imprime o título `SCF ITERATIONS`, e a
  partida de uma otimização vinha do chute de um ciclo seguinte (`MODEL POTENTIAL`, depois `orbitais lidos`). Agora
  o cabeçalho da tabela de iterações também marca o primeiro SCF, e vale o chute dele.
- **`casar-geometria`: tolerância efetiva em "precisão insuficiente"** (pareceres do #108): `tolerance_A` traz sempre
  a tolerância usada (o maior entre a pedida e o arredondamento da impressão), também quando a impressão é grosseira.
- **Selo "método efetivo ≠ pedido" sem falso positivo em avisos condicionais** (pedido 1654): avisos condicionais do ORCA (como parâmetros dados à mão ignorados ou frases com `if given`) só geram o selo e entram na proveniência do dataset quando a entrada ecoada traz de fato uma das palavras-chave citadas no aviso; sem ela, o aviso fica registrado como informativo em `method_warnings_info`, sem selo. `AutoTRAH` desligado continua fora como rotina de convergência (com teste de controle). Em corridas já importadas, a atualização do banco (`0008`) e a recontagem limpam selos falsos movendo o aviso para `method_warnings_info` sem apagá-lo. O eco curto da entrada guardado no cálculo DFT (`input_echo`) deixa de fora as linhas de átomos: numa entrada escrita à mão com bloco `%...` depois de uma geometria longa, a assinatura do protocolo passa a incluir esse bloco, e reimportar um cálculo assim, já importado antes, cria um registro novo em vez de substituir o antigo (o dataset avisa que há mais de um protocolo). Entradas geradas pelo PolyCalc (`* xyzfile`) não mudam.
- **Etapa morta por sinal não passa por concluída.** Etapa encerrada por sinal (código de saída 129 a 192: falta de
  memória, proteção contra superaquecimento, tempo esgotado, `kill`) fica `failed` com o marcador próprio
  `polycalc_aborted.log` (`POLYCALC_ABORTED`), nunca grava `completed` e roda de novo na retomada; nem um comando
  opcional do pacote a deixa seguir. A última linha do `run.sh` diz quantas etapas foram interrompidas em vez de "pacote
  concluído"; o `run.sh` interrompido por TERM, INT ou HUP grava `aborted` na raiz (nunca `completed`) e sai com o
  código do sinal. A importação marca essas etapas como pendência a refazer (aviso e `aborted` no resultado), o run
  local morto por sinal e o pacote `aborted` no cluster terminam com aviso e não como "concluído", e o diagnóstico tem a
  regra "Etapa interrompida por sinal" (reenvio sem mudança).
- **Saída irrestrita do ORCA lida só pelo spin α**: a leitura parava em `SPIN DOWN ORBITALS`, e o HOMO, o LUMO e o
  gap do spin α saíam como se fossem da molécula toda (no parser e no portão do SCF). Agora os dois conjuntos são
  lidos; sem o β (saída cortada), os globais ficam vazios com erro e o portão reprova. Gap não finito também reprova.
- Comparador: contador de job ou de ciclo de otimização com mais de 9 algarismos não vira marca, e a frase de
  convergência com contador de ciclos de mais de 9 algarismos não é lida (estado "sem registro"), em vez de derrubar o
  comando (Custos O19). `comparar-execucoes` só lê arquivos: não cria a pasta `--home` nem o banco.
- Tempo do xtb na importação: o teto de 9 algarismos vale também nas horas e nos minutos (teste novo).
- Comparador: lê o número de ciclos do SCC do g-xTB (tabela `cycle  total energy  energy error  density error`); o
  estado de convergência desse SCC fica "sem registro" (a tela só o mostra quando o outro lado tem estado). Ciclos
  lidos numa saída e não na outra entram na nota ("14 × não lido") e o resultado fica `dentro dos limites`, não
  `iguais`.
- Rótulo de `scf_ground_energy_Eh`: a energia SCF fica sem todas as correções somadas depois do SCF (dispersão, gCP e,
  em alguns métodos 3c, como HF-3c e B97-3c, SRB), não só sem dispersão e gCP.
- `xtb.swap_energy_tol_kcal` aceita passo de 0,0001 kcal/mol.
- Portão do xTB e do SCF: gradiente final (norma, nunca negativa), tentativas (`.polycalc_attempts`) e ciclos com
  número malformado, gigante ou com algarismos de outros alfabetos ficam "não lidos", em vez de derrubar o portão; a
  carga e a multiplicidade nesse caso reprovam o SCF ("não lida no output"). A leitura usa sempre a última linha e
  nunca cai para uma anterior (Custos O17).
- Falha no meio de uma etapa para a etapa: o `run_stage` chamava a etapa à esquerda de `||`, onde o bash ignora o
  `set -e`, e o estado final dependia só do último comando (ex.: o `--vipea` do xTB falhava e a etapa ficava
  concluída). Agora a etapa roda com `set -e` de verdade; o que pode falhar e seguir está explícito e comentado na
  linha (`|| true` ou a passagem só do código 75). Efeito: etapa que antes terminava "concluída" apesar de um
  passo intermediário com erro (IP/EA do xTB, `xtb4stda`, conversão da geometria do DFTB+, otimização do g-xTB,
  espectro que faltou no sTDA, reotimização depois da 2ª hessiana do xTB) agora aparece como falha, com o diagnóstico
  de sempre. A reotimização que falhava deixava seguir a geometria que a 1ª hessiana tinha reprovado.
- Aviso de fim: a geometria inicial do campo de força não conta como cálculo; com etapa ainda por rodar no pacote, o
  título diz "parte dos resultados voltou, falta calcular" (ou "nenhum resultado voltou, falta calcular", quando nada
  voltou) em vez de "cálculos terminaram".
- Pacote trazido de volta num .zip sem pasta por cima: o pacote novo do "Tentar de novo" sai com o nome do pacote,
  não "conteudo".
- Sobras de patch (`.orig`, `.rej`): fora do git, fora do pacote instalável e barradas pela auditoria de publicação.
- **Modo pacote: diagnóstico, "Tentar de novo" e liberação leem a pasta que voltou.** Antes liam só a pasta original
  do pacote, e um pacote trazido de volta em .zip ou de outra pasta ficava sem diagnóstico. A última pasta importada
  fica guardada (coluna nova `pipeline_runs.returned_dir`, que aceita nulo; banco antigo segue com a pasta original);
  ela só vale se ainda existe, é pasta e não tem link que leve para fora dela; senão, vale a original e a tela avisa.
  O aviso de etapa sem resultado volta a citar o Diagnóstico quando ele tem o que mostrar.
- Itens leves da rodada R7 (L1–L9):
  - o resumo do passo 3 mostra o SMILES com as pontas e os tamanhos ("1, 2 e 3 unidades"), sem
    "(RDKit, Mordred) (RDKit / Mordred)", e a caixa de lote não repete a variante; no lote, a linha "Estrutura" diz a
    variante e os tamanhos;
  - no envio ao computador de cálculo, "Ver resultados" e "Baixar pacote" esperam o cálculo terminar, e
    "Atualizar andamento" some depois de concluído (também com avisos); com a janela aberta, os links aparecem quando
    o envio termina;
  - o modo de envio se chama "Enviar ao computador de cálculo"; perfil sem fila aparece só pelo nome (sem "(none)") e
    como "sem fila" em Ambiente; a janela diz "nº 123 no computador de cálculo", não "job 123"; o erro do passo 3, a
    escolha dos arquivos a trazer e o perfil também dizem "computador de cálculo", e a ajuda cita o botão real
    "Atualizar andamento";
  - nomes de pasta tiram o acento em vez de trocá-lo por "_" ("Polímero 1" → `Polimero_1`; envios já
    feitos não mudam, e uma geometria salva com o nome antigo não continua a série: a nova começa em `_v1`);
    "1 oligômero" e "1 dataset" no singular;
  - o eixo y do espectro diz "força do oscilador (f)";
  - com o LUMO do xTB acima de zero, a tabela por tamanho traz a mesma ressalva do gráfico de níveis (EA negativa);
  - SMILES com erro de sintaxe (por exemplo, o nome do polímero no campo) explica o que é SMILES, com um exemplo;
  - a aba Cálculos começa pelo que está acontecendo (Tarefas), seguida de importar, Execuções e o catálogo; o
    exemplo de pasta não é uma pasta pessoal.
- **Etapa sem arquivo de resultado não conta como concluída** (fila local e remota, Slurm/PBS). O `run.sh` só grava
  "completed" quando o resultado da etapa existe (`xtbopt.xyz`, `stda_spectrum.dat`, `detailed.out`, `dft.out` com
  término normal, `tddft.out` com o espectro, `xtb.trj`, `xtbscan.log` ou `.not_applicable`); código 0 sem ele vira
  falha com o aviso `POLYCALC_NO_RESULT`. Na retomada, etapa marcada como concluída mas sem o resultado roda de novo.
  Quando o job termina com etapas ainda "pending" ou "running", a importação as marca como falha sem resultado (antes
  o pipeline saía como concluído, com zero resultados). Etapa sem resultado, marcada pelo `run.sh` ou na importação
  (também do .zip), não entra como resultado importado: o aviso diz quais etapas ficaram sem o arquivo, o diagnóstico
  mostra "Etapa terminou sem resultado" e o botão "Tentar de novo" roda só essas etapas, sem mudar parâmetros. Se nada
  além da geometria inicial voltou, o pipeline fica "Falhou". Os avisos de ocupado e sem resultado da tentativa
  anterior são apagados antes de a etapa rodar de novo. A frase das etapas sem resultado vale só para a última
  importação (sai quando a etapa dá certo) e, com o pacote ainda por terminar, manda rodar o `run.sh` outra vez e
  trazer a pasta ou o .zip de volta. No `run.ps1` (Windows), a varredura torsional, que só roda no
  `run.sh`, fica marcada como não aplicável.
- Depois de enviar (R7, M4): o passo 3 segue o estado real do que foi pedido, relido a cada 3 s enquanto ele pode
  mudar (a cada 30 s depois de "Enviado", até terminar ou falhar): "Enviando…", "✓ Enviado ao computador de cálculo"
  (com o job), "Calculando" (neste computador), "Gerando…", "✓ Pacote gerado", "Não confirmado" ou "Concluído", com o
  botão para abrir o envio (ou o pacote), que recebe o foco antes de a janela do envio abrir. "Calcular" fica parado
  enquanto a molécula, as opções, a variante e o destino forem os mesmos; volta quando o envio não começou ou falhou
  (e trava de novo se ele for reenviado pela janela); o passo 3 diz o que houve e leva ao motivo. Sem mudança, a nota
  não é refeita (o foco e o leitor de tela ficam quietos) e nada é conferido de novo; mudar o pedido para a releitura,
  e voltar a ele a retoma. Dois cliques com o pedido a caminho mandam um só. Leitura que falha diz "não consegui ler
  o andamento", nunca o erro cru. No lote, o passo 3 diz quantos foram pedidos e quem ficou de fora (nenhum aceito:
  "Nenhum pedido foi feito", com o motivo; um só, no singular). Antes, "✓ Pronto para executar" e "Calcular" ativo
  convidavam a mandar o mesmo cálculo de novo.
- Um estado só do envio (R7, M1–M3): o envio no computador de cálculo tem o mesmo rótulo na janela, na lista
  Execuções, nas tarefas e nas abas do estudo: "No computador de cálculo" (sem fila), "Na fila do computador de
  cálculo" (com fila), "Calculando no computador de cálculo" e "Trazendo resultados" (antes, "Na fila" sem fila e
  até na coleta); etapa que ainda não rodou é "aguardando". A tarefa que prepara o pacote vira "Preparação do envio"
  e diz em que pé está o cálculo, também quando não está mais lá ("não confirmado, pode estar rodando", "não
  começou", "falhou", "concluído", "concluído com ressalva"; antes, só "Concluído"). Cálculos, Acompanhamento e Dados
  mostram o cálculo no computador de cálculo, com o botão para abrir o envio e como conferir se já terminou; Dados diz
  que ele está calculando, em vez de mandar rodar de novo; quando ele termina com a aba aberta, diz "Cálculo concluído:
  recarregue a página para ver." (ou "O cálculo falhou."), e com o envio sem confirmação, "Envio não confirmado, pode
  estar rodando.", sempre com "Abrir o envio". O cartão e as células do envio se releem a cada 30 s (só a leitura
  mais nova vale; com a aba do navegador escondida, não leem), sem redesenhar a aba nem perder o foco, e somem quando
  ele termina; a Visão geral se redesenha quando o rótulo de qualquer envio do estudo muda, e a frase do próximo
  passo começa pelo mesmo rótulo; Resultados com gráficos não volta ao começo. Acompanhamento diz "Aguardando" em vez
  de "Na fila".
- Resultado que chega sozinho (R7, G1): num computador de cálculo sem fila, o PolyCalc segue o envio com a janela
  fechada. O vigia consulta a máquina com intervalo que cresce com a idade do envio (um décimo dela, de 1 a 15 min),
  baixa e importa quando termina. As travas são as da janela: para no primeiro erro que não seja "fora do ar" e
  depois de 3 "fora do ar" seguidos, com um aviso só, e volta quando o andamento é atualizado com sucesso ou ao
  reabrir o PolyCalc. Visão geral e Resultados se releem a cada 30 s (a lista deste computador, não a máquina) e se
  redesenham quando o envio termina ou quando a frase muda (o vigia parou). Uma consulta por envio de cada vez (janela
  e vigia juntos não baixam duas vezes). Com fila, o fim vem pelo e-mail do escalonador ou pela consulta automática de
  Ambiente, se estiverem ligados, além da consulta ao abrir o PolyCalc; a consulta automática passa
  a valer só para perfis com fila (sem fila, quem consulta é o seguimento, com as travas dele). Parado depois de um
  erro, ou sem vigia, a tela não promete seguir sozinho e manda clicar em Atualizar andamento; com o perfil apagado,
  diz que nada confere e pede para recriá-lo (antes dizia "na fila", e Atualizar andamento dava "Erro 500"); com os
  resultados ainda por trazer, pede Atualizar andamento se a frase não mudar. Com o vigia já consultando, o botão diz
  "Já estou conferindo". Cada consulta fecha a conexão que abriu (antes, a conexão por senha ficava aberta até sair do
  app).
- Pontas da unidade (R7, G2): no passo 1, o PolyCalc sugere as pontas, com o botão "Usar as pontas sugeridas", e
  mostra a prévia com 2 unidades ligadas. A sugestão fica na parte conjugada (anel aromático ou ligação dupla ou
  tripla; carbonila não conta): primeiro as posições 2 e 5 de um anel aromático de 5 membros com heteroátomo, depois o
  par mais afastado, e a simetria desempata (fluoreno e carbazol: 2 e 7, em qualquer ordem do SMILES). Unidade com
  mais de um anel ou grupo conjugado ligado (anel lateral, vinila, NH, OH ou SH ligado ao anel) não recebe sugestão, e
  a tela diz por quê. Ponta fora de anel e de ligação múltipla (cadeia lateral) traz um aviso também nessas unidades
  (sem sugestão, o aviso diz como trocar); ponta pior que o melhor par do mesmo anel (posições vizinhas) traz um aviso
  sem números, com a sugestão em um clique; N ou S que liga unidades não é chamado de lateral. Com aviso, ou com a
  prévia ou a unidade que falhou, o passo 1 não diz "✓ Pronto" nem fica concluído, e o passo 3 manda conferir as
  pontas (com a prévia que falhou, também "Tentar de novo" no passo 1; com a prévia que falhou ou a unidade que não
  se monta, o Calcular fica desligado). Não bloqueia: há unidades em que a escolha é
  mesmo essa. A prévia só vale para o último SMILES digitado; erro ou campo vazio limpam a prévia antiga, e o desenho
  anterior não aceita clique enquanto a nova prévia não chega.
- Telas (R7): o visor "Arquivos do pacote" esconde caminhos, usuário e endereço nas saídas dos programas (só na
  tela; o arquivo não muda); as pontas da unidade também se escolhem pelo teclado (Tab, Enter ou espaço), com dica de
  onde ficam e aviso quando uma delas está num CH₃ de unidade com anel; "1 unidade" no singular; a janela e o resumo
  dizem que o andamento remoto só é conferido com o envio aberto.
- λmax nas tabelas (R7, M7): a aba Espectros e a montagem de dados dizem que o λmax do resumo (também no CSV baixado
  dele) usa todos os estados e que as colunas terminadas em `_in_window`, das tabelas montadas em Dados, usam só
  250–1200 nm, e que nos tamanhos pequenos os dois podem diferir. Em Dados, a nota só aparece quando o estudo tem
  espectro. No XLSX, o dicionário de colunas ganha a descrição de cada uma (todas as `_in_window` com a faixa) e a
  aba "sobre" ganha a linha `lambda_max`. Na lista de datasets exportados, um dataset cujo XLSX levou a faixa
  (exportado a partir desta versão) traz, ao lado de "CSV · XLSX", o aviso "A faixa de comprimento de onda e a descrição das colunas estão no XLSX (abas colunas e sobre)." Nenhuma definição nem nome de coluna mudou.
- Fórmula em planilha (segurança): texto vindo de fora que começa com `=`, `+`, `-`, `@`, tabulação ou retorno
  (nome de polímero ou de fonte de luz, máquina, sistema, motivo, comando) não abre mais como fórmula. No CSV do
  dataset, no `manifesto_calculos.csv`, no relatório do estágio 0, nas tabelas do estágio 7 e nos CSV baixados da aba
  Análises e de Fontes de luz, a célula ganha o prefixo `'`; no XLSX do dataset ela fica como texto, com o valor
  exato. Esse `'` é só a proteção: o valor é o que vem depois dele. Números, também negativos, não mudam, e o
  cabeçalho também é protegido. A 1ª linha do relatório do estágio 0 traz só o nome do arquivo, não a pasta. As
  tabelas de máquina com SHA-256 (`estudo tabelas`) ficam como estão, com aviso em `docs/TABELAS.md`.
- Ambiente sem dados da conta à vista (R7, M5, privacidade): os perfis de computador de cálculo mostram só o nome,
  o tipo de acesso e se a pasta está definida; endereço, usuário, pasta remota e o e-mail lido aparecem com
  "mostrar endereço e pastas", e cada visita à tela começa oculta de novo. Com a caixa de e-mail ligada, o formulário
  preenchido fica fechado em "Ver, alterar ou desligar". Caminhos de programas com pasta (pessoal ou não, também
  `D:\` e `~/`) aparecem só pelo nome do arquivo (e o campo vazio, com esse nome na dica; também o que foi digitado e não
  salvo) até pedir, e o e-mail e o servidor da caixa ligada não ficam nem no código da página; servidor ou usuário
  novo, digitado e não salvo, também sai do campo ao ocultar, e o campo em branco diz "em branco = manter o atual". O "testar" diz só "Conexão OK com <perfil> (fila no perfil: …)" ou a falha sem usuário e
  endereço (o servidor tira os dois da mensagem; o original fica no log). O botão troca só esses trechos, sem
  redesenhar a tela nem perder o que foi digitado.
- Envio sem confirmação (R6, L-3 a L-6 e L-11):
  - "Atualizar andamento" também numa execução marcada "Falhou" no envio, junto do aviso. O PolyCalc confere na máquina:
    se o pacote está lá e começou, a execução volta a ser acompanhada e os resultados vêm sem enviar de novo; se não
    está, ou ainda não começou, ela continua "Falhou" e a mensagem diz o que a máquina respondeu.
  - Vale para execuções gravadas por versões anteriores: a pasta remota é a do perfil mais a do pacote, e o erro cru
    do ssh (`TimeoutExpired`) vira uma frase, com o original recolhido.
  - Visão geral e Resultados mostram o estado do último envio (e abrem a execução) em vez de "falta calcular".
  - A falha antes de o cálculo começar vira aviso, sem a pasta remota, o usuário e o host.
  - A resposta da máquina fica gravada na execução. Pacote ausente, recusa da fila ou parada sem fila viram "não
    começou", com o caminho para calcular de novo. Conexão que cai (ssh 255) na conferência ou no próprio início vira
    "não confirmado". Com fila, a execução recuperada só volta a ser acompanhada com o número do job.
- Telas: caminho entre parênteses em qualquer pasta (/lustre, /gpfs…) também é encurtado; a dica de cada faixa em
  Transições mostra a mesma porcentagem do rótulo.
- Coleta padrão do computador de cálculo (R6): passa a trazer `quad.out`, `quad/input.xyz` e `xtb.err`. Sem eles, o
  quadrupolo na geometria centrada não valia em execução remota e o cálculo padrão voltava com o aviso de origem. O
  padrão com pasta (`quad/input.xyz`) casa o fim do caminho, então os outros `input.xyz` continuam lá. O texto do aviso
  cobre resultados baixados por versão anterior.
- Envio sem fila (R6): o comando que inicia o run.sh segurava o canal do ssh e estourava o tempo, e o cálculo ficava
  "Falhou" com o pacote já rodando. Agora o run.sh sai com entrada, saída e erro redirecionados, dentro de `sh -c`; se
  o início não responder a tempo, o PolyCalc confere se o pacote começou antes de declarar falha (com fila, avisa que o
  job pode ter sido aceito). A pasta remota fica gravada assim que o pacote é enviado. Quando a conferência também não
  responde (ou o ssh cai), a mensagem diz que não deu para confirmar o início (o cálculo pode estar rodando). A janela
  só diz "não foi enviado" quando o pacote não chegou a ser copiado e só mostra "não confirmado" nesse início sem
  resposta; uma recusa da fila é falha comum. IP no fim da frase também some.
- Privacidade (R6): mensagens das tarefas (Visão geral, Cálculos, varredura) e notas do plano passam pelo mesmo filtro
  das outras telas; IP solto também some.
- Resumo dos resultados (R6, E-1, E-4, E-6, E-8, E-16):
  - no xTB, os cartões se chamam "−IP (HOMO)" e "−EA (LUMO)";
  - a tabela por tamanho ganha as colunas HOMO e LUMO;
  - o gap óptico diz o corte ("1º estado com f ≥ 0,01");
  - a frase do gap fundamental foi corrigida;
  - uma linha nova diz o que foi calculado: fórmula e tamanho, cadeias laterais (se houver), pontas, fase (dos níveis e
    do espectro, dizendo de qual etapa é quando diferem) e métodos.
- λmax com uma definição só (R6, E-2): o resumo diz que é a transição mais forte entre todos os estados calculados,
  sem limite de faixa. Na ficha do sTDA e do TD-DFT, as linhas "na janela" escrevem a faixa (250–1200 nm, a dos
  descritores) e a do λ traz o λmax desta execução pela mesma regra do resumo, dizendo se ele cai fora da janela. Com N = 1 a ficha dizia só
  "ausente". Nenhuma definição mudou: só o que a tela escreve.
- Privacidade nas telas (R5): a ficha da execução (pasta, arquivos, parâmetros, metadados, avisos), a janela do cálculo,
  o acompanhamento, o diagnóstico, o log e o campo do pacote não mostram /Users/<nome>, /home/<usuário> nem
  C:\\Users\\<nome>: o caminho aparece da pasta do pacote (PIPE-…) em diante, ou só o nome do arquivo; usuário@host
  vira texto neutro; SMILES ficam intactos. O seletor de perfil e o desbloqueio mostram só o nome do perfil. O aviso do vigia sai sem a pasta remota, o usuário
  e o host (o original fica no log local).
- Sprint leigo R5: a ficha da execução xTB diz que HOMO_eV, LUMO_eV e hl_gap_eV são níveis de orbital e não os
  valores do resumo (−IP, −EA, IP − EA); Transições mostra cada par como peso × 100 e o não listado na saída (antes os pares listados
  eram reescalados para somar 100%), e a tabela vira "Maiores contribuições"; o gap óptico diz quando coincide com o pico.
- Privacidade: os avisos "cálculos terminaram" e "o cálculo falhou" (tela, central de avisos e e-mail do vigia) não
  trazem mais o caminho remoto com o usuário do cluster; dizem só o perfil do computador de cálculo e a pasta do pacote.
  Se a coleta parcial também falhar, o aviso diz só que os resultados parciais não vieram (o erro cru fica no log local).
- Cartão de resultados: o gap óptico é a energia da 1ª excitação permitida (não a do pico λmax, que pode ser uma
  transição mais alta). Convergência com N em λmax usa a transição mais forte entre todos os estados, como o cartão
  (antes um tamanho com o pico abaixo de 250 nm sumia). Novo cálculo depois de enviar começa vazio.
- Novo cálculo: o Nome vem preenchido com o primeiro "Polímero N" livre (editável) e nunca trava o Calcular; antes,
  com o Nome vazio, o passo 1 dizia "Pronto" e o passo 3 travava. Janela do cálculo aberta antes de o job existir:
  o botão "Atualizar andamento" aparece junto com a frase que manda clicar nele. Cartão de resultados com casas
  fixas ("-8,00 eV", não "-8 eV").
- Andamento de um job remoto: perfil bloqueado (sem senha nesta sessão), falta do `paramiko` e chave do servidor
  mudada ou ainda desconhecida têm cada um a sua frase, sem usuário nem host, em vez de "tente de novo em alguns
  minutos", e lembram que o cálculo continua lá. Chave desconhecida: pede para conferir a impressão digital com a
  administração da máquina antes de responder "yes". O vigia grava o mesmo aviso quando nem a conexão abre.
- Figura PNG no tema escuro: o fundo segue o do cartão (antes, branco com rótulos claros quase invisíveis). O aviso
  de "Atualizar andamento" diz "Andamento atualizado." em vez de "Cluster: <status em inglês>".
- DFT e TD-DFT: o solvente implícito (`CPCM(...)`, `CPCMC(...)`, `SMD(...)`, `CPCM` sem nome e o SMD escrito pelo
  pipeline como `CPCM(x)` + bloco `%cpcm smd true`) entra no rótulo do protocolo; antes, o cálculo em solvente e o em
  gás do mesmo oligômero tinham o mesmo rótulo e um escondia o outro nos gráficos.
- xTB: a grandeza "gap" vem de IP − EA verticais; o rótulo passa a dizer isso ("Gap (DFT: HOMO–LUMO; xTB: IP−EA)", e
  "Gap fundamental (IP−EA)" no eixo da convergência de séries xTB), e a nota dos níveis explica que LUMO acima de zero
  é EA negativa (ânion não ligado naquele nível).
- Envio sem fila (nohup): as variáveis do perfil (`env_exports`, ex.: `POLYCALC_OMP_STACKSIZE`) não iam para a linha
  de execução; só os caminhos dos programas iam.
- xTB com `--gxtb`: a flag deixava de constar na assinatura do protocolo (era lida como nome do
  executável), e o cálculo g-xTB aparecia nos gráficos como "xTB GFN2", tomando o lugar da série GFN2 do mesmo
  oligômero. Agora a assinatura guarda a flag e o rótulo é "g-xTB". Saídas já importadas mantêm a assinatura
  antiga, e a reimportação só substitui uma corrida de assinatura igual: reimporte a saída g-xTB e depois a
  GFN2 do mesmo oligômero. O g-xTB chamado por `--driver` ainda não é reconhecido.
- Checagens de série e de geometria: o salto de energia por unidade e a variação de ligação intra-anel entre
  vizinhos são calculados a partir dos valores completos, e não dos já arredondados (diferença só nas últimas
  casas). O comprimento das ligações no relatório de geometria passa a vir completo.
- xTB e varredura torsional: comprimento máximo da cadeia, diedro, energias relativas, barreira e syn − anti são
  gravados com o valor completo (antes, 2 ou 3 casas). Reimportar pode mudar esses números nas últimas casas e, num
  mínimo colado em 90°, a escolha entre syn e anti, que agora é feita antes de qualquer arredondamento.
- TD-DFT (ORCA): quando a saída tem mais de uma tabela de absorção (por exemplo, uma por passo de otimização), vale
  agora a última, a do resultado final, e a tabela seguinte (spin-órbita, CD) não entra mais nela. **Reimportar** uma
  saída assim pode mudar os estados e o espectro; saídas com uma tabela só dão o mesmo resultado de antes.
- Análises (UX v2, lote 1B): o espectro é desenhado numa janela **só de exibição** ajustada aos estados com f ≥ 0,01
  (margem de 2 × FWHM); antes a janela fixa de 250–1200 nm cortava os oligômeros pequenos. A janela científica, os
  descritores (`summarize_states`), os presets e o CSV não mudam. A aba abre no N mais completo dito pelo servidor,
  mostra quantos polímeros terminaram e quem ainda roda, e diz por que cada polímero falta no diagrama de níveis.
  A coleta das análises ignora módulos sem gráfico (ff, RDKit, Mordred, scan) e ficou ~8× mais rápida.
- Pipeline (UX v2, lote 2): a janela e a lista de execuções ganham **Ver resultados**, que abre os gráficos do
  projeto; a tabela de etapas mostra `md` e `scan`; a janela se atualiza no lugar (sem perder rolagem, arquivo aberto
  ou texto digitado) e a lista não acumula laços de atualização ao trocar de tela. A trilha diz "Histórico", como o menu.
- xTB: a mensagem "GEOMETRY OPTIMIZATION CONVERGED AFTER N CYCLES" (além de "ITERATIONS") conta como convergida; antes
  esses cálculos ficavam sem status de convergência nem número de ciclos.
- O retorno "resumo" traz a geometria de entrada de cada etapa (`geom.xyz`), para o portão D conferir a
  conectividade da otimização DFT, e os orbitais naturais de transição (`*.nto`).
- sTDA e sTD-DFT-xTB (`-rpa`) do mesmo oligômero tinham a mesma assinatura de protocolo: com o método "os dois", o
  segundo importado marcava o primeiro como substituído. Agora são protocolos distintos ("sTDA" e "sTD-DFT-xTB").
- ORCA no disco local do nó: com `POLYCALC_SCRATCH` nas variáveis do perfil (ex.: `POLYCALC_SCRATCH=/tmp`), cada
  etapa ORCA roda numa pasta temporária do nó e só as saídas leves (`.out`, `.xyz`, `.gbw`, `.hess`, NTO, espectro)
  voltam. No /home em rede, um B97-3c de 12 átomos com 16 processos levava ~30 s por iteração de SCF.
- `module load` no script de submissão: o job roda em bash simples, sem a função `module`; agora o `/etc/profile` é
  carregado antes quando o perfil tem módulos.
- Tempo de execução lido das saídas (wall-time do xtb, TOTAL RUN TIME do ORCA), usado pelos portões, por `envio
  checar --saida-referencia`, pela importação de cálculos e pelo benchmark de tempos: uma saída com milhares de
  quebras de linha seguidas não trava mais a leitura (a busca era quadrática), e número malformado ou com centenas de
  dígitos conta como "sem tempo", em vez de erro ou duração infinita.

## [1.1.0] — 2026-11-30

Rodada de produção: validação antes de calcular, xTB que só termina convergido, portões de validação gravados por
cálculo, manifesto e pós-processamento. Guia em [`docs/PRODUCAO.md`](docs/PRODUCAO.md).

### Adicionado
- `polycalc validar-smiles` (estágio 0): pontas, carga, radicais, tipo de anel e posição de cada ponta (orto/meta e
  2,3 marcados para revisão), unidade truncada contra a regra e SHA-256 do CSV.
- Construção por unidades com **diedro entre unidades explícito** (anti 165°, syn 15° ou tabela de ligações), mesmo
  confôrmero da unidade em toda a série, UFF como reserva do MMFF94s e conferência de quadrante (portão B);
  conectividade do XYZ contra o SMILES e paridade de elétrons (portão A).
- Etapa **Varredura torsional do dímero** (`$constrain`/`$scan` do xtb) com perfil, mínimo e partida preferida.
- xTB: **reinício até convergir** (tentativas configuráveis), GFN-FF antes para N grande, `--ohess tight` com
  reotimização a partir de `xtbhess.xyz`, IP/EA também em ALPB; **portão C** com gradiente final, ciclos,
  tentativas e tempo de parede.
- ORCA: `Opt Freq` para N pequeno, `%geom MaxIter`, base auxiliar, `STABPerform`, NTO, base e raízes da cadeia maior
  a partir de um N, modos sTDA/sTDDFT do ORCA; **portões D, E e F** (convergência, imaginárias, carga e
  multiplicidade lidas, SCF estável, gap de Kohn–Sham positivo e diferente de 0,1 Eh, raiz mais alta acima de 3,4 eV).
- sTDA: método `os dois` (sTDA e sTD-DFT sobre a mesma função de onda), importados como dois cálculos.
- `manifesto_calculos.csv` por pacote (uma linha por cálculo) e `polycalc estagio7`: espectro alargado em energia,
  descritores da banda, J por fonte de luz, extrapolação em 1/n e saturante, calibração com leave-one-out e
  bootstrap.
- Opção **g-xTB (xtb --gxtb)**: g-xTB do próprio xtb 6.7.1+ (tblite), sem driver.

### Corrigido
- Comandos do escalonador (`qsub`, `qstat`, `sbatch`, `squeue`) carregam o `/etc/profile`: em clusters que só põem o
  Torque no PATH com login, o envio falhava com `qsub: command not found`.
- `OMP_STACKSIZE` cabe na memória pedida ao PBS: 8 threads × 4 GB num job de 16 GB abortava o xtb (`OMP: Error #34`).
- Tabela de orbitais por spin (g-xTB): alpha e beta iguais somam a ocupação; antes acusava birradical falso.
- Horários do banco (UTC sem fuso) apareciam como hora local na tela.
- Reenvio (correção automática) regrava os inputs do ORCA com o N de cada oligômero.
- O retorno do cluster (nível "resumo" e "importantes") traz os arquivos da rodada de produção: marcadores
  `.polycalc_*` (tentativas, hessiana, máquina, tempo), `.not_applicable`, `NOT_CONVERGED`, `props_alpb_*.out`,
  `xtbscan.log`, `dihedral.json`, `tda_*.dat` e `stda_*.out`. Sem eles, o portão C não rodava na importação e a
  varredura aparecia como "não encontrada".
- A varredura grava no perfil a energia relativa de cada ponto.

### Limitações
- A etapa de varredura e os laços novos do xTB só existem no `run.sh` (bash); o script do Windows não os tem.
- Falha de portão exclui o cálculo das análises, mas não reenvia sozinha: o reenvio continua pela tela.

## [1.0.1] — 2026-11-30

Primeira versão pública. O histórico de desenvolvimento anterior não faz parte deste repositório.

### Adicionado
- Atualização do PolyCalc instalado (macOS e Linux) por **tags assinadas**: o instalador traz só a camada runtime;
  `polycalc setup https://…` busca a versão mais nova cuja tag anotada está assinada pela chave confiável
  (`~/PolyCalc/trust/allowed_signers`). Tela **Ambiente → Atualizações** com Verificar, Atualizar e Voltar; o
  supervisor faz backup do banco, troca a versão e reverte se o PolyCalc não responder saudável. Tag sem assinatura,
  movida, renomeada ou fora de ordem é recusada. Guia em `docs/ATUALIZACAO-LAB.md`.
- Pacote de padrões fora do repositório (`polycalc presets install`, `POLYCALC_PRESETS_FILE`): o código traz só
  padrões neutros.
- `exemplos/polimeros_teste.csv`: P3HT, PTQ10, PM6 e D18 (só nomes e SMILES).
- Auditoria de conteúdo (`installer/audit_release.py`): `--tree` audita a árvore inteira antes de publicar e aceita
  regras privadas fora do git (`--private-rules`); sem elas, `--tree`, `--pre-push` e `--install-hook` falham fechados.

### Mudado
- Instalador: mesmo layout (`~/PolyCalc`) no macOS e no Linux, só `.sh`; o lançador abre o navegador com `open` no
  macOS e `xdg-open` no Linux.
- `polycalc setup` aceita URL HTTPS (repositório público, nenhuma chave no computador) ou SSH; recusa `http://`,
  `git://` e transportes externos.
- Testes de parsers usam trechos sintéticos; os que precisam de saídas reais de cálculo são pulados.
- Identificador do gerador de oligômeros gravado na proveniência: `polycalc.chem.oligomer.generate_oligomer`, versão 1.0
  (mesma função; oligômeros já gravados mantêm o identificador antigo).

## [1.0.0] — 2026-11-29

Versão interna, não publicada: pipeline do SMILES ao dataset (oligômeros, descritores RDKit/Mordred, geometria,
xTB, DFTB+, sTDA, DFT e TD-DFT com ORCA, dinâmica molecular), execução em pacote, local ou em cluster
(SSH + Slurm/PBS), importação com proveniência, análises e gráficos, login por pesquisador, CSP e cabeçalhos de
segurança, limite de senhas erradas, CI com testes, ruff e mypy.
