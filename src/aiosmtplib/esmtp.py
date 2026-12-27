"""
ESMTP utils
"""

import re
from collections.abc import Iterable


__all__ = ("encode_esmtp_options", "parse_esmtp_extensions")


OLDSTYLE_AUTH_REGEX = re.compile(r"auth=(?P<auth>.*)", flags=re.IGNORECASE)
# Printable ASCII, excluding space
ESMTP_OPTION_REGEX = re.compile(rb"[\x21-\x7e]+")


def encode_esmtp_options(options: Iterable[str]) -> list[bytes]:
    """
    Encode ESMTP options for use on an SMTP command line.

    Options are separated by spaces on the wire, so an option containing
    whitespace could smuggle in extra parameters.

    :raises ValueError: if an option is empty, or contains whitespace, control
        characters or non-ASCII characters.
    """
    encoded_options: list[bytes] = []
    for option in options:
        encoded_option = option.encode("ascii")
        if not ESMTP_OPTION_REGEX.fullmatch(encoded_option):
            raise ValueError(
                f"ESMTP option {option!r} must be a single parameter, without "
                "whitespace or control characters"
            )
        encoded_options.append(encoded_option)

    return encoded_options


def parse_esmtp_extensions(message: str) -> tuple[dict[str, str], list[str]]:
    """
    Parse an EHLO response from the server into a dict of {extension: params}
    and a list of auth method names.

    It might look something like:

         220 size.does.matter.af.MIL (More ESMTP than Crappysoft!)
         EHLO heaven.af.mil
         250-size.does.matter.af.MIL offers FIFTEEN extensions:
         250-8BITMIME
         250-PIPELINING
         250-DSN
         250-ENHANCEDSTATUSCODES
         250-EXPN
         250-HELP
         250-SAML
         250-SEND
         250-SOML
         250-TURN
         250-XADR
         250-XSTA
         250-ETRN
         250-XGEN
         250 SIZE 51200000
    """
    esmtp_extensions: dict[str, str] = {}
    auth_types: list[str] = []

    # Skip the greeting line; each remaining line is "KEYWORD [params]".
    for line in message.split("\n")[1:]:
        line = line.strip()
        if not line:
            continue

        # To be able to communicate with as many SMTP servers as possible,
        # we have to take the old-style "AUTH=method[ method...]" advertisement
        # into account. Some servers only advertise the auth methods we support
        # using the old style, so register the extension here too (not just the
        # methods) to keep supports_extension("auth") accurate.
        oldstyle_auth = OLDSTYLE_AUTH_REGEX.fullmatch(line)
        if oldstyle_auth is not None:
            params = oldstyle_auth["auth"]
            esmtp_extensions["auth"] = params
            auth_types.extend(method.lower() for method in params.split())
            continue

        # RFC 1869 requires a space between the ehlo keyword and its parameters
        # (and only spaces between parameters, though we don't enforce that).
        # The space isn't present when there are no parameters.
        keyword, _, params = line.partition(" ")
        keyword = keyword.lower()
        esmtp_extensions[keyword] = params

        if keyword == "auth":
            auth_types.extend(method.lower() for method in params.split())

    return esmtp_extensions, list(dict.fromkeys(auth_types))
