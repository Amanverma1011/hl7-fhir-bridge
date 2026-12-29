"""ADT messages: admissions, allergies and diagnoses.

Created On 29 December 2026
"""

from __future__ import annotations

from typing import Any

from . import datatypes as dt
from .bundle import MERGE, REPLACE, BundleBuilder, Resource, make_reference
from .errors import MappingError
from .map_patient import map_encounter, map_patient, patient_scope
from .parser import Message, Segment, pick, pick_text
from .vocabulary import (
    ALLERGY_CATEGORY,
    ALLERGY_CLINICAL,
    ALLERGY_SEVERITY,
    CONDITION_CATEGORY,
    CONDITION_CLINICAL,
    CONDITION_VERIFICATION,
    DIAGNOSIS_VERIFICATION,
    PATIENT_ONLY_TRIGGERS,
)


def map_allergy(al1: Segment, b: BundleBuilder, patient_ref: str, scope: str) -> str | None:
    comps = al1.components(3)
    code = dt.codeable_concept(comps)
    if not code:
        return None
    ident = {"system": f"{b.base}/allergy", "value": f"{scope}-{pick(comps, 1) or dt.slug(pick_text(comps, 2))}"}
    allergy: Resource = {
        "resourceType": "AllergyIntolerance",
        "identifier": [ident],
        "clinicalStatus": {"coding": [{"system": ALLERGY_CLINICAL, "code": "active"}]},
    }
    if category := ALLERGY_CATEGORY.get(al1.get(2).upper()):
        allergy["category"] = [category]
    severity = ALLERGY_SEVERITY.get(al1.get(4).upper())
    if severity and severity[1]:
        allergy["criticality"] = severity[1]
    allergy["code"] = code
    allergy["patient"] = make_reference(patient_ref)
    if recorded := b.when(al1, 6):
        allergy["recordedDate"] = recorded
    manifestations = [{"text": text} for rep in al1.repetitions(5) if (text := pick_text(rep, 1))]
    if manifestations:
        reaction: dict[str, Any] = {"manifestation": manifestations}
        if severity and severity[0]:
            reaction["severity"] = severity[0]
        allergy["reaction"] = [reaction]
    return b.add(allergy, ident, REPLACE)


def map_condition(
    dg1: Segment, b: BundleBuilder, patient_ref: str, encounter_ref: str | None, scope: str
) -> str | None:
    comps = dg1.components(3)
    code = dt.codeable_concept(comps) or ({"text": dg1.text(4)} if dg1.text(4) else None)
    if not code:
        return None
    ident = {"system": f"{b.base}/diagnosis", "value": f"{scope}-{pick(comps, 1) or dt.slug(dg1.text(4))}"}
    condition: Resource = {
        "resourceType": "Condition",
        "identifier": [ident],
        "clinicalStatus": {"coding": [{"system": CONDITION_CLINICAL, "code": "active"}]},
    }
    if verification := DIAGNOSIS_VERIFICATION.get(dg1.get(6).upper()):
        condition["verificationStatus"] = {"coding": [{"system": CONDITION_VERIFICATION, "code": verification}]}
    condition["category"] = [{"coding": [{"system": CONDITION_CATEGORY, "code": "encounter-diagnosis",
                                          "display": "Encounter Diagnosis"}]}]
    condition["code"] = code
    condition["subject"] = make_reference(patient_ref)
    if encounter_ref:
        condition["encounter"] = make_reference(encounter_ref)
    if recorded := b.when(dg1, 5):
        condition["recordedDate"] = recorded
    return b.add(condition, ident, REPLACE)


def map_adt(message: Message, b: BundleBuilder) -> None:
    trigger = message.trigger_event
    if len(message.all("PID")) > 1:
        raise MappingError("More than one PID segment in an ADT message")
    pid = message.first("PID")
    patient_ref, patient = map_patient(pid, b, MERGE)
    assert pid is not None
    encounter_ref, visit = (None, None)
    if trigger not in PATIENT_ONLY_TRIGGERS:
        encounter_ref, visit = map_encounter(message.first("PV1"), pid, b, patient_ref, patient, trigger)
    for al1 in message.all("AL1"):
        map_allergy(al1, b, patient_ref, patient_scope(patient))
    for dg1 in message.all("DG1"):
        map_condition(dg1, b, patient_ref, encounter_ref, visit or patient_scope(patient))
