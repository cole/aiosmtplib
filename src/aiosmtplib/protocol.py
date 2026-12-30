"""
An ``asyncio.Protocol`` subclass for lower level IO handling.
"""

import asyncio
import collections
import re
import ssl
from collections.abc import Callable
from typing import cast

from .errors import (
    SMTPConnectError,
    SMTPDataError,
    SMTPReadTimeoutError,
    SMTPResponseException,
    SMTPServerDisconnected,
    SMTPTimeoutError,
)
from .response import SMTPResponse
from .typing import SMTPStatus


__all__ = ("SMTPProtocol",)


MAX_LINE_LENGTH = 8192
# A whole response (including multiline continuations) may not exceed this.
# Bounds memory if a server streams data with no line ending or endless
# continuation lines; generous over any real EHLO, which is a few KB.
MAX_RESPONSE_LENGTH = MAX_LINE_LENGTH * 4
# Message bodies are written in chunks of this size, draining between them.
DATA_CHUNK_SIZE = 64 * 1024
RESPONSE_CODE_REGEX = re.compile(rb"[0-9]{3}(?=[ \t\r\n-])")
# Reject all C0 controls + DEL; CR/LF/NUL in particular enable injection.
COMMAND_INJECTION_REGEX = re.compile(rb"[\x00-\x1f\x7f]")


def normalized_message_length(message: bytes) -> int:
    """
    Return the byte length of ``message`` after line-ending normalization,
    without allocating a normalized copy.
    """
    cr_count = message.count(b"\r")
    lf_count = message.count(b"\n")
    crlf_count = message.count(b"\r\n") if cr_count and lf_count else 0
    extra = (cr_count - crlf_count) + (lf_count - crlf_count)
    if not message or message[-1:] not in (b"\r", b"\n"):
        extra += 2
    return len(message) + extra


def normalize_message_line_endings(message: bytes) -> bytes:
    """
    Convert lone \\r and \\n characters to \\r\\n, and ensure the message
    ends with \\r\\n, matching how it will be transmitted in a DATA command.
    """
    if b"\r" not in message:
        message = message.replace(b"\n", b"\r\n")
    else:
        crlf_count = message.count(b"\r\n")
        if message.count(b"\r") != crlf_count or message.count(b"\n") != crlf_count:
            message = (
                message.replace(b"\r\n", b"\n")
                .replace(b"\r", b"\n")
                .replace(b"\n", b"\r\n")
            )
    if not message.endswith(b"\r\n"):
        message += b"\r\n"

    return message


class FlowControlMixin(asyncio.Protocol):
    """
    Reusable flow control logic for StreamWriter.drain().
    This implements the protocol methods pause_writing(),
    resume_writing() and connection_lost().  If the subclass overrides
    these it must call the super methods.
    StreamWriter.drain() must wait for _drain_helper() coroutine.

    Copied from stdlib as per recommendation: https://bugs.python.org/msg343685.
    Logging and asserts removed, type annotations added.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        if loop is None:
            self._loop = asyncio.get_running_loop()
        else:
            self._loop = loop

        self._paused = False
        self._drain_waiters: collections.deque[asyncio.Future[None]] = (
            collections.deque()
        )
        self._connection_lost = False

    def pause_writing(self) -> None:
        self._paused = True

    def resume_writing(self) -> None:
        self._paused = False

        for waiter in self._drain_waiters:
            if not waiter.done():
                waiter.set_result(None)

    def connection_lost(self, exc: Exception | None) -> None:
        self._connection_lost = True
        # Wake up the writer(s) if currently paused.
        if not self._paused:
            return

        for waiter in self._drain_waiters:
            if not waiter.done():
                if exc is None:
                    waiter.set_result(None)
                else:
                    waiter.set_exception(exc)
                    waiter.exception()

    async def _drain_helper(self, timeout: float | None = None) -> None:
        """
        Wait until the transport is ready for more data.
        """
        if self._connection_lost:
            raise ConnectionResetError("Connection lost")
        if not self._paused:
            return
        waiter = self._loop.create_future()
        self._drain_waiters.append(waiter)
        try:
            async with asyncio.timeout(timeout):
                await waiter
        finally:
            self._drain_waiters.remove(waiter)


class SMTPProtocol(FlowControlMixin, asyncio.BaseProtocol):
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop | None = None,
        connection_lost_callback: Callable[["SMTPProtocol"], None] | None = None,
        proxy_header: bytes | None = None,
        defer_tls: bool = False,
    ) -> None:
        super().__init__(loop=loop)
        self._over_ssl = False
        self._buffer = bytearray()
        self._response_lines: list[bytes] = []
        self._response_bytes = 0
        self._response_waiter: asyncio.Future[SMTPResponse] | None = None
        # True only while a command is actually awaiting a response. Used to
        # discard unsolicited data that arrives between commands, which would
        # otherwise be stored on the (freshly created) waiter and mis-paired
        # with the next command's response.
        self._response_pending = False

        self.transport: asyncio.BaseTransport | None = None
        self._command_lock: asyncio.Lock | None = None
        self._quit_sent = False
        self._connection_lost_callback = connection_lost_callback
        self._proxy_header = proxy_header
        self._defer_tls = defer_tls

    @property
    def is_connected(self) -> bool:
        """
        Check if our transport is still connected.
        """
        return bool(self.transport is not None and not self.transport.is_closing())

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast(asyncio.Transport, transport)
        self._over_ssl = transport.get_extra_info("sslcontext") is not None
        self._clear_response_buffer()
        self._response_waiter = self._loop.create_future()
        self._command_lock = asyncio.Lock()
        self._quit_sent = False
        # The server's greeting is expected immediately after connecting, and
        # may arrive before read_response() is awaited, so arm the flag now
        # unless TLS negotiation is deferred until after a PROXY header.
        self._response_pending = not self._defer_tls

        if self._proxy_header is not None:
            cast(asyncio.WriteTransport, self.transport).write(self._proxy_header)

    def connection_lost(self, exc: Exception | None) -> None:
        super().connection_lost(exc)

        if self._response_waiter and not self._response_waiter.done():
            if self._quit_sent:
                self._response_waiter.set_result(
                    SMTPResponse(SMTPStatus.closing.value, "")
                )
            else:
                smtp_exc = SMTPServerDisconnected("Connection lost")
                if exc:
                    smtp_exc.__cause__ = exc
                self._set_response_exception(self._response_waiter, smtp_exc)

        self.transport = None
        self._command_lock = None

        if self._connection_lost_callback:
            self._connection_lost_callback(self)

    def data_received(self, data: bytes) -> None:
        if self._response_waiter is None:
            # The connection has been lost (or was never made) but a queued
            # data_received callback still fired; there is nothing to deliver
            # the data to, so drop it.
            return
        elif not self._response_pending or self._response_waiter.done():
            # We got data without an outstanding command (or a response is
            # already parsed and awaiting pickup); ignore it so it can't be
            # mis-paired with a later command's response.
            return

        self._buffer.extend(data)
        self._response_bytes += len(data)

        if self._response_bytes > MAX_RESPONSE_LENGTH:
            self._fail_response(
                self._response_waiter,
                SMTPResponseException(
                    SMTPStatus.invalid_response.value, "Response too long"
                ),
            )
            return

        # Without a line ending, the response can't be complete yet
        if b"\n" not in data:
            return

        try:
            response = self._read_response_from_buffer()
        except Exception as exc:
            self._fail_response(self._response_waiter, exc)
        else:
            if response is not None:
                self._response_waiter.set_result(response)

    def _clear_response_buffer(self) -> None:
        del self._buffer[:]
        self._response_lines.clear()
        self._response_bytes = 0

    def _fail_response(
        self, waiter: "asyncio.Future[SMTPResponse]", exc: BaseException
    ) -> None:
        """
        Fail the pending response with a framing error and drop the connection.

        Once a reply cannot be parsed we no longer know where the next one
        starts, so the connection cannot be reused safely.
        """
        self._clear_response_buffer()
        self._set_response_exception(waiter, exc)
        if self.transport is not None and not self.transport.is_closing():
            self.transport.close()

    def eof_received(self) -> bool:
        if self._response_waiter and not self._response_waiter.done():
            if self._quit_sent:
                self._response_waiter.set_result(
                    SMTPResponse(SMTPStatus.closing.value, "")
                )
            else:
                exc = SMTPServerDisconnected("Unexpected EOF received")
                self._set_response_exception(self._response_waiter, exc)

        # Returning false closes the transport
        return False

    def _set_response_exception(
        self, waiter: "asyncio.Future[SMTPResponse]", exc: BaseException
    ) -> None:
        """
        Set an exception on a waiter future and mark it as retrieved.

        Nobody may ever await the waiter (e.g. the server disconnects between
        commands), and the future's finalizer would then log 'Future exception
        was never retrieved'. Marking it retrieved up front avoids depending on
        finalizer ordering, which differs on free-threaded builds. Awaiting the
        waiter still raises the exception.
        """
        waiter.set_exception(exc)
        waiter.exception()

    def _read_response_from_buffer(self) -> SMTPResponse | None:
        """Parse the actual response (if any) from the data buffer"""
        offset = 0

        while True:
            line_end_index = self._buffer.find(b"\n", offset)
            if line_end_index == -1:
                del self._buffer[:offset]
                return None

            line = bytes(self._buffer[offset : line_end_index + 1])

            if len(line) > MAX_LINE_LENGTH:
                raise SMTPResponseException(
                    SMTPStatus.invalid_response.value, "Response too long"
                )

            code_match = RESPONSE_CODE_REGEX.match(line)
            if code_match is None:
                error_text = line.decode("utf-8", errors="ignore")
                raise SMTPResponseException(
                    SMTPStatus.invalid_response.value,
                    f"Malformed SMTP response line: {error_text}",
                )

            offset = line_end_index + 1
            self._response_lines.append(line[4:].strip(b" \t\r\n"))
            if line[3:4] != b"-":
                code = int(code_match[0])
                message = b"\n".join(self._response_lines).decode(
                    "utf-8", "surrogateescape"
                )
                # Commands aren't pipelined, so anything left over is unsolicited
                self._clear_response_buffer()
                return SMTPResponse(code, message)

    async def read_response(self, timeout: float | None = None) -> SMTPResponse:
        """
        Get a status response from the server.

        This method must be awaited once per command sent; if multiple commands
        are written to the transport without awaiting, response data will be lost.

        Returns an :class:`.response.SMTPResponse` namedtuple consisting of:
          - server response code (e.g. 250, or such, if all goes well)
          - server response string (multiline responses are converted to a
            single, multiline string).
        """
        if self._response_waiter is None:
            raise SMTPServerDisconnected("Connection lost")

        # Safety net: guarantees the flag is set for reads not preceded by a
        # command write (e.g. the initial server greeting).
        self._response_pending = True
        try:
            async with asyncio.timeout(timeout):
                result = await self._response_waiter
        except TimeoutError as exc:
            raise SMTPReadTimeoutError("Timed out waiting for server response") from exc
        finally:
            self._response_pending = False
            # If we were disconnected, don't create a new waiter
            if self.transport is None:
                self._response_waiter = None
            else:
                self._response_waiter = self._loop.create_future()

        return result

    def write(self, data: bytes) -> None:
        if self.transport is None or self.transport.is_closing():
            raise SMTPServerDisconnected("Connection lost")

        try:
            cast(asyncio.WriteTransport, self.transport).write(data)
        # uvloop raises NotImplementedError, asyncio doesn't have a write method
        except (AttributeError, NotImplementedError):
            raise RuntimeError(
                f"Transport {self.transport!r} does not support writing."
            ) from None

    def _abort(self) -> None:
        """
        Close the transport immediately, discarding any unsent data. Closing
        normally waits for it to be sent, which may never happen if the server
        has stopped reading.
        """
        if self.transport is not None:
            cast(asyncio.WriteTransport, self.transport).abort()

    async def _read_response_or_abort(
        self, timeout: float | None = None
    ) -> SMTPResponse:
        """
        Read a response to a command already written. If cancelled or timed out
        while waiting, abort the transport: the reply is still in flight, and
        would otherwise be paired with the next command sent.
        """
        try:
            return await self.read_response(timeout=timeout)
        except SMTPReadTimeoutError:
            self._abort()
            raise
        except Exception:
            raise
        except BaseException:
            self._abort()
            raise

    async def _write_and_drain(self, data: bytes, timeout: float | None) -> None:
        """
        Write data and wait for the transport to accept it. If cancelled or timed
        out while waiting, abort the transport, as a partial message has been sent.
        """
        self.write(data)
        try:
            await self._drain_helper(timeout)
        except TimeoutError as exc:
            self._abort()
            raise SMTPTimeoutError("Timed out while sending message data") from exc
        except OSError as exc:
            raise SMTPServerDisconnected("Connection lost") from exc
        except BaseException:
            self._abort()
            raise

    async def execute_command(
        self, *args: bytes, timeout: float | None = None
    ) -> SMTPResponse:
        """
        Sends an SMTP command along with any args to the server, and returns
        a response.
        """
        for arg in args:
            if COMMAND_INJECTION_REGEX.search(arg):
                raise ValueError("Command arg contains a prohibited control character")
        if self._command_lock is None:
            raise SMTPServerDisconnected("Server not connected")
        command = b" ".join(args) + b"\r\n"

        async with self._command_lock:
            # Mark a reply as expected before sending, so data arriving after
            # the write can never be mistaken for unsolicited data.
            self._response_pending = True
            self._quit_sent = command.upper() == b"QUIT\r\n"
            try:
                self.write(command)
                response = await self._read_response_or_abort(timeout=timeout)
            finally:
                self._quit_sent = False

        return response

    async def execute_data_command(
        self, message: bytes, timeout: float | None = None
    ) -> SMTPResponse:
        """
        Sends an SMTP DATA command to the server, followed by encoded message content.

        Automatically quotes lines beginning with a period per RFC821.
        Lone \\\\r and \\\\n characters are converted to \\\\r\\\\n
        characters.
        """
        if self._command_lock is None:
            raise SMTPServerDisconnected("Server not connected")

        message = normalize_message_line_endings(message)
        message = message.replace(b"\r\n.", b"\r\n..")
        if message.startswith(b"."):
            message = b"." + message

        async with self._command_lock:
            # Mark a reply as expected before each send (see execute_command).
            self._response_pending = True
            self.write(b"DATA\r\n")
            start_response = await self._read_response_or_abort(timeout=timeout)
            if start_response.code != SMTPStatus.start_input:
                raise SMTPDataError(start_response.code, start_response.message)

            self._response_pending = True
            # Chunk the message and apply write backpressure, so the reply
            # timeout only starts once the whole message has been handed off,
            # and the timeout bounds inactivity rather than total upload time.
            message_len = len(message)
            try:
                for start in range(0, message_len, DATA_CHUNK_SIZE):
                    chunk = message[start : start + DATA_CHUNK_SIZE]
                    if start + DATA_CHUNK_SIZE >= message_len:
                        if len(chunk) + 3 <= DATA_CHUNK_SIZE:
                            chunk += b".\r\n"
                        else:
                            await self._write_and_drain(chunk, timeout)
                            chunk = b".\r\n"
                    await self._write_and_drain(chunk, timeout)
            except SMTPServerDisconnected as exc:
                # The server may have refused the message and disconnected
                # without reading all of it; if so, raise its reply instead.
                if (
                    self._response_waiter is not None
                    and self._response_waiter.done()
                    and not isinstance(
                        self._response_waiter.exception(), SMTPServerDisconnected
                    )
                ):
                    response = await self.read_response()
                    if response.code != SMTPStatus.completed:
                        raise SMTPDataError(response.code, response.message) from exc
                raise
            response = await self._read_response_or_abort(timeout=timeout)
            if response.code != SMTPStatus.completed:
                raise SMTPDataError(response.code, response.message)

        return response

    async def start_tls(
        self,
        tls_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> SMTPResponse:
        """
        Puts the connection to the SMTP server into TLS mode.
        """
        if self._over_ssl:
            raise RuntimeError("Already using TLS.")
        if self._command_lock is None:
            raise SMTPServerDisconnected("Server not connected")

        async with self._command_lock:
            # Mark a reply as expected before sending (see execute_command).
            self._response_pending = True
            self.write(b"STARTTLS\r\n")
            response = await self._read_response_or_abort(timeout=timeout)
            if response.code != SMTPStatus.ready:
                raise SMTPResponseException(response.code, response.message)

            await self.upgrade_transport(
                tls_context, server_hostname=server_hostname, timeout=timeout
            )

        return response

    async def upgrade_transport(
        self,
        tls_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> asyncio.BaseTransport | None:
        """
        Upgrade our transport to TLS, and return the new transport.
        """
        if self.transport is None or self.transport.is_closing():
            raise SMTPServerDisconnected("Connection lost")

        # STARTTLS / deferred-TLS injection defense (RFC 3207 section 4.2):
        # discard any plaintext bytes buffered before the TLS handshake so they
        # cannot be misread as part of the encrypted session once TLS starts.
        self._clear_response_buffer()
        if self._defer_tls:
            self._defer_tls = False
            self._response_pending = True

        try:
            tls_transport = await self._loop.start_tls(
                cast(asyncio.WriteTransport, self.transport),
                self,
                tls_context,
                server_side=False,
                server_hostname=server_hostname,
                ssl_handshake_timeout=timeout,
            )
        except TimeoutError as exc:
            raise SMTPTimeoutError("Timed out while upgrading transport") from exc
        # SSLProtocol only raises ConnectionAbortedError on timeout
        except ConnectionAbortedError as exc:
            raise SMTPTimeoutError(
                "Connection aborted while upgrading transport"
            ) from exc
        except ssl.SSLError as exc:
            raise SMTPConnectError(f"Error upgrading connection to TLS: {exc}") from exc
        except ConnectionError as exc:
            raise SMTPServerDisconnected(
                "Connection reset while upgrading transport"
            ) from exc

        self.transport = tls_transport
        self._over_ssl = True

        return tls_transport
