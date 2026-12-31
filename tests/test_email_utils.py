"""
Test message and address parsing/formatting functions.
"""

import email
import email.errors
import sys
from email.header import Header
from email.headerregistry import Address
from email.message import EmailMessage, Message

import pytest
from hypothesis import example, given
from hypothesis.strategies import emails

from aiosmtplib.email import (
    extract_recipients,
    extract_sender,
    flatten_message,
    has_non_ascii_addresses,
    parse_address,
    quote_address,
)


@pytest.mark.parametrize(
    "address, expected_address",
    (
        ('"A.Smith" <asmith+foo@example.com>', "asmith+foo@example.com"),
        ("Pepé Le Pew <pépe@example.com>", "pépe@example.com"),
        ("<a@new.topleveldomain>", "a@new.topleveldomain"),
        ("B. Smith <b@example.com", "b@example.com"),
    ),
    ids=("quotes", "nonascii", "newtld", "missing_end_<"),
)
def test_parse_address_with_display_names(address: str, expected_address: str) -> None:
    parsed_address = parse_address(address)
    assert parsed_address == expected_address


@given(emails())
@example("email@[123.123.123.123]")
@example("_______@example.com")
def test_parse_address(email: str) -> None:
    assert parse_address(email) == email


@pytest.mark.parametrize(
    "address, expected_address",
    (
        ('"A.Smith" <asmith+foo@example.com>', "<asmith+foo@example.com>"),
        ("Pepé Le Pew <pépe@example.com>", "<pépe@example.com>"),
        ("<a@new.topleveldomain>", "<a@new.topleveldomain>"),
        ("email@[123.123.123.123]", "<email@[123.123.123.123]>"),
        ("_______@example.com", "<_______@example.com>"),
        ("B. Smith <b@example.com", "<b@example.com>"),
    ),
    ids=("quotes", "nonascii", "newtld", "ipaddr", "underscores", "missing_end_quote"),
)
def test_quote_address_with_display_names(address: str, expected_address: str) -> None:
    quoted_address = quote_address(address)
    assert quoted_address == expected_address


@given(emails())
@example("email@[123.123.123.123]")
@example("_______@example.com")
def test_quote_address(email: str) -> None:
    assert quote_address(email) == f"<{email}>"


@pytest.mark.parametrize(
    "address",
    (
        "test@example.com> AUTH=<attacker@example.com",
        "test@example.com> NOTIFY=SUCCESS,FAILURE ORCPT=rfc822;<attacker@example.com",
        "test@example.com>\tNOTIFY=SUCCESS",
        "test@example.com>",
        "test@example.com >",
        "test@example.com\r\nRCPT TO:<hijacker@example.com>",
        '"a\\\rb"@',
        "test\x00@example.com",
        "test\x1b@example.com",
        "test\x7f@example.com",
        '"test\x00"@example.com',
    ),
    ids=(
        "auth_param",
        "dsn_params",
        "tab",
        "trailing_>",
        "space_then_>",
        "crlf",
        "quoted_escaped_cr",
        "nul",
        "esc",
        "del",
        "quoted_nul",
    ),
)
def test_parse_address_rejects_injection(address: str) -> None:
    with pytest.raises(ValueError):
        parse_address(address)

    with pytest.raises(ValueError):
        quote_address(address)


@pytest.mark.parametrize(
    "address, expected_address",
    (
        ('"a b"@example.com', '"a b"@example.com'),
        ('"a>b"@example.com', '"a>b"@example.com'),
        ('"a<b"@example.com', '"a<b"@example.com'),
        ('"a\\"b"@example.com', '"a\\"b"@example.com'),
        ('Display Name <"a b"@example.com>', '"a b"@example.com'),
        ("", ""),
    ),
    ids=(
        "quoted_space",
        "quoted_>",
        "quoted_<",
        "quoted_escaped_quote",
        "quoted_with_display_name",
        "empty",
    ),
)
def test_parse_address_allows_quoted_local_part(
    address: str, expected_address: str
) -> None:
    assert parse_address(address) == expected_address
    assert quote_address(address) == f"<{expected_address}>"


def test_flatten_message() -> None:
    message = EmailMessage()
    message["To"] = "bob@example.com"
    message["Subject"] = "Hello, World."
    message["From"] = "alice@example.com"
    message.set_content("This is a test")

    flat_message = flatten_message(message)

    expected_message = b"""To: bob@example.com\r
Subject: Hello, World.\r
From: alice@example.com\r
Content-Type: text/plain; charset="utf-8"\r
Content-Transfer-Encoding: 7bit\r
MIME-Version: 1.0\r
\r
This is a test\r
"""
    assert flat_message == expected_message


@pytest.mark.parametrize(
    "message_class, utf8, cte_type, expected_chunk",
    (
        (Message, False, "7bit", b"=?utf-8?b?w6VsaWNlQGV4YW1wbGUuY29t?="),
        (Message, True, "7bit", b"=?utf-8?b?w6VsaWNlQGV4YW1wbGUuY29t?="),
        (Message, False, "8bit", b"=?utf-8?b?w6VsaWNlQGV4YW1wbGUuY29t?="),
        (Message, True, "8bit", b"=?utf-8?b?w6VsaWNlQGV4YW1wbGUuY29t?="),
        (EmailMessage, False, "7bit", b"=?utf-8?q?=C3=A5lice?="),
        (EmailMessage, True, "7bit", b"\xc3\xa5lice@example.com"),
        (EmailMessage, False, "8bit", b"=?utf-8?q?=C3=A5lice?="),
        (EmailMessage, True, "8bit", b"\xc3\xa5lice@example.com"),
    ),
    ids=(
        "compat32-ascii-7bit",
        "compat32-utf8-7bit",
        "compat32-ascii-8bit",
        "compat32-utf8-8bit",
        "mime-ascii-7bit",
        "mime-utf8-7bit",
        "mime-ascii-8bit",
        "mime-utf8-8bit",
    ),
)
def test_flatten_message_utf8_options(
    message_class: type[EmailMessage] | type[Message],
    utf8: bool,
    cte_type: str,
    expected_chunk: bytes,
) -> None:
    message = message_class()
    message["From"] = "ålice@example.com"

    # Python 3.15+ refuses to flatten a non-ASCII address under a non-UTF8
    # EmailPolicy rather than emitting an invalid encoded-word (gh-122540).
    if message_class is EmailMessage and not utf8 and sys.version_info >= (3, 15):
        with pytest.raises(email.errors.HeaderWriteError):
            flatten_message(message, utf8=utf8, cte_type=cte_type)
        return

    flat_message = flatten_message(message, utf8=utf8, cte_type=cte_type)

    assert expected_chunk in flat_message


@pytest.mark.parametrize(
    "header, value, expected",
    (
        ("Reply-To", "ålice@example.com", True),
        ("Reply-To", "alice@exåmple.com", True),
        ("Reply-To", "bob@example.com, ålice@example.com", True),
        ("Reply-To", "ålice <alice@example.com>", False),
        ("Bcc", "ålice@example.com", False),
        ("Subject", "ålice@example.com", False),
    ),
    ids=("local_part", "domain", "multiple", "display_name", "bcc", "not_address"),
)
def test_has_non_ascii_addresses(header: str, value: str, expected: bool) -> None:
    message = EmailMessage()
    message[header] = value

    assert has_non_ascii_addresses(message) is expected


def test_has_non_ascii_addresses_attached_message() -> None:
    attached = EmailMessage()
    attached["From"] = "ålice@example.com"
    message = EmailMessage()
    message["From"] = "bob@example.com"
    message.add_attachment(attached)

    assert has_non_ascii_addresses(message)


def test_has_non_ascii_addresses_compat32() -> None:
    message = Message()
    message["Reply-To"] = "ålice@example.com"

    assert not has_non_ascii_addresses(message)


@pytest.mark.parametrize("utf8", (False, True))
@pytest.mark.parametrize("cte_type", ("7bit", "8bit"))
def test_flatten_message_uses_message_policy(utf8: bool, cte_type: str) -> None:
    unsubscribe = f"<https://example.com/unsubscribe?token={'a1b2c3d4' * 10}>"
    message = EmailMessage(policy=email.policy.default.clone(max_line_length=998))
    message["List-Unsubscribe"] = unsubscribe
    message.set_content("ålice")

    flat_message = flatten_message(message, utf8=utf8, cte_type=cte_type)

    assert f"List-Unsubscribe: {unsubscribe}\r\n".encode() in flat_message
    assert flat_message.isascii() is (cte_type == "7bit")
    assert flat_message.count(b"\n") == flat_message.count(b"\r\n")


def test_flatten_message_utf8_policy_without_server_support() -> None:
    message = EmailMessage(policy=email.policy.SMTPUTF8)
    message["Subject"] = "ålice"

    assert flatten_message(message).startswith(b"Subject: =?utf-8?")


def test_flatten_message_with_compat32_policy() -> None:
    message = EmailMessage(policy=email.policy.compat32)
    message["Subject"] = "Hello"

    assert flatten_message(message) == b"Subject: Hello\r\n\r\n"


@pytest.mark.parametrize("message_class", (Message, EmailMessage))
def test_flatten_message_does_not_mangle_from_lines(
    message_class: type[EmailMessage] | type[Message],
) -> None:
    message = message_class()
    message.set_payload("Hello\nFrom now on\n")

    assert b"\nFrom now on" in flatten_message(message)


def test_flatten_message_removes_bcc_from_message_text() -> None:
    message = EmailMessage()
    message["Bcc"] = "alice@example.com"

    flat_message = flatten_message(message)

    assert flat_message == b"\r\n"  # empty message


def test_flatten_resent_message() -> None:
    message = EmailMessage()
    message["To"] = "bob@example.com"
    message["Cc"] = "claire@example.com"
    message["Bcc"] = "dustin@example.com"

    message["Subject"] = "Hello, World."
    message["From"] = "alice@example.com"
    message.set_content("This is a test")

    message["Resent-Date"] = "Mon, 20 Nov 2017 21:04:27 -0000"
    message["Resent-To"] = "eliza@example.com"
    message["Resent-Cc"] = "fred@example.com"
    message["Resent-Bcc"] = "gina@example.com"
    message["Resent-Subject"] = "Fwd: Hello, World."
    message["Resent-From"] = "hubert@example.com"

    flat_message = flatten_message(message)

    expected_message = b"""To: bob@example.com\r
Cc: claire@example.com\r
Subject: Hello, World.\r
From: alice@example.com\r
Content-Type: text/plain; charset="utf-8"\r
Content-Transfer-Encoding: 7bit\r
MIME-Version: 1.0\r
Resent-Date: Mon, 20 Nov 2017 21:04:27 -0000\r
Resent-To: eliza@example.com\r
Resent-Cc: fred@example.com\r
Resent-Subject: Fwd: Hello, World.\r
Resent-From: hubert@example.com\r
\r
This is a test\r
"""
    assert flat_message == expected_message


@pytest.mark.parametrize(
    "mime_to_header,mime_cc_header,compat32_to_header,"
    "compat32_cc_header,expected_recipients",
    (
        (
            "Alice Smith <alice@example.com>, hackerman@email.com",
            "Bob <Bob@example.com>",
            "Alice Smith <alice@example.com>, hackerman@email.com",
            "Bob <Bob@example.com>",
            ["alice@example.com", "hackerman@email.com", "Bob@example.com"],
        ),
        (
            Address(display_name="Alice Smith", username="alice", domain="example.com"),
            Address(display_name="Bob", username="Bob", domain="example.com"),
            Header("Alice Smith <alice@example.com>"),
            Header("Bob <Bob@example.com>"),
            ["alice@example.com", "Bob@example.com"],
        ),
        (
            Address(display_name="ålice Smith", username="ålice", domain="example.com"),
            Address(display_name="Bøb", username="Bøb", domain="example.com"),
            Header("ålice Smith <ålice@example.com>"),
            Header("Bøb <Bøb@example.com>"),
            ["ålice@example.com", "Bøb@example.com"],
        ),
        (
            Address(display_name="ålice Smith", username="alice", domain="example.com"),
            Address(display_name="Bøb", username="Bob", domain="example.com"),
            Header("ålice Smith <alice@example.com>"),
            Header("Bøb <Bob@example.com>"),
            ["alice@example.com", "Bob@example.com"],
        ),
    ),
    ids=("str", "ascii", "utf8_address", "utf8_display_name"),
)
def test_extract_recipients(
    mime_to_header: str | Address,
    mime_cc_header: str | Address,
    compat32_to_header: str | Header,
    compat32_cc_header: str | Header,
    expected_recipients: list[str],
) -> None:
    mime_message = EmailMessage()
    mime_message["To"] = mime_to_header
    mime_message["Cc"] = mime_cc_header

    mime_recipients = extract_recipients(mime_message)

    assert mime_recipients == expected_recipients

    compat32_message = Message()
    compat32_message["To"] = compat32_to_header
    compat32_message["Cc"] = compat32_cc_header

    compat32_recipients = extract_recipients(compat32_message)

    assert compat32_recipients == expected_recipients


def _make_header(*parts: tuple[str, str]) -> Header:
    header = Header()
    for text, charset in parts:
        header.append(text, charset)

    return header


@pytest.mark.parametrize(
    "parts, expected_addresses",
    (
        (
            [("ålice", "utf-8"), ("<alice@example.com>", "ascii")],
            ["alice@example.com"],
        ),
        (
            [("eve@example.com", "utf-8"), ("<alice@example.com>", "ascii")],
            ["alice@example.com"],
        ),
        (
            [("eve@example.com, x", "utf-8"), ("<alice@example.com>", "ascii")],
            ["alice@example.com"],
        ),
        (
            [("<eve@example.com>,", "utf-8"), ("<alice@example.com>", "ascii")],
            ["alice@example.com"],
        ),
        (
            [("Alice", "ascii"), ("<alice@example.com>", "ascii")],
            ["alice@example.com"],
        ),
        (
            [
                ("ålice", "utf-8"),
                ("<alice@example.com>,", "ascii"),
                ("Bøb", "iso-8859-1"),
                ("<bob@example.com>", "ascii"),
            ],
            ["alice@example.com", "bob@example.com"],
        ),
    ),
    ids=(
        "utf8_display_name",
        "address_display_name",
        "address_list_display_name",
        "bracketed_display_name",
        "ascii_display_name",
        "multiple_addresses",
    ),
)
def test_extract_addresses_multipart_header(
    parts: list[tuple[str, str]], expected_addresses: list[str]
) -> None:
    message = Message()
    message["From"] = _make_header(*parts)
    message["To"] = _make_header(*parts)

    assert extract_sender(message) == expected_addresses[0]
    assert extract_recipients(message) == expected_addresses


@pytest.mark.parametrize(
    "parts",
    (
        [("ålice", "utf-8"), ("<alice@example.com>", "utf-8")],
        [("ålice <alice@example.com>", "utf-8"), (", bob@example.com", "ascii")],
        [("eve@example.com", "ascii"), ("<alice@example.com>", "ascii")],
    ),
    ids=("encoded_address", "partly_encoded_addresses", "ascii_address_display_name"),
)
def test_extract_recipients_ambiguous_multipart_header(
    parts: list[tuple[str, str]],
) -> None:
    message = Message()
    message["To"] = _make_header(*parts)

    with pytest.raises(ValueError, match="Unable to parse addresses"):
        extract_recipients(message)


@pytest.mark.parametrize("encoding", ("utf-8", "latin-1"))
def test_extract_addresses_raw_non_ascii_header(encoding: str) -> None:
    message = email.message_from_bytes(
        "From: ålice <alice@example.com>\n"
        "To: Bøb <bob@example.com>, claire@example.com\n\n".encode(encoding)
    )

    assert extract_sender(message) == "alice@example.com"
    assert extract_recipients(message) == ["bob@example.com", "claire@example.com"]


def test_extract_recipients_empty_header() -> None:
    message = Message()
    message["To"] = Header()

    assert extract_recipients(message) == []


@pytest.mark.parametrize("header", ("", "undisclosed-recipients:;"))
@pytest.mark.parametrize("header_class", (str, Header))
def test_extract_addresses_no_addresses(
    header_class: type[str] | type[Header], header: str
) -> None:
    message = Message()
    message["From"] = header_class(header)
    message["To"] = header_class(header)
    message["Bcc"] = "alice@example.com"

    assert extract_sender(message) is None
    assert extract_recipients(message) == ["alice@example.com"]


@pytest.mark.parametrize("header", ("alice@example.com,", "Alice <>"))
def test_extract_addresses_unparseable_header(header: str) -> None:
    message = Message()
    message["From"] = header
    message["To"] = header

    with pytest.raises(ValueError, match="Unable to parse addresses"):
        extract_sender(message)

    with pytest.raises(ValueError, match="Unable to parse addresses"):
        extract_recipients(message)


def test_extract_recipients_includes_bcc() -> None:
    message = EmailMessage()
    message["Bcc"] = "alice@example.com"

    recipients = extract_recipients(message)

    assert recipients == [message["Bcc"]]


def test_extract_recipients_invalid_email() -> None:
    message = EmailMessage()
    message["Cc"] = "me"

    recipients = extract_recipients(message)

    assert recipients == ["me"]


def test_extract_recipients_with_iterable_of_strings() -> None:
    message = EmailMessage()
    message["To"] = ("me@example.com", "you")

    recipients = extract_recipients(message)

    assert recipients == ["me@example.com", "you"]


def test_extract_recipients_resent_message() -> None:
    message = EmailMessage()
    message["To"] = "bob@example.com"
    message["Cc"] = "claire@example.com"
    message["Bcc"] = "dustin@example.com"

    message["Resent-Date"] = "Mon, 20 Nov 2017 21:04:27 -0000"
    message["Resent-To"] = "eliza@example.com"
    message["Resent-Cc"] = "fred@example.com"
    message["Resent-Bcc"] = "gina@example.com"

    recipients = extract_recipients(message)

    assert message["Resent-To"] in recipients
    assert message["Resent-Cc"] in recipients
    assert message["Resent-Bcc"] in recipients
    assert message["To"] not in recipients
    assert message["Cc"] not in recipients
    assert message["Bcc"] not in recipients


def test_extract_recipients_valueerror_on_multiple_resent_message() -> None:
    message = EmailMessage()
    message["Resent-Date"] = "Mon, 20 Nov 2016 21:04:27 -0000"
    message["Resent-Date"] = "Mon, 20 Nov 2017 21:04:27 -0000"

    with pytest.raises(ValueError):
        extract_recipients(message)


@pytest.mark.parametrize(
    "mime_header,compat32_header,expected_sender",
    (
        (
            "Alice Smith <alice@example.com>",
            "Alice Smith <alice@example.com>",
            "alice@example.com",
        ),
        (
            Address(display_name="Alice Smith", username="alice", domain="example.com"),
            Header("Alice Smith <alice@example.com>"),
            "alice@example.com",
        ),
        (
            Address(display_name="ålice Smith", username="ålice", domain="example.com"),
            Header("ålice Smith <ålice@example.com>", "utf-8"),
            "ålice@example.com",
        ),
        (
            Address(display_name="ålice Smith", username="alice", domain="example.com"),
            Header("ålice Smith <alice@example.com>", "utf-8"),
            "alice@example.com",
        ),
    ),
    ids=("str", "ascii", "utf8_address", "utf8_display_name"),
)
def test_extract_sender(
    mime_header: str | Address,
    compat32_header: str | Header,
    expected_sender: str,
) -> None:
    mime_message = EmailMessage()
    mime_message["From"] = mime_header

    mime_sender = extract_sender(mime_message)

    assert mime_sender == expected_sender

    compat32_message = Message()
    compat32_message["From"] = compat32_header

    compat32_sender = extract_sender(compat32_message)

    assert compat32_sender == expected_sender


def test_extract_sender_prefers_sender_header() -> None:
    message = EmailMessage()
    message["From"] = "bob@example.com"
    message["Sender"] = "alice@example.com"

    sender = extract_sender(message)

    assert sender != message["From"]
    assert sender == message["Sender"]


def test_extract_sender_resent_message() -> None:
    message = EmailMessage()
    message["From"] = "alice@example.com"

    message["Resent-Date"] = "Mon, 20 Nov 2017 21:04:27 -0000"
    message["Resent-From"] = "hubert@example.com"

    sender = extract_sender(message)

    assert sender == message["Resent-From"]
    assert sender != message["From"]


def test_extract_sender_valueerror_on_multiple_resent_message() -> None:
    message = EmailMessage()
    message["Resent-Date"] = "Mon, 20 Nov 2016 21:04:27 -0000"
    message["Resent-Date"] = "Mon, 20 Nov 2017 21:04:27 -0000"

    with pytest.raises(ValueError):
        extract_sender(message)


def test_extract_sender_empty_address_returns_none() -> None:
    """
    Test that extract_sender returns None when the From header contains no valid addresses.

    If extract_addresses() returns an empty list (e.g., malformed From header),
    extract_sender should return None instead of raising IndexError.
    """
    message = EmailMessage()
    # Use undisclosed-recipients which parses to an empty list
    message["From"] = "undisclosed-recipients:;"

    sender = extract_sender(message)
    assert sender is None


@pytest.mark.parametrize(
    "header",
    (
        "alice@example.com, bob@example.com",
        "alice@example.com,bob@example.com",
        "Alice <alice@example.com>, Bob <bob@example.com>",
        "friends: alice@example.com, bob@example.com;",
    ),
    ids=("spaced", "unspaced", "display_names", "group"),
)
def test_extract_recipients_multiple_addresses_in_header(header: str) -> None:
    message = Message()
    message["To"] = Header(header)

    assert extract_recipients(message) == ["alice@example.com", "bob@example.com"]


@pytest.mark.parametrize(
    "header",
    (
        "alice@example.com,bob@example.com",
        "eve@example.com, ålice <alice@example.com>",
    ),
    ids=("addresses", "address_display_name"),
)
def test_extract_recipients_ambiguous_encoded_header(header: str) -> None:
    """Commas in an encoded header may be part of a display name."""
    message = Message()
    message["To"] = Header(header, "utf-8")

    with pytest.raises(ValueError, match="Unable to parse addresses"):
        extract_recipients(message)


def test_extract_recipients_multipart_unknown_8bit_header() -> None:
    header = Header()
    header.append(b"\xc3\xa5lice", "unknown-8bit")
    header.append(b"<alice@example.com>", "us-ascii")
    message = Message()
    message["To"] = header

    assert extract_recipients(message) == ["alice@example.com"]


def test_extract_recipients_encoded_header_without_addresses() -> None:
    message = Message()
    message["To"] = Header("undisclosed-recipients:;", "utf-8")

    assert extract_recipients(message) == []


def test_extract_recipients_multipart_header_without_addresses() -> None:
    message = Message()
    message["To"] = _make_header(("Undisclösed", "utf-8"), (":;", "us-ascii"))

    assert extract_recipients(message) == []
