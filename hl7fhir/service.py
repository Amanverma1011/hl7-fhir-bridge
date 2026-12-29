"""Receive one message: decode, convert, store, and tell the sender what happened.

Created On 5 November 2026
"""

from __future__ import annotations

import logging
import re
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import datatypes as dt
from .ack import build_ack
from .bundle import BundleBuilder, Plan
from .config import Settings
from .errors import BridgeError, HL7ParseError, TemporaryError, UnsupportedMessageError
from .map_admission import map_adt
from .map_results import map_oru
from .observability import RECEIVED
from .parser import Message, parse

logger = logging.getLogger("hl7fhir")

SUPPORTED_EVENTS: dict[str, set[str]] = {
    "ADT": {"A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08", "A11", "A13", "A28", "A31"},
    "ORU": {"R01"},
}
# msh-18, hl7 table 0211. without it: utf-8, or latin-1 if that does not fit.
CHARSETS = {"ASCII": "utf-8", "UNICODE UTF-8": "utf-8", "UTF-8": "utf-8", "UNICODE": "utf-8",
            **{f"8859/{n}": f"iso8859-{n}" for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 15)}}


@dataclass
class ConversionResult:
    message: Message
    bundle: dict[str, Any]
    plans: dict[str, Plan] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)  # names of fields that could not be read
    message_time: str | None = None
    patient_key: str = ""
    identifier_base: str = ""


Sink = Callable[[str, ConversionResult], bool]
"""Stores a message for good. False if it was already there. Raises if it could not be stored."""


@dataclass
class ProcessOutcome:
    ack: str
    ack_code: str
    error: str | None = None
    message_type: str | None = None
    control_id: str | None = None
    temporary: bool = False  # nothing is wrong with the message


def decode_payload(raw: bytes) -> str:
    raw = raw.lstrip(b"\x0b\r\n \t")
    msh = re.split(rb"[\r\n]", raw, maxsplit=1)[0].split(raw[3:4] or b"|")
    declared = msh[17].split(b"~")[0].decode("ascii", "replace").strip().upper() if len(msh) > 17 else ""
    for charset in (CHARSETS.get(declared, "utf-8"), "utf-8"):
        try:
            return raw.decode(charset)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")  # common in older hl7 feeds


def convert(text: str, settings: Settings) -> ConversionResult:
    """Parse an HL7 v2 message and map it to a FHIR R4 transaction Bundle."""
    message = parse(text)
    try:
        processing_id = message.msh.get(11).upper()
        if not processing_id:
            # taking it for production would let a training system in.
            raise HL7ParseError("MSH-11 processing id is required", error_code="101")
        if processing_id not in settings.processing_ids:
            raise UnsupportedMessageError(f"Processing id {processing_id[:3]} is not accepted here", error_code="202")
        events = SUPPORTED_EVENTS.get(message.message_code)
        if events is None:
            raise UnsupportedMessageError(f"Unsupported message type {message.message_code[:7]}", error_code="200")
        if message.trigger_event not in events:
            raise UnsupportedMessageError(f"Unsupported trigger event {message.message_type[:11]}", error_code="201")
        builder = BundleBuilder(message, settings)
        (map_adt if message.message_code == "ADT" else map_oru)(message, builder)
        patient = next(iter(builder.plans.values())).identifier
        return ConversionResult(
            message, builder.build(), builder.plans, builder.warnings,
            dt.to_fhir_instant(message.msh.get(7), builder.tz), f"{patient['system']}|{patient['value']}", builder.base)
    except BridgeError as exc:
        exc.hl7_message = message
        raise


def process_message(text: str, settings: Settings, sink: Sink | None = None) -> ProcessOutcome:
    """Convert and store, and always return an ACK for the sender.

    AA is a promise: from then on the sender forgets the message. So it is only given after `sink`
    has stored it. Logs contain message type, control ID and outcome, never patient data.
    """
    message: Message | None = None
    try:
        try:
            result = convert(text, settings)
            message = result.message
            is_new = sink(text, result) if sink else True
        except BridgeError:
            raise
        except Exception as exc:
            # a message in a shape nobody expected. its content must not get into the log.
            place = traceback.extract_tb(exc.__traceback__)[-1]
            logger.error("message failed: %s at %s:%s", type(exc).__name__, place.name, place.lineno)
            raise BridgeError("The message could not be processed") from exc
    except BridgeError as exc:
        message = message or exc.hl7_message
        RECEIVED.labels(_kind(message), "temporary" if isinstance(exc, TemporaryError) else exc.ack_code).inc()
        outcome = ProcessOutcome(
            ack=build_ack(message, exc.ack_code, settings, str(exc), exc.error_code),
            ack_code=exc.ack_code, error=str(exc), temporary=isinstance(exc, TemporaryError),
            message_type=message.message_type if message else None,
            control_id=message.control_id if message else None,
        )
        logger.warning("refused type=%s control_id=%s ack=%s reason=%s",
                       outcome.message_type, outcome.control_id, outcome.ack_code, outcome.error)
        return outcome

    unread = f"; not understood: {', '.join(result.warnings)}" if result.warnings else ""
    RECEIVED.labels(_kind(message), "AA" if is_new else "repeated").inc()
    logger.info("accepted type=%s control_id=%s new=%s%s", message.message_type, message.control_id, is_new, unread)
    return ProcessOutcome(build_ack(message, "AA", settings, f"Message accepted{unread}"), "AA",
                          message_type=message.message_type, control_id=message.control_id)


def _kind(message: Message | None) -> str:
    """The message type for metrics. Unknown ones share a name: a sender must not be able to create thousands."""
    known = message is not None and message.trigger_event in SUPPORTED_EVENTS.get(message.message_code, ())
    return message.message_type if known and message else "other"
