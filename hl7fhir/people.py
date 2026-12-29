"""HL7 names (XPN), addresses (XAD) and phone numbers (XTN) in FHIR.

Created On 29 December 2026
"""

from __future__ import annotations

from typing import Any

from .parser import Components, pick

_NAME_USE = {"L": "official", "D": "usual", "M": "maiden", "N": "nickname", "S": "anonymous"}


def human_name(comps: Components) -> dict[str, Any] | None:
    """XPN: family^given^middle^suffix^prefix^degree^name type."""
    family = pick(comps, 1)
    given = [g for g in (pick(comps, 2), pick(comps, 3)) if g]
    suffix, prefix, degree = pick(comps, 4), pick(comps, 5), pick(comps, 6)
    if not family and not given:
        return None
    name: dict[str, Any] = {}
    if use := _NAME_USE.get(pick(comps, 7).upper()):
        name["use"] = use
    if family:
        name["family"] = family
    if given:
        name["given"] = given
    if prefix:
        name["prefix"] = [prefix]
    if suffixes := [s for s in (suffix, degree) if s]:
        name["suffix"] = suffixes
    return name


_ADDRESS_USE = {"H": ("home", None), "B": ("work", None), "O": ("work", None), "C": ("temp", None),
                "BA": ("billing", None), "M": (None, "postal")}


def address(comps: Components) -> dict[str, Any] | None:
    """XAD: street^other designation^city^state^zip^country^address type."""
    lines = [line for line in (pick(comps, 1), pick(comps, 2)) if line]
    city, state, postal, country = pick(comps, 3), pick(comps, 4), pick(comps, 5), pick(comps, 6)
    if not (lines or city or state or postal or country):
        return None
    use, kind = _ADDRESS_USE.get(pick(comps, 7).upper(), (None, None))
    result: dict[str, Any] = {}
    if use:
        result["use"] = use
    if kind:
        result["type"] = kind
    if lines:
        result["line"] = lines
    for key, value in (("city", city), ("state", state), ("postalCode", postal), ("country", country)):
        if value:
            result[key] = value
    return result


_TELECOM_USE = {"PRN": "home", "ORN": "home", "VHN": "home", "WPN": "work", "PRS": "mobile"}


def telecom(comps: Components, default_use: str | None = None) -> dict[str, Any] | None:
    """XTN: number^use code^equipment type^email^country^area^local number."""
    use_code, equipment, email = pick(comps, 2).upper(), pick(comps, 3).upper(), pick(comps, 4)
    if email or use_code == "NET" or equipment in ("INTERNET", "X.400"):
        system, value = "email", email or pick(comps, 1)
    else:
        country, area, local = pick(comps, 5), pick(comps, 6), pick(comps, 7)
        if local:
            value = " ".join(p for p in (f"+{country}" if country else "", area, local) if p)
        else:
            value = pick(comps, 1)
        system = {"FX": "fax", "BP": "pager"}.get(equipment, "phone")
    if not value:
        return None
    result: dict[str, Any] = {"system": system, "value": value}
    use = "mobile" if equipment == "CP" else _TELECOM_USE.get(use_code, default_use)
    if use:
        result["use"] = use
    return result
