# Changelog

## 0.2.0

**Changes for users**
- `serve-mllp` stores messages. A separate `hl7fhir worker` delivers them.
- `POST /messages` replaces `/convert?forward=true`. `/metrics` moved to its own port.
- Identifiers of results, reports, allergies and diagnoses changed. Results from 0.1 are not recognised and would be created again.
- Laboratory messages use `ifNoneExist` for Patient and Encounter instead of an update.
- Production mode needs PostgreSQL, keys, tokens and the settings marked (P) in `.env.example`.

**Fixed: wrong patient**
- Results of several patients in one message all went to the first patient.
- Equal order, patient or visit numbers from two hospitals overwrote each other.
- The rest of a message that broke off could be joined with the next one.

**Fixed: lost data**
- A laboratory message erased the patient's address, phone and other numbers, and reopened finished visits.
- `AA` was sent although no FHIR server was configured, and a redirect or a web page counted as delivered.
- Repeated tests, panels with one sample number, several coded values, PDF reports, and text after an unescaped `&` were dropped.
- One message the FHIR server refused blocked the whole feed forever.

**Fixed: changed values**
- `2.50` became `2.5`. Summer time was ignored. `1_000` was read as 1000.

**Fixed: other**
- The Docker image could not be built and the demo page was missing: `web/` was not in the repository.
- The image could not start as a demo: its user had no folder for the SQLite file.
- Training messages, and messages that do not say what they are (MSH-11), were accepted. The API had no login.
- The demo page was wider than a small phone.
