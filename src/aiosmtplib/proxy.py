"""
HAProxy PROXY protocol header encoding and validation.

Supports protocol versions 1 (text) and 2 (binary), per the spec at
https://www.haproxy.org/download/1.8/doc/proxy-protocol.txt.
"""

import ipaddress
import struct
from ipaddress import IPv4Address, IPv6Address
from typing import TypeGuard, cast

from .typing import ProxyAddress


__all__ = (
    "encode_proxy_header_v1",
    "encode_proxy_header_v2",
    "resolve_proxy_header",
    "validate_proxy_header",
)


_V1_PREFIX = b"PROXY "
_V1_MAX_LENGTH = 107

_V2_SIGNATURE = b"\r\n\r\n\x00\r\nQUIT\n"
_V2_HEADER_LENGTH = 16
_V2_VERSION_MASK = 0xF0
_V2_VERSION = 0x20
_V2_CMD_MASK = 0x0F
_V2_CMD_LOCAL = 0x00
_V2_CMD_PROXY = 0x01
_V2_AF_UNSPEC = 0x00
_V2_AF_INET = 0x10
_V2_AF_INET6 = 0x20
_V2_TRANSPORT_STREAM = 0x01
_V2_MAX_PAYLOAD_LENGTH = 65535


def _is_strict_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_endpoint(
    address: object, label: str
) -> tuple[IPv4Address | IPv6Address, int]:
    if not isinstance(address, tuple):
        raise ValueError(
            f"{label} must be an (address, port) 2-tuple or IPv6 4-tuple, "
            f"got {address!r}"
        )
    items = cast(tuple[object, ...], address)
    if len(items) not in (2, 4):
        raise ValueError(
            f"{label} must be an (address, port) 2-tuple or IPv6 4-tuple, "
            f"got {address!r}"
        )

    host = items[0]
    port = items[1]

    if isinstance(host, str):
        ip = ipaddress.ip_address(host)
    elif isinstance(host, (IPv4Address, IPv6Address)) and type(host) in (
        IPv4Address,
        IPv6Address,
    ):
        ip = host
    else:
        raise ValueError(f"Invalid {label} IP address: {host!r}")

    if len(items) == 4:
        if not isinstance(ip, IPv6Address):
            raise ValueError(f"{label} 4-tuple address is only valid for IPv6")
        if not (_is_strict_int(items[2]) and _is_strict_int(items[3])):
            raise ValueError(f"Invalid {label} IPv6 address tuple: {address!r}")

    if isinstance(ip, IPv6Address) and ip.scope_id is not None:
        ip = IPv6Address(ip.packed)

    if not _is_strict_int(port) or not 0 <= port <= 65535:
        raise ValueError(
            f"{label} port must be an integer between 0 and 65535, got {port!r}"
        )

    return ip, port


def _parse_address_pair(
    source: object, destination: object
) -> tuple[
    tuple[IPv4Address | IPv6Address, int], tuple[IPv4Address | IPv6Address, int]
]:
    src = _parse_endpoint(source, "source")
    dst = _parse_endpoint(destination, "destination")
    if type(src[0]) is not type(dst[0]):
        raise ValueError("source and destination must be the same address family")
    return src, dst


def encode_proxy_header_v1(
    source: ProxyAddress | None = None,
    destination: ProxyAddress | None = None,
) -> bytes:
    """
    Encode a version 1 (text) PROXY protocol header.

    With ``source`` and ``destination`` set, encodes a ``PROXY`` line carrying
    the original client and proxy-facing addresses, each an ``(address, port)``
    tuple (or 4-tuple IPv6 socket address). With both omitted, encodes
    ``PROXY UNKNOWN`` for proxy-originated connections such as health checks.
    """
    if source is None and destination is None:
        return b"PROXY UNKNOWN\r\n"
    if source is None or destination is None:
        raise ValueError("source and destination must both be set or both be None")

    (src_ip, src_port), (dst_ip, dst_port) = _parse_address_pair(source, destination)
    proto = "TCP4" if isinstance(src_ip, IPv4Address) else "TCP6"
    return f"PROXY {proto} {src_ip} {dst_ip} {src_port} {dst_port}\r\n".encode("ascii")


def encode_proxy_header_v2(
    source: ProxyAddress | None = None,
    destination: ProxyAddress | None = None,
    *,
    tlvs: bytes = b"",
) -> bytes:
    """
    Encode a version 2 (binary) PROXY protocol header.

    With ``source`` and ``destination`` set, encodes a ``PROXY`` command
    carrying the original client and proxy-facing addresses, each an
    ``(address, port)`` tuple (or 4-tuple IPv6 socket address). With both
    omitted, encodes a ``LOCAL`` command for proxy-originated connections such
    as health checks.

    ``tlvs`` is appended verbatim to the header payload; it must be pre-encoded
    Type-Length-Value bytes per the PROXY protocol v2 specification.
    """
    if type(tlvs) is not bytes:
        raise ValueError("tlvs must be bytes")

    if source is None and destination is None:
        cmd_byte = _V2_VERSION | _V2_CMD_LOCAL
        af_proto_byte = _V2_AF_UNSPEC
        body = tlvs
    elif source is None or destination is None:
        raise ValueError("source and destination must both be set or both be None")
    else:
        (src_ip, src_port), (dst_ip, dst_port) = _parse_address_pair(
            source, destination
        )
        af_byte = _V2_AF_INET if isinstance(src_ip, IPv4Address) else _V2_AF_INET6
        cmd_byte = _V2_VERSION | _V2_CMD_PROXY
        af_proto_byte = af_byte | _V2_TRANSPORT_STREAM
        body = (
            src_ip.packed
            + dst_ip.packed
            + struct.pack("!HH", src_port, dst_port)
            + tlvs
        )

    if len(body) > _V2_MAX_PAYLOAD_LENGTH:
        raise ValueError("PROXY protocol v2 payload exceeds 65535 bytes")

    header = struct.pack("!BBH", cmd_byte, af_proto_byte, len(body))
    return _V2_SIGNATURE + header + body


def validate_proxy_header(header: bytes) -> None:
    """
    Validate that ``header`` is a single well-formed PROXY v1 or v2 frame.
    """
    if header.startswith(_V1_PREFIX):
        line = header[len(_V1_PREFIX) : -2]
        if (
            len(header) > _V1_MAX_LENGTH
            or not header.endswith(b"\r\n")
            or not (
                line == b"UNKNOWN" or line.startswith((b"TCP4 ", b"TCP6 ", b"UNKNOWN "))
            )
            or any(byte < 0x20 or byte > 0x7E for byte in line)
        ):
            raise ValueError("Invalid PROXY protocol v1 header")
        return

    if header.startswith(_V2_SIGNATURE) and len(header) >= _V2_HEADER_LENGTH:
        ver_cmd = header[12]
        payload_length = int.from_bytes(header[14:16], "big")
        if (
            (ver_cmd & _V2_VERSION_MASK) == _V2_VERSION
            and (ver_cmd & _V2_CMD_MASK) in (_V2_CMD_LOCAL, _V2_CMD_PROXY)
            and len(header) == _V2_HEADER_LENGTH + payload_length
        ):
            return

    raise ValueError("Invalid PROXY protocol header")


def resolve_proxy_header(proxy_protocol: object) -> bytes:
    """
    Convert a ``proxy_protocol`` option (either a ``(source, destination)``
    2-tuple or pre-encoded header ``bytes``) into validated wire bytes.
    """
    if isinstance(proxy_protocol, bytes) and type(proxy_protocol) is bytes:
        validate_proxy_header(proxy_protocol)
        return proxy_protocol
    if isinstance(proxy_protocol, tuple):
        items = cast(tuple[object, ...], proxy_protocol)
        if len(items) == 2 and items[0] is not None and items[1] is not None:
            (src_ip, src_port), (dst_ip, dst_port) = _parse_address_pair(
                items[0], items[1]
            )
            return encode_proxy_header_v2((src_ip, src_port), (dst_ip, dst_port))
    raise ValueError(
        "proxy_protocol must be a (source, destination) 2-tuple or header bytes"
    )
