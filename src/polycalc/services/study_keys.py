"""Que chave de um arquivo local (CSV, JSON) aponta para um estudo.

Os arquivos da home (grandezas externas, curvas experimentais, séries ocultas) marcam o estudo pelo código ou pelo
uid. O ``uid`` é único; o código, não (qualquer pessoa cria um estudo com o código que quiser). Por isso o código só
vale quando nenhum outro estudo do banco tem o mesmo: com código repetido, a linha não aparece em nenhum dos dois e a
tela avisa para usar o uid.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import object_session
from sqlalchemy.orm.exc import UnmappedInstanceError

from ..db import Project

AMBIGUOUS = ("O código {code} é usado por mais de um estudo: as linhas marcadas com ele nos arquivos locais não "
             "aparecem. Use o identificador do estudo ({uid}) na coluna/chave do estudo.")


def study_keys(project: Project) -> tuple[set[str], str | None]:
    """Chaves aceitas para o estudo e, se o código for repetido, o aviso."""
    keys = {project.uid} if project.uid else set()
    code = project.code
    if not code:
        return keys, None
    try:
        s = object_session(project)
    except UnmappedInstanceError:  # objeto simples, fora do banco (testes de leitura do arquivo): vale o código
        return keys | {code}, None
    if s is None:  # estudo desligado da sessão: sem como conferir, só o uid
        return keys, None
    count = s.scalar(select(func.count()).select_from(Project).where(Project.code == code)) or 0
    if count > 1:
        return keys, AMBIGUOUS.format(code=code, uid=project.uid)
    return keys | {code}, None
