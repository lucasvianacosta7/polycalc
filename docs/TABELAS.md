# Tabelas versionadas de estruturas e junção validada por InChIKey

## Junção entre tabelas que falha alto (`polycalc estudo tabelas juntar`)

Junta uma tabela de estruturas com uma tabela de alvos **exclusivamente por chave canônica (`InChIKey`)** — nunca por nome:

```bash
polycalc estudo tabelas juntar \
  --estruturas estruturas.csv \
  --alvos alvos.csv \
  --saida conjunto_unido.csv \
  --esperado-sistemas 10 --esperado-linhas 10 \
  --obrigatorio PolimeroA --obrigatorio PolimeroB
```

- **Falha alto** (código `1`, sem gravar saída) se houver:
  - `InChIKey` ausente, malformado ou duplicado;
  - sistemas em estruturas sem par em alvos (a menos que `--permitir-extras-estruturas`);
  - sistemas em alvos sem estrutura correspondente (a menos que `--permitir-extras-alvos`);
  - contagem final de sistemas ou linhas diferente de `--esperado-sistemas` / `--esperado-linhas`;
  - qualquer sistema listado em `--obrigatorio` (por nome ou `InChIKey`) ausente da junção.
- **Diagnóstico contra junção por nome:** quando as duas tabelas trazem coluna de nome, o relatório (`name_join_comparison`) informa quantos sistemas teriam sido perdidos por divergência de grafia no nome (ou unidos erroneamente por colisão de nome) se a junção não usasse `InChIKey`.

## Tabela de estruturas versionada com regressão (`polycalc estudo tabelas versionar` / `comparar`)

Normaliza e valida SMILES, `InChIKey`, cargas formais e radicais, gravando cada versão em pasta própria (`<saida>/<nome>/v1`, `v2`, …) com `structures.csv` e `manifest.json` (com SHA-256), sem nunca sobrescrever versões anteriores:

```bash
polycalc estudo tabelas versionar --csv estruturas_v1.csv --saida tabelas --nome base_polimeros
polycalc estudo tabelas versionar --csv estruturas_v2.csv --saida tabelas --nome base_polimeros \
  --deve-ser-identico PolimeroA --deve-ser-identico PolimeroB
polycalc estudo tabelas comparar --anterior tabelas/base_polimeros/v1/structures.csv \
  --atual tabelas/base_polimeros/v2/structures.csv --falhar-regressao
```

- **Validação química:** reaproveita as checagens de carga formal (incluindo grupos com soma 0, como nitro/zwitteríon) e recusa radicais por padrão (`--permitir-radicais` transforma em aviso). Unidades repetitivas com `[*:1]`/`[*:2]` têm o `InChIKey` calculado sobre o monômero `N=1`.
- **Regressão automática contra a versão anterior:** lista adicionados, removidos, alterados, renomeados (mesmo `InChIKey`, outro nome) e inalterados; se algum sistema marcado em `--deve-ser-identico` mudar, for renomeado ou sumir, a gravação é recusada (a menos que `--permitir-regressao`).
