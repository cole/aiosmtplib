"""
Connectivity tests.
"""

import asyncio
import pathlib
import socket
from typing import Any

import pytest
from aiosmtpd.smtp import SMTP as SMTPD

from aiosmtplib import (
    SMTP,
    SMTPConnectError,
    SMTPException,
    SMTPResponseException,
    SMTPServerDisconnected,
    SMTPStatus,
)

from .smtpd import ehlo_reply, mock_response_delayed_close, reply


async def close_during_read_response(smtpd: SMTPD, *args: Any, **kwargs: Any) -> None:
    # Read one line of data, then cut the connection.
    await smtpd.push(f"{SMTPStatus.start_input} End data with <CR><LF>.<CR><LF>")

    await smtpd._reader.readline()
    smtpd.transport.close()


async def test_plain_smtp_connect(
    smtp_client: SMTP, smtpd_server: asyncio.AbstractServer
) -> None:
    """
    Use an explicit connect/quit here, as other tests use the context manager.
    """
    await smtp_client.connect()
    assert smtp_client.is_connected

    await smtp_client.quit()
    assert not smtp_client.is_connected


async def test_quit_then_connect_ok(
    smtp_client: SMTP, smtpd_server: asyncio.AbstractServer
) -> None:
    async with smtp_client:
        response = await smtp_client.quit()
        assert response.code == SMTPStatus.closing

        # Next command should fail
        with pytest.raises(SMTPServerDisconnected):
            response = await smtp_client.noop()

        await smtp_client.connect()

        # after reconnect, it should work again
        response = await smtp_client.noop()
        assert response.code == SMTPStatus.completed


async def test_connect_while_connected_raises(
    smtp_client: SMTP, smtpd_server: asyncio.AbstractServer
) -> None:
    await smtp_client.connect()
    assert smtp_client.is_connected

    # Connecting an already-connected client is an error, not a deadlock.
    with pytest.raises(SMTPException, match="already connected"):
        await asyncio.wait_for(smtp_client.connect(), 1.0)

    # The existing connection is untouched.
    assert smtp_client.is_connected
    response = await smtp_client.noop()
    assert response.code == SMTPStatus.completed


@pytest.mark.smtpd_mocks(_handle_client=reply("421 retry in 5 minutes", then="close"))
async def test_bad_connect_response_raises_error(smtp_client: SMTP) -> None:
    with pytest.raises(SMTPConnectError):
        await smtp_client.connect()

    assert smtp_client.transport is None
    assert smtp_client.protocol is None


@pytest.mark.smtpd_mocks(_handle_client=reply(then="eof"))
async def test_eof_on_connect_raises_connect_error(smtp_client: SMTP) -> None:
    with pytest.raises(SMTPConnectError):
        await smtp_client.connect()

    assert smtp_client.transport is None
    assert smtp_client.protocol is None


@pytest.mark.smtpd_mocks(_handle_client=reply(then="close"))
async def test_close_on_connect_raises_connect_error(smtp_client: SMTP) -> None:
    with pytest.raises(SMTPConnectError):
        await smtp_client.connect()

    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_NOOP=reply("421 retry in 5 minutes", then="close"))
async def test_421_closes_connection(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    with pytest.raises(SMTPResponseException):
        await smtp_client.noop()

    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_NOOP=reply(then="close"))
async def test_disconnected_server_raises_on_client_read(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.execute_command(b"NOOP")

    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_NOOP=reply(then="eof"))
async def test_disconnected_server_raises_on_client_write(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.execute_command(b"NOOP")

    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_DATA=reply(then="close"))
async def test_disconnected_server_raises_on_data_read(smtp_client: SMTP) -> None:
    await smtp_client.connect()
    await smtp_client.ehlo()
    await smtp_client.mail("sender@example.com")
    await smtp_client.rcpt("recipient@example.com")

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.data("A MESSAGE")

    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_DATA=close_during_read_response)
async def test_disconnected_server_raises_on_data_write(smtp_client: SMTP) -> None:
    await smtp_client.connect()
    await smtp_client.ehlo()
    await smtp_client.mail("sender@example.com")
    await smtp_client.rcpt("recipient@example.com")
    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.data("A MESSAGE\nLINE2")

    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_STARTTLS=reply(then="close"))
async def test_disconnected_server_raises_on_starttls(smtp_client: SMTP) -> None:
    await smtp_client.connect()
    await smtp_client.ehlo()

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.starttls(timeout=1.0)

    assert not smtp_client.is_connected


async def test_context_manager(
    smtp_client: SMTP, smtpd_server: asyncio.AbstractServer
) -> None:
    async with smtp_client:
        assert smtp_client.is_connected

        response = await smtp_client.noop()
        assert response.code == SMTPStatus.completed

    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_NOOP=reply(then="close"))
async def test_context_manager_disconnect_handling(smtp_client: SMTP) -> None:
    """
    Exceptions can be raised, but the context manager should handle
    disconnection.
    """
    async with smtp_client:
        assert smtp_client.is_connected

        try:
            await smtp_client.noop()
        except SMTPServerDisconnected:
            pass

    assert not smtp_client.is_connected


async def test_context_manager_exception_quits(
    smtp_client: SMTP,
    smtpd_server: asyncio.AbstractServer,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    with pytest.raises(ZeroDivisionError):
        async with smtp_client:
            1 / 0  # noqa

    assert received_commands[-1][0] == "QUIT"


async def test_context_manager_connect_exception_closes(
    smtp_client: SMTP,
    smtpd_server: asyncio.AbstractServer,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    with pytest.raises(ConnectionError):
        async with smtp_client:
            raise ConnectionError("Failed!")

    assert len(received_commands) == 0


async def test_context_manager_with_manual_connection(
    smtp_client: SMTP, smtpd_server: asyncio.AbstractServer
) -> None:
    await smtp_client.connect()

    assert smtp_client.is_connected

    async with smtp_client:
        assert smtp_client.is_connected

        await smtp_client.quit()

        assert not smtp_client.is_connected

    assert not smtp_client.is_connected


async def test_context_manager_double_entry(
    smtp_client: SMTP, smtpd_server: asyncio.AbstractServer
) -> None:
    async with smtp_client:
        async with smtp_client:
            assert smtp_client.is_connected
            response = await smtp_client.noop()
            assert response.code == SMTPStatus.completed

        # The first exit should disconnect us
        assert not smtp_client.is_connected
    assert not smtp_client.is_connected


async def test_connect_error_leaves_client_reusable(
    hostname: str, unused_tcp_port: int
) -> None:
    client = SMTP(hostname=hostname, port=unused_tcp_port, timeout=1.0)

    with pytest.raises(SMTPConnectError):
        # SMTPConnectTimeoutError vs SMTPConnectError here depends on
        # processing time.
        await client.connect()

    # A failed connect must not leave the client half-connected or holding
    # the connect lock, so a second attempt fails the same way rather than
    # hanging.
    assert not client.is_connected
    assert client._connect_lock is not None
    assert not client._connect_lock.locked()

    with pytest.raises(SMTPConnectError):
        await client.connect()


@pytest.mark.smtpd_mocks(smtp_NOOP=reply(then="close"))
async def test_server_unexpected_disconnect_on_command_then_reconnect(
    smtp_client: SMTP,
) -> None:
    await smtp_client.connect()
    await smtp_client.ehlo()

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.noop()

    assert not smtp_client.is_connected
    assert not smtp_client._connect_lock.locked()

    await asyncio.wait_for(smtp_client.connect(), 1.0)

    assert smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_STARTTLS=reply("220 go for it", then="close"))
async def test_server_unexpected_disconnect_on_starttls_then_reconnect(
    smtp_client: SMTP,
) -> None:
    await smtp_client.connect()
    await smtp_client.ehlo()

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.starttls()

    assert not smtp_client.is_connected
    assert not smtp_client._connect_lock.locked()

    await asyncio.wait_for(smtp_client.connect(), 1.0)

    assert smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_DATA=reply("354 ok", then="close"))
async def test_server_unexpected_disconnect_on_data_then_reconnect(
    smtp_client: SMTP,
) -> None:
    await smtp_client.connect()
    await smtp_client.ehlo()
    await smtp_client.mail("j@example.com")
    await smtp_client.rcpt("test@example.com")

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.data(b"Test message")

    assert not smtp_client.is_connected
    assert not smtp_client._connect_lock.locked()

    await asyncio.wait_for(smtp_client.connect(), 1.0)

    assert smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_EHLO=mock_response_delayed_close)
async def test_server_unexpected_disconnect_with_delay(
    smtp_client: SMTP,
) -> None:
    await smtp_client.connect()
    await smtp_client.ehlo()

    # Wait for the delayed close
    await asyncio.sleep(0.2)

    assert not smtp_client.is_connected
    assert not smtp_client._connect_lock.locked()

    await asyncio.wait_for(smtp_client.connect(), 1.0)

    assert smtp_client.is_connected


async def test_connect_with_login(
    smtp_client: SMTP,
    smtpd_server: asyncio.AbstractServer,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    auth_username: str,
    auth_password: str,
) -> None:
    # STARTTLS is required for login
    await smtp_client.connect(
        start_tls=True,
        username=auth_username,
        password=auth_password,
    )

    assert "AUTH" in [command[0] for command in received_commands]

    await smtp_client.quit()


@pytest.mark.smtpd_options(starttls=False)
async def test_connect_with_no_starttls_support(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    assert smtp_client.is_connected
    assert not smtp_client.protocol._over_ssl

    await smtp_client.quit()


async def test_connect_via_socket(
    smtp_client: SMTP, hostname: str, smtpd_server_port: int
) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.connect((hostname, smtpd_server_port))

        await smtp_client.connect(hostname=None, port=None, sock=sock)
        response = await smtp_client.ehlo()

    assert response.code == SMTPStatus.completed


async def test_connect_via_socket_path(
    smtp_client: SMTP,
    smtpd_server_socket_path: asyncio.AbstractServer,
    socket_path: pathlib.Path | str | bytes,
) -> None:
    await smtp_client.connect(hostname=None, port=None, socket_path=socket_path)
    response = await smtp_client.ehlo()

    assert response.code == SMTPStatus.completed


@pytest.mark.smtpd_mocks(smtp_NOOP=reply(then="eof"))
async def test_disconnected_server_get_transport_info(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.execute_command(b"NOOP")

    with pytest.raises(SMTPServerDisconnected, match="Server not connected"):
        smtp_client.get_transport_info("sslcontext")


@pytest.mark.smtpd_mocks(smtp_NOOP=reply(then="eof"))
async def test_disconnected_server_data(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.execute_command(b"NOOP")

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.data("123")


async def test_create_connection_runtime_error_on_missing_loop() -> None:
    client = SMTP(timeout=1.0)
    with pytest.raises(RuntimeError, match="No event loop set"):
        await client._create_connection(1.0)


def test_password_and_oauth_token_generator_mutually_exclusive() -> None:
    """Test that password and oauth_token_generator cannot be used together."""

    async def get_token() -> str:
        return "token"

    with pytest.raises(ValueError, match="mutually exclusive"):
        SMTP(
            hostname="localhost",
            username="user@example.com",
            password="password",
            oauth_token_generator=get_token,
        )


def test_oauth_token_generator_without_username() -> None:
    """Test that oauth_token_generator can be set without username (error on connect)."""

    async def get_token() -> str:
        return "token"

    # This should not raise on init - only on connect when auth is attempted
    client = SMTP(hostname="localhost", oauth_token_generator=get_token)
    assert client._oauth_token_generator is not None


@pytest.mark.smtpd_mocks(
    smtp_EHLO=ehlo_reply("250-localhost\r\n250-STARTTLS\r\n250 AUTH PLAIN")
)
async def test_connect_with_oauth_token_generator_no_xoauth2_support(
    smtp_client: SMTP,
    smtpd_server: asyncio.AbstractServer,
) -> None:
    """Test that oauth_token_generator raises when server doesn't support XOAUTH2."""

    async def get_token() -> str:
        return "test_token"

    with pytest.raises(SMTPException, match="does not support XOAUTH2"):
        await smtp_client.connect(
            start_tls=True,
            username="user@example.com",
            oauth_token_generator=get_token,
        )


async def test_connect_with_oauth_token_generator_no_username(
    smtp_client: SMTP,
    smtpd_server: asyncio.AbstractServer,
) -> None:
    """Test that oauth_token_generator requires username."""

    async def get_token() -> str:
        return "test_token"

    with pytest.raises(SMTPException, match="username is required"):
        await smtp_client.connect(
            start_tls=True,
            oauth_token_generator=get_token,
        )


async def test_connect_cancellation_releases_lock(
    smtp_client: SMTP,
    smtpd_server: asyncio.AbstractServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow_local_hostname() -> str:
        await asyncio.sleep(10)
        return "localhost"

    monkeypatch.setattr(smtp_client, "_get_default_local_hostname", slow_local_hostname)

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(smtp_client.connect(), timeout=0.05)

    monkeypatch.undo()

    # Lock must be released so a subsequent connect() doesn't hang
    await asyncio.wait_for(smtp_client.connect(), timeout=5.0)
    assert smtp_client.is_connected
    await smtp_client.quit()


@pytest.mark.smtpd_mocks(smtp_QUIT=reply("500 unexpected error"))
async def test_aexit_closes_connection_on_non_221_quit(smtp_client: SMTP) -> None:
    async with smtp_client:
        pass

    assert not smtp_client.is_connected
    assert smtp_client.transport is None


async def test_stale_connection_lost_does_not_sabotage_reconnect(
    smtp_client: SMTP,
    smtpd_server: asyncio.AbstractServer,
) -> None:
    await smtp_client.connect()
    old_protocol = smtp_client.protocol

    await smtp_client.quit()
    await smtp_client.connect()

    assert smtp_client.is_connected
    assert smtp_client._connect_lock is not None
    assert smtp_client._connect_lock.locked()

    # Simulate a stale connection_lost from the old protocol arriving after reconnect
    old_protocol.connection_lost(None)

    assert smtp_client.is_connected
    assert smtp_client._connect_lock.locked()


async def test_waiting_connect_does_not_change_settings_in_use(
    smtp_client: SMTP, hostname: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    connecting = asyncio.Event()
    proceed = asyncio.Event()

    async def slow_local_hostname() -> str:
        connecting.set()
        await proceed.wait()
        return "localhost"

    monkeypatch.setattr(smtp_client, "_get_default_local_hostname", slow_local_hostname)

    first = asyncio.create_task(smtp_client.connect())
    await connecting.wait()
    second = asyncio.create_task(
        smtp_client.connect(
            hostname="other.example.com", username="other", password="secret"
        )
    )
    await asyncio.sleep(0)

    # The first connection must not use the second's host or credentials
    assert smtp_client.hostname == hostname
    assert smtp_client._login_username is None

    proceed.set()
    await first
    assert smtp_client.is_connected

    second.cancel()
    with pytest.raises(asyncio.CancelledError):
        await second

    await smtp_client.quit()


async def test_connect_while_connected_does_not_change_settings(
    smtp_client: SMTP, hostname: str
) -> None:
    async with smtp_client:
        with pytest.raises(SMTPException, match="already connected"):
            await smtp_client.connect(hostname="other.example.com")

        assert smtp_client.hostname == hostname


async def test_connect_invalid_config_releases_lock(smtp_client: SMTP) -> None:
    with pytest.raises(ValueError):
        await smtp_client.connect(use_tls=True, start_tls=True)

    await asyncio.wait_for(smtp_client.connect(), timeout=5.0)
    await smtp_client.quit()


async def test_connect_cleans_up_if_disconnected_before_create_connection_returns(
    smtp_client: SMTP, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop = asyncio.get_running_loop()
    real_create_connection = loop.create_connection

    async def drop_after_greeting(protocol_factory: Any, *args: Any, **kwargs: Any):
        transport, protocol = await real_create_connection(
            protocol_factory, *args, **kwargs
        )
        protocol.data_received(b"220 Ready\r\n")
        transport.close()
        protocol.connection_lost(None)
        return transport, protocol

    with monkeypatch.context() as patch:
        patch.setattr(loop, "create_connection", drop_after_greeting)
        response = await smtp_client.connect(start_tls=False)

    assert response.code == SMTPStatus.ready
    assert not smtp_client.is_connected
    assert smtp_client.protocol is None
    assert smtp_client.transport is None

    # The connect lock must have been released so a subsequent connect works
    await asyncio.wait_for(smtp_client.connect(), timeout=5.0)
    await smtp_client.quit()
