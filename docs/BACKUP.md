# Backup e restauração

Tudo o que o PolyCalc guarda fica numa pasta só: a de dados (`POLYCALC_HOME`). Sem configurar nada, ela é
`polycalc_data`, na pasta de onde o `polycalc serve` foi aberto; `polycalc serve --home <pasta>` escolhe outra.
Ao abrir, o `polycalc serve` mostra no terminal qual pasta está em uso (`dados: ...`).

## O que há na pasta

| Item | Conteúdo | Precisa de backup? |
|---|---|---|
| `polycalc.sqlite3` (e `-wal`, `-shm`, se existirem) | banco: pesquisadores, projetos, estruturas, cálculos, datasets | **sim** |
| `files/` | arquivos importados | **sim** |
| `pipelines/` | pacotes e resultados trazidos do cluster | **sim** |
| `exports/` | planilhas exportadas | se quiser; dá para exportar de novo |
| `credentials.json` | perfis de cluster (host, usuário, caminho da chave); **nenhuma senha** | sim, para não recadastrar |
| `tools.json`, `notifications.json` | caminhos dos programas e avisos | opcional |
| `backups/` | cópias automáticas do banco, feitas antes de cada migração | sim, enquanto quiser poder voltar |
| `logs/` | registro do programa, sem segredos | não |

A chave SSH em si fica onde você a guardou (em geral `~/.ssh`), fora desta pasta. Ela é sua: faça o backup dela
pelo seu cofre de senhas, não junto com os dados do PolyCalc.

## Backup automático

Antes de atualizar o banco para uma versão nova, o PolyCalc copia o SQLite para
`backups/polycalc-<versão>-<data>.db` (ADR-002). A cópia nunca sobrescreve uma anterior. Ela só existe quando
houve migração; não é um backup diário.

## Backup manual

1. Feche o PolyCalc (Ctrl+C no terminal do `polycalc serve`).
2. Copie a pasta de dados inteira para outro disco (HD externo, pendrive ou pasta de rede do laboratório).
3. Dê ao destino um nome com a data, por exemplo `polycalc_data-2026-11-28`.

Com o PolyCalc fechado, a cópia do arquivo `.sqlite3` é segura. Copiar com o programa aberto pode gerar um banco
incompleto.

Quem usa PostgreSQL (`POLYCALC_DB_URL`) faz o backup do banco com as ferramentas do servidor (`pg_dump`); o
PolyCalc não faz esse backup sozinho.

## Restauração

1. Feche o PolyCalc.
2. Renomeie a pasta de dados atual (por exemplo, `polycalc_data-antes-de-restaurar`). Não apague: se algo der
   errado, é para ela que você volta.
3. Copie o backup para o lugar da pasta de dados, com o nome original.
4. Abra o PolyCalc. Se o backup veio de uma versão mais antiga, ele faz uma cópia de segurança e atualiza o banco.
   Se veio de uma versão **mais nova** que a instalada, ele recusa abrir: instale a versão de onde o backup veio.

Para voltar só o banco a partir de `backups/`: com o PolyCalc fechado, renomeie o `polycalc.sqlite3` atual
**e também** os arquivos `polycalc.sqlite3-wal` e `polycalc.sqlite3-shm`, se existirem; depois copie o `.db`
desejado com o nome `polycalc.sqlite3`. O banco usa WAL: um `-wal` antigo deixado ao lado seria aplicado ao banco
restaurado.

## Esqueceu a senha?

Não há como recuperar a senha (só o resumo dela fica guardado). Quem tem acesso ao terminal define uma nova:

```bash
polycalc user reset-password "Nome do Pesquisador"
```
