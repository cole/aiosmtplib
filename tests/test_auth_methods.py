"""
Tests for auth methods on the SMTP class.
"""

import asyncio
import base64
from typing import Any

import pytest

from aiosmtplib import SMTP
from aiosmtplib.auth import (
    auth_crammd5_verify,
    auth_login_encode,
    auth_plain_encode,
    auth_xoauth2_encode,
)
from aiosmtplib.errors import (
    SMTPAuthenticationError,
    SMTPException,
    SMTPServerDisconnected,
)
from aiosmtplib.response import SMTPResponse
from aiosmtplib.typing import SMTPStatus

from .auth import DummySMTPAuth
from .smtpd import reply


SUCCESS_RESPONSE = SMTPResponse(SMTPStatus.auth_successful, "OK")
FAILURE_RESPONSE = SMTPResponse(SMTPStatus.auth_failed, "Nope")

CREDENTIALS = [
    ("test", "test"),
    ("admin124", "$3cr3t$"),
    ("føø", "bär€"),
    ("ภาษา".encode("tis-620"), "ไทย".encode("tis-620")),
]
CREDENTIAL_IDS = ["test user", "admin user", "utf-8 user", "tis-620 bytes user"]


async def test_login_without_extension_raises_error(mock_auth: DummySMTPAuth) -> None:
    mock_auth.esmtp_extensions = {}

    with pytest.raises(SMTPException) as excinfo:
        await mock_auth.login("username", "bogus")

    assert "Try connecting via TLS" not in excinfo.value.args[0]


async def test_login_unknown_method_raises_error(mock_auth: DummySMTPAuth) -> None:
    mock_auth.AUTH_METHODS = ("fakeauth",)
    mock_auth.server_auth_methods = ["fakeauth"]

    with pytest.raises(RuntimeError):
        await mock_auth.login("username", "bogus")


async def test_login_without_method_raises_error(mock_auth: DummySMTPAuth) -> None:
    mock_auth.server_auth_methods = []

    with pytest.raises(SMTPException):
        await mock_auth.login("username", "bogus")


async def test_login_tries_all_methods(mock_auth: DummySMTPAuth) -> None:
    responses = [
        FAILURE_RESPONSE,  # CRAM-MD5
        FAILURE_RESPONSE,  # PLAIN
        (SMTPStatus.auth_continue, "UGFzc3dvcmQ6"),  # LOGIN continue
        SUCCESS_RESPONSE,  # LOGIN success
    ]
    mock_auth.responses.extend(responses)
    await mock_auth.login("username", "thirdtimelucky")


async def test_login_all_methods_fail_raises_error(mock_auth: DummySMTPAuth) -> None:
    responses = [
        SMTPResponse(SMTPStatus.auth_failed, "Account locked"),  # CRAM-MD5
        SMTPResponse(SMTPStatus.unrecognized_parameters, "Syntax"),  # PLAIN
        FAILURE_RESPONSE,  # LOGIN
    ]
    mock_auth.responses.extend(responses)
    with pytest.raises(SMTPAuthenticationError) as excinfo:
        await mock_auth.login("username", "bogus")

    assert excinfo.value.args == FAILURE_RESPONSE
    assert excinfo.value.__notes__ == [
        "cram-md5 also failed: 535 Account locked",
        "plain also failed: 501 Syntax",
    ]


@pytest.mark.parametrize("username,password", CREDENTIALS, ids=CREDENTIAL_IDS)
async def test_auth_plain_success(
    mock_auth: DummySMTPAuth, username: str | bytes, password: str | bytes
) -> None:
    """
    Check that auth_plain base64 encodes the username/password given.
    """
    mock_auth.responses.append(SUCCESS_RESPONSE)
    await mock_auth.auth_plain(username, password)

    encoded = auth_plain_encode(username, password)
    assert mock_auth.received_commands == [b"AUTH PLAIN " + encoded]


async def test_auth_plain_error(mock_auth: DummySMTPAuth) -> None:
    mock_auth.responses.append(FAILURE_RESPONSE)

    with pytest.raises(SMTPAuthenticationError):
        await mock_auth.auth_plain("username", "bogus")


@pytest.mark.parametrize("username,password", CREDENTIALS, ids=CREDENTIAL_IDS)
async def test_auth_login_success(
    mock_auth: DummySMTPAuth, username: str | bytes, password: str | bytes
) -> None:
    continue_response = (SMTPStatus.auth_continue, "UGFzc3dvcmQ6")
    mock_auth.responses.extend([continue_response, SUCCESS_RESPONSE])
    await mock_auth.auth_login(username, password)

    encoded_username, encoded_password = auth_login_encode(username, password)

    assert mock_auth.received_commands == [
        b"AUTH LOGIN " + encoded_username,
        encoded_password,
    ]


async def test_auth_login_error(mock_auth: DummySMTPAuth) -> None:
    mock_auth.responses.append(FAILURE_RESPONSE)
    with pytest.raises(SMTPAuthenticationError):
        await mock_auth.auth_login("username", "bogus")


async def test_auth_login_continue_error(mock_auth: DummySMTPAuth) -> None:
    continue_response = (SMTPStatus.auth_continue, "UGFzc3dvcmQ6")
    mock_auth.responses.extend([continue_response, FAILURE_RESPONSE])

    with pytest.raises(SMTPAuthenticationError):
        await mock_auth.auth_login("username", "bogus")


@pytest.mark.parametrize("username,password", CREDENTIALS, ids=CREDENTIAL_IDS)
async def test_auth_crammd5_success(
    mock_auth: DummySMTPAuth, username: str | bytes, password: str | bytes
) -> None:
    continue_response = (
        SMTPStatus.auth_continue,
        base64.b64encode(b"secretteststring").decode("utf-8"),
    )
    mock_auth.responses.extend([continue_response, SUCCESS_RESPONSE])
    await mock_auth.auth_crammd5(username, password)

    response_bytes = continue_response[1].encode("utf-8")
    expected_command = auth_crammd5_verify(username, password, response_bytes)

    assert mock_auth.received_commands == [b"AUTH CRAM-MD5", expected_command]


async def test_auth_crammd5_initial_error(mock_auth: DummySMTPAuth) -> None:
    mock_auth.responses.append(FAILURE_RESPONSE)

    with pytest.raises(SMTPAuthenticationError):
        await mock_auth.auth_crammd5("username", "bogus")


async def test_auth_crammd5_continue_error(mock_auth: DummySMTPAuth) -> None:
    continue_response = (SMTPStatus.auth_continue, "VXNlcm5hbWU6")
    mock_auth.responses.extend([continue_response, FAILURE_RESPONSE])

    with pytest.raises(SMTPAuthenticationError):
        await mock_auth.auth_crammd5("username", "bogus")


async def test_auth_crammd5_invalid_challenge_raises_auth_error(
    mock_auth: DummySMTPAuth,
) -> None:
    continue_response = (SMTPStatus.auth_continue, "not base64!!")
    cancel_response = (SMTPStatus.syntax_error, "Cancelled")
    mock_auth.responses.extend([continue_response, cancel_response])

    with pytest.raises(SMTPAuthenticationError) as excinfo:
        await mock_auth.auth_crammd5("username", "bogus")

    assert excinfo.value.code == SMTPStatus.auth_continue
    assert "CRAM-MD5" in excinfo.value.message
    assert mock_auth.received_commands == [b"AUTH CRAM-MD5", b"*"]


async def test_login_falls_back_after_invalid_crammd5_challenge(
    mock_auth: DummySMTPAuth,
) -> None:
    responses = [
        (SMTPStatus.auth_continue, "not base64!!"),  # CRAM-MD5 bad challenge
        (SMTPStatus.syntax_error, "Cancelled"),  # CRAM-MD5 cancel
        SUCCESS_RESPONSE,  # PLAIN
    ]
    mock_auth.responses.extend(responses)
    await mock_auth.login("username", "secondtimelucky")

    assert mock_auth.received_commands[0] == b"AUTH CRAM-MD5"
    assert mock_auth.received_commands[1] == b"*"
    assert mock_auth.received_commands[2].startswith(b"AUTH PLAIN")


async def test_auth_crammd5_invalid_challenge_cancel_disconnect(
    mock_auth: DummySMTPAuth, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def execute_command(*args: bytes, **kwargs: Any) -> SMTPResponse:
        if args == (b"*",):
            raise SMTPServerDisconnected("Connection lost")

        return SMTPResponse(SMTPStatus.auth_continue, "not base64!!")

    monkeypatch.setattr(mock_auth, "execute_command", execute_command)

    with pytest.raises(SMTPAuthenticationError, match="CRAM-MD5"):
        await mock_auth.auth_crammd5("username", "bogus")


async def test_login_without_starttls_exception(
    smtp_client: SMTP,
    smtpd_server: asyncio.AbstractServer,
    auth_username: str,
    auth_password: str,
) -> None:
    async with smtp_client:
        with pytest.raises(SMTPException) as excinfo:
            await smtp_client.login(auth_username, auth_password)

        assert "Try connecting via TLS" in excinfo.value.args[0]


@pytest.mark.parametrize(
    "username,token",
    [
        ("test@example.com", "ya29.token123"),
        ("user@gmail.com", "access_token_here"),
        ("føø@example.com", "bär€_token"),
        (b"user@example.com", b"access_token_bytes"),
    ],
    ids=["test user", "gmail user", "utf-8 user", "bytes user"],
)
async def test_auth_xoauth2_success(
    mock_auth: DummySMTPAuth, username: str | bytes, token: str | bytes
) -> None:
    """Check that auth_xoauth2 base64 encodes the username/token correctly."""
    mock_auth.responses.append(SUCCESS_RESPONSE)
    await mock_auth.auth_xoauth2(username, token)

    encoded = auth_xoauth2_encode(username, token)
    assert mock_auth.received_commands == [b"AUTH XOAUTH2 " + encoded]


async def test_auth_xoauth2_error(mock_auth: DummySMTPAuth) -> None:
    """Check that auth_xoauth2 raises on failure response."""
    mock_auth.responses.append(FAILURE_RESPONSE)

    with pytest.raises(SMTPAuthenticationError):
        await mock_auth.auth_xoauth2("user@example.com", "bad_token")


async def test_auth_xoauth2_challenge_error(mock_auth: DummySMTPAuth) -> None:
    """
    Check that auth_xoauth2 handles the error challenge flow.

    On failure, server sends 334 with base64-encoded error JSON,
    client sends empty response, then gets the final 535 error.
    """
    # Server sends error challenge (334), then final error (535)
    challenge_response = (SMTPStatus.auth_continue, "eyJzdGF0dXMiOiI0MDAifQ==")
    mock_auth.responses.extend([challenge_response, FAILURE_RESPONSE])

    with pytest.raises(SMTPAuthenticationError):
        await mock_auth.auth_xoauth2("user@example.com", "expired_token")

    # Verify we sent the initial auth and then empty response
    encoded = auth_xoauth2_encode("user@example.com", "expired_token")
    assert mock_auth.received_commands == [b"AUTH XOAUTH2 " + encoded, b""]


async def test_auth_crammd5_passes_timeout(mock_auth: DummySMTPAuth) -> None:
    """
    Test that auth_crammd5 passes timeout to the verification command.

    Both execute_command calls in auth_crammd5 should receive the timeout parameter.
    """
    continue_response = (
        SMTPStatus.auth_continue,
        base64.b64encode(b"challenge").decode("utf-8"),
    )
    mock_auth.responses.extend([continue_response, SUCCESS_RESPONSE])
    await mock_auth.auth_crammd5("user", "pass", timeout=5.0)

    # Both commands should have received the timeout
    assert len(mock_auth.received_kwargs) == 2
    assert mock_auth.received_kwargs[0].get("timeout") == 5.0
    assert mock_auth.received_kwargs[1].get("timeout") == 5.0


USERNAME_PROMPT = SMTPResponse(SMTPStatus.auth_continue, "VXNlcm5hbWU6")
PASSWORD_PROMPT = SMTPResponse(SMTPStatus.auth_continue, "UGFzc3dvcmQ6")
EMPTY_CHALLENGE = SMTPResponse(SMTPStatus.auth_continue, "")
CANCEL_RESPONSE = SMTPResponse(SMTPStatus.unrecognized_parameters, "Cancelled")


async def test_auth_login_username_prompt(mock_auth: DummySMTPAuth) -> None:
    """Some servers ignore the username sent with the AUTH command."""
    mock_auth.responses.extend([USERNAME_PROMPT, PASSWORD_PROMPT, SUCCESS_RESPONSE])
    await mock_auth.auth_login("username", "password")

    encoded_username, encoded_password = auth_login_encode("username", "password")
    assert mock_auth.received_commands == [
        b"AUTH LOGIN " + encoded_username,
        encoded_username,
        encoded_password,
    ]


@pytest.mark.parametrize(
    "prompt",
    (
        USERNAME_PROMPT,
        SMTPResponse(SMTPStatus.auth_continue, "VXNlcjo="),  # "User:"
        EMPTY_CHALLENGE,
    ),
    ids=("username", "user", "empty"),
)
async def test_auth_login_empty_username_omits_initial_response(
    mock_auth: DummySMTPAuth, prompt: SMTPResponse
) -> None:
    mock_auth.responses.extend([prompt, PASSWORD_PROMPT, SUCCESS_RESPONSE])
    await mock_auth.auth_login("", "password")

    _, encoded_password = auth_login_encode("", "password")
    assert mock_auth.received_commands == [
        b"AUTH LOGIN",
        b"",
        encoded_password,
    ]


async def test_auth_login_username_prompt_error(mock_auth: DummySMTPAuth) -> None:
    mock_auth.responses.extend([USERNAME_PROMPT, FAILURE_RESPONSE])

    with pytest.raises(SMTPAuthenticationError) as excinfo:
        await mock_auth.auth_login("username", "bogus")

    assert excinfo.value.code == SMTPStatus.auth_failed


@pytest.mark.parametrize("prompt", ("", "not base64!!"), ids=("empty", "invalid"))
async def test_auth_login_unrecognized_prompt(
    mock_auth: DummySMTPAuth, prompt: str
) -> None:
    mock_auth.responses.extend([(SMTPStatus.auth_continue, prompt), SUCCESS_RESPONSE])
    await mock_auth.auth_login("username", "password")

    _, encoded_password = auth_login_encode("username", "password")
    assert mock_auth.received_commands[1:] == [encoded_password]


async def test_auth_plain_initial_response_ignored(mock_auth: DummySMTPAuth) -> None:
    mock_auth.responses.extend([EMPTY_CHALLENGE, SUCCESS_RESPONSE])
    await mock_auth.auth_plain("username", "password")

    encoded = auth_plain_encode("username", "password")
    assert mock_auth.received_commands == [b"AUTH PLAIN " + encoded, encoded]


@pytest.mark.parametrize("method", ("crammd5", "plain", "login", "xoauth2"))
async def test_auth_cancelled_on_unexpected_challenge(
    mock_auth: DummySMTPAuth, method: str
) -> None:
    """
    If the server is still waiting for a response, the exchange must be cancelled,
    or the next command would be read as one.
    """
    mock_auth.responses.extend([EMPTY_CHALLENGE, EMPTY_CHALLENGE, CANCEL_RESPONSE])

    with pytest.raises(SMTPAuthenticationError) as excinfo:
        await getattr(mock_auth, f"auth_{method}")("username", "password")

    assert excinfo.value.code == SMTPStatus.auth_continue
    assert mock_auth.received_commands[-1] == b"*"
    assert not mock_auth.responses


async def test_login_already_authenticated(mock_auth: DummySMTPAuth) -> None:
    mock_auth.responses.append(
        (SMTPStatus.bad_command_sequence, "Already authenticated")
    )
    response = await mock_auth.login("username", "password")

    assert response.code == SMTPStatus.bad_command_sequence
    assert len(mock_auth.received_commands) == 1


async def test_login_falls_back_without_md5(
    mock_auth: DummySMTPAuth, monkeypatch: pytest.MonkeyPatch
) -> None:
    def hmac_new(*args: Any, **kwargs: Any) -> None:
        raise ValueError("unsupported hash type md5")

    monkeypatch.setattr("aiosmtplib.auth.hmac.new", hmac_new)
    mock_auth.responses.extend([EMPTY_CHALLENGE, CANCEL_RESPONSE, SUCCESS_RESPONSE])
    await mock_auth.login("username", "password")

    encoded = auth_plain_encode("username", "password")
    assert mock_auth.received_commands == [
        b"AUTH CRAM-MD5",
        b"*",
        b"AUTH PLAIN " + encoded,
    ]


async def test_login_bad_sequence_after_failure_raises(
    mock_auth: DummySMTPAuth,
) -> None:
    """After a failed attempt, a 503 can't mean that we're already authenticated."""
    mock_auth.server_auth_methods = ["plain", "login"]
    mock_auth.responses.extend(
        [FAILURE_RESPONSE, (SMTPStatus.bad_command_sequence, "Too many attempts")]
    )

    with pytest.raises(SMTPAuthenticationError) as excinfo:
        await mock_auth.login("username", "bogus")

    assert excinfo.value.code == SMTPStatus.bad_command_sequence
    assert excinfo.value.__notes__ == ["plain also failed: 535 Nope"]


@pytest.mark.parametrize("method", ("crammd5", "plain", "login", "xoauth2"))
async def test_auth_method_with_server(
    smtp_client: SMTP, auth_username: str, auth_password: str, method: str
) -> None:
    await smtp_client.connect(start_tls=True)
    await smtp_client.ehlo()

    auth_method = getattr(smtp_client, f"auth_{method}")
    response = await auth_method(auth_username, auth_password)

    assert response.code == SMTPStatus.auth_successful
    await smtp_client.quit()


@pytest.mark.parametrize("method", ("crammd5", "plain", "login", "xoauth2"))
async def test_auth_method_failure_with_server(
    smtp_client: SMTP, auth_username: str, method: str
) -> None:
    await smtp_client.connect(start_tls=True)
    await smtp_client.ehlo()

    with pytest.raises(SMTPAuthenticationError) as excinfo:
        await getattr(smtp_client, f"auth_{method}")(auth_username, "bogus")

    assert excinfo.value.code == SMTPStatus.auth_failed

    # The exchange is finished, so the next command gets its own response
    response = await smtp_client.noop()
    assert response.code == SMTPStatus.completed
    await smtp_client.quit()


async def test_login_tries_all_methods_with_server(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    auth_username: str,
) -> None:
    await smtp_client.connect(start_tls=True)

    with pytest.raises(SMTPAuthenticationError):
        await smtp_client.login(auth_username, "bogus")

    methods = [args[0][0] for command, args in received_commands if command == "AUTH"]
    assert methods == ["CRAM-MD5", "PLAIN", "LOGIN"]
    await smtp_client.quit()


@pytest.mark.smtpd_mocks(
    smtp_AUTH=reply("535 Username and Password not accepted", then="close")
)
async def test_login_disconnect_after_failure_raises_auth_error(
    smtp_client: SMTP,
) -> None:
    """
    Some servers (Gmail, Mailgun) close the connection right after replying
    with a 535. The next auth method then fails with SMTPServerDisconnected;
    login() must surface the already received authentication error instead.
    """
    await smtp_client.connect(start_tls=True)

    with pytest.raises(SMTPAuthenticationError) as excinfo:
        await smtp_client.login("username", "bogus")

    assert excinfo.value.code == SMTPStatus.auth_failed
    assert isinstance(excinfo.value.__cause__, SMTPServerDisconnected)
    assert not smtp_client.is_connected


async def test_connect_with_oauth_token_generator(
    smtp_client: SMTP,
    received_commands: list[tuple[str, tuple[Any, ...]]],
    auth_username: str,
    auth_password: str,
) -> None:
    async def get_token() -> str:
        return auth_password

    await smtp_client.connect(
        start_tls=True, username=auth_username, oauth_token_generator=get_token
    )

    encoded = auth_xoauth2_encode(auth_username, auth_password).decode("ascii")
    assert ("AUTH", (["XOAUTH2", encoded],)) in received_commands
    await smtp_client.quit()
