"""
Implements handlers required on top of aiosmtpd for testing.
"""

import asyncio
import base64
import hmac
from collections.abc import Awaitable, Callable
from email.errors import HeaderParseError
from email.message import EmailMessage, Message
from typing import Any, Literal

from aiosmtpd.handlers import Message as MessageHandler
from aiosmtpd.proxy_protocol import ProxyData
from aiosmtpd.smtp import MISSING
from aiosmtpd.smtp import SMTP as SMTPD
from aiosmtpd.smtp import AuthResult, Envelope, LoginPassword, Session, _Missing


class RecordingHandler(MessageHandler):
    def __init__(
        self,
        messages_list: list[EmailMessage | Message],
        commands_list: list[tuple[str, tuple[Any, ...]]],
        password: str,
    ) -> None:
        self.messages = messages_list
        self.commands = commands_list
        self.password = password.encode("utf-8")
        self.proxy_data: ProxyData | None = None
        super().__init__(message_class=EmailMessage)

    def record_command(self, command: str, *args: Any) -> None:
        self.commands.append((command, tuple(args)))

    def handle_message(self, message: EmailMessage | Message) -> None:
        self.messages.append(message)

    async def handle_EHLO(
        self,
        server: SMTPD,
        session: Session,
        envelope: Envelope,
        hostname: str,
        responses: list[str],
    ) -> list[str]:
        session.host_name = hostname  # type: ignore
        return responses

    async def handle_PROXY(
        self,
        server: SMTPD,
        session: Session,
        envelope: Envelope,
        proxy_data: ProxyData,
    ) -> bool:
        self.proxy_data = proxy_data
        return True

    async def auth_CRAM__MD5(self, server: SMTPD, args: list[str]) -> AuthResult:
        challenge = b"<1896.697170952@example.com>"
        answer = await server.challenge_auth(challenge)
        if isinstance(answer, _Missing):
            return AuthResult(success=False)

        username, _, digest = answer.rpartition(b" ")
        expected_digest = hmac.new(self.password, challenge, "md5").hexdigest()
        if digest.decode("ascii") != expected_digest:
            return AuthResult(success=False, handled=False)

        return server._authenticate("CRAM-MD5", LoginPassword(username, self.password))

    async def auth_XOAUTH2(self, server: SMTPD, args: list[str]) -> AuthResult:
        user, token, *_ = base64.b64decode(args[1]).split(b"\x01")
        result = server._authenticate(
            "XOAUTH2",
            LoginPassword(
                user.removeprefix(b"user="), token.removeprefix(b"auth=Bearer ")
            ),
        )
        if not result.success:
            # The error is sent as a challenge, which the client must answer
            await server.challenge_auth('{"status":"400"}')

        return result


class TestSMTPD(SMTPD):
    transport: asyncio.BaseTransport | None  # type: ignore
    _closed: asyncio.Future[None]

    def connection_lost(self, error: Exception | None) -> None:
        super().connection_lost(error)
        if self._closed.done() and not self._closed.cancelled():
            self._closed.exception()

    def _getaddr(self, arg: str) -> tuple[str | None, str | None]:
        """
        Don't raise an exception on unparsable email address
        """
        address: str | None = None
        rest: str | None = ""
        try:
            address, rest = super()._getaddr(arg)
        except HeaderParseError:
            pass

        return address, rest

    async def _call_handler_hook(self, command: str, *args: Any) -> Any:
        self.event_handler.record_command(command, *args)
        return await super()._call_handler_hook(command, *args)

    async def smtp_EXPN(self, arg: str) -> None:
        """
        Pass EXPN to handler hook.
        """
        status = await self._call_handler_hook("EXPN")
        await self.push(
            "502 EXPN not implemented" if isinstance(status, _Missing) else status
        )

    async def smtp_HELP(self, arg: str) -> None:
        """
        Override help to pass to handler hook.
        """
        status = await self._call_handler_hook("HELP")
        if status is MISSING:
            await super().smtp_HELP(arg)
        else:
            await self.push(status)

    async def smtp_STARTTLS(self, arg: str) -> None:
        await super().smtp_STARTTLS(arg)
        self.event_handler.record_command("STARTTLS", arg)


def reply(
    text: str | bytes | None = None,
    *,
    delay: float = 0,
    then: Literal["close", "eof"] | None = None,
) -> Callable[..., Awaitable[None]]:
    """
    Create a handler, for use with the ``smtpd_mocks`` marker, that sends a fixed
    reply (if any), and then optionally closes the connection or sends EOF.
    """

    async def handler(smtpd: SMTPD, *args: Any, **kwargs: Any) -> None:
        if delay:
            await asyncio.sleep(delay)
        if text is not None:
            await smtpd.push(text)
        if then == "close":
            smtpd.transport.close()
        elif then == "eof":
            smtpd.transport.write_eof()

    return handler


def ehlo_reply(text: str) -> Callable[..., Awaitable[None]]:
    """
    Like ``reply``, but record the client's hostname, so that the server accepts
    commands that require a greeting.
    """
    send_reply = reply(text)

    async def handler(smtpd: SMTPD, hostname: str) -> None:
        smtpd.session.host_name = hostname
        await send_reply(smtpd)

    return handler


async def mock_response_delayed_close(smtpd: SMTPD, *args: Any, **kwargs: Any) -> None:
    if args and args[0]:
        smtpd.session.host_name = args[0]
    await smtpd.push("250 done")

    smtpd.loop.call_later(0.1, smtpd.transport.close)


async def mock_response_start_data_stall(
    smtpd: SMTPD, *args: Any, **kwargs: Any
) -> None:
    await smtpd.push("354 ok")
    # Stop reading, so the client's send buffers fill up and it stalls.
    await asyncio.sleep(10)
