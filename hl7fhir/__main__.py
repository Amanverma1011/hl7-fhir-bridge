"""Command line: ``hl7fhir convert|send|serve-api|serve-mllp|worker|migrate|status|dead|replay|discard|new-key``.

Created On 5 November 2026
"""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import ssl
import sys
import threading
from pathlib import Path

from dotenv import load_dotenv

from . import fhir_json
from .config import Settings
from .errors import BridgeError
from .observability import configure_logging


def _read(path: str) -> str:
    from .service import decode_payload

    return decode_payload(sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hl7fhir", description="HL7 v2 → FHIR R4 bridge")
    sub = parser.add_subparsers(dest="command", required=True)

    c = sub.add_parser("convert", help="convert an HL7 file (or - for stdin) and print the FHIR Bundle")
    c.add_argument("file")
    c.add_argument("--compact", action="store_true", help="print JSON on one line")

    a = sub.add_parser("serve-api", help="run the REST API")
    a.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    a.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))

    sub.add_parser("serve-mllp", help="run the MLLP listener; messages are stored, `worker` delivers them")
    sub.add_parser("worker", help="deliver stored messages to the FHIR server")
    sub.add_parser("migrate", help="create or update the tables")
    sub.add_parser("status", help="how many messages wait, and for how long")
    dead = sub.add_parser("dead", help="list messages the FHIR server refused")
    dead.add_argument("--show", type=int, metavar="ID", help="print the message and the answer; contains patient data")
    replay = sub.add_parser("replay", help="try a refused message again")
    replay.add_argument("id", help="a number from `dead`, or `all`")
    discard = sub.add_parser("discard", help="delete a refused message")
    discard.add_argument("id", type=int)
    sub.add_parser("new-key", help="print a key for ENCRYPTION_KEYS")

    s = sub.add_parser("send", help="send an HL7 file to an MLLP listener and print the ACK")
    s.add_argument("file")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=2575)
    s.add_argument("--tls", action="store_true")
    s.add_argument("--ca", help="file with the certificate authority of the listener")
    s.add_argument("--cert", help="file with the client certificate and key")
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv(".env")
    args = _parser().parse_args(argv)
    if args.command == "new-key":
        from cryptography.fernet import Fernet

        print(Fernet.generate_key().decode())
        return 0
    if args.command == "send":
        from .mllp import send_message

        tls = ssl.create_default_context(cafile=args.ca) if args.tls else None
        if tls and args.cert:
            tls.load_cert_chain(args.cert)
        print(asyncio.run(send_message(args.host, args.port, _read(args.file), tls=tls)).replace("\r", "\n"))
        return 0

    configure_logging(os.environ.get("LOG_LEVEL", "INFO"))
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1
    if args.command == "convert":
        from .service import convert

        try:
            result = convert(_read(args.file), settings)
        except BridgeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if result.warnings:
            print(f"not understood: {', '.join(result.warnings)}", file=sys.stderr)
        print(fhir_json.dumps(result.bundle, indent=None if args.compact else 2))
        return 0
    return _with_database(args, settings)


def _with_database(args: argparse.Namespace, settings: Settings) -> int:
    from .inbox import Inbox, make_engine, migrate

    engine = make_engine(settings)
    inbox = Inbox(engine, settings)
    if args.command == "migrate" or engine.dialect.name == "sqlite":
        migrate(engine)
    if args.command.startswith("serve") or args.command == "worker":
        from prometheus_client import start_http_server

        if port := int(os.environ.get("METRICS_PORT", "0")):
            start_http_server(port)  # its own port, so that metrics are never public by accident

    if args.command == "serve-api":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(settings, inbox), host=args.host, port=args.port, access_log=False, log_config=None,
                    server_header=False)
    elif args.command == "serve-mllp":
        from .mllp import run_mllp

        asyncio.run(run_mllp(settings, inbox.add))
    elif args.command == "worker":
        from .worker import run_worker

        if not settings.fhir_server_url:
            print("Configuration error: the worker needs FHIR_SERVER_URL", file=sys.stderr)
            return 1
        stop = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
        run_worker(settings, inbox, stop)
    elif args.command == "status":
        counts = inbox.counts()
        print(f"{counts['pending']} waiting (oldest {inbox.oldest_pending_seconds():.0f} s), {counts['dead']} refused, "
              f"{counts['delivered']} delivered in the last {settings.retention_days} days")
    elif args.command == "dead":
        for row in inbox.dead():
            if args.show is None:
                print(f"{row.id}  {row.received_at:%Y-%m-%d %H:%M}  {row.message_type}  {row.control_id}  {row.error}")
            elif args.show == row.id:
                print(inbox.open(row.payload).replace("\r", "\n"))
                if row.error_detail:
                    print("\n--- answer of the FHIR server ---\n" + inbox.open(row.error_detail))
    elif args.command in ("replay", "discard"):
        row_id = None if args.id == "all" else int(args.id)
        count = inbox.replay(row_id) if args.command == "replay" or row_id is None else inbox.discard(row_id)
        print(f"{count} message(s)")
        return 0 if count else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
