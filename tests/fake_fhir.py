"""A small FHIR server in memory: identifier search and transactions with ifMatch and ifNoneExist.

Created On 29 December 2026
"""

from __future__ import annotations

import copy
import re
from typing import Any
from urllib.parse import parse_qs, unquote

import httpx

from hl7fhir import fhir_json
from hl7fhir.fhir_client import FhirClient


class FakeFhir:
    def __init__(self) -> None:
        self.store: dict[str, dict[str, Any]] = {}  # "patient/1" -> resource
        self.answer: httpx.Response | Exception | None = None  # set to simulate an outage
        self.before_transaction: Any = None  # called once, to simulate somebody else
        self.transactions = 0
        self.requests: list[httpx.Request] = []

    def client(self) -> FhirClient:
        return FhirClient("https://fhir.test/fhir", token="secret", transport=httpx.MockTransport(self.handle))

    def all(self, resource_type: str) -> list[dict[str, Any]]:
        return [r for r in self.store.values() if r["resourceType"] == resource_type]

    def one(self, resource_type: str) -> dict[str, Any]:
        (resource,) = self.all(resource_type)
        return resource

    def _match(self, resource_type: str, tokens: str) -> list[dict[str, Any]]:
        wanted = set()
        for token in re.split(r"(?<!\\),", tokens):
            system, value = re.split(r"(?<!\\)\|", token, maxsplit=1)
            wanted.add((system, re.sub(r"\\(.)", r"\1", value)))
        return [r for r in self.all(resource_type)
                if wanted & {(i.get("system"), i.get("value")) for i in r.get("identifier", [])}]

    def _write(self, resource_type: str, resource: dict[str, Any], rid: str | None = None) -> str:
        rid = rid or str(len(self.store) + 1)
        old = self.store.get(f"{resource_type}/{rid}")
        version = int(old["meta"]["versionId"]) + 1 if old else 1
        meta = {**resource.get("meta", {}), "versionId": str(version)}
        self.store[f"{resource_type}/{rid}"] = {**copy.deepcopy(resource), "id": rid, "meta": meta}
        return f"{resource_type}/{rid}"

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is not None:
            return self.answer
        path = request.url.path.removeprefix("/fhir/")
        if path.endswith("/_search"):
            kind = path.split("/")[0]
            found = self._match(kind, parse_qs(request.content.decode())["identifier"][0])
            entries = [{"resource": r} for r in found]
            return self._json({"resourceType": "Bundle", "type": "searchset", "entry": entries})
        if self.before_transaction:
            action, self.before_transaction = self.before_transaction, None
            action()
        return self._transaction(fhir_json.loads(request.content))

    def _json(self, data: Any, status: int = 200) -> httpx.Response:
        return httpx.Response(status, content=fhir_json.dumps(data).encode())

    def _transaction(self, bundle: dict[str, Any]) -> httpx.Response:
        backup, refs, answers, pending = copy.deepcopy(self.store), {}, [], []
        for entry in bundle["entry"]:
            request, resource = entry["request"], entry["resource"]
            kind = resource["resourceType"]
            if request["method"] == "PUT":
                current = self.store[request["url"]]
                if request.get("ifMatch") != f'W/"{current["meta"]["versionId"]}"':
                    self.store = backup
                    return httpx.Response(409)
                assert resource["id"] == request["url"].split("/")[1]
                refs[entry["fullUrl"]] = request["url"]
                pending.append((kind, resource, resource["id"]))
                answers.append("200 OK")
                continue
            query = unquote(request.get("ifNoneExist", "")).removeprefix("identifier=")
            found = self._match(kind, query) if query else []
            if len(found) > 1:
                self.store = backup
                return httpx.Response(412)
            if found:
                refs[entry["fullUrl"]] = f"{kind}/{found[0]['id']}"
                answers.append("200 OK")
            else:
                url = self._write(kind, resource)
                refs[entry["fullUrl"]] = url
                pending.append((kind, resource, url.split("/")[1]))
                answers.append("201 Created")
        for kind, resource, rid in pending:
            text = fhir_json.dumps(resource)
            for urn, url in refs.items():
                text = text.replace(f'"{urn}"', f'"{url}"')
            assert "urn:uuid:" not in text, "a reference to something that is not in the bundle"
            if self.store[f"{kind}/{rid}"].get("meta", {}).get("versionId") == "1" and f"{kind}/{rid}" not in backup:
                self.store.pop(f"{kind}/{rid}")
            self._write(kind, fhir_json.loads(text), rid)
        self.transactions += 1
        return self._json({"resourceType": "Bundle", "type": "transaction-response",
                           "entry": [{"response": {"status": s}} for s in answers]})
