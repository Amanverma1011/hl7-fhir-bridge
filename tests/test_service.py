"""Tests of receiving a message and the ACK.

Created On 5 November 2026
"""

from conftest import msh

from hl7fhir.ack import build_ack
from hl7fhir.parser import parse
from hl7fhir.service import process_message


def segments(ack: str) -> dict[str, list[str]]:
    return {line[:3]: line.split("|") for line in ack.split("\r")}


def run(text, settings):
    return process_message(text, settings)


def test_ack_swaps_sender_and_receiver(sample, settings):
    message = parse(sample("adt_a01.hl7"))
    ack = segments(build_ack(message, "AA", settings, "ok"))
    assert ack["MSH"][2:6] == ["HL7FHIRBRIDGE", "CITYHOSP", "EPIC", "CITYHOSP"]
    assert ack["MSH"][8] == "ACK^A01^ACK"
    assert ack["MSH"][11] == "2.5.1"
    assert ack["MSA"] == ["MSA", "AA", "MSG00001", "ok"]
    assert "ERR" not in ack


def test_error_ack_has_err_segment_and_escapes_text(sample, settings):
    message = parse(sample("adt_a01.hl7"))
    ack = build_ack(message, "AE", settings, "bad|value", "101")
    err = segments(ack)["ERR"]
    assert err[3] == "101^Required field missing^HL70357"
    assert err[4] == "E"
    assert "bad\\F\\value" in ack


def test_accepted_message(sample, settings):
    outcome = run(sample("adt_a01.hl7"), settings)
    assert outcome.ack_code == "AA"
    assert outcome.control_id == "MSG00001"


def test_garbage_is_rejected_with_ar(settings):
    outcome = run("hello world", settings)
    assert outcome.ack_code == "AR"
    assert segments(outcome.ack)["MSA"][1] == "AR"


def test_unsupported_type_is_rejected_with_ar(settings):
    outcome = run("\r".join([msh("SIU^S12"), "PID|1||X1"]), settings)
    assert outcome.ack_code == "AR"
    assert segments(outcome.ack)["MSA"][2] == "CTRL1"
    assert segments(outcome.ack)["ERR"][3].startswith("200^")


def test_mapping_error_returns_ae(settings):
    outcome = run("\r".join([msh("ADT^A01"), "PID|1||"]), settings)
    assert outcome.ack_code == "AE"
    assert segments(outcome.ack)["ERR"][3].startswith("101^")
