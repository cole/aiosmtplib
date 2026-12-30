"""
Tests for HAProxy PROXY protocol header encoding, validation, and SMTP integration.
"""

import asyncio
import email.message
import socket
import ssl
import struct
from collections.abc import AsyncGenerator, Callable
from ipaddress import IPv4Address, IPv4Interface, IPv6Address
from typing import Any

import pytest
import pytest_asyncio
from aiosmtpd.controller import Controller as SMTPDController
from aiosmtpd.smtp import SMTP as SMTPD

from aiosmtplib import (
    SMTP,
    SMTPConnectError,
    SMTPConnectTimeoutError,
    send,
    send_sync,
)
from aiosmtplib.proxy import (
    encode_proxy_header_v1,
    encode_proxy_header_v2,
    validate_proxy_header,
)

from .smtpd import RecordingHandler


V2_SIGNATURE = b"\r\n\r\n\x00\r\nQUIT\n"


def test_v1_tcp4_encode() -> None:
    expected = b"PROXY TCP4 192.0.2.1 203.0.113.5 51234 25\r\n"
    assert encode_proxy_header_v1(("192.0.2.1", 51234), ("203.0.113.5", 25)) == expected
    assert (
        encode_proxy_header_v1(
            (IPv4Address("192.0.2.1"), 51234),
            (IPv4Address("203.0.113.5"), 25),
        )
        == expected
    )


def test_v1_tcp6_encode() -> None:
    expected = b"PROXY TCP6 2001:db8::1 2001:db8::5 51234 25\r\n"
    assert (
        encode_proxy_header_v1(("2001:db8::1", 51234), ("2001:db8::5", 25)) == expected
    )
    assert (
        encode_proxy_header_v1(
            (IPv6Address("2001:db8::1"), 51234),
            (IPv6Address("2001:db8::5"), 25),
        )
        == expected
    )
    assert (
        encode_proxy_header_v1(
            ("2001:db8::1", 51234, 0, 0),
            (IPv6Address("2001:db8::5"), 25, 0, 0),
        )
        == expected
    )


def test_v1_scoped_ipv6_strips_scope_id() -> None:
    header = encode_proxy_header_v1(
        (IPv6Address("fe80::1%eth0\r\nEHLO evil"), 51234),
        ("fe80::2%lo0", 25, 0, 1),
    )
    assert header == b"PROXY TCP6 fe80::1 fe80::2 51234 25\r\n"


def test_v1_unknown_encode() -> None:
    assert encode_proxy_header_v1() == b"PROXY UNKNOWN\r\n"


def test_v2_tcp4_encode() -> None:
    expected = (
        V2_SIGNATURE
        + struct.pack("!BBH", 0x21, 0x11, 12)
        + IPv4Address("192.0.2.1").packed
        + IPv4Address("203.0.113.5").packed
        + struct.pack("!HH", 51234, 25)
    )
    assert encode_proxy_header_v2(("192.0.2.1", 51234), ("203.0.113.5", 25)) == expected
    assert (
        encode_proxy_header_v2(
            (IPv4Address("192.0.2.1"), 51234),
            (IPv4Address("203.0.113.5"), 25),
        )
        == expected
    )


def test_v2_tcp6_encode() -> None:
    expected = (
        V2_SIGNATURE
        + struct.pack("!BBH", 0x21, 0x21, 36)
        + IPv6Address("2001:db8::1").packed
        + IPv6Address("2001:db8::5").packed
        + struct.pack("!HH", 51234, 25)
    )
    assert (
        encode_proxy_header_v2(("2001:db8::1", 51234, 0, 0), ("2001:db8::5", 25, 0, 0))
        == expected
    )


def test_v2_local_encode() -> None:
    expected = V2_SIGNATURE + struct.pack("!BBH", 0x20, 0x00, 0)
    assert encode_proxy_header_v2() == expected


def test_v2_tlvs_appended_to_payload() -> None:
    tlvs = b"\x01\x00\x03foo"
    header = encode_proxy_header_v2(
        ("192.0.2.1", 51234),
        ("203.0.113.5", 25),
        tlvs=tlvs,
    )
    expected = (
        V2_SIGNATURE
        + struct.pack("!BBH", 0x21, 0x11, 12 + len(tlvs))
        + IPv4Address("192.0.2.1").packed
        + IPv4Address("203.0.113.5").packed
        + struct.pack("!HH", 51234, 25)
        + tlvs
    )
    assert header == expected


def test_v2_local_with_tlvs() -> None:
    tlvs = b"\x05\x00\x04abcd"
    expected = V2_SIGNATURE + struct.pack("!BBH", 0x20, 0x00, len(tlvs)) + tlvs
    assert encode_proxy_header_v2(tlvs=tlvs) == expected


def test_v2_non_bytes_tlvs_rejected() -> None:
    with pytest.raises(ValueError, match="tlvs must be bytes"):
        encode_proxy_header_v2(tlvs=bytearray(b"abc"))  # type: ignore[arg-type]


def test_v2_oversized_payload_rejected() -> None:
    with pytest.raises(ValueError, match="exceeds 65535"):
        encode_proxy_header_v2(tlvs=b"x" * 65536)

    with pytest.raises(ValueError, match="exceeds 65535"):
        encode_proxy_header_v2(
            ("192.0.2.1", 51234),
            ("203.0.113.5", 25),
            tlvs=b"x" * 65524,
        )


@pytest.mark.parametrize("encoder", [encode_proxy_header_v1, encode_proxy_header_v2])
def test_mixed_family_rejected(encoder: Callable[..., bytes]) -> None:
    with pytest.raises(ValueError, match="same address family"):
        encoder(("192.0.2.1", 51234), ("2001:db8::5", 25))


@pytest.mark.parametrize("encoder", [encode_proxy_header_v1, encode_proxy_header_v2])
def test_single_endpoint_rejected(encoder: Callable[..., bytes]) -> None:
    with pytest.raises(ValueError, match="both"):
        encoder(source=("192.0.2.1", 51234))
    with pytest.raises(ValueError, match="both"):
        encoder(destination=("203.0.113.5", 25))


@pytest.mark.parametrize(
    "bad_endpoint, match",
    [
        ("192.0.2.1:51234", "2-tuple or IPv6 4-tuple"),
        (("192.0.2.1",), "2-tuple or IPv6 4-tuple"),
        (("192.0.2.1", 51234, 0), "2-tuple or IPv6 4-tuple"),
        (("not-an-ip", 51234), "appear to be an IPv4 or IPv6"),
        ((12345, 51234), "Invalid source IP address"),
        ((IPv4Interface("192.0.2.1/24"), 51234), "Invalid source IP address"),
        (("192.0.2.1", 51234, 0, 0), "only valid for IPv6"),
        (("::1", 51234, True, 0), "Invalid source IPv6 address tuple"),
        (("::1", 51234, 0, "eth0"), "Invalid source IPv6 address tuple"),
        (("192.0.2.1", -1), "port must be an integer"),
        (("192.0.2.1", 65536), "port must be an integer"),
        (("192.0.2.1", True), "port must be an integer"),
        (("192.0.2.1", "25"), "port must be an integer"),
    ],
)
def test_invalid_endpoint_rejected(bad_endpoint: Any, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        encode_proxy_header_v2(bad_endpoint, ("203.0.113.5", 25))


@pytest.mark.parametrize(
    "header",
    [
        b"PROXY UNKNOWN\r\n",
        b"PROXY UNKNOWN ffff::1 ffff::2 1234 25\r\n",
        b"PROXY TCP4 192.0.2.1 203.0.113.5 51234 25\r\n",
        b"PROXY TCP6 2001:db8::1 2001:db8::5 51234 25\r\n",
        encode_proxy_header_v2(),
        encode_proxy_header_v2(("192.0.2.1", 51234), ("203.0.113.5", 25)),
        encode_proxy_header_v2(
            ("2001:db8::1", 51234), ("2001:db8::5", 25), tlvs=b"\x05\x00\x04abcd"
        ),
    ],
)
def test_validate_proxy_header_accepts_valid_headers(header: bytes) -> None:
    validate_proxy_header(header)


@pytest.mark.parametrize(
    "bad_header",
    [
        b"",
        b"EHLO evil.example.com\r\n",
        b"PROXY UNKNOWN",
        b"PROXY UNKNOWN\n",
        b"PROXY BOGUS 192.0.2.1 203.0.113.5 51234 25\r\n",
        b"PROXY UNKNOWN " + b"x" * 100 + b"\r\n",
        b"PROXY TCP4 192.0.2.1 203.0.113.5 51234 25\r\nEHLO evil\r\n",
        b"PROXY UNKNOWN \x00\r\n",
        b"PROXY UNKNOWN \x80\r\n",
        V2_SIGNATURE + b"\x20\x00",
        V2_SIGNATURE + struct.pack("!BBH", 0x10, 0x00, 0),
        V2_SIGNATURE + struct.pack("!BBH", 0x22, 0x00, 0),
        V2_SIGNATURE + struct.pack("!BBH", 0x20, 0x00, 4),
        encode_proxy_header_v2() + b"EHLO evil\r\n",
    ],
)
def test_validate_proxy_header_rejects_invalid_headers(bad_header: bytes) -> None:
    with pytest.raises(ValueError, match="Invalid PROXY protocol"):
        SMTP(proxy_protocol=bad_header)


@pytest.mark.parametrize(
    "bad_option",
    [
        (None, None),
        (("192.0.2.1", 51234), None),
        (("192.0.2.1", 51234),),
        (("192.0.2.1", 51234), ("203.0.113.5", 25), ("203.0.113.6", 25)),
        bytearray(b"PROXY UNKNOWN\r\n"),
        "PROXY UNKNOWN\r\n",
    ],
)
def test_invalid_proxy_protocol_option_rejected(bad_option: Any) -> None:
    with pytest.raises(ValueError, match="proxy_protocol"):
        SMTP(proxy_protocol=bad_option)


async def test_invalid_proxy_protocol_to_connect_restores_previous_config() -> None:
    initial = (("192.0.2.1", 51234), ("203.0.113.5", 25))
    client = SMTP(proxy_protocol=initial)
    initial_header = client._proxy_header

    with pytest.raises(ValueError, match="Invalid PROXY protocol"):
        await client.connect(proxy_protocol=b"EHLO smuggled\r\n")

    assert client.proxy_protocol == initial
    assert client._proxy_header == initial_header


@pytest.mark.smtpd_options(proxy_protocol_timeout=3.0)
async def test_proxy_tuple_shorthand_tcp4(
    hostname: str, smtpd_server_port: int, smtpd_handler: RecordingHandler
) -> None:
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        timeout=3.0,
        start_tls=False,
        proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 25)),
    )
    async with client:
        pass

    assert smtpd_handler.proxy_data is not None
    assert smtpd_handler.proxy_data.version == 2
    assert smtpd_handler.proxy_data.src_addr == IPv4Address("192.0.2.1")
    assert smtpd_handler.proxy_data.src_port == 51234
    assert smtpd_handler.proxy_data.dst_addr == IPv4Address("203.0.113.5")
    assert smtpd_handler.proxy_data.dst_port == 25


@pytest.mark.smtpd_options(proxy_protocol_timeout=3.0)
async def test_proxy_tuple_shorthand_tcp6_4tuple(
    hostname: str, smtpd_server_port: int, smtpd_handler: RecordingHandler
) -> None:
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        timeout=3.0,
        start_tls=False,
    )
    await client.connect(
        proxy_protocol=(("2001:db8::1", 51234, 0, 0), ("2001:db8::5", 25, 0, 0))
    )
    await client.quit()

    assert smtpd_handler.proxy_data is not None
    assert smtpd_handler.proxy_data.version == 2
    assert smtpd_handler.proxy_data.src_addr == IPv6Address("2001:db8::1")
    assert smtpd_handler.proxy_data.src_port == 51234
    assert smtpd_handler.proxy_data.dst_addr == IPv6Address("2001:db8::5")
    assert smtpd_handler.proxy_data.dst_port == 25


async def test_proxy_cleared_via_connect_kwarg(
    hostname: str, smtpd_server_port: int
) -> None:
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        timeout=3.0,
        start_tls=False,
        proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 25)),
    )
    await client.connect(proxy_protocol=None)
    assert client.proxy_protocol is None
    assert client._proxy_header is None
    await client.quit()


@pytest.mark.smtpd_options(proxy_protocol_timeout=3.0)
async def test_proxy_v2_local(
    hostname: str, smtpd_server_port: int, smtpd_handler: RecordingHandler
) -> None:
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        timeout=3.0,
        start_tls=False,
        proxy_protocol=encode_proxy_header_v2(),
    )
    async with client:
        pass

    assert smtpd_handler.proxy_data is not None
    assert smtpd_handler.proxy_data.version == 2
    assert smtpd_handler.proxy_data.src_addr is None
    assert smtpd_handler.proxy_data.dst_addr is None


@pytest.mark.smtpd_options(proxy_protocol_timeout=3.0)
async def test_proxy_v2_tlvs_passed_through(
    hostname: str, smtpd_server_port: int, smtpd_handler: RecordingHandler
) -> None:
    # PP2_TYPE_UNIQUE_ID (0x05), length 4, value b"abcd"
    tlvs = b"\x05\x00\x04abcd"
    header = encode_proxy_header_v2(
        ("192.0.2.1", 51234),
        ("203.0.113.5", 25),
        tlvs=tlvs,
    )
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        timeout=3.0,
        start_tls=False,
        proxy_protocol=header,
    )
    async with client:
        pass

    assert smtpd_handler.proxy_data is not None
    assert smtpd_handler.proxy_data.src_addr == IPv4Address("192.0.2.1")
    assert smtpd_handler.proxy_data.rest == tlvs
    assert smtpd_handler.proxy_data.tlv is not None
    assert smtpd_handler.proxy_data.tlv.UNIQUE_ID == b"abcd"


@pytest.mark.smtpd_options(proxy_protocol_timeout=3.0)
async def test_proxy_v1_tcp4(
    hostname: str, smtpd_server_port: int, smtpd_handler: RecordingHandler
) -> None:
    header = encode_proxy_header_v1(("192.0.2.1", 51234), ("203.0.113.5", 25))
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        timeout=3.0,
        start_tls=False,
        proxy_protocol=header,
    )
    async with client:
        pass

    assert smtpd_handler.proxy_data is not None
    assert smtpd_handler.proxy_data.version == 1
    assert str(smtpd_handler.proxy_data.src_addr) == "192.0.2.1"
    assert smtpd_handler.proxy_data.src_port == 51234
    assert str(smtpd_handler.proxy_data.dst_addr) == "203.0.113.5"
    assert smtpd_handler.proxy_data.dst_port == 25


async def _read_exact_from_sock(
    loop: asyncio.AbstractEventLoop, sock: socket.socket, size: int
) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        chunk = await loop.sock_recv(sock, size - len(buf))
        if not chunk:
            raise ConnectionError("Unexpected EOF reading PROXY header")
        buf.extend(chunk)
    return bytes(buf)


@pytest_asyncio.fixture
async def proxy_tls_server(
    bind_address: str,
    server_tls_context: ssl.SSLContext,
    smtpd_factory: Callable[[], SMTPD],
) -> AsyncGenerator[tuple[int, list[bytes]]]:
    """
    Accept a raw TCP connection, read the plaintext PROXY v2 header off the
    socket before TLS negotiation, then wrap the socket with real server-side
    TLS and hand it to ``TestSMTPD``.
    """
    loop = asyncio.get_running_loop()
    received_headers: list[bytes] = []
    transports: list[asyncio.BaseTransport] = []

    listen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listen_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listen_sock.bind((bind_address, 0))
    listen_sock.listen(5)
    listen_sock.setblocking(False)
    port = int(listen_sock.getsockname()[1])

    async def accept_loop() -> None:
        while True:
            try:
                client_sock, _ = await loop.sock_accept(listen_sock)
            except OSError:
                break
            client_sock.setblocking(False)
            try:
                prefix = await _read_exact_from_sock(loop, client_sock, 16)
                payload_len = int.from_bytes(prefix[14:16], "big")
                payload = await _read_exact_from_sock(loop, client_sock, payload_len)
                received_headers.append(prefix + payload)
                transport, _ = await loop.connect_accepted_socket(
                    smtpd_factory,
                    client_sock,
                    ssl=server_tls_context,
                )
                transports.append(transport)
            except Exception:
                client_sock.close()

    accept_task = asyncio.create_task(accept_loop())
    try:
        yield port, received_headers
    finally:
        listen_sock.close()
        accept_task.cancel()
        for transport in transports:
            transport.close()
        try:
            await accept_task
        except asyncio.CancelledError:
            pass


async def test_proxy_with_real_implicit_tls(
    hostname: str,
    proxy_tls_server: tuple[int, list[bytes]],
    client_tls_context: ssl.SSLContext,
    message: email.message.EmailMessage,
    received_messages: list[email.message.EmailMessage],
) -> None:
    port, received_headers = proxy_tls_server
    expected_header = encode_proxy_header_v2(
        ("192.0.2.1", 51234),
        ("203.0.113.5", 465),
    )

    errors, _ = await send(
        message,
        hostname=hostname,
        port=port,
        use_tls=True,
        tls_context=client_tls_context,
        proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 465)),
    )

    assert not errors
    assert received_headers == [expected_header]
    assert len(received_messages) == 1


async def test_proxy_with_implicit_tls_cert_verification_error(
    hostname: str,
    proxy_tls_server: tuple[int, list[bytes]],
) -> None:
    port, _ = proxy_tls_server
    client = SMTP(
        hostname=hostname,
        port=port,
        timeout=3.0,
        use_tls=True,
        validate_certs=True,
        proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 465)),
    )
    with pytest.raises(SMTPConnectError, match="Error upgrading connection to TLS"):
        await client.connect()

    assert not client.is_connected


@pytest.mark.smtpd_options(proxy_protocol_timeout=3.0)
async def test_proxy_with_implicit_tls_timeout(
    hostname: str,
    smtpd_server_port: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()

    async def raise_timeout(*args: Any, **kwargs: Any) -> None:
        raise TimeoutError("timed out")

    monkeypatch.setattr(loop, "start_tls", raise_timeout)

    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        timeout=1.0,
        use_tls=True,
        validate_certs=False,
        proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 25)),
    )
    with pytest.raises(SMTPConnectTimeoutError, match="upgrading"):
        await client.connect()


@pytest.mark.smtpd_options(proxy_protocol_timeout=3.0)
async def test_proxy_with_implicit_tls_connection_aborted(
    hostname: str,
    smtpd_server_port: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()

    async def raise_aborted(*args: Any, **kwargs: Any) -> None:
        raise ConnectionAbortedError("aborted")

    monkeypatch.setattr(loop, "start_tls", raise_aborted)

    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        timeout=1.0,
        use_tls=True,
        validate_certs=False,
        proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 25)),
    )
    with pytest.raises(SMTPConnectTimeoutError, match="aborted"):
        await client.connect()


@pytest.mark.smtpd_options(proxy_protocol_timeout=3.0)
async def test_proxy_with_implicit_tls_connection_reset(
    hostname: str,
    smtpd_server_port: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()

    async def raise_reset(*args: Any, **kwargs: Any) -> None:
        raise ConnectionResetError("reset")

    monkeypatch.setattr(loop, "start_tls", raise_reset)

    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        timeout=1.0,
        use_tls=True,
        validate_certs=False,
        proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 25)),
    )
    with pytest.raises(SMTPConnectError, match="reset"):
        await client.connect()


@pytest.mark.smtpd_options(proxy_protocol_timeout=3.0)
async def test_send_with_proxy_protocol(
    hostname: str,
    smtpd_server_port: int,
    smtpd_handler: RecordingHandler,
    recipient_str: str,
    sender_str: str,
    message_str: str,
) -> None:
    errors, _ = await send(
        message_str,
        hostname=hostname,
        port=smtpd_server_port,
        sender=sender_str,
        recipients=[recipient_str],
        start_tls=False,
        proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 25)),
    )

    assert not errors
    assert smtpd_handler.proxy_data is not None
    assert smtpd_handler.proxy_data.src_addr == IPv4Address("192.0.2.1")


def test_send_sync_with_proxy_protocol(
    bind_address: str,
    hostname: str,
    unused_tcp_port: int,
    smtpd_handler: RecordingHandler,
    message: email.message.EmailMessage,
    received_messages: list[email.message.EmailMessage],
) -> None:
    controller = SMTPDController(
        smtpd_handler,
        hostname=bind_address,
        port=unused_tcp_port,
        proxy_protocol_timeout=3.0,
    )
    controller.start()
    try:
        errors, _ = send_sync(
            message,
            hostname=hostname,
            port=controller.port,
            start_tls=False,
            proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 25)),
        )
    finally:
        controller.stop()

    assert not errors
    assert len(received_messages) == 1
    assert smtpd_handler.proxy_data is not None
    assert smtpd_handler.proxy_data.src_addr == IPv4Address("192.0.2.1")
