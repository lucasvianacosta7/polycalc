# Mudanças

Formato inspirado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/); versões no padrão
[SemVer](https://semver.org/lang/pt-BR/). A versão está em `pyproject.toml`.

## [Não lançado]

Nada ainda.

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
