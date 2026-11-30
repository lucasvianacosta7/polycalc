"""Logs sem segredo e jobs órfãos (E00-S03: NFR-SEG-3, NFR-CONF-4; risco R-20).

"""

from __future__ import annotations

import logging
import logging.handlers

import pytest

from polycalc import logs

SECRET = "hunter2-Zq9"
KEY = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nFALSO-de-teste\nQQQQ\n-----END OPENSSH " + "PRIVATE KEY-----"  # partido: não é chave


@pytest.fixture(autouse=True)
def clean_registry():
    logs.clear_secrets()
    yield
    logs.clear_secrets()
    logs.close_logging()


# ---------------------------------------------------------------- unidade


def test_u1_registered_secret_is_masked_everywhere():
    logs.register_secret(SECRET)
    assert logs.mask(f"senha {SECRET} e de novo {SECRET}!") == "senha *** e de novo ***!"


@pytest.mark.parametrize("text", [
    f"conectando password={SECRET} host=x", f'{{"password": "{SECRET}", "user": "ana"}}',
    f"passphrase: {SECRET}", f"SENHA = {SECRET}", f"token={SECRET}",
])
def test_u2_key_value_patterns_are_masked_without_registration(text):
    assert SECRET not in logs.mask(text)
    assert "***" in logs.mask(text)


def test_u3_private_key_block_is_masked():
    out = logs.mask(f"chave carregada:\n{KEY}\nfim")
    assert "BEGIN OPENSSH" not in out and "b3BlbnNz" not in out and out.startswith("chave carregada:") and out.endswith("fim")


def test_u4_formatter_masks_traceback_too():
    logs.register_secret(SECRET)
    handler = logging.Handler()
    formatter = logs.MaskingFormatter("%(message)s")
    try:
        raise RuntimeError(f"falhou com {SECRET}")
    except RuntimeError:
        import sys

        record = logging.LogRecord("polycalc.t", logging.ERROR, __file__, 1, "erro", None, sys.exc_info())
    del handler
    assert SECRET not in formatter.format(record)


def test_u5_configure_logging_rotation_and_idempotence(tmp_path):
    from polycalc.config import load_settings

    settings = load_settings(tmp_path / "home")
    logs.configure_logging(settings)
    logs.configure_logging(settings)
    handlers = [h for h in logging.getLogger("polycalc").handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(handlers) == 1
    assert handlers[0].maxBytes == 5 * 1024 * 1024 and handlers[0].backupCount == 5
    assert (settings.home / "logs").is_dir()


# ---------------------------------------------------------------- bordas


@pytest.mark.parametrize("weak", ["", "ab", "   "])
def test_e1_empty_or_short_secrets_are_not_registered(weak):
    logs.register_secret(weak)
    assert logs.mask("ab ab ab") == "ab ab ab"


def test_e2_secret_with_regex_characters():
    logs.register_secret("a.b*c(d)[e]+?")
    assert logs.mask("x a.b*c(d)[e]+? y") == "x *** y"
    assert logs.mask("axb") == "axb"


# ---------------------------------------------------------------- integração


def test_i1_secret_never_reaches_the_log_file(tmp_path):
    from polycalc.api import create_app
    from polycalc.config import load_settings

    settings = load_settings(tmp_path / "home")
    create_app(settings, hosts={"testserver"})
    logs.register_secret(SECRET)
    log = logging.getLogger("polycalc.teste")
    log.error("conexão recusada com %s", SECRET)
    log.error("detalhe password=outra-senha-123")
    for handler in logging.getLogger("polycalc").handlers:
        handler.flush()
    text = (settings.home / "logs" / "polycalc.log").read_text(encoding="utf-8")
    assert "conexão recusada com ***" in text
    assert SECRET not in text and "outra-senha-123" not in text


def test_i2_orphan_jobs_fail_on_startup(tmp_path):
    from polycalc.api import create_app
    from polycalc.config import load_settings
    from polycalc.db import Database, Job
    from polycalc.db.migrate import ensure_schema

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    with db.session() as s:
        s.add_all([Job(kind="import_folder", status="running"), Job(kind="x", status="queued"),
                   Job(kind="y", status="completed", message="ok")])
    db.engine.dispose()
    app = create_app(settings, hosts={"testserver"})
    with app.state.db.session() as s:
        jobs = {j.kind: j for j in s.query(Job).all()}
    for kind in ("import_folder", "x"):
        assert jobs[kind].status == "failed" and "interrompido: o PolyCalc foi fechado" in jobs[kind].message
        assert jobs[kind].finished_at is not None and jobs[kind].log
    assert jobs["y"].status == "completed" and jobs["y"].message == "ok"


def test_i2_creating_the_app_twice_is_harmless(tmp_path):
    from polycalc.api import create_app
    from polycalc.config import load_settings
    from polycalc.db import Job

    settings = load_settings(tmp_path / "home")
    create_app(settings, hosts={"testserver"})
    app = create_app(settings, hosts={"testserver"})
    with app.state.db.session() as s:
        assert s.query(Job).count() == 0


def test_i3_failing_job_with_secret_in_exception_is_masked_in_db_and_file(tmp_path):
    from polycalc.config import load_settings
    from polycalc.db import Database, Job
    from polycalc.db.migrate import ensure_schema
    from polycalc.runners import InlineRunner

    settings = load_settings(tmp_path / "home")
    db = Database(settings.db_url)
    ensure_schema(settings, db.engine)
    logs.configure_logging(settings)
    logs.register_secret(SECRET)

    def boom(ctx, payload):
        ctx.log(f"conectando com {SECRET}")
        raise RuntimeError(f"login falhou: password={SECRET}")

    uid = InlineRunner(db).submit("teste", boom, {})
    for handler in logging.getLogger("polycalc").handlers:
        handler.flush()
    with db.session() as s:
        job = s.query(Job).filter_by(uid=uid).one()
        stored = f"{job.message} {job.log}"
    assert job.status == "failed" and SECRET not in stored and "***" in stored
    assert SECRET not in (settings.home / "logs" / "polycalc.log").read_text(encoding="utf-8")


def test_i4_profile_password_is_registered_when_saved_or_unlocked(tmp_path):
    from polycalc.config import load_settings
    from polycalc.pipeline import environment as env

    settings = load_settings(tmp_path / "home")
    env.save_profile(settings, {"name": "lab", "host": "h", "username": "u", "password": SECRET})
    assert SECRET not in logs.mask(f"login com {SECRET}")  # registrada ao salvar
    logs.clear_secrets()
    env.unlock("lab", SECRET)  # a credencial da sessão também é registrada para mascarar logs
    assert SECRET not in logs.mask(f"login com {SECRET}")
    env.lock_all()
