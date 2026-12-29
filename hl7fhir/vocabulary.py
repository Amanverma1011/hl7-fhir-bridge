"""Codes of HL7 v2 and what they are called in FHIR.

Created On 29 December 2026
"""

from __future__ import annotations

V3_ACT_CODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"

V3_NULL_FLAVOR = "http://terminology.hl7.org/CodeSystem/v3-NullFlavor"

V3_MARITAL = "http://terminology.hl7.org/CodeSystem/v3-MaritalStatus"

V3_PARTICIPATION = "http://terminology.hl7.org/CodeSystem/v3-ParticipationType"

V3_INTERPRETATION = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"

OBS_CATEGORY = "http://terminology.hl7.org/CodeSystem/observation-category"

ALLERGY_CLINICAL = "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical"

CONDITION_CLINICAL = "http://terminology.hl7.org/CodeSystem/condition-clinical"

CONDITION_VERIFICATION = "http://terminology.hl7.org/CodeSystem/condition-ver-status"

CONDITION_CATEGORY = "http://terminology.hl7.org/CodeSystem/condition-category"

DATA_ABSENT = "http://terminology.hl7.org/CodeSystem/data-absent-reason"

PROVENANCE_AGENT = "http://terminology.hl7.org/CodeSystem/provenance-participant-type"

GENDER = {"M": "male", "F": "female", "O": "other", "A": "other", "U": "unknown", "N": "unknown"}

MARITAL = {"M": "M", "S": "S", "D": "D", "W": "W", "A": "L", "P": "T", "U": "UNK"}

PATIENT_CLASS = {
    "E": ("EMER", "emergency"),
    "I": ("IMP", "inpatient encounter"),
    "O": ("AMB", "ambulatory"),
    "R": ("AMB", "ambulatory"),
    "P": ("PRENC", "pre-admission"),
    "B": ("IMP", "inpatient encounter"),
}

# adt trigger event → encounter.status. others are derived from the discharge date.
TRIGGER_STATUS = {
    "A01": "in-progress",
    "A02": "in-progress",
    "A03": "finished",
    "A04": "arrived",
    "A05": "planned",
    "A06": "in-progress",
    "A07": "in-progress",
    "A11": "cancelled",
    "A13": "in-progress",
}

PARTICIPANTS = ((7, "ATND", "attender"), (8, "REF", "referrer"), (9, "CON", "consultant"), (17, "ADM", "admitter"))

PATIENT_ONLY_TRIGGERS = {"A28", "A31"}

# cancel discharge: what the discharge had written must go.
UNDO_DISCHARGE = {"A13": ("period.end", "hospitalization.dischargeDisposition")}

REPORT_STATUS = {
    "F": "final",
    "C": "corrected",
    "P": "preliminary",
    "A": "partial",
    "R": "partial",
    "S": "partial",
    "I": "registered",
    "O": "registered",
    "X": "cancelled",
}

OBSERVATION_STATUS = {
    "F": "final",
    "U": "final",
    "C": "corrected",
    "P": "preliminary",
    "S": "preliminary",
    "R": "registered",
    "I": "registered",
    "X": "cancelled",
    "D": "entered-in-error",
    "W": "entered-in-error",
}

OBSERVATION_STATUSES = {"registered", "preliminary", "final", "amended", "corrected", "cancelled",
                         "entered-in-error", "unknown"}

INTERPRETATION = {
    "H": "High", "L": "Low", "HH": "Critical high", "LL": "Critical low", "N": "Normal",
    "A": "Abnormal", "AA": "Critical abnormal", "<": "Off scale low", ">": "Off scale high",
    "S": "Susceptible", "R": "Resistant", "I": "Intermediate", "HU": "Significantly high",
    "LU": "Significantly low", "U": "Significant change up", "D": "Significant change down",
}

ALLERGY_CATEGORY = {"DA": "medication", "FA": "food", "EA": "environment", "AA": "environment",
                    "PA": "environment", "LA": "environment"}

# (reaction severity, criticality). hl7 does not say what a moderate allergy means for the risk.
ALLERGY_SEVERITY = {"SV": ("severe", "high"), "MO": ("moderate", None), "MI": ("mild", "low"),
                    "U": (None, "unable-to-assess")}

DIAGNOSIS_VERIFICATION = {"A": "provisional", "W": "provisional", "F": "confirmed"}

LAB_CATEGORY = {"coding": [{"system": OBS_CATEGORY, "code": "laboratory", "display": "Laboratory"}]}
