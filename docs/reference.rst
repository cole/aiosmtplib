API Reference
=============

.. testsetup::

    import aiosmtplib
    from aiosmtplib import SMTPResponse


The send Coroutine
------------------

Use the :func:`aiosmtplib.send` coroutine in most cases when you want to send a message.

.. autofunction:: aiosmtplib.send

.. autofunction:: aiosmtplib.send_sync


The SMTP Class
--------------

The lower level :class:`aiosmtplib.SMTP` class gives you more control over the SMTP connection.

.. autoclass:: aiosmtplib.SMTP
    :members:
    :inherited-members:

    .. automethod:: aiosmtplib.SMTP.__init__


PROXY Protocol Encoders
-----------------------

.. autofunction:: aiosmtplib.proxy.encode_proxy_header_v1

.. autofunction:: aiosmtplib.proxy.encode_proxy_header_v2


Server Responses
----------------

.. autoclass:: aiosmtplib.response.SMTPResponse
    :members:


Status Codes
------------

.. autoclass:: aiosmtplib.typing.SMTPStatus
    :members:
    :undoc-members:


Exceptions
----------

.. automodule:: aiosmtplib.errors
    :members:
    :show-inheritance:
