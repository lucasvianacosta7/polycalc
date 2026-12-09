# Checagem de memória e de nó antes do envio

Antes de copiar um pacote para o cluster (`sbatch`/`qsub` ou `nohup`), o PolyCalc confere quatro coisas e **bloqueia o
envio** se alguma falhar. A mesma checagem existe na linha de comando para inputs e scripts feitos à mão.

1. **Memória pedida × RAM do nó.** Para cada input do ORCA: `total = nprocs × (%maxcore + folga por processo)`.
   Passar de 75 % da RAM do nó (limite configurável) bloqueia. Os 75 % já são a folga que o manual do ORCA recomenda
   (`%maxcore` ≈ 75 % da memória física por núcleo); por isso a folga extra começa em 0 MB. Com vários inputs no
   pacote (DFT, TD-DFT), vale o maior.
2. **Input × script de fila.** `%pal nprocs` (ou `! PALn`) não pode passar dos processos reservados
   (`#PBS -l nodes=1:ppn=N`, `ncpus`/`mpiprocs` no `select`, `#SBATCH --ntasks`), e o total não pode passar da
   memória reservada (`#PBS -l mem=`, `pmem=`, `#SBATCH --mem`, `--mem-per-cpu`). Input sem `%maxcore` também
   bloqueia. Núcleos sobrando e script sem memória declarada são só avisos.
3. **Estado dos nós.** Lê a saída de `pbsnodes -a` (Torque/PBS), `sinfo -N -h -o "%N %c %m %T"` ou
   `scontrol show node` (Slurm), ou `free` (máquina avulsa). Nó down, offline, drenado, sem resposta ou em estado
   desconhecido é recusado (na dúvida, não envia), assim como nó da lista de exclusão local e nó com menos núcleos
   que o pedido.
4. **Scratch × espaço livre.** O ORCA grava temporários em disco. O PolyCalc estima quanto, em ordem de grandeza,
   pelo tamanho da base: o número de funções de base N vem da geometria inicial do oligômero e de uma tabela pública
   (Basis Set Exchange, harmônicas esféricas, como o ORCA usa). Uma matriz N × N ocupa 8·N² bytes; o SCF conta 10
   matrizes, as frequências analíticas (`Freq`) mais 3 por coordenada nuclear (9 por átomo) e o TD-DFT mais 10 por
   raiz. No envio pela tela, roda `df -Pk` na pasta do pacote no cluster: espaço livre menor que a estimativa
   bloqueia; menor que o dobro dela é aviso. Se o perfil define `POLYCALC_SCRATCH` (temporários no disco local do nó),
   a pasta do pacote só gera aviso e o `run.sh` confere o disco do nó na hora: sem espaço, o ORCA roda na pasta da
   etapa e o motivo fica em `polycalc_scratch.log`. Métodos com base embutida (os "-3c") e elementos depois do Kr
   ficam sem estimativa, com aviso.

No envio pela tela, o PolyCalc roda o comando de estado dos nós no cluster e exige **pelo menos um nó apto**. O
escalonador ainda escolhe o nó; para fixar um nó, use a linha de comando com `--no` e ajuste o seu script. Se o
cluster não deixar ler o estado dos nós, vale só a coerência input × fila, com aviso no log.

## Configuração local (fora do git)

`$POLYCALC_HOME/checagem_envio.json` (opcional; arquivo malformado bloqueia o envio):

```json
{"limite_ram": 0.75, "folga_mb_por_processo": 0, "nos_excluidos": ["nome-do-no", "prefixo*"], "fator_scratch": 1}
```

`fator_scratch` multiplica a estimativa do scratch (padrão 1); ajuste comparando com o disco que os seus cálculos
usaram de fato.

Nomes aceitam `*` e `?` e valem também para o nome curto (sem domínio).

## Linha de comando

```bash
pbsnodes -a > nos.txt            # ou: sinfo -N -h -o "%N %c %m %T" > nos.txt
polycalc estudo envio checar --entrada dft.inp --fila job.pbs --nos nos.txt [--no NOME] \
    [--limite 0.75] [--folga-mb 0] [--excluidos lista.txt] [--json]
polycalc estudo envio checar --entrada dft.inp --ram-no 64gb   # sem a saída dos nós
```

Código 0 = apto (resumo no stdout); código 1 = envio bloqueado (resumo e motivo no stderr). O resumo traz núcleos,
memória por núcleo, total, % da RAM do nó, limite e nós aptos/recusados.

### Passadas e limite de tempo

Quando o job repete o mesmo cálculo (passadas, por exemplo para conferir repetibilidade), informe quantas e quanto
dura uma:

```bash
polycalc estudo envio checar --entrada dft.inp --fila job.pbs --ram-no 64gb --passadas 3 --tempo-por-passada 02:00:00
polycalc estudo envio checar --entrada dft.inp --fila job.pbs --ram-no 64gb --passadas 3 --saida-referencia dft.out
```

O limite de tempo vem do script de fila (`#PBS -l walltime=` ou `#SBATCH --time`/`-t`; número puro é segundos no PBS
e minutos no Slurm). Se `passadas × tempo de uma passada` passa do limite, o resumo traz um AVISO (não bloqueia).
Sem limite legível no script, ou sem o tempo de uma passada, o aviso diz que não deu para conferir. Com
`--saida-referencia`, o tempo de uma passada é o tempo total impresso na saída (`TOTAL RUN TIME` do ORCA ou o
`wall-time` total do xtb). `--tempo-por-passada` aceita `HH:MM:SS`, `D-HH:MM:SS` ou minutos (número puro, como no
Slurm: `150` = 2h30).
