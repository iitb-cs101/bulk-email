"""Read-only IMAP bounce monitor. Messages are fetched with BODY.PEEK and never changed."""
from __future__ import annotations
import imaplib
import re
import ssl
import threading
import time
from email import policy
from email.parser import BytesParser
from bounce_utils import extract_bounce_details, human_bounce_reason


class IMAPBounceMonitor:
    def __init__(self, store, config_provider=None, profile_id=None):
        self.store = store
        self.config_provider = config_provider
        self.profile_id = profile_id
        self.stop_event = threading.Event()
        self.thread = None
        self.lock = threading.Lock()
        self.last_check = None
        self.last_error = ""
        self.processed = 0

    def config(self):
        if self.config_provider:
            return self.config_provider()
        return {
            "host": "",
            "port": 993,
            "security": "SSL_TLS",
            "username": "",
            "password": "",
            "mailbox": "INBOX",
            "interval": 60,
        }

    def configured(self):
        c = self.config()
        return bool(c["host"] and c["username"] and c["password"] and c["security"] == "SSL_TLS")

    def _connect(self, readonly=True):
        c = self.config()
        if c["security"] != "SSL_TLS":
            raise ValueError("This configuration expects IMAP SSL/TLS (port 993).")
        client = imaplib.IMAP4_SSL(
            c["host"], c["port"], ssl_context=ssl.create_default_context(), timeout=20
        )
        client.login(c["username"], c["password"])
        typ, data = client.select(c["mailbox"], readonly=readonly)
        if typ != "OK":
            client.logout()
            raise RuntimeError(f"Could not open mailbox {c['mailbox']}: {data}")
        return client

    def test_connection(self):
        client = self._connect(readonly=True)
        try:
            typ, data = client.response("UIDVALIDITY")
            return {"ok": True, "mailbox": self.config()["mailbox"], "uidvalidity": data[0].decode() if data and data[0] else ""}
        finally:
            try: client.close()
            except Exception: pass
            client.logout()

    def start(self):
        if not self.configured():
            return False
        self.stop_event.clear()
        if self.thread and self.thread.is_alive():
            return True
        self.thread = threading.Thread(target=self._loop, name="imap-bounce-monitor", daemon=True)
        self.thread.start()
        return True

    def stop(self):
        self.stop_event.set()

    def status(self):
        c = self.config()
        return {"configured": self.configured(), "running": bool(self.thread and self.thread.is_alive()),
                "host": c["host"], "port": c["port"], "mailbox": c["mailbox"],
                "poll_seconds": c["interval"], "last_check": self.last_check,
                "last_error": self.last_error, "processed": self.processed}

    def _loop(self):
        while not self.stop_event.is_set():
            try:
                self.check_once()
                self.last_error = ""
            except Exception as exc:
                self.last_error = str(exc)[:500]
            self.last_check = time.strftime("%Y-%m-%d %H:%M:%S")
            try:
                interval = self.config()["interval"]
            except Exception as exc:
                self.last_error = str(exc)[:500]
                interval = 60
            self.stop_event.wait(interval)

    def check_once(self):
        client = self._connect(readonly=True)
        try:
            typ_v, validity_data = client.response("UIDVALIDITY")
            validity = validity_data[0].decode() if validity_data and validity_data[0] else "unknown"
            config = self.config()
            mailbox = config["mailbox"]
            mailbox_key = f'{config["host"]}:{config["username"]}:{mailbox}:{validity}'
            typ, data = client.uid("search", None, "ALL")
            if typ != "OK":
                raise RuntimeError("Could not search the mailbox.")
            uid_values = [int(x) for x in (data[0] or b"").split() if x.isdigit()]
            baseline = self._get_baseline(mailbox, validity)
            if baseline is None:
                # Do not reinterpret old mail as new bounces on first setup.
                self._set_baseline(mailbox, validity, max(uid_values, default=0))
                return
            for uid_number in uid_values:
                if uid_number <= baseline:
                    continue
                uid = str(uid_number).encode("ascii")
                uid_text = mailbox_key + str(uid_number)
                if self._already_processed(uid_text):
                    continue
                typ, parts = client.uid("fetch", uid, "(BODY.PEEK[])")
                if typ != "OK":
                    continue
                raw = next((p[1] for p in parts if isinstance(p, tuple) and isinstance(p[1], bytes)), None)
                if not raw:
                    continue
                msg = BytesParser(policy=policy.default).parsebytes(raw)
                recipient, diagnostic, status_code = extract_bounce_details(raw)
                action_failed = False
                for part in msg.walk():
                    if part.get_content_type() == "message/delivery-status":
                        payload = part.get_payload()
                        for block in payload if isinstance(payload, list) else []:
                            action_failed = action_failed or str(block.get("Action", "")).lower().strip() == "failed"
                is_failure = action_failed or bool(re.match(r"5\.", status_code or ""))
                subject = str(msg.get("Subject", "")).lower()
                bounce_like = ("undeliver" in subject or "delivery status" in subject or "returned mail" in subject
                               or "failure notice" in subject or "delivery failed" in subject or action_failed)
                if recipient and is_failure and bounce_like:
                    reason = human_bounce_reason(diagnostic, status_code)
                    technical = " ".join(x for x in [f"SMTP status {status_code}" if status_code else "", diagnostic] if x)
                    explanation = reason + (f" Technical details: {technical}" if technical else "")
                    self._mark_latest_matching_run(recipient, explanation)
                self._remember(uid_text)
                self._set_baseline(mailbox, validity, uid_number)
                baseline = uid_number
                self.processed += 1
        finally:
            try: client.close()
            except Exception: pass
            client.logout()

    def _get_baseline(self, mailbox, validity):
        with self.store.connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS imap_monitor_state (mailbox TEXT PRIMARY KEY, uidvalidity TEXT NOT NULL, last_uid INTEGER NOT NULL)")
            row = conn.execute("SELECT uidvalidity,last_uid FROM imap_monitor_state WHERE mailbox=?", (mailbox,)).fetchone()
            if not row or row["uidvalidity"] != validity:
                return None
            return int(row["last_uid"])

    def _set_baseline(self, mailbox, validity, last_uid):
        with self.store.connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS imap_monitor_state (mailbox TEXT PRIMARY KEY, uidvalidity TEXT NOT NULL, last_uid INTEGER NOT NULL)")
            conn.execute("INSERT INTO imap_monitor_state(mailbox,uidvalidity,last_uid) VALUES(?,?,?) ON CONFLICT(mailbox) DO UPDATE SET uidvalidity=excluded.uidvalidity,last_uid=MAX(imap_monitor_state.last_uid,excluded.last_uid)", (mailbox, validity, int(last_uid)))

    def _already_processed(self, uid):
        with self.store.connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS imap_processed_messages (uid TEXT PRIMARY KEY, processed_at TEXT NOT NULL)")
            return conn.execute("SELECT 1 FROM imap_processed_messages WHERE uid=?", (uid,)).fetchone() is not None

    def _remember(self, uid):
        with self.store.connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS imap_processed_messages (uid TEXT PRIMARY KEY, processed_at TEXT NOT NULL)")
            conn.execute("INSERT OR IGNORE INTO imap_processed_messages(uid,processed_at) VALUES(?,?)", (uid, time.strftime("%Y-%m-%d %H:%M:%S")))

    def _mark_latest_matching_run(self, recipient, explanation):
        with self.store.connect() as conn:
            if self.profile_id:
                row = conn.execute("""SELECT r.run_id FROM send_run_recipients r
                    JOIN send_runs s ON s.id=r.run_id
                    WHERE lower(r.email)=lower(?) AND r.status='sent' AND s.profile_id=?
                    ORDER BY s.started_at DESC LIMIT 1""",
                    (recipient.strip(), self.profile_id)).fetchone()
            else:
                row = conn.execute("""SELECT r.run_id FROM send_run_recipients r
                    JOIN send_runs s ON s.id=r.run_id
                    WHERE lower(r.email)=lower(?) AND r.status='sent'
                    ORDER BY s.started_at DESC LIMIT 1""", (recipient.strip(),)).fetchone()
        if row:
            self.store.mark_bounced(row["run_id"], recipient, explanation)


monitor = None
