"""Runtime settings, read from environment variables (see .env.example).

With ENVIRONMENT=production the service refuses to start on an unsafe setting. The Docker image
sets it, so a forgotten variable stops a deployment instead of opening it.

Created On 5 November 2026
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field

from cryptography.fernet import Fernet

from .datatypes import check_timezone

EXAMPLE_BASE = "http://hospital.example.org/identifiers"
UNSET_TIMEZONE = "+00:00"


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else default


def _list(name: str) -> tuple[str, ...]:
    return tuple(v.strip() for v in (_env(name) or "").split(",") if v.strip())


def _flag(name: str) -> bool:
    return (_env(name) or "").lower() in ("1", "true", "yes")


@dataclass(frozen=True)
class Settings:
    environment: str = "development"
    # base uri for identifier systems that the sending system doesn't give as an oid/url.
    # never change it later: resources would no longer be recognised.
    identifier_system_base: str = EXAMPLE_BASE
    # who gave patient and visit numbers that come without an assigning authority. set it only if all
    # senders use the numbers of the same hospital.
    default_authority: str = ""
    # for hl7 times without an offset when msh-7 has none either: an offset or a name like asia/kolkata.
    default_timezone: str = UNSET_TIMEZONE
    # msh-11: p production, t training, d debugging.
    processing_ids: tuple[str, ...] = ("P",)

    fhir_server_url: str | None = None
    fhir_auth_token: str | None = field(default=None, repr=False)
    fhir_token_file: str | None = None
    fhir_timeout_seconds: float = 15.0

    database_url: str = field(default="sqlite:///hl7fhir-dev.db", repr=False)
    # fernet keys for stored messages, newest first.
    encryption_keys: tuple[str, ...] = field(default=(), repr=False)
    retention_days: int = 7
    workers: int = 4

    mllp_host: str = "127.0.0.1"
    mllp_port: int = 2575
    mllp_tls_cert: str | None = None
    mllp_tls_key: str | None = None
    mllp_client_ca: str | None = None  # only clients with a certificate of this ca may connect
    mllp_plaintext: bool = False  # the network protects the connection, e.g. a vpn
    mllp_allowed_peers: tuple[str, ...] = ()  # addresses or networks; empty means any
    mllp_max_connections: int = 100

    api_tokens: tuple[str, ...] = field(default=(), repr=False)
    max_message_bytes: int = 10 * 1024 * 1024  # reports arrive as pdf inside the message
    # used as msh-3/msh-4 of acks when the inbound message names no receiver.
    receiving_application: str = "HL7FHIRBRIDGE"
    receiving_facility: str = ""

    def __post_init__(self) -> None:
        check_timezone(self.default_timezone)
        if self.max_message_bytes < 1:
            raise ValueError("MAX_MESSAGE_BYTES must be positive")
        if self.environment not in ("development", "production"):
            raise ValueError("ENVIRONMENT must be development or production")
        if bool(self.mllp_tls_cert) != bool(self.mllp_tls_key) or (self.mllp_client_ca and not self.mllp_tls_cert):
            raise ValueError("MLLP_TLS_CERT and MLLP_TLS_KEY belong together, and MLLP_CLIENT_CA needs both")
        for key in self.encryption_keys:
            try:
                Fernet(key)
            except ValueError:
                raise ValueError("ENCRYPTION_KEYS must be Fernet keys; create one with `hl7fhir new-key`") from None
        for peer in self.mllp_allowed_peers:
            ipaddress.ip_network(peer)
        if self.production and (problems := self._unsafe()):
            raise ValueError("not safe for production:\n- " + "\n- ".join(problems))

    def _unsafe(self) -> list[str]:
        checks = {
            "FHIR_SERVER_URL must be set and start with https://": (self.fhir_server_url or "").startswith("https://"),
            "IDENTIFIER_SYSTEM_BASE must be an address of your organisation":
                self.identifier_system_base != EXAMPLE_BASE,
            "DATABASE_URL must point to PostgreSQL": self.database_url.startswith("postgresql"),
            "ENCRYPTION_KEYS is missing": bool(self.encryption_keys),
            "API_TOKENS needs tokens of at least 32 characters": bool(self.api_tokens)
            and all(len(t) >= 32 for t in self.api_tokens),
            "MLLP needs MLLP_TLS_CERT, or MLLP_PLAINTEXT=true if the network protects it": bool(self.mllp_tls_cert)
            or self.mllp_plaintext,
            "MLLP needs MLLP_ALLOWED_PEERS or MLLP_CLIENT_CA": bool(self.mllp_allowed_peers or self.mllp_client_ca),
            "DEFAULT_TIMEZONE is missing (Z for UTC)": self.default_timezone != UNSET_TIMEZONE,
            "PROCESSING_IDS must be P": self.processing_ids == ("P",),
        }
        return [problem for problem, ok in checks.items() if not ok]

    @property
    def production(self) -> bool:
        return self.environment == "production"

    @classmethod
    def from_env(cls) -> Settings:
        d = cls()
        return cls(
            environment=_env("ENVIRONMENT") or d.environment,
            identifier_system_base=(_env("IDENTIFIER_SYSTEM_BASE") or d.identifier_system_base).rstrip("/"),
            default_authority=_env("DEFAULT_AUTHORITY") or "",
            default_timezone=_env("DEFAULT_TIMEZONE") or d.default_timezone,
            processing_ids=_list("PROCESSING_IDS") or d.processing_ids,
            fhir_server_url=_env("FHIR_SERVER_URL"),
            fhir_auth_token=_env("FHIR_AUTH_TOKEN"),
            fhir_token_file=_env("FHIR_TOKEN_FILE"),
            fhir_timeout_seconds=float(_env("FHIR_TIMEOUT_SECONDS") or d.fhir_timeout_seconds),
            database_url=_env("DATABASE_URL") or d.database_url,
            encryption_keys=_list("ENCRYPTION_KEYS"),
            retention_days=int(_env("RETENTION_DAYS") or d.retention_days),
            workers=int(_env("WORKERS") or d.workers),
            mllp_host=_env("MLLP_HOST") or d.mllp_host,
            mllp_port=int(_env("MLLP_PORT") or d.mllp_port),
            mllp_tls_cert=_env("MLLP_TLS_CERT"),
            mllp_tls_key=_env("MLLP_TLS_KEY"),
            mllp_client_ca=_env("MLLP_CLIENT_CA"),
            mllp_plaintext=_flag("MLLP_PLAINTEXT"),
            mllp_allowed_peers=_list("MLLP_ALLOWED_PEERS"),
            mllp_max_connections=int(_env("MLLP_MAX_CONNECTIONS") or d.mllp_max_connections),
            api_tokens=_list("API_TOKENS"),
            max_message_bytes=int(_env("MAX_MESSAGE_BYTES") or d.max_message_bytes),
            receiving_application=_env("RECEIVING_APPLICATION") or d.receiving_application,
            receiving_facility=_env("RECEIVING_FACILITY") or "",
        )
