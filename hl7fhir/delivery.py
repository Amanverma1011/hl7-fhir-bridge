"""Bring a converted message into a FHIR server without damaging what is there.

A FHIR update replaces the whole resource. A short message would therefore erase everything it does
not mention. So the current resource is read, the message is merged into it, and the result is
written only if nobody changed the resource in the meantime (`ifMatch`).

Created On 29 December 2026
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from .bundle import CREATE, MERGE, Plan, Resource
from .errors import DeliveryError, TemporaryError
from .fhir_client import Conflict, FhirClient
from .service import ConversionResult

ATTEMPTS = 5


def deliver(result: ConversionResult, client: FhirClient) -> int:
    """Write one message. Returns how many resources were written. Can be repeated safely."""
    for _ in range(ATTEMPTS):
        try:
            bundle, must_be_new = resolve(result, client)
            if not bundle["entry"]:
                return 0
            statuses = client.transaction(bundle)
        except Conflict:
            continue
        # "create if it does not exist" answers 200 if somebody created it first. then our data is
        # not in it yet, so go again and merge.
        if all(statuses[n].startswith("201") for n in must_be_new):
            return len(bundle["entry"])
    raise TemporaryError("The resources kept changing while they were updated")


def resolve(result: ConversionResult, client: FhirClient) -> tuple[Resource, list[int]]:
    """Turn the converted bundle into one that fits the current state of the server."""
    entries = [e for e in result.bundle["entry"] if e["fullUrl"] in result.plans]
    existing = _look_up(entries, result.plans, client)
    refs = {url: f"{r['resourceType']}/{r['id']}" for url, r in existing.items()}
    stamp_url = f"{result.identifier_base}/message-time"

    out: list[dict[str, Any]] = []
    must_be_new: list[int] = []
    written: list[str] = []
    for entry in entries:
        url, plan = entry["fullUrl"], result.plans[entry["fullUrl"]]
        new = _rewrite(entry["resource"], refs)
        old = existing.get(url)
        if old is not None:
            _check_owner(entry["resource"], old, refs)
            if plan.mode == CREATE:
                continue
            merged = _combine(new, old, plan, result.message_time, stamp_url)
            if merged is None:
                continue
            request = {"method": "PUT", "url": refs[url]}
            if version := (old.get("meta") or {}).get("versionId"):
                request["ifMatch"] = f'W/"{version}"'
            out.append({"fullUrl": url, "resource": merged, "request": request})
        else:
            if plan.mode != CREATE:
                must_be_new.append(len(out))
                _stamp(new, result.message_time, stamp_url)
            query = entry["request"].get("ifNoneExist") or entry["request"]["url"].partition("?")[2]
            request = {"method": "POST", "url": new["resourceType"], "ifNoneExist": query}
            out.append({"fullUrl": url, "resource": new, "request": request})
        written.append(refs.get(url, url))
    if out:
        provenance = result.bundle["entry"][-1]
        resource = {**provenance["resource"], "target": [{"reference": ref} for ref in written]}
        out.append({**provenance, "resource": resource})
    return {"resourceType": "Bundle", "type": "transaction", "entry": out}, must_be_new


def _look_up(entries: list[dict[str, Any]], plans: dict[str, Plan], client: FhirClient) -> dict[str, Resource]:
    keys: dict[str, dict[str, tuple[str, str]]] = {}
    for e in entries:
        i = plans[e["fullUrl"]].identifier
        keys.setdefault(e["resource"]["resourceType"], {})[e["fullUrl"]] = (i["system"], i["value"])
    existing = {}
    for resource_type, by_url in keys.items():
        found = client.find(resource_type, by_url.values())
        for url, key in by_url.items():
            matches = found[key]
            if len(matches) > 1 and resource_type != "Practitioner":
                raise DeliveryError(f"{len(matches)} {resource_type} resources have the same identifier")
            if matches:
                existing[url] = min(matches, key=lambda r: str(r["id"]))
    return existing


def _rewrite(node: Any, refs: dict[str, str]) -> Any:
    if isinstance(node, dict):
        return {k: refs.get(v, v) if k == "reference" and isinstance(v, str) else _rewrite(v, refs)
                for k, v in node.items()}
    return [_rewrite(v, refs) for v in node] if isinstance(node, list) else node


def _check_owner(new: Resource, old: Resource, refs: dict[str, str]) -> None:
    """Never touch a resource of a different patient, whatever its identifier says."""
    mine = (new.get("subject") or new.get("patient") or {}).get("reference")
    theirs = re.search(r"Patient/([^/]+)", str((old.get("subject") or old.get("patient") or {}).get("reference") or ""))
    if mine and theirs and refs.get(mine) != f"Patient/{theirs.group(1)}":
        raise DeliveryError(f"The existing {old['resourceType']} belongs to a different patient")


def _stamp(resource: Resource, moment: str | None, url: str) -> None:
    others = [e for e in resource.get("extension") or [] if e.get("url") != url]
    if moment:
        resource["extension"] = [*others, {"url": url, "valueInstant": moment}]


def _is_older(moment: str | None, old: Resource, url: str) -> bool:
    last = next((e.get("valueInstant") for e in old.get("extension") or [] if e.get("url") == url), None)
    return bool(moment and last) and datetime.fromisoformat(str(moment)) < datetime.fromisoformat(str(last))


def _combine(new: Resource, old: Resource, plan: Plan, moment: str | None, stamp_url: str) -> Resource | None:
    """The resource to write, or None if there is nothing to do."""
    older = _is_older(moment, old, stamp_url)
    # the narrative describes the old content. version and time are the server's business.
    current = {k: v for k, v in old.items() if k not in ("meta", "text")}
    if plan.mode == MERGE:
        mine = {k: v for k, v in new.items() if not (k in plan.only_new and k in current)}
        if older:  # arrived late: may fill gaps, not change anything
            merged = {**mine, **current}
            if any(k.startswith("deceased") for k in current):
                merged = {k: v for k, v in merged.items() if not k.startswith("deceased") or k in current}
        else:
            if any(k.startswith("deceased") for k in mine):
                current = {k: v for k, v in current.items() if not k.startswith("deceased")}
            merged = {**current, **mine}
            for part in ("period", "hospitalization"):
                if part in current and part in mine:
                    merged[part] = {**current[part], **mine[part]}
            for path in plan.clear:
                _remove(merged, path)
        merged["identifier"] = _union(current.get("identifier"), mine.get("identifier"),
                                      lambda i: (i.get("system"), i.get("value")))
    elif older:
        return None
    elif new["resourceType"] == "DiagnosticReport":  # laboratories send a report in parts
        merged = {**current, **new}
        if results := _union(current.get("result"), new.get("result"), lambda r: r.get("reference")):
            merged["result"] = results
    else:
        merged = {**new, "id": old["id"]}
        if "extension" in current:
            merged["extension"] = current["extension"]
    if not older:
        _stamp(merged, moment, stamp_url)
    unchanged = {k: v for k, v in old.items() if k not in ("meta", "text")}
    if merged == unchanged:
        return None
    return {**merged, **({"meta": m} if (m := _kept_meta(old)) else {})}


def _kept_meta(old: Resource) -> dict[str, Any]:
    return {k: v for k, v in (old.get("meta") or {}).items() if k in ("profile", "security", "tag")}


def _union(old: list[Any] | None, new: list[Any] | None, key: Any) -> list[Any]:
    fresh = {key(item): item for item in new or []}
    return [*(fresh.pop(key(item), item) for item in old or []), *fresh.values()]


def _remove(resource: Resource, path: str) -> None:
    parent, _, name = path.rpartition(".")
    holder = resource.get(parent) if parent else resource
    if isinstance(holder, dict):
        # a copy, because the part may belong to the resource that was read.
        holder = {k: v for k, v in holder.items() if k != name}
        if not parent:
            resource.pop(name, None)
        elif holder:
            resource[parent] = holder
        else:
            resource.pop(parent)
