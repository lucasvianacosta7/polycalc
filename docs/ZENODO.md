# Arquivamento no Zenodo

O repositório traz os metadados prontos, mas **nada é publicado por ele**: o vínculo GitHub ↔ Zenodo e a
publicação do DOI são feitos à mão pelo dono do repositório.

| Arquivo | Para quê |
|---|---|
| `CITATION.cff` | Citação do software (Citation File Format 1.2.0); o GitHub mostra "Cite this repository". |
| `.zenodo.json` | Metadados que o Zenodo lê a cada release do GitHub; têm prioridade sobre o `CITATION.cff`. |

## Antes de ligar a integração

1. **Licença.** O `pyproject.toml` declara licença proprietária e não há arquivo `LICENSE`. Sem o campo `license`,
   o Zenodo aplica a licença padrão dele aos registros de acesso aberto. Escolha a licença antes, crie o `LICENSE`
   e acrescente o identificador SPDX nos dois arquivos (`license:` no `CITATION.cff`, `"license"` no `.zenodo.json`).
2. **Autoria.** Opcional: ORCID e afiliação de cada autor (`orcid:` e `affiliation:` no `CITATION.cff`;
   `"orcid"` e `"affiliation"` em `creators` no `.zenodo.json`). Nunca e-mail. Os arquivos trazem o autor só com
   iniciais; o nome por extenso pode ser posto no registro do Zenodo, que é editável depois da publicação.
3. **Versão.** `version` nos dois arquivos igual à do `pyproject.toml` (o teste `tests/test_readme_recursos.py`
   falha se divergir) e `date-released` do `CITATION.cff` igual à data da tag.

## Publicar (dono do repositório)

1. Em zenodo.org, entrar com a conta do GitHub e ativar o repositório em *GitHub*.
2. Antes de cada release, rodar `python installer/audit_release.py --tree` com as regras privadas: o que vai
   para o Zenodo fica arquivado para sempre, mesmo que saia do repositório depois.
3. Criar uma release no GitHub a partir de uma tag assinada; o Zenodo arquiva o código e gera o DOI.
4. Acrescentar o DOI ao `CITATION.cff` (`doi:`) e ao README.
