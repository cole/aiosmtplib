"""
Email message and address formatting/parsing functions.
"""

import copy
import email.generator
import email.header
import email.headerregistry
import email.message
import email.policy
import email.utils
import io
import re
from collections.abc import Iterable
from typing import cast


__all__ = (
    "extract_recipients",
    "extract_sender",
    "flatten_message",
    "has_non_ascii_addresses",
    "parse_address",
    "quote_address",
)


# Characters that would end the address on an SMTP command line (or start a
# new command), and so can't appear in a mailbox outside of a quoted-string
# local part. Whitespace here includes CR/LF, so this also serves as a first
# line of defence against command injection.
ADDRESS_INJECTION_REGEX = re.compile(r'[\s\x00-\x1f\x7f<>"]')
QUOTED_LOCAL_PART_REGEX = re.compile(r'^"(?:[^"\\\x00-\x1f\x7f]|\\[^\x00-\x1f\x7f])*"')
# Blank, or a group with no members (e.g. "undisclosed-recipients:;")
NO_ADDRESSES_REGEX = re.compile(r'\s*(?:[^:;,<>@"]*:\s*;\s*)?')
# Stands in for the encoded parts of a header when parsing addresses
ENCODED_TEXT_PLACEHOLDER = "=?encoded?="


def _validate_address(address: str) -> None:
    """
    Reject addresses that can't be safely placed on an SMTP command line.

    ``email.utils.parseaddr`` is lenient, and will pass through strings that
    contain whitespace or angle brackets; if we sent those as-is, a caller
    supplied address could smuggle extra ESMTP parameters (or commands) into
    the MAIL, RCPT, VRFY and EXPN commands.
    """
    # A quoted-string local part may legitimately contain these characters
    unquoted_address = QUOTED_LOCAL_PART_REGEX.sub("", address, count=1)
    if ADDRESS_INJECTION_REGEX.search(unquoted_address):
        raise ValueError(
            f"Address {address!r} contains characters not permitted in an SMTP mailbox"
        )


def parse_address(address: str) -> str:
    """
    Parse an email address, falling back to the raw string given.

    :raises ValueError: if the parsed address contains characters that
        can't safely be sent on an SMTP command line.
    """
    _, parsed_address = email.utils.parseaddr(address)
    parsed_address = parsed_address or address.strip()

    _validate_address(parsed_address)

    return parsed_address


def quote_address(address: str) -> str:
    """
    Quote a subset of the email addresses defined by RFC 821.
    """
    parsed_address = parse_address(address)
    return f"<{parsed_address}>"


def flatten_message(
    message: email.message.EmailMessage | email.message.Message,
    /,
    *,
    utf8: bool = False,
    cte_type: str = "8bit",
) -> bytes:
    # Make a local copy so we can delete the bcc headers.
    message_copy = copy.copy(message)
    del message_copy["Bcc"]
    del message_copy["Resent-Bcc"]

    with io.BytesIO() as messageio:
        if isinstance(message_copy, email.message.EmailMessage):
            policy = message_copy.policy
            if not isinstance(policy, email.policy.EmailPolicy):
                policy = email.policy.SMTP
            # Keep the message's own settings (e.g. max_line_length), apart from
            # those that depend on the server
            policy = policy.clone(linesep="\r\n", utf8=utf8, cte_type=cte_type)

            generator = email.generator.BytesGenerator(messageio, policy=policy)
            generator.flatten(message_copy)
        else:
            # Old message class, Compat32 policy. Compat32 cannot use UTF8
            # Mypy can't handle message unions, so just use different vars
            compat_policy = email.policy.compat32
            if cte_type != "8bit":
                compat_policy = compat_policy.clone(cte_type=cte_type)

            compat_generator = email.generator.BytesGenerator(
                messageio, mangle_from_=False, policy=compat_policy
            )
            compat_generator.flatten(message_copy)

        flat_message = messageio.getvalue()

    return flat_message


def _extract_header_addresses(header: email.header.Header, /) -> list[str]:
    """
    Extract addresses from a (compat32) ``Header`` object.

    In a header made up of several parts, encoded parts can only be display
    names (RFC 2047 section 5). Their content must not be parsed, as a display
    name that looks like an address would become an extra recipient.

    :raises ValueError: if the addresses can't be determined unambiguously
    """
    encoded_parts = email.header.decode_header(header)
    if not encoded_parts:
        return []
    if len(encoded_parts) == 1:
        part, charset = encoded_parts[0]
        if charset == "unknown-8bit":
            # Raw non-ASCII header, from a message parsed from bytes
            return extract_addresses(
                str(part, encoding="utf-8", errors="surrogateescape")
            )
        text = str(part, encoding=charset or "ascii")
        if charset in (None, "us-ascii"):
            return extract_addresses(text)
        if NO_ADDRESSES_REGEX.fullmatch(text):
            return []
        # Commas may be part of a display name, so only allow a single address
        addresses = [addr for _, addr in email.utils.getaddresses([text])]
        if len(addresses) != 1 or not addresses[0]:
            raise ValueError(
                f"Unable to parse addresses from header {text!r}; multiple "
                "addresses must be in ASCII parts, separated by commas"
            )
        _validate_address(addresses[0])
        return addresses

    header_text = " ".join(
        str(part, encoding=charset or "ascii")
        if charset in (None, "us-ascii")
        else ENCODED_TEXT_PLACEHOLDER
        for part, charset in encoded_parts
    )
    if NO_ADDRESSES_REGEX.fullmatch(header_text):
        return []
    addresses = [addr for _, addr in email.utils.getaddresses([header_text])]
    for address in addresses:
        if not address or ENCODED_TEXT_PLACEHOLDER in address:
            raise ValueError(
                f"Unable to parse addresses from header {str(header)!r}; addresses "
                "must be in ASCII parts, separated by commas"
            )
        _validate_address(address)

    return addresses


def extract_addresses(
    header: str | email.headerregistry.AddressHeader | email.header.Header,
    /,
) -> list[str]:
    """
    Convert address headers into raw email addresses, suitable for use in
    low level SMTP commands.

    :raises ValueError: if the header can't be parsed
    """
    addresses: list[str] = []
    if isinstance(header, email.headerregistry.AddressHeader):
        # If the object has been assigned an iterable, it's possible to get a string here.
        header_addresses = cast(
            Iterable[str | email.headerregistry.Address], header.addresses
        )
        for address in header_addresses:
            if isinstance(address, email.headerregistry.Address):
                # Messages parsed from bytes hold raw UTF-8 as surrogate escapes
                addr_spec = address.addr_spec.encode("utf-8", "surrogateescape")
                addresses.append(addr_spec.decode("utf-8", "surrogateescape"))
            else:
                addresses.append(parse_address(address))
    elif isinstance(header, email.header.Header):
        addresses.extend(_extract_header_addresses(header))
    elif not NO_ADDRESSES_REGEX.fullmatch(header):
        # Anything that can't be parsed is returned as an empty string
        addresses.extend(addr for _, addr in email.utils.getaddresses([header]) if addr)
        if not addresses:
            raise ValueError(f"Unable to parse addresses from header {header!r}")

    return addresses


def has_non_ascii_addresses(
    message: email.message.EmailMessage | email.message.Message,
    /,
) -> bool:
    """
    Check if any address header that will be sent, including those of attached
    messages, contains a non-ASCII address. These can't be encoded in ASCII, unlike
    display names, and Python 3.15+ raises an error when trying to.

    Always False for the old message class, which encodes the whole header.
    """
    if not isinstance(message, email.message.EmailMessage):
        return False

    for part in message.walk():
        for name, header in part.items():
            if part is message and name.lower() in ("bcc", "resent-bcc"):
                continue  # removed by flatten_message
            if isinstance(header, email.headerregistry.AddressHeader) and not all(
                address.isascii() for address in extract_addresses(header)
            ):
                return True

    return False


def extract_sender(
    message: email.message.EmailMessage | email.message.Message,
    /,
) -> str | None:
    """
    Extract the sender from the message object given.
    """
    resent_dates = message.get_all("Resent-Date")

    if resent_dates is not None and len(resent_dates) > 1:
        raise ValueError("Message has more than one 'Resent-' header block")
    elif resent_dates:
        sender_header_name = "Resent-Sender"
        from_header_name = "Resent-From"
    else:
        sender_header_name = "Sender"
        from_header_name = "From"

    # Prefer the sender field per RFC 2822:3.6.2.
    if sender_header_name in message:
        sender_header = message[sender_header_name]
    else:
        sender_header = message[from_header_name]

    if sender_header is None:
        return None

    addresses = extract_addresses(sender_header)
    if not addresses:
        return None

    return addresses[0]


def extract_recipients(
    message: email.message.EmailMessage | email.message.Message,
    /,
) -> list[str]:
    """
    Extract the recipients from the message object given.
    """
    recipients: list[str] = []

    resent_dates = message.get_all("Resent-Date")

    if resent_dates is not None and len(resent_dates) > 1:
        raise ValueError("Message has more than one 'Resent-' header block")
    elif resent_dates:
        recipient_headers = ("Resent-To", "Resent-Cc", "Resent-Bcc")
    else:
        recipient_headers = ("To", "Cc", "Bcc")

    for header in recipient_headers:
        for recipient in message.get_all(header, failobj=[]):
            recipients.extend(extract_addresses(recipient))

    return recipients
