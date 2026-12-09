# Diagnóstico das falhas e correção automática (E17)

Quando uma etapa falha, o PolyCalc lê as saídas da etapa (`*.out`, `*.err`, `*.log`) e o log do job na raiz do
pacote (`polycalc-<job>.log` do Slurm, `pc-*.o<job>` do PBS, `run.log`), junto com o estado do escalonador. No cluster,
além dos resumos, ele baixa só os logs de erro (`*.err`, `*.log`). O resultado aparece no detalhe da execução.

## O que é corrigido sozinho

Só entra no reenvio automático o que **não muda o resultado convergido**:

| Erro | Correção |
|---|---|
| SCF do ORCA não convergiu | `SlowConv` + `%scf MaxIter 500`; na segunda vez `VerySlowConv`, `MaxIter 1000`, `DIISMaxEq 15`, `directresetfreq 1` |
| ORCA sem memória (`MaxCore`) | metade dos núcleos, o dobro de `%maxcore` (memória total igual) |
| Otimização do ORCA sem convergir | `%geom MaxIter 200` (depois 500) e recomeço de `dft.xyz` |
| Mais processos MPI que núcleos | `nprocs` = núcleos do perfil |
| Otimização do xTB sem convergir | o dobro dos ciclos e recomeço de `xtblast.xyz` |
| SCC do xTB | o dobro das iterações (até 5000) |
| Tempo da fila esgotado | o dobro do walltime (teto de 168 h) |
| Memória do nó (OOM) | `%maxcore` × 0,75 nas etapas do ORCA |
| Falha do nó / preempção | reenvio sem mudança |
| Etapa interrompida por sinal (`POLYCALC_ABORTED`) | reenvio sem mudança (a etapa roda de novo do começo) |
| Mensagem da sua lista para retirar a análise de estabilidade | a etapa roda de novo sem `STABPerform`, a partir da entrada original |

**A escada do SCF só desce por falha de convergência do SCF.** A escada é a sequência de reenvios automáticos com
opções de SCF cada vez mais fortes. Se a mesma etapa também mostra falta de memória,
palavra-chave desconhecida, multiplicidade impossível, disco cheio, programa ausente ou falha de segmentação (ou o log
do job mostra a memória do nó esgotada), o término anormal teve outra causa: o degrau não muda e o reenvio
automático para, com a causa na tela. O degrau usado fica em `auto_keywords` e `auto_blocks`, nos parâmetros do
cálculo importado.

**Retirar a análise de estabilidade exige a mensagem literal.** Em Avançado, no DFT e no TD-DFT, com a análise
ligada, o campo "Retirar a análise de estabilidade quando a saída disser" recebe uma mensagem por linha, copiada da
saída do programa (8 a 200 caracteres cada, até 20; um erro na lista diz o número da linha). Quando uma delas aparece, palavra por palavra e com as mesmas
maiúsculas, no fim das saídas (últimos 256 kB) de uma etapa que falhou, a correção desliga `stability` e recomeça da
entrada original (`restart_from_last`, recomeçar da última geometria, fica falso, mesmo que outra correção da etapa peça a última geometria). A mensagem
achada fica em `stability_dropped_because`, nos parâmetros do cálculo. Se a mesma saída também pede um degrau da
escada do SCF, os dois vão no mesmo reenvio. As correções mudam os parâmetros da etapa, que valem para todas as
moléculas do pacote: a entrada original vale também quando a falha que pede a última geometria é de outra molécula.
O código de saída sozinho nunca retira a análise, e o campo vazio (o padrão) nunca retira nada.

Os campos que você escreve (`extra_keywords`, `extra_blocks`) nunca são alterados: as correções vão em
`auto_keywords`, `auto_blocks` e `restart_from_last`. Cada reenvio fica em `config.corrections` (quando, regras,
mudanças, etapas que rodaram de novo). O reenvio só roda as etapas que falharam; as concluídas são puladas pelo
`run.sh`.

Nada se perde no reenvio: antes de mexer em qualquer arquivo, o PolyCalc copia cada etapa que vai rodar de novo
para `<etapa>/tentativas/AAAA-MM-DD_HHMM_tN/` (no seu computador e no cluster). Os arquivos de dentro mantêm o nome
de sempre (`dft.inp`, `dft.out`, `xtb.out`…), e a etapa continua com os dela, porque a retomada parte da última
geometria. O nome da tentativa aparece em `config.corrections`, na notificação e na lista de reenvios da tela.

Limite: **2 reenvios automáticos por pipeline**. Para desligar, mande `"auto_fix": false` na configuração.

## O que fica com você

Multiplicidade impossível (costuma ser átomo faltando: veja a guarda de valência), palavra-chave desconhecida,
programa não encontrado, disco cheio, parâmetros do sTDA ou arquivos `.skf` ausentes, SCC do DFTB+, falha de
segmentação e qualquer falha sem assinatura conhecida (a tela mostra as últimas linhas).

## Segunda opinião da IA

Opcional, só no clique. Requer `pip install -e ".[ia]"` e uma credencial no ambiente (`ANTHROPIC_API_KEY` ou
`ant auth login`); o PolyCalc não grava a chave. Vão para a API as linhas de evidência de cada diagnóstico e os
parâmetros das etapas com falha. O perfil do cluster não vai. A resposta é só texto: nada é aplicado.
