# Tabelas versionadas de estruturas e junção validada por InChIKey

> **Planilha:** estas tabelas saem byte a byte como entraram, para o SHA-256 conferir. Um nome vindo de fora que
> começa com `=`, `+`, `-` ou `@` pode abrir como fórmula no Excel ou no LibreOffice; abra o CSV pela importação
> de texto, com as colunas como texto.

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

## Limpeza auditada de descritores 2D (`polycalc estudo tabelas limpar-2d`)

```bash
polycalc estudo tabelas limpar-2d --csv descritores.csv --saida limpo.csv --relatorio auditoria.json \
  --correlacao 0.95 --escala-extrema 1e6 --log rdk_Ipc
```

- Remove colunas vazias, incompletas ou constantes registrando o motivo de cada uma.
- Deduplica colunas numericamente idênticas por regra fixa (`rdk_*` antes de `mordred_*`, depois nome mais curto e ordem alfabética).
- Aplica `signed_log1p` apenas às colunas declaradas em `--log` (ou às acima de `--escala-extrema` com `--auto-log`) e lista candidatas de escala extrema.
- Registra posto da matriz e grupos conexos de colunas correlacionadas (`|r| >= limiar`) no JSON de auditoria.

## Congelamento único e reconsolidação parcial (`congelar` e `reconsolidar`)

```bash
polycalc estudo tabelas congelar --descritores limpo.csv --quanticos q.csv \
  --saida congelados --nome dataset_ml --coluna-energia xtb_total_energy_Eh

polycalc estudo tabelas reconsolidar --atual congelados/dataset_ml/v1/frozen.csv \
  --refeitos refeitos.csv --saida lotes --nome lote_ml
```

- **`congelar`:** une descritores 2D e quânticos por `InChIKey` (aplicando regra de menor energia quando há múltiplos candidatos), grava marcas por oligômero (`oligomer_origin`, `oligomer_warning`, `energy_selection_rule`), `column_provenance.json`, `numeric_diff.json` e `manifest.json` com SHA-256 em `v1`, `v2`, … sem sobrescrever. Se qualquer número mudar em relação à versão anterior sem `--permitir-mudanca-numerica`, a gravação é recusada.
- **`reconsolidar`:** substitui apenas os sistemas presentes em `--refeitos`, preservando as linhas antigas substituídas em `v<k>/substituted_previous/replaced_rows.csv` e mantendo intactos os demais sistemas.
- **Robustez na consolidação:** a comparação de grafo em `chem/connectivity.py` e `chem/geometry_check.py` tolera ligações espúrias `O···O` criadas em grupos nitro (triângulo `O–N–O` terminal, sem afetar peróxidos ou quebras reais), e o parser do xTB (`parsers/xtb.py`) interpreta a ocupação omitida do LUMO como `0.0`.
