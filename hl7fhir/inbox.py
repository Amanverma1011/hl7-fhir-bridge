"""Messages that were accepted, until they are in the FHIR server.

Stored encrypted, delivered in the order they arrived for each patient, deleted after a while.
What the FHIR server refuses for good is set aside ("dead") so that it does not block the rest.

Created On 29 December 2026
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from importlib import resources
from typing import Any

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import (
    BigInteger,
    Column,
    Connection,
    DateTime,
    Engine,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Row,
    String,
    Table,
    create_engine,
    delete,
    exists,
    func,
    select,
    update,
)
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import SQLAlchemyError

from .config import Settings
from .errors import TemporaryError
from .service import ConversionResult

PENDING, DELIVERED, DEAD = "pending", "delivered", "dead"
metadata = MetaData()
messages = Table(
    "messages", metadata,
    Column("id", BigInteger().with_variant(Integer, "sqlite"), primary_key=True),
    Column("digest", String(64), nullable=False, unique=True),
    Column("partition", String(64), nullable=False),
    Column("message_type", String(20), nullable=False),
    Column("control_id", String(200), nullable=False),
    Column("payload", LargeBinary, nullable=False),
    Column("status", String(10), nullable=False),
    Column("attempts", Integer, nullable=False),
    Column("next_attempt_at", DateTime(timezone=True), nullable=False),
    Column("error", String(300)),
    Column("error_detail", LargeBinary),
    Column("received_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True)),
    Index("ix_messages_pending", "partition", "id", postgresql_where="status = 'pending'"),
    Index("ix_messages_status", "status", "next_attempt_at"),
)


def make_engine(settings: Settings) -> Engine:
    if settings.database_url.startswith("sqlite"):
        return create_engine(settings.database_url, connect_args={"timeout": 30})
    return create_engine(settings.database_url, pool_pre_ping=True, pool_size=settings.workers + 5,
                         connect_args={"connect_timeout": 5})


def migrate(engine: Engine) -> None:
    config = Config()
    config.set_main_option("script_location", str(resources.files("hl7fhir") / "migrations"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


class Inbox:
    def __init__(self, engine: Engine, settings: Settings) -> None:
        self.engine = engine
        self.retention = timedelta(days=settings.retention_days)
        keys = settings.encryption_keys
        self._box = MultiFernet([Fernet(k) for k in keys]) if keys else None
        self._secret = (keys[0] if keys else "development").encode()

    def _seal(self, text: str) -> bytes:
        return self._box.encrypt(text.encode()) if self._box else text.encode()

    def open(self, data: bytes) -> str:
        try:
            return (self._box.decrypt(data) if self._box else data).decode()
        except InvalidToken:
            raise ValueError("cannot decrypt a stored message; is an old key missing in ENCRYPTION_KEYS?") from None

    def add(self, text: str, result: ConversionResult) -> bool:
        """Store a message. False if exactly this message is already here: senders repeat a message
        when the ACK got lost on the way."""
        now = datetime.now(UTC)
        row = {
            "digest": hashlib.sha256(text.encode()).hexdigest(),
            "partition": hmac.new(self._secret, result.patient_key.encode(), "sha256").hexdigest(),
            "message_type": result.message.message_type[:20], "control_id": result.message.control_id[:200],
            "payload": self._seal(text), "status": PENDING, "attempts": 0, "next_attempt_at": now, "received_at": now,
        }
        dialect = postgresql if self.engine.dialect.name == "postgresql" else sqlite
        insert = dialect.insert(messages).values(row).on_conflict_do_nothing().returning(messages.c.id)
        try:
            with self.engine.begin() as connection:
                return connection.execute(insert).first() is not None
        except SQLAlchemyError as exc:
            raise TemporaryError("The message could not be stored, please send it again") from exc

    def claim(self, connection: Connection) -> Row[Any] | None:
        """Lock the next message. A later message of a patient waits for the earlier ones."""
        earlier = messages.alias()
        waiting = exists().where(earlier.c.partition == messages.c.partition, earlier.c.status == PENDING,
                                 earlier.c.id < messages.c.id)
        query = select(messages).where(
            messages.c.status == PENDING, messages.c.next_attempt_at <= datetime.now(UTC), ~waiting,
        ).order_by(messages.c.id).limit(1).with_for_update(skip_locked=True)
        return connection.execute(query).first()

    def finish(self, connection: Connection, row_id: int, status: str, attempts: int, error: str | None = None,
               detail: str | None = None, wait: float = 0) -> None:
        now = datetime.now(UTC)
        connection.execute(update(messages).where(messages.c.id == row_id).values(
            status=status, attempts=attempts, error=error and error[:300],
            error_detail=self._seal(detail) if detail else None, next_attempt_at=now + timedelta(seconds=wait),
            finished_at=None if status == PENDING else now))

    def purge(self) -> int:
        """Delete delivered messages after the retention time. Dead ones stay until somebody decides."""
        old = datetime.now(UTC) - self.retention
        with self.engine.begin() as connection:
            return connection.execute(
                delete(messages).where(messages.c.status == DELIVERED, messages.c.finished_at < old)).rowcount

    def counts(self) -> dict[str, int]:
        with self.engine.connect() as connection:
            rows = connection.execute(select(messages.c.status, func.count()).group_by(messages.c.status)).all()
        return {PENDING: 0, DEAD: 0, DELIVERED: 0} | {status: n for status, n in rows}

    def oldest_pending_seconds(self) -> float:
        with self.engine.connect() as connection:
            oldest = connection.scalar(select(func.min(messages.c.received_at)).where(messages.c.status == PENDING))
        if oldest is None:
            return 0
        return (datetime.now(UTC) - (oldest if oldest.tzinfo else oldest.replace(tzinfo=UTC))).total_seconds()

    def dead(self) -> Sequence[Row[Any]]:
        with self.engine.connect() as connection:
            return connection.execute(select(messages).where(messages.c.status == DEAD).order_by(messages.c.id)).all()

    def replay(self, row_id: int | None = None) -> int:
        """Try dead messages again. An old one cannot overwrite newer data; see delivery."""
        query = update(messages).where(messages.c.status == DEAD).values(
            status=PENDING, attempts=0, next_attempt_at=datetime.now(UTC), finished_at=None)
        with self.engine.begin() as connection:
            return connection.execute(query.where(messages.c.id == row_id) if row_id is not None else query).rowcount

    def discard(self, row_id: int) -> int:
        with self.engine.begin() as connection:
            return connection.execute(
                delete(messages).where(messages.c.id == row_id, messages.c.status == DEAD)).rowcount

    def ping(self) -> None:
        with self.engine.connect() as connection:
            connection.execute(select(messages.c.id).limit(1))
