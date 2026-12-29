"""Collects FHIR resources into a transaction Bundle.

Every resource has an identifier made from business data, so sending a message again finds the same
resource. A message is only sure about some of what it mentions, and each entry says which:

- ``MERGE``: an ADT message updates the patient and the visit. Fields it does not have stay.
- ``CREATE``: a laboratory message mentions the patient, the visit and doctors. They are created if
  they do not exist and never changed: its few fields must not replace a full record.
- ``REPLACE``: results, allergies and diagnoses are complete in the message.

Created On 29 December 2026
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from . import datatypes as dt
from .config import Settings
from .parser import Message, Segment
from .vocabulary import PROVENANCE_AGENT

Resource = dict[str, Any]


MERGE, CREATE, REPLACE = "merge", "create", "replace"


_NAMESPACE = uuid.UUID("6f1b2a8e-3c4d-4e5f-9a0b-1c2d3e4f5a6b")


def make_reference(full_url: str) -> dict[str, str]:
    return {"reference": full_url}


@dataclass
class Plan:
    """How an entry is written when the resource already exists on the FHIR server."""

    mode: str
    identifier: dict[str, str]
    clear: tuple[str, ...] = ()  # fields to delete
    only_new: tuple[str, ...] = field(default=())  # fields that are a guess, used only for a new resource


class BundleBuilder:
    """Collects resources into a FHIR transaction Bundle with stable urn:uuid fullUrls."""

    def __init__(self, message: Message, settings: Settings) -> None:
        self.message = message
        self.settings = settings
        self.base = settings.identifier_system_base
        self.tz = dt.message_timezone(message.msh.get(7), settings.default_timezone)
        # order numbers are only unique inside the system that gave them.
        self.sender = dt.slug("/".join(p for p in (message.msh.get(3), message.msh.get(4)) if p))
        self.plans: dict[str, Plan] = {}
        self.warnings: list[str] = []
        self._entries: list[dict[str, Any]] = []
        self._by_key: dict[str, str] = {}

    def warn(self, field_name: str) -> None:
        if field_name not in self.warnings:
            self.warnings.append(field_name)

    def when(self, segment: Segment, n: int) -> str | None:
        value = segment.get(n)
        converted = dt.to_fhir_datetime(value, self.tz)
        if value and not converted:
            self.warn(f"{segment.name}-{n}")
        return converted

    def add(self, resource: Resource, ident: dict[str, Any], mode: str, clear: tuple[str, ...] = (),
            only_new: tuple[str, ...] = ()) -> str:
        rt = resource["resourceType"]
        key = f"{rt}|{ident['system']}|{ident['value']}"
        if key in self._by_key:  # e.g. the same doctor is attending and admitting
            return self._by_key[key]
        # escape what has a meaning in a fhir search, then what has a meaning in an address.
        escaped = re.sub(r"([\\\\,$|])", r"\\\1", ident["value"])
        query = f"identifier={quote(ident['system'], safe=':/.-_~')}|{quote(escaped, safe='.-_~')}"
        request = ({"method": "POST", "url": rt, "ifNoneExist": query} if mode == CREATE
                   else {"method": "PUT", "url": f"{rt}?{query}"})
        full_url = f"urn:uuid:{uuid.uuid5(_NAMESPACE, key)}"
        self._by_key[key] = full_url
        self.plans[full_url] = Plan(mode, {"system": ident["system"], "value": ident["value"]}, clear, only_new)
        self._entries.append({"fullUrl": full_url, "resource": resource, "request": request})
        return full_url

    def has(self, resource_type: str, ident: dict[str, str]) -> bool:
        return f"{resource_type}|{ident['system']}|{ident['value']}" in self._by_key

    def build(self) -> Resource:
        msh = self.message.msh
        now = datetime.now(UTC).isoformat(timespec="seconds")
        sender = "/".join(p for p in (msh.get(3), msh.get(4)) if p) or "unknown sender"
        provenance: Resource = {
            "resourceType": "Provenance",
            "target": [make_reference(e["fullUrl"]) for e in self._entries],
            "recorded": now,
            "agent": [
                {
                    "type": {"coding": [{"system": PROVENANCE_AGENT, "code": "author"}]},
                    "who": {"display": sender},
                },
                {
                    "type": {"coding": [{"system": PROVENANCE_AGENT, "code": "assembler"}]},
                    "who": {"display": "hl7-fhir-bridge"},
                },
            ],
            "entity": [
                {
                    "role": "source",
                    "what": {
                        "identifier": {"system": f"{self.base}/hl7v2-message", "value": self.message.control_id},
                        "display": f"HL7 v2 {self.message.message_type} message {self.message.control_id}",
                    },
                }
            ],
        }
        entries = [*self._entries]
        if entries:
            entries.append({
                "fullUrl": f"urn:uuid:{uuid.uuid5(_NAMESPACE, f'Provenance|{self.sender}|{self.message.control_id}')}",
                "resource": provenance,
                "request": {"method": "POST", "url": "Provenance"},
            })
        return {
            "resourceType": "Bundle",
            "identifier": {"system": f"{self.base}/hl7v2-message", "value": self.message.control_id},
            "type": "transaction",
            "timestamp": dt.to_fhir_instant(msh.get(7), self.tz) or now,
            "entry": entries,
        }
