# Rodada de produção: do CSV congelado aos espectros comparados com a fonte de luz

Este guia junta, na ordem de execução, o que o PolyCalc faz em cada estágio de uma rodada de produção e onde fica
cada critério de validação. Os valores padrão de um laboratório (métodos, níveis, raízes, núcleos) vêm do pacote de
padrões, fora do git; aqui só aparecem os nomes dos campos.

## Ordem de execução

1. **Congelar o CSV de SMILES** e passar no estágio 0: `polycalc validar-smiles arquivo.csv`.
2. **Tabela de ligações**: pacote só com N = 2 e a etapa *Varredura torsional do dímero* ligada.
3. **Canários**: o menor e um dos maiores polímeros por todos os estágios em N = 1–2, para corrigir tempos e inputs.
4. **xTB em N = 1–10** para todos; portão C.
5. **IP/EA e sTDA-xTB**; em paralelo, DFT (geometria) em N = 1–4.
6. **TD-DFT** em N = 1–2 nas duas geometrias, depois em N = 3–4 com a base da cadeia maior.
7. **Estágio 7** com a análise já fixada: `polycalc estagio7`.

Cada pacote aplica todas as etapas ligadas a todos os N escolhidos. Por isso a rodada é montada em pacotes separados
(xTB em N = 1–10, DFT em N = 1–4, TD-DFT em N = 1–2 e 3–4), todos no mesmo projeto.

## Estágio 0: CSV congelado

`polycalc validar-smiles arquivo.csv [--saida relatorio.csv]` lê `mol_name`, `smiles_F*` e, se houver, `smiles_T*`, e
confere:

- exatamente um `[*:1]` e um `[*:2]`, carga total 0 e nenhum radical;
- cada ponta num carbono aromático, com o tipo de anel e a posição da ponta em relação à cadeia principal. Uma ponta
  em orto ou meta num benzeno, ou 2,3 num tiofeno, fica marcada para revisão contra o monômero da síntese;
- a unidade truncada igual à regra (alquil → CH3, alcóxi → OCH3, éster → COOCH3, N-alquil → N-CH3,
  alquiltio → SCH3).

O relatório traz o SHA-256 do arquivo. O comando sai com código 1 se algum polímero tiver erro.

## Estágios 1 e 2: construção e pré-otimização (*Pré-otimização por campo de força*)

| Campo | O que faz |
|---|---|
| Construção do XYZ = por unidades | unidade com semente fixa, a conformação mais esticada, unidades empilhadas |
| Diedro entre unidades | `anti` (165°), `syn` (15°), `tabela` ou `anti+syn` (os dois padrões), sempre fora do plano exato |
| Tabela de ligações | JSON `{"anelA|anelB": "anti" ou "syn"}`; a chave aparece em `ff_report.json` |
| Mesma unidade em toda a série | o confôrmero da unidade do maior N é reaproveitado nos outros N |
| UFF quando faltar parâmetro | MMFF94s → UFF, com a troca registrada |

O diedro é medido entre os heteroátomos de referência dos dois anéis (S antes de N, depois O). A pré-otimização é
livre, sem restrição. **Portão B**: sem contato abaixo de 0,9 Å, cadeia sem encurtar mais de 10% e diedro final no
quadrante pedido. Se falhar, o PolyCalc tenta o próximo confôrmero da unidade e registra o aviso.

**Os dois padrões num pacote** (`anti+syn`): cada N a partir de 2 vira duas pastas, `<nome>_N<n>_anti` (todas as
ligações entre unidades anti) e `<nome>_N<n>_syn` (todas syn); N = 1, sem ligação entre unidades, fica numa pasta só.
Cada padrão tem a sua geometria de partida (guardada no estudo como a receita `anti` ou `syn`), as suas entradas, a sua
linha em `manifesto_calculos.csv` e o seu cálculo importado: o padrão entra nos parâmetros (`conformer_pattern`) e na
assinatura do protocolo, então anti e syn do mesmo oligômero não se substituem, e os gráficos mostram uma série por
padrão (`· anti`, `· syn`). N = 1 não tem ligação entre unidades: fica numa pasta só e aparece como série própria,
sem `· anti`/`· syn`; as séries anti e syn começam em N = 2. (O cálculo de N = 1 guarda `dihedral: "anti+syn"` nos
parâmetros, mas a geometria dele sai da receita anti, a mesma de um pacote só anti.) No alerta de ligação intra-anel
contra o vizinho da série, N = 1 entra nas duas comparações. Nenhum padrão sai sem cálculo: só N = 1 é recusado na
configuração, e um padrão cuja geometria de partida falhou em todos os N trava o pacote antes de gravar qualquer
arquivo. Falha em parte dos N segue com aviso, como num pacote de um padrão só. No andamento, cada pasta aparece com o
seu padrão ("2 unidades · syn"); no plano de trabalho, a célula do oligômero fica com o padrão menos adiantado.

**Girar só o diedro na segunda conformação** (opção do `anti+syn`, desligada por padrão; no `--config`,
`rotate_second: true` nos parâmetros da etapa `ff`): a geometria syn é a anti já pronta, com cada diedro entre unidades
girado para o ângulo de partida do syn (15°), e sem nova minimização. Comprimentos e ângulos de ligação e a
geometria interna de cada unidade ficam iguais nas duas, então a diferença entre elas é só o diedro. Desligada, a syn é
construída e minimizada do zero, e a geometria das unidades pode mudar um pouco junto. Se o giro encostar átomos (abaixo
de 1,2 Å entre não ligados), a syn daquele N é recusada com aviso; se for em todos os N, o pacote não é gerado. Não
combina com o GAFF, que não faz a construção por unidades. No `manifest.json`, a girada sai com `source: "girada"` e o
hash da anti de onde veio (`parent_sha256`); ela tem receita própria no estudo e não substitui uma syn já guardada.

**Portão A**: o grafo do XYZ é comparado ao do SMILES do oligômero e o número de elétrons precisa ser par, além da
guarda de valência que já existia.

## Seleção por regra: quem recebe o segundo cálculo

Quando uma medida com limiar escolhe os casos que vão para outro cálculo, a regra fica num arquivo JSON de quem usa e
vai inteira para o manifesto. O PolyCalc não tem limiar padrão nem sugere um: sem ele, a regra é recusada. Modelo, a
completar:

```json
{
  "medida": {"nome": "NOME DA MEDIDA", "definicao": "COMO ELA É CALCULADA", "unidade": "UNIDADE"},
  "limiar": SEU_NUMERO,
  "comparacao": "abaixo | abaixo_ou_igual | acima | acima_ou_igual",
  "casos": [
    {"nome": "POLIMERO_1", "valor": VALOR_DO_CASO},
    {"nome": "POLIMERO_2", "sem_valor": "MOTIVO DE NÃO HAVER A MEDIDA"}
  ],
  "manuais": [{"nome": "POLIMERO_2", "data": "AAAA-MM-DD", "motivo": "POR QUE ENTRA FORA DA REGRA"}]
}
```

- **Valor igual ao limiar:** quem decide é a `comparacao`. Entra com `abaixo_ou_igual` e `acima_ou_igual`; não entra
  com `abaixo` e `acima`. A tabela marca esses casos em `igual_ao_limiar`.
- **Caso sem a medida:** aparece como "sem valor", com o motivo, e nunca como "não selecionado".
- **Inclusão fora da regra:** só em `manuais`, com data e motivo; aparece como "incluído à mão".

| Comando | O que faz |
|---|---|
| `polycalc estudo selecionar REGRA.json --saida SELECAO.json --tabela SELECAO.csv` | aplica a regra e grava a seleção e a tabela pronta |
| `polycalc estudo pacote ESTUDO --selecao REGRA.json …` | gera pacote só para os selecionados; cada pacote leva a regra em `selecao` no `manifest.json` e a tabela em `selecao.csv` |
| `polycalc estudo conferir-selecao REGRA.json --tabela T.csv --coluna NOME` | diz quais selecionados faltam na tabela |

**Atenção ao enviar ou publicar:** cada pacote leva, no `manifest.json` e no `selecao.csv`, os nomes e os valores de
todos os casos da regra, inclusive os não selecionados. O `LEIA-ME.txt` do pacote repete este aviso.

A conferência também é automática: `estudo pacote --selecao` aponta o selecionado que ficou sem pacote, e
`estudo exportar` aponta o selecionado que não tem, vindo de um pacote da seleção, resultado das etapas pedidas nela; o
resultado de um pacote anterior, sem a regra, não conta. Nos três casos o aviso traz o nome e o comando sai com código 3.
Se a mesma medida teve mais de uma regra no estudo, `exportar` confere a do pacote mais recente. A conferência é por
polímero: com `anti+syn`, basta o resultado de uma das duas conformações.

## Estágio 2b: *Varredura torsional do dímero*

Só roda em N = 2 e precisa da construção por unidades, porque o PolyCalc sabe quais átomos formam o diedro.
`scan.inp` usa `$constrain` (diedro) e `$scan` (0° a 180°, 19 pontos). O resultado traz o perfil, o diedro de menor
energia, a diferença syn − anti e a partida preferida. Os outros N registram que a etapa não se aplica.

**Troca de ramo.** Cada ponto parte do anterior (partida encadeada); no caminho, outra torção do esqueleto (entre
anéis, menos a varrida) pode passar para o outro lado do plano, e aí o perfil mistura duas superfícies. Na leitura, o
PolyCalc mede essas torções em cada quadro do `xtbscan.log` e compara com a geometria de partida da varredura
(`dimero.xyz`). Conta como troca de ramo:

- troca de sinal: o ângulo no ponto e o da partida em lados opostos do plano, os dois fora da *faixa plana* (padrão 5°;
  perto de 0° ou de 180°, −178° e 178° são a mesma torção e não contam);
- variação além do limite (*Troca de ramo: limite de variação das outras torções*; padrão 0 = desligado, só a troca de
  sinal vale).

O cálculo guarda, por ponto, cada torção com φ na partida, φ no ponto, a variação e o motivo (`branch_check` e o
perfil nos metadados) e ganha um aviso com os pontos que trocaram.

A **média térmica** de |φ| (Boltzmann sobre os pontos, na *Temperatura da média térmica*, padrão 298,15 K) só sai como
número quando todos os pontos estão no mesmo ramo **entre si**: nenhuma torção em lados opostos do plano em dois
pontos e, com limite, nenhuma diferença maior que ele (`scan_boltzmann_mean_abs_dihedral_deg`, rótulo `um ramo`). A
partida é a geometria do campo de força, ainda não relaxada no xtb: se a outra torção vira no 1º ponto e fica lá até
o fim, o perfil é de um ramo só e a média sai, com a lista `fora_do_ramo_da_partida` e o aviso dizendo isso. Pontos
em conflito entre si dão o rótulo `ramos misturados` e as listas dos pontos, sem número; sem `dimero.xyz` legível, ou
com um quadro sem energia ou sem diedro (a grade fica com buraco), `ramo não conferido`, também sem número. Os três
parâmetros só mudam a leitura (não o `scan.inp`); o limite do laboratório vem do pacote de padrões local. Para refazer os pontos que trocaram a partir da geometria de partida (contra a histerese da partida
encadeada, a diferença entre ir e voltar na varredura), use `polycalc estudo partida-da-referencia` (veja [`CLI.md`](CLI.md#segunda-partida-da-varredura)).

## Estágio 3: *Otimização xTB*

| Campo | Efeito |
|---|---|
| Nível de otimização | `tight` na produção |
| Máx. ciclos de otimização | 0: sem `--cycles`, o xtb escolhe o número de ciclos |
| Tentativas até convergir | recomeça da última geometria até a mensagem de convergência aparecer |
| GFN-FF antes, a partir de N | otimização GFN-FF antes do método escolhido, em cadeias longas |
| Frequências (--ohess) até N | `--ohess tight`; com frequência imaginária, reotimiza a partir de `xtbhess.xyz` |
| IP/EA também em solvente (ALPB) | repete o `--vipea` com ALPB na mesma geometria, que continua em gás |
| Portão de frequências: tolerância / imaginárias aceitas | ver abaixo; os valores do laboratório vêm do pacote de padrões local |

**Portão C**: a mensagem `GEOMETRY OPTIMIZATION CONVERGED` precisa estar na última tentativa, sem o arquivo
`NOT_CONVERGED`. Também exige gap positivo, fórmula e conectividade preservadas e passar no portão de frequências
(quando o `--ohess` roda). Ficam registrados o gradiente final, os ciclos, as tentativas e o tempo de parede.

**Portão de frequências** (xTB com `--ohess`, DFT com `Opt Freq`): o `run.sh` conta os modos imaginários com módulo
acima da tolerância e reprova a geometria quando passam do número aceito, ou quando a saída não tem as frequências.
Reprovada, a etapa falha, as etapas que usariam a geometria ficam como puladas e o diagnóstico mostra "Geometria
reprovada no portão de frequências" (sem correção automática: reenviar igual dá o mesmo resultado). Sem frequências na
saída, o diagnóstico mostra "Frequências não gravadas", a menos que outra regra explique a parada do programa (memória,
SCF, SCC do `--ohess`): aí vale a correção dessa regra. No DFT, o portão só roda depois do término normal do ORCA. O
caráter usa o deslocamento cartesiano de cada átomo (o das saídas), não o ponderado pela massa. O cálculo
importado traz o número, os valores e o caráter de cada modo: **rotação de metila** (metade ou mais do deslocamento
nos CH₃), **torção entre anéis** (metade ou mais nos anéis, repartida entre dois sistemas de anéis ou mais, cada um
com pelo menos 15%) ou **outro**, com os átomos que mais se movem. O manifesto ganha as colunas
`imaginarias_alem_da_tolerancia` e `carater_modos_imaginarios`. Os dois limites são parâmetros da etapa
(`xtb.imag_tol_cm`, `xtb.imag_max_count`, `dft.imag_tol_cm`, `dft.imag_max_count`); sem o pacote de padrões, valem
os critérios dos programas: 5 cm⁻¹ no xtb (o corte com que ele grava `xtbhess.xyz`) e qualquer negativa no ORCA,
com zero aceitas. O caráter só descreve o modo; quem aprova ou reprova é o limite.

**Liberação à mão** (só com motivo escrito): quando o protocolo mantém de propósito uma geometria reprovada (por
exemplo, depois de uma tentativa de reotimização), o diagnóstico oferece "Liberar esta geometria mesmo assim" naquele
oligômero e naquela etapa (xTB ou DFT). Numa troca de geometria recusada, o mesmo formulário aparece como "Seguir
com a geometria anterior mesmo assim": a geometria nova fica em `troca_recusada/` e os resultados saem provisórios. O motivo é obrigatório (10 a 500 caracteres; quebras de linha viram espaço e
caracteres de controle saem) e a liberação vale só para os mesmos modos imaginários: se outro cálculo der outros valores, a
geometria volta a ser reprovada. A tentativa anterior vai para `tentativas/`, o PolyCalc grava
`.polycalc_freq_release` na pasta da etapa e reenvia a etapa e as que tinham sido puladas. A etapa liberada
reaproveita o que já foi calculado (a otimização e a hessiana do xTB, a saída do ORCA), sem rodar o programa de novo; as
puladas rodam pela primeira vez. No modo pacote nada roda no PolyCalc: baixe o pacote novo e rode `bash run.sh`. A
liberação, o diagnóstico e o "Tentar de novo" leem a última pasta trazida de volta (veja "Pacote trazido de volta",
abaixo). Não há como desfazer a liberação pela tela.
O cálculo importado sai com aviso e o motivo nos metadados do portão (`checks.freq_release`); o manifesto ganha a
coluna `liberacao_manual_motivo`, a exportação XLSX traz `geometry_release_reason` na planilha de proveniência e o
histórico de reenvios registra a regra `freq_release`. Não há liberação por configuração nem em lote: a API
(`POST /api/pipeline/{uid}/release-geometry` com `mol_dir`, `stage` e `reason`) só aceita a etapa que o portão
reprovou com os valores lidos (não a que ficou sem frequências).

**Troca de geometria depois da reotimização** (xTB): quando o `--ohess` acha modo imaginário e a segunda hessiana
(na geometria distorcida) não acha, o `run.sh` reotimiza a partir dela e confere a troca antes de aceitá-la, com um
script só de biblioteca padrão do Python 3 (`pipeline/swap_guard.py`):

1. mesmas ligações, na mesma ordem de átomos (distância até 1,3 × a soma dos raios covalentes, o fator do RDKit);
2. cada ligação simples entre dois anéis fica no mesmo quadrante do diedro, syn (|φ| ≤ 90°) ou anti (|φ| > 90°);
   passar de 170° a −170° não é troca. Com `swap_dihedral_band_deg` (graus, avançado; padrão 0, sem faixa), um diedro
   a menos desse valor de 90°, antes ou depois, fica "indefinido": não conta como troca e sai como aviso
   (`dihedrals_undefined`);
3. a última `TOTAL ENERGY` da saída nova não passa a anterior por mais que a faixa de empate: `swap_energy_tol_kcal`
   (kcal/mol, avançado; padrão 0) ou, se for maior, o critério de energia do otimizador (`energy convergence` das
   duas saídas do xtb; `econv_kcal` e `tie_kcal` no registro).

O resultado fica em `.polycalc_swap` (`chave=valor`). Se uma conferência falhar (ou não der para conferir, por
exemplo sem `python3` no computador de cálculo), a geometria anterior volta, a nova fica em `troca_recusada/`, a etapa
falha com `POLYCALC_SWAP_REJECT` em `polycalc_swap.log` e o diagnóstico oferece a liberação à mão, como acima: liberar
é seguir com a geometria anterior. Tudo o que roda nela (a própria etapa e as que partem dela) sai marcado como
provisório: aviso no cálculo, `geometry_provisional` nos metadados e na planilha de proveniência da exportação e
`geometria_provisoria` no manifesto. A marca some quando a etapa roda de novo e a troca é aceita.

**Rótulo da geometria: mínimo, não é mínimo ou não caracterizada.** Uma otimização sem frequências chega a um ponto
estacionário, que pode não ser um mínimo. Cada cálculo de xTB, DFTB+, DFT, sTDA e TD-DFT leva o rótulo da geometria
em que foi feito, vindo da etapa que a otimizou (a própria etapa ou a de onde veio a geometria, subindo a cadeia; um
DFT de ponto único fica com o rótulo do xTB):

| Rótulo | Quando |
|---|---|
| mínimo | o portão de frequências rodou e não há modo imaginário além da tolerância |
| não é mínimo | há modos imaginários além da tolerância (aceitos pelo limite da etapa ou liberados à mão) |
| ponto estacionário não caracterizado | a otimização rodou sem frequências |
| não caracterizada | só a geometria do campo de força, ou frequências pedidas e não lidas |

O rótulo fica em `geometry_characterization` nos metadados (com a etapa que otimizou, o número de imaginárias, a
tolerância e a geometria recebida: a etapa de onde veio, o SHA-256 do arquivo de entrada e `matches_source`, se ele é
igual à saída daquela etapa), na coluna `geometry_characterization` da proveniência do dataset e em
`caracterizacao_geometria` no manifesto. No detalhe do cálculo, a linha "Geometria" mostra o rótulo e de onde veio a
geometria (o SHA-256 inteiro fica na dica); na lista, "não é mínimo" vira selo. Quem calcula numa geometria que não é
mínimo vinda de outra etapa (estados excitados, por exemplo) ganha um aviso.

- **Recomeço da última geometria** (`restart_from_last`) ou **pré-otimização GFN-FF** no xTB: o arquivo de entrada não
  é a saída da etapa de origem. A tela diz "não é a saída de xTB" em vez de "recebida de: xTB". No DFTB+ a entrada é
  convertida (`geom.gen`) e a comparação não se aplica.
- **DFT só de frequências** (sem "Opt"): a geometria é a da etapa de origem, e o rótulo vem dela. As frequências do
  próprio DFT entram no rótulo como "sem otimizar neste nível": numa geometria que não foi otimizada com o mesmo
  método, elas não caracterizam um ponto estacionário.
- **xTB com solvente**: a hessiana (`--ohess`) roda em fase gás e reotimiza antes. O rótulo do xTB vale para essa
  geometria em fase gás, não exatamente para a otimizada com solvente que segue adiante.

**Mesmo oligômero, outra estrutura no mesmo nível.** Num pacote com os dois padrões conformacionais (diedro
`anti+syn`), cada N a partir de 2 tem duas estruturas do mesmo oligômero calculadas no mesmo nível: é a segunda
partida. Para xTB e DFT, o PolyCalc compara as duas quando ambas têm energia total (mesmo módulo e mesma
assinatura do protocolo, tirando o padrão; cálculos que falharam ou foram substituídos ficam de fora). No DFT, a
escada automática do SCF (`SlowConv`, `VerySlowConv` e o bloco `%scf` que ela escreve) não separa as duas: só ajuda a
convergir, não muda o nível:

- no detalhe do cálculo, a tabela "Mesmo oligômero no mesmo nível" mostra as estruturas lado a lado, com a energia
  relativa à mais baixa (kcal/mol; energia total do cálculo, sem correção térmica, então não é ΔG), o gap e o Δgap
  contra a mais baixa (eV); "—" é valor que aquele cálculo não tem;
- na lista, a estrutura que não é a de energia mais baixa ganha o selo cinza "há estrutura de menor energia" (informação,
  não alerta), com a diferença na dica;
- na API, `same_level` em cada cálculo (`pattern`, `lowest` e `rows`).

Estados excitados (sTDA, TD-DFT) não entram: a energia total deles não compara estruturas. O rótulo da geometria
continua valendo para cada estrutura: "mínimo" diz que não há modo imaginário, não que é a estrutura mais baixa.
Limite conhecido: o DFTB+ fica de fora, porque a assinatura dele (nome e versão do programa) não separa a
parametrização nem o método, e duas estruturas em níveis diferentes sairiam comparadas.

**Reotimização deslocada, andou?** Sempre que o `hess2` roda, o portão C compara a partida deslocada
(`hess/xtbhess.xyz`, que agora volta do computador de cálculo) com o fim (`hess2/xtbopt.xyz`) e as duas com a
geometria de antes (`hess/xtbopt.xyz`): RMSD depois do melhor alinhamento, em `checks.displaced_reopt`. Abaixo de
`displaced_rmsd_min_A` (Å, avançado; padrão 0,01, o mesmo de "mesma geometria" das geometrias salvas; 0 desliga) o
cálculo sai com aviso: a otimização praticamente não andou da partida (provavelmente superfície plana no nível do
critério do otimizador) ou voltou para a geometria de antes. O limiar vai no `run.sh` (`.polycalc_displaced`).

**Teste de sensibilidade à partida** (xTB, opção avançada `sensitivity_shift_deg`, em graus; 0 desliga, máximo 90;
pedido 0320, item 7). Uma otimização local termina no mínimo da bacia em que começou; o teste mostra se a geometria
aceita depende da partida. Depois da otimização aceita (e da troca de geometria, quando houver), a etapa reotimiza
duas cópias dela, com o mesmo método, critério e `xtb` da etapa:

- **deslocada** (`sens/shifted/`): todas as torções entre anéis do esqueleto giradas deste ângulo, cada uma em torno
  da sua ligação, levando junto o resto da cadeia daquele lado (rotação rígida: ligações e as outras torções não
  mudam);
- **controle** (`sens/control/`): a geometria aceita sem deslocamento, na mesma máquina e versão. Ela separa o efeito
  da partida do ruído numérico (critério de convergência, máquina).

As torções saem da geometria de partida no build (`01_xtb/sens_torsions.txt`, com os átomos que giram; a 1ª linha declara que os índices começam em 0, e a lista sem essa linha não é usada). No
detalhe do cálculo xTB, a linha "Sensibilidade à partida" traz o desvio médio e máximo dos diedros do esqueleto entre
as duas geometrias finais e a energia (kcal/mol) e o gap HOMO-LUMO (eV) da deslocada menos os do controle; os mesmos
números ficam em `start_sensitivity` nos metadados. Desvio perto de zero e ΔE perto de zero: a mesma bacia. Desvio
grande com ΔE negativo: a deslocada achou uma geometria de menor energia, e a aceita não é a melhor disponível. Desvio
grande com ΔE perto de zero pode ser só o espelho (diedro de sinal trocado, p. ex. +150° e −150°): numa cadeia sem
centro quiral, as duas são a mesma conformação em energia; confira o sinal dos diedros antes de concluir que a partida
mudou o resultado.

O teste é extra: não muda a geometria nem os resultados da etapa, não derruba a etapa quando falha e fica fora do
tempo de parede da etapa. Fica "não concluído", com o motivo, quando uma das duas não converge, quando a deslocada
termina com ligações diferentes das do controle (átomos que se encostaram: diminua o deslocamento) ou quando não
rodou. Roda pelo `run.sh` (Linux, macOS, cluster), que precisa de `python3` no computador de cálculo; o `run.ps1` do
Windows não tem o teste. Sem torção entre anéis no esqueleto (monômero, anéis fundidos), o build avisa e o teste não
roda. g-xTB (`gxtb`) não tem o teste. Custa duas otimizações a mais por oligômero.

**Pacote trazido de volta** (modo pacote): ao importar os resultados, o PolyCalc guarda qual pasta voltou: a extraída
do .zip (em `pipelines/retornos/`, dentro da pasta de dados) ou a outra pasta que você indicou. O
diagnóstico, o "Tentar de novo", a liberação à mão e a árvore, a leitura de arquivo e o download do pacote passam a ler
essa pasta; o reenvio grava nela as entradas novas e a tentativa anterior (`tentativas/`) e monta o .zip a baixar a
partir dela, com o que já foi calculado. O .zip, a árvore e a leitura de arquivo só levam o que é do pacote (`run.sh`,
`LEIA-ME.txt`, `manifest.json`, `manifesto_calculos.csv`, `submit_*.sh`, `tools/`, `lumerical/` e as pastas dos
oligômeros); a árvore e a leitura de arquivo mostram também os logs do agendador no topo (`polycalc-<job>.log`,
`slurm-*.out`...). Outro arquivo deixado na pasta indicada fica de fora, e links não entram. Ao importar de
novo a pasta original do pacote, ela volta a valer. Se a pasta guardada sumiu, deixou de ser pasta ou tem um link que
leva para fora dela, vale a pasta original e o diagnóstico avisa: corrija a pasta ou traga o pacote de volta outra
vez. A pasta indicada com subpasta sem permissão de leitura ou com mais de 100 mil arquivos e pastas é recusada na
importação (e, se ficar assim depois, também vale a original). O "Tentar de novo" e a liberação conferem a pasta antes
de mexer em qualquer coisa: se o .zip novo não puder ser montado (subpasta ou arquivo sem leitura, arquivos demais),
recusam e o cálculo fica como estava. O aviso de etapa
sem resultado só manda abrir o Diagnóstico quando ele tem o que mostrar; senão, manda rodar o `bash run.sh` de novo.
Banco de versão anterior: a migração só acrescenta a coluna `pipeline_runs.returned_dir` (vazia), e até a próxima
importação vale a pasta original, como antes.

Computador compartilhado: quem tem acesso ao cálculo pela tela pode usar "Tentar de novo" ou a liberação, e isso grava
na pasta indicada (com o usuário do sistema que roda o PolyCalc). Indique uma pasta só do pacote, não uma pasta pessoal.

**Espaço em disco dos retornos:** cada .zip trazido de volta é extraído em `pipelines/retornos/`. Quando um retorno
novo do mesmo cálculo o substitui, a pasta extraída antes é apagada (uma pasta que você indicou nunca é). Para as que
sobraram (cálculos de versões anteriores ou importações recusadas), `polycalc limpar-retornos` mostra as pastas que
nenhum cálculo usa e quanto liberariam, sem apagar nada; `polycalc limpar-retornos --apagar` apaga uma por vez e, se
parar no meio, diz quantas já saíram. A limpeza não segue
links, não sai de `pipelines/retornos/` e deixa as pastas de menos de 24 h. Os resultados importados ficam no banco; o
que sai é a cópia extraída do .zip.

## Estágios 4 a 6: DFT, sTDA e TD-DFT

- **DFT**: `Frequências até N` transforma `Opt` em `Opt Freq` para N pequeno. `Máx. ciclos da otimização` vira
  `%geom MaxIter`. Também é possível ligar a base auxiliar e a análise de estabilidade.
  **Portão D**: `THE OPTIMIZATION HAS CONVERGED`, terminação normal, conectividade preservada e, com `Freq`, o portão
  de frequências (acima).
- **sTDA**: o método `os dois` roda sTDA e sTD-DFT (`-rpa`) sobre a mesma função de onda e importa dois cálculos.
- **TD-DFT**: base auxiliar (ex.: `def2/J`), estabilidade do SCF (`STABPerform`) e NTO (`DoNTO`, `NTOStates`).
  `Cadeia maior a partir de N` troca a base e o número de raízes a partir daquele N. `Modo` também oferece sTDA e
  sTD-DFT sobre o SCF do próprio ORCA.
  **Portões E e F**: carga e multiplicidade lidas do output, SCF estável, gap de Kohn–Sham positivo e diferente de
  0,1 Eh exato, e raiz mais alta acima de 3,4 eV. Saída irrestrita (dois conjuntos de spin, α e β): o gap do portão
  é o global (menor orbital vazio − maior ocupado entre os dois spins), o de cada spin fica em `ks_gap_alfa_Eh` e
  `ks_gap_beta_Eh`, e o manifesto marca `orbitais_spin = irrestrito`. O portão reprova uma tabela irrestrita sem o
  conjunto β (saída cortada), um gap não finito e um gap global negativo; quando só o gap entre spins é negativo (o
  vazio de um spin abaixo do ocupado do outro, com os dois gaps por spin positivos), a falha diz isso e pede conferir
  a multiplicidade.
  Com `STABPerform`, o registro da análise de estabilidade fica em `checks.scf_stability` e nos metadados do cálculo:
  menor autovalor de cada análise (com sinal, Eh) e veredito; se a análise achou o SCF instável e o ORCA reiniciou,
  também o menor autovalor da 1ª análise, a energia SCF antes e depois do reinício, ⟨S²⟩ (e o ideal) e o tipo final
  da função de onda (camada fechada, restrita de camada aberta, irrestrita, ou irrestrita com simetria quebrada:
  mesmo número de elétrons α e β com orbitais diferentes). O portão continua reprovando a análise instável, agora
  dizendo que houve reinício e qual função de onda saiu; o cálculo também ganha um aviso com esses números.
  **Método efetivo ≠ pedido**: quando a saída do ORCA (DFT ou TD-DFT) traz um bloco `WARNING` dizendo que algo da
  entrada foi desligado, trocado, ignorado ou não está disponível, o texto do aviso, em inglês, como o programa escreveu (até 20
  avisos, 200 caracteres cada), fica em `method_warnings` nos metadados do cálculo, com
  `effective_method_differs = true`. O cálculo ganha um aviso, a lista de execuções e o detalhe mostram o selo
  "método efetivo ≠ pedido", e a proveniência do dataset leva a coluna `method_warnings`. Avisos **condicionais**
  (por exemplo, "parâmetros dados à mão são ignorados" ou "if given") só viram selo quando a entrada traz de fato
  uma das palavras-chave citadas no aviso; sem ela, ficam registrados como informativos em `method_warnings_info`, sem
  selo e sem entrar na proveniência como "≠ pedido". Avisos de rotina sem efeito no método (`AutoStart` ou `AutoTRAH`
  desligados, ou um aviso que diz que pode ser ignorado) ficam de fora, a menos que o mesmo aviso diga que outra coisa
  mudou. Em bancos com corridas já importadas, a atualização do banco (`polycalc db upgrade` / abertura do app) e a
  recontagem limpam selos falsos movendo o aviso para `method_warnings_info`, sem apagá-lo.

Uma falha de portão vira erro do cálculo: ele fica no histórico, mas fora dos datasets e das análises. O detalhe fica
em `gate_*.json` na pasta da etapa.

Resultado de função de onda irrestrita com simetria quebrada não se mistura sem aviso com o de outro tipo: Níveis de energia,
Método × método, Cálculo × experimento, Custo × precisão e Convergência com N mostram um aviso com as séries de simetria
quebrada, e o dataset avisa no relatório e ganha a coluna `<prefixo>funcao_de_onda` (a planilha de proveniência traz
`wavefunction` sempre). Cálculo importado antes desta versão fica "sem tipo registrado".

## Manifesto por cálculo

A importação grava `manifesto_calculos.csv` no pacote, com uma linha por oligômero e etapa:

- identidade: polímero, variante, N, InChIKey, SHA-256 do CSV (se informado em `config.provenance.csv_sha256`) e do
  XYZ de entrada;
- cálculo: programa e versão (`programa`, `versao_programa`), comando ou input, carga e multiplicidade;
- execução: máquina, sistema operacional, biblioteca numérica, processos simultâneos, threads por processo, núcleos,
  memória e tempo de parede;
- resultado: portão, falhas, gradiente, ciclos, tentativas, raízes e raiz mais alta, gap de Kohn–Sham
  (`gap_ks_Eh`; em saída irrestrita, o global entre os dois spins), tipo dos orbitais (`orbitais_spin`:
  `irrestrito` com dois conjuntos de spin, vazio em camada fechada), `scf_estavel`, tipo da função de onda
  (`funcao_de_onda`) e, com análise de estabilidade, `estabilidade_reiniciou_scf`,
  `estabilidade_menor_autovalor_Eh`, `energia_antes_reinicio_Eh`, `energia_depois_reinicio_Eh`, `s2` e `s2_ideal`;
- conformação: `padrao_conformacional` (num pacote com os dois, `anti` ou `syn` conforme a pasta e vazio em N = 1;
  num pacote de um padrão só, o diedro pedido na construção por unidades: `anti`, `syn` ou `tabela`, este quando cada
  tipo de ligação segue a tabela; vazio sem diedro pedido ou sem construção por unidades), `diedros_partida` (todas as torções entre anéis do esqueleto em
  `00_ff/geom.xyz`, com sinal) e `diedros_finais` (as mesmas quatro posições depois da otimização da etapa: a própria
  `00_ff/geom.xyz` na pré-otimização, a geometria otimizada no xTB e no DFT, vazio nas outras). Formato `a-b-c-d:φ`,
  átomos na base 1, φ em graus com sinal e duas casas, separados por `;`. A coluna `base_indices_diedros` declara
  essa base (1) em toda linha com torções, para quem lê só o arquivo.

O `run.sh` grava a máquina (`.polycalc_host`), o sistema (`.polycalc_os`) e o tempo de parede de cada etapa. Os
metadados de execução vêm primeiro do cabeçalho da saída do programa (o xTB imprime a máquina e as threads; o ORCA, a
biblioteca numérica e os processos); o que ela não imprime vem desse registro (máquina e sistema) ou dos parâmetros da
etapa (processos e threads; nas etapas que o `run.sh` lança sem `mpirun`, 1 processo pelo modo de lançamento). O
cálculo guarda o mesmo em `execution`, com a fonte de cada campo; campo sem fonte fica vazio. Processos × threads por
processo dá os núcleos usados; a coluna `nucleos` é o que a etapa pediu. Processos e threads tirados dos parâmetros
são os da etapa no momento da importação: se a configuração mudou depois de rodar, valem os novos.

A versão do programa sai da saída da etapa, lida como o parser da etapa a lê (xTB, sTDA, DFTB+, ORCA); a geometria de
partida (`00_ff`) leva a versão do PolyCalc que gerou o pacote. Saída que não imprime a versão deixa a coluna vazia.
A versão passa por limpeza antes de ir ao banco, à tela e ao terminal: sem caracteres de controle e com até 200
caracteres.

Aviso de versões diferentes: vale para os cálculos em vigor do estudo (os que não foram substituídos nem falharam), de
qualquer pipeline ou importação. Quando o mesmo programa aparece neles em mais de uma versão, o cálculo novo recebe um
aviso com as versões. A importação do pipeline também lista uma linha por programa, nos avisos do pipeline e em
`avisos_versao` (CLI). Compare valores só entre cálculos da mesma versão.

Energias do ORCA: `final_energy_Eh` é a `FINAL SINGLE POINT ENERGY`, que inclui as correções somadas depois do SCF
(dispersão, gCP e, em alguns métodos 3c, como HF-3c e B97-3c, a correção SRB); num TD-DFT ela pode incluir
também a excitação da raiz seguida, e então os metadados dizem qual raiz. `scf_ground_energy_Eh` é a energia SCF
do estado fundamental (o `Total Energy` do bloco `TOTAL SCF ENERGY`, sem essas correções).
Têm nomes e rótulos próprios; uma nunca substitui a outra. Comparar a SCF de um cálculo com a final de outro
mistura essas correções. Numa saída sem terminação normal, as duas podem ser de geometrias diferentes (os
metadados avisam).

## Identidade da estrutura: `polycalc auditar-identidade`

A fórmula esperada de um oligômero é n × unidade de repetição + os dois terminais. A importação confere essa fórmula
contra a do arquivo de saída de cada etapa (xTB: `xtbopt.xyz`; DFTB+: `geo_end.xyz`; DFT: o eco do input no
`dft.out`, senão `geom.xyz`; varredura: `dimero.xyz`; as outras: `geom.xyz`) e grava o resultado na proveniência do
cálculo (`formula_expected`, `formula_observed`, `identity` = `ok`, `falha` ou `não conferida`). Uma estrutura com
átomos a mais ou a menos (um H perdido no terminal, por exemplo) sai como `falha` e vira aviso na exportação.

Nas otimizações do ORCA, a proveniência traz também **como a otimização fechou** (`opt_closure`), lido da própria
saída, sem regra de convergência do PolyCalc: `todos os critérios` (todas as linhas da última tabela "Geometry
convergence" em YES), `overachieved (gradiente)` ou `overachieved (passo)` (mensagem "The gradient/step convergence is
overachieved…" do ORCA), `tudo menos a energia` ("Everything but the energy has converged…"), `convergiu, classe não
identificada` ou `não convergiu`; e os resíduos do último ciclo (`opt_residuals`): cada critério com valor, tolerância,
múltiplo da tolerância (|valor| / tolerância) e YES/NO. As mesmas duas colunas saem no `manifesto_calculos.csv`
(`fechamento_otimizacao`, `residuos_ultimo_ciclo`), e o detalhe do cálculo mostra a tabela com o texto literal do
ORCA. A classe só informa: o portão e o estado do cálculo não mudam.

Para resultados antigos, a mesma conferência sobre uma pasta, **só lendo**:

```bash
polycalc auditar-identidade pacotes_antigos/ --saida relatorio_identidade.csv
polycalc auditar-identidade pacote_sem_manifesto/ --unidade C4H2S --terminais H2
```

- A fórmula esperada vem do `manifest.json` de cada pacote. Sem manifesto, informe `--unidade` e `--terminais`
  (soma dos dois terminais); o n vem do manifesto ou do nome da pasta (`…_N4…`).
- Uma linha por arquivo: pasta, etapa, arquivo, n, fórmula esperada, fórmula obtida, resultado e, quando não deu para
  conferir, o motivo. Atalho (symlink), arquivo fora da pasta ou grande demais não é lido e fica "não conferida".
- Nada é gravado, movido ou apagado na pasta auditada; o relatório (`--saida`) tem de ficar fora dela.
- Sem `--terminais`, a fórmula esperada é só n × unidade (o comando avisa).
- Código de saída: 0 sem falha, 1 com alguma falha, 2 para erro de uso ou pasta sem nada para conferir.

## Mesma função de onda: `polycalc mesma-funcao-de-onda`

Cada cálculo do ORCA importado registra **de onde o SCF partiu** (`scf_start` na proveniência, `scf_partida` no
`manifesto_calculos.csv`): `do zero (…)`, com o chute inicial literal da saída (`INITIAL GUESS: …`), ou
`orbitais lidos (…)`, quando o SCF leu orbitais de um `.gbw` (`MORead`, `%moinp` ou o AutoStart do ORCA, marcado
como `AutoStart`). Vale o primeiro SCF da saída (o primeiro título `SCF ITERATIONS` ou, no ORCA 6, o primeiro
cabeçalho `Iteration    Energy (Eh)`). Sem o bloco do chute, o eco da entrada decide (palavras depois de `#`
não contam); sem nada disso, fica vazio.

Um cálculo de estados excitados que leu orbitais pode ter herdado outra solução do SCF que a do teste de
estabilidade. A conferência, **só lendo**, compara o estado fundamental de um cálculo (o alvo) com as saídas `.out`
de uma pasta (a cadeia do cálculo):

```bash
polycalc mesma-funcao-de-onda excitados/saida.out cadeia/ --tol-E-Eh X --tol-orb-eV Y --saida relatorio.csv
polycalc mesma-funcao-de-onda excitados/saida.out cadeia/ --tol-E-iter-Eh Z --tol-orb-eV Y   # só a última iteração
```

- **Referência**: antes, as saídas compatíveis com o alvo: o mesmo número de orbitais por spin e os mesmos átomos na
  mesma ordem (quando as duas saídas trazem a geometria). Outra molécula ou outra base na pasta aparece no relatório
  como `sem decisão`, mas não decide; se só houver dessas, não há referência (nenhuma linha `REFERÊNCIA`) e o
  resultado é `sem decisão`. Entre as compatíveis, primeiro uma execução que partiu do zero, mesmo interrompida
  depois do SCF (sem terminação normal), com preferência pela que tem teste de estabilidade; depois as de partida não
  registrada e só então as que leram orbitais (o comando avisa que nenhuma execução compatível partiu do zero).
- **Mesma função de onda** quando: o tipo é o mesmo (camada fechada, restrita aberta, irrestrita, simetria quebrada),
  as duas são restritas ou as duas irrestritas, as ocupações batem (cada spin em separado), cada energia pedida
  difere no máximo a sua tolerância e cada energia orbital difere no máximo `--tol-orb-eV`.
- **Energias e tolerâncias, sem padrão**: `--tol-orb-eV` sempre; das de energia, `--tol-E-Eh` (energia SCF total),
  `--tol-E-iter-Eh` (energia da última iteração do SCF) ou as duas. A energia total inclui a reintegração da troca
  numa grade final depois da convergência (`Exchange energy change after final integration`), que não é variacional
  na densidade convergida: duas execuções da mesma solução (do zero e lendo orbitais) podem diferir nela mais que o
  critério do SCF. A última iteração é a última linha da tabela de iterações do SCF que deu a energia final (o último
  SCF antes do último bloco `TOTAL SCF ENERGY`), sem essa parcela. A tabela é reconhecida pelo título
  `SCF ITERATIONS` (ORCA 5) ou pelo cabeçalho `Iteration    Energy (Eh)` dos blocos DIIS/SOSCF (ORCA 6, sem título);
  sem tabela, vale o último `Total Energy :` das caixas `ITERATION` (impressão detalhada). Saída sem nada disso fica
  `sem decisão` quando `--tol-E-iter-Eh` é usada. As energias orbitais separam duas soluções de energia total parecida.
- **Reintegração à parte**: a tela e o CSV mostram, para o alvo e cada saída, a parcela da reintegração (ou "não
  impressa") e onde estão ela e a última iteração, como `arquivo:linha`. As linhas contam só `\n` (o arquivo é lido
  em binário): um `\r` solto não desloca a citação em relação ao editor.
- **Marca de estabilidade**: quando a referência tem teste de estabilidade e o alvo tem a mesma função de onda, a
  marca fecha, e o comando lista as saídas da pasta com a mesma geometria (pelo conteúdo, como `casar-geometria`;
  `--tol-A`, padrão o mesmo) e o mesmo funcional (o bloco `Density Functional Method ....` da saída, literal, sem as
  linhas da aproximação RI: outra base auxiliar não separa o funcional), com o
  tipo de cálculo (estados excitados singletos/tripletos, teste de estabilidade, SCF), a carga e a multiplicidade:
  excitações, tripletos, íons de IP/EA. A lista não decide nada; confira cada uma com o próprio comando. Saída sem
  geometria ou sem o bloco do funcional fica de fora.
- Uma linha por saída (a 1ª do CSV é o alvo): arquivo, se é a referência, partida do SCF, teste de estabilidade,
  terminação normal, resultado (`mesma`, `diferente`, `sem decisão` quando o SCF não convergiu, falta energia ou o
  sistema é outro, `não lida`), ΔE total, ΔE da última iteração, maior Δ orbital, motivo, as citações, a
  reintegração, o tipo de cálculo, carga, multiplicidade e se tem a mesma geometria e funcional da marca. Atalho
  (symlink), arquivo fora da pasta ou grande demais não é lido.
- Nada é gravado, movido ou apagado na pasta; o relatório (`--saida`) tem de ficar fora dela. A busca para em 20 000
  arquivos e avisa.
- Teste de estabilidade = o título da análise na saída (`STABPerform` só na entrada não conta).
- Código de saída: 0 mesma função de onda, 1 diferente, 2 para erro de uso (inclusive sem tolerância de energia),
  alvo ilegível, nada para comparar, sem saída compatível com o alvo ou busca cortada no teto sem uma referência que
  partiu do zero.

## Solvente implícito usado de fato

Cada cálculo do ORCA importado (DFT e TD-DFT/CIS) com solvente implícito registra os parâmetros que o programa
**usou**, copiados da saída com a linha como o editor conta (`solvation` na proveniência, `solvente_implicito` no
`manifesto_calculos.csv` e nos portões D e E/F), o nome do arquivo citado uma vez:
`dft.out: CPCM (l. 13) · solvente SOLVENTE-X (l. 21) · TD-DFT não equilíbrio (l. 30) · ε 7.1234 (l. 16) · …`
(valores fictícios).

- Vem do **último** bloco `CPCM SOLVATION MODEL` (numa otimização ele se repete), do título até a linha
  `Overall time for CPCM initialization` ou, sem ela, no máximo 80 linhas: `Epsilon` (constante dielétrica ε),
  `Refrac` (índice de refração n), `Rsolv`, `Epsilon function type` e `Solvent:`. O modelo é `SMD` quando o bloco
  traz `SMD-CDS solvent descriptors`, senão `CPCM`.
- O regime do TD-DFT/CIS vem do último cabeçalho `LR-CPCM (equilibrium)` ou `LR-CPCM (non-equilibrium)`.
- `não lido (motivo)` = o valor não está na saída, nunca um padrão do programa: a linha falta no bloco (o ORCA 5 só
  imprime `Solvent:` com SMD), o valor não é número, o texto tem caractere de controle ou passa de 60 caracteres, a
  saída não traz o bloco embora a entrada peça solvente (`CPCM`, `CPCMC`, `SMD`, `COSMO` ou `%cpcm`; depois de `#`
  não conta) ou o TD-DFT não traz o cabeçalho `LR-CPCM`.
- Cálculo em fase gasosa (sem bloco, sem cabeçalho e sem pedido na entrada): campo vazio.

## Ligar o veredito da estabilidade ao alvo: `polycalc ligar-estabilidade`

O nome da pasta não prova que um teste de estabilidade (`STABPerform`) rodou para o mesmo cálculo que o alvo: uma
pasta renomeada, uma cópia ou um recomeço trocam o nome sem trocar o conteúdo. O comando, **só lendo**, liga o
veredito da análise ao alvo quando três chaves lidas dos arquivos batem:

```bash
polycalc ligar-estabilidade estab/saida.out excitados/saida.out --receita estab/entrada_esperada.inp
polycalc ligar-estabilidade estab/saida.out excitados/saida.out --receita r.inp --tol-A 1e-4 --ignorar MORead
```

- **Entrada**: o eco da entrada na saída da análise (`|  n> ...`) contra a receita (`--receita`, o `.inp` esperado).
  Palavras-chave das linhas `!` como conjunto (ordem, maiúsculas e minúsculas não importam); o resto (blocos `%...`,
  a linha `* xyz carga multiplicidade`) como sequência de palavras: um bloco numa linha ou em várias é o mesmo, e `=`
  vale um espaço. Não contam: comentários (`#`), a geometria (as coordenadas de `* xyz`, o nome do arquivo de
  `* xyzfile`, as coordenadas do `%coords`; a carga e a multiplicidade contam) e os recursos da máquina (`PALn`,
  `%pal`, `%maxcore`). `--ignorar` acrescenta palavras-chave ou blocos (`%nome`) que podem diferir; repita a opção.
- **Geometria**: a última geometria da saída da análise e a do alvo, pelo conteúdo, como `casar-geometria` (mesmos
  átomos na mesma ordem, desvio máximo até `--tol-A`, padrão o mesmo, nunca abaixo do arredondamento impresso), com o
  hash das duas.
- **Versão**: a versão do ORCA impressa (`Program Version`) é a mesma nas duas saídas.
- Chave que **não bate** ou que **falta** (sem eco, sem geometria, sem versão, geometria com poucas casas) deixa o
  veredito **não ligado (sem decisão)**, com o motivo e onde está, como `arquivo:linha` (linhas contadas como o
  editor). A saída tem de trazer a análise e o veredito: `STABPerform` só na entrada não conta.
- A tela mostra o veredito de cada análise (com o reinício do SCF, vale o da última), cada chave e o resultado.
- Código de saída: 0 ligado, 1 alguma chave não bate, 2 chave ou análise faltando ou entrada inválida. Nada é
  gravado, movido ou apagado.

## Geometria de cada célula contra a referência do nível: `polycalc conferir-celulas`

Ao consolidar uma marca ou um valor por célula (sistema × nível × método), a saída que o produziu precisa estar na
geometria combinada para aquele nível. O comando, **só lendo**, compara a geometria de cada saída com a referência
declarada do nível e com as outras cópias da mesma célula, pelo conteúdo (como `casar-geometria`):

```bash
polycalc conferir-celulas manifesto.json
polycalc conferir-celulas manifesto.json --tol-A 1e-4 --saida celulas.csv
```

O manifesto (JSON, guardado com você, fora do repositório) declara a tolerância, a referência de cada nível e as
células. Exemplo com nomes fictícios:

```json
{
  "tol_A": 1e-4,
  "niveis": {"N1": {"referencia": "referencias/N1.xyz"},
             "N2": {"referencia": "referencias/N2_opt.out", "tol_A": 1e-3}},
  "celulas": [
    {"sistema": "S1", "nivel": "N1", "metodo": "M1", "saidas": ["S1/N1/M1/saida.out"], "marca": "estável"},
    {"sistema": "S1", "nivel": "N1", "metodo": "M2", "saidas": ["copia_a/saida.out", "copia_b/saida.out"]}
  ]
}
```

- **Tolerância**: desvio máximo por coordenada, em Å, **sem padrão**. `tol_A` geral no manifesto ou `--tol-A` (que
  troca o geral); o `tol_A` de um nível vale mais que os dois. Nunca fica abaixo do arredondamento das casas
  impressas. Sem tolerância para algum nível declarado, nada é conferido (código 2); um nível fora de `niveis`
  deixa a célula sinalizada por falta de referência.
- **Manifesto**: campo desconhecido, chave repetida no mesmo objeto (dois níveis com o mesmo nome, por exemplo) ou
  JSON malformado é recusado (código 2).
- **Referência**: `.xyz` ou saída do ORCA (vale a última geometria; em bohr, convertida com a constante única).
  Caminhos relativos partem da pasta do manifesto.
- **Cópias**: `saidas` com mais de um arquivo, ou duas entradas com o mesmo sistema, nível e método, são cópias da
  mesma célula. Elas precisam bater com a referência **e entre si**. A marca precisa ser a mesma em todas as
  entradas da célula (ou em nenhuma): marca só em parte das entradas também sinaliza.
- **Falha fechada**: a célula só sai **aceita**, e só então leva a marca, quando tudo bate. Ela sai **sinalizada,
  sem marca**, com todos os motivos, quando:
  - o nível não tem referência declarada, ou a referência não se lê;
  - a célula não tem saída, ou uma saída não se lê (também atalho);
  - uma saída discorda da referência (outros átomos ou outra ordem, desvio acima da tolerância ou impressão grosseira
    demais para decidir);
  - duas cópias discordam entre si ou trazem marcas diferentes.
- A tela e o relatório (`--saida`, CSV, uma linha por célula) mostram a referência usada e o hash dela, o desvio
  máximo contra a referência, o desvio máximo entre as cópias, a tolerância e o motivo. O relatório não sobrescreve
  o manifesto nem um arquivo lido.
- Código de saída: 0 todas aceitas, 1 alguma sinalizada, 2 manifesto inválido. Nada é gravado nas pastas das saídas.

## Prova de término por cálculo: `polycalc manifesto-termino` e `polycalc recontar`

Quando uma série junta cálculos feitos em máquinas diferentes, "N de M terminaram" não deve sair de uma bandeira
solta (o `.polycalc_status`, uma coluna "convergiu"). O manifesto de término guarda, **só lendo**, a prova de cada
cálculo (pasta `<molécula>/<etapa>` de cada pacote):

- a linha literal da saída que prova o término normal, com `arquivo:linha` (linha como o editor conta; a última
  ocorrência), lida só da saída principal da etapa: `xtb.out`, `md.out`, `scan.out` (xtb, `finished run on ...`) e
  `dft.out`, `tddft.out` (ORCA, `****ORCA TERMINATED NORMALLY****`). Uma saída auxiliar completa na mesma pasta
  (`props.out`, `quad.out`, `gxtb_final.out`) não prova nada. DFTB+ e sTDA ficam "sem prova", com o motivo: nada é
  inventado;
- cada `.err`: tamanho, SHA-256 e as últimas linhas;
- o código de saída que o run.sh grava em `.polycalc_exit_code` (pacotes anteriores não têm: "sem prova");
- o SHA-256 de cada arquivo da pasta (links não são seguidos).

Um cálculo conta como terminado só com a linha **e** o código 0; código diferente de 0 é "falhou". Etapa que o run.sh
marcou sem o resultado esperado (`polycalc_no_result.log`) nunca conta. A varredura fora do dímero (o run.sh grava
`.not_applicable`, sai com 0 e não roda o xtb) é "não se aplica": aparece no manifesto, mas fica fora do M. Pasta sem nenhum `<molécula>/<etapa>` (pasta
errada) é erro, não "0 de 0". Os dois comandos saem com 0 quando todos os cálculos têm prova, 1 quando algum ficou sem
prova ou falhou, e 2 com pasta ou manifesto anterior ilegível.

```bash
polycalc manifesto-termino pacote_maquina1 pacote_maquina2 --saida termino.json
polycalc recontar pacote_maquina1 pacote_maquina2 pacote_novo --antes termino.json --saida termino_novo.json
```

`recontar` usa as mesmas funções, com o conjunto como parâmetro, e mostra o antes e o depois: os cálculos que
entraram, saíram, mudaram de veredito ou de arquivos. O manifesto anterior é validado: bandeira `terminou` vazia, ou
verdadeira sem a linha e o código 0, recusa a recontagem (código 2).

**Bandeira vazia é erro.** Numa tabela com colunas de bandeira, `polycalc validar-bandeiras tabela.csv --coluna
convergiu --coluna marcado` aceita só sim/não (também true/false, 1/0); célula vazia ou outro valor sai com
`arquivo:linha` e código 1, em vez de virar "sem bandeira". Coluna de bandeira repetida no cabeçalho também é erro.

## Tempo por cálculo: `polycalc manifesto-tempo`

O custo de uma etapa sai da própria saída do programa, não de uma estimativa. O manifesto de tempo usa as mesmas
pastas do manifesto de término (`<molécula>/<etapa>` de cada pacote) e, **só lendo**, guarda por cálculo:

- o **tempo de parede** de cada execução, com `arquivo:linha` (a última ocorrência): `TOTAL RUN TIME: … days … hours …
  minutes … seconds … msec` do ORCA e o bloco `total:` / `* wall-time: … d, … h, … min, … sec` do xtb. A linha tem
  de ser a linha inteira: um eco no meio do texto não conta. **sTDA (`stda`, `xtb4stda`) e DFTB+ ficam "sem
  tempo"**: o PolyCalc não conhece a linha de tempo total deles e nada é inventado;
- os **núcleos** que o programa diz ter usado (processos MPI do ORCA, `omp threads` do xtb) e os **núcleos
  alocados** pelo computador de cálculo, que o run.sh grava em `.polycalc_cores` com o nome da fonte
  (`SLURM_CPUS_ON_NODE`, `PBS_NP`, `NCPUS` ou `nproc`). O `nproc` é o último recurso: o do GNU obedece a
  `OMP_NUM_THREADS`, então pode dizer o número de threads, e não o alocado;
- a **máquina** (o que a saída imprime ou, sem isso, o `.polycalc_host` do run.sh) e o **programa** com a versão;
- **onde ficaram os temporários** (`.polycalc_tmp`): `POLYCALC_LOCAL_TMP`, `POLYCALC_SCRATCH` ou `etapa` (a pasta).

**Custo e tentativas.** `custo_s` soma todas as execuções do programa: as tentativas da otimização (`xtb_<i>.out`), a
reotimização e a troca recusada (`troca_recusada/`), as execuções auxiliares (pré-otimização, hessiana, propriedades,
teste de sensibilidade) e as das rodadas anteriores da etapa (reinício). Cópia idêntica (mesmo SHA-256, como o
`xtb.out` copiado da última tentativa ou `geometria_anterior/`) conta uma vez. `tentativas` conta as execuções distintas
do cálculo principal.

**Rodadas anteriores.** Uma rodada nova sobrescreve as saídas da anterior. Por isso o run.sh mantém em cada etapa o
diário `.polycalc_runs`, em que só acrescenta: `inicio`, uma linha `saida` por saída nova (SHA-256, arquivo e a linha de
tempo total que o programa imprimiu) e `fim` (código e relógio do run.sh). Uma saída já sobrescrita entra na soma pelo
diário, e o campo `fonte` de cada execução diz se o tempo veio da pasta ou dele. O relógio do run.sh fica em
`relogio_run_sh`, com a situação de cada rodada, e nunca entra no `custo_s`.

Quando se sabe que falta custo, o cálculo fica "tempo parcial", com o motivo: rodada interrompida (por sinal ou sem
`fim`, como numa queda do nó), rodada sem saída registrada, tentativa sem a saída, diário ilegível ou lista de saídas
cortada. Não são custo perdido o código 75 (computador ocupado, o programa não rodou) nem a geometria liberada à mão (a
rodada reaproveita a saída). Máquina, núcleos alocados e temporários são os da última rodada que calculou: uma rodada que
achou o computador ocupado não os troca. O `g98.out` do xtb (lista de modos da hessiana) não é a saída de uma execução e
fica de fora.

Cada cálculo fica "com tempo", "tempo parcial" (alguma saída sem a linha de tempo ou custo que se sabe que falta), "sem tempo" ou "não se aplica"
(varredura fora do dímero, fora da conta). O comando sai com 0 quando todos têm tempo, 1 quando algum ficou parcial ou
sem tempo e 2 com pasta ilegível.

```bash
polycalc manifesto-tempo pacote_maquina1 pacote_maquina2 --saida tempo.json
```

O JSON leva o nome real da máquina e os nomes dos pacotes e das moléculas: revise antes de publicar ou de anexar a um
material suplementar.

**Temporários das etapas curtas no disco local.** Num cálculo de segundos, escrever os temporários no disco de rede
pesa no tempo. Com `POLYCALC_LOCAL_TMP` nas variáveis do perfil do computador de cálculo (`env_exports`, por exemplo
`POLYCALC_LOCAL_TMP=$TMPDIR`; o caminho real fica só na configuração local), a etapa sTDA copia `geom.xyz` para uma
pasta própria nesse disco (nova e só do dono), roda lá e traz tudo de volta para a pasta da etapa, também quando falha; depois apaga a
pasta local e repassa o código. Sem a variável, ou com uma pasta que não existe ou não aceita escrita (aviso no
stderr), a etapa roda na própria pasta, como antes.

## Manuscrito: lista da SI e marcadores vencidos (`polycalc lista-si`, `polycalc marcadores`)

Duas checagens de texto, só de leitura, para Markdown (`.md`), LaTeX (`.tex`) e Word (`.docx`). Nada no documento é
alterado; a lista sai em Markdown ou LaTeX, nunca em `.docx`.

```bash
polycalc lista-si si.docx --principal artigo.docx --saida lista_si.md
polycalc lista-si si.tex --principal artigo.tex --formato tex --saida lista_si.tex
polycalc marcadores artigo.md si.md --raiz projeto/
```

**`lista-si`** monta a lista de conteúdo do material suplementar com os títulos de seção (estilos Título/Heading do
Word, `#` do Markdown, `\section` do LaTeX) e, debaixo de cada um, as legendas de tabela e figura ("Table S1. …",
"Figura S2: …"; no LaTeX, cada `\caption` ganha o número S pela ordem, por tipo). Problemas, com o lugar
(`linha N` ou `parágrafo N`):

- numeração das legendas S repetida, fora de ordem ou com buraco;
- referência sem alvo: "Table S9" sem legenda S9, ou `\ref{rótulo}` sem `\label` em nenhum dos arquivos;
- com `--principal`: legenda da SI que o texto principal nunca cita, e **a última tabela (e figura) citada no texto
  principal tem de ser a última legenda da SI**.

Conta como citação "Table S3", "Tables S2 and S5", "Tabelas S2–S4", "Fig. S1", "Figuras S1, S2 e S3" e, no LaTeX,
`\ref`/`\cref`/`\autoref` com o `\label` da legenda. Cada número da lista precisa do seu S. Comentários do Word e
do LaTeX não contam. Código 0 sem problema, 1 com problema, 2 se um arquivo não pôde ser lido.

**`marcadores`** acha `[vira X quando <condição>]` cuja condição já vale (o trecho devia ter virado X). A condição é
de uma lista fechada, sem expressão livre:

| Condição | Vale quando |
|---|---|
| `contagem("saidas/*.out") != 12` | o número de arquivos que casam com o padrão (`==`, `!=`, `>=`, `<=`, `>`, `<`) |
| `existe("tabelas/final.csv")` | o arquivo ou a pasta existe |
| `data >= 2027-03-01` | a data de hoje (ou `--hoje`) passa a data dada (`==`, `>=`, `<=`, `>`, `<`) |

Caminhos e padrões são relativos a `--raiz` (padrão: a pasta do documento): absoluto, `~`, `..` e barra invertida são
recusados, e link que aponta para fora da raiz não conta. Aspas curvas e ≥ ≤ ≠ do Word valem. Cada marcador sai como
vencido, pendente ou ilegível (fora da sintaxe); código 1 com algum vencido ou ilegível. No Word, os marcadores podem
estar no texto ou nos comentários; no LaTeX, também em comentários `%`.

O `.docx` é lido da memória (`zipfile` + `xml.etree`), só `word/document.xml`, `word/styles.xml` e
`word/comments.xml`. É recusado o arquivo com caminho estranho dentro do zip, parte repetida ou cifrada, parte grande
demais ou com razão de compressão de bomba, e XML com `DOCTYPE`/`ENTITY` ou fora de UTF-8.

## Estágio 7: `polycalc estagio7`

```bash
polycalc estagio7 PRJ-XXXX --saida resultados/ --fonte LED2700K=led_2700k.csv --fonte AM15G=am15g.csv
```

Gera quatro tabelas:

- **`estagio7_espectros.csv`**: espectro alargado em energia (gaussianas, FWHM padrão de 0,40 eV, uma largura só
  para tudo). Traz a banda de menor energia (máximo, início a 10% no lado vermelho, largura), a área entre 380 e
  780 nm do espectro normalizado e o J de cada fonte: J = ∫a(λ)Φ(λ)dλ / ∫Φ(λ)dλ, com Φ = E_λ·λ/hc. Use
  `--fluxo-fotons` se o arquivo já estiver em fótons.
  Ao lado do máximo: o S₁ (`s1_eV`, `s1_nm`, `s1_f`: o estado de menor energia, mesmo escuro), o máximo global
  (`global_max_eV`) e a lista dos máximos locais com ao menos 10% do maior (`local_maxima`: energia e altura relativa,
  do vermelho para o azul). Só contam máximos internos: um espectro que ainda sobe na borda da grade (estado acima de
  7 eV) não tem máximo ali, e as alturas ficam relativas ao maior máximo local interno. `tied_bands` = a segunda maior
  altura chega a `--limiar-empate` × a maior (padrão 0,90): com duas bandas assim, o máximo global (`global_max_eV`)
  pode trocar de banda entre tamanhos; o máximo da banda de menor energia (`band_max_eV`) segue a regra dos 10% e não
  muda por isso. Compare N com N pela mesma banda.
  Distância ao S₁ em todo máximo da curva alargada, em toda linha de toda série (polímero, variante,
  protocolo/geometria, tamanho): `band_max_minus_s1_eV` e `global_max_minus_s1_eV` (máximo − S₁, com sinal) saem
  sempre; `band_max_far_from_s1` e `global_max_far_from_s1` marcam |máximo − S₁| > limite, e `s1_limit_eV` diz qual
  limite marcou. O limite não tem padrão no código: vem de `--limite-s1-eV X` ou, sem a opção, do pacote de padrões
  local (`spectral_flags.s1_distance_limit_eV` no `presets.json`, fora do git); sem nenhum dos dois, a distância sai e
  as bandeiras ficam vazias. A tela do comando diz qual limite valeu e de onde veio.
  Descritor de janela (opcional, sem padrão): `--janela-eV MIN MAX` acrescenta o máximo do espectro alargado dentro
  dessa faixa (`window_max_eV`, `window_max_nm`; empate fica com a menor energia), `window_max_at_edge` quando o
  máximo cai na borda da janela (a banda continua fora dela), a transição dominante na mesma faixa (`dominant_state`,
  `dominant_eV`, `dominant_nm`, `dominant_f`: o estado de maior força do oscilador dentro da janela, não entre todas
  as raízes) e `window_max_minus_s1_eV` (máximo da janela − S₁). Com limite (opção ou pacote, como acima),
  `far_from_s1` marca |máximo da janela − S₁| > limite; sem ele, a coluna fica vazia. A janela e o limite são escolha
  de quem usa.
  A janela é uma só para o espectro e para os estados: bordas incluídas, com a mesma folga de arredondamento (1e-9 eV)
  nos dois. Quase empate: `window_n_maxima` (máximos locais do espectro dentro da janela) e `window_peak_ratio`
  (altura do 2º ÷ altura do 1º; 1,0 = empate; vazio com pico único). Troca de banda entre tamanhos: em cada série
  (polímero, variante, protocolo), `switch_delta_eV` é a variação de (máximo da janela − S₁) em relação ao tamanho
  anterior presente (`switch_prev_n_units`); com `--limiar-troca-eV X`, `band_switch` marca |variação| > X. Sem o
  limiar, a coluna fica vazia; o limiar só vale com a janela.
- **`estagio7_extrapolacao.csv`**: reta em 1/n (n ≥ `--n-min-linear`) e uma forma que satura,
  E∞ + A·exp(−(n − 1)/n₀), lado a lado. A diferença entre as duas é a incerteza. n₀ é buscado numa grade de 0,2
  a 30; quando o melhor n₀ cai no limite da grade, o mínimo do ajuste não foi achado (a série não satura nesse
  intervalo, ou satura já no primeiro n): `saturating_inf` fica vazio e `saturating_note` diz "não determinado" com o
  motivo. `linear_inf_fit_error` e `saturating_inf_fit_error` são o erro do ajuste: o erro-padrão de E∞ pela pseudo-inversa (na
  forma que satura, com n₀ fixo, sem a incerteza do próprio n₀, que entra como parâmetro: s² = RSS/(m − 3), erro só
  com 4 pontos ou mais). Não são a incerteza do limite, que continua sendo a
  diferença entre as duas formas. Ficam vazios quando a matriz do ajuste é mal condicionada (número de
  condição acima de 10⁸) ou não sobra grau de liberdade, para não mostrar um "±" pequeno sem sentido.
- **`estagio7_calibracao.csv`**: E_exp = a + b·E_calc contra o λmax medido (média dos lotes), com leave-one-out,
  IC de 95% por bootstrap, Spearman e o erro sem calibração ao lado.
- **`estagio7_proveniencia.csv`**: um cálculo por linha (os usados nos espectros e nas séries), ligado às outras
  tabelas pelo `run_uid`: versão do PolyCalc que importou e a que gerou a tabela, programa e versão, nível de
  convergência e identidade da estrutura (fórmula esperada × obtida; veja
  [Identidade da estrutura](#identidade-da-estrutura-polycalc-auditar-identidade)). Com alguma `falha`, a CLI avisa.
