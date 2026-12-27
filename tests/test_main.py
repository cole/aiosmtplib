import asyncio
import email.message
import os
import sys

import pytest

from .smtpd import TestSMTPD as SMTPD
from .smtpd import mock_response_mailbox_unavailable


async def test_command_line_send(hostname: str, smtpd_server_port: int) -> None:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        b"-m",
        b"aiosmtplib",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )

    inputs = (
        bytes(hostname, "ascii"),
        bytes(str(smtpd_server_port), "ascii"),
        b"sender@example.com",
        b"recipient@example.com",
        b"Subject: Hello World\n\nHi there.",
    )
    messages = (
        b"SMTP server hostname [localhost]:",
        b"SMTP server port [25]:",
        b"From:",
        b"To:",
        b"Enter message, end with ^D:",
    )

    output, errors = await proc.communicate(input=b"\n".join(inputs))

    assert errors is None
    for message in messages:
        assert message in output

    assert proc.returncode == 0


async def run_command_line(*inputs: str) -> tuple[int | None, str]:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "aiosmtplib",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    output, _ = await proc.communicate(input="\n".join(inputs).encode("utf-8"))

    return proc.returncode, output.decode("utf-8")


async def test_command_line_send_non_ascii(
    hostname: str,
    smtpd_server_port: int,
    received_messages: list[email.message.EmailMessage],
) -> None:
    returncode, _ = await run_command_line(
        hostname,
        str(smtpd_server_port),
        "sender@example.com",
        "recipient@example.com",
        "Subject: Hello World\n\nHéllo",
    )

    assert returncode == 0
    payload = received_messages[0].get_payload(decode=True)
    assert isinstance(payload, bytes)
    assert payload.decode("utf-8").strip() == "Héllo"


async def test_command_line_send_prints_refused_recipients(
    hostname: str, smtpd_server_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    accept_recipient = SMTPD.smtp_RCPT

    async def refuse_bad_recipient(smtpd: SMTPD, arg: str) -> None:
        if "bad@" in arg:
            await mock_response_mailbox_unavailable(smtpd)
        else:
            await accept_recipient(smtpd, arg)

    monkeypatch.setattr(SMTPD, "smtp_RCPT", refuse_bad_recipient)

    returncode, output = await run_command_line(
        hostname,
        str(smtpd_server_port),
        "sender@example.com",
        "good@example.com, bad@example.com",
        "Subject: Hello World\n\nHi there.",
    )

    assert returncode == 0
    assert "Recipient refused: bad@example.com (450 error)" in output
    assert "good@example.com (" not in output
