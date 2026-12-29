"""Deliver stored messages to the FHIR server. Any number of workers may run.

A message stays locked while it is delivered. If the worker dies, the database releases it and
another worker delivers it again, which changes nothing the second time.

Created On 29 December 2026
"""

from __future__ import annotations

import logging
import threading
import time
import traceback
from collections.abc import Callable

from sqlalchemy.exc import SQLAlchemyError

from .config import Settings
from .delivery import deliver
from .errors import BridgeError, TemporaryError
from .fhir_client import FhirClient
from .inbox import DEAD, DELIVERED, PENDING, Inbox
from .observability import DELAY, DELIVERIES, OLDEST, QUEUE
from .service import convert

logger = logging.getLogger("hl7fhir.worker")
IDLE_SECONDS = 0.5
MAX_WAIT_SECONDS = 60
HOUSEKEEPING_SECONDS = 15


def deliver_next(inbox: Inbox, client: FhirClient, settings: Settings) -> str | None:
    """Deliver one message. Returns its new status, or None if there was nothing to do."""
    with inbox.engine.begin() as connection:
        row = inbox.claim(connection)
        if row is None:
            return None
        attempts = row.attempts + 1
        try:
            written = deliver(convert(inbox.open(row.payload), settings), client)
        except TemporaryError as exc:
            wait = min(2.0 ** min(attempts, 10), MAX_WAIT_SECONDS)
            inbox.finish(connection, row.id, PENDING, attempts, str(exc), wait=wait)
            status, note = PENDING, f"{exc}; again in {wait:.0f} s"
        except BridgeError as exc:
            inbox.finish(connection, row.id, DEAD, attempts, str(exc), exc.detail)
            status, note = DEAD, str(exc)
        except Exception as exc:
            place = traceback.extract_tb(exc.__traceback__)[-1]
            note = f"{type(exc).__name__} at {place.name}:{place.lineno}"
            inbox.finish(connection, row.id, DEAD, attempts, note)
            status = DEAD
        else:
            inbox.finish(connection, row.id, DELIVERED, attempts)
            status, note = DELIVERED, f"{written} resources"
            DELAY.observe(time.time() - row.received_at.timestamp())
    DELIVERIES.labels(status).inc()
    logger.log(logging.INFO if status == DELIVERED else logging.WARNING, "message=%s type=%s control_id=%s %s: %s",
               row.id, row.message_type, row.control_id, status, note)
    return status


def run_worker(settings: Settings, inbox: Inbox, stop: threading.Event,
               make_client: Callable[[], FhirClient | None] | None = None) -> None:
    """Work until `stop`. The message in progress is finished first."""
    make_client = make_client or (lambda: FhirClient.from_settings(settings))

    def work() -> None:
        client = make_client()
        assert client is not None
        failures = 0
        while not stop.is_set():
            try:
                status = deliver_next(inbox, client, settings)
            except SQLAlchemyError as exc:
                logger.error("database: %s", type(exc).__name__)
                status = PENDING
            failures = failures + 1 if status == PENDING else 0
            if status is None:
                stop.wait(IDLE_SECONDS)
            elif failures:  # the fhir server is probably down: do not run through the whole queue
                stop.wait(min(2.0 ** min(failures, 5), 30))
        client.close()

    threads = [threading.Thread(target=work, name=f"worker-{n}") for n in range(settings.workers)]
    for thread in threads:
        thread.start()
    while not stop.wait(HOUSEKEEPING_SECONDS):
        try:
            housekeeping(inbox)
        except SQLAlchemyError as exc:
            logger.error("housekeeping: %s", type(exc).__name__)
    for thread in threads:
        thread.join()


def housekeeping(inbox: Inbox) -> None:
    for status, n in inbox.counts().items():
        QUEUE.labels(status).set(n)
    OLDEST.set(inbox.oldest_pending_seconds())
    if n := inbox.purge():
        logger.info("deleted %d delivered messages after the retention time", n)
