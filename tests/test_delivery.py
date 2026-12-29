"""What is in the FHIR server after one or more messages.

Created On 29 December 2026
"""

import httpx
import pytest
from conftest import msh
from fake_fhir import FakeFhir

from hl7fhir.config import Settings
from hl7fhir.delivery import deliver
from hl7fhir.errors import DeliveryError, TemporaryError
from hl7fhir.service import convert


@pytest.fixture
def server():
    return FakeFhir()


@pytest.fixture
def send(server, settings):
    return lambda text: deliver(convert(text, settings), server.client())


def message(kind, time, *lines, pid="PID|1||X1^^^H^MR"):
    return "\r".join([f"MSH|^~\\&|S|F|R|F|{time}||{kind}|C{time}|P|2.5.1", pid, *lines])


VISIT = "PV1|1|{cls}|WARD||||||||||||||||V1^^^H^VN"
OBR = "OBR|1||F1^LAB|24323-8^Panel^LN" + "|" * 21 + "F"


def result(time, value, extra=""):
    return message("ORU^R01", time, OBR, f"OBX|1|{value}|||||F{extra}")


def test_sample_messages_in_order(server, send, sample):
    for name in ("adt_a01.hl7", "oru_r01.hl7", "adt_a03.hl7"):
        assert send(sample(name))
    counts = {k: len(server.all(k)) for k in ("Patient", "Encounter", "Practitioner", "AllergyIntolerance", "Condition",
                                             "DiagnosticReport", "Observation")}
    assert counts == {"Patient": 1, "Encounter": 1, "Practitioner": 1, "AllergyIntolerance": 1, "Condition": 1,
                      "DiagnosticReport": 2, "Observation": 5}
    patient, encounter = server.one("Patient"), server.one("Encounter")
    # the laboratory and the discharge know neither phone nor address. they must still be there.
    assert patient["address"][0]["city"] == "Bengaluru" and len(patient["telecom"]) == 3
    assert {i["value"] for i in patient["identifier"]} == {"MRN100234", "INS-778812"}
    assert encounter["status"] == "finished"
    assert set(encounter["period"]) == {"start", "end"}
    assert encounter["hospitalization"].keys() == {"admitSource", "dischargeDisposition"}
    assert all(o["subject"]["reference"] == f"Patient/{patient['id']}" for o in server.all("Observation"))


def test_same_message_again_changes_nothing(server, send, sample):
    for name in ("adt_a01.hl7", "oru_r01.hl7"):
        send(sample(name))
        before = dict(server.store)
        assert send(sample(name)) == 0
        assert server.store == before


def test_late_result_does_not_reopen_a_visit(server, send, sample):
    send(sample("adt_a01.hl7"))
    send(sample("adt_a03.hl7"))
    send(sample("oru_r01.hl7"))
    assert server.one("Encounter")["status"] == "finished"


def test_old_message_does_not_overwrite_newer_data(server, send):
    send(message("ADT^A03", "20261102", VISIT.format(cls="I"), pid="PID|1||X1^^^H^MR||New^Name"))
    send(message("ADT^A03", "202611021200", VISIT.format(cls="I"), pid="PID|1||X1^^^H^MR||New^Name"))
    send(message("ADT^A01", "202611010800", VISIT.format(cls="I"), pid="PID|1||X1^^^H^MR||Old^Name||19900101"))
    assert server.one("Patient")["name"][0]["family"] == "New"
    assert server.one("Patient")["birthDate"] == "1990-01-01"  # but a gap is filled
    assert server.one("Encounter")["status"] == "finished"


def test_correction_wins_even_if_the_first_result_arrives_later(server, send):
    send(result("202611021200", "NM|1^G^L||9"))
    send(result("202611021100", "NM|1^G^L||5"))
    assert server.one("Observation")["valueQuantity"]["value"] == 9


def test_corrected_result_with_another_type_leaves_one_value(server, send):
    send(result("202611021100", "NM|1^G^L||5"))
    send(result("202611021200", "ST|1^G^L||haemolysed"))
    observation = server.one("Observation")
    assert observation["valueString"] == "haemolysed" and "valueQuantity" not in observation


def test_report_that_arrives_in_parts_is_complete(server, send):
    send(message("ORU^R01", "202611021100", OBR, "OBX|1|NM|1^A^L||1"))
    send(message("ORU^R01", "202611021200", OBR, "OBX|2|NM|2^B^L||2", "OBX|1|NM|1^A^L||3"))
    assert len(server.one("DiagnosticReport")["result"]) == 2
    assert {str(o["valueQuantity"]["value"]) for o in server.all("Observation")} == {"3", "2"}


def test_update_after_discharge_does_not_reopen_the_visit(server, send):
    send(message("ADT^A03", "202611021100", VISIT.format(cls="I")))
    send(message("ADT^A08", "202611021200", VISIT.format(cls="I")))
    assert server.one("Encounter")["status"] == "finished"


def test_cancelled_discharge_removes_the_end(server, send):
    end = VISIT.format(cls="I") + "|" * 17 + "01" + "|" * 9 + "20261102110000"
    send(message("ADT^A03", "202611021100", end))
    assert "end" in server.one("Encounter")["period"]
    send(message("ADT^A13", "202611021200", VISIT.format(cls="I")))
    encounter = server.one("Encounter")
    assert encounter["status"] == "in-progress" and "period" not in encounter and "hospitalization" not in encounter


def test_hl7_null_deletes_and_empty_keeps(server, send):
    def pid(birth, address, phone):
        return f"PID|1||X1^^^H^MR||Doe^J||{birth}|M|||{address}||{phone}"
    send(message("ADT^A28", "202611021100", pid=pid("19900101", "1 Street^^City", "555")))
    send(message("ADT^A31", "202611021200", pid=pid("", "", '""')))
    patient = server.one("Patient")
    assert patient["birthDate"] == "1990-01-01" and patient["address"][0]["city"] == "City"
    assert "telecom" not in patient


def test_death_can_be_corrected(server, send):
    def pid(time, flag):
        return "PID|1||X1^^^H^MR" + "|" * 26 + f"{time}|{flag}"
    send(message("ADT^A31", "202611021100", pid=pid("20261101120000", "Y")))
    assert "deceasedDateTime" in server.one("Patient")
    send(message("ADT^A31", "202611021200", pid=pid("", "N")))
    patient = server.one("Patient")
    assert patient["deceasedBoolean"] is False and "deceasedDateTime" not in patient


def test_result_is_never_written_over_that_of_another_patient(server, send):
    send(result("202611021100", "NM|1^G^L||5"))
    with pytest.raises(DeliveryError, match="different patient"):
        send(message("ORU^R01", "202611021200", OBR, "OBX|1|NM|1^G^L||9", pid="PID|1||X2^^^H^MR"))
    assert server.one("Observation")["valueQuantity"]["value"] == 5
    assert len(server.all("Patient")) == 1


def test_two_patients_with_one_number_need_a_person(server, send):
    send(message("ADT^A28", "202611021100"))
    server.store["Patient/99"] = {**server.one("Patient"), "id": "99"}
    with pytest.raises(DeliveryError, match="2 Patient"):
        send(message("ADT^A31", "202611021200"))


def test_change_by_somebody_else_is_not_lost(server, send):
    send(message("ADT^A28", "202611021100"))
    patient = server.one("Patient")

    def somebody_else():
        server._write("Patient", {**patient, "photo": [{"title": "new"}]}, patient["id"])
    server.before_transaction = somebody_else
    send(message("ADT^A31", "202611021200", pid="PID|1||X1^^^H^MR||Doe^J"))
    assert server.one("Patient")["photo"] == [{"title": "new"}]
    assert server.one("Patient")["name"][0]["family"] == "Doe"


def test_patient_created_by_somebody_else_at_the_same_moment(server, send):
    text = message("ADT^A28", "202611021100", pid="PID|1||X1^^^H^MR||Doe^J")
    identifier = convert(text, Settings()).bundle["entry"][0]["resource"]["identifier"]
    server.before_transaction = lambda: server._write("Patient", {
        "resourceType": "Patient", "identifier": identifier, "photo": [{"title": "x"}]})
    send(text)
    assert server.one("Patient")["name"][0]["family"] == "Doe" and server.one("Patient")["photo"]


def test_decimals_survive_a_merge(server, send):
    send(result("202611021100", "NM|1^G^L||2.50"))
    send(message("ORU^R01", "202611021200", OBR, "OBX|1|NM|2^H^L||7.0"))
    assert {str(o["valueQuantity"]["value"]) for o in server.all("Observation")} == {"2.50", "7.0"}


@pytest.mark.parametrize("answer", [
    httpx.ConnectError("refused"), httpx.Response(500), httpx.Response(503), httpx.Response(429), httpx.Response(401),
    httpx.Response(403), httpx.Response(404), httpx.Response(302, headers={"location": "/login"}),
    httpx.Response(200, text="<html>maintenance</html>"), httpx.Response(204),
    httpx.Response(200, json={"resourceType": "OperationOutcome"}),
])
def test_anything_but_a_clear_success_is_tried_again(server, send, answer):
    server.answer = answer
    with pytest.raises(TemporaryError):
        send(message("ADT^A28", "202611021100"))


def test_unconfirmed_transaction_is_tried_again(server, send, monkeypatch):
    monkeypatch.setattr(server, "_transaction", lambda b: httpx.Response(
        200, json={"resourceType": "Bundle", "type": "transaction-response", "entry": []}))
    with pytest.raises(TemporaryError, match="confirm"):
        send(message("ADT^A28", "202611021100"))


def test_refused_message_keeps_the_reason_but_not_in_the_error(server, send):
    server.answer = httpx.Response(422, text="name Priya is not valid")
    with pytest.raises(DeliveryError) as info:
        send(message("ADT^A28", "202611021100"))
    assert "Priya" in info.value.detail and "Priya" not in str(info.value)


def test_patient_numbers_are_not_in_addresses(server, send, sample):
    send(sample("adt_a01.hl7"))
    assert server.requests and not [r for r in server.requests if "MRN100234" in str(r.url)]
    assert all(r.headers["authorization"] == "Bearer secret" for r in server.requests)


def test_token_file_is_read_again(server, tmp_path):
    from hl7fhir.fhir_client import FhirClient
    file = tmp_path / "token"
    client = FhirClient("https://fhir.test/fhir", token_file=str(file), transport=httpx.MockTransport(server.handle))
    with pytest.raises(TemporaryError):
        client.find("Patient", [("a", "b")])
    for token in ("one", "two"):
        file.write_text(token + "\n")
        client.find("Patient", [("a", "b")])
        assert server.requests[-1].headers["authorization"] == f"Bearer {token}"


@pytest.mark.parametrize("number", ["A,B", "A|B", "A$B", "A\\B", "A&B=C", "A B+C%20"])
def test_special_characters_in_a_number(server, send, number):
    text = msh("ADT^A28").replace("CTRL1", "C") + "\rPID|1||" + number.replace("\\", "\\E\\").replace(
        "|", "\\F\\").replace("&", "\\T\\") + "^^^H^MR"
    send(text)
    assert send(text) == 0
    assert server.one("Patient")["identifier"][0]["value"] == number
