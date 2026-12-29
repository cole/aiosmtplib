"""
Tests for using clients from multiple threads and event loops.
"""

import asyncio
import email.message
import ssl
import sys
import sysconfig
import threading
from collections.abc import Callable, Generator
from typing import Any

import pytest
from aiosmtpd.controller import Controller as SMTPDController
from aiosmtpd.smtp import SMTP as SMTPD

from aiosmtplib import SMTP, SMTPException, SMTPStatus, send_sync

from .smtpd import RecordingHandler


THREAD_COUNT = 4
SENDS_PER_THREAD = 5
JOIN_TIMEOUT = 30.0


def run_in_threads(target: Callable[[int], Any]) -> None:
    """
    Run the target in several threads at once, failing on any error or hang.
    """
    barrier = threading.Barrier(THREAD_COUNT)
    errors: list[BaseException] = []

    def run(index: int) -> None:
        try:
            barrier.wait(timeout=JOIN_TIMEOUT)
            target(index)
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=run, args=(index,), daemon=True)
        for index in range(THREAD_COUNT)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=JOIN_TIMEOUT)

    assert not any(thread.is_alive() for thread in threads)
    assert errors == []


def expected_senders() -> list[str]:
    return sorted(
        f"sender-{index}-{count}@example.com"
        for index in range(THREAD_COUNT)
        for count in range(SENDS_PER_THREAD)
    )


def received_senders(messages: list[email.message.EmailMessage]) -> list[str]:
    return sorted(message["X-MailFrom"] for message in messages)


@pytest.fixture(scope="function")
def smtpd_starttls_controller(
    bind_address: str,
    unused_tcp_port: int,
    smtpd_handler: RecordingHandler,
    server_tls_context: ssl.SSLContext,
) -> Generator[SMTPDController]:
    class StartTLSController(SMTPDController):
        def factory(self) -> SMTPD:
            return SMTPD(self.handler, tls_context=server_tls_context)

    controller = StartTLSController(
        smtpd_handler, hostname=bind_address, port=unused_tcp_port
    )
    controller.start()

    yield controller

    controller.stop()


@pytest.mark.skipif(
    not sysconfig.get_config_var("Py_GIL_DISABLED"),
    reason="requires a free-threaded build",
)
def test_gil_is_disabled() -> None:
    # Importing an extension without free-threading support re-enables the GIL
    assert not sys._is_gil_enabled()


def test_send_sync_from_multiple_threads(
    hostname: str,
    smtpd_server_threaded_port: int,
    message: email.message.EmailMessage,
    received_messages: list[email.message.EmailMessage],
) -> None:
    def send_messages(index: int) -> None:
        for count in range(SENDS_PER_THREAD):
            send_sync(
                message,
                sender=f"sender-{index}-{count}@example.com",
                hostname=hostname,
                port=smtpd_server_threaded_port,
                start_tls=False,
            )

    run_in_threads(send_messages)

    assert received_senders(received_messages) == expected_senders()


@pytest.mark.filterwarnings("ignore:SMTP.sendmail_sync is deprecated")
def test_shared_client_sync_calls_send_or_raise(
    smtp_client_threaded: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
    received_messages: list[email.message.EmailMessage],
) -> None:
    sent: list[int] = []

    def sendmail(index: int) -> None:
        for _ in range(SENDS_PER_THREAD):
            try:
                smtp_client_threaded.sendmail_sync(
                    sender_str, [recipient_str], message_str
                )
            except SMTPException as exc:
                assert "another event loop" in str(exc)
            else:
                sent.append(index)

    run_in_threads(sendmail)
    # The client is still usable afterwards
    sendmail(THREAD_COUNT)

    assert THREAD_COUNT in sent
    assert len(received_messages) == len(sent)


def test_send_sync_with_shared_tls_context(
    hostname: str,
    smtpd_starttls_controller: SMTPDController,
    client_tls_context: ssl.SSLContext,
    recipient_str: str,
    message_str: str,
    received_messages: list[email.message.EmailMessage],
) -> None:
    def send_messages(index: int) -> None:
        for count in range(SENDS_PER_THREAD):
            send_sync(
                message_str,
                sender=f"sender-{index}-{count}@example.com",
                recipients=[recipient_str],
                hostname=hostname,
                port=smtpd_starttls_controller.port,
                timeout=5.0,
                start_tls=True,
                tls_context=client_tls_context,
            )

    run_in_threads(send_messages)

    assert received_senders(received_messages) == expected_senders()


async def test_connect_while_connected_on_another_loop_raises(
    smtp_client: SMTP,
) -> None:
    async with smtp_client:
        hostname = smtp_client.hostname

        with pytest.raises(SMTPException, match="another event loop"):
            await asyncio.to_thread(
                asyncio.run, smtp_client.connect(hostname="other.example.com")
            )

        assert smtp_client.hostname == hostname
        response = await smtp_client.noop()
        assert response.code == SMTPStatus.completed


@pytest.mark.filterwarnings("ignore:SMTP.sendmail_sync is deprecated")
async def test_send_sync_while_connected_on_another_loop_raises(
    smtp_client: SMTP, sender_str: str, recipient_str: str, message_str: str
) -> None:
    async with smtp_client:
        with pytest.raises(SMTPException, match="another event loop"):
            await asyncio.to_thread(
                smtp_client.sendmail_sync, sender_str, [recipient_str], message_str
            )

        response = await smtp_client.noop()
        assert response.code == SMTPStatus.completed

    # Once disconnected, the client can move to another loop
    errors, _ = await asyncio.to_thread(
        smtp_client.sendmail_sync, sender_str, [recipient_str], message_str
    )
    assert not errors


async def test_connect_raises_if_another_loop_claims_client_first(
    smtp_client: SMTP, monkeypatch: pytest.MonkeyPatch
) -> None:
    claim_loop = smtp_client._claim_loop

    async def claim() -> None:
        claim_loop()

    def claim_loop_then_lose_it() -> asyncio.Lock:
        connect_lock = claim_loop()
        thread = threading.Thread(target=asyncio.run, args=(claim(),))
        thread.start()
        thread.join(timeout=JOIN_TIMEOUT)
        return connect_lock

    with monkeypatch.context() as patch:
        patch.setattr(smtp_client, "_claim_loop", claim_loop_then_lose_it)
        with pytest.raises(SMTPException, match="another event loop"):
            await smtp_client.connect()

    async with smtp_client:
        assert smtp_client.is_connected


async def test_close_ignored_when_connected_on_another_loop(
    smtp_client: SMTP,
) -> None:
    connected = threading.Event()
    closed = threading.Event()

    async def connect_and_wait() -> SMTPStatus | int:
        async with smtp_client:
            connected.set()
            await asyncio.to_thread(closed.wait, JOIN_TIMEOUT)
            response = await smtp_client.noop()
            return response.code

    async with smtp_client:
        await smtp_client.quit()
        other_loop = asyncio.create_task(
            asyncio.to_thread(lambda: asyncio.run(connect_and_wait()))
        )
        assert await asyncio.to_thread(connected.wait, JOIN_TIMEOUT)
        smtp_client.close()
        assert smtp_client.is_connected
        closed.set()

        assert await other_loop == SMTPStatus.completed


def test_client_moves_to_new_loop_after_contention(
    smtp_client_threaded: SMTP,
) -> None:
    async def contend() -> None:
        first = asyncio.create_task(smtp_client_threaded.connect())
        second = asyncio.create_task(smtp_client_threaded.connect())
        await first
        assert not second.done()
        await smtp_client_threaded.quit()
        await second
        await smtp_client_threaded.quit()

    asyncio.run(contend())
    asyncio.run(contend())


async def test_close_ignored_from_sync_thread_while_connected(
    smtp_client: SMTP,
) -> None:
    async with smtp_client:
        await asyncio.to_thread(smtp_client.close)

        assert smtp_client.is_connected
        response = await smtp_client.noop()
        assert response.code == SMTPStatus.completed


def test_close_without_running_event_loop(smtp_client_threaded: SMTP) -> None:
    smtp_client_threaded.close()

    assert not smtp_client_threaded.is_connected


def test_close_after_event_loop_stopped(smtp_client_threaded: SMTP) -> None:
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(smtp_client_threaded.connect())
        smtp_client_threaded.close()
        assert not smtp_client_threaded.is_connected
    finally:
        loop.close()
