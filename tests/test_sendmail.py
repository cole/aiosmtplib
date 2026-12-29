"""
SMTP.sendmail and SMTP.send_message method testing.
"""

import copy
import email.generator
import email.header
import email.message
import email.policy
from typing import Any

import pytest

from aiosmtplib import (
    SMTP,
    SMTPDataError,
    SMTPNotSupported,
    SMTPRecipientRefused,
    SMTPRecipientsRefused,
    SMTPResponseException,
    SMTPStatus,
)
from aiosmtplib.email import extract_addresses

from .smtpd import ehlo_reply, reply


async def test_sendmail_simple_success(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
) -> None:
    async with smtp_client:
        errors, response = await smtp_client.sendmail(
            sender_str, [recipient_str], message_str
        )

        assert not errors
        assert isinstance(errors, dict)
        assert response != ""


async def test_sendmail_binary_content(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
) -> None:
    async with smtp_client:
        errors, response = await smtp_client.sendmail(
            sender_str, [recipient_str], bytes(message_str, "ascii")
        )

        assert not errors
        assert isinstance(errors, dict)
        assert response != ""


async def test_sendmail_with_recipients_string(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
) -> None:
    async with smtp_client:
        errors, response = await smtp_client.sendmail(
            sender_str, recipient_str, message_str
        )

        assert not errors
        assert response != ""


async def test_sendmail_with_mail_option(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
) -> None:
    async with smtp_client:
        errors, response = await smtp_client.sendmail(
            sender_str, [recipient_str], message_str, mail_options=["BODY=8BITMIME"]
        )

        assert not errors
        assert response != ""


@pytest.mark.smtpd_mocks(smtp_EHLO=ehlo_reply("250 done"))
async def test_sendmail_without_size_option(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
) -> None:
    async with smtp_client:
        errors, response = await smtp_client.sendmail(
            sender_str, [recipient_str], message_str
        )

        assert not errors
        assert response != ""


async def test_sendmail_with_invalid_mail_option(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
) -> None:
    async with smtp_client:
        with pytest.raises(SMTPResponseException) as excinfo:
            await smtp_client.sendmail(
                sender_str,
                [recipient_str],
                message_str,
                mail_options=["BADDATA=0x00000000"],
            )

        assert excinfo.value.code == SMTPStatus.syntax_error


async def test_sendmail_with_rcpt_option(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
) -> None:
    async with smtp_client:
        with pytest.raises(SMTPRecipientsRefused) as excinfo:
            await smtp_client.sendmail(
                sender_str,
                [recipient_str],
                message_str,
                rcpt_options=["NOTIFY=FAILURE,DELAY"],
            )

        recipient_exc = excinfo.value.recipients[0]
        assert recipient_exc.code == SMTPStatus.syntax_error
        assert (
            recipient_exc.message
            == "RCPT TO parameters not recognized or not implemented"
        )


async def test_sendmail_simple_failure(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPRecipientsRefused):
            #  @@ is an invalid recipient.
            await smtp_client.sendmail("test@example.com", ["@@"], "blah")


async def test_sendmail_smtputf8_not_supported(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPNotSupported, match="SMTPUTF8 is not supported"):
            await smtp_client.sendmail(
                "test@example.com",
                ["børk@example.com"],
                "blah",
                mail_options=["SMTPUTF8"],
            )


async def test_sendmail_non_ascii_recipient_without_smtputf8(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    async with smtp_client:
        with pytest.raises(UnicodeEncodeError):
            await smtp_client.sendmail("test@example.com", ["børk@example.com"], "blah")

        # No envelope was started, so a subsequent send still works
        assert not any(command == "MAIL" for command, _ in received_commands)
        await smtp_client.sendmail("test@example.com", ["ok@example.com"], "blah")


@pytest.mark.smtpd_mocks(smtp_EHLO=ehlo_reply("250 HELP"))
async def test_sendmail_non_ascii_message_str(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    async with smtp_client:
        with pytest.raises(UnicodeEncodeError):
            await smtp_client.sendmail(
                "test@example.com", ["test@example.com"], "Héllo World"
            )

        assert "MAIL" not in [command[0] for command in received_commands]


async def test_sendmail_no_recipients(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    async with smtp_client:
        with pytest.raises(ValueError, match="No recipients"):
            await smtp_client.sendmail("test@example.com", [], "blah")

        assert not any(command == "MAIL" for command, _ in received_commands)
        await smtp_client.sendmail("test@example.com", ["ok@example.com"], "blah")


@pytest.mark.smtpd_mocks(smtp_DATA=reply("501 error", then="close"))
async def test_sendmail_error_silent_rset_handles_disconnect(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
) -> None:
    async with smtp_client:
        with pytest.raises(SMTPResponseException):
            await smtp_client.sendmail(sender_str, [recipient_str], message_str)


@pytest.mark.smtpd_mocks(smtp_MAIL=reply("450 error"))
async def test_rset_after_sendmail_error_response_to_mail(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    """
    If an error response is given to the MAIL command in the sendmail method,
    test that we reset the server session.
    """
    async with smtp_client:
        response = await smtp_client.ehlo()
        assert response.code == SMTPStatus.completed

        with pytest.raises(SMTPResponseException) as excinfo:
            await smtp_client.sendmail(
                "test@example.com", ["test@example.com"], "Hello World"
            )

        assert excinfo.value.code == SMTPStatus.mailbox_unavailable
        assert received_commands[-1][0] == "RSET"


@pytest.mark.smtpd_mocks(smtp_RCPT=reply("450 error"))
async def test_rset_after_sendmail_error_response_to_rcpt(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    """
    If an error response is given to the RCPT command in the sendmail method,
    test that we reset the server session.
    """
    async with smtp_client:
        response = await smtp_client.ehlo()
        assert response.code == SMTPStatus.completed

        with pytest.raises(SMTPRecipientsRefused) as excinfo:
            await smtp_client.sendmail(
                "test@example.com", ["test@example.com"], "Hello World"
            )

        assert excinfo.value.recipients[0].code == SMTPStatus.mailbox_unavailable
        assert received_commands[-1][0] == "RSET"


@pytest.mark.smtpd_mocks(smtp_DATA=reply("503 error"))
async def test_rset_after_sendmail_error_response_to_data(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    """
    If an error response is given to the DATA command in the sendmail method,
    test that we reset the server session.
    """
    async with smtp_client:
        response = await smtp_client.ehlo()
        assert response.code == SMTPStatus.completed

        with pytest.raises(SMTPResponseException) as excinfo:
            await smtp_client.sendmail(sender_str, [recipient_str], message_str)

        assert excinfo.value.code == SMTPStatus.bad_command_sequence
        assert received_commands[-1][0] == "RSET"


@pytest.mark.smtpd_mocks(
    smtp_RCPT=reply("450 error"), smtp_RSET=reply("250 all done", delay=1.0)
)
async def test_sendmail_error_silent_rset_handles_timeout(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPRecipientsRefused):
            await smtp_client.sendmail(
                "test@example.com", ["test@example.com"], "Hello World", timeout=0.2
            )


@pytest.mark.smtpd_mocks(smtp_RCPT=reply("421 retry in 5 minutes", then="close"))
async def test_sendmail_rcpt_unavailable_raises_response(smtp_client: SMTP) -> None:
    """
    A 421 closes the connection, so the remaining recipients can't be tried.
    """
    async with smtp_client:
        with pytest.raises(SMTPRecipientRefused) as excinfo:
            await smtp_client.sendmail(
                "test@example.com", ["a@example.com", "b@example.com"], "Hello World"
            )

        assert excinfo.value.code == SMTPStatus.domain_unavailable
        assert excinfo.value.recipient == "a@example.com"


async def test_send_message(smtp_client: SMTP, message: email.message.Message) -> None:
    async with smtp_client:
        errors, response = await smtp_client.send_message(message)

    assert not errors
    assert isinstance(errors, dict)
    assert response != ""


async def test_send_message_with_sender_and_recipient_args(
    smtp_client: SMTP,
    message: email.message.EmailMessage,
    received_messages: list[email.message.EmailMessage],
) -> None:
    sender = "sender2@example.com"
    recipients = ["recipient1@example.com", "recipient2@example.com"]
    async with smtp_client:
        errors, response = await smtp_client.send_message(
            message, sender=sender, recipients=recipients
        )

    assert not errors
    assert isinstance(errors, dict)
    assert response != ""

    assert len(received_messages) == 1
    assert received_messages[0]["X-MailFrom"] == sender
    assert received_messages[0]["X-RcptTo"] == ", ".join(recipients)


async def test_send_message_with_cc_recipients(
    smtp_client: SMTP,
    recipient_str: str,
    message: email.message.EmailMessage,
    received_messages: list[email.message.EmailMessage],
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    cc_recipients = ["recipient1@example.com", "recipient2@example.com"]
    message["Cc"] = ", ".join(cc_recipients)

    async with smtp_client:
        errors, _ = await smtp_client.send_message(message)

    assert not errors

    assert len(received_messages) == 1
    assert (
        received_messages[0]["X-RcptTo"]
        == f"{recipient_str}, {', '.join(cc_recipients)}"
    )

    assert received_commands[2][0] == "RCPT"
    assert received_commands[2][1][0] == recipient_str
    assert received_commands[3][0] == "RCPT"
    assert received_commands[3][1][0] == cc_recipients[0]
    assert received_commands[4][0] == "RCPT"
    assert received_commands[4][1][0] == cc_recipients[1]


async def test_send_message_with_bcc_recipients(
    smtp_client: SMTP,
    recipient_str: str,
    message: email.message.EmailMessage,
    received_messages: list[email.message.EmailMessage],
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    bcc_recipients = ["recipient1@example.com", "recipient2@example.com"]
    message["Bcc"] = ", ".join(bcc_recipients)

    async with smtp_client:
        errors, _ = await smtp_client.send_message(message)

    assert not errors

    assert len(received_messages) == 1

    assert received_commands[2][0] == "RCPT"
    assert received_commands[2][1][0] == recipient_str
    assert received_commands[3][0] == "RCPT"
    assert received_commands[3][1][0] == bcc_recipients[0]
    assert received_commands[4][0] == "RCPT"
    assert received_commands[4][1][0] == bcc_recipients[1]


async def test_send_message_with_cc_and_bcc_recipients(
    smtp_client: SMTP,
    recipient_str: str,
    message: email.message.EmailMessage,
    received_messages: list[email.message.EmailMessage],
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    cc_recipient = "recipient2@example.com"
    message["Cc"] = cc_recipient
    bcc_recipient = "recipient3@example.com"
    message["Bcc"] = bcc_recipient

    async with smtp_client:
        errors, _ = await smtp_client.send_message(message)

    assert not errors

    assert len(received_messages) == 1
    assert received_messages[0]["To"] == recipient_str
    assert received_messages[0]["Cc"] == cc_recipient
    # BCC shouldn't be passed through
    assert received_messages[0]["Bcc"] is None

    assert received_commands[2][0] == "RCPT"
    assert received_commands[2][1][0] == recipient_str
    assert received_commands[3][0] == "RCPT"
    assert received_commands[3][1][0] == cc_recipient
    assert received_commands[4][0] == "RCPT"
    assert received_commands[4][1][0] == bcc_recipient


async def test_send_message_recipient_str(
    smtp_client: SMTP,
    message: email.message.EmailMessage,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    recipient_str = "1234@example.org"
    async with smtp_client:
        errors, response = await smtp_client.send_message(
            message, recipients=recipient_str
        )

    assert not errors
    assert isinstance(errors, dict)
    assert response != ""
    assert received_commands[2][1][0] == recipient_str


async def test_send_message_mail_options(
    smtp_client: SMTP,
    message: email.message.EmailMessage,
) -> None:
    async with smtp_client:
        errors, response = await smtp_client.send_message(
            message, mail_options=["BODY=8BITMIME"]
        )

    assert not errors
    assert isinstance(errors, dict)
    assert response != ""


async def test_send_multiple_messages_in_sequence(
    smtp_client: SMTP, message: email.message.EmailMessage
) -> None:
    message1 = copy.copy(message)

    message2 = copy.copy(message)
    del message2["To"]
    message2["To"] = "recipient2@example.com"

    async with smtp_client:
        errors1, response1 = await smtp_client.send_message(message1)

        assert not errors1
        assert isinstance(errors1, dict)
        assert response1 != ""

        errors2, response2 = await smtp_client.send_message(message2)

        assert not errors2
        assert isinstance(errors2, dict)
        assert response2 != ""


async def test_send_message_without_recipients(
    smtp_client: SMTP, message: email.message.EmailMessage
) -> None:
    del message["To"]

    async with smtp_client:
        with pytest.raises(ValueError):
            await smtp_client.send_message(message)


async def test_send_message_without_sender(
    smtp_client: SMTP, message: email.message.EmailMessage
) -> None:
    del message["From"]

    async with smtp_client:
        with pytest.raises(ValueError):
            await smtp_client.send_message(message)


@pytest.mark.smtpd_options(smtputf8=True)
async def test_send_message_smtputf8_from_bytes(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    message = email.message_from_bytes(
        "From: alice@example.com\r\nTo: José <josé@example.com>\r\n\r\nHi\r\n".encode(),
        policy=email.policy.SMTPUTF8,
    )

    async with smtp_client:
        errors, _ = await smtp_client.send_message(message)

    assert not errors
    assert "SMTPUTF8" in received_commands[1][1][1]
    assert received_commands[2][1][0] == "josé@example.com"


@pytest.mark.smtpd_options(smtputf8=True)
async def test_send_message_from_bytes_invalid_utf8_reply_to(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    message = email.message_from_bytes(
        b"From: alice@example.com\r\nTo: bob@example.com\r\n"
        b"Reply-To: jos\xe9@example.com\r\n\r\nHi\r\n",
        policy=email.policy.SMTPUTF8,
    )

    async with smtp_client:
        errors, _ = await smtp_client.send_message(message)

    assert not errors
    assert received_commands[2][1][0] == "bob@example.com"


@pytest.mark.parametrize(
    "message", ["email_message", "compat32_message", "mime_message"], indirect=True
)
@pytest.mark.smtpd_options(smtputf8=True)
async def test_send_message_smtputf8_sender(
    smtp_client: SMTP,
    message: email.message.EmailMessage | email.message.Message,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    received_messages: list[email.message.EmailMessage],
) -> None:
    del message["From"]
    message["From"] = "séndër@exåmple.com"

    async with smtp_client:
        errors, response = await smtp_client.send_message(message)

    assert not errors
    assert response != ""

    assert received_commands[1][0] == "MAIL"
    assert received_commands[1][1][0] == message["From"]
    # Size varies depending on the message type
    assert received_commands[1][1][1][0].startswith("SIZE=")
    assert received_commands[1][1][1][1:] == ["SMTPUTF8", "BODY=8BITMIME"]

    assert len(received_messages) == 1
    assert received_messages[0]["X-MailFrom"] == message["From"]


@pytest.mark.smtpd_options(smtputf8=True)
@pytest.mark.parametrize(
    "mail_options",
    (None, ["SMTPUTF8"]),
    ids=("no_mail_options", "smtputf8_option"),
)
async def test_send_mime_message_smtputf8_recipient(
    smtp_client: SMTP,
    mime_message: email.message.EmailMessage,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    received_messages: list[email.message.EmailMessage],
    mail_options: list[str] | None,
) -> None:
    mime_message["To"] = "reçipïént@exåmple.com"

    async with smtp_client:
        errors, response = await smtp_client.send_message(
            mime_message, mail_options=mail_options
        )

    assert not errors
    assert response != ""

    assert received_commands[2][0] == "RCPT"
    assert received_commands[2][1][0] == mime_message["To"]

    assert len(received_messages) == 1
    assert received_messages[0]["X-RcptTo"] == ", ".join(mime_message.get_all("To"))


@pytest.mark.smtpd_options(smtputf8=True)
async def test_send_compat32_message_smtputf8_recipient(
    smtp_client: SMTP,
    compat32_message: email.message.Message,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    received_messages: list[email.message.EmailMessage],
) -> None:
    recipient_bytes = bytes("reçipïént@exåmple.com", "utf-8")
    compat32_message["To"] = email.header.Header(recipient_bytes, "utf-8")

    async with smtp_client:
        errors, response = await smtp_client.send_message(compat32_message)

    assert not errors
    assert response != ""

    assert received_commands[2][0] == "RCPT"
    assert received_commands[2][1][0] == compat32_message["To"]

    assert len(received_messages) == 1
    assert (
        received_messages[0]["X-RcptTo"]
        == "recipient@example.com, reçipïént@exåmple.com"
    )


@pytest.mark.smtpd_options(smtputf8=False)
async def test_send_message_smtputf8_not_supported(
    smtp_client: SMTP, message: email.message.EmailMessage
) -> None:
    del message["To"]
    message["To"] = "reçipïént2@exåmple.com"

    async with smtp_client:
        with pytest.raises(SMTPNotSupported):
            await smtp_client.send_message(message)


@pytest.mark.smtpd_options(smtputf8=True)
async def test_send_message_smtputf8_reply_to(
    smtp_client: SMTP,
    message: email.message.EmailMessage,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    received_messages: list[email.message.EmailMessage],
) -> None:
    message["Reply-To"] = "séndër@exåmple.com"

    async with smtp_client:
        errors, _ = await smtp_client.send_message(message)

    assert not errors
    assert "SMTPUTF8" in received_commands[1][1][1]
    assert extract_addresses(received_messages[0]["Reply-To"]) == ["séndër@exåmple.com"]


@pytest.mark.smtpd_options(smtputf8=False)
async def test_send_message_smtputf8_reply_to_not_supported(
    smtp_client: SMTP, message: email.message.EmailMessage
) -> None:
    message["Reply-To"] = "séndër@exåmple.com"

    async with smtp_client:
        with pytest.raises(SMTPNotSupported):
            await smtp_client.send_message(message)


@pytest.mark.smtpd_options(smtputf8=False)
async def test_send_message_non_ascii_display_names_without_smtputf8(
    smtp_client: SMTP,
    message: email.message.EmailMessage,
    received_messages: list[email.message.EmailMessage],
) -> None:
    async with smtp_client:
        errors, _ = await smtp_client.send_message(
            message,
            sender="Jöhn Doe <john@example.com>",
            recipients=["Jäne Doe <jane@example.com>"],
        )

    assert not errors
    assert len(received_messages) == 1
    assert received_messages[0]["X-MailFrom"] == "john@example.com"
    assert received_messages[0]["X-RcptTo"] == "jane@example.com"


@pytest.mark.smtpd_options(smtputf8=False)
async def test_send_compat32_message_utf8_text_without_smtputf8(
    smtp_client: SMTP,
    compat32_message: email.message.Message,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    received_messages: list[email.message.EmailMessage],
) -> None:
    compat32_message["To"] = email.header.Header(
        "reçipïént <recipient2@example.com>", "utf-8"
    )

    async with smtp_client:
        errors, response = await smtp_client.send_message(compat32_message)

    assert not errors
    assert response != ""

    assert received_commands[2][0] == "RCPT"
    assert received_commands[2][1][0] == compat32_message["To"].encode()

    assert len(received_messages) == 1
    assert (
        received_messages[0]["X-RcptTo"]
        == "recipient@example.com, recipient2@example.com"
    )
    # Name should be encoded
    assert received_messages[0].get_all("To") == [
        "recipient@example.com",
        "=?utf-8?b?cmXDp2lww6/DqW50IDxyZWNpcGllbnQyQGV4YW1wbGUuY29tPg==?=",
    ]


@pytest.mark.smtpd_options(smtputf8=False)
async def test_send_mime_message_utf8_text_without_smtputf8(
    smtp_client: SMTP,
    mime_message: email.message.EmailMessage,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    received_messages: list[email.message.EmailMessage],
) -> None:
    mime_message["To"] = "reçipïént <recipient2@example.com>"

    async with smtp_client:
        errors, response = await smtp_client.send_message(mime_message)

    assert not errors
    assert response != ""

    assert received_commands[2][0] == "RCPT"
    assert received_commands[2][1][0] == mime_message["To"]

    assert len(received_messages) == 1
    assert (
        received_messages[0]["X-RcptTo"]
        == "recipient@example.com, recipient2@example.com"
    )
    # Name should be encoded
    assert received_messages[0].get_all("To") == [
        "recipient@example.com",
        "=?utf-8?b?cmXDp2lww6/DqW50IDxyZWNpcGllbnQyQGV4YW1wbGUuY29tPg==?=",
    ]


@pytest.mark.parametrize(
    "message", ["email_message", "compat32_message", "mime_message"], indirect=True
)
@pytest.mark.smtpd_options(**{"smtputf8": False, "7bit": True})
async def test_send_message_7bit(
    smtp_client: SMTP,
    message: email.message.EmailMessage | email.message.Message,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    async with smtp_client:
        errors, response = await smtp_client.send_message(message)

    assert not errors
    assert response != ""

    assert "BODY=8BITMIME" not in received_commands[1][1][1]


@pytest.mark.parametrize("body_option", ["BODY=7BIT", "body=7bit"])
async def test_send_message_explicit_body_7bit(
    smtp_client: SMTP,
    message: email.message.EmailMessage,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    received_messages: list[email.message.EmailMessage],
    body_option: str,
) -> None:
    message.set_content("Héllo wörld")

    async with smtp_client:
        errors, response = await smtp_client.send_message(
            message, mail_options=[body_option]
        )

    assert not errors
    assert response != ""
    assert received_commands[1][0] == "MAIL"
    assert received_commands[1][1][1][1:] == ["BODY=7BIT"]
    assert received_messages[0]["Content-Transfer-Encoding"] != "8bit"
    assert received_messages[0].as_bytes().isascii()
    payload = received_messages[0].get_payload(decode=True)
    assert isinstance(payload, bytes)
    assert payload.decode("utf-8").strip() == "Héllo wörld"


async def test_send_message_explicit_body_option_not_duplicated(
    smtp_client: SMTP,
    message: email.message.EmailMessage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[list[str]] = []

    async def fake_sendmail(
        sender: str,
        recipients: Any,
        flat_message: bytes,
        /,
        *,
        mail_options: Any = None,
        rcpt_options: Any = None,
        timeout: Any = None,
    ) -> tuple[dict[str, Any], str]:
        captured.append(list(mail_options or []))
        return {}, "OK"

    monkeypatch.setattr(smtp_client, "sendmail", fake_sendmail)

    async with smtp_client:
        await smtp_client.send_message(message, mail_options=["BODY=BINARYMIME"])

    assert captured == [["BODY=BINARYMIME"]]


async def test_sendmail_empty_sender(
    smtp_client: SMTP, recipient_str: str, message_str: str
) -> None:
    async with smtp_client:
        errors, response = await smtp_client.sendmail("", [recipient_str], message_str)

        assert not errors
        assert isinstance(errors, dict)
        assert response != ""


async def test_sendmail_size_option_counts_transmitted_octets_bytes(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    # Bare LF line endings are converted to CRLF on the wire, the body has
    # multibyte UTF-8, and there is no trailing newline (one gets added).
    message = b"From: a@example.com\nTo: b@example.com\n\nH\xc3\xa9llo\n.dot"
    expected_size = len(
        b"From: a@example.com\r\nTo: b@example.com\r\n\r\nH\xc3\xa9llo\r\n.dot\r\n"
    )

    async with smtp_client:
        await smtp_client.sendmail(sender_str, [recipient_str], message)

    assert received_commands[1][0] == "MAIL"
    assert received_commands[1][1][1][0] == f"SIZE={expected_size}"


async def test_sendmail_size_option_counts_transmitted_octets_str(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    message = "From: a@example.com\nTo: b@example.com\n\nHello\n"
    expected_size = len(b"From: a@example.com\r\nTo: b@example.com\r\n\r\nHello\r\n")

    async with smtp_client:
        await smtp_client.sendmail(sender_str, [recipient_str], message)

    assert received_commands[1][0] == "MAIL"
    assert received_commands[1][1][1][0] == f"SIZE={expected_size}"


async def test_sendmail_size_option_not_duplicated(
    smtp_client: SMTP,
    sender_str: str,
    recipient_str: str,
    message_str: str,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    async with smtp_client:
        await smtp_client.sendmail(
            sender_str, [recipient_str], message_str, mail_options=["SIZE=42"]
        )

    assert received_commands[1][0] == "MAIL"
    assert received_commands[1][1][1] == ["SIZE=42"]


@pytest.mark.smtpd_mocks(smtp_DATA=reply("421 retry in 5 minutes"))
async def test_sendmail_data_unavailable_closes_connection(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    async with smtp_client:
        with pytest.raises(SMTPDataError) as excinfo:
            await smtp_client.sendmail(
                "test@example.com", ["test@example.com"], "Hello World"
            )

        assert excinfo.value.code == SMTPStatus.domain_unavailable
        assert not smtp_client.is_connected
        assert not any(command == "RSET" for command, _ in received_commands)


async def test_sendmail_message_unavailable_closes_connection(
    smtp_client: SMTP,
    smtpd_handler: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def handle_data(*args: Any) -> str:
        return "421 retry in 5 minutes"

    monkeypatch.setattr(smtpd_handler, "handle_DATA", handle_data)

    async with smtp_client:
        with pytest.raises(SMTPDataError) as excinfo:
            await smtp_client.sendmail(
                "test@example.com", ["test@example.com"], "Hello World"
            )

        assert excinfo.value.code == SMTPStatus.domain_unavailable
        assert not smtp_client.is_connected
