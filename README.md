# HL7 v2 → FHIR R4 Bridge

**Live demo → https://hl7-fhir-bridge.onrender.com/** (API docs at `/docs`). Use made-up messages only.

[![CI](https://github.com/Amanverma1011/hl7-fhir-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/Amanverma1011/hl7-fhir-bridge/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![FHIR](https://img.shields.io/badge/FHIR-R4-orange)
![License](https://img.shields.io/badge/license-MIT-green)

**A healthcare integration engine that turns the HL7 v2 messages hospitals send every day into FHIR R4 resources.**

Most hospital systems (EHRs, lab systems, radiology) still exchange data as **HL7 v2** messages over **MLLP**,
a format from the 1980s and 90s. Newer apps, analytics platforms and cloud health services (AWS HealthLake,
Azure Health Data Services, Google Cloud Healthcare API) expect **FHIR**. Integration engines such as Mirth
Connect, Rhapsody and InterSystems sit between the two. This project is a small, readable, tested version of
that layer.

```
 EHR / Lab system ──HL7 v2 over MLLP──▶ listener ──▶ PostgreSQL ──▶ worker ──▶ FHIR server
   (ADT, ORU)      ◀──── ACK after storing ──┘        queue        merge     (HAPI, Azure, GCP, AWS)
```

**Accepted means safe.** The sender gets its ACK after the message is stored, not before. It is delivered in order for
each patient, tried again during outages, and never lost or applied twice.

**A short message does not erase a long record.** A FHIR update replaces the whole resource, so a laboratory message with
only a name and a number would delete the patient's address. The bridge reads, merges and writes with a version check.

How it works and what happens when something fails: **[Architecture](docs/ARCHITECTURE.md)**.

> Not certified for clinical use. Test it with your own messages before relying on it.

> All sample data in this repository is synthetic. No real patient information is used.

---

## Features

- **MLLP listener** with TLS, client certificates and an address list. Handles split frames, several messages per
  connection, and messages that break off in the middle.
- **Durable queue** in PostgreSQL: encrypted, ordered per patient, repeated messages recognised, retries with growing
  pauses. What the FHIR server refuses is set aside, listed by `hl7fhir dead` and can be replayed.
- **REST API** (FastAPI): convert a message, or put it into the queue. Token login.
- **HL7 v2 parser** without dependencies: custom delimiters, repetitions, escape sequences, HL7 null (`""`), character
  sets from MSH-18.
- **Exact values**: `2.50` stays `2.50`, times get the right offset, what cannot be read is reported and not guessed.
- **Late messages**: an older message can fill gaps but never overwrites newer data.
- **ACK codes**: `AA` stored, `AR` this message type is not accepted here, `AE` something is missing or the bridge has a
  problem; the text says which.
- **Provenance**: every write links back to the HL7 message.
- **Operations**: JSON logs without patient data, Prometheus metrics, `/livez` and `/readyz`, a production mode that
  refuses unsafe settings.

## Supported messages

| HL7 v2 message | Meaning | FHIR resources produced |
|---|---|---|
| `ADT^A01` | Admit inpatient | Patient, Encounter (`in-progress`), Practitioner, AllergyIntolerance, Condition |
| `ADT^A02` | Transfer | Patient, Encounter (new location) |
| `ADT^A03` | Discharge | Patient, Encounter (`finished`, end time, discharge disposition), Condition |
| `ADT^A04` | Register outpatient | Patient, Encounter (`arrived`) |
| `ADT^A05` | Pre-admit | Patient, Encounter (`planned`) |
| `ADT^A06` `A07` `A08` `A13` | Change class / update / cancel discharge | Patient, Encounter |
| `ADT^A11` | Cancel admit | Patient, Encounter (`cancelled`) |
| `ADT^A28` `A31` | Add / update person | Patient |
| `ORU^R01` | Lab results | Patient, Encounter, DiagnosticReport, Observation |

Every bundle also contains a **Provenance** resource.

### Field mapping (main fields)

| HL7 v2 | FHIR R4 |
|---|---|
| PID-3 patient identifiers (CX) | `Patient.identifier` (OID → `urn:oid:`, otherwise a stable system URI) |
| PID-5 name, PID-7 birth date, PID-8 sex | `Patient.name`, `birthDate`, `gender` |
| PID-11 address, PID-13/14 phone & email | `Patient.address`, `Patient.telecom` |
| PID-16 marital status, PID-29/30 death | `maritalStatus`, `deceasedDateTime` / `deceasedBoolean` |
| PV1-2 patient class | `Encounter.class` (v3 ActCode: IMP, EMER, AMB, PRENC) |
| PV1-3 location, PV1-19 visit number | `Encounter.location`, `Encounter.identifier` |
| PV1-7/8/9/17 attending, referring, consulting, admitting | `Practitioner` (only with an id) + `Encounter.participant` |
| PV1-14 admit source, PV1-36 discharge disposition | `Encounter.hospitalization` |
| PV1-44/45 admit / discharge time | `Encounter.period` |
| AL1 allergy (type, code, severity, reaction) | `AllergyIntolerance` (category, criticality, reaction) |
| DG1 diagnosis (ICD-10) | `Condition` (encounter-diagnosis, provisional / confirmed) |
| OBR order, OBR-25 result status | `DiagnosticReport` (status, category, issued) |
| OBX-2/5 value (NM, SN, ST/TX/FT, CE/CWE, DT/TS, TM) | `valueQuantity`, `valueRange`, `valueRatio`, `valueString`, `valueCodeableConcept`, `valueDateTime`, `valueTime` |
| OBX-6 units (UCUM), OBX-7 reference range, OBX-8 flags | `Quantity.unit/code`, `referenceRange`, `interpretation` |
| OBX of type ED | `DiagnosticReport.presentedForm`, usually a PDF |
| NTE after OBR / after OBX | `DiagnosticReport.conclusion` / `Observation.note` |

Coding systems are mapped to FHIR URIs: `LN` → LOINC, `SCT` → SNOMED CT, `I10` → ICD-10, `RXNORM`, `NDC`,
`CPT`, `CVX`, `UCUM` and `HL7nnnn` → `http://terminology.hl7.org/CodeSystem/v2-nnnn`.

---

## Quick start

Requires **Python 3.11+**.

```bash
git clone https://github.com/Amanverma1011/hl7-fhir-bridge.git
cd hl7-fhir-bridge
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

### 1. Convert a file

```bash
hl7fhir convert samples/oru_r01.hl7
```

<details>
<summary>Example output (one Observation from the bundle, slightly trimmed)</summary>

```json
{
  "resourceType": "Observation",
  "identifier": [{ "system": "http://hospital.example.org/identifiers/observation", "value": "FIL9982-10839-9" }],
  "status": "final",
  "category": [{ "coding": [{ "system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory" }] }],
  "code": { "coding": [{ "system": "http://loinc.org", "code": "10839-9", "display": "Troponin I.cardiac [Mass/volume] in Serum or Plasma" }] },
  "subject": { "reference": "urn:uuid:429b10b3-d954-564d-8122-1f047db305a0" },
  "effectiveDateTime": "2026-11-05T09:00:00+05:30",
  "valueQuantity": { "value": 2.31, "unit": "ng/mL", "system": "http://unitsofmeasure.org", "code": "ng/mL" },
  "interpretation": [{ "coding": [{ "system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation", "code": "HH", "display": "Critical high" }] }],
  "note": [{ "text": "Critical value phoned to Dr. Rao at 10:12 and read back." }],
  "referenceRange": [{ "low": { "value": 0.0, "unit": "ng/mL" }, "high": { "value": 0.04, "unit": "ng/mL" }, "text": "0.00-0.04" }]
}
```
</details>

### 2. Run the whole bridge

With Docker, including a FHIR server:

```bash
docker compose up --build
hl7fhir send samples/adt_a01.hl7
curl "http://localhost:8080/fhir/Patient?identifier=MRN100234"
```

Or in three terminals, with any FHIR R4 server and a SQLite file as the queue:

```bash
hl7fhir serve-mllp                                            # port 2575
FHIR_SERVER_URL=http://localhost:8080/fhir WORKERS=1 hl7fhir worker
hl7fhir send samples/adt_a01.hl7
```

```
MSH|^~\&|HL7FHIRBRIDGE|CITYHOSP|EPIC|CITYHOSP|20261105...||ACK^A01^ACK|90F49F5F2AC1427ABA6F|P|2.5.1
MSA|AA|MSG00001|Message accepted
```

### 3. Run the REST API

```bash
hl7fhir serve-api                          # demo page at http://127.0.0.1:8000, API at /docs
curl -X POST --data-binary @samples/adt_a01.hl7 http://127.0.0.1:8000/convert
```

| Endpoint | Description |
|---|---|
| `POST /convert` | Returns the FHIR `Bundle`. Nothing is stored or sent. |
| `POST /messages` | The same as MLLP: stores the message and answers with the HL7 ACK. `202`, `422` refused, `503` try again. |
| `GET /supported` | Supported message types and trigger events. |
| `GET /livez`, `/readyz` | For the orchestrator. |

### Production

The image runs with `ENVIRONMENT=production` and refuses to start until the settings are safe. It lists what is missing.
Three processes from one image, any number of each:

```bash
docker build -t hl7-fhir-bridge .
docker run --env-file production.env hl7-fhir-bridge hl7fhir migrate
docker run --env-file production.env hl7-fhir-bridge hl7fhir serve-mllp
docker run --env-file production.env hl7-fhir-bridge hl7fhir worker
docker run --env-file production.env hl7-fhir-bridge hl7fhir serve-api
```

A public demo of the page needs `ENVIRONMENT=development`, and must never see real patients.

---

## Configuration

[.env.example](.env.example) explains every setting. Nothing is needed to run locally.

| Command | |
|---|---|
| `hl7fhir status` | How many messages wait, and for how long |
| `hl7fhir dead` | Messages the FHIR server refused; `--show ID` prints one with the server's answer |
| `hl7fhir replay ID` / `all` | Try them again |
| `hl7fhir discard ID` | Delete one |
| `hl7fhir new-key` | A key for `ENCRYPTION_KEYS` |

## Project structure

```
hl7fhir/
├── parser.py         HL7 v2 parser: delimiters, escapes, segments, field access
├── datatypes.py      HL7 dates, numbers, codes and identifiers → FHIR
├── people.py         HL7 names, addresses and phone numbers → FHIR
├── vocabulary.py     Codes of HL7 v2 and their FHIR counterparts
├── bundle.py         Collects resources, and says how each may be written
├── map_patient.py    Patient, visit and doctors
├── map_admission.py  ADT messages
├── map_results.py    ORU messages
├── map_values.py     Values, documents, reference ranges
├── ack.py            HL7 ACK builder (AA / AE / AR with ERR segment)
├── service.py        Receive one message: decode, convert, store, acknowledge
├── inbox.py          The queue in PostgreSQL
├── worker.py         Takes messages from the queue
├── delivery.py       Merges a message into what the FHIR server has
├── fhir_client.py    Talks to the FHIR server
├── mllp.py           MLLP listener and client
├── api.py, web/      REST API and demo page
├── observability.py  Metrics, JSON logs, request middleware
├── config.py         Settings and the production safety check
└── migrations/       Database changes (Alembic)
```

## Testing

```bash
pytest
ruff check . && mypy
```

Set `TEST_DATABASE_URL` to run the queue tests on PostgreSQL as well (its tables are dropped). Set `FHIR_URL` to send
messages the whole way into a real FHIR server; CI does this with HAPI FHIR.

`tests/test_safety.py` holds the cases where data could get lost or reach the wrong patient, `tests/test_delivery.py`
what is in the FHIR server afterwards.

## Limitations and roadmap

- [ ] Merging patients (`ADT^A40`), more message types (`SIU`, `ORM`/`OML`, `MDM`, `VXU`) and batch files
- [ ] Location and Organization resources (currently `Encounter.location` is display text only)
- [ ] SMART Backend Services login. Until then a token file that something else renews
- [ ] Validation against national profiles

## Standards referenced

- [HL7 v2.5.1](https://www.hl7.org/implement/standards/product_brief.cfm?product_id=144) messaging standard
- [HL7 FHIR R4](https://hl7.org/fhir/R4/)
- [HL7 v2-to-FHIR mapping guide](https://build.fhir.org/ig/HL7/v2-to-fhir/)
- [MLLP transport](https://www.hl7.org/implement/standards/product_brief.cfm?product_id=55)

## License

[MIT](LICENSE) © 2026 Aman Verma ([@Amanverma1011](https://github.com/Amanverma1011))
