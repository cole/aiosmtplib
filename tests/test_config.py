"""
Tests covering SMTP configuration options.
"""

import socket
import ssl
from typing import Any

import pytest

from aiosmtplib import SMTP, SMTPConnectError, SMTPConnectTimeoutError

from .conftest import CertPaths


@pytest.mark.parametrize(
    "client_cert, client_key",
    (("foo.crt", None), (None, "foo.key")),
    ids=("client_cert", "client_key"),
)
async def test_tls_context_and_cert_raises(
    client_tls_context: ssl.SSLContext,
    client_cert: str | None,
    client_key: str | None,
) -> None:
    with pytest.raises(ValueError):
        SMTP(
            use_tls=True,
            client_cert=client_cert,
            client_key=client_key,
            tls_context=client_tls_context,
        )


async def test_tls_context_and_cert_to_connect_raises(
    client_tls_context: ssl.SSLContext,
) -> None:
    client = SMTP(use_tls=True, tls_context=client_tls_context)

    with pytest.raises(ValueError):
        await client.connect(client_cert="foo.crt")


async def test_tls_context_and_cert_to_starttls_raises(
    smtp_client: SMTP, client_tls_context: ssl.SSLContext
) -> None:
    async with smtp_client:
        with pytest.raises(ValueError):
            await smtp_client.starttls(
                client_cert="test.cert", tls_context=client_tls_context
            )


async def test_use_tls_and_start_tls_raises() -> None:
    with pytest.raises(ValueError):
        SMTP(use_tls=True, start_tls=True)


async def test_use_tls_and_start_tls_to_connect_raises() -> None:
    client = SMTP(use_tls=True)

    with pytest.raises(ValueError):
        await client.connect(start_tls=True)


async def test_socket_and_port_raises() -> None:
    with pytest.raises(ValueError):
        SMTP(port=1, sock=socket.socket(socket.AF_INET))


async def test_socket_and_socket_path_raises() -> None:
    with pytest.raises(ValueError):
        SMTP(socket_path="/tmp/test", sock=socket.socket(socket.AF_INET))


async def test_tls_socket_with_no_hostname_raises() -> None:
    with pytest.raises(ValueError):
        SMTP(hostname=None, sock=socket.socket(socket.AF_INET), use_tls=True)


@pytest.mark.parametrize("socket_path", ("/tmp/test", "", b""))
async def test_tls_socket_path_with_no_hostname_raises(
    socket_path: str | bytes,
) -> None:
    with pytest.raises(ValueError):
        SMTP(hostname=None, socket_path=socket_path, use_tls=True)


@pytest.mark.parametrize("socket_path", ("/tmp/test", "", b""))
async def test_port_and_socket_path_raises(socket_path: str | bytes) -> None:
    with pytest.raises(ValueError):
        SMTP(port=1, socket_path=socket_path)


async def test_config_via_connect_kwargs(
    bind_address: str, unused_tcp_port: int, hostname: str, smtpd_server_port: int
) -> None:
    client = SMTP(
        hostname="",
        use_tls=True,
        start_tls=None,
        port=smtpd_server_port + 1,
        local_hostname="example.com",
    )

    local_hostname = "smtp.example.com"
    source_address = (bind_address, unused_tcp_port)
    await client.connect(
        hostname=hostname,
        port=smtpd_server_port,
        use_tls=False,
        start_tls=False,
        local_hostname=local_hostname,
        source_address=source_address,
    )
    assert client.is_connected

    assert client.hostname == hostname
    assert client.port == smtpd_server_port
    assert client.use_tls is False
    assert client.local_hostname == local_hostname
    assert client.source_address == source_address
    assert client._start_tls_on_connect is False

    await client.quit()


@pytest.mark.parametrize(
    "use_tls,start_tls,expected_port",
    [(False, False, 25), (True, False, 465), (False, True, 587)],
    ids=["plaintext", "tls", "starttls"],
)
async def test_default_port_on_connect(
    bind_address: str,
    use_tls: bool,
    start_tls: bool,
    expected_port: int,
) -> None:
    client = SMTP()

    # Nothing listens on the default ports; the error names the port tried.
    with pytest.raises(
        (SMTPConnectError, SMTPConnectTimeoutError), match=f"port {expected_port}"
    ):
        await client.connect(
            hostname=bind_address, use_tls=use_tls, start_tls=start_tls, timeout=0.5
        )

    assert client.port is None


async def test_default_hostname_on_connect() -> None:
    client = SMTP()

    # No hostname configured; the client defaults to localhost for the attempt.
    with pytest.raises((SMTPConnectError, SMTPConnectTimeoutError), match="localhost"):
        await client.connect(timeout=0.5)

    assert client.hostname is None


async def test_connect_hostname_takes_precedence(
    hostname: str, smtpd_server_port: int
) -> None:
    client = SMTP(hostname="example.com", port=smtpd_server_port, start_tls=False)
    await client.connect(hostname=hostname)

    assert client.hostname == hostname

    await client.quit()


async def test_connect_port_takes_precedence(
    hostname: str, smtpd_server_port: int
) -> None:
    client = SMTP(hostname=hostname, port=17, start_tls=False)
    await client.connect(port=smtpd_server_port)

    assert client.port == smtpd_server_port

    await client.quit()


async def test_connect_timeout_is_reverted(
    hostname: str, smtpd_server_port: int
) -> None:
    client = SMTP(
        hostname=hostname, port=smtpd_server_port, timeout=0.66, start_tls=False
    )
    await client.connect(timeout=0.99)

    assert client.timeout == 0.66

    await client.quit()


async def test_connect_source_address_takes_precedence(
    bind_address: str,
    unused_tcp_port: int,
    hostname: str,
    smtpd_server_port: int,
) -> None:
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        start_tls=False,
        source_address=("example.com", 444),
    )
    await client.connect(source_address=(bind_address, unused_tcp_port))

    assert client.source_address == (bind_address, unused_tcp_port)

    await client.quit()


async def test_connect_local_hostname_takes_precedence(
    hostname: str,
    smtpd_server_port: int,
) -> None:
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        start_tls=False,
        local_hostname="foo.com",
    )
    await client.connect(local_hostname="example.com")

    assert client.local_hostname == "example.com"

    await client.quit()


async def test_connect_use_tls_takes_precedence(
    hostname: str,
    smtpd_server_port: int,
    client_tls_context: ssl.SSLContext,
) -> None:
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        use_tls=True,
        tls_context=client_tls_context,
    )

    await client.connect(use_tls=False)

    assert client.use_tls is False

    await client.quit()


async def test_connect_validate_certs_takes_precedence(
    hostname: str,
    smtpd_server_port: int,
    client_tls_context: ssl.SSLContext,
) -> None:
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        validate_certs=False,
        tls_context=client_tls_context,
    )

    await client.connect(validate_certs=True)

    assert client.validate_certs is True

    await client.quit()


async def test_connect_certificate_options_take_precedence(
    hostname: str, smtpd_server_port: int
) -> None:
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        client_cert="test",
        client_key="test",
        cert_bundle="test",
        start_tls=False,
    )

    await client.connect(client_cert=None, client_key=None, cert_bundle=None)

    assert client.client_cert is None
    assert client.client_key is None
    assert client.cert_bundle is None

    await client.quit()


async def test_connect_tls_context_option_takes_precedence(
    hostname: str,
    smtpd_server_port: int,
    client_tls_context: ssl.SSLContext,
    server_tls_context: ssl.SSLContext,
) -> None:
    client = SMTP(
        hostname=hostname, port=smtpd_server_port, tls_context=server_tls_context
    )

    await client.connect(tls_context=client_tls_context)

    assert client.tls_context is client_tls_context

    await client.quit()


async def test_starttls_certificate_options_take_precedence(
    hostname: str,
    smtpd_server_port: int,
    cert_paths: CertPaths,
) -> None:
    client = SMTP(
        hostname=hostname,
        port=smtpd_server_port,
        start_tls=False,
        validate_certs=False,
        client_cert="test1",
        client_key="test1",
        cert_bundle="test1",
    )

    await client.connect(
        validate_certs=False,
        client_cert="test2",
        client_key="test2",
        cert_bundle="test2",
    )

    await client.starttls(
        client_cert=cert_paths.valid_cert,
        client_key=cert_paths.valid_key,
        cert_bundle=cert_paths.ca,
        validate_certs=True,
    )

    assert client.client_cert == cert_paths.valid_cert
    assert client.client_key == cert_paths.valid_key
    assert client.cert_bundle == cert_paths.ca
    assert client.validate_certs is True

    await client.quit()


async def test_hostname_newline_raises_error() -> None:
    with pytest.raises(ValueError):
        SMTP(hostname="localhost\r\n")


async def test_local_hostname_newline_raises_error() -> None:
    with pytest.raises(ValueError):
        SMTP(
            hostname="localhost",
            local_hostname="localhost\r\nRCPT TO: <hacker@hackers.org>",
        )


@pytest.mark.parametrize(
    "local_hostname",
    [
        "me.example.com XCLIENT ADDR=1.2.3.4",
        "me.example.com\tXCLIENT ADDR=1.2.3.4",
        "me.example.com\x00",
        "",
        "   ",
    ],
    ids=["space", "tab", "nul", "empty", "whitespace_only"],
)
async def test_local_hostname_whitespace_raises_error(local_hostname: str) -> None:
    with pytest.raises(ValueError):
        SMTP(hostname="localhost", local_hostname=local_hostname)


async def test_local_hostname_surrounding_whitespace_is_stripped() -> None:
    client = SMTP(hostname="localhost", local_hostname="  me.example.com\t")

    assert client.local_hostname == "me.example.com"


async def test_connect_local_hostname_whitespace_raises_error(
    hostname: str, smtpd_server_port: int
) -> None:
    client = SMTP(hostname=hostname, port=smtpd_server_port)

    with pytest.raises(ValueError):
        await client.connect(local_hostname="me.example.com XCLIENT ADDR=1.2.3.4")


async def test_starttls_invalid_config_raises_before_ehlo(
    smtp_client: SMTP,
    client_tls_context: ssl.SSLContext,
    received_commands: list[tuple[str, tuple[Any, ...]]],
) -> None:
    async with smtp_client:
        with pytest.raises(ValueError):
            await smtp_client.starttls(
                client_cert="test.cert", tls_context=client_tls_context
            )

        assert smtp_client.is_ehlo_or_helo_needed
        assert not any(command == "EHLO" for command, _ in received_commands)


async def test_connect_invalid_config_is_not_saved(smtp_client: SMTP) -> None:
    with pytest.raises(ValueError):
        await smtp_client.connect(
            hostname="invalid.example.com", use_tls=True, start_tls=True
        )

    await smtp_client.connect()

    assert smtp_client.is_connected
    assert not smtp_client.use_tls

    await smtp_client.quit()


async def test_starttls_invalid_config_is_not_saved(smtp_client: SMTP) -> None:
    async with smtp_client:
        with pytest.raises(ValueError):
            await smtp_client.starttls(client_cert="test.cert")

        await smtp_client.starttls()

        assert smtp_client.client_cert is None
