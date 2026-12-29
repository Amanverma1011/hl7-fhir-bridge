"""PID and PV1: the patient, the visit and the doctors.

Created On 29 December 2026
"""

from __future__ import annotations

from typing import Any

from . import datatypes as dt
from . import people
from .bundle import CREATE, MERGE, BundleBuilder, Resource, make_reference
from .errors import MappingError
from .parser import Components, Segment, pick
from .vocabulary import (
    GENDER,
    MARITAL,
    PARTICIPANTS,
    PATIENT_CLASS,
    TRIGGER_STATUS,
    UNDO_DISCHARGE,
    V3_ACT_CODE,
    V3_MARITAL,
    V3_NULL_FLAVOR,
    V3_PARTICIPATION,
)


def map_patient(pid: Segment | None, b: BundleBuilder, mode: str) -> tuple[str, dict[str, str]]:
    """PID → Patient. Returns (fullUrl, primary identifier)."""
    if pid is None:
        raise MappingError("PID segment is required")
    numbers = [(rep, i) for rep in pid.repetitions(3)
               if (i := dt.identifier(rep, b.base, "patient", b.settings.default_authority))]
    if not numbers:
        raise MappingError("PID-3 (patient identifier list) is required")
    if b.settings.production and not b.settings.default_authority and not all(dt.has_authority(r) for r, _ in numbers):
        raise MappingError("PID-3 does not say who gave the number, and DEFAULT_AUTHORITY is not set")
    identifiers = [i for _, i in numbers]
    primary = next(
        (i for i in identifiers if i.get("type", {}).get("coding", [{}])[0].get("code") == "MR"), identifiers[0]
    )

    patient: Resource = {"resourceType": "Patient", "identifier": identifiers, "active": True}
    if names := [n for rep in pid.repetitions(5) if (n := people.human_name(rep))]:
        patient["name"] = names
    phones = [t for rep in pid.repetitions(13) if (t := people.telecom(rep))]
    phones += [t for rep in pid.repetitions(14) if (t := people.telecom(rep, default_use="work"))]
    if phones:
        patient["telecom"] = phones
    if gender := GENDER.get(pid.get(8).upper()):
        patient["gender"] = gender
    if birth := dt.to_fhir_date(pid.get(7)):
        patient["birthDate"] = birth
    elif pid.get(7):
        b.warn("PID-7")
    death, indicator = b.when(pid, 29), pid.get(30).upper()
    if death:
        patient["deceasedDateTime"] = death
    elif indicator in ("Y", "N"):
        patient["deceasedBoolean"] = indicator == "Y"
    if addresses := [a for rep in pid.repetitions(11) if (a := people.address(rep))]:
        patient["address"] = addresses
    if marital := MARITAL.get(pid.get(16).upper()):
        system = V3_NULL_FLAVOR if marital == "UNK" else V3_MARITAL
        patient["maritalStatus"] = {"coding": [{"system": system, "code": marital}]}
    fields = {5: "name", 7: "birthDate", 8: "gender", 11: "address", 13: "telecom", 16: "maritalStatus"}
    clear = tuple(name for n, name in fields.items() if pid.is_null(n) and name not in patient)
    return b.add(patient, primary, mode, clear), primary


def patient_scope(primary: dict[str, str]) -> str:
    """The patient's number together with who gave it: other hospitals use the same numbers."""
    return f"{dt.slug(primary['system'].split('://')[-1])}/{primary['value']}"


def map_practitioner(comps: Components, b: BundleBuilder) -> dict[str, str] | None:
    """XCN: id^family^given^middle^suffix^prefix^degree^source table^assigning authority.

    Returns a reference. Without an id it is only a name: a new Practitioner each time would fill
    the server with copies.
    """
    value, family = pick(comps, 1), pick(comps, 2)
    if not value:
        display = " ".join(p for p in (pick(comps, 6), pick(comps, 3), family) if p)
        return {"display": display} if display else None
    authority = pick(comps, 9, 1) or b.settings.default_authority or b.sender
    system = dt.identifier_system(authority, pick(comps, 9, 2), pick(comps, 9, 3), b.base, "practitioner")
    ident = {"system": system, "value": value}
    practitioner: Resource = {"resourceType": "Practitioner", "identifier": [ident]}
    name: dict[str, Any] = {}
    if family:
        name["family"] = family
    if given := [g for g in (pick(comps, 3), pick(comps, 4)) if g]:
        name["given"] = given
    if prefix := pick(comps, 6):
        name["prefix"] = [prefix]
    if suffix := [s for s in (pick(comps, 5), pick(comps, 7)) if s]:
        name["suffix"] = suffix
    if name:
        practitioner["name"] = [name]
    return make_reference(b.add(practitioner, ident, CREATE))


def map_encounter(
    pv1: Segment | None, pid: Segment, b: BundleBuilder, patient_ref: str, patient: dict[str, str], trigger: str
) -> tuple[str | None, str | None]:
    """PV1 → Encounter (+ Practitioners). Returns (fullUrl, a name for the visit unique across hospitals)."""
    if pv1 is None:
        return None, None
    laboratory = trigger == "R01"
    start, end = b.when(pv1, 44), b.when(pv1, 45)
    authority = b.settings.default_authority
    number = pv1.components(19) if pv1.get(19) else pid.components(18)
    visit = dt.identifier(number, b.base, "visit", authority)
    if visit and not authority and not dt.has_authority(number):
        # nobody says whose number it is, but together with the patient it is unique.
        visit = {"system": f"{b.base}/encounter", "value": f"{patient_scope(patient)}/{visit['value']}"}
    if visit is None:
        if laboratory:
            return None, None  # nothing says which visit it was
        # without a number: the admission time of this patient, or else this message.
        visit = {"system": f"{b.base}/encounter", "value": f"{patient_scope(patient)}/{start or b.message.control_id}"}
    encounter: Resource = {"resourceType": "Encounter", "identifier": [visit]}
    encounter["status"] = TRIGGER_STATUS.get(trigger) or ("finished" if end else "in-progress")
    cls = PATIENT_CLASS.get(pv1.get(2).upper())
    encounter["class"] = (
        {"system": V3_ACT_CODE, "code": cls[0], "display": cls[1]}
        if cls
        else {"system": V3_NULL_FLAVOR, "code": "UNK", "display": "unknown"}
    )
    if service := pv1.get(10):
        encounter["serviceType"] = dt.v2_concept("0069", service)
    encounter["subject"] = make_reference(patient_ref)

    participants = []
    for field_no, code, display in PARTICIPANTS:
        for rep in pv1.repetitions(field_no):
            if ref := map_practitioner(rep, b):
                participants.append({
                    "type": [{"coding": [{"system": V3_PARTICIPATION, "code": code, "display": display}]}],
                    "individual": ref,
                })
    if participants:
        encounter["participant"] = participants
    if start or end:
        encounter["period"] = {k: v for k, v in (("start", start), ("end", end)) if v}

    hospitalization: dict[str, Any] = {}
    if admit_source := pv1.get(14):
        hospitalization["admitSource"] = dt.v2_concept("0023", admit_source)
    if disposition := pv1.get(36):
        hospitalization["dischargeDisposition"] = dt.v2_concept("0112", disposition)
    if hospitalization:
        encounter["hospitalization"] = hospitalization

    location = " ".join(p for p in (pv1.get(3, 1), pv1.get(3, 2), pv1.get(3, 3)) if p)
    if location:
        encounter["location"] = [{"location": {"display": location}}]
    # an update (a08) does not say whether the patient is still there.
    only_new = (*(() if trigger in TRIGGER_STATUS or end else ("status",)), *(() if cls else ("class",)))
    url = b.add(encounter, visit, CREATE if laboratory else MERGE, UNDO_DISCHARGE.get(trigger, ()), only_new)
    return url, patient_scope(visit)
