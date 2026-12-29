"""The whole way over MLLP into a real FHIR server. Needs FHIR_URL and a running listener and worker,
for example `docker compose up`. Every run uses new patient numbers.

Created On 29 December 2026
"""

import asyncio
import json
import os
import time
import uuid

import httpx
import pytest

from hl7fhir.mllp import send_message

FHIR = os.environ.get("FHIR_URL")
pytestmark = pytest.mark.skipif(not FHIR, reason="needs FHIR_URL")
HOST, _, PORT = os.environ.get("MLLP_ADDRESS", "127.0.0.1:2575").partition(":")


@pytest.fixture(scope="module")
def fhir():
    with httpx.Client(base_url=str(FHIR), headers={"Cache-Control": "no-cache"}, timeout=30) as client:
        for _ in range(100):
            try:
                if client.get("/metadata").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(3)
        yield client


@pytest.fixture
def run():
    return uuid.uuid4().hex[:8].upper()


@pytest.fixture
def send(sample, run):
    """Send a sample with the numbers of this run instead of those in the file."""
    def _send(name, **changes):
        text = sample(name)
        for old in ("MRN100234", "INS-778812", "V20261105-01", "FIL9981", "FIL9982", "MSG0000", "LAB778899", "D4521"):
            text = text.replace(old, f"{old}-{run}")
        for old, new in changes.get("replace", {}).items():
            assert old in text
            text = text.replace(old, new)
        for _ in range(30):
            try:
                ack = asyncio.run(send_message(HOST, int(PORT), text))
                break
            except OSError:
                time.sleep(1)
        assert "MSA|AA" in ack
    return _send


def wait_for(fhir, path, check):
    found = []
    for _ in range(120):
        answer = fhir.get(path)
        found = [e["resource"] for e in answer.json().get("entry", [])] if answer.status_code == 200 else []
        if found and check(found):
            return found
        time.sleep(0.5)
    raise AssertionError(f"{path}: {json.dumps(found)[:1500]}")


def test_a_stay_in_hospital(fhir, send, run):
    send("adt_a01.hl7")
    send("oru_r01.hl7")
    send("adt_a03.hl7")
    (visit,) = wait_for(fhir, f"/Encounter?identifier=V20261105-01-{run}", lambda f: f[0]["status"] == "finished")
    assert set(visit["period"]) == {"start", "end"}
    (patient,) = wait_for(fhir, f"/Patient?identifier=MRN100234-{run}", len)
    assert patient["address"][0]["city"] == "Bengaluru" and len(patient["telecom"]) == 3
    assert {i["value"] for i in patient["identifier"]} == {f"MRN100234-{run}", f"INS-778812-{run}"}
    me = f"patient=Patient/{patient['id']}"
    results = wait_for(fhir, f"/Observation?{me}", lambda f: len(f) == 5)
    assert {o["encounter"]["reference"] for o in results} == {f"Encounter/{visit['id']}"}
    reports = wait_for(fhir, f"/DiagnosticReport?{me}", lambda f: len(f) == 2)
    assert sorted(len(r["result"]) for r in reports) == [1, 4]
    for kind in ("AllergyIntolerance", "Condition"):
        assert len(wait_for(fhir, f"/{kind}?{me}", len)) == 1
    assert len(wait_for(fhir, f"/Practitioner?identifier=D4521-{run}", len)) == 1


def test_messages_sent_again_and_late(fhir, send, run):
    send("adt_a01.hl7")
    send("adt_a03.hl7")
    wait_for(fhir, f"/Encounter?identifier=V20261105-01-{run}", lambda f: f[0]["status"] == "finished")
    send("adt_a01.hl7")  # exactly the same: recognised at the door
    send("adt_a01.hl7", replace={"Sharma^Priya^K": "Old^Name^X"})  # the old one, changed: arrives late
    send("oru_r01.hl7")
    (patient,) = wait_for(fhir, f"/Patient?identifier=MRN100234-{run}", len)
    wait_for(fhir, f"/Observation?patient=Patient/{patient['id']}", lambda f: len(f) == 5)
    (patient,) = wait_for(fhir, f"/Patient?identifier=MRN100234-{run}", len)
    (visit,) = wait_for(fhir, f"/Encounter?identifier=V20261105-01-{run}", len)
    assert patient["name"][0]["family"] == "Sharma"
    assert visit["status"] == "finished"


def test_corrected_result(fhir, send, run):
    send("oru_r01.hl7")
    path = f"/Observation?identifier=FIL9982-{run}-10839-9-10839-9"
    wait_for(fhir, path, len)
    send("oru_r01.hl7", replace={"||2.31|": "||0.020|", "20261105101500": "20261105111500", "|HH|||F|": "|N|||C|"})
    (troponin,) = wait_for(fhir, path, lambda f: f[0]["status"] == "corrected")
    assert troponin["valueQuantity"]["value"] == 0.02
    assert '"value": 0.020' in fhir.get(f"{path}&_pretty=true").text  # as the laboratory wrote it


def test_special_characters_in_a_number(fhir, send, run):
    changes = {"MRN100234": "A\\F\\B,C$D\\E\\E"}
    send("adt_a01.hl7", replace=changes)
    send("adt_a03.hl7", replace=changes)
    (visit,) = wait_for(fhir, f"/Encounter?identifier=V20261105-01-{run}", lambda f: f[0]["status"] == "finished")
    patient = fhir.get(f"/{visit['subject']['reference']}").json()
    assert patient["identifier"][0]["value"] == f"A|B,C$D\\E-{run}"
    assert patient["telecom"]  # both messages found the same patient
