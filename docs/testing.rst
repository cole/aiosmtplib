.. py:currentmodule:: aiosmtplib

Testing
=======

Mocking ``aiosmtplib.send``
---------------------------

For unit tests, patch :func:`send` with :py:class:`unittest.mock.AsyncMock`
(shown here with ``pytest`` and ``pytest-asyncio``, though
:py:class:`unittest.IsolatedAsyncioTestCase` works the same way):

.. code-block:: python

    from email.message import EmailMessage
    from unittest.mock import AsyncMock, patch

    import pytest
    import aiosmtplib


    async def send_welcome_email(recipient: str) -> None:
        message = EmailMessage()
        message["From"] = "noreply@example.com"
        message["To"] = recipient
        message["Subject"] = "Welcome"
        message.set_content("Hello!")
        await aiosmtplib.send(message, hostname="smtp.example.com", port=587)


    @pytest.mark.asyncio
    async def test_send_welcome_email():
        with patch("aiosmtplib.send", new_callable=AsyncMock) as mock_send:
            mock_send.return_value = ({}, "250 OK")

            await send_welcome_email("alice@example.com")

            mock_send.assert_awaited_once()
            message = mock_send.await_args.args[0]
            assert message["To"] == "alice@example.com"

To test error handling, set ``mock_send.side_effect`` to an exception such as
:exc:`.SMTPConnectError` or :exc:`.SMTPRecipientsRefused`.


Mocking the ``SMTP`` Client
---------------------------

If your code uses :class:`SMTP` directly as an async context manager, configure
``__aenter__`` to return the mock client:

.. code-block:: python

    from unittest.mock import AsyncMock, patch

    import pytest
    import aiosmtplib


    @pytest.mark.asyncio
    async def test_with_client():
        mock_client = AsyncMock()
        mock_client.__aenter__.return_value = mock_client

        with patch("aiosmtplib.SMTP", return_value=mock_client):
            async with aiosmtplib.SMTP(hostname="smtp.example.com") as client:
                await client.send_message(message)

        mock_client.send_message.assert_awaited_once_with(message)


Testing Against a Local SMTP Server
-----------------------------------

For integration tests that exercise message serialization and the SMTP
protocol end-to-end, you can run an in-process server using `aiosmtpd`_:

.. code-block:: python

    import pytest
    from aiosmtpd.controller import Controller

    import aiosmtplib


    class CapturingHandler:
        def __init__(self):
            self.envelopes = []

        async def handle_DATA(self, server, session, envelope):
            self.envelopes.append(envelope)
            return "250 OK"


    @pytest.fixture
    def smtp_server():
        handler = CapturingHandler()
        controller = Controller(handler, hostname="127.0.0.1", port=1025)
        controller.start()
        try:
            yield controller, handler
        finally:
            controller.stop()


    @pytest.mark.asyncio
    async def test_sends_message(smtp_server):
        controller, handler = smtp_server
        await aiosmtplib.send(
            message,
            hostname=controller.hostname,
            port=controller.port,
        )
        assert len(handler.envelopes) == 1
        assert handler.envelopes[0].rcpt_tos == ["alice@example.com"]


.. _aiosmtpd: https://aiosmtpd.readthedocs.io/
