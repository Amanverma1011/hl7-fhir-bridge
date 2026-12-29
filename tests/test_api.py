"""Tests of the REST API and demo page.

Created On 5 November 2026
"""

import re

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from hl7fhir.api import create_app
from hl7fhir.config import Settings
from hl7fhir.inbox import Inbox, make_engine, migrate


def client_for(settings):
    """A client with an empty queue in memory."""
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    migrate(engine)
    return TestClient(create_app(settings, Inbox(engine, settings)))


def test_health_and_supported(settings):
    with client_for(settings) as client:
        assert client.get("/health").json()["status"] == "ok"
        supported = client.get("/supported").json()
        assert "A01" in supported["ADT"]
        assert supported["ORU"] == ["R01"]


def test_convert_returns_fhir_bundle(sample, settings):
    with client_for(settings) as client:
        response = client.post("/convert", content=sample("adt_a01.hl7"), headers={"content-type": "text/plain"})
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/fhir+json"
        assert response.json()["resourceType"] == "Bundle"


def test_invalid_message_returns_operation_outcome(settings):
    with client_for(settings) as client:
        response = client.post("/convert", content="not hl7")
        assert response.status_code == 422
        body = response.json()
        assert body["resourceType"] == "OperationOutcome"
        assert body["issue"][0]["code"] == "structure"


def test_oversized_message_is_rejected(sample):
    with client_for(Settings(max_message_bytes=100)) as client:
        assert client.post("/convert", content=sample("adt_a01.hl7")).status_code == 413
        in_parts = iter([b"MSH" * 20, b"x" * 60])
        assert client.post("/convert", content=in_parts).status_code == 413


def test_message_is_stored_once_and_answered_with_an_ack(sample, settings):
    with client_for(settings) as client:
        for _ in range(2):
            response = client.post("/messages", content=sample("adt_a01.hl7"))
            assert response.status_code == 202 and "MSA|AA|MSG00001" in response.text
        assert client.post("/messages", content="garbage").status_code == 422


def test_database_down(sample):
    settings = Settings(database_url="postgresql+psycopg://u:p@127.0.0.1:1/x")
    with TestClient(create_app(settings, Inbox(make_engine(settings), settings))) as client:
        assert client.post("/messages", content=sample("adt_a01.hl7")).status_code == 503
        assert client.get("/readyz").status_code == 503
        assert client.get("/livez").status_code == 200


def test_login(sample):
    token = "t" * 32
    with client_for(Settings(api_tokens=("another" * 6, token))) as client:
        for path in ("/convert", "/messages"):
            assert client.post(path, content="x").status_code == 401
            assert client.post(path, content="x", headers={"Authorization": "Bearer wrong"}).status_code == 401
            answer = client.post(path, content=sample("adt_a01.hl7"), headers={"Authorization": f"Bearer {token}"})
            assert answer.status_code in (200, 202)


def test_fields_that_were_not_understood_are_reported(settings):
    text = "MSH|^~\\&|S|F|R|F|2026||ADT^A28|C1|P|2.5.1\rPID|1||X1^^^H^MR||Doe^J||19901399"
    with client_for(settings) as client:
        assert client.post("/convert", content=text).headers["x-not-understood"] == "PID-7"


def test_demo_page_and_everything_it_needs(settings):
    with client_for(settings) as client:
        page = client.get("/")
        assert page.status_code == 200 and "script-src 'self'" in page.headers["content-security-policy"]
        for address in re.findall(r'(?:src|href)="(/web/[^"]+)"', page.text):
            assert client.get(address).status_code == 200, address
        script = client.get("/web/app.js").text
        assert "innerHTML" not in script
        assert "style=" not in page.text and "<script>" not in page.text
