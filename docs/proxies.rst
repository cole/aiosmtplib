.. py:currentmodule:: aiosmtplib

Proxy Support
=============


SOCKS Proxies
~~~~~~~~~~~~~

You can use the `python-socks`_ library to connect to a SOCKS proxy.

Create a socket using the ``proxy.connect`` method, and pass it as the ``sock``
argument to the :func:`send` coroutine or :py:class:`SMTP` class.

.. code-block:: python

    import ssl
    import asyncio
    import aiosmtplib
    from python_socks.async_.asyncio import Proxy

    hello_message = """To: somebody@example.com
        From: root@localhost
        Subject: Hello World!

        Sent via aiosmtplib
    """

    async def send_via_proxy(message):
        proxy = Proxy.from_url('socks5://user:password@127.0.0.1:1080')

        # `proxy.connect` returns a socket in non-blocking mode
        sock = await proxy.connect(dest_host='example.com', dest_port=443)


        # Use the socket with aiosmtplib
        await aiosmtplib.send(
            message,
            sender="root@localhost",
            recipients=["somebody@example.com"],
            sock=sock,
        )

    asyncio.run(send_via_proxy(hello_message))


.. _python-socks: https://pypi.org/project/python-socks/


HAProxy PROXY Protocol
~~~~~~~~~~~~~~~~~~~~~~

If your SMTP server expects an `HAProxy PROXY protocol`_ header (for example,
HAProxy itself, or Postfix with ``postscreen_upstream_proxy_protocol``), pass
``proxy_protocol`` to :func:`send`, :func:`send_sync`, or :py:class:`SMTP`. The
header is sent immediately on connect, before the TLS handshake (if any) and
before any SMTP data.

For version 2 (binary), pass a ``(source, destination)`` pair of
``(address, port)`` tuples (or 4-tuple IPv6 socket addresses, such as
``(peername, sockname)`` from :meth:`asyncio.BaseTransport.get_extra_info`):

.. code-block:: python

    import asyncio
    import aiosmtplib

    hello_message = """To: somebody@example.com
        From: root@localhost
        Subject: Hello World!

        Sent via aiosmtplib
    """

    async def send_with_proxy_header(message):
        await aiosmtplib.send(
            message,
            sender="root@localhost",
            recipients=["somebody@example.com"],
            hostname="203.0.113.5",
            port=25,
            proxy_protocol=(("192.0.2.1", 51234), ("203.0.113.5", 25)),
        )

    asyncio.run(send_with_proxy_header(hello_message))

For version 1 (text) headers, ``LOCAL``/``UNKNOWN`` headers (omitting ``source``
and ``destination`` for proxy-originated connections such as health checks), or
version 2 Type-Length-Value (TLV) extensions, pass ``bytes`` encoded with
:func:`aiosmtplib.proxy.encode_proxy_header_v1` or
:func:`aiosmtplib.proxy.encode_proxy_header_v2`:

.. code-block:: python

    from aiosmtplib.proxy import encode_proxy_header_v1, encode_proxy_header_v2

    v1_header = encode_proxy_header_v1(("192.0.2.1", 51234), ("203.0.113.5", 25))
    local_header = encode_proxy_header_v2()

.. _HAProxy PROXY protocol: https://www.haproxy.org/download/1.8/doc/proxy-protocol.txt
