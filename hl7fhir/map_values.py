"""OBX: values, documents, reference ranges and flags of a result.

Created On 29 December 2026
"""

from __future__ import annotations

import base64
import re
from decimal import Decimal
from typing import Any

from . import datatypes as dt
from .bundle import Resource
from .parser import Components, Segment, pick, pick_text, unescape
from .vocabulary import INTERPRETATION, V3_INTERPRETATION


def quantity_of(value: Decimal | None, units: Components) -> dict[str, Any]:
    q: dict[str, Any] = {"value": value}
    code, text, system = pick(units, 1), pick_text(units, 2), pick(units, 3).upper()
    if text or code:
        q["unit"] = text or code
    if code and system == "UCUM":  # only claim ucum when the sender says the unit is ucum
        q["system"] = dt.UCUM
        q["code"] = code
    return q


def _value(vtype: str, comps: Components, text: str, units: Components, tz: str) -> tuple[str, Any]:
    """One OBX-5 value as (FHIR element, value). What cannot be understood stays text."""
    value = pick(comps, 1)
    if vtype == "NM":
        # "<0.5" is not a valid nm, but laboratories send it.
        m = re.fullmatch(r"(<=|>=|<|>)?\s*(.+)", value)
        number = dt.parse_number(m.group(2)) if m else None
        if m and number is not None:
            quantity = quantity_of(number, units)
            return "valueQuantity", {**quantity, "comparator": m.group(1)} if m.group(1) else quantity
        return "valueString", text
    if vtype == "SN":
        comparator, first, separator, second = (pick(comps, i) for i in (1, 2, 3, 4))
        n1, n2 = dt.parse_number(first), dt.parse_number(second)
        if separator and n1 is not None and n2 is not None:
            if separator == "-":
                return "valueRange", {"low": quantity_of(n1, units), "high": quantity_of(n2, units)}
            if separator in (":", "/"):
                return "valueRatio", {"numerator": {"value": n1}, "denominator": {"value": n2}}
        if n1 is not None and not separator and comparator in ("", "=", "<", "<=", ">", ">="):
            quantity = quantity_of(n1, units)
            return "valueQuantity", quantity if comparator in ("", "=") else {**quantity, "comparator": comparator}
        return "valueString", "".join(p for p in (comparator, first, separator, second) if p)
    if vtype in ("CE", "CWE", "CNE") and (concept := dt.codeable_concept(comps)):
        return "valueCodeableConcept", concept
    if vtype in ("DT", "TS", "DTM") and (moment := dt.to_fhir_datetime(value, tz)):
        return "valueDateTime", moment
    if vtype == "TM" and (time := dt.to_fhir_time(value)):
        return "valueTime", time
    return "valueString", text


def set_value(obs: Resource, obx: Segment, tz: str) -> bool:
    """Put OBX-5 into the Observation. False if there is no value."""
    if not obx.text(5):
        return False
    vtype, units = obx.get(2).upper(), obx.components(6)
    if vtype in ("", "ST", "TX", "FT"):
        obs["valueString"] = obx.text(5)
        return True
    d = obx.delimiters
    values = [
        _value(vtype, comps, unescape(raw, d).strip(), units, tz)
        for comps, raw in zip(obx.repetitions(5), obx.raw(5).split(d.repetition), strict=True) if raw.strip()
    ]
    if len(values) == 1:
        obs[values[0][0]] = values[0][1]
    else:  # fhir has room for one value, so each becomes a component
        obs["component"] = [{"code": obs["code"], key: value} for key, value in values]
    return True


def read_attachment(obx: Segment) -> dict[str, str] | None:
    """OBX-5 of type ED: source^type^subtype^encoding^data, usually the report as a PDF."""
    comps = obx.components(5)
    kind, subtype, encoding, data = (pick(comps, i).strip() for i in (2, 3, 4, 5))
    data = re.sub(r"\s+", "", data)
    try:
        base64.b64decode(data, validate=True)
    except ValueError:
        return None
    if encoding.lower() != "base64" or not data:
        return None
    types = {"PDF": "application/pdf", "RTF": "application/rtf", "HTML": "text/html", "JPEG": "image/jpeg",
             "TIFF": "image/tiff", "PNG": "image/png", "XML": "application/xml"}
    content_type = types.get(subtype.upper()) or types.get(kind.upper())
    title = pick_text(obx.components(3), 2) or pick(obx.components(3), 1)
    attachment = {"contentType": content_type, "data": data, "title": title}
    return {k: v for k, v in attachment.items() if v}


def map_reference_range(raw: str, units: Components) -> dict[str, Any] | None:
    raw = raw.strip()
    if not raw:
        return None
    number = r"(-?[0-9]+(?:\.[0-9]+)?)"
    if m := re.fullmatch(rf"{number}\s*-\s*{number}", raw):
        return {
            "low": quantity_of(dt.parse_number(m.group(1)), units),
            "high": quantity_of(dt.parse_number(m.group(2)), units),
            "text": raw,
        }
    if m := re.fullmatch(rf"(<=|>=|<|>)\s*{number}", raw):
        side = "high" if m.group(1).startswith("<") else "low"
        return {side: quantity_of(dt.parse_number(m.group(2)), units), "text": raw}
    return {"text": raw}


def map_interpretation(obx: Segment) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for rep in obx.repetitions(8):
        flag = pick(rep, 1).upper()
        if not flag:
            continue
        if flag in INTERPRETATION:
            result.append({"coding": [{"system": V3_INTERPRETATION, "code": flag, "display": INTERPRETATION[flag]}]})
        else:
            result.append({"text": flag})
    return result
