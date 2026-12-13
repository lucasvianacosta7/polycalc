# Linha de comando: um estudo inteiro sem abrir a interface

`polycalc estudo` faz pela linha de comando o mesmo fluxo da tela, usando os mesmos serviços: criar o estudo,
importar os polímeros, gerar o pacote de entradas, importar as saídas e exportar a tabela. Serve para scripts e
agentes. Nada aqui pede senha, conecta a um cluster ou roda cálculo: o pacote é gerado para rodar fora
(`bash run.sh` ou a fila do cluster) e a pasta com as saídas volta pelo `importar-saidas`.

Todos os comandos aceitam `--home PASTA` (antes do subcomando: `polycalc estudo --home PASTA criar …`) para
escolher o diretório de dados. Sem ele, vale `POLYCALC_HOME` ou `./polycalc_data`.

## Comandos

| Comando | O que faz |
|---|---|
| `polycalc portao status\|referencia\|esquecer …` | Portão de reprodutibilidade: instala a referência do job 0 (fora do git), mostra o que ela cobre e não cobre e os perfis aprovados, ou tira perfis do registro (veja [`REPRODUTIBILIDADE.md`](REPRODUTIBILIDADE.md#portão-de-reprodutibilidade-job-0-antes-do-primeiro-lote-num-perfil)). |
| `polycalc estudo criar NOME [--codigo C] [--descricao D]` | Cria o estudo. Se já existe um com o mesmo código ou nome, só o localiza (não duplica). |
| `polycalc estudo listar` | Lista os estudos, com código e número de polímeros. |
| `polycalc estudo importar-polimeros ESTUDO arquivo.csv [--n 1 2 3]` | Importa polímeros de um CSV no formato do estágio 0 (`mol_name`, `smiles_F*`, `smiles_T*`). Com `--n`, já gera os oligômeros. |
| `polycalc estudo pacote ESTUDO [--config config.json] [--n 1 2 3] [--variante full] [--nome A]` | Gera uma pasta de entradas por polímero (modo pacote), com `run.sh`, `manifest.json` e as entradas de cada etapa. |
| `polycalc estudo importar-saidas ESTUDO PASTA` | Lê as saídas de um pacote já executado com os parsers do PolyCalc e grava no estudo. |
| `polycalc estudo exportar ESTUDO --saida PASTA [--formato csv\|xlsx\|ambos] [--modulo xtb]` | Exporta a tabela do estudo (dataset) para a pasta indicada, sempre com o `<nome>.sobre.json` (as linhas da aba `sobre` do XLSX). |
| `polycalc estudo geometrias exportar\|importar\|conferir\|cortar\|estender …` | Leva as geometrias de partida do estudo para outra máquina, confere pacotes e deriva `n` por corte de `n+1` ou extensão rígida de `n−1` preservando diedros sem sobrescrever (veja [`REPRODUTIBILIDADE.md`](REPRODUTIBILIDADE.md)). |
| `polycalc estudo tabelas juntar\|versionar\|comparar\|limpar-2d\|congelar\|reconsolidar …` | Junta por InChIKey (falhando alto), versiona estruturas com regressão, limpa descritores 2D com auditoria, congela 2D+quânticos com SHA-256/diff numérico e reconsolida lotes parcialmente (veja [`TABELAS.md`](TABELAS.md)). |
| `polycalc estudo envio checar --entrada X.inp [--fila job.pbs] --nos estado.txt [--no NOME]` | Antes de enviar: memória `nprocs × %maxcore` contra o limite da RAM do nó (75 %), coerência input × script de fila e recusa de nós down/excluídos; código 1 = bloqueado (veja [`CHECAGEM-ENVIO.md`](CHECAGEM-ENVIO.md)). Com `--passadas N` e `--tempo-por-passada` (ou `--saida-referencia`), avisa quando o limite de tempo do job não cobre as passadas. |
| `polycalc estudo andamento-tddft SAIDA.out` | Estado do Davidson do TD-DFT do ORCA (convergiu, não convergiu, interrompido, em andamento; TDA, RPA e tripletos) e, em andamento, uma faixa de iterações e de tempo que faltam (veja [Andamento do TD-DFT](#andamento-do-td-dft-davidson-do-orca)). |
| `polycalc estudo comparar-execucoes A.out B.out [C.out …] [--entrada A.inp --entrada B.inp] [--limite-energia Eh] [--limite-ciclos-scf N]` | Repetibilidade e plataforma: compara cada saída com a primeira, sub-cálculo por sub-cálculo (job e ciclo de otimização), no estado de convergência (SCF do ORCA, SCC do xtb, otimização; do g-xTB só os ciclos) e nas energias em todas as casas impressas. Padrão: energias com todas as casas iguais; diferença de ciclos do SCF só tira o `iguais` (com `--limite-ciclos-scf`, acima do limite reprova). As entradas são comparadas depois de normalizar o fim de linha (CRLF × LF, quebra no fim do arquivo) e tirar a marca BOM. Veredito `iguais`, `dentro dos limites` ou `diferentes` (código 4). |
| `polycalc estudo girar-diedros ENTRADA.xyz --base 0\|1 --diedro a,b,c,d=GRAUS [--diedro …] --saida SAIDA.xyz` | Gira diedros escolhidos de um XYZ pronto até o ângulo pedido, movendo em bloco o lado menor da ligação central, e grava `SAIDA.origem.json` ao lado (veja [Torções de um XYZ pronto](#torções-de-um-xyz-pronto)). |
| `polycalc estudo tabela-torcoes A.xyz [B.xyz …] --base 0\|1 [--saida tabela.csv] [--incluir-laterais] [--comparar [--escolhida a,b,c,d] [--limiar GRAUS] [--faixa-plana GRAUS]]` | CSV das torções entre anéis do esqueleto de cada XYZ: os 4 átomos, φ, \|φ\|, desvio do plano, quadrante e o SHA-256 do arquivo. Com `--comparar`, avisa (código 4) quando dois padrões conformacionais do mesmo oligômero diferem em mais de uma torção (veja [Comparação entre padrões conformacionais](#comparação-entre-padrões-conformacionais)). |
| `polycalc estudo mapa-fragmentos O.xyz --unidade SMILES --base 0\|1 --saida MAPA.json [--por-aneis --conferencia CONF.json]` | Mapa de fragmentos de um oligômero: os átomos de cada unidade repetitiva, pela regra oficial (elo-ponte) ou, se a unidade não casa, pelos sistemas de anéis com uma conferência que concordou (veja [Mapa de fragmentos de um oligômero](#mapa-de-fragmentos-de-um-oligômero)). |
| `polycalc estudo conferir-mapa-aneis O.xyz --unidade SMILES --base 0\|1 --saida CONF.json` | Confere o caminho por sistemas de anéis contra o mapa oficial num XYZ em que os dois saem e grava o resultado (`concorda` ou `discorda`, código 4). |
| `polycalc estudo partida-da-referencia PASTA_DA_VARREDURA --saida PASTA [--pontos N …] [--limite-ramo GRAUS] [--faixa-plana GRAUS] [--constante-forca K]` | Segunda partida de pontos da varredura a partir da geometria de referência, contra a histerese da partida encadeada; sem `--pontos`, os que trocaram de ramo (veja [Segunda partida da varredura](#segunda-partida-da-varredura)). |
| `polycalc casar-geometria ALVO PASTA [--tol-A Å] [--saida rel.csv]` | Acha, pelo conteúdo e não pelo nome, a saída que produziu uma geometria: compara a geometria do `ALVO` (`.xyz` ou última geometria de um `.out` do ORCA) com a de cada `.xyz`/`.out` da `PASTA`, só lendo (veja [Casar geometria pelo conteúdo](#casar-geometria-pelo-conteúdo)). Código 0 = achou, 1 = nenhum casa, 2 = entrada inválida ou busca cortada no teto de arquivos sem nenhum `casa`. |
| `polycalc ligar-estabilidade ESTAB ALVO --receita estab.inp [--tol-A Å] [--ignorar PALAVRA …]` | Liga o veredito da análise de estabilidade do SCF (`ESTAB`) ao cálculo `ALVO` por três chaves lidas do conteúdo, nunca pelo nome da pasta: eco da entrada × receita (sem geometria), geometria (como `casar-geometria`) e versão do ORCA; só lendo (veja [Ligar o veredito da estabilidade ao alvo](PRODUCAO.md#ligar-o-veredito-da-estabilidade-ao-alvo-polycalc-ligar-estabilidade)). Código 0 = ligado, 1 = alguma chave não bate, 2 = chave ou análise faltando, ou entrada inválida. |
| `polycalc conferir-celulas MANIFESTO.json [--tol-A Å] [--saida rel.csv]` | Confere, só lendo, a geometria das saídas de cada célula (sistema × nível × método) contra a referência declarada do nível e entre as cópias, pelo conteúdo; tolerância sem padrão (no manifesto ou `--tol-A`). Falha fechada: sem referência, referência discordante ou cópias discordantes deixam a célula sinalizada, sem marca, com o motivo (veja [Geometria de cada célula contra a referência do nível](PRODUCAO.md#geometria-de-cada-célula-contra-a-referência-do-nível-polycalc-conferir-celulas)). Código 0 = todas aceitas, 1 = alguma sinalizada, 2 = manifesto inválido. |

`ESTUDO` pode ser o código `PRJ-…`, o código curto (`--codigo`) ou o nome exato. Se dois estudos tiverem o mesmo
nome, o comando recusa e pede o `PRJ-…`.

### Andamento do TD-DFT (Davidson do ORCA)

`andamento-tddft SAIDA.out` lê uma saída do ORCA 6, terminada ou ainda sendo escrita (até 1 GB, sem link simbólico),
e mostra o estado do Davidson do TD-DFT: `convergiu` (pelo resíduo ou pelas energias), `não convergiu` ("did not
converge", em geral o limite de iterações), `interrompido` (`error termination` com o bloco aberto) ou `em andamento`.
TDA e RPA são reconhecidos pela linha `Tamm-Dancoff approximation` e pelo título do bloco; com tripletos, são dois
blocos (singletos e tripletos) e o comando diz em qual está. Quem avisa que haverá o bloco dos tripletos é a linha
`Generation of triplets`; sem ela, o 2º bloco só é reconhecido quando aparece, e só vira "tripletos" no fim dele (os
vetores gravados em `.cis3`). Sem nenhum bloco do Davidson, recusa (código 1); com bloco, o código de saída é 0 em
todos os estados (quem precisa do estado lê o `--json`).

O tempo é o `TOTAL` de cada iteração somado (o ORCA não imprime hora nem acumulado e não diz se é tempo de parede ou
de CPU). Em andamento, sai uma faixa de iterações e de tempo que faltam no bloco atual, nunca um número só:

- vetores processados por iteração: o espaço inteiro na iteração 0 e logo depois de uma reconstrução
  (`Rebuilding the expansion space`), o aumento do espaço nas outras;
- custo por vetor: teto pelas iterações ≥ 1, piso incluindo a iteração 0 (que processa 3 × raízes de uma vez);
- iterações que faltam: a queda do log do resíduo e da maior variação de energia nas últimas 4 iterações, até a
  tolerância do cabeçalho (entre resíduo e energia, o mínimo vem da série mais rápida e o máximo da mais lenta):
  o mínimo pela maior queda entre duas iterações seguidas, o máximo pela menor queda ou
  pela tendência (mínimos quadrados) da janela, a mais lenta; cada iteração futura processa um vetor por raiz e, se o
  espaço passar do máximo, a reconstrução entra no custo;
- o `Maximum number of iterations` corta a faixa (e vira o teto quando não há tendência de queda); sem limite e sem
  tendência, sai só o mínimo ("pelo menos N iterações"); acima de 10 000 iterações não há estimativa.

Com uma iteração só ainda não há estimativa. `--json` traz o estado, a última iteração, as tolerâncias e a
estimativa (`faltam_iteracoes`, `faltam_s`, `custo_por_vetor_s`, `reconstrucoes_previstas`, `limite_de_iteracoes`,
`sem_teto`; o máximo é `null` quando `sem_teto` é verdadeiro).

### Comparador de execuções

`comparar-execucoes` lê as saídas do mesmo cálculo e compara cada uma com a primeira, que é a referência. Cada saída é
dividida em sub-cálculos: um por job (`JOB NUMBER`) e, dentro dele, um por ciclo de otimização; sem essas marcas, a
saída inteira é um sub-cálculo só. Em cada sub-cálculo valem o estado de convergência, o número de ciclos do SCF e as
energias como foram impressas. Com os limites padrão, energia diferente em qualquer casa dá `diferentes`, e diferença
só no número de ciclos do SCF dá `dentro dos limites` (nunca `diferentes`, a não ser com `--limite-ciclos-scf`). No
g-xTB, o SCC sai como tabela sem frase de convergência: o número de ciclos é lido, o estado fica "sem registro" (a
tela só o mostra quando o outro lado tem estado). Ciclos lidos numa saída e não na outra dão "não lido" na nota e
`dentro dos limites`, não `iguais`. Contador com mais de 9 algarismos (job, ciclo, ciclos do SCF) não é lido. O
comando só lê os arquivos: não cria a pasta `--home` nem o banco.

### Casar geometria pelo conteúdo

`casar-geometria ALVO PASTA` procura em `PASTA` (todas as subpastas, sem entrar em atalhos) os `.xyz` e as saídas do
ORCA (`.out`) cuja geometria é a do `ALVO`. Nome de arquivo e de pasta não contam. Da saída do ORCA vale a última
geometria (`CARTESIAN COORDINATES (ANGSTROEM)` ou, sem ela, a tabela em bohr, convertida com a constante única de
`polycalc.constants`). Casa quando os átomos são os mesmos e na mesma ordem e o maior desvio de uma coordenada, sem
alinhar, fica dentro da tolerância: `--tol-A` (padrão 1e-5 Å), nunca abaixo da precisão com que os dois arquivos
foram impressos (a média do passo da última casa de cada um): a tolerância efetiva é o maior dos dois. Se essa
média passar de 1e-3 Å (arquivo impresso com poucas casas) e o desvio couber na tolerância efetiva, o arquivo sai
como `precisão insuficiente`, nunca como `casa`; desvio acima da tolerância efetiva é `não casa`. O hash da geometria (`coords_sha256`, 4 casas) sai no
relatório para rastreio; quem decide é o desvio. Cada arquivo sai como `casa`, `não casa`, `outra molécula`
(elementos ou ordem diferentes), `precisão insuficiente` ou `não lida` (com o motivo; número fora da faixa conta como
ilegível). `--saida` grava o CSV fora da pasta procurada. A busca lê no máximo 20 000 arquivos `.xyz`/`.out`; se a
pasta tiver mais, o comando avisa que o resultado não é completo e, sem nenhum `casa`, sai com código 2.

### Torções de um XYZ pronto

Os dois comandos leem um XYZ comum (contagem na 1ª linha, título, uma linha por átomo com símbolo e três
coordenadas em Å; até 10 000 átomos e 16 MB, sem link simbólico) e acham as ligações pelas distâncias (raios
covalentes × 1,2). `--base` é obrigatório: diz se o 1º átomo do arquivo é o 1 ou o 0, nas entradas e nas saídas.
Os ângulos usam a medida de diedro do PolyCalc (convenção do RDKit, graus em (−180°, 180°]). Só leem e gravam
arquivos: não criam a pasta `--home` nem o banco.

`girar-diedros` gira cada `--diedro a,b,c,d=GRAUS` até o ângulo pedido (ex.: `--diedro 5,4,6,10=30`):

- a–b, b–c e c–d têm de estar ligados, e a ligação central b–c não pode estar num anel;
- o lado menor da ligação b–c gira em bloco (empate: o lado de c), e o outro lado não sai do lugar;
- vários `--diedro` giram na ordem dada, cada um numa ligação diferente;
- o arquivo gravado é relido e cada diedro conferido com o alvo (até 0,001°); se a rotação fizer átomos se
  encostarem (ligação nova) ou se afastarem, o comando recusa e não grava nada;
- `SAIDA.origem.json` guarda o SHA-256 da entrada e da saída, a base dos índices e, por diedro, os átomos, a
  ligação, o ângulo antes, o alvo, o ângulo depois e quantos átomos se moveram. O título do XYZ gravado traz o
  SHA-256 da entrada. Saída e origem só são substituídas com `--sobrescrever` e nunca caem em cima da entrada
  (nem pelo mesmo nome com outra caixa ou por link físico); o mesmo vale para a `--saida` da tabela.

O XYZ tem de ter uma geometria só: um 2º quadro (trajetória de otimização) ou qualquer texto depois dos átomos é
recusado. Átomos a menos de 0,5 Å um do outro ou com mais de 16 ligações pela distância também são recusados.

`tabela-torcoes` escreve uma linha por ligação direta entre dois sistemas de anéis (anéis fundidos contam como um
sistema só). Entram as do esqueleto, o caminho mais longo de anel em anel, na ordem do caminho; anéis pendurados fora
dele só entram com `--incluir-laterais` (`parte` = `lateral`). Cadeias sem anel, como alquilas, não entram, e anéis
ligados por uma ponte de átomos fora de anel (como um vinileno) não dão torção: o arquivo sem nenhuma torção é
avisado. Em cada ponta, o átomo do diedro é o vizinho no próprio anel de maior número atômico (empate: menor
índice), como S–C–C–S num bitiofeno. Quando duas pontas do esqueleto empatam no comprimento, fica a de menores
índices. Num trímero com um anel pendurado no anel do meio (uma fenila, por exemplo), os três caminhos têm o mesmo
comprimento e esse anel pode entrar no esqueleto no lugar de uma ponta: use `--incluir-laterais` e confira os
átomos de cada linha.

Colunas, nesta ordem: `arquivo` (só o nome, sem a pasta), `sha256_xyz`, `base_indices`, `parte`, `atomo_a`, `atomo_b`,
`atomo_c`, `atomo_d`, `elementos`, `phi_graus`, `abs_phi_graus`, `desvio_do_plano_graus` (distância ao plano mais
próximo: min(|φ|, 180° − |φ|)) e `quadrante` (`syn` até 90°, `anti` acima, pelo valor impresso). Ângulos com 2
casas. Texto que a planilha leria como fórmula ganha o prefixo `'`, como nas outras tabelas. Sem `--saida`, o CSV
sai no terminal (os avisos vão para o stderr).

#### Comparação entre padrões conformacionais

Dois padrões do mesmo oligômero (todas as junções anti × uma junção syn, por exemplo) só medem o custo de uma torção
se só ela mudar. Com `--comparar`, o 1º XYZ é a referência e cada um dos outros é comparado com ele, torção do
esqueleto por torção do esqueleto (os mesmos quatro átomos). Uma torção **mudou** quando:

- a diferença circular |Δφ|, com Δφ dobrado para (−180°, 180°], passa do limiar (`--limiar`, padrão 30°): +178° →
  −178° dá Δφ = 4°, a mesma geometria;
- ou φ trocou de lado do plano com os dois valores fora da faixa plana (`--faixa-plana`, padrão 5°): perto de 0° ou de
  ±180°, o sinal não conta.

A troca de quadrante (syn ↔ anti) sai só como informação. Com `--escolhida a,b,c,d` (átomos na `--base`; vale a
ligação central b–c), há aviso quando outra torção muda ou quando a própria escolhida não muda, e o aviso diz qual
dos casos é; sem `--escolhida`, o aviso sai quando mais de uma torção muda. O aviso lista as torções que mudaram, os
dois φ e o Δφ, e o código de saída passa a 4; o CSV não muda. Limiar e faixa vêm, nesta ordem, da
opção, do pacote de padrões local (`torsion_patterns` no `presets.json`, fora do git) ou dos padrões genéricos; a
origem sai no aviso e no JSON (`criterio_comparacao`). Com `--json`, cada par vai para `comparacoes`, com as torções
(`delta_graus`, `acima_do_limiar`, `troca_de_sinal`, `troca_de_quadrante`, `escolhida`, `mudou`). Recusa (código 1)
quando os dois arquivos não são o mesmo oligômero na mesma numeração, quando a lista de torções difere (uma ligação
que se formou ou se rompeu pela distância) ou quando a escolhida não é uma torção do esqueleto. `--escolhida`, `--limiar` e `--faixa-plana` sem `--comparar`
também são recusados.

### Mapa de fragmentos de um oligômero

`mapa-fragmentos` diz que átomos de um XYZ pronto (mesmo formato e limites da seção anterior) pertencem a cada
unidade repetitiva. `--unidade` é a string de referência, com `[*:1]` e `[*:2]` (ex.: `[*:1]c1ccc([*:2])s1`), e o
oligômero tem de ter as pontas com H. A regra oficial (elo-ponte):

- a composição do XYZ tem de ser n × unidade + 2 H; senão a unidade não casa;
- a molécula é cortada nas pontes do grafo (ligações fora de anel) em que um dos lados tem a composição de k
  unidades inteiras + 1 H da ponta;
- cada pedaço tem de ter o grafo da unidade (elementos e ligações, sem ordem de ligação): no meio, sem os dois
  `[*]`; nas pontas, com um `[*]` trocado por H. Um pedaço diferente recusa o mapa (nunca sai um mapa aproximado);
- `MAPA.json` traz a regra, a unidade (como digitada e canônica), a base dos índices, o nome e o SHA-256 do XYZ, as
  unidades na ordem da cadeia (começando pela ponta que tem o menor átomo), as pontes cortadas e o `sha256_mapa`
  (SHA-256 do JSON canônico, sem esse campo). Grave o mapa antes do cálculo que vai usá-lo.

Quando a unidade não casa (pontas com outro grupo, por exemplo), o comando recusa e aponta o caminho alternativo:
`--por-aneis --conferencia CONF.json`. Nele, cada sistema de anéis (anéis fundidos contam como um só) é um fragmento,
os átomos fora de anel vão para o sistema mais perto pelo grafo e k sistemas seguidos formam uma unidade. Ele só vale
com uma conferência feita antes por `conferir-mapa-aneis`, num XYZ da mesma unidade em que o mapa oficial sai e com
pelo menos 3 unidades (com menos, não há uma unidade do meio, entre duas junções, e a conferência não testaria nada;
ela é recusada e nada é gravado):

- a conferência faz os dois mapas no mesmo XYZ e dá `concorda` só se k sistemas seguidos são exatamente as unidades
  oficiais e se o caminho por anéis, só com k e a assinatura (os elementos sem H de cada sistema da unidade), refaz
  o mapa oficial. Um átomo a igual distância de dois anéis (um CH₂ entre dois anéis, por exemplo) costuma dar
  `discorda`: qual unidade fica com ele depende do sentido de leitura da cadeia;
- `CONF.json` é gravado nos dois casos, com o resultado, o motivo, os átomos fora do lugar, a assinatura, o SHA-256 do
  XYZ e o `sha256_conferencia`; `discorda` sai com o código 4;
- `mapa-fragmentos --por-aneis` só aceita uma conferência sem alteração (o SHA-256 confere), que concordou e da mesma
  unidade (comparada pela forma canônica). O mapa oficial é tentado primeiro: se ele sai, o caminho por anéis não é
  usado. No caminho por anéis, o sentido de leitura é o que repete a assinatura nos grupos do meio; se os dois
  sentidos a repetem com mapas diferentes, ou nenhum, o comando recusa. O `MAPA.json` cita a conferência (nome,
  SHA-256, SHA-256 do XYZ conferido) e o motivo de o mapa oficial não ter saído. O SHA-256 detecta uma edição sem
  querer, mas não prova quem gravou o arquivo: qualquer pessoa pode editar o JSON e recalcular o hash. O mapa nunca é
  gravado em cima da conferência.

Exemplo com uma molécula fictícia (tiofeno, pontas com metila):

```text
$ polycalc estudo conferir-mapa-aneis ref.xyz --unidade '[*:1]c1ccc([*:2])s1' --base 1 --saida conf.json
Conferência: concorda (conf.json)
3 unidades, 1 sistema de anéis por unidade; assinatura C4S1.
$ polycalc estudo mapa-fragmentos metilas.xyz --unidade '[*:1]c1ccc([*:2])s1' --base 1 --saida mapa.json \
    --por-aneis --conferencia conf.json
Mapa: 4 unidades pelo caminho por sistemas de anéis em mapa.json (índices na base 1).
O mapa oficial não saiu. A composição do XYZ não é n × unidade de referência + 2 H das pontas: … Usada a conferência conf.json.
  unidade 1: 11 átomos
  …
```

Quando a conferência dá `discorda`, a segunda linha é `Motivo: …` e termina com "O caminho por anéis não vale para
esta unidade."

Cadeias sem anel ou com anel pendurado fora do esqueleto não têm caminho por anéis. Os dois comandos só leem e
gravam arquivos: não criam a pasta `--home` nem o banco.

### Segunda partida da varredura

Na varredura relaxada do dímero, cada ponto parte do anterior. Se outra torção do esqueleto troca de ramo no caminho
(veja *Troca de ramo* em [`PRODUCAO.md`](PRODUCAO.md#estágio-2b-varredura-torsional-do-dímero)), ida e volta podem dar
curvas diferentes. `partida-da-referencia` lê a pasta da etapa de varredura de um pacote já executado (`xtbscan.log`,
`dihedral.json` e `dimero.xyz`) e, para cada ponto escolhido, grava em `PASTA/ponto_NNN/`:

- `partida.xyz`: a geometria de referência (`dimero.xyz`) com só o diedro varrido girado até o ângulo medido no
  ponto (rotação rígida, como em `girar-diedros`, conferida no arquivo gravado); as outras torções ficam as da
  referência;
- `restricao.inp`: o bloco `$constrain` do xtb que fixa o diedro nesse ângulo (índices do xtb começam em 1), sem o
  `$scan`;
- `origem.json`: o número do ponto, o motivo (`troca de ramo` ou `escolhido`), os ângulos, o SHA-256 da referência,
  da varredura e da partida, e as outras torções medidas no ponto.

Sem `--pontos`, os pontos são os que trocaram de ramo pelos mesmos critérios da leitura (`--limite-ramo`, padrão 0 =
só a troca de lado do plano; `--faixa-plana`, padrão 5°); os números são os da ordem do `xtbscan.log`, a começar em 1.
Se nenhum trocou, nada é gravado; se mesmo assim há pontos em ramos diferentes entre si (por exemplo, a partida no
plano e pontos dos dois lados), a saída lista esses pontos (`pontos_em_conflito` no `--json`) e pede que você escolha
os de um dos lados com `--pontos`. O comando não roda cálculo: otimize cada `partida.xyz` com o mesmo método e nível da
varredura, usando o xtb com a opção `--input restricao.inp`, e compare a energia com a do ponto encadeado. Recusa link
simbólico, `--saida` igual à pasta da varredura e `ponto_NNN/` já existente sem `--sobrescrever`; com ele, recusa
arquivo de `ponto_NNN/` que seja link simbólico ou o mesmo arquivo de uma entrada, e grava cada arquivo num arquivo
novo e o troca pelo nome, nunca escrevendo através de um link. Tudo é conferido antes de gravar o primeiro ponto: uma recusa não deixa pontos pela metade. A constante de
força da restrição vem do `scan.inp` da pasta (sem ele, 0,5) e vai para `origem.json` com a origem;
`--constante-forca` troca. Só lê e grava arquivos: não cria a pasta `--home` nem o banco.

Exemplo fictício (os pontos e ângulos são ilustrativos):

```text
$ polycalc estudo partida-da-referencia pacote/MOLECULA/07_scan --saida refazer
Varredura: 19 pontos legíveis; trocaram de ramo: 12, 13.
  ponto 12 (troca de ramo): diedro 110.00° → refazer/ponto_012
  ponto 13 (troca de ramo): diedro 120.00° → refazer/ponto_013
Otimize cada partida.xyz com o mesmo método e nível da varredura, usando o xtb com a opção --input restricao.inp.
```

### Configuração do pacote

`--config` recebe um JSON com a mesma forma da configuração da tela (`{"stages": {…}}`). O que não estiver no arquivo
vem dos padrões ativos. Sem `--config`, valem só os padrões ativos: os neutros do repositório ou o pacote do
laboratório instalado com `polycalc presets install` (fora do git). Nos padrões neutros, DFT e TD-DFT não têm
funcional nem base. Então, se essas etapas estiverem ligadas, a escolha tem de vir no `--config` ou no pacote de
padrões; sem ela, o comando recusa e diz o que falta.

Exemplo só com a pré-otimização e o xTB:

```json
{"stages": {"xtb": {"enabled": true}, "stda": {"enabled": false}, "dft": {"enabled": false},
            "tddft": {"enabled": false}, "desc": {"enabled": false}}}
```

`--n` substitui os tamanhos N da configuração.

As geometrias de partida salvas no estudo são reaproveitadas por padrão. `--regerar-geometrias` gera de novo e
compara com elas (código 4 se alguma diferir); veja [`REPRODUTIBILIDADE.md`](REPRODUTIBILIDADE.md). Se a construção
por unidades precisar trocar o confôrmero da série em algum N, o comando para por padrão e só troca com
`--permitir-troca-conformero` (ou `allow_unit_conformer_switch: true` no JSON). Se o SMILES tiver átomos com carga
formal, declare carga e multiplicidade das etapas quânticas no `--config` e confirme com `--carga-declarada` (ou
`charge_declared: true` no JSON); sem a confirmação, o pacote é recusado. Em `importar-saidas`, `--gap-suspeito EV`
(número positivo e finito) ajusta o limite de gap HOMO–LUMO abaixo do qual o xTB é marcado como suspeito sem
descartar; o diagnóstico de birradical segue no limite fixo de 0,3 eV. A importação também roda a validação
geométrica pós-otimização (planaridade de anéis aromáticos/fundidos, variação intra-anel entre vizinhos, contatos
não-ligados curtos, *ring piercing*, grafo contra o SMILES e troca de quadrante `syn`/`anti`), listada em
`avisos_geometria`. Programa com mais de uma versão entre os cálculos do estudo sai em `avisos_versao` e na linha
`VERSÃO:`, que diz o programa e as versões (ex.: `VERSÃO: Versões diferentes do xTB neste estudo: 8.8.8, 9.9.9. …`). Etapa interrompida por sinal, etapa sem
arquivo de resultado ou `run.sh` interrompido viram a linha `PENDENTE:`, que diz o que ficou para refazer e o que
fazer, e os campos `interrompidas`, `sem_resultado` e `pacote_interrompido` (texto ou `null`); nesses casos o
comando sai com o código 3, mesmo sem etapa com falha. Na exportação por oligômero, quebras em `ΔE(n) − ΔE(n−1)` e desvios da tendência `1/n` saem em
`avisos_serie` e nos avisos do dataset.

## Automação

- `--json` em qualquer subcomando imprime um único objeto JSON. Com código 0, 3 ou 4, ele vai para o stdout. Com
  código 1, o stdout fica vazio e o stderr recebe `{"ok": false, "erro": "...", ...}`, com os detalhes do que foi
  recusado. Sem `--json`, vale a mesma regra para o texto.
- Nenhum comando pede nada pelo teclado.
- Códigos de saída:

| Código | Significado |
|---|---|
| 0 | sucesso |
| 1 | recusado ou erro (estudo inexistente, caminho inválido, configuração incompleta, nada importado do CSV, envio bloqueado em `envio checar`) |
| 2 | uso incorreto (opção desconhecida, argumento faltando) |
| 3 | concluído com pendências (linhas do CSV recusadas, pacotes que falharam, etapas importadas com falha, nenhuma etapa concluída, etapa interrompida ou sem resultado, `run.sh` interrompido) |
| 4 | geometria de partida diferente da salva no estudo (`pacote --regerar-geometrias` ou `geometrias conferir`) ou execuções diferentes em `comparar-execucoes` |

## Caminhos aceitos

- **CSV e configuração:** precisam ser arquivos comuns em UTF-8. O limite é de 5 MB para o CSV e de 1 MB para a configuração.
- **Pasta do `importar-saidas`:** precisa ser um pacote do PolyCalc, com `manifest.json`, e o pacote tem de ser do
  estudo informado. Um link simbólico dentro da pasta que aponte para fora dela faz o comando recusar a importação
  inteira, porque os arquivos importados são copiados para a pasta de dados.
- **`--saida` do `exportar`:** precisa ser uma pasta, e é criada se não existir. Arquivos de mesmo nome só são
  substituídos com `--sobrescrever`.

## Exemplo de ponta a ponta

```bash
polycalc estudo criar "Meu estudo" --codigo ME1 --json
polycalc estudo importar-polimeros ME1 polimeros.csv
polycalc estudo pacote ME1 --config config.json --n 1 2 3 --json   # pastas em <home>/pipelines/PIPE-…
# … rodar "bash run.sh" em cada pasta (ou no cluster) e trazer a pasta de volta …
polycalc estudo importar-saidas ME1 caminho/do/pacote/PIPE-xxxx
polycalc estudo exportar ME1 --saida tabelas --formato ambos
```
