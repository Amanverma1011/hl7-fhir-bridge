"""MLLP (Minimal Lower Layer Protocol) TCP listener and client - how hospitals ship HL7 v2.

Each message is framed as <VT> message <FS><CR>. Every inbound message gets an ACK on the
same connection, in order.

Created On 5 November 2026
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import signal
import socket
import ssl
from collections.abc import Callable

from .ack import build_ack
from .config import Settings
from .service import ProcessOutcome, Sink, decode_payload, process_message

logger = logging.getLogger("hl7fhir.mllp")

START_BLOCK = b"\x0b"
END_BLOCK = b"\x1c\x0d"

Processor = Callable[[str], ProcessOutcome]


def frame(text: str) -> bytes:
    return START_BLOCK + text.encode("utf-8") + END_BLOCK


def server_tls(settings: Settings) -> ssl.SSLContext | None:
    if not settings.mllp_tls_cert:
        return None
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(settings.mllp_tls_cert, settings.mllp_tls_key)
    if settings.mllp_client_ca:
        context.load_verify_locations(settings.mllp_client_ca)
        context.verify_mode = ssl.CERT_REQUIRED
    return context


class MLLPServer:
    def __init__(self, settings: Settings, processor: Processor) -> None:
        self.settings = settings
        self.processor = processor
        self._peers = [ipaddress.ip_network(p) for p in settings.mllp_allowed_peers]
        self._server: asyncio.Server | None = None
        self._connections: set[asyncio.Task[None]] = set()
        self._closing = False

    async def start(self, host: str | None = None, port: int | None = None) -> asyncio.Server:
        self._server = await asyncio.start_server(
            self._accept, host or self.settings.mllp_host, self.settings.mllp_port if port is None else port,
            ssl=server_tls(self.settings),
        )
        return self._server

    @property
    def port(self) -> int:
        assert self._server is not None, "server not started"
        return self._server.sockets[0].getsockname()[1]

    async def close(self, grace_seconds: float = 20) -> None:
        """Stop accepting. Messages in progress are finished and acknowledged."""
        self._closing = True
        if self._server:
            self._server.close()
        for task in self._connections:
            task.cancel()
        if self._connections:
            await asyncio.wait(self._connections, timeout=grace_seconds)

    def _allowed(self, writer: asyncio.StreamWriter) -> bool:
        address = ipaddress.ip_address(writer.get_extra_info("peername")[0].partition("%")[0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        return not self._peers or any(address in network for network in self._peers)

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._connections.add(task)
        try:
            if not self._allowed(writer):
                logger.warning("refused a connection from an address that is not allowed")
            elif len(self._connections) > self.settings.mllp_max_connections:
                logger.warning("refused a connection: %d are open", self.settings.mllp_max_connections)
            else:
                # feeds are quiet for hours, so there is no idle limit. this finds dead peers instead.
                sock = writer.get_extra_info("socket")
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                await self._handle(reader, writer)
        except (ConnectionError, ssl.SSLError):
            pass
        except asyncio.CancelledError:
            pass  # close() ends the connection while it waits for data
        finally:
            self._connections.discard(task)
            writer.close()
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await writer.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        buffer = bytearray()
        limit = self.settings.max_message_bytes
        searched = 0
        while not self._closing and (chunk := await reader.read(65536)):
            buffer.extend(chunk)
            while (end := buffer.find(END_BLOCK, searched)) != -1:
                framed = bytes(buffer[:end])
                del buffer[: end + len(END_BLOCK)]
                searched = 0
                # the last start: before it may be the rest of a message that broke off. together
                # they would be a mixture of two patients.
                start = framed.rfind(START_BLOCK)
                if start == -1:
                    logger.warning("discarded data without an MLLP start block")
                    continue
                if len(framed) - start - 1 > limit:
                    return await self._refuse_size(writer)
                answer = asyncio.create_task(self._answer(framed[start + 1:], writer))
                try:
                    await asyncio.shield(answer)
                except asyncio.CancelledError:
                    await answer  # shutdown: what was stored must still be acknowledged
                    raise
            searched = max(0, len(buffer) - 1)
            if len(buffer) > limit + 1:
                return await self._refuse_size(writer)

    async def _answer(self, raw: bytes, writer: asyncio.StreamWriter) -> None:
        # converting and storing would block the other connections, so it runs in a thread.
        outcome = await asyncio.to_thread(self.processor, decode_payload(raw))
        writer.write(frame(outcome.ack))
        await writer.drain()

    async def _refuse_size(self, writer: asyncio.StreamWriter) -> None:
        logger.warning("message over MAX_MESSAGE_BYTES; closing connection")
        writer.write(frame(build_ack(None, "AR", self.settings, "Message too large", "100")))
        await writer.drain()


async def send_message(host: str, port: int, text: str, timeout: float = 10.0,
                       tls: ssl.SSLContext | None = None) -> str:
    """Send one HL7 message over MLLP and return the ACK text."""
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port, ssl=tls), timeout)
    try:
        writer.write(frame(text))
        await writer.drain()
        data = bytearray()
        while END_BLOCK not in data:
            chunk = await asyncio.wait_for(reader.read(65536), timeout)
            if not chunk:
                break
            data.extend(chunk)
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
    start, end = data.find(START_BLOCK), data.find(END_BLOCK)
    if start == -1 or end == -1:
        raise ConnectionError("No complete MLLP acknowledgement received")
    return decode_payload(bytes(data[start + 1 : end]))


async def run_mllp(settings: Settings, sink: Sink) -> None:
    server = MLLPServer(settings, lambda text: process_message(text, settings, sink))
    await server.start()
    logger.info("MLLP listening on %s:%s, TLS %s", settings.mllp_host, server.port,
                "on" if settings.mllp_tls_cert else "off")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # windows
            loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    logger.info("stopping")
    await server.close()
