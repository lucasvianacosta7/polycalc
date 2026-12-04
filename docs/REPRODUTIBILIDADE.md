# Geometria de partida reprodutível entre máquinas

## Por que a semente fixa não basta

A pré-otimização monta o XYZ de partida com o RDKit: o ETKDG embute a unidade (ou o oligômero inteiro) e
o MMFF/UFF minimiza. A semente fixa (`ff.seed`) faz o embedding se repetir **na mesma plataforma**. Em outra
arquitetura, como arm64 e x86_64, os binários compilados do RDKit e das bibliotecas numéricas são outros. Diferenças
mínimas de ponto flutuante mudam o caminho do algoritmo e a mesma semente pode cair em outro confôrmero, com RMSD de
vários Å. Isso acontece mesmo com versões idênticas de RDKit, numpy, Python e PolyCalc, então fixar a versão também
não basta. Sem um registro, um cálculo refeito em outra máquina parte de outra geometria sem que ninguém perceba, e
a diferença aparece depois nos descritores.

## O que o PolyCalc faz

1. **Registro por geometria.** Cada `00_ff/geom.xyz` do pacote ganha um `00_ff/geom_provenance.json` com:
   - as versões de PolyCalc, RDKit, numpy e Python, o sistema e a arquitetura;
   - o campo de força pedido e o usado, a semente, o número de confôrmeros, o índice do confôrmero da unidade, o confôrmero pedido para a série (`unit_conformer_requested`) e se houve troca (`unit_conformer_switched`);
   - o modo de diedro;
   - o SHA-256 das coordenadas e o da unidade.

   O `manifest.json` lista a chave, o hash, a origem (`gerada`, `reconstruida` ou `reutilizada`) e se houve troca de confôrmero de cada oligômero. Na construção por unidades com mesma unidade na série, se algum N não aceitar o confôrmero da série, a geração para por padrão; só prossegue quando `allow_unit_conformer_switch: true` (ou `--permitir-troca-conformero` na CLI), registrando a substituição na proveniência.
2. **Arquivo de geometrias do estudo.** Na primeira vez em que um pacote é gerado, a unidade embutida (coordenadas
   em precisão total) e o XYZ de partida de cada N ficam guardados em `<home>/geometrias/<PRJ-…>/<chave>.json`. A
   chave identifica a receita: o SMILES da unidade com `[*:1]`/`[*:2]` e os parâmetros da pré-otimização (construção,
   campo de força, reserva UFF, diedro, tabela de ligações, mesma unidade na série, confôrmeros, iterações e semente).
3. **Reutilização por padrão.** Ao gerar de novo um pacote com a mesma receita, o PolyCalc:
   - usa o XYZ salvo de cada N que já existe (nada é regerado);
   - para um N novo, monta o oligômero a partir da **unidade salva**, sem novo embedding.

   Toda geometria salva passa de novo pela guarda de valência e pelo portão A antes de virar pacote.
4. **Aviso de divergência.** Com `--regerar-geometrias` (ou `reuse_geometries: false` na configuração), o PolyCalc
   gera de novo e compara com o registro. Se o hash difere e o RMSD, depois do melhor alinhamento, passa de
   0,01 Å, ou se os átomos não batem, o pacote recebe um aviso. O aviso dá o RMSD, a plataforma onde a geometria
   salva nasceu e a atual, e aparece na lista de avisos do pacote na tela. Abaixo de 0,01 Å a diferença é tratada
   como ruído numérico. O registro salvo não é trocado: a referência do estudo continua a primeira.

## Regra do hash

Uma linha por átomo, `"<símbolo> <x> <y> <z>"`, com as coordenadas em Å arredondadas a 4 casas (`%.4f`; `-0.0000`
vira `0.0000`). As linhas são unidas por `\n` e o SHA-256 é calculado sobre o texto em UTF-8. Duas geometrias com o
mesmo hash são iguais até 0,0001 Å em cada coordenada. A ordem dos átomos faz parte do hash.

## Levar um estudo para outra máquina

```bash
# máquina A: gera os pacotes (as geometrias ficam guardadas) e exporta
polycalc estudo pacote ME1 --config config.json --n 1 2 3
polycalc estudo geometrias exportar ME1 --saida geometrias_ME1.json

# máquina B: o mesmo estudo e a mesma configuração; importa e gera
polycalc estudo geometrias importar ME1 geometrias_ME1.json
polycalc estudo pacote ME1 --config config.json --n 1 2 3      # parte das coordenadas da máquina A
polycalc estudo geometrias conferir ME1 caminho/do/pacote      # 0 = todas iguais; 4 = alguma diferente
```

- `importar` só aceita o JSON exportado pelo PolyCalc (nada de pickle ou eval) e só se o arquivo tiver até 50 MB.
  Antes de gravar, confere tudo:
  - o formato e a versão;
  - a chave contra a receita;
  - os símbolos de elementos;
  - as coordenadas, que precisam ser finitas;
  - o hash de cada geometria contra as coordenadas.

  Um link simbólico é recusado. Se o estudo já tiver uma geometria diferente para a mesma receita e o mesmo N, a
  importação inteira é recusada, a menos que se use `--substituir`.
- `conferir` compara cada `00_ff/geom.xyz` do pacote com o arquivo do estudo. Cada oligômero sai como `igual`,
  `quase_igual` (RMSD ≤ 0,01 Å), `divergente`, `sem_registro` ou `sem_geometria`.
- A reutilização vale para a mesma receita. Mudar a semente, o campo de força ou outro parâmetro da pré-otimização
  cria outra receita, com geometrias próprias.

## Derivar de um vizinho já otimizado (corte e extensão rígida)

Para gerar um tamanho `n` a partir de uma geometria já otimizada de `n+1` (corte) ou `n−1` (extensão rígida)
preservando os diedros inter-unidades da série:

```bash
# Corte n+1 → n (remove unidade terminal e tampa com H ou CH3; diedros restantes idênticos)
polycalc estudo geometrias cortar ME1 Polimero --de-n 4 --xyz N4_opt.xyz --saida derivadas

# Extensão rígida n−1 → n (anexa +1 unidade no quadrante anti/syn sem relaxamento solto)
polycalc estudo geometrias estender ME1 Polimero --de-n 3 --xyz N3_opt.xyz --diedro anti --saida derivadas
```

- Cada derivação cria uma subpasta versionada (`<polimero>_N<alvo>_<corte|extensao>_v<k>/`) contendo `geom.xyz` e
  `geom_provenance.json` (com `origem: "corte"` ou `"extensao"`, `parent_sha256` e `parent_n_units`), nunca
  sobrescrevendo versões anteriores.
- Com `--salvar-no-estudo`, a geometria derivada também entra no arquivo do estudo preservando qualquer geometria
  anterior em `previous_oligomers` (e anotando `previous_sha256` na proveniência).

Códigos de saída: os de [`CLI.md`](CLI.md), mais o **4**, que indica uma geometria de partida diferente da salva
(`pacote --regerar-geometrias` ou `geometrias conferir`).
