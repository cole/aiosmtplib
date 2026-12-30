"""
Pytest fixtures and config.
"""

import asyncio
import email.header
import email.message
import email.mime.multipart
import email.mime.text
import socket
import ssl
import sys
import tempfile
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator, Mapping
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import pytest_asyncio
import trustme
from aiosmtpd.controller import Controller as SMTPDController
from aiosmtpd.smtp import SMTP as SMTPD

from aiosmtplib import SMTP
from aiosmtplib.protocol import SMTPProtocol

from .auth import DummySMTPAuth
from .driver import ProtocolDriver
from .smtpd import RecordingHandler, TestSMTPD


try:
    import uvloop
except ImportError:
    HAS_UVLOOP = False
else:
    HAS_UVLOOP = True


class EchoServerProtocol(asyncio.Protocol):
    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport

    def data_received(self, data: bytes) -> None:
        self.transport.write(data)  # type: ignore


def pytest_addoption(parser: Any) -> None:
    parser.addoption(
        "--event-loop",
        action="store",
        dest="event_loop_type",
        default="asyncio",
        choices=["asyncio", "asyncio-eager", "uvloop"],
        help="event loop to run tests on",
    )
    parser.addoption(
        "--bind-addr",
        action="store",
        default="127.0.0.1",
        help="address to bind on for network tests",
    )


@pytest_asyncio.fixture
async def debug_event_loop() -> AsyncGenerator[asyncio.AbstractEventLoop]:
    event_loop = asyncio.get_running_loop()
    previous_debug = event_loop.get_debug()
    event_loop.set_debug(True)

    yield event_loop

    event_loop.set_debug(previous_debug)


def new_eager_event_loop() -> asyncio.AbstractEventLoop:
    event_loop = asyncio.new_event_loop()
    event_loop.set_task_factory(asyncio.eager_task_factory)
    return event_loop


def pytest_asyncio_loop_factories(
    config: pytest.Config, item: pytest.Item
) -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    event_loop_type = config.getoption("event_loop_type")
    if event_loop_type == "uvloop":
        if not HAS_UVLOOP:
            raise RuntimeError("uvloop not installed.")
        return {"uvloop": uvloop.new_event_loop}
    elif event_loop_type == "asyncio-eager":
        if sys.version_info < (3, 12):
            raise RuntimeError("Eager tasks require Python 3.12+.")
        return {"asyncio-eager": new_eager_event_loop}

    return {"asyncio": asyncio.new_event_loop}


# Session scoped static values #


@pytest.fixture(scope="session")
def bind_address(request: pytest.FixtureRequest) -> str:
    """Server side address for socket binding"""
    return str(request.config.getoption("--bind-addr"))


@pytest.fixture(scope="session")
def hostname(bind_address: str) -> str:
    return bind_address


@pytest.fixture(scope="session")
def recipient_str() -> str:
    return "recipient@example.com"


@pytest.fixture(scope="session")
def sender_str() -> str:
    return "sender@example.com"


@pytest.fixture(scope="session")
def message_str(recipient_str: str, sender_str: str) -> str:
    return (
        "Content-Type: multipart/mixed; "
        'boundary="===============6842273139637972052=="\n'
        "MIME-Version: 1.0\n"
        f"To: {recipient_str}\n"
        f"From: {sender_str}\n"
        "Subject: A message\n\n"
        "--===============6842273139637972052==\n"
        'Content-Type: text/plain; charset="us-ascii"\n'
        "MIME-Version: 1.0\n"
        "Content-Transfer-Encoding: 7bit\n\n"
        "Hello World\n"
        "--===============6842273139637972052==--\n"
    )


@pytest.fixture(scope="session")
def message_bytes(message_str: str) -> bytes:
    return message_str.encode("ascii")


@pytest.fixture(scope="session")
def cert_authority() -> trustme.CA:
    return trustme.CA()


@pytest.fixture(scope="session")
def unknown_cert_authority() -> trustme.CA:
    return trustme.CA()


@pytest.fixture(scope="session")
def valid_server_cert(cert_authority: trustme.CA, hostname: str) -> trustme.LeafCert:
    return cert_authority.issue_cert(hostname)


@pytest.fixture(scope="session")
def valid_client_cert(cert_authority: trustme.CA, hostname: str) -> trustme.LeafCert:
    return cert_authority.issue_cert(f"user@{hostname}")


@pytest.fixture(scope="session")
def unknown_client_cert(
    unknown_cert_authority: trustme.CA, hostname: str
) -> trustme.LeafCert:
    return unknown_cert_authority.issue_cert(f"user@{hostname}")


@pytest.fixture(scope="session")
def client_tls_context(
    cert_authority: trustme.CA, valid_client_cert: trustme.LeafCert
) -> ssl.SSLContext:
    tls_context = ssl.create_default_context()
    cert_authority.configure_trust(tls_context)
    valid_client_cert.configure_cert(tls_context)

    return tls_context


@pytest.fixture(scope="session")
def unknown_client_tls_context(
    unknown_cert_authority: trustme.CA, unknown_client_cert: trustme.LeafCert
) -> ssl.SSLContext:
    tls_context = ssl.create_default_context()
    unknown_cert_authority.configure_trust(tls_context)
    unknown_client_cert.configure_cert(tls_context)

    return tls_context


@pytest.fixture(scope="session")
def server_tls_context(
    cert_authority: trustme.CA, valid_server_cert: trustme.LeafCert
) -> ssl.SSLContext:
    tls_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    cert_authority.configure_trust(tls_context)
    valid_server_cert.configure_cert(tls_context)
    tls_context.verify_mode = ssl.CERT_OPTIONAL

    return tls_context


class CertPaths(NamedTuple):
    ca: str
    valid_cert: str
    valid_key: str
    invalid_cert: str
    invalid_key: str


@pytest.fixture(scope="session")
def cert_paths(
    tmp_path_factory: pytest.TempPathFactory,
    cert_authority: trustme.CA,
    valid_client_cert: trustme.LeafCert,
    unknown_client_cert: trustme.LeafCert,
) -> CertPaths:
    tmp_path = tmp_path_factory.mktemp("certs")
    cert_authority.cert_pem.write_to_path(tmp_path / "ca.pem")
    for pem in valid_client_cert.cert_chain_pems:
        pem.write_to_path(tmp_path / "valid.pem", append=True)
    valid_client_cert.private_key_pem.write_to_path(tmp_path / "valid.key")
    for pem in unknown_client_cert.cert_chain_pems:
        pem.write_to_path(tmp_path / "invalid.pem", append=True)
    unknown_client_cert.private_key_pem.write_to_path(tmp_path / "invalid.key")

    return CertPaths(
        ca=str(tmp_path / "ca.pem"),
        valid_cert=str(tmp_path / "valid.pem"),
        valid_key=str(tmp_path / "valid.key"),
        invalid_cert=str(tmp_path / "invalid.pem"),
        invalid_key=str(tmp_path / "invalid.key"),
    )


@pytest.fixture(scope="session")
def auth_username() -> str:
    return "test"


@pytest.fixture(scope="session")
def auth_password() -> str:
    return "test"


# Auth #


@pytest.fixture(scope="function")
def mock_auth() -> DummySMTPAuth:
    return DummySMTPAuth()


# Messages #


@pytest.fixture(scope="function")
def compat32_message(recipient_str: str, sender_str: str) -> email.message.Message:
    message = email.message.Message()
    message["To"] = email.header.Header(recipient_str)
    message["From"] = email.header.Header(sender_str)
    message["Subject"] = "A message"
    message.set_payload("Hello World")

    return message


@pytest.fixture(scope="function")
def mime_message(
    recipient_str: str, sender_str: str
) -> email.mime.multipart.MIMEMultipart:
    message = email.mime.multipart.MIMEMultipart()
    message["To"] = recipient_str
    message["From"] = sender_str
    message["Subject"] = "A message"
    message.attach(email.mime.text.MIMEText("Hello World"))

    return message


@pytest.fixture(scope="function")
def email_message(recipient_str: str, sender_str: str) -> email.message.EmailMessage:
    message = email.message.EmailMessage()
    message["To"] = recipient_str
    message["From"] = sender_str
    message["Subject"] = "A message"
    message.set_payload("Hello World")

    return message


@pytest.fixture(scope="function")
def message(
    request: pytest.FixtureRequest,
) -> email.message.EmailMessage | email.message.Message | str | bytes:
    """
    Defaults to ``email_message``; parametrize indirectly with the name of any
    message fixture (``email_message``, ``compat32_message``, ``mime_message``,
    ``message_str``, ``message_bytes``) to select another.
    """
    fixture_name = getattr(request, "param", "email_message")
    return request.getfixturevalue(fixture_name)  # type: ignore[no-any-return]


# Server helpers and factories #


@pytest.fixture(scope="function")
def received_messages() -> list[email.message.EmailMessage]:
    return []


@pytest.fixture(scope="function")
def received_commands() -> list[tuple[str, tuple[Any, ...]]]:
    return []


@pytest.fixture(scope="function")
def smtpd_handler(
    received_messages: list[email.message.EmailMessage],
    received_commands: list[tuple[str, tuple[Any, ...]]],
    auth_password: str,
) -> RecordingHandler:
    return RecordingHandler(received_messages, received_commands, auth_password)


@pytest.fixture(scope="session")
def smtpd_auth_callback(
    auth_username: str, auth_password: str
) -> Callable[[str, bytes, bytes], bool]:
    def auth_callback(mechanism: str, username: bytes, password: bytes) -> bool:
        return bool(
            username.decode("utf-8") == auth_username
            and password.decode("utf-8") == auth_password
        )

    return auth_callback


@pytest.fixture(scope="function")
def socket_path() -> Generator[Path]:
    # tmp_path can be too long for AF_UNIX on macOS
    with tempfile.TemporaryDirectory(prefix="aiosmtplib-", dir="/tmp") as tmp_dir:
        yield Path(tmp_dir) / "smtpd.sock"


# Servers #


def _marker_kwargs(request: pytest.FixtureRequest, name: str) -> dict[str, Any]:
    marker = request.node.get_closest_marker(name)
    return dict(marker.kwargs) if marker is not None else {}


async def _close_server(server: asyncio.AbstractServer) -> None:
    server.close()
    if hasattr(server, "close_clients"):
        server.close_clients()
    try:
        await asyncio.wait_for(server.wait_closed(), 0.1)
    except (TimeoutError, RuntimeError):
        if hasattr(server, "abort_clients"):
            server.abort_clients()


@pytest.fixture(scope="function")
def smtpd_options(request: pytest.FixtureRequest) -> dict[str, Any]:
    """Keyword arguments from the ``smtpd_options`` marker, if any."""
    return _marker_kwargs(request, "smtpd_options")


@pytest.fixture(scope="function")
def smtpd_factory(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    hostname: str,
    smtpd_handler: RecordingHandler,
    smtpd_options: dict[str, Any],
    server_tls_context: ssl.SSLContext,
    smtpd_auth_callback: Callable[[str, bytes, bytes], bool],
) -> Callable[[], SMTPD]:
    for attr, mock_fn in _marker_kwargs(request, "smtpd_mocks").items():
        monkeypatch.setattr(TestSMTPD, attr, mock_fn)

    smtpd_tls_context = (
        server_tls_context
        if smtpd_options.get("starttls", True) or smtpd_options.get("tls", False)
        else None
    )

    def factory() -> SMTPD:
        return TestSMTPD(
            smtpd_handler,
            hostname=hostname,
            enable_SMTPUTF8=smtpd_options.get("smtputf8", False),
            decode_data=smtpd_options.get("7bit", False),
            tls_context=smtpd_tls_context,
            auth_callback=smtpd_auth_callback,
            proxy_protocol_timeout=smtpd_options.get("proxy_protocol_timeout"),
        )

    return factory


@pytest_asyncio.fixture(scope="function")
async def smtpd_server(
    bind_address: str,
    smtpd_options: dict[str, Any],
    server_tls_context: ssl.SSLContext,
    smtpd_factory: Callable[[], SMTPD],
) -> AsyncGenerator[asyncio.AbstractServer]:
    event_loop = asyncio.get_running_loop()
    server = await event_loop.create_server(
        smtpd_factory,
        host=bind_address,
        port=0,
        family=socket.AF_INET,
        ssl=server_tls_context if smtpd_options.get("tls", False) else None,
    )

    yield server

    await _close_server(server)


@pytest_asyncio.fixture(scope="function")
async def echo_server(bind_address: str) -> AsyncGenerator[asyncio.AbstractServer]:
    event_loop = asyncio.get_running_loop()
    server = await event_loop.create_server(
        EchoServerProtocol, host=bind_address, port=0, family=socket.AF_INET
    )

    yield server

    await _close_server(server)


@pytest_asyncio.fixture(scope="function")
async def smtpd_server_socket_path(
    socket_path: str | bytes | Path,
    smtpd_options: dict[str, Any],
    server_tls_context: ssl.SSLContext,
    smtpd_factory: Callable[[], SMTPD],
) -> AsyncGenerator[asyncio.AbstractServer]:
    event_loop = asyncio.get_running_loop()
    server = await event_loop.create_unix_server(
        smtpd_factory,
        path=socket_path,  # type: ignore
        ssl=server_tls_context if smtpd_options.get("tls", False) else None,
    )

    yield server

    await _close_server(server)


@pytest.fixture(scope="function")
def smtpd_controller(
    bind_address: str,
    unused_tcp_port: int,
    smtpd_handler: RecordingHandler,
) -> Generator[SMTPDController, None, None]:
    controller = SMTPDController(
        smtpd_handler, hostname=bind_address, port=unused_tcp_port
    )
    controller.start()

    yield controller

    controller.stop()


ClientConnectedCallback = Callable[
    [asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]
]
ConnectProtocol = Callable[[ClientConnectedCallback], Awaitable[SMTPProtocol]]


@pytest_asyncio.fixture(scope="function")
async def connect_protocol(
    bind_address: str, hostname: str
) -> AsyncGenerator[ConnectProtocol]:
    """
    Start a throwaway stream server driven by the given callback and connect a
    raw SMTPProtocol to it. Servers and streams are closed on teardown.
    """
    servers: list[asyncio.AbstractServer] = []
    transports: list[asyncio.BaseTransport] = []
    writers: list[asyncio.StreamWriter] = []

    async def _connect(client_connected: ClientConnectedCallback) -> SMTPProtocol:
        async def _handler(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            writers.append(writer)
            try:
                await client_connected(reader, writer)
            except OSError:
                pass

        server = await asyncio.start_server(
            _handler, host=bind_address, port=0, family=socket.AF_INET
        )
        servers.append(server)
        port = server.sockets[0].getsockname()[1]

        event_loop = asyncio.get_running_loop()
        transport, protocol = await asyncio.wait_for(
            event_loop.create_connection(SMTPProtocol, host=hostname, port=port),
            timeout=1.0,
        )
        transports.append(transport)
        return protocol

    yield _connect

    for transport in transports:
        transport.close()
    for writer in writers:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), 0.1)
        except (OSError, TimeoutError):
            pass
    for server in servers:
        await _close_server(server)


@pytest_asyncio.fixture(scope="function")
async def driver() -> ProtocolDriver:
    return ProtocolDriver()


# Running server ports #


@pytest.fixture(scope="function")
def smtpd_server_port(smtpd_server: asyncio.Server) -> int:
    return int(smtpd_server.sockets[0].getsockname()[1])


@pytest.fixture(scope="function")
def echo_server_port(echo_server: asyncio.Server) -> int:
    return int(echo_server.sockets[0].getsockname()[1])


@pytest.fixture(scope="function")
def smtpd_server_threaded_port(smtpd_controller: SMTPDController) -> int:
    port: int = smtpd_controller.port
    return port


# SMTP Clients #


@pytest.fixture(scope="function")
def smtp_client(
    request: pytest.FixtureRequest,
    hostname: str,
    smtpd_server_port: int,
    client_tls_context: ssl.SSLContext,
) -> SMTP:
    smtp_client_options = _marker_kwargs(request, "smtp_client_options")
    smtp_client_options.setdefault("tls_context", client_tls_context)
    smtp_client_options.setdefault("start_tls", False)

    return SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        timeout=1.0,
        **smtp_client_options,
    )


@pytest.fixture(scope="function")
def smtp_client_threaded(
    hostname: str, smtpd_server_threaded_port: int, client_tls_context: ssl.SSLContext
) -> SMTP:
    return SMTP(
        hostname=hostname,
        port=smtpd_server_threaded_port,
        timeout=1.0,
        start_tls=False,
        tls_context=client_tls_context,
    )
