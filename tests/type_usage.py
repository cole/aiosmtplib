# pyright: strict

import asyncio
import email.message
import pathlib
import socket
import ssl
from ipaddress import IPv4Address, IPv6Address

import aiosmtplib
from aiosmtplib.proxy import encode_proxy_header_v1, encode_proxy_header_v2


async def send_str() -> None:
    await aiosmtplib.send("test")


async def send_message() -> None:
    message = email.message.EmailMessage()
    await aiosmtplib.send(message)


async def send_all_options() -> None:
    await aiosmtplib.send(
        "test",
        sender="test@example.com",
        recipients=["user1@example.com"],
        mail_options=["FOO"],
        rcpt_options=["BAR"],
        hostname="smtp.example.com",
        port=1234,
        username="root@example.com",
        password="changeme",
        local_hostname="test",
        source_address=("foo", 123),
        timeout=124.34,
        use_tls=True,
        start_tls=False,
        validate_certs=False,
        client_cert="test",
        client_key="test",
        tls_context=ssl.create_default_context(),
        cert_bundle="test",
        socket_path=pathlib.PurePath("/tmp/foo"),
        sock=socket.socket(),
        proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 25)),
    )


def send_sync_all_options() -> None:
    aiosmtplib.send_sync(
        "test",
        sender="test@example.com",
        recipients=["user1@example.com"],
        mail_options=["FOO"],
        rcpt_options=["BAR"],
        hostname="smtp.example.com",
        port=1234,
        username="root@example.com",
        password="changeme",
        local_hostname="test",
        source_address=("foo", 123),
        timeout=124.34,
        use_tls=True,
        start_tls=False,
        validate_certs=False,
        client_cert="test",
        client_key="test",
        tls_context=ssl.create_default_context(),
        cert_bundle="test",
        socket_path=pathlib.PurePath("/tmp/foo"),
        sock=socket.socket(),
        proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 25)),
        loop_factory=asyncio.new_event_loop,
    )


async def send_message_async_context_manager() -> None:
    message = email.message.EmailMessage()
    async with aiosmtplib.SMTP(hostname="smtp.example.com") as smtp:
        await smtp.send_message(message)


async def proxy_protocol_variants() -> None:
    v1_header: bytes = encode_proxy_header_v1(
        (IPv4Address("192.0.2.1"), 51234),
        ("203.0.113.5", 25),
    )
    v2_header: bytes = encode_proxy_header_v2(
        ("::1", 51234, 0, 0),
        (IPv6Address("::1"), 25, 0, 0),
        tlvs=b"\x05\x00\x04abcd",
    )
    client = aiosmtplib.SMTP(proxy_protocol=v1_header)
    await client.connect(proxy_protocol=v2_header)
    await client.connect(
        proxy_protocol=(("::1", 51234, 0, 0), ("::1", 25, 0, 0)),
    )
