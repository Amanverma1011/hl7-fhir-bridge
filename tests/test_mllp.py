"""Tests of the MLLP listener and client.

Created On 5 November 2026
"""

import asyncio
import ssl
import time

import pytest
from conftest import make_certificate

from hl7fhir.config import Settings
from hl7fhir.errors import TemporaryError
from hl7fhir.mllp import END_BLOCK, START_BLOCK, MLLPServer, frame, send_message
from hl7fhir.parser import parse
from hl7fhir.service import decode_payload, process_message


async def start_server(settings: Settings, sink=None) -> MLLPServer:
    server = MLLPServer(settings, lambda text: process_message(text, settings, sink))
    await server.start(host="127.0.0.1", port=0)
    return server


async def read_ack(reader) -> str:
    data = await asyncio.wait_for(reader.readuntil(END_BLOCK), 5)
    return data[data.find(START_BLOCK) + 1 : -len(END_BLOCK)].decode()


def test_send_and_receive_ack(sample, settings):
    async def scenario():
        server = await start_server(settings)
        try:
            return await send_message("127.0.0.1", server.port, sample("adt_a01.hl7"))
        finally:
            await server.close()

    ack = asyncio.run(scenario())
    assert "MSA|AA|MSG00001" in ack


def test_multiple_messages_and_split_frames_on_one_connection(sample, settings):
    async def scenario():
        server = await start_server(settings)
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
            first = frame(sample("adt_a01.hl7"))
            writer.write(first[:25])  # frame split across tcp packets
            await writer.drain()
            await asyncio.sleep(0.05)
            writer.write(first[25:] + frame(sample("oru_r01.hl7")) + frame("garbage"))
            await writer.drain()
            acks = [await read_ack(reader) for _ in range(3)]
            writer.close()
            await writer.wait_closed()
            return acks
        finally:
            await server.close()

    acks = asyncio.run(scenario())
    assert "MSA|AA|MSG00001" in acks[0]
    assert "MSA|AA|LAB778899" in acks[1]
    assert "MSA|AR" in acks[2]


def test_oversized_message_closes_connection(settings):
    small = Settings(max_message_bytes=50)

    async def scenario():
        server = await start_server(small)
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
            writer.write(START_BLOCK + b"X" * 200)
            await writer.drain()
            ack = await read_ack(reader)
            writer.close()
            return ack
        finally:
            await server.close()

    assert "MSA|AR||Message too large" in asyncio.run(scenario())


def exchange(settings, data: bytes, acks: int, sink=None) -> list[str]:
    async def scenario():
        server = await start_server(settings, sink)
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
            writer.write(data)
            await writer.drain()
            answers = [await read_ack(reader) for _ in range(acks)]
            writer.close()
            return answers
        finally:
            await server.close()
    return asyncio.run(scenario())


def test_message_that_broke_off_is_not_mixed_with_the_next(sample, settings):
    broken = START_BLOCK + sample("oru_r01.hl7")[:300].encode()
    (ack,) = exchange(settings, broken + frame(sample("adt_a01.hl7")), 1)
    assert "MSA|AA|MSG00001" in ack


def test_message_that_cannot_be_stored_is_not_accepted(sample, settings):
    def broken_sink(_text, _result):
        raise TemporaryError("The message could not be stored, please send it again")
    (ack,) = exchange(settings, frame(sample("adt_a01.hl7")), 1, broken_sink)
    assert "MSA|AE|MSG00001" in ack


def test_unexpected_error_is_answered_and_the_connection_lives_on(sample, settings, caplog):
    calls = []

    def sink(_text, _result):
        calls.append(1)
        if len(calls) == 1:
            raise KeyError("Priya Sharma")
        return True
    first, second = exchange(settings, frame(sample("adt_a01.hl7")) * 2, 2, sink)
    assert "MSA|AE" in first and "MSA|AA" in second
    assert "Priya" not in first and "Priya" not in caplog.text


def test_declared_character_set(settings):
    def message(charset, name, encoding):
        head = f"MSH|^~\\&|S|F|R|F|2026||ADT^A01|C1|P|2.5.1||||||{charset}"
        return f"{head}\rPID|1||X1^^^H^MR||{name}".encode(encoding)
    for charset, name, encoding in (("UNICODE UTF-8", "शर्मा", "utf-8"), ("8859/2", "Łukasz", "iso8859-2"),
                                    ("", "Müller", "latin-1"), ("", "शर्मा", "utf-8")):
        assert parse(decode_payload(message(charset, name, encoding))).first("PID").get(5) == name


def test_only_known_addresses_may_connect(settings):
    async def scenario(peers):
        server = await start_server(Settings(mllp_allowed_peers=peers))
        try:
            return await send_message("127.0.0.1", server.port, "garbage", timeout=3)
        finally:
            await server.close()
    assert "MSA|AR" in asyncio.run(scenario(("127.0.0.0/8",)))
    with pytest.raises((ConnectionError, OSError)):
        asyncio.run(scenario(("10.1.0.0/16",)))


def test_too_many_connections_are_refused():
    async def scenario():
        server = await start_server(Settings(mllp_max_connections=1))
        try:
            _, first = await asyncio.open_connection("127.0.0.1", server.port)
            await asyncio.sleep(0.05)
            reader, second = await asyncio.open_connection("127.0.0.1", server.port)
            closed = await asyncio.wait_for(reader.read(), 3)
            first.close()
            second.close()
            return closed
        finally:
            await server.close()
    assert asyncio.run(scenario()) == b""


def test_message_in_progress_is_acknowledged_during_shutdown(sample, settings):
    async def scenario():
        def slow(_text, _result):
            time.sleep(0.5)
            return True
        server = await start_server(settings, slow)
        sending = asyncio.create_task(send_message("127.0.0.1", server.port, sample("adt_a01.hl7")))
        await asyncio.sleep(0.2)
        await server.close()
        return await sending
    assert "MSA|AA" in asyncio.run(scenario())


def test_tls_with_client_certificates(settings, tmp_path):
    ca = make_certificate(tmp_path, "ca")
    make_certificate(tmp_path, "server", ca)
    make_certificate(tmp_path, "client", ca)
    protected = Settings(mllp_tls_cert=f"{tmp_path}/server.crt", mllp_tls_key=f"{tmp_path}/server.key",
                         mllp_client_ca=f"{tmp_path}/ca.crt")

    async def scenario(with_certificate):
        tls = ssl.create_default_context(cafile=f"{tmp_path}/ca.crt")
        if with_certificate:
            tls.load_cert_chain(f"{tmp_path}/client.crt", f"{tmp_path}/client.key")
        server = await start_server(protected)
        try:
            return await send_message("localhost", server.port, "garbage", timeout=3, tls=tls)
        finally:
            await server.close()
    assert "MSA|AR" in asyncio.run(scenario(True))
    with pytest.raises((OSError, ssl.SSLError)):
        asyncio.run(scenario(False))
