import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText


class EmailSender:
    def __init__(self, host, port, username, password, from_address, use_tls=True):
        self.host = host
        self.port = int(port)
        self.username = username
        self.password = password
        self.from_address = from_address
        self.use_tls = use_tls

    @classmethod
    def from_environment(cls):
        host = os.getenv("SMTP_HOST")
        port = os.getenv("SMTP_PORT", "25")
        username = os.getenv("SMTP_USERNAME")
        password = os.getenv("SMTP_PASSWORD")
        from_address = os.getenv("FROM_ADDRESS") or username
        use_tls = os.getenv("SMTP_USE_TLS", "true").lower() in ("1", "true", "yes", "on")

        missing = [
            name for name, value in {
                "SMTP_HOST": host,
                "SMTP_USERNAME": username,
                "SMTP_PASSWORD": password,
                "FROM_ADDRESS": from_address,
            }.items() if not value
        ]
        if missing:
            raise RuntimeError(
                "Missing SMTP configuration in .env: " + ", ".join(missing)
            )

        return cls(host, port, username, password, from_address, use_tls)

    def send(self, to_address, subject, html_body):
        msg = MIMEMultipart("alternative")
        msg["From"] = self.from_address
        msg["To"] = to_address
        msg["Subject"] = subject
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        with smtplib.SMTP(self.host, self.port, timeout=30) as server:
            if self.use_tls:
                server.starttls()
            server.login(self.username, self.password)
            server.sendmail(self.from_address, [to_address], msg.as_string())
