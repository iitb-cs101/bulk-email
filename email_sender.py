from html.parser import HTMLParser
import re
import ssl
import smtplib
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate, make_msgid, parseaddr


_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "dd", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hr", "main", "nav", "ol", "p", "pre",
    "section", "table", "tr", "ul",
})
_IGNORED_TAGS = frozenset({"script", "style", "head", "title"})


class _HTMLToTextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._parts = []
        self._ignored_depth = 0
        self._link_stack = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _IGNORED_TAGS:
            self._ignored_depth += 1
            return
        if self._ignored_depth:
            return
        if tag == "br":
            self._parts.append("\n")
        elif tag == "li":
            self._ensure_newline()
            self._parts.append("- ")
        elif tag in ("td", "th"):
            if self._parts and not self._parts[-1].endswith(("\n", "\t", " ")):
                self._parts.append("\t")
        elif tag in _BLOCK_TAGS:
            self._ensure_blank_line()
        elif tag == "a":
            href = dict(attrs).get("href", "").strip()
            self._link_stack.append((href, len(self._parts)))

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in _IGNORED_TAGS:
            self._ignored_depth = max(0, self._ignored_depth - 1)
            return
        if self._ignored_depth:
            return
        if tag == "a" and self._link_stack:
            href, start_index = self._link_stack.pop()
            if href and href.lower().startswith(("http://", "https://", "mailto:")):
                label = "".join(self._parts[start_index:]).strip()
                target = href[7:] if href.lower().startswith("mailto:") else href
                if target and target not in label:
                    self._parts.append(f" ({target})")
        elif tag == "li":
            self._ensure_newline()
        elif tag in _BLOCK_TAGS:
            self._ensure_blank_line()

    def handle_data(self, data):
        if self._ignored_depth or not data:
            return
        self._parts.append(data)

    def _ensure_newline(self):
        text = "".join(self._parts[-2:])
        if text and not text.endswith("\n"):
            self._parts.append("\n")

    def _ensure_blank_line(self):
        text = "".join(self._parts[-2:])
        if not text:
            return
        if text.endswith("\n\n"):
            return
        if text.endswith("\n"):
            self._parts.append("\n")
        else:
            self._parts.append("\n\n")

    def get_text(self):
        raw = "".join(self._parts)
        lines = [re.sub(r"[ \f\v]+", " ", line).strip() for line in raw.splitlines()]
        collapsed = "\n".join(lines)
        collapsed = re.sub(r"\n{3,}", "\n\n", collapsed).strip()
        return collapsed


def html_to_plain_text(html_body):
    """Convert an HTML email body into a readable plain-text alternative."""
    parser = _HTMLToTextParser()
    parser.feed(html_body or "")
    parser.close()
    text = parser.get_text()
    return text or "This email contains an HTML message."


def wrap_html_document(html_body):
    """Ensure the HTML MIME part is a complete HTML document with UTF-8 charset."""
    content = html_body or ""
    if re.search(r"<html\b", content, re.IGNORECASE):
        return content
    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head><meta charset=\"utf-8\"></head>\n"
        f"<body>{content}</body>\n"
        "</html>\n"
    )


def _sender_domain(*candidates):
    for value in candidates:
        if not value:
            continue
        _, addr = parseaddr(value)
        candidate = addr or value
        if "@" in candidate:
            domain = candidate.rsplit("@", 1)[1].strip()
            if domain:
                return domain
    return None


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

    def build_message(self, to_address, subject, html_body, attachments=None):
        msg = EmailMessage(policy=SMTP)
        msg["From"] = self.from_address
        msg["To"] = to_address
        msg["Subject"] = subject
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=_sender_domain(self.from_address, self.username))

        plain_body = html_to_plain_text(html_body)
        full_html = wrap_html_document(html_body)
        msg.set_content(plain_body, subtype="plain", charset="utf-8", cte="quoted-printable")
        msg.add_alternative(full_html, subtype="html", charset="utf-8", cte="quoted-printable")

        for attachment in attachments or []:
            msg.add_attachment(
                attachment["content"],
                maintype=attachment.get("maintype", "application"),
                subtype=attachment.get("subtype", "octet-stream"),
                filename=attachment["filename"],
            )
        return msg

    def send(self, to_address, subject, html_body, attachments=None):
        if not self.use_tls:
            raise RuntimeError("Enable SMTP TLS to protect account credentials.")
        msg = self.build_message(to_address, subject, html_body, attachments=attachments)

        with smtplib.SMTP(self.host, self.port, timeout=30) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(self.username, self.password)
            server.send_message(msg, from_addr=self.from_address, to_addrs=[to_address])
