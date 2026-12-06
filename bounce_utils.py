"""Helpers for extracting and explaining email delivery failure reports."""
import re
from email import policy
from email.parser import BytesParser

def extract_bounce_details(raw_bytes, fallback_text=""):
    """Extract recipient and diagnostic text from an RFC 3464 DSN or pasted bounce."""
    text = fallback_text or raw_bytes.decode("utf-8", errors="replace")
    recipient = ""
    diagnostic = ""
    status_code = ""
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw_bytes)
        for part in message.walk():
            if part.get_content_type() == "message/delivery-status":
                payload = part.get_payload()
                blocks = payload if isinstance(payload, list) else []
                for block in blocks:
                    recipient = recipient or str(block.get("Final-Recipient", "")).split(";", 1)[-1].strip()
                    recipient = recipient or str(block.get("Original-Recipient", "")).split(";", 1)[-1].strip()
                    diagnostic = diagnostic or str(block.get("Diagnostic-Code", "")).split(";", 1)[-1].strip()
                    status_code = status_code or str(block.get("Status", "")).strip()
    except Exception:
        pass
    if not recipient:
        match = re.search(r"(?:Final-Recipient|Original-Recipient):\s*(?:rfc822\s*;\s*)?([^\s<>;]+@[^\s<>;]+)", text, re.I)
        if match:
            recipient = match.group(1).strip(".,;>")
    if not diagnostic:
        match = re.search(r"Diagnostic-Code:\s*([^\r\n]+(?:\r?\n[ \t]+[^\r\n]+)*)", text, re.I)
        if match:
            diagnostic = " ".join(match.group(1).split())
    if not status_code:
        match = re.search(r"Status:\s*([245]\.[0-9.]+)", text, re.I)
        if match:
            status_code = match.group(1)
    return recipient, diagnostic, status_code


def human_bounce_reason(diagnostic, status_code):
    source = (diagnostic + " " + status_code).lower()
    if "host or domain name not found" in source or "name service error" in source or "5.4.4" in source:
        return "The recipient's email domain could not be found. Check the email address for a typing error."
    if "user unknown" in source or "mailbox unavailable" in source or "no such user" in source or "5.1.1" in source:
        return "The recipient's mailbox does not exist or is unavailable. Check the email address with the recipient."
    if "mailbox full" in source or "quota" in source:
        return "The recipient's mailbox is full. The recipient may need to free up space."
    if "spam" in source or "blocked" in source or "policy" in source:
        return "The recipient's mail server rejected the message because of its security or spam policy."
    return "The recipient's mail server returned this email. See the technical details for the exact reason."

