"""Error types. Each carries the HL7 ACK code, HL7 table 0357 error code and FHIR issue code it maps to.

Error messages never include patient data, so they are safe to log and to return in ACKs.

Created On 5 November 2026
"""

from __future__ import annotations

from typing import Any


class BridgeError(Exception):
    ack_code = "AE"
    error_code = "207"
    issue_code = "exception"

    def __init__(self, message: str, *, error_code: str | None = None) -> None:
        super().__init__(message)
        if error_code:
            self.error_code = error_code
        # set by the converter when the message parsed, so an ack can still echo msh values.
        self.hl7_message: Any = None
        # what the fhir server said. may contain patient data, unlike the message.
        self.detail: str | None = None


class HL7ParseError(BridgeError):
    """The text is not a structurally valid HL7 v2 message."""

    ack_code = "AR"
    error_code = "102"
    issue_code = "structure"


class UnsupportedMessageError(BridgeError):
    """Valid HL7, but a message type or trigger event this bridge does not convert."""

    ack_code = "AR"
    error_code = "200"
    issue_code = "not-supported"


class MappingError(BridgeError):
    """A field required to build valid FHIR resources is missing or invalid."""

    ack_code = "AE"
    error_code = "101"
    issue_code = "required"


class TemporaryError(BridgeError):
    """Nothing is wrong with the message. Try again later."""

    issue_code = "transient"


class DeliveryError(BridgeError):
    """The FHIR server will never accept this message. Somebody has to look at it."""

    issue_code = "processing"


HL7_ERROR_TEXT = {
    "100": "Segment sequence error",
    "101": "Required field missing",
    "102": "Data type error",
    "200": "Unsupported message type",
    "201": "Unsupported event code",
    "202": "Unsupported processing id",
    "207": "Application internal error",
}
