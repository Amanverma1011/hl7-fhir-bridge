"""ORU messages: laboratory results and reports.

Created On 29 December 2026
"""

from __future__ import annotations

from typing import Any

from . import datatypes as dt
from .bundle import CREATE, REPLACE, BundleBuilder, Resource, make_reference
from .errors import MappingError
from .map_patient import map_encounter, map_patient
from .map_values import map_interpretation, map_reference_range, read_attachment, set_value
from .parser import Message, Segment, pick_text
from .vocabulary import DATA_ABSENT, LAB_CATEGORY, OBSERVATION_STATUS, OBSERVATION_STATUSES, REPORT_STATUS


def map_observation(
    obx: Segment,
    notes: list[str],
    b: BundleBuilder,
    patient_ref: str,
    encounter_ref: str | None,
    order: dict[str, str],
    default_effective: str | None,
    report_status: str,
) -> str:
    code = dt.codeable_concept(obx.components(3))
    if not code:
        raise MappingError("OBX-3 (observation identifier) is required")
    key_parts = [order["value"], obx.get(3, 1) or dt.slug(pick_text(obx.components(3), 2)), obx.get(4)]
    value = "-".join(p for p in key_parts if p)
    ident = {"system": f"{order['system']}/observation", "value": value}
    count = 1
    while b.has("Observation", ident):  # the same test several times in one order, such as a glucose curve
        count += 1
        ident["value"] = f"{value}-{count}"
    status = OBSERVATION_STATUS.get(obx.get(11).upper()) or (
        report_status if report_status in OBSERVATION_STATUSES else "unknown"
    )

    obs: Resource = {
        "resourceType": "Observation",
        "identifier": [ident],
        "status": status,
        "category": [LAB_CATEGORY],
        "code": code,
        "subject": make_reference(patient_ref),
    }
    if encounter_ref:
        obs["encounter"] = make_reference(encounter_ref)
    if effective := b.when(obx, 14) or default_effective:
        obs["effectiveDateTime"] = effective
    if not set_value(obs, obx, b.tz) and status not in ("cancelled", "entered-in-error"):
        obs["dataAbsentReason"] = {"coding": [{"system": DATA_ABSENT, "code": "unknown"}]}
    if interpretation := map_interpretation(obx):
        obs["interpretation"] = interpretation
    if notes:
        obs["note"] = [{"text": n} for n in notes]
    if reference_range := map_reference_range(obx.text(7), obx.components(6)):
        obs["referenceRange"] = [reference_range]
    return b.add(obs, ident, REPLACE)


def map_oru(message: Message, b: BundleBuilder) -> None:
    """A message may hold the results of several patients, each starting with a PID segment."""
    starts = [i for i, seg in enumerate(message.segments) if seg.name == "PID"]
    if not starts:
        raise MappingError("PID segment is required")
    if any(seg.name in ("OBR", "OBX") for seg in message.segments[:starts[0]]):
        raise MappingError("OBR or OBX segment found before the PID segment")
    for start, end in zip(starts, [*starts[1:], None], strict=True):
        _map_patient_results(message.segments[start:end], b)


def _map_patient_results(segments: list[Segment], b: BundleBuilder) -> None:
    pid = segments[0]
    patient_ref, patient = map_patient(pid, b, CREATE)
    pv1 = next((seg for seg in segments if seg.name == "PV1"), None)
    encounter_ref, _ = map_encounter(pv1, pid, b, patient_ref, patient, "R01")

    # group obx and nte segments under the obr (order) they follow.
    groups: list[dict[str, Any]] = []
    for seg in segments:
        if seg.name == "OBR":
            groups.append({"obr": seg, "obx": [], "notes": []})
        elif seg.name == "OBX":
            if not groups:
                raise MappingError("OBX segment found before any OBR segment")
            groups[-1]["obx"].append((seg, []))
        elif seg.name == "NTE" and (text := seg.text(3)):
            if not groups:
                b.warn("NTE before OBR")
                continue
            target = groups[-1]["obx"][-1][1] if groups[-1]["obx"] else groups[-1]["notes"]
            target.append(text)
    if not groups:
        raise MappingError("ORU^R01 needs at least one OBR segment")

    for index, group in enumerate(groups, start=1):
        obr: Segment = group["obr"]
        code = dt.codeable_concept(obr.components(4))
        if not code:
            raise MappingError("OBR-4 (universal service identifier) is required")
        # laboratories give one number to a whole sample, so the panel is part of the key.
        number = obr.get(3) or obr.get(2) or f"{b.message.control_id}-{obr.get(1) or index}"
        panel = obr.get(4, 1) or dt.slug(pick_text(obr.components(4), 2))
        ident = {"system": f"{b.base}/{b.sender}/{'filler' if obr.get(3) else 'placer'}-order",
                 "value": f"{number}-{panel}"}
        status = REPORT_STATUS.get(obr.get(25).upper(), "unknown")
        if obr.get(25) and status == "unknown":
            b.warn("OBR-25")
        effective = b.when(obr, 7)

        results, attachments = [], []
        for obx, notes in group["obx"]:
            if obx.get(2).upper() == "ED":
                if attachment := read_attachment(obx):
                    attachments.append(attachment)
                    if "contentType" not in attachment:
                        b.warn("OBX-5.3")  # the kind of document is not known, and a guess could hide that
                else:
                    raise MappingError("OBX-5 (attached document) cannot be read")
                continue
            results.append(map_observation(obx, notes, b, patient_ref, encounter_ref, ident, effective, status))
        report: Resource = {
            "resourceType": "DiagnosticReport",
            "identifier": [ident],
            "status": status,
            "category": [dt.v2_concept("0074", obr.get(24).upper() or "LAB")],
            "code": code,
            "subject": make_reference(patient_ref),
        }
        if encounter_ref:
            report["encounter"] = make_reference(encounter_ref)
        if effective:
            report["effectiveDateTime"] = effective
        if issued := dt.to_fhir_instant(obr.get(22), b.tz):
            report["issued"] = issued
        if results:
            report["result"] = [make_reference(r) for r in results]
        if group["notes"]:
            report["conclusion"] = "\n".join(group["notes"])
        if attachments:
            report["presentedForm"] = attachments
        b.add(report, ident, REPLACE)
