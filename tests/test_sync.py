"""
Sync method tests.
"""

import asyncio
import email.message
import inspect

import pytest

from aiosmtplib import SMTP, send, send_sync


def test_send_sync(
    hostname: str,
    smtpd_server_threaded_port: int,
    message: email.message.EmailMessage,
    received_messages: list[email.message.EmailMessage],
) -> None:
    errors, response = send_sync(
        message, hostname=hostname, port=smtpd_server_threaded_port, start_tls=False
    )

    assert not errors
    assert response != ""
    assert len(received_messages) == 1


def test_send_sync_signature_matches_send() -> None:
    signature = inspect.signature(send_sync)
    parameters = [
        param for name, param in signature.parameters.items() if name != "loop_factory"
    ]

    assert signature.replace(parameters=parameters) == inspect.signature(send)


def test_send_sync_loop_factory(
    hostname: str,
    smtpd_server_threaded_port: int,
    message: email.message.EmailMessage,
    received_messages: list[email.message.EmailMessage],
) -> None:
    loops: list[asyncio.AbstractEventLoop] = []

    def loop_factory() -> asyncio.AbstractEventLoop:
        loops.append(asyncio.new_event_loop())
        return loops[-1]

    send_sync(
        message,
        hostname=hostname,
        port=smtpd_server_threaded_port,
        start_tls=False,
        loop_factory=loop_factory,
    )

    assert len(received_messages) == 1
    assert len(loops) == 1
    assert loops[0].is_closed()


def test_sendmail_sync(
    smtp_client_threaded: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
) -> None:
    with pytest.warns(DeprecationWarning, match="send_sync") as warnings:
        errors, response = smtp_client_threaded.sendmail_sync(
            sender_str, [recipient_str], message_str
        )

    assert warnings[0].filename == __file__
    assert not errors
    assert isinstance(errors, dict)
    assert response != ""


def test_send_message_sync(
    smtp_client_threaded: SMTP,
    message: email.message.EmailMessage,
) -> None:
    with pytest.warns(DeprecationWarning, match="send_sync") as warnings:
        errors, response = smtp_client_threaded.send_message_sync(message)

    assert warnings[0].filename == __file__
    assert not errors
    assert isinstance(errors, dict)
    assert response != ""
