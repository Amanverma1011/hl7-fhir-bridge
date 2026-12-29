"""Conversions from HL7 v2 data types (TS, CE/CWE, CX, XPN, XAD, XTN, NM) to FHIR R4 data types.

Created On 5 November 2026
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from .parser import Components, pick, pick_text

V2_TABLE = "http://terminology.hl7.org/CodeSystem/v2-{table}"
UCUM = "http://unitsofmeasure.org"

# coding-system names seen in ce/cwe component 3 (hl7 table 0396) → fhir canonical uris.
CODE_SYSTEMS = {
    "LN": "http://loinc.org",
    "LOINC": "http://loinc.org",
    "SCT": "http://snomed.info/sct",
    "SNM": "http://snomed.info/sct",
    "SNOMED": "http://snomed.info/sct",
    "I10": "http://hl7.org/fhir/sid/icd-10",
    "ICD10": "http://hl7.org/fhir/sid/icd-10",
    "I10C": "http://hl7.org/fhir/sid/icd-10-cm",
    "ICD10CM": "http://hl7.org/fhir/sid/icd-10-cm",
    "I9C": "http://hl7.org/fhir/sid/icd-9-cm",
    "RXNORM": "http://www.nlm.nih.gov/research/umls/rxnorm",
    "RXN": "http://www.nlm.nih.gov/research/umls/rxnorm",
    "NDC": "http://hl7.org/fhir/sid/ndc",
    "CPT": "http://www.ama-assn.org/go/cpt",
    "C4": "http://www.ama-assn.org/go/cpt",
    "CVX": "http://hl7.org/fhir/sid/cvx",
    "UCUM": UCUM,
}

_TS = re.compile(
    r"^(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?(?:\.(\d{1,6}))?([+-]\d{4})?$"
)
_OID = re.compile(r"^[0-2](\.\d+)+$")
_OFFSET = re.compile(r"Z|[+-](0\d|1[0-4]):[0-5]\d")


# ----------------------------------------------------------------------------- dates


def check_timezone(name: str) -> None:
    if not _OFFSET.fullmatch(name):
        try:
            ZoneInfo(name)
        except (KeyError, ValueError, OSError):
            raise ValueError("DEFAULT_TIMEZONE must look like +05:30, Z or Asia/Kolkata") from None


def _offset(zone: str, moment: datetime) -> str:
    """The offset of a zone at that moment, so summer time is right."""
    if _OFFSET.fullmatch(zone):
        return zone
    text = moment.replace(tzinfo=ZoneInfo(zone)).strftime("%z")
    return f"{text[:3]}:{text[3:5]}"


def message_timezone(msh7: str, default: str) -> str:
    """HL7: an offset in MSH-7 holds for every time in the message that has none."""
    m = _TS.match(msh7.strip()) if msh7 else None
    return f"{m.group(8)[:3]}:{m.group(8)[3:]}" if m and m.group(8) and to_fhir_datetime(msh7) else default


def to_fhir_datetime(value: str, default_tz: str = "+00:00") -> str | None:
    """HL7 TS/DTM (``YYYY[MM[DD[HH[MM[SS[.S]]]]]][+/-ZZZZ]``) → FHIR dateTime, keeping precision."""
    m = _TS.match(value.strip()) if value else None
    if not m:
        return None
    year, month, day, hour, minute, second, frac, tz = m.groups()
    try:
        moment = datetime(
            int(year), int(month or 1), int(day or 1), int(hour or 0), int(minute or 0), int(second or 0))
    except ValueError:
        return None
    if tz and not (0 <= int(tz[1:3]) <= 14 and 0 <= int(tz[3:5]) <= 59):
        return None
    if month is None:
        return year
    if day is None:
        return f"{year}-{month}"
    date = f"{year}-{month}-{day}"
    if hour is None:
        return date
    out = f"{date}T{hour}:{minute or '00'}:{second or '00'}"
    if frac and second:
        out += f".{frac}"
    return out + (f"{tz[:3]}:{tz[3:]}" if tz else _offset(default_tz, moment))


def to_fhir_date(value: str) -> str | None:
    converted = to_fhir_datetime(value)
    return converted[:10] if converted else None


def to_fhir_instant(value: str, default_tz: str = "+00:00") -> str | None:
    """FHIR instant needs a full time, so date-only HL7 values return None."""
    converted = to_fhir_datetime(value, default_tz)
    return converted if converted and "T" in converted else None


def to_fhir_time(value: str) -> str | None:
    m = re.match(r"^(\d{2})(\d{2})?(\d{2})?", value.strip()) if value else None
    if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59 or int(m.group(3) or 0) > 59:
        return None
    return f"{m.group(1)}:{m.group(2) or '00'}:{m.group(3) or '00'}"


# ----------------------------------------------------------------------------- numbers


def parse_number(raw: str | None) -> Decimal | None:
    """HL7 NM. Decimal keeps the precision the laboratory reported."""
    raw = (raw or "").strip()
    return Decimal(raw) if re.fullmatch(r"[+-]?([0-9]{1,30}\.?[0-9]{0,30}|\.[0-9]{1,30})", raw) else None


# ----------------------------------------------------------------------------- codes


def slug(value: str) -> str:
    """A short name for use in an address. Text it cannot show gets a fingerprint, so that two
    different texts never become the same name."""
    short = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    if not value.strip():
        return "local"
    if re.search(r"[^\x00-\x7f]", value) or not short:
        short = f"{short}-{hashlib.sha256(value.encode()).hexdigest()[:12]}".strip("-")
    return short


def code_system_uri(name: str) -> str | None:
    if not name:
        return None
    key = name.strip().upper()
    if key in CODE_SYSTEMS:
        return CODE_SYSTEMS[key]
    m = re.fullmatch(r"HL7(\d{4})", key)
    if m:
        return V2_TABLE.format(table=m.group(1))
    if name.startswith(("http://", "https://", "urn:")):
        return name
    return None


def coding(code: str, display: str = "", system_name: str = "") -> dict[str, str] | None:
    if not code:
        return None
    result: dict[str, str] = {}
    system = code_system_uri(system_name)
    if system:
        result["system"] = system
    result["code"] = code
    if display:
        result["display"] = display
    return result


def codeable_concept(comps: Components) -> dict[str, Any] | None:
    """CE/CWE: identifier^text^system^alt identifier^alt text^alt system."""
    codings = [
        c
        for offset in (0, 3)
        if (c := coding(pick(comps, 1 + offset), pick_text(comps, 2 + offset), pick(comps, 3 + offset)))
    ]
    text = pick_text(comps, 2) or pick_text(comps, 5)
    if not codings and not text:
        return None
    concept: dict[str, Any] = {}
    if codings:
        concept["coding"] = codings
    if text:
        concept["text"] = text
    return concept


def v2_concept(table: str, code: str, display: str = "") -> dict[str, Any]:
    entry = {"system": V2_TABLE.format(table=table), "code": code}
    if display:
        entry["display"] = display
    return {"coding": [entry]}


# ----------------------------------------------------------------------------- identifiers


def identifier_system(namespace: str, universal_id: str, universal_type: str, base: str, kind: str) -> str:
    """Pick an Identifier.system: the sender's OID/URI when given, else a stable URI under ``base``."""
    if universal_id:
        if universal_type.upper() == "ISO" or _OID.match(universal_id):
            return f"urn:oid:{universal_id}"
        if universal_id.startswith(("http://", "https://", "urn:")):
            return universal_id
    if namespace:
        return f"{base}/{slug(namespace)}/{kind}"
    return f"{base}/{kind}"


def has_authority(comps: Components) -> bool:
    """Does a CX say who gave the number? Without it, two hospitals may both mean their own "1001"."""
    return bool(pick(comps, 4, 1) or pick(comps, 4, 2))


def identifier(comps: Components, base: str, kind: str = "id", authority: str = "") -> dict[str, Any] | None:
    """CX: id^check digit^check scheme^assigning authority (HD)^identifier type code."""
    value = pick(comps, 1)
    if not value:
        return None
    type_code = pick(comps, 5).upper()
    system = identifier_system(
        pick(comps, 4, 1) or authority, pick(comps, 4, 2), pick(comps, 4, 3), base,
        slug(type_code) if type_code else kind,
    )
    result: dict[str, Any] = {}
    if type_code:
        result["type"] = v2_concept("0203", type_code)
    result["system"] = system
    result["value"] = value
    return result
