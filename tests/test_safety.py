"""Nothing may get lost, and nothing may end up with the wrong patient.

Created On 29 December 2026
"""

import pytest
from conftest import msh

from hl7fhir import datatypes as dt
from hl7fhir.config import Settings
from hl7fhir.errors import BridgeError
from hl7fhir.parser import parse
from hl7fhir.service import convert


def oru(*lines, pid="PID|1||X1^^^H^MR", head=None):
    return "\r".join([head or msh("ORU^R01"), pid, *lines])


def adt(*lines, trigger="A01", pid="PID|1||X1^^^H^MR"):
    return "\r".join([msh(f"ADT^{trigger}"), pid, *lines])


OBR = "OBR|1||F1^LAB|24323-8^Panel^LN"


# ------------------------------------------------------------------ the wrong patient

def test_results_of_two_patients_in_one_message_stay_apart(settings, of_type):
    text = oru(OBR, "OBX|1|NM|2345-7^Glucose^LN||90", "PID|2||X2^^^H^MR", "OBR|1||F2^LAB|24323-8^Panel^LN",
               "OBX|1|NM|2345-7^Glucose^LN||400")
    bundle = convert(text, settings).bundle
    patients = {e["fullUrl"]: e["resource"]["identifier"][0]["value"] for e in bundle["entry"]
                if e["resource"]["resourceType"] == "Patient"}
    values = {patients[o["subject"]["reference"]]: int(o["valueQuantity"]["value"])
              for o in of_type(bundle, "Observation")}
    assert values == {"X1": 90, "X2": 400}


def test_admission_with_two_patients_is_refused(settings):
    with pytest.raises(BridgeError):
        convert(adt("PV1|1|I", "PID|2||X2^^^H^MR"), settings)


def identifiers(text, settings, kind):
    entries = convert(text, settings).bundle["entry"]
    return {(i["system"], i["value"]) for e in entries if e["resource"]["resourceType"] == kind
            for i in e["resource"]["identifier"]}


def test_same_order_number_from_two_laboratories(settings):
    def message(lab):
        head = f"MSH|^~\\&|LIS|{lab}|R|F|20261105083000||ORU^R01|C1|P|2.5.1"
        return oru("OBR|1||1001|24323-8^Panel^LN", "OBX|1|NM|2345-7^G^LN||9", head=head)
    for kind in ("Observation", "DiagnosticReport"):
        assert not identifiers(message("EAST"), settings, kind) & identifiers(message("WEST"), settings, kind)


def test_same_patient_number_in_two_hospitals(settings):
    def message(hospital):
        return adt("PV1|1|I|||||||||||||||||V1", "AL1|1|DA|7980^Penicillin^RXNORM", "DG1|1||I10^Hypertension^I10",
                   pid=f"PID|1||1001^^^{hospital}^MR")
    for kind in ("AllergyIntolerance", "Condition", "Encounter"):
        assert not identifiers(message("EAST"), settings, kind) & identifiers(message("WEST"), settings, kind)


def test_production_needs_to_know_who_gave_a_patient_number(settings):
    from test_operations import SAFE
    text = adt(pid="PID|1||1001^^^^MR")
    with pytest.raises(BridgeError, match="DEFAULT_AUTHORITY"):
        convert(text, Settings(**SAFE))
    assert identifiers(text, Settings(**SAFE, default_authority="EAST"), "Patient") == {
        ("https://ids.hospital.test/east/mr", "1001")}


# ------------------------------------------------------------------ lost results

def test_repeated_test_in_one_order_is_kept(settings, of_type):
    text = oru(OBR, "OBX|1|NM|2345-7^Glucose^LN||90", "OBX|2|NM|2345-7^Glucose^LN||180",
               "OBX|3|NM|2345-7^Glucose^LN||140")
    bundle = convert(text, settings).bundle
    assert [int(o["valueQuantity"]["value"]) for o in of_type(bundle, "Observation")] == [90, 180, 140]
    assert len(of_type(bundle, "DiagnosticReport")[0]["result"]) == 3


def test_two_panels_with_one_accession_number_are_kept(settings, of_type):
    text = oru("OBR|1||F1|A^Panel A^L", "OBX|1|NM|K^Potassium^L||4", "OBR|2||F1|B^Panel B^L",
               "OBX|1|NM|K^Potassium^L||5")
    bundle = convert(text, settings).bundle
    assert len(of_type(bundle, "DiagnosticReport")) == 2
    assert [int(o["valueQuantity"]["value"]) for o in of_type(bundle, "Observation")] == [4, 5]


def test_several_coded_values_are_kept(settings, of_type):
    text = oru(OBR, "OBX|1|CWE|600-7^Bacteria^LN||112283007^E. coli^SCT~3092008^S. aureus^SCT")
    (obs,) = of_type(convert(text, settings).bundle, "Observation")
    assert [c["valueCodeableConcept"]["text"] for c in obs["component"]] == ["E. coli", "S. aureus"]


@pytest.mark.parametrize("text", ["Blood & urine: no growth", "pH 7.35^normal"])
def test_free_text_with_unescaped_delimiters_is_not_cut(settings, of_type, text):
    bundle = convert(oru(OBR, f"OBX|1|TX|1^Comment^L||{text}", f"NTE|1||{text}"), settings).bundle
    (obs,) = of_type(bundle, "Observation")
    assert obs["valueString"] == text and obs["note"] == [{"text": text}]


def test_name_of_a_test_with_an_ampersand(settings, of_type):
    (obs,) = of_type(convert(oru(OBR, "OBX|1|NM|1^Ova & parasites^L||1"), settings).bundle, "Observation")
    assert obs["code"]["text"] == "Ova & parasites"


def test_pdf_report_is_kept(settings, of_type):
    text = oru(OBR, "OBX|1|ED|PDF^Report^L||LIS^AP^PDF^Base64^JVBERi0xLjQ=")
    (report,) = of_type(convert(text, settings).bundle, "DiagnosticReport")
    assert report["presentedForm"] == [{"contentType": "application/pdf", "data": "JVBERi0xLjQ=", "title": "Report"}]


def test_allergies_in_another_script_are_not_merged(settings, of_type):
    text = adt("AL1|1|DA|^पेनिसिलिन", "AL1|2|FA|^मूंगफली")
    assert len(of_type(convert(text, settings).bundle, "AllergyIntolerance")) == 2


def test_line_feed_inside_a_result(settings, of_type):
    (obs,) = of_type(convert(oru(OBR, "OBX|1|TX|1^C^L||line one\nline two"), settings).bundle, "Observation")
    assert obs["valueString"] == "line one\nline two"


# ------------------------------------------------------------------ changed values

@pytest.mark.parametrize("raw", ["2.50", "0.10", "7.0", "100", "0.000001"])
def test_precision_is_kept(settings, raw):
    """FHIR: the precision of a decimal has a meaning and must not change."""
    from hl7fhir.fhir_json import dumps
    assert f'"value": {raw}' in dumps(convert(oru(OBR, f"OBX|1|NM|1^G^L||{raw}"), settings).bundle)


@pytest.mark.parametrize("raw", ["1_000", "1e5", "٣", "5,2"])
def test_what_is_not_an_hl7_number_stays_text(settings, of_type, raw):
    (obs,) = of_type(convert(oru(OBR, f"OBX|1|NM|1^G^L||{raw}"), settings).bundle, "Observation")
    assert obs["valueString"] == raw


def test_below_detection_limit_in_a_numeric_result(settings, of_type):
    (obs,) = of_type(convert(oru(OBR, "OBX|1|NM|1^G^L||<0.5|mg/L"), settings).bundle, "Observation")
    assert (obs["valueQuantity"]["comparator"], float(obs["valueQuantity"]["value"])) == ("<", 0.5)


def test_moderate_allergy_is_not_called_low_risk(settings, of_type):
    (allergy,) = of_type(convert(adt("AL1|1|DA|1^X^L|MO"), settings).bundle, "AllergyIntolerance")
    assert "criticality" not in allergy


def test_summer_time():
    new_york = "America/New_York"
    assert dt.to_fhir_datetime("202607011200", new_york) == "2026-07-01T12:00:00-04:00"
    assert dt.to_fhir_datetime("202601011200", new_york) == "2026-01-01T12:00:00-05:00"
    with pytest.raises(ValueError):
        Settings(default_timezone="Mars/Olympus")


def test_time_zone_of_the_message_is_the_default(settings, of_type):
    head = "MSH|^~\\&|S|F|R|F|20261105083000-0800||ORU^R01|C1|P|2.5.1"
    text = oru("OBR|1||F1|1^P^L|||20261105070000", "OBX|1|NM|1^G^L||1", head=head)
    (obs,) = of_type(convert(text, settings).bundle, "Observation")
    assert obs["effectiveDateTime"] == "2026-11-05T07:00:00-08:00"


def test_dates_that_cannot_be_read_are_reported(settings):
    assert convert(adt(pid="PID|1||X1^^^H^MR||Doe^J||19901399|F"), settings).warnings == ["PID-7"]


# ------------------------------------------------------------------ duplicates and overwriting

def requests(text, settings):
    return {e["resource"]["resourceType"]: e["request"] for e in convert(text, settings).bundle["entry"]}


def test_a_laboratory_message_never_overwrites_patient_or_visit(settings, sample):
    made = requests(sample("oru_r01.hl7"), settings)
    for kind in ("Patient", "Encounter"):
        assert made[kind]["method"] == "POST" and made[kind]["ifNoneExist"].startswith("identifier=")


def test_sending_a_message_again_creates_no_duplicates(settings):
    made = requests(adt("PV1|1|O|||||^Rao^Anil"), settings)  # no visit number, a doctor without an id
    assert "Practitioner" not in made
    assert made["Encounter"]["method"] == "PUT"


def test_result_without_visit_number_makes_no_visit(settings):
    assert "Encounter" not in requests(oru("PV1|1|O", OBR, "OBX|1|NM|1^G^L||1"), settings)


def test_document_of_an_unknown_kind_is_kept_and_reported(settings, of_type):
    result = convert(oru(OBR, "OBX|1|ED|X^Scan^L||LIS^AP^DICOMX^Base64^AAAA"), settings)
    (report,) = of_type(result.bundle, "DiagnosticReport")
    assert report["presentedForm"] == [{"data": "AAAA", "title": "Scan"}] and result.warnings == ["OBX-5.3"]


# ------------------------------------------------------------------ messages that must not get in

def test_message_without_a_processing_id_is_rejected(settings):
    with pytest.raises(BridgeError, match="MSH-11"):
        convert("MSH|^~\\&|S|F|R|F|2026||ADT^A01|C1||2.5.1\rPID|1||X1", settings)


@pytest.mark.parametrize("processing_id", ["T", "D"])
def test_training_messages_are_rejected(settings, processing_id):
    text = f"MSH|^~\\&|S|F|R|F|2026||ADT^A01|C1|{processing_id}|2.5.1\rPID|1||X1"
    with pytest.raises(BridgeError) as info:
        convert(text, settings)
    assert info.value.ack_code == "AR"


def test_ack_repeats_the_control_id_as_it_was(settings):
    from hl7fhir.ack import build_ack
    message = parse("MSH|^~\\&|S|F|R|F|2026||ADT^A01|A\\F\\B|P|2.5.1\rPID|1||X1")
    assert "MSA|AA|A\\F\\B|" in build_ack(message, "AA", settings, "ok")
