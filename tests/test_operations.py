"""Settings, queue, worker, logs. With TEST_DATABASE_URL set, the queue tests also run on PostgreSQL.

Created On 29 December 2026
"""

import json
import logging
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from fake_fhir import FakeFhir
from sqlalchemy import select, text, update

from hl7fhir.__main__ import main
from hl7fhir.config import Settings
from hl7fhir.errors import TemporaryError
from hl7fhir.inbox import DEAD, DELIVERED, PENDING, Inbox, make_engine, messages, metadata, migrate
from hl7fhir.service import convert
from hl7fhir.worker import deliver_next, run_worker

DATABASE = os.environ.get("TEST_DATABASE_URL")
KEY = Fernet.generate_key().decode()
SAFE = {
    "environment": "production", "fhir_server_url": "https://fhir.test/fhir",
    "identifier_system_base": "https://ids.hospital.test", "database_url": "postgresql+psycopg://u:p@localhost:1/x",
    "encryption_keys": (KEY,), "api_tokens": ("t" * 32,), "mllp_plaintext": True, "mllp_allowed_peers": ("10.0.0.0/8",),
    "default_timezone": "Asia/Kolkata",
}


# ------------------------------------------------------------------ settings

def test_safe_production_settings_are_accepted():
    assert Settings(**SAFE).production


@pytest.mark.parametrize(("change", "complaint"), [
    ({"fhir_server_url": None}, "FHIR_SERVER_URL"),
    ({"fhir_server_url": "http://fhir.test"}, "FHIR_SERVER_URL"),
    ({"identifier_system_base": Settings().identifier_system_base}, "IDENTIFIER_SYSTEM_BASE"),
    ({"database_url": "sqlite:///x.db"}, "DATABASE_URL"),
    ({"encryption_keys": ()}, "ENCRYPTION_KEYS"),
    ({"api_tokens": ()}, "API_TOKENS"),
    ({"api_tokens": ("short",)}, "API_TOKENS"),
    ({"mllp_plaintext": False}, "MLLP_TLS_CERT"),
    ({"mllp_allowed_peers": ()}, "MLLP_ALLOWED_PEERS"),
    ({"processing_ids": ("P", "T")}, "PROCESSING_IDS"),
    ({"default_timezone": Settings().default_timezone}, "DEFAULT_TIMEZONE"),
])
def test_production_refuses_unsafe_settings(change, complaint):
    with pytest.raises(ValueError, match=complaint):
        Settings(**{**SAFE, **change})


def test_production_with_nothing_set_does_not_start(monkeypatch, capsys):
    monkeypatch.setenv("ENVIRONMENT", "production")
    for command in ("serve-mllp", "serve-api", "worker"):
        assert main([command]) == 1
        assert "not safe for production" in capsys.readouterr().err


def test_secrets_are_not_in_the_text_of_the_settings():
    shown = repr(Settings(**SAFE, fhir_auth_token="hush"))
    assert KEY not in shown and "hush" not in shown and "u:p@" not in shown and "t" * 32 not in shown


# ------------------------------------------------------------------ queue

@pytest.fixture(params=["sqlite", pytest.param("postgresql", marks=pytest.mark.skipif(
    not DATABASE, reason="needs TEST_DATABASE_URL"))])
def inbox(request, tmp_path):
    url = DATABASE if request.param == "postgresql" else f"sqlite:///{tmp_path}/t.db"
    settings = Settings(database_url=url, encryption_keys=(KEY,), workers=4)
    engine = make_engine(settings)
    with engine.begin() as connection:
        for table in ("messages", "alembic_version"):
            connection.execute(text(f"DROP TABLE IF EXISTS {table}"))
    migrate(engine)
    yield Inbox(engine, settings)
    engine.dispose()


@pytest.fixture
def server():
    return FakeFhir()


def admit(patient="X1", number=1, name="Doe"):
    return (f"MSH|^~\\&|S|F|R|F|20261102{number:06d}||ADT^A31|C{patient}{number}|P|2.5.1\r"
            f"PID|1||{patient}^^^H^MR||{name}^J")


def put(inbox, *texts):
    return [inbox.add(t, convert(t, Settings())) for t in texts]


def rows(inbox):
    with inbox.engine.connect() as connection:
        return connection.execute(select(messages).order_by(messages.c.id)).all()


def run_all(inbox, server):
    done = []
    while (status := deliver_next(inbox, server.client(), Settings())) is not None:
        done.append(status)
    return done


def now_again(inbox):
    """Do not wait for the next attempt."""
    with inbox.engine.begin() as connection:
        connection.execute(update(messages).values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1)))


def test_message_is_delivered(inbox, server):
    assert put(inbox, admit()) == [True]
    assert run_all(inbox, server) == [DELIVERED]
    assert server.one("Patient")["name"][0]["family"] == "Doe"
    assert inbox.counts() == {PENDING: 0, DEAD: 0, DELIVERED: 1}


def test_repeated_message_is_stored_once(inbox):
    assert put(inbox, admit(), admit()) == [True, False]
    # some systems start counting again: the same control id with other content is another message.
    assert put(inbox, admit(name="Other")) == [True]


def test_stored_messages_are_encrypted_and_the_key_can_change(inbox):
    put(inbox, admit(name="Sharma"))
    (row,) = rows(inbox)
    assert b"Sharma" not in row.payload and "X1" not in row.partition
    new = Fernet.generate_key().decode()
    assert "Sharma" in Inbox(inbox.engine, Settings(encryption_keys=(new, KEY))).open(row.payload)
    with pytest.raises(ValueError, match="ENCRYPTION_KEYS"):
        Inbox(inbox.engine, Settings(encryption_keys=(new,))).open(row.payload)


def test_outage_keeps_the_message_and_the_order(inbox, server):
    put(inbox, admit(number=1, name="First"), admit(number=2, name="Second"))
    server.answer = httpx.Response(503)
    assert run_all(inbox, server) == [PENDING]  # the second one waits for the first
    server.answer = None
    now_again(inbox)
    assert run_all(inbox, server) == [DELIVERED, DELIVERED]
    assert server.one("Patient")["name"][0]["family"] == "Second"


def test_refused_message_is_set_aside_and_the_rest_goes_on(inbox, server, capsys):
    put(inbox, admit(number=1), admit(number=2), admit("X2"))
    server.answer = httpx.Response(422, text="Doe is not valid")
    assert deliver_next(inbox, server.client(), Settings()) == DEAD
    server.answer = None
    assert run_all(inbox, server) == [DELIVERED, DELIVERED]
    (dead,) = inbox.dead()
    assert "HTTP 422" in dead.error and b"Doe" not in dead.error_detail
    assert inbox.open(dead.error_detail) == "Doe is not valid"
    assert inbox.replay(dead.id) == 1
    assert run_all(inbox, server) == [DELIVERED]


def test_unexpected_error_is_set_aside(inbox, server, monkeypatch, caplog):
    put(inbox, admit(name="Sharma"))

    def broken(*_):
        raise KeyError("Sharma")
    monkeypatch.setattr("hl7fhir.worker.deliver", broken)
    assert run_all(inbox, server) == [DEAD]
    assert "Sharma" not in inbox.dead()[0].error and "Sharma" not in caplog.text


def test_worker_that_dies_loses_nothing(inbox, server):
    put(inbox, admit())
    with pytest.raises(RuntimeError), inbox.engine.begin() as connection:
        assert inbox.claim(connection) is not None
        raise RuntimeError("power cut")
    assert run_all(inbox, server) == [DELIVERED]


def test_many_workers_keep_the_order_of_every_patient(inbox, server):
    if inbox.engine.dialect.name == "sqlite":
        pytest.skip("SQLite is for one worker")
    put(inbox, *(admit(f"P{p}", n, f"N{n}") for n in range(1, 11) for p in range(10)))
    lock, seen, order = threading.Lock(), [], server._transaction

    def record(bundle):
        with lock:
            patient = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Patient")
            seen.append((patient["identifier"][0]["value"], int(patient["name"][0]["family"][1:])))
            return order(bundle)
    server._transaction = record
    stop = threading.Event()
    thread = threading.Thread(target=run_worker, args=(inbox_settings(inbox), inbox, stop, server.client))
    thread.start()
    deadline = time.time() + 30
    while inbox.counts()[PENDING] and time.time() < deadline:
        time.sleep(0.1)
    stop.set()
    thread.join()
    assert len(seen) == 100
    for p in range(10):
        assert [n for patient, n in seen if patient == f"P{p}"] == list(range(1, 11))


def inbox_settings(inbox):
    return Settings(encryption_keys=(KEY,), workers=4)


def test_delivered_messages_are_deleted_after_a_while(inbox, server):
    put(inbox, admit("A"), admit("B"), admit("C"))
    run_all(inbox, server)
    with inbox.engine.begin() as connection:
        old = datetime.now(UTC) - timedelta(days=8)
        ids = [r.id for r in connection.execute(select(messages.c.id).order_by(messages.c.id))]
        connection.execute(update(messages).where(messages.c.id == ids[0]).values(finished_at=old))
        connection.execute(update(messages).where(messages.c.id == ids[1]).values(finished_at=old, status=DEAD))
    assert inbox.purge() == 1
    assert [r.status for r in rows(inbox)] == [DEAD, DELIVERED]
    assert inbox.discard(ids[2]) == 0 and inbox.discard(ids[1]) == 1  # only refused ones can be discarded


def test_age_of_the_oldest_message(inbox):
    assert inbox.oldest_pending_seconds() == 0
    put(inbox, admit())
    assert 0 <= inbox.oldest_pending_seconds() < 30


def test_migrations_match_the_code(inbox):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    migrate(inbox.engine)
    with inbox.engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), metadata) == []


@pytest.mark.skipif(not DATABASE, reason="needs TEST_DATABASE_URL")
def test_several_instances_can_migrate_at_once():
    engine = make_engine(Settings(database_url=DATABASE))
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS messages, alembic_version"))
    command = [sys.executable, "-m", "hl7fhir", "migrate"]
    started = [subprocess.Popen(command, env={**os.environ, "DATABASE_URL": DATABASE}) for _ in range(4)]
    assert [p.wait(timeout=60) for p in started] == [0, 0, 0, 0]


def test_database_down_is_temporary():
    settings = Settings(database_url="postgresql+psycopg://u:p@127.0.0.1:1/x")
    with pytest.raises(TemporaryError):
        put(Inbox(make_engine(settings), settings), admit())


# ------------------------------------------------------------------ command line and logs

def test_commands(monkeypatch, tmp_path, capsys, sample):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/c.db")
    (tmp_path / "a.hl7").write_text(sample("adt_a01.hl7"))
    assert main(["convert", "a.hl7", "--compact"]) == 0
    assert json.loads(capsys.readouterr().out)["resourceType"] == "Bundle"
    assert main(["status"]) == 0 and "0 waiting" in capsys.readouterr().out
    assert main(["dead"]) == 0
    assert main(["replay", "all"]) == 1
    assert main(["worker"]) == 1 and "FHIR_SERVER_URL" in capsys.readouterr().err
    assert main(["new-key"]) == 0 and Fernet(capsys.readouterr().out.strip())


def test_no_patient_data_in_logs(inbox, server, sample, caplog):
    from hl7fhir.service import process_message
    caplog.set_level(logging.DEBUG)
    for name in ("adt_a01.hl7", "oru_r01.hl7"):
        assert process_message(sample(name), Settings(), inbox.add).ack_code == "AA"
    run_all(inbox, server)
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "MSG00001" in logged
    assert not [w for w in ("Sharma", "MRN100234", "Penicillin", "Troponin", "Bengaluru") if w in logged]
