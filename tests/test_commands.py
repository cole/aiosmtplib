"""
Lower level SMTP command tests.
"""

import contextlib
import email.errors
import email.message
from typing import Any

import pytest

from aiosmtplib import (
    SMTP,
    SMTPDataError,
    SMTPHeloError,
    SMTPNotSupported,
    SMTPResponse,
    SMTPResponseException,
    SMTPServerDisconnected,
    SMTPStatus,
)

from .smtpd import (
    RecordingHandler,
    mock_response_bad_command_sequence,
    mock_response_bad_data,
    mock_response_done,
    mock_response_ehlo_full,
    mock_response_expn,
    mock_response_gibberish,
    mock_response_syntax_error,
    mock_response_syntax_error_and_cleanup,
    mock_response_unavailable,
    mock_response_unrecognized_command,
)


async def test_helo_ok(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.helo()

        assert response.code == SMTPStatus.completed


async def test_helo_with_hostname(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.helo(hostname="example.com")

        assert response.code == SMTPStatus.completed


async def test_helo_with_hostname_unset_after_connect(smtp_client: SMTP) -> None:
    async with smtp_client:
        smtp_client.local_hostname = None
        response = await smtp_client.helo()

        assert response.code == SMTPStatus.completed


@pytest.mark.parametrize(
    "helo_hostname",
    ["me.example.com XCLIENT ADDR=1.2.3.4", "me.example.com\r\nQUIT", ""],
    ids=["space", "crlf", "empty"],
)
async def test_helo_with_hostname_injection_raises_error(
    smtp_client: SMTP, helo_hostname: str
) -> None:
    async with smtp_client:
        with pytest.raises(ValueError):
            await smtp_client.helo(hostname=helo_hostname)


async def test_helo_with_hostname_strips_whitespace(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.helo(hostname=" example.com ")

        assert response.code == SMTPStatus.completed


@pytest.mark.smtpd_mocks(smtp_HELO=mock_response_unrecognized_command)
async def test_helo_error(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPHeloError) as exception_info:
            await smtp_client.helo()
        assert exception_info.value.code == SMTPStatus.unrecognized_command


async def test_ehlo_ok(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.ehlo()

        assert response.code == SMTPStatus.completed


async def test_ehlo_with_hostname(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.ehlo(hostname="example.com")

        assert response.code == SMTPStatus.completed


async def test_ehlo_with_hostname_unset_after_connect(smtp_client: SMTP) -> None:
    async with smtp_client:
        smtp_client.local_hostname = None
        response = await smtp_client.ehlo()

        assert response.code == SMTPStatus.completed


@pytest.mark.parametrize(
    "helo_hostname",
    ["me.example.com XCLIENT ADDR=1.2.3.4", "me.example.com\r\nQUIT", ""],
    ids=["space", "crlf", "empty"],
)
async def test_ehlo_with_hostname_injection_raises_error(
    smtp_client: SMTP, helo_hostname: str
) -> None:
    async with smtp_client:
        with pytest.raises(ValueError):
            await smtp_client.ehlo(hostname=helo_hostname)


async def test_ehlo_with_hostname_strips_whitespace(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.ehlo(hostname=" example.com ")

        assert response.code == SMTPStatus.completed


@pytest.mark.smtpd_mocks(smtp_EHLO=mock_response_unrecognized_command)
async def test_ehlo_error(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPHeloError) as exception_info:
            await smtp_client.ehlo()
        assert exception_info.value.code == SMTPStatus.unrecognized_command


@pytest.mark.smtpd_mocks(smtp_EHLO=mock_response_unrecognized_command)
async def test_ehlo_error_does_not_set_supports_esmtp(smtp_client: SMTP) -> None:
    """
    Test that a failed EHLO response does not set supports_esmtp to True.

    The EHLO response should only be parsed for extensions after validating
    that the response code indicates success.
    """
    async with smtp_client:
        assert smtp_client.supports_esmtp is False

        with pytest.raises(SMTPHeloError):
            await smtp_client.ehlo()

        assert smtp_client.supports_esmtp is False
        assert smtp_client.last_ehlo_response is None
        assert smtp_client.esmtp_extensions == {}


@pytest.mark.smtpd_mocks(smtp_EHLO=mock_response_ehlo_full)
async def test_ehlo_parses_esmtp_extensions(smtp_client: SMTP) -> None:
    async with smtp_client:
        await smtp_client.ehlo()

        assert smtp_client.supports_extension("8bitmime")
        assert smtp_client.supports_extension("size")
        assert smtp_client.supports_extension("pipelining")
        assert smtp_client.supports_extension("ENHANCEDSTATUSCODES")
        assert not smtp_client.supports_extension("notreal")


@pytest.mark.smtpd_mocks(smtp_EHLO=mock_response_done)
async def test_ehlo_with_no_extensions(smtp_client: SMTP) -> None:
    async with smtp_client:
        await smtp_client.ehlo()

        assert not smtp_client.supports_extension("size")


async def test_ehlo_or_helo_if_needed_ehlo_success(smtp_client: SMTP) -> None:
    async with smtp_client:
        assert smtp_client.is_ehlo_or_helo_needed is True

        await smtp_client._ehlo_or_helo_if_needed()

        assert smtp_client.is_ehlo_or_helo_needed is False


@pytest.mark.smtpd_mocks(smtp_EHLO=mock_response_unrecognized_command)
async def test_ehlo_or_helo_if_needed_helo_success(smtp_client: SMTP) -> None:
    async with smtp_client:
        assert smtp_client.is_ehlo_or_helo_needed is True

        await smtp_client._ehlo_or_helo_if_needed()

        assert smtp_client.is_ehlo_or_helo_needed is False


@pytest.mark.smtpd_mocks(
    smtp_HELO=mock_response_unrecognized_command,
    smtp_EHLO=mock_response_unrecognized_command,
)
async def test_ehlo_or_helo_if_needed_neither_succeeds(smtp_client: SMTP) -> None:
    async with smtp_client:
        assert smtp_client.is_ehlo_or_helo_needed is True

        with pytest.raises(SMTPHeloError) as exception_info:
            await smtp_client._ehlo_or_helo_if_needed()
        assert exception_info.value.code == SMTPStatus.unrecognized_command


@pytest.mark.smtpd_mocks(smtp_EHLO=mock_response_unavailable)
async def test_ehlo_or_helo_if_needed_disconnect_after_ehlo(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPHeloError):
            await smtp_client._ehlo_or_helo_if_needed()


async def test_rset_ok(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.rset()

        assert response.code == SMTPStatus.completed
        assert response.message == "OK"


@pytest.mark.smtpd_mocks(smtp_RSET=mock_response_bad_command_sequence)
async def test_rset_error(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPResponseException) as exception_info:
            await smtp_client.rset()
        assert exception_info.value.code == SMTPStatus.bad_command_sequence


async def test_noop_ok(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.noop()

        assert response.code == SMTPStatus.completed
        assert response.message == "OK"


@pytest.mark.smtpd_mocks(smtp_NOOP=mock_response_syntax_error)
async def test_noop_error(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPResponseException) as exception_info:
            await smtp_client.noop()
        assert exception_info.value.code == SMTPStatus.syntax_error


async def test_vrfy_ok(smtp_client: SMTP) -> None:
    nice_address = "test@example.com"
    async with smtp_client:
        response = await smtp_client.vrfy(nice_address)

        assert response.code == SMTPStatus.cannot_vrfy


async def test_vrfy_with_blank_address(smtp_client: SMTP) -> None:
    bad_address = ""
    async with smtp_client:
        with pytest.raises(SMTPResponseException):
            await smtp_client.vrfy(bad_address)


@pytest.mark.smtpd_options(smtputf8=True)
async def test_vrfy_smtputf8_supported(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.vrfy("tést@exåmple.com", options=["SMTPUTF8"])

        assert response.code == SMTPStatus.cannot_vrfy


@pytest.mark.smtpd_options(smtputf8=False)
async def test_vrfy_smtputf8_not_supported(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPNotSupported):
            await smtp_client.vrfy("tést@exåmple.com", options=["SMTPUTF8"])


@pytest.mark.smtpd_mocks(smtp_EXPN=mock_response_expn)
async def test_expn_ok(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.expn("listserv-members")
        assert response.code == SMTPStatus.completed


async def test_expn_error(smtp_client: SMTP) -> None:
    """
    Since EXPN isn't implemented by aiosmtpd, it raises an exception by default.
    """
    async with smtp_client:
        with pytest.raises(SMTPResponseException):
            await smtp_client.expn("a-list")


@pytest.mark.smtpd_options(smtputf8=True)
@pytest.mark.smtpd_mocks(smtp_EXPN=mock_response_expn)
async def test_expn_smtputf8_supported(smtp_client: SMTP) -> None:
    utf8_list = "tést-lïst"
    async with smtp_client:
        response = await smtp_client.expn(utf8_list, options=["SMTPUTF8"])

        assert response.code == SMTPStatus.completed


@pytest.mark.smtpd_options(smtputf8=False)
async def test_expn_smtputf8_not_supported(smtp_client: SMTP) -> None:
    utf8_list = "tést-lïst"
    async with smtp_client:
        with pytest.raises(SMTPNotSupported):
            await smtp_client.expn(utf8_list, options=["SMTPUTF8"])


async def test_help_ok(smtp_client: SMTP) -> None:
    async with smtp_client:
        help_message = await smtp_client.help()

        assert "Supported commands" in help_message


@pytest.mark.smtpd_mocks(smtp_HELP=mock_response_syntax_error)
async def test_help_error(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPResponseException) as exception_info:
            await smtp_client.help()
        assert exception_info.value.code == SMTPStatus.syntax_error


@pytest.mark.smtpd_mocks(smtp_QUIT=mock_response_syntax_error_and_cleanup)
async def test_quit_error(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPResponseException) as exception_info:
            await smtp_client.quit()
        assert exception_info.value.code == SMTPStatus.syntax_error


async def test_supported_methods(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.ehlo()

        assert response.code == SMTPStatus.completed
        assert smtp_client.supports_extension("size")
        assert smtp_client.supports_extension("help")
        assert not smtp_client.supports_extension("bogus")


async def test_mail_ok(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.mail("j@example.com")

        assert response.code == SMTPStatus.completed
        assert response.message == "OK"


@pytest.mark.smtpd_mocks(smtp_MAIL=mock_response_bad_command_sequence)
async def test_mail_error(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPResponseException) as exception_info:
            await smtp_client.mail("test@example.com")
        assert exception_info.value.code == SMTPStatus.bad_command_sequence


async def test_mail_options_not_implemented(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPResponseException):
            await smtp_client.mail("j@example.com", options=["OPT=1"])


@pytest.mark.smtpd_options(smtputf8=True)
async def test_mail_smtputf8(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.mail(
            "tést@exåmple.com", options=["SMTPUTF8"], encoding="utf-8"
        )

        assert response.code == SMTPStatus.completed


async def test_mail_default_encoding_utf8_encode_error(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(UnicodeEncodeError):
            await smtp_client.mail("tést@exåmple.com", options=["SMTPUTF8"])


async def test_rcpt_ok(smtp_client: SMTP) -> None:
    async with smtp_client:
        await smtp_client.mail("j@example.com")

        response = await smtp_client.rcpt("test@example.com")

        assert response.code == SMTPStatus.completed
        assert response.message == "OK"


@pytest.mark.smtpd_mocks(smtp_RCPT=mock_response_done)
async def test_rcpt_options_ok(smtp_client: SMTP) -> None:
    async with smtp_client:
        await smtp_client.mail("j@example.com")

        response = await smtp_client.rcpt(
            "test@example.com", options=["NOTIFY=FAILURE,DELAY"]
        )

        assert response.code == SMTPStatus.completed


async def test_rcpt_options_not_implemented(smtp_client: SMTP) -> None:
    # RCPT options are not implemented in aiosmtpd, so any option will return 555
    async with smtp_client:
        await smtp_client.mail("j@example.com")

        with pytest.raises(SMTPResponseException) as err:
            await smtp_client.rcpt("test@example.com", options=["OPT=1"])
        assert err.value.code == SMTPStatus.syntax_error


@pytest.mark.smtpd_mocks(smtp_RCPT=mock_response_syntax_error)
async def test_rcpt_error(smtp_client: SMTP) -> None:
    async with smtp_client:
        await smtp_client.mail("j@example.com")

        with pytest.raises(SMTPResponseException) as exception_info:
            await smtp_client.rcpt("test@example.com")
        assert exception_info.value.code == SMTPStatus.syntax_error


@pytest.mark.smtpd_options(smtputf8=True)
async def test_rcpt_smtputf8(smtp_client: SMTP) -> None:
    async with smtp_client:
        await smtp_client.mail("j@example.com", options=["SMTPUTF8"])
        response = await smtp_client.rcpt("tést@exåmple.com", encoding="utf-8")

        assert response.code == SMTPStatus.completed


async def test_rcpt_default_encoding_utf8_encode_error(smtp_client: SMTP) -> None:
    async with smtp_client:
        await smtp_client.mail("j@example.com")

        with pytest.raises(UnicodeEncodeError):
            await smtp_client.rcpt("tést@exåmple.com", options=["SMTPUTF8"])


async def test_data_ok(smtp_client: SMTP) -> None:
    async with smtp_client:
        await smtp_client.mail("j@example.com")
        await smtp_client.rcpt("test@example.com")
        response = await smtp_client.data("HELLO WORLD")

        assert response.code == SMTPStatus.completed
        assert response.message == "OK"


@pytest.mark.smtpd_mocks(smtp_DATA=mock_response_bad_command_sequence)
async def test_data_error_on_start_input(smtp_client: SMTP) -> None:
    async with smtp_client:
        await smtp_client.mail("admin@example.com")
        await smtp_client.rcpt("test@example.com")
        with pytest.raises(SMTPDataError) as exception_info:
            await smtp_client.data("TEST MESSAGE")
        assert exception_info.value.code == SMTPStatus.bad_command_sequence


async def test_data_complete_error(
    smtp_client: SMTP,
    smtpd_handler: RecordingHandler,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(smtpd_handler, "handle_DATA", mock_response_syntax_error)

    async with smtp_client:
        await smtp_client.mail("admin@example.com")
        await smtp_client.rcpt("test@example.com")
        with pytest.raises(SMTPDataError) as exception_info:
            await smtp_client.data("TEST MESSAGE")
        assert exception_info.value.code == SMTPStatus.syntax_error


async def test_data_error_when_disconnected() -> None:
    client = SMTP()

    with pytest.raises(SMTPServerDisconnected):
        await client.data("HELLO WORLD")


async def test_data_error_when_disconnected_during_ehlo(
    smtp_client: SMTP, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def ehlo_then_disconnect(*args: Any) -> None:
        smtp_client.close()

    async with smtp_client:
        monkeypatch.setattr(
            smtp_client, "_ehlo_or_helo_if_needed", ehlo_then_disconnect
        )

        with pytest.raises(SMTPServerDisconnected):
            await smtp_client.data("HELLO WORLD")


@pytest.mark.smtpd_mocks(smtp_NOOP=mock_response_gibberish)
async def test_gibberish_raises_exception(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPResponseException):
            await smtp_client.noop()


@pytest.mark.smtpd_mocks(smtp_NOOP=mock_response_gibberish)
async def test_gibberish_closes_connection(smtp_client: SMTP) -> None:
    await smtp_client.connect()

    with pytest.raises(SMTPResponseException):
        await smtp_client.noop()

    assert smtp_client.protocol is None
    assert smtp_client.transport is None
    assert not smtp_client.is_connected

    with pytest.raises(SMTPServerDisconnected):
        await smtp_client.noop()


@pytest.mark.smtpd_mocks(smtp_NOOP=mock_response_bad_data)
async def test_badly_encoded_text_response(smtp_client: SMTP) -> None:
    async with smtp_client:
        response = await smtp_client.noop()

    assert response.code == SMTPStatus.completed


@pytest.mark.parametrize("command", ("mail", "rcpt", "vrfy", "expn"))
async def test_address_command_rejects_injection(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    command: str,
) -> None:
    async with smtp_client:
        await smtp_client.ehlo()
        received_commands.clear()

        method = getattr(smtp_client, command)
        with pytest.raises(ValueError):
            await method("test@example.com\r\nRCPT TO:<hijacker@example.com>")

        assert received_commands == []


@pytest.mark.parametrize("command", ("mail", "rcpt", "vrfy", "expn"))
@pytest.mark.parametrize(
    "address",
    (
        "test@example.com> AUTH=<attacker@example.com",
        "test@example.com> NOTIFY=SUCCESS,FAILURE ORCPT=rfc822;<attacker@example.com",
        "test@example.com> SIZE=1",
    ),
    ids=("auth", "dsn", "size"),
)
async def test_address_command_rejects_parameter_injection(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    command: str,
    address: str,
) -> None:
    """
    Addresses that would smuggle ESMTP parameters onto the command line
    (without using control characters) must never be sent.
    """
    async with smtp_client:
        await smtp_client.ehlo()
        received_commands.clear()

        method = getattr(smtp_client, command)
        with pytest.raises(ValueError):
            await method(address)

        assert received_commands == []


async def test_sendmail_rejects_parameter_injection(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    received_messages: list[email.message.EmailMessage],
) -> None:
    async with smtp_client:
        await smtp_client.ehlo()
        received_commands.clear()

        with pytest.raises(ValueError):
            await smtp_client.sendmail(
                "test@example.com> AUTH=<attacker@example.com",
                ["recipient@example.com"],
                "Subject: legit\n\nhi",
            )

        with pytest.raises(ValueError):
            await smtp_client.sendmail(
                "test@example.com",
                ["recipient@example.com> NOTIFY=SUCCESS,FAILURE"],
                "Subject: legit\n\nhi",
            )

        assert received_commands == []
        assert received_messages == []


@pytest.mark.parametrize("command", ("mail", "rcpt", "vrfy", "expn"))
@pytest.mark.parametrize(
    "option",
    (
        "ENVID=trusted AUTH=<attacker@example.com>",
        "SMTPUTF8 XINJECTED=1",
        "SIZE=1\tBODY=8BITMIME",
        "SIZE=1\r\nRSET",
        "SIZE=1\n",
        " SIZE=1",
        "",
        "ENVID=tést",
    ),
    ids=(
        "auth",
        "smtputf8",
        "tab",
        "crlf",
        "trailing_newline",
        "leading_space",
        "empty",
        "non_ascii",
    ),
)
async def test_command_rejects_option_injection(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    command: str,
    option: str,
) -> None:
    async with smtp_client:
        await smtp_client.ehlo()
        received_commands.clear()

        method = getattr(smtp_client, command)
        with pytest.raises(ValueError):
            await method("test@example.com", options=[option])

        assert received_commands == []


@pytest.mark.parametrize("options_name", ("mail_options", "rcpt_options"))
@pytest.mark.parametrize(
    "option",
    ("ENVID=x AUTH=<attacker@example.com>", "NOTIFY=NEVER\r\nRSET"),
    ids=("space", "crlf"),
)
async def test_sendmail_rejects_option_injection(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    options_name: str,
    option: str,
) -> None:
    """
    Invalid options must be rejected before MAIL is sent, so that no half-open
    envelope is left on the server.
    """
    async with smtp_client:
        await smtp_client.ehlo()
        received_commands.clear()

        with pytest.raises(ValueError):
            await smtp_client.sendmail(
                "test@example.com",
                ["recipient@example.com"],
                "Subject: legit\n\nhi",
                **{options_name: [option]},
            )

        assert received_commands == []


@pytest.mark.parametrize("command", ("vrfy", "expn"))
async def test_address_command_sends_iterator_options(
    smtp_client: SMTP, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    sent: list[bytes] = []

    async def record_command(*args: bytes, **kwargs: Any) -> SMTPResponse:
        sent.extend(args)
        return SMTPResponse(SMTPStatus.completed, "OK")

    async with smtp_client:
        await smtp_client.ehlo()
        with monkeypatch.context() as patch:
            patch.setattr(smtp_client, "execute_command", record_command)
            await getattr(smtp_client, command)(
                "test@example.com", options=iter(["X=1", "Y=2"])
            )

    assert sent[1:] == [b"test@example.com", b"X=1", b"Y=2"]


async def test_sendmail_rejects_command_injection(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    received_messages: list[email.message.EmailMessage],
) -> None:
    """
    A complete transaction smuggled into the sender must never be sent.
    """
    injected_sender = (
        "test@example.com>\r\n"
        "MAIL FROM:<attacker@example.com>\r\n"
        "RCPT TO:<hijacker@example.com>\r\n"
        "DATA\r\n"
        "Subject: smuggled\r\n"
        "\r\n"
        "smuggled body\r\n"
        ".\r\n"
        "RSET\r\nMAIL FROM:<x"
    )
    async with smtp_client:
        await smtp_client.ehlo()
        received_commands.clear()

        with pytest.raises(ValueError):
            await smtp_client.sendmail(
                injected_sender, ["recipient@example.com"], "Subject: legit\n\nhi"
            )

        assert received_commands == []
        assert received_messages == []


async def test_send_message_compat32_does_not_smuggle_envelope_commands(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    message = email.message.Message()
    message["From"] = "sender@example.com\r\nRCPT TO:<hijacker@example.com>"
    message["To"] = "recipient@example.com"
    message.set_payload("hello")

    async with smtp_client:
        # PyPy's BytesGenerator enforces verify_generated_headers and rejects the
        # injected newline; CPython's BytesGenerator does not, but the address
        # can't be parsed. Either way, no envelope command may be smuggled.
        with contextlib.suppress(email.errors.HeaderWriteError, ValueError):
            await smtp_client.send_message(message)

    for _, args in received_commands:
        assert all("hijacker" not in str(arg) for arg in args)


@pytest.mark.smtpd_mocks(smtp_HELO=mock_response_unrecognized_command)
async def test_helo_error_does_not_set_last_helo_response(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(SMTPHeloError):
            await smtp_client.helo()

        assert smtp_client.last_helo_response is None
        assert smtp_client.is_ehlo_or_helo_needed
