Changelog
=========

6.1.0 (unreleased)
------------------

- Feature: support sending an HAProxy PROXY protocol header on connect via a
  new ``proxy_protocol`` keyword on ``SMTP``, ``SMTP.connect``, ``send`` and
  ``send_sync``. Pass a ``(source, destination)`` tuple for version 2, or
  header ``bytes`` encoded with ``aiosmtplib.proxy.encode_proxy_header_v1`` or
  ``encode_proxy_header_v2``. The header is written before the SMTP greeting is
  read, and before the TLS handshake when ``use_tls=True``


6.0.0
-----

- **BREAKING**: dropped support for Python 3.10
- Feature: added ``send_sync``, a synchronous version of ``send``. Pass
  ``loop_factory`` to use another event loop implementation, such as uvloop
- Feature: if every method fails, the error raised by ``login`` has a note (see
  ``BaseException.add_note``) for each earlier failure, shown in the traceback
- Change: removed the ``docs`` extra. Use the ``docs`` dependency group instead
- Security: extensions are no longer missed when the first line of the ``EHLO``
  response is blank. Previously the first extension was dropped; if that was
  ``STARTTLS``, automatic upgrades were skipped, and the connection (including any
  login) continued unencrypted
- Change: responses must start with exactly three digits, followed by a space,
  hyphen or line ending. Others (e.g. ``25 ok`` or ``250ok``) now raise
  ``SMTPResponseException`` and close the connection
- Change: ``login`` treats a 503 response (already authenticated) as success,
  unless another method has already failed
- Bugfix: the connection is now closed on a 421 response to ``DATA``, the message
  content or ``STARTTLS``, as for other commands
- Bugfix: ``auth_login`` and ``auth_plain`` now support servers that ignore the
  initial response and prompt for credentials
- Bugfix: authentication is cancelled if the server is still waiting for a response
  after an attempt fails, so that the next method isn't read as one
- Bugfix: ``login`` falls back to other methods if MD5 is unavailable (e.g. in FIPS
  mode), instead of raising ``ValueError`` from CRAM-MD5
- Deprecation: ``SMTP.sendmail_sync`` and ``SMTP.send_message_sync`` are deprecated,
  and will be removed in 7.0. Use ``send_sync`` instead. Type checkers and editors
  will flag calls to them
- Bugfix: connecting a client that is in use on another event loop now raises
  ``SMTPException``, and a disconnected client can always be reused on a new event
  loop. Previously, this could raise ``RuntimeError`` or hang. This includes
  overlapping ``sendmail_sync`` or ``send_message_sync`` calls from multiple threads
- Docs: documented thread safety, and declared support for free-threaded Python
- Bugfix: closing a client while other tasks are waiting to connect no longer raises
  ``RuntimeError`` on Python 3.16
- CI: test on 3.16 alphas (standard and free-threaded)
- Change: replaced ``aiosmtplib.typing.Default`` with an ``UNSET`` sentinel, for more
  readable signatures
- Bugfix: ``send_message`` and ``send`` now use ``SMTPUTF8`` for an ``EmailMessage``
  with a non-ASCII address in any address header (e.g. ``Reply-To``), and raise
  ``SMTPNotSupported`` if the server doesn't support it. Previously, only the sender
  and recipients were checked; other addresses were encoded incorrectly, or raised
  ``HeaderWriteError`` on Python 3.15
- Bugfix: ``send_message`` and ``send`` no longer append ``BODY=8BITMIME`` when
  ``mail_options`` already specifies a ``BODY=`` parameter, and serialize with 7-bit
  transfer encoding when ``BODY=7BIT`` is given
- Bugfix: options passed to ``connect`` or ``starttls`` are no longer saved if they
  raise ``ValueError``. Previously, later calls could fail or use the rejected options
- Bugfix: options passed to ``connect`` are no longer applied while the client is
  in use. Previously, overlapping ``connect`` calls on one client with different
  options could send one server the credentials intended for the other
- Bugfix: a ``timeout`` passed to ``connect`` now also applies to the ``EHLO``,
  ``STARTTLS`` and login commands sent while connecting, and one passed to any other
  method to the ``EHLO`` sent if needed. Previously the client's default was used
- Bugfix: the socket is now closed immediately if a command times out or is cancelled.
  Previously, it stayed open for as long as the server didn't read the data already
  buffered
- Bugfix: ``send_message`` and ``send`` now support multiple addresses in an ASCII
  ``email.header.Header``. Previously this raised ``ValueError``, or sent them to the
  server as one invalid address. Multiple addresses in an encoded ``Header`` are
  ambiguous, and always raise ``ValueError``
- Bugfix: ``python -m aiosmtplib`` now supports non-ASCII messages, and prints any
  refused recipients
- Bugfix: ``quit`` now resolves cleanly when the server closes the connection with
  EOF (e.g. a TCP FIN or TLS ``close_notify``) without sending a 221 reply, matching
  abrupt disconnects
- Bugfix: ``send_message`` and ``send`` no longer require ``SMTPUTF8`` when an
  explicit ``sender`` or ``recipients`` argument has a non-ASCII display name with
  an ASCII address
- Bugfix: ``parse_address`` and ``quote_address`` now reject C0/DEL control
  characters and backslash-escaped bare CR characters in addresses
- Bugfix: ``send_message`` and ``send`` no longer raise ``LookupError`` for a
  multi-part ``email.header.Header`` containing an ``unknown-8bit`` part
- Bugfix: disconnecting mid-upload during ``DATA`` without a server reply no longer
  chains a duplicate ``SMTPServerDisconnected`` exception
- Bugfix: cancelling a ``DATA`` upload in the same event loop turn as a connection
  error no longer logs an unretrieved future exception
- Bugfix: exiting an ``async with`` block on ``KeyboardInterrupt`` or
  ``SystemExit``, or when already disconnected, now closes immediately without
  attempting ``QUIT``
- Bugfix: passing an empty ``socket_path`` together with ``port``, or with
  ``use_tls=True`` and ``hostname=None``, now raises ``ValueError`` consistently
  with non-empty paths
- Performance: parse multiline SMTP responses incrementally as lines arrive rather
  than re-scanning the buffer from the start on every chunk
- Performance: avoid regex passes and redundant full-message copies when computing
  ``SIZE``, normalizing line endings, dot-stuffing, and chunking ``DATA``
- Performance: ``starttls`` now checks server ``STARTTLS`` support before building
  an ``SSLContext``
- Bugfix: ``parse_esmtp_extensions`` now deduplicates authentication methods when a
  server advertises both ``AUTH`` and ``AUTH=`` lines
- Bugfix: ``send`` and ``send_sync`` now accept an empty ``sender`` (``""``, the
  null reverse-path ``<>``) for raw messages, matching ``SMTP.sendmail``
- Bugfix: ``auth_login`` now omits the initial response when the username is empty,
  instead of sending a trailing space on the ``AUTH LOGIN`` command
- Bugfix: ``connect`` now cleans up client state and releases the connect lock if
  the connection drops before the greeting completes
- Bugfix: ``SMTPProtocol`` now resets its ``QUIT`` state after a command completes
  and matches ``QUIT`` case-insensitively, so a disconnect after a rejected ``QUIT``
  still raises ``SMTPServerDisconnected`` and lowercase ``quit`` resolves on EOF
- Bugfix: ``auth_login`` with an empty username now always sends the username
  response to the first ``334`` challenge, regardless of prompt wording
- Bugfix: ``connect``, ``sendmail``, and in-flight protocol reads/writes now clean
  up locks and abort/close the transport on any ``BaseException`` (such as
  ``KeyboardInterrupt`` or ``SystemExit``), not only ``asyncio.CancelledError``
- Bugfix: ``SMTP.close`` now does nothing when called from a synchronous thread
  (with no running event loop) while the client's event loop is still running
- Bugfix: passing ``client_key`` together with ``tls_context`` now raises
  ``ValueError``, matching ``client_cert``
- Bugfix: ``send_message`` and ``send`` now accept empty address groups (e.g.
  ``Undisclösed:;``) in multi-part ``email.header.Header`` objects, matching
  single-part headers
- Bugfix: ``send_message`` and ``send`` no longer raise ``UnicodeEncodeError`` for an
  ``EmailMessage`` parsed from bytes with a raw UTF-8 sender or recipient address
- Docs: added a testing guide covering mocking and local testing with ``aiosmtpd``


5.1.5
-----

- Security: ``starttls`` now always checks the server certificate against a
  hostname when hostname checking is enabled. Previously, if no ``hostname`` was
  given, a trusted certificate for any domain was accepted, on both explicit and
  automatic upgrades. ``localhost`` is now checked when connecting to the default
  host, and a ``ValueError`` is raised when using ``sock`` or ``socket_path``
  without a ``hostname``. ``send`` was not affected, unless ``hostname=None`` was
  passed
- Security: ``send_message`` and ``send`` no longer treat the display name in a
  multi-part ``email.header.Header`` as an address. Previously, a display name
  such as ``attacker@example.com``, added separately from the address, received a
  copy of the message (or was used as the sender). Headers where the addresses
  are ambiguous, such as an address in an encoded part, now raise ``ValueError``
- Bugfix: ``login`` now raises the ``SMTPAuthenticationError`` it already
  received when the server closes the connection after refusing an attempt
  (as Gmail and Mailgun do after a 535), instead of discarding it and raising
  ``SMTPServerDisconnected`` from the next method. The disconnect is attached
  as the error's ``__cause__``
- Bugfix: when the server refuses a message and disconnects before reading all of
  it, ``data`` (and so ``sendmail``, ``send_message`` and ``send``) now raises
  ``SMTPDataError`` with the server's reply if one was received, and
  ``SMTPServerDisconnected`` otherwise. Previously a ``BrokenPipeError`` could be
  raised, which is not an ``SMTPException``
- Bugfix: ``starttls`` now raises ``SMTPConnectError`` if TLS negotiation fails
  (e.g. on an invalid server certificate), matching ``use_tls``, and closes the
  connection. Previously an ``ssl.SSLError`` was raised, which is not an
  ``SMTPException``; it is now attached as the error's ``__cause__``
- Bugfix: lines starting with ``From`` in the body of a ``Message`` (or
  ``MIMEText``, etc) are no longer changed to ``>From``, which altered the content
  and invalidated any existing signature
- Bugfix: ``send_message`` and ``send`` no longer raise ``LookupError`` for a
  ``Message`` parsed from bytes with unencoded non-ASCII address headers
- Bugfix: address headers in a ``Message`` without any addresses, such as
  ``undisclosed-recipients:;``, are now ignored by ``send_message`` and ``send``,
  and those that can't be parsed raise ``ValueError``. Previously both sent an
  empty address to the server
- Bugfix: ``sendmail`` now raises ``SMTPRecipientRefused`` when the server refuses
  a recipient and closes the connection (e.g. a 421 response), instead of
  discarding the response and raising ``SMTPServerDisconnected``
- Bugfix: a timeout on the ``RSET`` sent after a ``sendmail`` error no longer
  replaces the original error
- Bugfix: ``sendmail`` now checks that a ``str`` message is ASCII before sending
  ``MAIL FROM``, so a non-ASCII message no longer leaves a half-open envelope on
  servers without ``SIZE`` support
- Bugfix: unsolicited server data received together with a response is now
  discarded, so it can no longer be paired with the next command sent
- Bugfix: ``login`` and ``auth_crammd5`` now cancel the authentication exchange
  after a malformed CRAM-MD5 challenge. Previously the server would treat the next
  ``AUTH`` command, including any credentials, as the answer to its challenge

5.1.4
-----

- Security: reject ESMTP options that are empty or contain whitespace in
  ``mail``, ``rcpt``, ``vrfy``, ``expn``, ``sendmail``, ``send_message`` and
  ``send``. Previously, an option built from untrusted input, such as
  ``ENVID=x AUTH=<attacker@example.com>``, could smuggle additional ESMTP
  parameters onto the command line (GHSA-p4vr-36jw-r774). Each option must now be
  a single parameter; callers passing several in one string should split them into
  separate list items. ``sendmail`` now validates all options before sending any
  commands.
- Bugfix: ``vrfy`` and ``expn`` no longer drop options passed as an iterator
- Bugfix: ``SMTPRecipientsRefused`` now exposes the ``message`` attribute shared
  by all ``SMTPException`` subclasses
- Bugfix: resolve the ``SMTPProtocol`` close waiter on connection loss, so
  ``asyncio.StreamWriter.wait_closed()`` on a writer wrapping the protocol no
  longer hangs forever
- Bugfix: the async context manager no longer sends ``QUIT`` on exit when the
  block was cancelled, so a timed-out ``send`` cannot block for another round trip
- Bugfix: cancelling ``sendmail`` between commands now closes the connection
  instead of leaving a half-open envelope on the server
- Bugfix: cancelling a command while waiting for its reply (e.g. via
  ``asyncio.wait_for`` or ``asyncio.timeout``) now closes the connection, so the
  in-flight reply can no longer be paired with the next command sent
- Bugfix: ``sendmail`` now checks that addresses are encodable and that at least
  one recipient was given before sending ``MAIL FROM``, so a non-ASCII recipient
  without ``SMTPUTF8`` or an empty recipient list no longer leaves a half-open
  envelope on the server. An empty recipient list now raises ``ValueError``
  (matching ``send_message`` and ``send``) instead of ``SMTPRecipientsRefused``
- Bugfix: ``data`` and ``starttls`` raise ``SMTPServerDisconnected`` instead of
  ``AttributeError`` when the connection is lost during the preceding EHLO
- Bugfix: ``sendmail`` no longer adds its own ``SIZE`` parameter to ``MAIL FROM``
  when the caller already supplied one in ``mail_options``
- Bugfix: a malformed or oversized server reply now closes the connection. The
  unparseable bytes were previously left in the buffer, so every later command
  on the connection failed with the same ``SMTPResponseException``
- Bugfix: ``data`` (and so ``sendmail``, ``send_message`` and ``send``) now
  writes the message in chunks and waits for the transport to accept each one
  before continuing, so the reply timeout no longer starts until the whole
  message has been handed off. Previously a large message over a slow link
  could time out while still uploading, and the client then dropped a message
  the server went on to deliver. The timeout now bounds inactivity during the
  upload rather than total upload time, and a stalled upload raises
  ``SMTPTimeoutError``

5.1.3
-----

- Security: reject addresses containing whitespace or angle brackets outside of a
  quoted local part in ``mail``, ``rcpt``, ``vrfy``, ``expn`` and ``sendmail``.
  Previously, a caller supplied address such as
  ``user@example.com> AUTH=<attacker@example.com`` could smuggle additional ESMTP
  parameters onto the command line. This is a follow up to the fix in 5.1.1 for
  CVE-2026-53533 (GHSA-v3q9-hj7j-63hq), which only rejected control characters.
  ``sendmail`` now validates all addresses before sending any commands.
- Bugfix: reject ``local_hostname`` values (and the ``hostname`` argument to
  ``helo``/``ehlo``) containing whitespace or control characters, so a hostname
  such as ``me.example.com XCLIENT ADDR=1.2.3.4`` can no longer smuggle extra
  parameters onto the EHLO/HELO command line. Surrounding whitespace is stripped.
- Bugfix: raise ``SMTPAuthenticationError`` instead of ``binascii.Error`` when the
  server sends a malformed (non-base64) CRAM-MD5 challenge, so ``login`` can fall
  back to the next auth method
- Bugfix: prevent SMTP command/response desync from unsolicited server data (thanks
  @Charisn for contributing)
- Bugfix: handle protocol connection lost callback arriving after reconnect
- Bugfix: close connection on async context manager exit in cases of a server error response
- Bugfix: release connection lock on connect timeout
- Bugfix: re-derive the default port on each ``connect()`` so changing
  ``use_tls``/``start_tls`` between connects no longer reuses a stale default.
  Defaulted ``port``/``hostname`` are now resolved per-connect rather than
  written back onto the instance, so they read back as ``None`` when unset
- Bugfix: typeerror in latest ty
- Bugfix: mark response waiter exceptions as retrieved when they are set, so
  ``Future exception was never retrieved`` is no longer logged on free-threaded
  builds where the previous ``__del__`` based cleanup ran too late
- CI: test on free-threaded 3.14 and on 3.15 (standard and free-threaded)
- Bugfix: the ``SIZE`` parameter sent with ``MAIL FROM`` now reports the number
  of octets as the message will be transmitted (with CRLF line endings), rather
  than the raw length of the message argument
- Bugfix: data arriving on the transport after the connection is lost is now
  dropped instead of raising ``RuntimeError`` from the protocol callback
- Bugfix: ``SMTPProtocol`` now records that it is using TLS after a successful
  ``start_tls``, so a second upgrade attempt on the protocol is rejected
- Bugfix: ``starttls`` now validates its TLS options before sending EHLO, so
  invalid options raise ``ValueError`` without touching the connection
- Bugfix: ``helo`` no longer records a failed response as ``last_helo_response``,
  so a rejected HELO does not leave the session looking as if a greeting succeeded
- Bugfix: ``bytearray`` and ``memoryview`` values are no longer silently passed
  through the auth encoding helpers; only ``str`` and ``bytes`` are accepted, as
  the type annotations already stated
- Bugfix: TLS context setup now run in thread (thanks @tr4nt0r)


5.1.2
-----

- Security: Discard any buffered server data before the STARTTLS handshake,
  preventing a response-injection attack where a man-in-the-middle pre-stages
  plaintext that would otherwise be read as part of the encrypted session.
  More details: https://github.com/cole/aiosmtplib/security/advisories/GHSA-vxj7-4xrp-5vr4
- Bugfix: Corrected SMTPResponse ``__repr__`` result
- Bugfix: Calling ``connect()`` on an already-connected client now raises
  ``SMTPException`` instead of deadlocking on the connection lock
- Feature: Poe command runner for dev tasks
- Bugfix: Timeout ignored during CRAM-MD5 verification
- Bugfix: Only parse EHLO response after validating success
- Bugfix: return None from extract_sender when address list is empty
- Bugfix: Enforce a maximum total response size, preventing unbounded memory
  use if a server streams data with no line ending or endless multiline
  continuation lines
- Bugfix: Use the invalid_response status code (-1) instead of 500 when a
  server response line exceeds the maximum length
- Bugfix: A read timeout now closes the connection instead of leaving it in a
  desynced state, where a late server response could be mispaired with a
  subsequent command
- Bugfix: Correctly parse old-style ``AUTH=`` extension advertisements; all
  advertised methods are now kept (e.g. both PLAIN and LOGIN from
  ``AUTH=PLAIN LOGIN``)
- Bugfix: ESMTP extension lines with leading whitespace are no
  longer ignored


5.1.1
-----

- Security: Reject control characters (the C0 range ``0x00``-``0x1F`` and DEL
  ``0x7F``, including CR, LF, and NUL) in SMTP command arguments, preventing
  command injection via input passed to ``mail()``, ``rcpt()``, ``vrfy()``,
  ``expn()`` or ``sendmail()``. Such input now raises ``ValueError`` before
  anything is written to the connection.
  More details: https://github.com/cole/aiosmtplib/security/advisories/GHSA-v3q9-hj7j-63hq
  Thanks to @tonghuaroot for the report.
- Bugfix: ``SMTP.quit()`` no longer hangs until the read timeout when the
  peer drops the transport with an exception after ``QUIT`` is sent but
  before the 221 reply is parsed (e.g. AWS SES closing TLS without
  ``close_notify``).

5.1.0
-----

- Feature: Add XOAUTH2 authentication support


5.0.0
-----

- **BREAKING**: Drop Python 3.9 support


4.0.2
-----

- Bugfix: correct aexit signature to comply with async context manager protocol
  (thanks @oliverlambson)


4.0.1
-----

- Bugfix: Always clear the connect lock on connection lost, allowing client reconnect


4.0.0
-----

- **BREAKING**: Drop Python 3.8 support
- Bugfix: Run `socket.getfqdn` in thread to avoid blocking event loop
  if `local_hostname` not provided (thanks @Raidzin)
- Bugfix: Clear connect lock on connection lost, allowing client reconnect
- Bugfix: Allow socket connections to use TLS by providing `hostname` and
  `use_tls=True`


3.0.2
-----

- Bugfix: Type of "send" is partially unknown with pyright
- Bugfix: Fix asyncio deadlock trying to reconnect after error (thanks @Voldemat)
- Change: Switched from Poetry to build/hatch/twine for packaging.


3.0.1
-----

- Bugfix: 'Future exception was never retrieved' warning in SMTPProtocol
  after successful connection close and garbage collection.
- Cleanup: Updated FlowControlMixin logic from stdlib


3.0.0
-----

- **BREAKING**: Drop Python 3.7 support.
- **BREAKING**: Positional arguments are now positional only, and keyword arguments
  are keyword only.
- **BREAKING**: Passing ``source_address`` as a string argument (deprecated in 2.0)
  is now an error. ``source_address``  takes a (addr, port) tuple that is used as
  the ``local_addr`` param of ``asyncio.create_connection``, allowing for binding
  to a specific IP. The ``local_hostname`` argument takes the value to be sent to
  the server with the EHLO/HELO message (which is what ``source_address`` was used
  for prior to 2.0).
- Change: don't use timeout value passed to ``connect`` everywhere,
  only for the initial connection (credit @wombatonfire)
- Change: removed unnecessary connection lost callback
- Change: revised handling for 'Future exception was never retrieved' warnings in
  protocol


2.0.2
-----

- Bugfix: don't send extra EHLO/HELO before QUIT (credit @ikrivosheev)
- Change: added SMTPConnectionResponseError for invalid response on
  connect only (credit @ikrivosheev)

2.0.1
-----

- Bugfix: "tests" and "docs" in the sdist should be includes, not packages,
  so that they do not get put in ``site-packages``.


2.0.0
-----

- **BREAKING**: Drop Python 3.5 and 3.6 support.
- **BREAKING**: On connect, if the server supports STARTTLS, automatically try
  to upgrade the connection. STARTTLS after connect can be turned on or off
  explicitly by passing ``start_tls=True`` or ``start_tls=False`` respectively.
- **BREAKING**: Remove deprecated ``loop`` keyword argument for the SMTP class.
- Change: The ``source_address`` argument now takes a (addr, port) tuple that is
  passed as the ``local_addr`` param to ``asyncio.create_connection``, allowing
  for binding to a specific IP. The new ``local_hostname`` argument that takes
  the value to be sent to the server with the EHLO/HELO message. This behaviour
  more closely matches ``smtplib``.

  In order to not break existing usage, passing a string instead of a tuple to
  ``source_address`` will give a DeprecationWarning, and use the value as it if
  had been passed for ``local_hostname``.

  Thanks @rafaelrds and @davidmcnabnz for raising and contributing work on this
  issue.
- Bugfix: the ``mail_options`` and ``rcpt_options`` arguments to the ``send``
  coroutine no longer cause errors
- Cleanup: Refactored ``SMTP`` parent classes to remove complex inheritance
  structure.
- Cleanup: Switched to ``asyncio.run`` for sync client methods.
- Cleanup: Don't use private email.message.Message policy attribute (instead,
  set an appropriate policy based on message class)


1.1.7
-----

- Security: Fix a possible injection vulnerability (a variant of
  https://consensys.net/diligence/vulnerabilities/python-smtplib-multiple-crlf-injection/)

  Note that in order to exploit this vulnerability in aiosmtplib, the attacker would need
  control of the ``hostname`` or ``source_address`` parameters. Thanks Sam Sanoop @ Snyk
  for bringing this to my attention.
- Bugfix: include CHANGLOG in sdist release
- Type hints: fix type hints for async context exit (credit @JelleZijlstra)


1.1.6
-----

- Bugfix: fix authenticated test failures (credit @P-EB)


1.1.5
-----

- Bugfix: avoid raising ``asyncio.CancelledError`` on connection lost
- Bugfix: allow UTF-8 chars in usernames and password strings
- Feature: allow bytes type args for login usernames and passwords


1.1.4
-----

- Bugfix: parsing comma separated addresses in to header (credit @gjcarneiro)
- Feature: add py.typed file (PEP 561, credit @retnikt)


1.1.3
-----

- Feature: add pause and resume writing methods to ``SMTPProcotol``, via
  ``asyncio.streams.FlowControlMixin`` (thanks @ikrivosheev).

- Bugfix: allow an empty sender (credit @ikrivosheev)

- Cleanup: more useful error message when login called without TLS


1.1.2
-----

- Bugfix: removed ``docs`` and ``tests`` from wheel, they should only be
  in the source distribution.


1.1.1
-----

- Bugfix: Fix handling of sending legacy email API (Message) objects.

- Bugfix: Fix SMTPNotSupported error with UTF8 sender/recipient names
  on servers that don't support SMTPUTF8.


1.1.0
-----

- Feature: Added send coroutine api.

- Feature: Added SMTPUTF8 support for UTF8 chars in addresses.

- Feature: Added connected socket and Unix socket path connection options.

- Feature: Wait until the connect coroutine is awaited to get the event loop.
  Passing an explicit event loop via the loop keyword argument is deprecated
  and will be removed in version 2.0.

- Cleanup: Set context for timeout and connection exceptions properly.

- Cleanup: Use built in start_tls method on Python 3.7+.

- Cleanup: Timeout correctly if TLS handshake takes too long on Python 3.7+.

- Cleanup: Updated SMTPProcotol class and removed StreamReader/StreamWriter
  usage to remove deprecation warnings in 3.8.

- Bugfix: EHLO/HELO if required before any command, not just when using
  higher level commands.

- Cleanup: Replaced asserts in functions with more useful errors (e.g.
  RuntimeError).

- Cleanup: More useful error messages for timeouts (thanks ikrivosheev!),
  including two new exception classes, ``SMTPConnectTimeoutError`` and
  ``SMTPReadTimeoutError``


1.0.6
-----

- Bugfix: Set default timeout to 60 seconds as per documentation
  (previously it was unlimited).


1.0.5
-----

- Bugfix: Connection is now closed if an error response is received
  immediately after connecting.


1.0.4
-----

- Bugfix: Badly encoded server response messages are now decoded to utf-8,
  with error chars escaped.

- Cleanup: Removed handling for exceptions not raised by asyncio (in
  SMTPProtocol._readline)


1.0.3
-----

- Bugfix: Removed buggy close connection on __del__

- Bugfix: Fixed old style auth method parsing in ESMTP response.

- Bugfix: Cleanup transport on exception in connect method.

- Cleanup: Simplified SMTPProtocol.connection_made, __main__


1.0.2
-----

- Bugfix: Close connection lock on on SMTPServerDisconnected

- Feature: Added cert_bundle argument to connection init, connect and starttls
  methods

- Bugfix: Disconnected clients would raise SMTPResponseException: (-1 ...)
  instead of SMTPServerDisconnected


1.0.1
-----

- Bugfix: Commands were getting out of order when using the client as a context
  manager within a task

- Bugfix: multiple tasks calling connect would get confused

- Bugfix: EHLO/HELO responses were being saved even after disconnect

- Bugfix: RuntimeError on client cleanup if event loop was closed

- Bugfix: CRAM-MD5 auth was not working

- Bugfix: AttributeError on STARTTLS under uvloop


1.0.0
-----

Initial feature complete release with stable API; future changes will be
documented here.
