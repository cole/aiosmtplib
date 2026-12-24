"""
An ``asyncio.Protocol`` subclass for lower level IO handling.
"""

import asyncio
import collections
import re
import ssl
from typing import Any, Callable, TypeVar, cast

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
LINE_ENDINGS_REGEX = re.compile(rb"(?:\r\n|\n|\r(?!\n))")
RESPONSE_CODE_REGEX = re.compile(rb"[0-9]{3}(?=[ \t\r\n-])")
PERIOD_REGEX = re.compile(rb"(?m)^\.")
# Reject all C0 controls + DEL; CR/LF/NUL in particular enable injection.
COMMAND_INJECTION_REGEX = re.compile(rb"[\x00-\x1f\x7f]")


def normalize_message_line_endings(message: bytes) -> bytes:
    """
    Convert lone \\r and \\n characters to \\r\\n, and ensure the message
    ends with \\r\\n, matching how it will be transmitted in a DATA command.
    """
    message = LINE_ENDINGS_REGEX.sub(b"\r\n", message)
    if not message.endswith(b"\r\n"):
        message += b"\r\n"

    return message


_T = TypeVar("_T")


def _set_timeout(waiter: "asyncio.Future[Any]") -> None:
    if not waiter.done():
        waiter.set_exception(asyncio.TimeoutError())


async def _wait_for_future(
    loop: asyncio.AbstractEventLoop,
    waiter: "asyncio.Future[_T]",
    timeout: float | None,
) -> _T:
    """
    Await a future with an optional timeout.

    Unlike ``asyncio.wait_for``, the future is awaited directly from the
    current task, so the number of event loop iterations needed to observe its
    result is the same on every supported Python version. On Python < 3.12,
    ``wait_for`` goes through an intermediate waiter (and a separate task for
    coroutines), which adds iterations and makes timing differ by version.
    """
    if timeout is None:
        return await waiter

    timer = loop.call_later(timeout, _set_timeout, waiter)
    try:
        return await waiter
    finally:
        timer.cancel()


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
            self._loop = asyncio.get_event_loop()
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
            await _wait_for_future(self._loop, waiter, timeout)
        finally:
            self._drain_waiters.remove(waiter)

    def _get_close_waiter(self, stream: asyncio.StreamWriter) -> "asyncio.Future[None]":
        raise NotImplementedError


class SMTPProtocol(FlowControlMixin, asyncio.BaseProtocol):
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop | None = None,
        connection_lost_callback: Callable[["SMTPProtocol"], None] | None = None,
    ) -> None:
        super().__init__(loop=loop)
        self._over_ssl = False
        self._buffer = bytearray()
        self._response_waiter: asyncio.Future[SMTPResponse] | None = None
        # True only while a command is actually awaiting a response. Used to
        # discard unsolicited data that arrives between commands, which would
        # otherwise be stored on the (freshly created) waiter and mis-paired
        # with the next command's response.
        self._response_pending = False

        self.transport: asyncio.BaseTransport | None = None
        self._command_lock: asyncio.Lock | None = None
        self._closed_future: "asyncio.Future[None]" = self._loop.create_future()
        self._quit_sent = False
        self._connection_lost_callback = connection_lost_callback

    def _get_close_waiter(self, stream: asyncio.StreamWriter) -> "asyncio.Future[None]":
        return self._closed_future

    @property
    def is_connected(self) -> bool:
        """
        Check if our transport is still connected.
        """
        return bool(self.transport is not None and not self.transport.is_closing())

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast(asyncio.Transport, transport)
        self._over_ssl = transport.get_extra_info("sslcontext") is not None
        self._response_waiter = self._loop.create_future()
        self._command_lock = asyncio.Lock()
        self._quit_sent = False
        # The server's greeting is expected immediately after connecting, and
        # may arrive before read_response() is awaited, so arm the flag now.
        self._response_pending = True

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

        # Resolve the close waiter handed out by _get_close_waiter, so that
        # asyncio.StreamWriter.wait_closed() returns once the connection is gone.
        if not self._closed_future.done():
            if exc is None:
                self._closed_future.set_result(None)
            else:
                self._set_response_exception(self._closed_future, exc)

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

        if len(self._buffer) > MAX_RESPONSE_LENGTH:
            self._fail_response(
                self._response_waiter,
                SMTPResponseException(
                    SMTPStatus.invalid_response.value, "Response too long"
                ),
            )
            return

        # If we got an obvious partial message, don't try to parse the buffer
        last_linebreak = data.rfind(b"\n")
        if (
            last_linebreak == -1
            or data[last_linebreak + 3 : last_linebreak + 4] == b"-"
        ):
            return

        try:
            response = self._read_response_from_buffer()
        except Exception as exc:
            self._fail_response(self._response_waiter, exc)
        else:
            if response is not None:
                self._response_waiter.set_result(response)

    def _fail_response(
        self, waiter: "asyncio.Future[SMTPResponse]", exc: BaseException
    ) -> None:
        """
        Fail the pending response with a framing error and drop the connection.

        Once a reply cannot be parsed we no longer know where the next one
        starts, so the connection cannot be reused safely.
        """
        del self._buffer[:]
        self._set_response_exception(waiter, exc)
        if self.transport is not None and not self.transport.is_closing():
            self.transport.close()

    def eof_received(self) -> bool:
        exc = SMTPServerDisconnected("Unexpected EOF received")
        if self._response_waiter and not self._response_waiter.done():
            self._set_response_exception(self._response_waiter, exc)

        # Returning false closes the transport
        return False

    def _set_response_exception(
        self, waiter: "asyncio.Future[Any]", exc: BaseException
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
        code = -1
        message_lines: list[bytes] = []
        offset = 0
        message_complete = False

        while True:
            line_end_index = self._buffer.find(b"\n", offset)
            if line_end_index == -1:
                break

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

            code = int(code_match[0])
            offset += len(line)
            message_lines.append(line[4:].strip(b" \t\r\n"))
            if line[3:4] != b"-":
                message_complete = True
                break

        if message_complete:
            response = SMTPResponse(
                code, b"\n".join(message_lines).decode("utf-8", "surrogateescape")
            )
            # Commands aren't pipelined, so anything left over is unsolicited
            del self._buffer[:]
            return response
        else:
            return None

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
            result = await _wait_for_future(self._loop, self._response_waiter, timeout)
        except (TimeoutError, asyncio.TimeoutError) as exc:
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

    async def _read_response_or_close(
        self, timeout: float | None = None
    ) -> SMTPResponse:
        """
        Read a response to a command already written. If cancelled while
        waiting, close the transport: the reply is still in flight, and would
        otherwise be paired with the next command sent.
        """
        try:
            return await self.read_response(timeout=timeout)
        except asyncio.CancelledError:
            if self.transport is not None:
                self.transport.close()
            raise

    async def _write_and_drain(self, data: bytes, timeout: float | None) -> None:
        """
        Write data and wait for the transport to accept it. If cancelled while
        waiting, close the transport, as a partial message has been sent.
        """
        self.write(data)
        try:
            await self._drain_helper(timeout)
        except (TimeoutError, asyncio.TimeoutError) as exc:
            raise SMTPTimeoutError("Timed out while sending message data") from exc
        except OSError as exc:
            raise SMTPServerDisconnected("Connection lost") from exc
        except asyncio.CancelledError:
            if self.transport is not None:
                self.transport.close()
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
            self.write(command)

            if command == b"QUIT\r\n":
                self._quit_sent = True

            response = await self._read_response_or_close(timeout=timeout)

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
        message = PERIOD_REGEX.sub(b"..", message)
        message += b".\r\n"

        async with self._command_lock:
            # Mark a reply as expected before each send (see execute_command).
            self._response_pending = True
            self.write(b"DATA\r\n")
            start_response = await self._read_response_or_close(timeout=timeout)
            if start_response.code != SMTPStatus.start_input:
                raise SMTPDataError(start_response.code, start_response.message)

            self._response_pending = True
            # Chunk the message and apply write backpressure, so the reply
            # timeout only starts once the whole message has been handed off,
            # and the timeout bounds inactivity rather than total upload time.
            view = memoryview(message)
            try:
                for start in range(0, len(view), DATA_CHUNK_SIZE):
                    chunk = bytes(view[start : start + DATA_CHUNK_SIZE])
                    await self._write_and_drain(chunk, timeout)
            except SMTPServerDisconnected as exc:
                # The server may have refused the message and disconnected
                # without reading all of it; if so, raise its reply instead.
                if self._response_waiter is not None and self._response_waiter.done():
                    response = await self.read_response()
                    if response.code != SMTPStatus.completed:
                        raise SMTPDataError(response.code, response.message) from exc
                raise
            response = await self._read_response_or_close(timeout=timeout)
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
            response = await self._read_response_or_close(timeout=timeout)
            if response.code != SMTPStatus.ready:
                raise SMTPResponseException(response.code, response.message)

            # Check for disconnect after response
            if self.transport is None or self.transport.is_closing():
                raise SMTPServerDisconnected("Connection lost")

            # STARTTLS injection defense (RFC 3207 section 4.2): a compliant
            # server sends nothing after its 220 reply until TLS is negotiated.
            # Any bytes still buffered here are plaintext a MITM may have
            # injected; discard them so they cannot be misread as part of the
            # encrypted session once the handshake completes.
            del self._buffer[:]

            try:
                tls_transport = await self._loop.start_tls(
                    cast(asyncio.WriteTransport, self.transport),
                    self,
                    tls_context,
                    server_side=False,
                    server_hostname=server_hostname,
                    ssl_handshake_timeout=timeout,
                )
            except (TimeoutError, asyncio.TimeoutError) as exc:
                raise SMTPTimeoutError("Timed out while upgrading transport") from exc
            # SSLProtocol only raises ConnectionAbortedError on timeout
            except ConnectionAbortedError as exc:
                raise SMTPTimeoutError(
                    "Connection aborted while upgrading transport"
                ) from exc
            except ssl.SSLError as exc:
                raise SMTPConnectError(
                    f"Error upgrading connection to TLS: {exc}"
                ) from exc
            except ConnectionError as exc:
                raise SMTPServerDisconnected(
                    "Connection reset while upgrading transport"
                ) from exc

            self.transport = tls_transport
            self._over_ssl = True

        return response
