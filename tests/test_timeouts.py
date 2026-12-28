"""
Timeout tests.
"""

import asyncio
import ssl
from typing import Any

import pytest

from aiosmtplib import (
    SMTP,
    SMTPConnectTimeoutError,
    SMTPServerDisconnected,
    SMTPTimeoutError,
)
from aiosmtplib.protocol import SMTPProtocol

from .conftest import ConnectProtocol
from .smtpd import mock_response_start_data_stall, reply


@pytest.mark.smtpd_mocks(smtp_EHLO=reply("250 all done", delay=1.0))
async def test_command_timeout_error(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    with pytest.raises(SMTPTimeoutError):
        await smtp_client.ehlo(hostname="example.com", timeout=0.0)


@pytest.mark.smtpd_mocks(smtp_EHLO=reply("250 all done", delay=1.0))
async def test_command_timeout_closes_connection(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    with pytest.raises(SMTPTimeoutError):
        await smtp_client.ehlo(hostname="example.com", timeout=0.0)

    # A read timeout closes the connection, since the protocol is now desynced.
    assert smtp_client.protocol is None
    assert smtp_client.transport is None
    assert not smtp_client.is_connected

    # Reusing a timed-out connection must fail cleanly rather than mispair a
    # late server response with the next command.
    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.noop()


@pytest.mark.smtpd_mocks(smtp_DATA=reply("250 all done", delay=1.0))
async def test_data_timeout_closes_connection(smtp_client: SMTP) -> None:
    await smtp_client.connect()
    await smtp_client.ehlo()
    await smtp_client.mail("j@example.com")
    await smtp_client.rcpt("test@example.com")
    with pytest.raises(SMTPTimeoutError):
        await smtp_client.data("HELLO WORLD", timeout=0.0)

    assert smtp_client.protocol is None
    assert smtp_client.transport is None
    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_DATA=mock_response_start_data_stall)
async def test_data_upload_stall_closes_connection(smtp_client: SMTP) -> None:
    await smtp_client.connect()
    await smtp_client.ehlo()
    await smtp_client.mail("j@example.com")
    await smtp_client.rcpt("test@example.com")
    with pytest.raises(SMTPTimeoutError, match="sending message data"):
        await smtp_client.data(b"x" * (8 * 1024 * 1024), timeout=0.2)

    assert smtp_client.protocol is None
    assert smtp_client.transport is None
    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(_handle_client=reply("250 all done", delay=1.0))
async def test_timeout_error_on_connect(smtp_client: SMTP) -> None:
    with pytest.raises(SMTPTimeoutError):
        await smtp_client.connect(timeout=0.0)

    assert smtp_client.transport is None
    assert smtp_client.protocol is None


@pytest.mark.smtpd_mocks(_handle_client=reply("220-hi"))
async def test_timeout_on_initial_read(smtp_client: SMTP) -> None:
    with pytest.raises(SMTPTimeoutError):
        # We need to use a timeout > 0 here to avoid timing out on connect
        await smtp_client.connect(timeout=0.01)


@pytest.mark.smtpd_mocks(smtp_STARTTLS=reply("250 all done", delay=1.0))
async def test_starttls_timeout_closes_connection(smtp_client: SMTP) -> None:
    await smtp_client.connect()
    await smtp_client.ehlo()

    with pytest.raises(SMTPTimeoutError):
        await smtp_client.starttls(timeout=0.0)

    assert smtp_client.protocol is None
    assert smtp_client.transport is None
    assert not smtp_client.is_connected


async def test_protocol_read_response_with_timeout_times_out(
    echo_server: asyncio.AbstractServer,
    hostname: str,
    echo_server_port: int,
) -> None:
    event_loop = asyncio.get_running_loop()

    connect_future = event_loop.create_connection(
        SMTPProtocol, host=hostname, port=echo_server_port
    )

    transport, protocol = await asyncio.wait_for(connect_future, timeout=1.0)

    with pytest.raises(SMTPTimeoutError) as exc:
        await protocol.read_response(timeout=0.0)  # type: ignore

    transport.close()

    assert str(exc.value) == "Timed out waiting for server response"


async def test_connect_timeout_error(hostname: str, unused_tcp_port: int) -> None:
    client = SMTP(hostname=hostname, port=unused_tcp_port, timeout=0.0)

    with pytest.raises(SMTPConnectTimeoutError) as exc:
        await client.connect()

    expected_message = f"Timed out connecting to {hostname} on port {unused_tcp_port}"
    assert str(exc.value) == expected_message


async def test_server_disconnected_error_after_connect_timeout(
    hostname: str,
    unused_tcp_port: int,
    sender_str: str,
    recipient_str: str,
    message_str: str,
) -> None:
    client = SMTP(hostname=hostname, port=unused_tcp_port)

    with pytest.raises(SMTPConnectTimeoutError):
        await client.connect(timeout=0.0)

    with pytest.raises(SMTPServerDisconnected):
        await client.sendmail(sender_str, [recipient_str], message_str)


async def test_protocol_timeout_on_starttls(
    connect_protocol: ConnectProtocol, client_tls_context: ssl.SSLContext
) -> None:
    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await asyncio.sleep(1.0)

    protocol = await connect_protocol(client_connected)

    with pytest.raises(SMTPTimeoutError):
        # STARTTLS timeout must be > 0
        await protocol.start_tls(client_tls_context, timeout=0.00001)


async def test_protocol_connection_aborted_on_starttls(
    hostname: str,
    smtpd_server_port: int,
    client_tls_context: ssl.SSLContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event_loop = asyncio.get_running_loop()

    connect_future = event_loop.create_connection(
        SMTPProtocol, host=hostname, port=smtpd_server_port
    )
    transport, protocol = await asyncio.wait_for(connect_future, timeout=1.0)

    def mock_start_tls(*args, **kwargs) -> None:
        raise ConnectionAbortedError("Connection was aborted")

    monkeypatch.setattr(event_loop, "start_tls", mock_start_tls)

    with pytest.raises(SMTPTimeoutError):
        await protocol.start_tls(client_tls_context)

    transport.close()


@pytest.mark.smtpd_mocks(smtp_EHLO=reply("250 all done", delay=1.0))
@pytest.mark.parametrize(
    "options",
    ({"start_tls": None}, {"start_tls": True}, {"username": "test"}),
    ids=("auto_starttls", "starttls", "login"),
)
async def test_connect_timeout_applies_to_whole_connect(
    smtp_client: SMTP, options: dict[str, Any]
) -> None:
    smtp_client.timeout = None

    with pytest.raises(SMTPTimeoutError):
        await smtp_client.connect(timeout=0.1, **options)

    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_EHLO=reply("250 all done", delay=1.0))
@pytest.mark.parametrize(
    "command, args",
    (
        ("noop", ()),
        ("mail", ("j@example.com",)),
        ("login", ("test", "test")),
        ("starttls", ()),
        ("sendmail", ("j@example.com", "test@example.com", "blah")),
    ),
    ids=lambda value: value if isinstance(value, str) else "",
)
async def test_command_timeout_applies_to_initial_ehlo(
    smtp_client: SMTP, command: str, args: tuple[str, ...]
) -> None:
    await smtp_client.connect()
    smtp_client.timeout = None

    with pytest.raises(SMTPTimeoutError):
        await getattr(smtp_client, command)(*args, timeout=0.1)


@pytest.mark.smtpd_mocks(smtp_DATA=mock_response_start_data_stall)
@pytest.mark.parametrize("cancel", (False, True), ids=("timeout", "cancel"))
async def test_data_upload_stall_releases_socket(
    smtp_client: SMTP, cancel: bool
) -> None:
    """Closing must not wait to send data that the server isn't reading."""
    await smtp_client.connect()
    await smtp_client.mail("j@example.com")
    await smtp_client.rcpt("test@example.com")
    protocol = smtp_client.protocol
    assert protocol is not None
    closed = asyncio.Event()
    original_callback = protocol._connection_lost_callback

    def on_connection_lost(proto: SMTPProtocol) -> None:
        if original_callback is not None:
            original_callback(proto)
        closed.set()

    protocol._connection_lost_callback = on_connection_lost

    message = b"x" * (8 * 1024 * 1024)
    with pytest.raises(TimeoutError):
        if cancel:
            await asyncio.wait_for(smtp_client.data(message), 0.2)
        else:
            await smtp_client.data(message, timeout=0.2)

    await asyncio.wait_for(closed.wait(), 1.0)
