"""
In-memory driver for testing SMTPProtocol without a server.
"""

import asyncio

from aiosmtplib.protocol import SMTPProtocol


class FakeTransport(asyncio.Transport):
    """
    Records writes. If ``pause_writes`` is set, pauses the protocol after every
    message write, until resumed by hand.
    """

    def __init__(self, protocol: SMTPProtocol) -> None:
        super().__init__()
        self.protocol = protocol
        self.pause_writes = False
        self.writes: list[bytes] = []
        self.written = asyncio.Event()
        self.closed = False
        self.aborted = False

    def write(self, data: bytes) -> None:  # type: ignore[override]
        self.writes.append(data)
        self.written.set()
        if self.pause_writes and data != b"DATA\r\n":
            self.protocol.pause_writing()

    def close(self) -> None:
        self.closed = True

    def abort(self) -> None:
        self.closed = True
        self.aborted = True

    def is_closing(self) -> bool:
        return self.closed


class ProtocolDriver:
    def __init__(self) -> None:
        self.protocol = SMTPProtocol()
        self.transport = FakeTransport(self.protocol)
        self.protocol.connection_made(self.transport)

    def feed(self, data: bytes) -> None:
        self.protocol.data_received(data)

    async def wait_for_writes(self, count: int) -> None:
        """Wait until ``count`` writes in total have been made."""
        async with asyncio.timeout(1.0):
            while len(self.transport.writes) < count:
                self.transport.written.clear()
                await self.transport.written.wait()
