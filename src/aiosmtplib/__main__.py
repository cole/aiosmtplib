from aiosmtplib.api import send_sync
from aiosmtplib.smtp import SMTP_PORT


raw_hostname = input("SMTP server hostname [localhost]: ")  # nosec
raw_port = input(f"SMTP server port [{SMTP_PORT}]: ")  # nosec
raw_sender = input("From: ")  # nosec
raw_recipients = input("To: ")  # nosec

hostname = raw_hostname or "localhost"
port = int(raw_port) if raw_port else SMTP_PORT
recipients = [recipient.strip() for recipient in raw_recipients.split(",")]
lines: list[str] = []

print("Enter message, end with ^D:")
while True:
    try:
        lines.append(input())  # nosec
    except EOFError:
        break

message = "\n".join(lines).encode("utf-8")
print(f"Message length (bytes): {len(message)}")

errors, response = send_sync(
    message,
    sender=raw_sender,
    recipients=recipients,
    hostname=hostname,
    port=port,
    start_tls=False,
)

for recipient, error in errors.items():
    print(f"Recipient refused: {recipient} ({error})")

print(f"Server response: {response}")
