import ssl
import smtplib
from email.message import EmailMessage
from email.policy import SMTP


class EmailSender:
    def __init__(self, host, port, username, password, from_address, use_tls=True):
        self.host = host
        self.port = int(port)
        self.username = username
        self.password = password
        self.from_address = from_address
        self.use_tls = use_tls

    @classmethod
    def from_profile(cls, profile):
        host = profile.get("smtp_host")
        username = profile.get("smtp_username")
        password = profile.get("smtp_password")
        from_address = profile.get("from_address") or username
        missing = [name for name, value in {
            "SMTP host": host, "SMTP username": username,
            "SMTP password": password, "From address": from_address,
        }.items() if not value]
        if missing:
            raise RuntimeError("The selected email profile is missing: " + ", ".join(missing))
        if not profile.get("smtp_use_tls", True):
            raise RuntimeError("Enable SMTP TLS to protect account credentials.")
        return cls(
            host, profile.get("smtp_port", 25), username, password, from_address,
            bool(profile.get("smtp_use_tls", True)),
        )

    def send(self, to_address, subject, html_body, attachments=None):
        if not self.use_tls:
            raise RuntimeError("Enable SMTP TLS to protect account credentials.")
        msg = EmailMessage(policy=SMTP)
        msg["From"] = self.from_address
        msg["To"] = to_address
        msg["Subject"] = subject
        msg.set_content("This email contains an HTML message. Please view it in an HTML-capable email client.")
        msg.add_alternative(html_body, subtype="html", charset="utf-8")

        for attachment in attachments or []:
            msg.add_attachment(
                attachment["content"],
                maintype=attachment.get("maintype", "application"),
                subtype=attachment.get("subtype", "octet-stream"),
                filename=attachment["filename"],
            )

        with smtplib.SMTP(self.host, self.port, timeout=30) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(self.username, self.password)
            server.send_message(msg, from_addr=self.from_address, to_addrs=[to_address])
