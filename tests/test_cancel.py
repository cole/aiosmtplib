"""
Cancellation tests.
"""

import asyncio
from typing import Any

import pytest

from aiosmtplib import SMTP, SMTPServerDisconnected, SMTPStatus

from .smtpd import reply


@pytest.mark.smtpd_mocks(smtp_NOOP=reply("250 all done", delay=1.0))
async def test_cancelled_command_closes_connection(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(smtp_client.noop(), 0.01)

    # The reply is still in flight, so the connection can't be reused without
    # pairing that reply with the next command.
    assert smtp_client.protocol is None
    assert smtp_client.transport is None
    assert not smtp_client.is_connected

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.noop()


@pytest.mark.smtpd_mocks(smtp_DATA=reply("250 all done", delay=1.0))
async def test_cancelled_data_closes_connection(smtp_client: SMTP) -> None:
    await smtp_client.connect()
    await smtp_client.mail("j@example.com")
    await smtp_client.rcpt("test@example.com")

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(smtp_client.data("HELLO WORLD"), 0.01)

    assert not smtp_client.is_connected


@pytest.mark.smtpd_options(tls=False)
@pytest.mark.smtpd_mocks(smtp_STARTTLS=reply("250 all done", delay=1.0))
async def test_cancelled_starttls_closes_connection(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(smtp_client.starttls(), 0.01)

    assert not smtp_client.is_connected


@pytest.mark.smtpd_mocks(smtp_EHLO=reply("250 all done", delay=1.0))
async def test_cancel_while_waiting_for_command_lock_keeps_connection(
    smtp_client: SMTP,
) -> None:
    await smtp_client.connect()

    ehlo_task = asyncio.create_task(smtp_client.ehlo(timeout=2.0))
    await asyncio.sleep(0)
    noop_task = asyncio.create_task(smtp_client.noop())
    await asyncio.sleep(0)

    # NOOP never got as far as writing, so the connection is still in sync.
    noop_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await noop_task

    assert smtp_client.is_connected
    response = await ehlo_task
    assert response.code == SMTPStatus.completed

    response = await smtp_client.noop()
    assert response.code == SMTPStatus.completed


@pytest.mark.parametrize(
    "exc_class", (asyncio.CancelledError, KeyboardInterrupt, SystemExit)
)
async def test_sendmail_cancelled_between_commands_closes_connection(
    smtp_client: SMTP,
    monkeypatch: pytest.MonkeyPatch,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    exc_class: type[BaseException],
) -> None:
    async def interrupted_rcpt(*args: Any, **kwargs: Any) -> None:
        raise exc_class

    await smtp_client.connect()
    monkeypatch.setattr(smtp_client, "rcpt", interrupted_rcpt)

    # Interruption lands after MAIL FROM completes, leaving the envelope open
    # on the server; close rather than spend a round trip on RSET.
    with pytest.raises(exc_class):
        await smtp_client.sendmail("j@example.com", ["test@example.com"], "blah")

    assert received_commands[-1][0] == "MAIL"
    assert not smtp_client.is_connected


@pytest.mark.parametrize("exc_class", (KeyboardInterrupt, SystemExit))
async def test_connect_base_exception_releases_lock(
    smtp_client: SMTP,
    monkeypatch: pytest.MonkeyPatch,
    exc_class: type[BaseException],
) -> None:
    async def interrupted_hostname() -> str:
        raise exc_class

    monkeypatch.setattr(
        smtp_client, "_get_default_local_hostname", interrupted_hostname
    )

    with pytest.raises(exc_class):
        await smtp_client.connect()

    monkeypatch.undo()

    assert not smtp_client.is_connected
    assert smtp_client._connect_lock is not None
    assert not smtp_client._connect_lock.locked()

    await asyncio.wait_for(smtp_client.connect(), timeout=5.0)
    assert smtp_client.is_connected
    await smtp_client.quit()


@pytest.mark.parametrize(
    "exc_class", (asyncio.CancelledError, KeyboardInterrupt, SystemExit)
)
async def test_aexit_on_base_exception_skips_quit(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    exc_class: type[BaseException],
) -> None:
    with pytest.raises(exc_class):
        async with smtp_client:
            raise exc_class

    assert not any(command == "QUIT" for command, _ in received_commands)
    assert not smtp_client.is_connected


async def test_aexit_when_already_closed_skips_quit(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    async with smtp_client:
        smtp_client.close()

    assert not any(command == "QUIT" for command, _ in received_commands)
    assert not smtp_client.is_connected
