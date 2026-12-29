"""Client for a FHIR R4 server (HAPI, Azure, Google, AWS HealthLake...).

An answer counts as success only if it proves that everything was stored.

Created On 5 November 2026
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import httpx

from . import fhir_json
from .config import Settings
from .errors import DeliveryError, TemporaryError

FHIR_JSON = "application/fhir+json"
SEARCH_CHUNK = 20
Key = tuple[str, str]  # identifier system and value


class Conflict(Exception):
    """Somebody else changed or created the resource in the meantime. Read again and retry."""


class FhirClient:
    def __init__(self, base_url: str, token: str | None = None, timeout: float = 15.0,
                 transport: httpx.BaseTransport | None = None, token_file: str | None = None) -> None:
        self._token, self._token_file = token, token_file
        # no-cache: hapi and others may answer a repeated search from memory, which hides new resources.
        headers = {"Accept": FHIR_JSON, "Cache-Control": "no-cache"}
        self._client = httpx.Client(base_url=base_url.rstrip("/") + "/", headers=headers, timeout=timeout,
                                    transport=transport)

    @classmethod
    def from_settings(cls, settings: Settings) -> FhirClient | None:
        if not settings.fhir_server_url:
            return None
        return cls(settings.fhir_server_url, settings.fhir_auth_token, settings.fhir_timeout_seconds,
                   token_file=settings.fhir_token_file)

    def _post(self, path: str, content: str, content_type: str) -> dict[str, Any]:
        headers = {"Content-Type": content_type}
        try:
            # read each time: cloud tokens live for an hour and something else renews the file.
            token = Path(self._token_file).read_text().strip() if self._token_file else self._token
            if token:
                headers["Authorization"] = f"Bearer {token}"
            response = self._client.post(path, content=content.encode(), headers=headers)
        except (httpx.HTTPError, OSError) as exc:
            raise TemporaryError(f"FHIR server unreachable ({type(exc).__name__})") from exc
        status = response.status_code
        if status in (409, 412):
            raise Conflict(f"HTTP {status}")
        if status in (400, 413, 415, 422):
            error = DeliveryError(f"FHIR server rejected the message (HTTP {status})")
            error.detail = response.text[:4000]  # may contain patient data: stored encrypted, never logged
            raise error
        if status not in (200, 201):
            # also 401, 403 and 404: a wrong setting is not the fault of the message.
            raise TemporaryError(f"FHIR server answered HTTP {status}")
        try:
            data = fhir_json.loads(response.content)
        except ValueError:
            data = None
        if not isinstance(data, dict) or data.get("resourceType") != "Bundle":
            raise TemporaryError("FHIR server gave an answer that is not a Bundle")
        return data

    def find(self, resource_type: str, wanted: Iterable[Key]) -> dict[Key, list[dict[str, Any]]]:
        """Look up resources by identifier. A POST search keeps patient numbers out of addresses and logs."""
        keys = list(dict.fromkeys(wanted))
        found: dict[Key, list[dict[str, Any]]] = {key: [] for key in keys}
        for start in range(0, len(keys), SEARCH_CHUNK):
            tokens = ",".join("|".join(re.sub(r"([\\,$|])", r"\\\1", part) for part in key)
                              for key in keys[start:start + SEARCH_CHUNK])
            form = str(httpx.QueryParams({"identifier": tokens, "_count": "200"}))
            page = self._post(f"{resource_type}/_search", form, "application/x-www-form-urlencoded")
            if any(link.get("relation") == "next" for link in page.get("link") or []):
                raise DeliveryError(f"Too many {resource_type} resources have the same identifier")
            for entry in page.get("entry") or []:
                resource = entry.get("resource") or {}
                # compare again: a server that does not know a search parameter may ignore it.
                if resource.get("resourceType") == resource_type:
                    for i in resource.get("identifier") or []:
                        if (key := (i.get("system"), i.get("value"))) in found and resource not in found[key]:
                            found[key].append(resource)
        return found

    def transaction(self, bundle: dict[str, Any]) -> list[str]:
        """Store everything or nothing. Returns the HTTP status of each entry."""
        answer = self._post("", fhir_json.dumps(bundle), FHIR_JSON)
        entries = answer.get("entry") or []
        if answer.get("type") != "transaction-response" or len(entries) != len(bundle["entry"]):
            raise TemporaryError("FHIR server did not confirm the transaction")
        return [str((e.get("response") or {}).get("status", "")) for e in entries]

    def close(self) -> None:
        self._client.close()
