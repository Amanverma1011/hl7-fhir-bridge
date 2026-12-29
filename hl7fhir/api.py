"""REST API: convert HL7 v2 to FHIR over HTTP, or put a message into the queue.

Created On 5 November 2026
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError

from . import __version__, fhir_json
from .config import Settings
from .errors import BridgeError
from .fhir_client import FHIR_JSON
from .inbox import Inbox, make_engine
from .observability import RequestMiddleware
from .service import SUPPORTED_EVENTS, convert, decode_payload, process_message

WEB = Path(__file__).parent / "web"
EXAMPLE = (
    "MSH|^~\\&|EPIC|CITYHOSP|HL7FHIRBRIDGE|CITYHOSP|20261105083000+0530||ADT^A01^ADT_A01|MSG00001|P|2.5.1\r"
    "PID|1||MRN100234^^^CITYHOSP^MR||Sharma^Priya||19900214|F\r"
    "PV1|1|I|CARDIO^0412^A"
)
HL7_BODY: dict[str, Any] = {
    "requestBody": {"required": True, "content": {"text/plain": {"schema": {"type": "string"}, "example": EXAMPLE}}}
}


def operation_outcome(status: int, code: str, text: str) -> JSONResponse:
    body = {"resourceType": "OperationOutcome", "issue": [{"severity": "error", "code": code, "diagnostics": text}]}
    return JSONResponse(body, status_code=status, media_type=FHIR_JSON)


def create_app(settings: Settings | None = None, inbox: Inbox | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    inbox = inbox or Inbox(make_engine(settings), settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        inbox.engine.dispose()

    app = FastAPI(
        title="HL7 v2 → FHIR R4 Bridge",
        version=__version__,
        description="Converts HL7 v2 ADT and ORU messages into FHIR R4 transaction Bundles.",
        lifespan=lifespan,
        docs_url=None if settings.production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.production else "/openapi.json",
    )
    app.add_middleware(RequestMiddleware, max_body_bytes=settings.max_message_bytes, https=settings.production)

    def signed_in(authorization: Annotated[str | None, Header()] = None) -> None:
        given = (authorization or "").encode()
        # every token is compared, so the time taken says nothing.
        if settings.api_tokens and not any(
                [secrets.compare_digest(given, f"Bearer {t}".encode()) for t in settings.api_tokens]):
            raise HTTPException(401, "missing or wrong token", {"WWW-Authenticate": "Bearer"})

    @app.exception_handler(HTTPException)
    async def refused(_: Request, exc: HTTPException) -> JSONResponse:
        codes = {401: "login", 404: "not-found", 413: "too-costly"}
        response = operation_outcome(exc.status_code, codes.get(exc.status_code, "processing"), str(exc.detail))
        response.headers.update(exc.headers or {})
        return response

    @app.get("/health", include_in_schema=False)  # the former address
    @app.get("/livez", tags=["Ops"])
    async def livez() -> dict[str, Any]:
        """Is the process alive? Looks at nothing else: a restart does not repair the database."""
        return {"status": "ok", "version": __version__}

    @app.get("/readyz", tags=["Ops"])
    def readyz() -> JSONResponse:
        """Can it accept messages? The FHIR server does not matter: messages wait for it."""
        try:
            inbox.ping()
        except SQLAlchemyError:
            return JSONResponse({"database": "down"}, 503)
        return JSONResponse({"database": "ok"})

    @app.get("/supported")
    async def supported() -> dict[str, list[str]]:
        return {code: sorted(events) for code, events in SUPPORTED_EVENTS.items()}

    @app.post("/convert", summary="Convert one HL7 v2 message to a FHIR transaction Bundle",
              openapi_extra=HL7_BODY, dependencies=[Depends(signed_in)])
    async def convert_message(request: Request) -> Response:
        """Send the raw HL7 text as the body. Nothing is stored or sent anywhere."""
        text = decode_payload(await request.body())
        try:
            result = await run_in_threadpool(convert, text, settings)
        except BridgeError as exc:
            return operation_outcome(422, exc.issue_code, str(exc))
        headers = {"X-Not-Understood": ", ".join(result.warnings)} if result.warnings else {}
        return Response(fhir_json.dumps(result.bundle), media_type=FHIR_JSON, headers=headers)

    @app.post("/messages", summary="Accept one HL7 v2 message for delivery to the FHIR server",
              openapi_extra=HL7_BODY, dependencies=[Depends(signed_in)])
    async def receive(request: Request) -> Response:
        """The same as sending it over MLLP. The answer is the HL7 ACK: 202 accepted and stored,
        422 refused, 503 try again later."""
        text = decode_payload(await request.body())
        outcome = await run_in_threadpool(process_message, text, settings, inbox.add)
        status = 202 if outcome.ack_code == "AA" else 503 if outcome.temporary else 422
        return Response(outcome.ack, status, media_type="x-application/hl7-v2+er7")

    if not settings.production:
        app.mount("/web", StaticFiles(directory=WEB), name="web")

        @app.get("/", include_in_schema=False)
        async def demo_page() -> FileResponse:
            """Browser demo: pick a sample message and see the FHIR Bundle it becomes."""
            policy = "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'"
            return FileResponse(WEB / "index.html", headers={"Content-Security-Policy": policy})

    return app
