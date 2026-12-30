"""
Protocol level tests.
"""

import asyncio
import gc
import os
import socket
import ssl
from typing import Any

import pytest
from hypothesis import example, given
from hypothesis.strategies import binary

from aiosmtplib import (
    SMTPDataError,
    SMTPReadTimeoutError,
    SMTPResponseException,
    SMTPServerDisconnected,
    SMTPTimeoutError,
)
from aiosmtplib.protocol import (
    DATA_CHUNK_SIZE,
    FlowControlMixin,
    SMTPProtocol,
    normalize_message_line_endings,
    normalized_message_length,
)

from .conftest import ConnectProtocol
from .driver import FakeTransport, ProtocolDriver


async def test_protocol_connect(hostname: str, echo_server_port: int) -> None:
    event_loop = asyncio.get_running_loop()
    connect_future = event_loop.create_connection(
        SMTPProtocol, host=hostname, port=echo_server_port
    )
    transport, protocol = await asyncio.wait_for(connect_future, timeout=1.0)

    assert getattr(protocol, "transport", None) is transport
    assert not transport.is_closing()

    transport.close()


async def test_protocol_read_limit_overrun(
    connect_protocol: ConnectProtocol, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.read(1000)
        long_response = (
            b"220 At vero eos et accusamus et iusto odio dignissimos ducimus qui "
            b"blanditiis praesentium voluptatum deleniti atque corruptis qui "
            b"blanditiis praesentium voluptatum\n"
        )
        writer.write(long_response)
        await writer.drain()

    protocol = await connect_protocol(client_connected)
    monkeypatch.setattr("aiosmtplib.protocol.MAX_LINE_LENGTH", 128)

    with pytest.raises(SMTPResponseException) as exc_info:
        await protocol.execute_command(b"TEST", timeout=1.0)

    assert exc_info.value.code == -1
    assert "Response too long" in exc_info.value.message


async def test_protocol_response_no_newline_overrun(
    connect_protocol: ConnectProtocol, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.read(1000)
        # No line ending at all, so the per-line cap is never reached.
        writer.write(b"2" * 500)
        await writer.drain()

    protocol = await connect_protocol(client_connected)
    monkeypatch.setattr("aiosmtplib.protocol.MAX_RESPONSE_LENGTH", 128)

    with pytest.raises(SMTPResponseException) as exc_info:
        await protocol.execute_command(b"TEST", timeout=1.0)

    assert exc_info.value.code == -1
    assert "Response too long" in exc_info.value.message


async def test_protocol_response_continuation_overrun(
    connect_protocol: ConnectProtocol, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.read(1000)
        # Endless multiline continuation; each line is well under the per-line
        # cap, so only the total response cap can stop it.
        writer.write(b"250-spam\r\n" * 100)
        await writer.drain()

    protocol = await connect_protocol(client_connected)
    monkeypatch.setattr("aiosmtplib.protocol.MAX_RESPONSE_LENGTH", 128)

    with pytest.raises(SMTPResponseException) as exc_info:
        await protocol.execute_command(b"TEST", timeout=1.0)

    assert exc_info.value.code == -1
    assert "Response too long" in exc_info.value.message


async def test_protocol_connected_check_on_read_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    protocol = SMTPProtocol()
    monkeypatch.setattr(protocol, "transport", None)

    with pytest.raises(SMTPServerDisconnected):
        await protocol.read_response(timeout=1.0)


async def test_protocol_read_only_transport_error() -> None:
    event_loop = asyncio.get_running_loop()
    read_descriptor, _ = os.pipe()
    read_pipe = os.fdopen(read_descriptor, "rb", buffering=0)
    connect_future = event_loop.connect_read_pipe(SMTPProtocol, read_pipe)
    transport, protocol = await asyncio.wait_for(connect_future, timeout=1.0)

    assert getattr(protocol, "transport", None) is transport

    with pytest.raises(RuntimeError, match="does not support writing"):
        protocol.write(b"TEST\n")

    transport.close()


async def test_protocol_connected_check_on_start_tls(
    client_tls_context: ssl.SSLContext,
) -> None:
    smtp_protocol = SMTPProtocol()

    with pytest.raises(SMTPServerDisconnected):
        await smtp_protocol.start_tls(client_tls_context, timeout=1.0)


async def test_protocol_already_over_tls_check_on_start_tls(
    client_tls_context: ssl.SSLContext,
) -> None:
    smtp_protocol = SMTPProtocol()
    smtp_protocol._over_ssl = True

    with pytest.raises(RuntimeError, match="Already using TLS"):
        await smtp_protocol.start_tls(client_tls_context)


async def test_protocol_connection_reset_on_starttls(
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
        raise ConnectionResetError("Connection was reset")

    monkeypatch.setattr(event_loop, "start_tls", mock_start_tls)

    with pytest.raises(SMTPServerDisconnected):
        await protocol.start_tls(client_tls_context)

    transport.close()


async def test_protocol_timeout_on_starttls(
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
        raise TimeoutError("Timed out")

    monkeypatch.setattr(event_loop, "start_tls", mock_start_tls)

    with pytest.raises(SMTPTimeoutError, match="Timed out while upgrading transport"):
        await protocol.start_tls(client_tls_context)

    transport.close()


async def test_protocol_discards_buffer_before_tls_handshake(
    connect_protocol: ConnectProtocol,
    client_tls_context: ssl.SSLContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Bytes a MITM injects after the 220 STARTTLS reply must not survive into the
    encrypted session.
    """

    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.readuntil(b"\r\n")
        # 220 reply plus injected plaintext, in a single segment.
        writer.write(b"220 Go ahead\r\n250-mx.evil\r\n250 AUTH LOGIN\r\n")
        await writer.drain()
        await reader.read()  # keep the connection open through start_tls

    protocol = await connect_protocol(client_connected)

    captured: dict[str, bytes] = {}

    async def mock_start_tls(transport, proto, *args, **kwargs):  # type: ignore[no-untyped-def]
        captured["buffer"] = bytes(proto._buffer)
        return transport

    monkeypatch.setattr(asyncio.get_running_loop(), "start_tls", mock_start_tls)

    response = await protocol.start_tls(client_tls_context, timeout=1.0)

    assert response.code == 220
    assert captured["buffer"] == b""


async def test_error_on_readline_with_partial_line(
    connect_protocol: ConnectProtocol,
) -> None:
    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writer.write(b"499 incomplete response\\")
        writer.write_eof()
        await writer.drain()

    protocol = await connect_protocol(client_connected)

    with pytest.raises(SMTPServerDisconnected):
        await protocol.read_response(timeout=1.0)


async def test_protocol_error_on_readline_with_malformed_response(
    connect_protocol: ConnectProtocol,
) -> None:
    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        writer.write(b"ERROR\n")
        writer.write_eof()
        await writer.drain()

    protocol = await connect_protocol(client_connected)

    with pytest.raises(
        SMTPResponseException, match="Malformed SMTP response line: ERROR"
    ):
        await protocol.read_response(timeout=1.0)


async def test_protocol_response_waiter_unset(
    connect_protocol: ConnectProtocol, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.read(1000)
        writer.write(b"220 Hi\r\n")
        await writer.drain()

    protocol = await connect_protocol(client_connected)
    monkeypatch.setattr(protocol, "_response_waiter", None)

    with pytest.raises(SMTPServerDisconnected):
        await protocol.execute_command(b"TEST", timeout=1.0)


async def test_protocol_data_received_called_twice(
    connect_protocol: ConnectProtocol,
) -> None:
    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.read(1000)
        writer.write(b"220 Hi\r\n")
        await writer.drain()
        await asyncio.sleep(0)
        writer.write(b"221 Hi again!\r\n")
        await writer.drain()

    protocol = await connect_protocol(client_connected)

    response = await protocol.execute_command(b"TEST", timeout=1.0)

    assert response.code == 220
    assert response.message == "Hi"


@pytest.mark.parametrize(
    "trigger",
    ["connection_lost", "eof_received", "malformed_response"],
)
async def test_protocol_exception_cleanup_warning(
    trigger: str,
    caplog: pytest.LogCaptureFixture,
    debug_event_loop: asyncio.AbstractEventLoop,
) -> None:
    gc.collect()
    caplog.clear()

    driver = ProtocolDriver()
    if trigger == "connection_lost":
        driver.protocol.connection_lost(ConnectionResetError("Connection reset"))
    elif trigger == "eof_received":
        driver.protocol.eof_received()
    else:
        driver.feed(b"INVALID\r\n")

    del driver
    gc.collect()

    assert "Future exception was never retrieved" not in caplog.text


async def test_protocol_missing_command_lock_disconnected() -> None:
    event_loop = asyncio.get_running_loop()
    protocol = SMTPProtocol(event_loop)

    with pytest.raises(SMTPServerDisconnected):
        await protocol.execute_command(b"TEST")

    with pytest.raises(SMTPServerDisconnected):
        await protocol.execute_data_command(b"TEST\n")


async def test_flow_control_mixin_drain() -> None:
    event_loop = asyncio.get_running_loop()

    # Adapted from stdlib
    drained = 0

    async def drainer(stream) -> None:
        nonlocal drained
        await stream._drain_helper()
        drained += 1

    stream = FlowControlMixin(event_loop)
    stream.pause_writing()
    event_loop.call_later(0.1, stream.resume_writing)
    await asyncio.gather(*[drainer(stream) for _ in range(10)])
    assert drained == 10


async def test_flow_control_mixin_drain_incomplete() -> None:
    event_loop = asyncio.get_running_loop()

    flow_control = FlowControlMixin(event_loop)
    flow_control.pause_writing()

    waiter = event_loop.create_future()
    flow_control._drain_waiters.append(waiter)

    waiter.set_result("test")
    flow_control.resume_writing()

    assert waiter.done()
    assert not waiter.cancelled()


async def test_flow_control_mixin_connection_lost_exception() -> None:
    event_loop = asyncio.get_running_loop()

    flow_control = FlowControlMixin(event_loop)
    flow_control.pause_writing()
    waiter = event_loop.create_future()

    flow_control._drain_waiters.append(waiter)

    exc = ConnectionAbortedError("boom")
    flow_control.connection_lost(exc)

    assert waiter.done()
    assert not waiter.cancelled()
    assert waiter.exception() is exc


async def test_flow_control_mixin_connection_lost_no_exception() -> None:
    event_loop = asyncio.get_running_loop()

    flow_control = FlowControlMixin(event_loop)
    flow_control.pause_writing()
    waiter = event_loop.create_future()

    flow_control._drain_waiters.append(waiter)

    flow_control.connection_lost(None)

    assert waiter.done()
    assert not waiter.cancelled()
    assert waiter.exception() is None


async def test_flow_control_mixin_connection_lost_done() -> None:
    event_loop = asyncio.get_running_loop()

    flow_control = FlowControlMixin(event_loop)
    flow_control.pause_writing()
    waiter = event_loop.create_future()

    flow_control._drain_waiters.append(waiter)
    exc = ConnectionResetError("boom")
    waiter.set_exception(exc)

    flow_control.connection_lost(None)

    assert waiter.done()
    assert not waiter.cancelled()
    assert waiter.exception() is exc


async def test_flow_control_mixin_drain_helper() -> None:
    loop = asyncio.get_running_loop()
    flow_control = FlowControlMixin(loop)

    await flow_control._drain_helper()


async def test_flow_control_mixin_drain_helper_connection_lost() -> None:
    loop = asyncio.get_running_loop()
    flow_control = FlowControlMixin(loop)
    flow_control.pause_writing()
    flow_control.connection_lost(None)

    with pytest.raises(ConnectionResetError):
        await flow_control._drain_helper()


async def test_protocol_connection_lost_after_quit_resolves_waiter(
    driver: ProtocolDriver,
) -> None:
    """
    Regression test for https://github.com/cole/aiosmtplib/issues/345.

    When the peer drops the transport with an exception after ``QUIT\\r\\n``
    has been written but before the 221 reply is parsed (e.g. AWS SES closes
    TLS without ``close_notify``, surfaced as ``connection_lost(SSLEOFError)``),
    the response waiter must be resolved so that ``SMTP.quit()`` returns
    promptly instead of blocking until the read timeout.
    """
    driver.protocol._quit_sent = True
    waiter = driver.protocol._response_waiter
    assert waiter is not None and not waiter.done()

    driver.protocol.connection_lost(
        ssl.SSLEOFError("EOF occurred in violation of protocol")
    )

    assert waiter.done()
    assert waiter.exception() is None
    response = waiter.result()
    assert response.code == 221


async def test_protocol_eof_received_after_quit_resolves_waiter(
    driver: ProtocolDriver,
) -> None:
    driver.protocol._quit_sent = True
    waiter = driver.protocol._response_waiter
    assert waiter is not None and not waiter.done()

    assert not driver.protocol.eof_received()

    assert waiter.done()
    assert waiter.exception() is None
    assert waiter.result().code == 221


async def test_protocol_quit_flag_reset_after_response(
    driver: ProtocolDriver,
) -> None:
    driver.feed(b"220 hi\r\n")
    await driver.protocol.read_response(timeout=1.0)

    quit_task = asyncio.create_task(
        driver.protocol.execute_command(b"QUIT", timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"500 QUIT refused\r\n")
    response = await quit_task
    assert response.code == 500
    assert not driver.protocol._quit_sent

    noop_task = asyncio.create_task(
        driver.protocol.execute_command(b"NOOP", timeout=1.0)
    )
    await driver.wait_for_writes(2)
    driver.protocol.connection_lost(ConnectionResetError("boom"))

    with pytest.raises(SMTPServerDisconnected):
        await noop_task


@pytest.mark.parametrize("command", (b"quit", b"Quit"))
async def test_protocol_lowercase_quit_resolves_on_eof(
    driver: ProtocolDriver, command: bytes
) -> None:
    driver.feed(b"220 hi\r\n")
    await driver.protocol.read_response(timeout=1.0)

    quit_task = asyncio.create_task(
        driver.protocol.execute_command(command, timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.protocol.eof_received()

    response = await quit_task
    assert response.code == 221
    assert not driver.protocol._quit_sent


async def test_protocol_connection_lost_without_quit_raises(
    driver: ProtocolDriver,
) -> None:
    """
    Without an outstanding QUIT, ``connection_lost`` must continue to
    surface ``SMTPServerDisconnected`` on the response waiter.
    """
    waiter = driver.protocol._response_waiter
    assert waiter is not None and not waiter.done()

    driver.protocol.connection_lost(ConnectionResetError("boom"))

    assert waiter.done()
    exc = waiter.exception()
    assert isinstance(exc, SMTPServerDisconnected)


@pytest.mark.parametrize(
    "arg",
    (
        b"FROM:<a@b.com\r\nRCPT TO:<hijacker@example.com>",
        b"FROM:<a@b.com\rRCPT TO:<hijacker@example.com>",
        b"FROM:<a@b.com\nRCPT TO:<hijacker@example.com>",
        b"FROM:<a@b.com\x00>",
        b"FROM:<a@b.com\tEVIL>",
        b"FROM:<a@b.com\x7f>",
    ),
    ids=("crlf", "cr", "lf", "nul", "tab", "del"),
)
async def test_protocol_execute_command_rejects_injected_args(
    driver: ProtocolDriver, arg: bytes
) -> None:
    with pytest.raises(ValueError, match="prohibited"):
        await driver.protocol.execute_command(b"MAIL", arg, timeout=1.0)

    assert driver.transport.writes == []


async def test_protocol_execute_command_rejects_injected_option(
    driver: ProtocolDriver,
) -> None:
    with pytest.raises(ValueError, match="prohibited"):
        await driver.protocol.execute_command(
            b"MAIL", b"FROM:<a@b.com>", b"BODY=8BITMIME\r\nDATA", timeout=1.0
        )

    assert driver.transport.writes == []


async def test_protocol_ignores_unsolicited_data_between_commands(
    driver: ProtocolDriver,
) -> None:
    """
    Data received while no command is outstanding must be discarded, not stored
    on the next waiter. Otherwise a single unsolicited line permanently desyncs
    every subsequent command/response pair by one.
    """
    # Greeting, consumed by a normal read.
    driver.feed(b"220 hi\r\n")
    greeting = await driver.protocol.read_response(timeout=1.0)
    assert greeting.code == 220

    # An unsolicited line arrives while the client is idle between commands.
    driver.feed(b"250 unsolicited\r\n")
    assert driver.protocol._response_waiter is not None
    assert not driver.protocol._response_waiter.done()
    assert driver.protocol._buffer == bytearray()

    # The next command must receive its OWN response, not the stale line.
    task = asyncio.create_task(driver.protocol.execute_command(b"NOOP", timeout=1.0))
    await driver.wait_for_writes(1)
    driver.feed(b"250 real noop reply\r\n")

    response = await task
    assert response.code == 250
    assert response.message == "real noop reply"


async def test_protocol_ignores_unsolicited_multiline_data(
    driver: ProtocolDriver,
) -> None:
    """An unsolicited multiline response between commands must be discarded."""
    driver.feed(b"220 hi\r\n")
    greeting = await driver.protocol.read_response(timeout=1.0)
    assert greeting.code == 220

    # A full multiline response arrives while no command is outstanding.
    driver.feed(b"250-foo\r\n250-bar\r\n250 baz\r\n")
    assert driver.protocol._response_waiter is not None
    assert not driver.protocol._response_waiter.done()
    assert driver.protocol._buffer == bytearray()

    task = asyncio.create_task(driver.protocol.execute_command(b"NOOP", timeout=1.0))
    await driver.wait_for_writes(1)
    driver.feed(b"250 real\r\n")

    response = await task
    assert response.code == 250
    assert response.message == "real"


async def test_protocol_ignores_unsolicited_partial_data(
    driver: ProtocolDriver,
) -> None:
    """
    Unsolicited data fragmented across data_received calls between commands
    must be discarded, not buffered for the next command.
    """
    driver.feed(b"220 hi\r\n")
    greeting = await driver.protocol.read_response(timeout=1.0)
    assert greeting.code == 220

    # Unsolicited response trickling in across multiple chunks, including a
    # mid-line split, while no command is outstanding.
    driver.feed(b"250-foo\r\n")
    driver.feed(b"250 ba")
    driver.feed(b"r\r\n")
    assert driver.protocol._response_waiter is not None
    assert not driver.protocol._response_waiter.done()
    assert driver.protocol._buffer == bytearray()

    task = asyncio.create_task(driver.protocol.execute_command(b"NOOP", timeout=1.0))
    await driver.wait_for_writes(1)
    driver.feed(b"250 real\r\n")

    response = await task
    assert response.code == 250
    assert response.message == "real"


async def test_protocol_ignores_unsolicited_data_after_response(
    driver: ProtocolDriver,
) -> None:
    """
    Unsolicited data that arrives together with a response must be discarded,
    not left in the buffer for the next command.
    """
    driver.feed(b"220 hi\r\n250 unsolicited\r\n")
    greeting = await driver.protocol.read_response(timeout=1.0)
    assert greeting.code == 220
    assert driver.protocol._buffer == bytearray()

    task = asyncio.create_task(driver.protocol.execute_command(b"NOOP", timeout=1.0))
    await driver.wait_for_writes(1)
    driver.feed(b"550 real\r\n")

    response = await task
    assert response.code == 550
    assert response.message == "real"


async def test_protocol_data_received_without_response_waiter() -> None:
    """
    Data can arrive after the connection is lost but before cleanup
    (e.g. a queued data_received callback); it should be dropped, not raise.
    """
    protocol = SMTPProtocol(loop=asyncio.get_running_loop())
    assert protocol._response_waiter is None

    protocol.data_received(b"421 Going away\r\n")

    assert not protocol._buffer


async def test_protocol_malformed_response_closes_connection(
    connect_protocol: ConnectProtocol,
) -> None:
    """
    A reply we cannot parse means we no longer know where the next reply
    starts, so the connection must be dropped rather than left desynced with
    the bad bytes still buffered.
    """

    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.readline()
        writer.write(b"ERROR\r\n250 ok\r\n")
        await writer.drain()
        await reader.read(1000)

    protocol = await connect_protocol(client_connected)

    with pytest.raises(SMTPResponseException, match="Malformed SMTP response line"):
        await protocol.execute_command(b"NOOP", timeout=1.0)

    assert not protocol.is_connected
    assert protocol._buffer == bytearray()

    with pytest.raises(SMTPServerDisconnected):
        await protocol.execute_command(b"NOOP", timeout=1.0)


async def test_protocol_response_overrun_closes_connection(
    connect_protocol: ConnectProtocol, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The rest of an oversized reply keeps arriving after the error is raised,
    and must not be paired with the next command.
    """

    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.readline()
        writer.write(b"250-spam\r\n" * 100)
        await writer.drain()
        await reader.read(1000)

    protocol = await connect_protocol(client_connected)
    monkeypatch.setattr("aiosmtplib.protocol.MAX_RESPONSE_LENGTH", 128)

    with pytest.raises(SMTPResponseException, match="Response too long"):
        await protocol.execute_command(b"NOOP", timeout=1.0)

    assert not protocol.is_connected

    with pytest.raises(SMTPServerDisconnected):
        await protocol.execute_command(b"NOOP", timeout=1.0)


async def test_protocol_data_command_slow_reader(
    connect_protocol: ConnectProtocol,
) -> None:
    """
    The reply timeout must not start until the message has been handed off, so
    an upload that takes longer than the timeout but never stalls succeeds.
    """

    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        sock = writer.get_extra_info("socket")
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 64 * 1024)
        await reader.readline()
        writer.write(b"354 go\r\n")
        await writer.drain()
        while True:
            chunk = await reader.read(64 * 1024)
            if not chunk or chunk.endswith(b"\r\n.\r\n"):
                break
            await asyncio.sleep(0.01)
        writer.write(b"250 ok\r\n")
        await writer.drain()

    protocol = await connect_protocol(client_connected)
    # Keep kernel buffers small, so backpressure reflects what the server has
    # actually read rather than what the kernel has absorbed.
    assert protocol.transport is not None
    sock = protocol.transport.get_extra_info("socket")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 64 * 1024)

    response = await protocol.execute_data_command(
        b"x" * (4 * 1024 * 1024), timeout=0.2
    )

    assert response.code == 250


async def test_protocol_data_command_waits_for_drain(driver: ProtocolDriver) -> None:
    driver.transport.pause_writes = True

    message = b"x" * DATA_CHUNK_SIZE
    task = asyncio.create_task(
        driver.protocol.execute_data_command(message, timeout=0.5)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"354 go\r\n")

    # Each chunk stalls for less than the timeout, but the upload as a whole
    # takes longer than it. Only inactivity should count.
    for expected_writes in (2, 3):
        await driver.wait_for_writes(expected_writes)
        assert len(driver.transport.writes) == expected_writes
        await asyncio.sleep(0.3)
        assert not task.done()
        driver.protocol.resume_writing()

    driver.feed(b"250 ok\r\n")

    response = await task
    assert response.code == 250
    assert b"".join(driver.transport.writes[1:]) == message + b"\r\n.\r\n"


async def test_protocol_data_command_drain_timeout(driver: ProtocolDriver) -> None:
    driver.transport.pause_writes = True

    task = asyncio.create_task(
        driver.protocol.execute_data_command(b"hello", timeout=0.05)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"354 go\r\n")

    with pytest.raises(SMTPTimeoutError, match="sending message data"):
        await task


@pytest.mark.parametrize("exc_class", (ConnectionResetError, BrokenPipeError))
async def test_protocol_data_command_drain_connection_lost(
    driver: ProtocolDriver, exc_class: type[ConnectionError]
) -> None:
    driver.transport.pause_writes = True

    task = asyncio.create_task(
        driver.protocol.execute_data_command(b"hello", timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"354 go\r\n")
    await driver.wait_for_writes(2)
    driver.protocol.connection_lost(exc_class())

    with pytest.raises(SMTPServerDisconnected) as exc_info:
        await task

    assert isinstance(exc_info.value.__cause__, exc_class)
    assert exc_info.value.__context__ is exc_info.value.__cause__


@pytest.mark.parametrize(
    "reply, expected_exception",
    ((b"552 too large\r\n", SMTPDataError), (b"250 ok\r\n", SMTPServerDisconnected)),
    ids=("error", "ok"),
)
async def test_protocol_data_command_reply_before_connection_lost(
    driver: ProtocolDriver, reply: bytes, expected_exception: type[Exception]
) -> None:
    """
    An error reply sent before the upload finished should be raised, but a
    success reply can't be trusted, as the server didn't get the full message.
    """
    driver.transport.pause_writes = True

    task = asyncio.create_task(
        driver.protocol.execute_data_command(b"hello", timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"354 go\r\n")
    await driver.wait_for_writes(2)
    driver.feed(reply)
    driver.protocol.connection_lost(BrokenPipeError())

    with pytest.raises(expected_exception):
        await task


async def test_protocol_data_command_transport_closing_after_start(
    driver: ProtocolDriver,
) -> None:
    task = asyncio.create_task(
        driver.protocol.execute_data_command(b"hello", timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"354 go\r\n")
    driver.transport.close()

    with pytest.raises(SMTPServerDisconnected, match="Connection lost"):
        await task


async def test_protocol_data_command_cancelled_during_drain(
    driver: ProtocolDriver,
) -> None:
    driver.transport.pause_writes = True

    task = asyncio.create_task(
        driver.protocol.execute_data_command(b"hello", timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"354 go\r\n")
    await driver.wait_for_writes(2)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert driver.transport.closed


async def test_protocol_data_command_writes_in_chunks(driver: ProtocolDriver) -> None:
    message = b"x" * (DATA_CHUNK_SIZE * 2 + 1)
    task = asyncio.create_task(
        driver.protocol.execute_data_command(message, timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"354 go\r\n")
    await driver.wait_for_writes(4)
    driver.feed(b"250 ok\r\n")
    await task

    body = b"".join(driver.transport.writes[1:])
    assert body == message + b"\r\n.\r\n"
    assert len(driver.transport.writes) == 4
    assert all(len(chunk) <= DATA_CHUNK_SIZE for chunk in driver.transport.writes[1:])


async def test_protocol_malformed_response_on_closing_transport(
    driver: ProtocolDriver,
) -> None:
    """
    A bad reply arriving after the transport has already started closing
    still fails the waiter, without trying to close the transport again.
    """
    task = asyncio.create_task(driver.protocol.execute_command(b"NOOP", timeout=1.0))
    await driver.wait_for_writes(1)
    driver.transport.close()
    driver.feed(b"ERROR\r\n")

    with pytest.raises(SMTPResponseException, match="Malformed SMTP response line"):
        await task

    assert driver.protocol._buffer == bytearray()


async def test_protocol_read_response_cancelled_after_connection_lost(
    driver: ProtocolDriver,
) -> None:
    """
    Cancellation delivered in the same loop iteration as connection_lost
    should propagate without trying to close the (already gone) transport.
    """
    task = asyncio.create_task(driver.protocol.execute_command(b"NOOP", timeout=1.0))
    await driver.wait_for_writes(1)
    driver.protocol.connection_lost(None)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert driver.protocol.transport is None
    assert not driver.transport.closed


async def test_protocol_data_command_cancelled_after_connection_lost(
    driver: ProtocolDriver,
) -> None:
    driver.transport.pause_writes = True

    task = asyncio.create_task(
        driver.protocol.execute_data_command(b"hello", timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"354 go\r\n")
    await driver.wait_for_writes(2)
    driver.protocol.connection_lost(None)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert driver.protocol.transport is None
    assert not driver.transport.closed


async def test_protocol_drain_waiter_exception_marked_retrieved(
    driver: ProtocolDriver,
) -> None:
    loop = asyncio.get_running_loop()
    unhandled: list[object] = []
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: unhandled.append(context))
    try:
        driver.transport.pause_writes = True

        task = asyncio.create_task(
            driver.protocol.execute_data_command(b"hello", timeout=1.0)
        )
        await driver.wait_for_writes(1)
        driver.feed(b"354 go\r\n")
        await driver.wait_for_writes(2)
        driver.protocol.connection_lost(ConnectionResetError("boom"))
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        del task
        gc.collect()
    finally:
        loop.set_exception_handler(previous_handler)

    assert unhandled == []


async def test_protocol_start_tls_transport_closing_after_reply(
    driver: ProtocolDriver, client_tls_context: ssl.SSLContext
) -> None:
    task = asyncio.create_task(
        driver.protocol.start_tls(client_tls_context, timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.transport.close()
    driver.feed(b"220 Go ahead\r\n")

    with pytest.raises(SMTPServerDisconnected, match="Connection lost"):
        await task


@pytest.mark.parametrize("split", (False, True), ids=("whole", "bytewise"))
@pytest.mark.parametrize(
    "data, expected",
    (
        (b"250\r\n", (250, "")),
        (b"250 ok\n", (250, "ok")),
        (b"220-wait\r\n220-more\r\n220 go\r\n", (220, "wait\nmore\ngo")),
        (b"250-a\n250 b\n", (250, "a\nb")),
        (b"250-\r\n250-STARTTLS\r\n250 SIZE\r\n", (250, "\nSTARTTLS\nSIZE")),
        (b"250-ok\r\n550 no\r\n", (550, "ok\nno")),
    ),
    ids=(
        "code only",
        "bare LF",
        "multiline",
        "multiline bare LF",
        "blank first line",
        "mixed codes",
    ),
)
async def test_protocol_response_framing(
    driver: ProtocolDriver, data: bytes, expected: tuple[int, str], split: bool
) -> None:
    for chunk in [bytes([byte]) for byte in data] if split else [data]:
        driver.feed(chunk)

    assert await driver.protocol.read_response(timeout=1.0) == expected


@pytest.mark.parametrize(
    "data",
    (b"25\r\n", b"+25 x\r\n", b"2_5 x\r\n", b"2500 x\r\n", b"250ok\r\n", b"\r\n"),
)
async def test_protocol_invalid_response_code(
    driver: ProtocolDriver, data: bytes
) -> None:
    driver.feed(data)

    with pytest.raises(SMTPResponseException, match="Malformed SMTP response line"):
        await driver.protocol.read_response(timeout=1.0)

    assert driver.transport.closed


async def test_protocol_data_command_dot_stuffing(driver: ProtocolDriver) -> None:
    message = b".a\n.\n..b\r.\rmid.dle\r\n."
    task = asyncio.create_task(
        driver.protocol.execute_data_command(message, timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"354 go\r\n")
    await driver.wait_for_writes(2)
    driver.feed(b"250 ok\r\n")
    await task

    assert b"".join(driver.transport.writes[1:]) == (
        b"..a\r\n..\r\n...b\r\n..\r\nmid.dle\r\n..\r\n.\r\n"
    )


async def test_protocol_response_timeout_aborts_transport(
    driver: ProtocolDriver,
) -> None:
    with pytest.raises(SMTPReadTimeoutError):
        await driver.protocol.execute_command(b"NOOP", timeout=0.01)

    assert driver.transport.aborted


async def test_protocol_read_response_base_exception_aborts_transport(
    driver: ProtocolDriver, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def interrupted_read(timeout: float | None = None) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(driver.protocol, "read_response", interrupted_read)

    with pytest.raises(KeyboardInterrupt):
        await driver.protocol.execute_command(b"NOOP", timeout=1.0)

    assert driver.transport.aborted


async def test_protocol_drain_base_exception_aborts_transport(
    driver: ProtocolDriver, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def interrupted_drain(timeout: float | None = None) -> None:
        raise KeyboardInterrupt

    orig_write = driver.transport.write

    def feed_start_input(data: bytes) -> None:
        orig_write(data)
        if data == b"DATA\r\n":
            driver.feed(b"354 go\r\n")

    monkeypatch.setattr(driver.transport, "write", feed_start_input)
    monkeypatch.setattr(driver.protocol, "_drain_helper", interrupted_drain)

    with pytest.raises(KeyboardInterrupt):
        await driver.protocol.execute_data_command(b"hello", timeout=1.0)

    assert driver.transport.aborted


async def test_protocol_incremental_multiline_response(
    driver: ProtocolDriver,
) -> None:
    for _ in range(1000):
        driver.feed(b"250-\n")
    driver.feed(b"250 ok\r\n")

    response = await driver.protocol.read_response(timeout=1.0)
    assert response.code == 250
    assert response.message == "\n" * 1000 + "ok"
    assert driver.protocol._buffer == bytearray()
    assert driver.protocol._response_lines == []
    assert driver.protocol._response_bytes == 0


async def test_protocol_incremental_continuation_overrun(
    driver: ProtocolDriver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("aiosmtplib.protocol.MAX_RESPONSE_LENGTH", 32)
    for _ in range(10):
        driver.feed(b"250-spam\r\n")

    with pytest.raises(SMTPResponseException, match="Response too long"):
        await driver.protocol.read_response(timeout=1.0)

    assert driver.transport.closed
    assert driver.protocol._buffer == bytearray()
    assert driver.protocol._response_lines == []
    assert driver.protocol._response_bytes == 0


@given(binary())
@example(b"")
@example(b"\r")
@example(b"\n")
@example(b"\r\n")
@example(b"\r\r\n")
@example(b"\n\r")
@example(b"a\r\nb\r\n")
@example(b"a\nb\nc")
@example(b"a\rb\r\nc")
def test_normalized_message_length_matches_normalize(message: bytes) -> None:
    normalized = normalize_message_line_endings(message)
    assert normalized_message_length(message) == len(normalized)
    assert normalized.endswith(b"\r\n")
    assert b"\r" not in normalized.replace(b"\r\n", b"")
    assert b"\n" not in normalized.replace(b"\r\n", b"")


async def test_protocol_data_command_terminator_splits_full_chunk(
    driver: ProtocolDriver,
) -> None:
    message = b"x" * (DATA_CHUNK_SIZE - 2) + b"\r\n"
    task = asyncio.create_task(
        driver.protocol.execute_data_command(message, timeout=1.0)
    )
    await driver.wait_for_writes(1)
    driver.feed(b"354 go\r\n")
    await driver.wait_for_writes(3)
    driver.feed(b"250 ok\r\n")
    await task

    assert driver.transport.writes[1:] == [message, b".\r\n"]
    assert all(len(chunk) <= DATA_CHUNK_SIZE for chunk in driver.transport.writes[1:])


async def test_protocol_writes_proxy_header_on_connection_made() -> None:
    header = b"PROXY TCP4 192.0.2.1 203.0.113.5 51234 25\r\n"
    protocol = SMTPProtocol(proxy_header=header)
    transport = FakeTransport(protocol)

    protocol.connection_made(transport)

    assert transport.writes == [header]
    assert protocol._response_pending


async def test_protocol_no_writes_without_proxy_header() -> None:
    protocol = SMTPProtocol()
    transport = FakeTransport(protocol)

    protocol.connection_made(transport)

    assert transport.writes == []


async def test_protocol_defer_tls_ignores_pre_tls_plaintext(
    client_tls_context: ssl.SSLContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    header = b"PROXY TCP4 192.0.2.1 203.0.113.5 51234 465\r\n"
    protocol = SMTPProtocol(proxy_header=header, defer_tls=True)
    transport = FakeTransport(protocol)
    protocol.connection_made(transport)

    assert transport.writes == [header]
    assert not protocol._response_pending

    # Plaintext injected before TLS negotiation must be dropped.
    protocol.data_received(b"220 injected plaintext greeting\r\n")
    assert protocol._response_waiter is not None
    assert not protocol._response_waiter.done()
    assert protocol._buffer == bytearray()

    async def fake_start_tls(
        raw_transport: asyncio.BaseTransport, *args: Any, **kwargs: Any
    ) -> asyncio.BaseTransport:
        protocol.data_received(b"220 encrypted greeting\r\n")
        return raw_transport

    monkeypatch.setattr(asyncio.get_running_loop(), "start_tls", fake_start_tls)

    await protocol.upgrade_transport(client_tls_context, server_hostname="localhost")
    greeting = await protocol.read_response(timeout=1.0)
    assert greeting.code == 220
    assert greeting.message == "encrypted greeting"
    assert protocol._over_ssl
