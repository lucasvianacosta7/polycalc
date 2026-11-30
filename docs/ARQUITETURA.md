# Arquitetura e segurança: por onde começar

Página curta para quem chega ao código: o mapa, as decisões principais e a segurança.

## Em uma frase

Monólito Python local (FastAPI + página web sem build) servido em `127.0.0.1`, com SQLite (PostgreSQL opcional) e
migrações Alembic. O cálculo pesado roda fora do processo, em pacotes `run.sh`/`run.ps1` executados neste computador
ou no cluster (SSH + Slurm/PBS), e volta por importação com proveniência.

## Onde está cada coisa

| Pasta (`src/polycalc/`) | O que faz |
|---|---|
| `chem/` | química pura: unidade repetitiva, oligômeros, InChIKey, desenho, capeamento (sem banco, sem I/O) |
| `descriptors/` | RDKit e Mordred |
| `modules/` | catálogo dos módulos computacionais e das dependências de cada um (`registry.py`) |
| `parsers/` | leitura das saídas de xtb, sTDA, ORCA, DFTB+ e MD; espectros, transições, tempos |
| `pipeline/` | etapas e catálogo do ORCA, geração de pacotes (`run.sh`; `run.ps1` em `powershell.py`), execução local e no cluster, diagnóstico de falhas, vigia, e-mail, perfis e credenciais (`environment.py`) |
| `services/` | regras de negócio e transações: estruturas, cálculos, datasets, acesso, usuários, sessões |
| `db/` | modelos e migrações (Alembic, com backup antes no SQLite) |
| `runners/` | tarefas em segundo plano (threads) |
| `api/` | rotas REST e o middleware de segurança (`app.py`) |
| `web/` | telas; só conversam com `/api` |
| `platform.py` | tudo o que depende do sistema operacional |

## Decisões principais

- Capeamento como variante da unidade (completa e capeada com CH3).
- Migrações Alembic com backup automático do SQLite antes de migrar.
- Proteção da API local: só aceita `Host`/`Origin` do próprio computador.
- Catálogo do ORCA versionado (`pipeline/catalogs/orca-6.1.json`).
- Camada de plataforma (`platform.py`) para tudo que depende do sistema operacional.
- Pesquisadores com nome e senha, sessão que expira; credenciais de cluster só na memória da sessão.
- Execução local pelo mesmo `run.sh` do cluster.
- Pipeline, parâmetros e credenciais de cluster: [`PIPELINE.md`](PIPELINE.md). Atualização por tag assinada:
  [`ATUALIZACAO-LAB.md`](ATUALIZACAO-LAB.md).

## Segurança

- **Modelo:** só o próprio computador conversa com o servidor. Cada pesquisador entra com nome e senha,
  e a sessão expira. Projetos privados aparecem só para o dono. A senha do cluster vive só na memória,
  em `pipeline/environment.py`. Há limite de senhas erradas e cabeçalhos de segurança (`api/app.py`).
- **O que não protege:** quem tem acesso à conta do computador lê os arquivos direto. Veja
  [`PRIVACIDADE.md`](PRIVACIDADE.md).
- **Backup:** [`BACKUP.md`](BACKUP.md)
- **Testes de segurança:** `tests/test_security.py`, `test_auth.py`, `test_access.py`, `test_ssh_host_key.py`,
  `test_logs.py` e `test_hardening.py`

## Onde ficam as peças de segurança

- Cofre da sessão (senhas de cluster só na memória): `_SESSION_SECRETS`, em `pipeline/environment.py`.
- SSH: `ParamikoSSH` (senha ou chave com frase digitada na sessão) e `SystemSSH` (`ssh`/`scp` do sistema, só para
  chave sem frase), os dois em `pipeline/environment.py`; servidor desconhecido é recusado.
- Execução local: `pipeline/service.py`, com `platform.py`.
- Atualização: `installer/lab_git.py` (busca e confere tags assinadas, fora das atualizações),
  `installer/supervisor.py` (troca de versão, backup e reversão) e `services/lab_update.py`.

## Ferramentas de qualidade

- Testes: `python -m pytest -q`. Nenhum teste roda cálculo, e o CI falha se encontrar xtb, ORCA ou parecidos.
- Lint: `ruff check src tests installer scripts` (regras em `ruff.toml`).
- Tipos: `mypy` (regras em `mypy.ini`), cobrado em todos os módulos. Se um dia for preciso tolerar um módulo,
  a seção dele diz quantos erros tem, e `python scripts/mypy_catraca.py` falha se ele passar desse número.
- O CI (`.github/workflows/ci.yml`) roda os quatro a cada pull request, com as versões de `requirements-lock.txt`.
