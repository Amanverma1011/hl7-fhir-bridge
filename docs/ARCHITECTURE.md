# Architecture

## The two promises

1. **What was acknowledged is not lost.** After an `AA` the sender deletes its copy.
2. **No data reaches the wrong patient, and no message damages a record.** If in doubt, a message is set aside for a person.

## Overview

```mermaid
flowchart LR
    S[EHR, laboratory] -->|HL7 v2 over MLLP, TLS| L[serve-mllp]
    A[other systems] -->|HTTPS| P[serve-api]
    L & P -->|"1. convert to check, 2. store"| Q[(PostgreSQL)]
    L -->|3. ACK| S
    Q --> W["worker, any number"]
    W -->|"read, merge, write if unchanged"| F[(FHIR server)]
```

| Layer | Modules | Knows about |
|---|---|---|
| Language | `parser`, `datatypes`, `vocabulary`, `bundle`, `map_*`, `ack` | HL7 and FHIR; no network or database |
| Receive | `service`, `mllp`, `api` | the queue |
| Keep | `inbox` | PostgreSQL |
| Deliver | `worker`, `delivery`, `fhir_client` | the queue and the FHIR server |

The queue holds the original HL7 text. A message is converted again when it is delivered, so after a correction in the mapping a refused message can simply be replayed.

## Receiving

A message is converted before it is stored. The sender learns at once if something is missing.

| Situation | Answer |
|---|---|
| Stored, or exactly this message is already stored | `AA` |
| Message type, event or processing id (training, test) not accepted | `AR` |
| Required field missing | `AE` |
| Database down | `AE`, "please send it again" |
| A message breaks off and the next one starts | The rest is dropped, the next one is handled on its own |

## Delivering

A worker locks the oldest message whose patient has no earlier message waiting. So each patient's messages stay in order while different patients go in parallel. If a worker dies, PostgreSQL releases the lock.

**How a message is written** depends on what it knows:

| | Resource exists | Does not exist |
|---|---|---|
| ADT: patient, visit | Merge. Empty field: keep. HL7 null `""`: delete | Create |
| ORU: patient, visit; any message: doctors | Leave alone | Create |
| Results, allergies, diagnoses | Replace. Reports collect their results | Create |

- **Changed by somebody else in the meantime:** the write has a version check and starts again from the new state.
- **Older message arrives late:** resources carry the time of the last message (an extension). An older one fills gaps only.
- **Existing resource belongs to a different patient, or two patients have the number:** set aside, nothing is written.
- **Everything or nothing:** one FHIR transaction per message.

| The FHIR server says | Then |
|---|---|
| Nothing, 5xx, 429, 401, 403, 404, a redirect, a web page | Try again after 2, 4, 8 ... 60 seconds, for as long as it takes |
| 409, 412 | Read again at once, five times |
| 400, 413, 415, 422 | Set aside. The next message of this patient goes on |

## Who is who

A number is only unique together with who gave it. Two hospitals can both have a patient 1001 and an order 5.

| | Recognised by |
|---|---|
| Patient | Assigning authority + number, preferring the medical record number |
| Visit | The same; without an authority: the patient + number |
| Order | Sending system + order number + panel. Laboratories give one number to a whole sample |
| Result | Order + test + sub-id; the same test again in one order gets a number |

Without an assigning authority, production refuses a patient unless `DEFAULT_AUTHORITY` says whose numbers they are.

## Security

| Risk | Answer |
|---|---|
| Unsafe setting in production | The service does not start, and lists what is wrong |
| Anybody can send messages | Address list or client certificates; tokens on the API |
| Stolen database | Messages are encrypted; delivered ones are deleted after `RETENTION_DAYS` |
| Patient data in logs | Logs have type, control id and outcome. The FHIR server's answer to a refused message can contain data, so it is stored encrypted |
| Patient numbers in addresses | Searches use POST |

Left to the platform in front: TLS for the API, rate limits, backups of PostgreSQL.

## Running it

- Migrate first, then start the new version.
- Alert on: `hl7fhir_messages{status="dead"}` above 0, `hl7fhir_oldest_pending_seconds` growing, `/readyz` failing.
- Refused message: `hl7fhir dead`, `hl7fhir dead --show ID`, correct the cause, `hl7fhir replay ID`.

## Limits

- ADT events that merge or link patients (A40) are refused with `AR`. Somebody has to merge them in the FHIR server.
- A visit without any number, and without an admission time, becomes a new Encounter per message.
- If a worker dies between the answer of the FHIR server and its own commit, the message is delivered again. That changes nothing, except that a second Provenance may appear.
- Text of a result that is changed by hand in the FHIR server is replaced by the next message about that result.
- Mapping follows the HL7 v2-to-FHIR guide in spirit, not in every field. It is not validated against national profiles.
