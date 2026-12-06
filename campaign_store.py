"""Persistent campaign storage for Bulk Email Manager.

Campaign payloads are stored as JSON plus attachment files on disk. SQLite stores
metadata and send-history summaries; no pickle or executable serialization is used.
"""
from __future__ import annotations

import json
import logging
import mimetypes
import os
import sqlite3
from contextlib import contextmanager
import uuid
import shutil
from datetime import datetime
from pathlib import Path


GLOBAL_SETTING_DEFAULTS = {
    "send_delay_seconds": "0.5",
    "batch_size": "50",
    "batch_pause_seconds": "10",
    "max_upload_bytes": str(300 * 1024 * 1024),
}


class CampaignStore:
    def __init__(self, root: str | Path = "campaign_data", database: str | Path = "bulk_email.sqlite3"):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = Path(database)
        self.run_files = self.root / "send_runs"
        self.run_files.mkdir(parents=True, exist_ok=True)
        self._init_db()
        os.chmod(self.database, 0o600)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.database, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        with self.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS campaigns (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, recipient_count INTEGER NOT NULL,
                subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
                data_path TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS send_runs (
                id TEXT PRIMARY KEY, campaign_id TEXT, campaign_name TEXT,
                subject TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
                total INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0, bounced INTEGER NOT NULL DEFAULT 0, log_path TEXT,
                payload_path TEXT, profile_id TEXT, profile_name TEXT,
                FOREIGN KEY(campaign_id) REFERENCES campaigns(id) ON DELETE SET NULL
            )""")
            columns = {r[1] for r in conn.execute("PRAGMA table_info(send_runs)")}
            if "payload_path" not in columns:
                conn.execute("ALTER TABLE send_runs ADD COLUMN payload_path TEXT")
            if "bounced" not in columns:
                conn.execute("ALTER TABLE send_runs ADD COLUMN bounced INTEGER NOT NULL DEFAULT 0")
            if "subject" not in columns:
                conn.execute("ALTER TABLE send_runs ADD COLUMN subject TEXT NOT NULL DEFAULT ''")
            if "profile_id" not in columns:
                conn.execute("ALTER TABLE send_runs ADD COLUMN profile_id TEXT")
            if "profile_name" not in columns:
                conn.execute("ALTER TABLE send_runs ADD COLUMN profile_name TEXT")
            for row in conn.execute(
                "SELECT id,payload_path FROM send_runs WHERE subject='' AND payload_path IS NOT NULL"
            ).fetchall():
                payload_path = Path(row["payload_path"]).resolve()
                if payload_path.name != "payload.json" or self.run_files.resolve() not in payload_path.parents:
                    continue
                try:
                    payload = json.loads(payload_path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    logging.getLogger(__name__).warning(
                        "Could not migrate subject for send run %s: %s", row["id"], exc
                    )
                    continue
                if not isinstance(payload, dict):
                    logging.getLogger(__name__).warning(
                        "Could not migrate subject for send run %s: invalid payload format", row["id"]
                    )
                    continue
                subject = payload.get("subject", "")
                if isinstance(subject, str) and subject.strip():
                    conn.execute("UPDATE send_runs SET subject=? WHERE id=?", (subject, row["id"]))
            conn.execute("""CREATE TABLE IF NOT EXISTS send_run_recipients (
                run_id TEXT NOT NULL, row_index INTEGER NOT NULL, email TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
                PRIMARY KEY(run_id, row_index),
                FOREIGN KEY(run_id) REFERENCES send_runs(id) ON DELETE CASCADE
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS email_profiles (
                id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                smtp_host TEXT NOT NULL DEFAULT '', smtp_port INTEGER NOT NULL DEFAULT 25,
                smtp_use_tls INTEGER NOT NULL DEFAULT 1, smtp_username TEXT NOT NULL DEFAULT '',
                smtp_password TEXT NOT NULL DEFAULT '', from_address TEXT NOT NULL DEFAULT '',
                imap_host TEXT NOT NULL DEFAULT '', imap_port INTEGER NOT NULL DEFAULT 993,
                imap_security TEXT NOT NULL DEFAULT 'SSL_TLS', imap_username TEXT NOT NULL DEFAULT '',
                imap_password TEXT NOT NULL DEFAULT '', imap_mailbox TEXT NOT NULL DEFAULT 'INBOX',
                imap_poll_seconds INTEGER NOT NULL DEFAULT 60,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS app_preferences (
                key TEXT PRIMARY KEY, value TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS email_templates (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL DEFAULT '',
                subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS contact_groups (
                id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS contacts (
                id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                display_name TEXT NOT NULL DEFAULT '', data_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS contact_group_members (
                group_id TEXT NOT NULL, contact_id TEXT NOT NULL,
                PRIMARY KEY(group_id, contact_id),
                FOREIGN KEY(group_id) REFERENCES contact_groups(id) ON DELETE CASCADE,
                FOREIGN KEY(contact_id) REFERENCES contacts(id) ON DELETE CASCADE
            )""")

    @staticmethod
    def _now():
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def save(self, name, job, subject, body, campaign_id=None):
        name = (name or "").strip()
        if not name:
            raise ValueError("Enter a campaign name.")
        cid = campaign_id or uuid.uuid4().hex
        if not isinstance(cid, str) or len(cid) != 32 or any(ch not in "0123456789abcdef" for ch in cid):
            raise ValueError("Invalid campaign identifier.")
        if campaign_id:
            with self.connect() as conn:
                exists = conn.execute("SELECT 1 FROM campaigns WHERE id=?", (cid,)).fetchone()
            if not exists:
                raise KeyError("Campaign not found.")
        folder = (self.root / cid).resolve()
        attachments_dir = folder / "attachments"
        attachments_dir.mkdir(parents=True, exist_ok=True)

        object_ids = {}
        def persist_attachment(item):
            file_id = uuid.uuid4().hex
            object_ids[id(item)] = file_id
            filename = str(item.get("filename") or "attachment")[:240]
            path = attachments_dir / f"{file_id}.bin"
            path.write_bytes(item.get("content", b""))
            guessed, _ = mimetypes.guess_type(filename)
            maintype, subtype = (guessed or "application/octet-stream").split("/", 1)
            return {"id": file_id, "filename": filename,
                    "maintype": item.get("maintype", maintype),
                    "subtype": item.get("subtype", subtype),
                    "size": len(item.get("content", b""))}

        try:
            common = [persist_attachment(x) for x in job.get("common_attachments", [])]
            personal = [persist_attachment(x) for x in job.get("personalised_files", [])]
            mapping = {}
            for index, items in job.get("personalised_mapping", {}).items():
                mapping[str(index)] = [object_ids[id(item)] for item in items if id(item) in object_ids]
            manifest = {
                "headers": job["headers"], "rows": job["rows"],
                "filename": job.get("filename", "saved-campaign.csv"),
                "common": common, "personal": personal, "mapping": mapping,
                "attachment_identifier": job.get("attachment_identifier"),
                "attachment_report": job.get("attachment_report") or {},
                "additional_data_reports": job.get("additional_data_reports") or [],
            }
            (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            keep_ids = {item["id"] for item in common + personal}
            for blob in attachments_dir.glob("*.bin"):
                if blob.stem not in keep_ids:
                    blob.unlink(missing_ok=True)
            now = self._now()
            with self.connect() as conn:
                existing = conn.execute("SELECT created_at FROM campaigns WHERE id=?", (cid,)).fetchone()
                created = existing["created_at"] if existing else now
                conn.execute("""INSERT INTO campaigns
                    (id,name,created_at,updated_at,recipient_count,subject,body,data_path)
                    VALUES (?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET name=excluded.name, updated_at=excluded.updated_at,
                    recipient_count=excluded.recipient_count, subject=excluded.subject,
                    body=excluded.body, data_path=excluded.data_path""",
                    (cid, name, created, now, len(job["rows"]), subject or "", body or "", str(folder)))
            return cid
        except Exception:
            # Leave an existing campaign untouched where possible; caller receives the error.
            raise

    def list_campaigns(self):
        with self.connect() as conn:
            rows = conn.execute("""SELECT c.*, 
                (SELECT COUNT(*) FROM send_runs s WHERE s.campaign_id=c.id) AS send_count,
                (SELECT status FROM send_runs s WHERE s.campaign_id=c.id ORDER BY started_at DESC LIMIT 1) AS last_status
                FROM campaigns c ORDER BY updated_at DESC""").fetchall()
            return [dict(r) for r in rows]

    def load(self, campaign_id):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        if not row:
            raise KeyError("Campaign not found.")
        folder = Path(row["data_path"]).resolve()
        if self.root.resolve() not in folder.parents:
            raise ValueError("Invalid campaign storage path.")
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        attachments = {}
        for item in manifest["common"] + manifest["personal"]:
            path = folder / "attachments" / f"{item['id']}.bin"
            content = path.read_bytes()
            attachments[item["id"]] = {"filename": item["filename"], "content": content,
                                        "maintype": item["maintype"], "subtype": item["subtype"],
                                        "size": len(content)}
        common = [attachments[x["id"]] for x in manifest["common"]]
        personal = [attachments[x["id"]] for x in manifest["personal"]]
        mapping = {int(k): [attachments[file_id] for file_id in ids]
                   for k, ids in manifest["mapping"].items()}
        job = {"headers": manifest["headers"], "rows": manifest["rows"],
               "filename": manifest["filename"], "common_attachments": common,
               "personalised_files": personal, "personalised_mapping": mapping,
               "attachment_identifier": manifest.get("attachment_identifier"),
               "attachment_report": manifest.get("attachment_report"), "reviewed": False,
               "additional_data_reports": manifest.get("additional_data_reports", [])}
        return {"campaign": dict(row), "job": job}

    def duplicate(self, campaign_id, new_name=None):
        saved=self.load(campaign_id)
        campaign=saved["campaign"]
        name=(new_name or f"{campaign['name']} (Copy)").strip()
        return self.save(name,saved["job"],campaign.get("subject", ""),campaign.get("body", ""))

    def delete(self, campaign_id):
        with self.connect() as conn:
            row = conn.execute("SELECT data_path FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
            if not row:
                raise KeyError("Campaign not found.")
            conn.execute("DELETE FROM campaigns WHERE id=?", (campaign_id,))
            conn.execute("UPDATE send_runs SET campaign_id=NULL WHERE campaign_id=?", (campaign_id,))
        folder = Path(row["data_path"]).resolve()
        if self.root.resolve() in folder.parents:
            import shutil
            shutil.rmtree(folder, ignore_errors=True)

    def add_send_run(self, run_id, campaign_id, campaign_name, total):
        with self.connect() as conn:
            conn.execute("INSERT INTO send_runs (id,campaign_id,campaign_name,started_at,status,total) VALUES (?,?,?,?,?,?)",
                         (run_id, campaign_id, campaign_name, self._now(), "sending", total))

    def finish_send_run(self, run_id, status, sent, failed, log_path):
        with self.connect() as conn:
            conn.execute("UPDATE send_runs SET finished_at=?,status=?,sent=?,failed=?,log_path=? WHERE id=?",
                         (self._now(), status, sent, failed, log_path, run_id))

    def get_run(self, run_id):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM send_runs WHERE id=?", (run_id,)).fetchone()
            return dict(row) if row else None

    def delete_run(self, run_id):
        active_statuses = ("queued", "sending", "pausing")
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM send_runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                raise KeyError("Send history not found.")
            if row["status"] in active_statuses:
                raise ValueError("Active send history cannot be deleted. Stop or pause the send first.")
            run = dict(row)
            cursor = conn.execute(
                "DELETE FROM send_runs WHERE id=? AND status NOT IN (?, ?, ?)",
                (run_id, *active_statuses),
            )
            if not cursor.rowcount:
                raise ValueError("The send became active and could not be deleted.")
            return run

    def list_runs(self, limit=100):
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(
                """SELECT s.*,
                   (SELECT COUNT(*) FROM send_run_recipients r WHERE r.run_id=s.id AND r.status='pending') AS pending,
                   (SELECT COUNT(*) FROM send_run_recipients r WHERE r.run_id=s.id AND r.status='bounced') AS bounced
                   FROM send_runs s ORDER BY started_at DESC LIMIT ?""", (limit,)).fetchall()]

    def list_email_profiles(self):
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM email_profiles ORDER BY created_at,id"
            ).fetchall()]

    def get_email_profile(self, profile_id):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM email_profiles WHERE id=?", (profile_id,)).fetchone()
            return dict(row) if row else None

    def save_email_profile(self, profile_id, name, values):
        now = self._now()
        fields = (
            "smtp_host", "smtp_port", "smtp_use_tls", "smtp_username", "smtp_password",
            "from_address", "imap_host", "imap_port", "imap_security", "imap_username",
            "imap_password", "imap_mailbox", "imap_poll_seconds",
        )
        with self.connect() as conn:
            existing = conn.execute("SELECT id FROM email_profiles WHERE id=?", (profile_id,)).fetchone()
            duplicate = conn.execute(
                "SELECT 1 FROM email_profiles WHERE name=? COLLATE NOCASE AND id!=?",
                (name, profile_id),
            ).fetchone()
            if duplicate:
                raise ValueError("A profile with this name already exists.")
            if existing:
                assignments = ", ".join(f"{field}=?" for field in fields)
                conn.execute(
                    f"UPDATE email_profiles SET name=?,{assignments},updated_at=? WHERE id=?",
                    (name, *(values[field] for field in fields), now, profile_id),
                )
            else:
                columns = ",".join(("id", "name", *fields, "created_at", "updated_at"))
                placeholders = ",".join("?" for _ in range(len(fields) + 4))
                conn.execute(
                    f"INSERT INTO email_profiles ({columns}) VALUES ({placeholders})",
                    (profile_id, name, *(values[field] for field in fields), now, now),
                )
        return self.get_email_profile(profile_id)

    def default_email_profile_id(self):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM app_preferences WHERE key='default_email_profile_id'"
            ).fetchone()
            return row["value"] if row else None

    def set_default_email_profile(self, profile_id):
        with self.connect() as conn:
            if not conn.execute("SELECT 1 FROM email_profiles WHERE id=?", (profile_id,)).fetchone():
                raise KeyError("Email profile not found.")
            conn.execute(
                """INSERT INTO app_preferences(key,value) VALUES('default_email_profile_id',?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (profile_id,),
            )

    def get_global_settings(self, persisted_only=False):
        settings = {} if persisted_only else dict(GLOBAL_SETTING_DEFAULTS)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT key,value FROM app_preferences WHERE key LIKE 'global_setting:%'"
            ).fetchall()
        settings.update({row["key"].partition(":")[2]: row["value"] for row in rows})
        return settings

    def save_global_settings(self, values):
        unknown = set(values) - set(GLOBAL_SETTING_DEFAULTS)
        if unknown:
            raise ValueError(f"Unknown application setting: {sorted(unknown)[0]}")
        if any(not isinstance(value, str) for value in values.values()):
            raise ValueError("Application settings must be saved as text values.")
        with self.connect() as conn:
            conn.executemany(
                """INSERT INTO app_preferences(key,value) VALUES(?,?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                [(f"global_setting:{key}", value) for key, value in values.items()],
            )

    def assign_unprofiled_runs(self, profile_id, profile_name):
        with self.connect() as conn:
            conn.execute(
                "UPDATE send_runs SET profile_id=?,profile_name=? WHERE profile_id IS NULL",
                (profile_id, profile_name),
            )

    def delete_email_profile(self, profile_id):
        with self.connect() as conn:
            profile = conn.execute("SELECT * FROM email_profiles WHERE id=?", (profile_id,)).fetchone()
            if not profile:
                raise KeyError("Email profile not found.")
            if conn.execute("SELECT COUNT(*) FROM email_profiles").fetchone()[0] <= 1:
                raise ValueError("At least one email profile must remain.")
            recoverable = conn.execute(
                """SELECT 1 FROM send_runs
                   WHERE profile_id=? AND status IN
                     ('queued','sending','pausing','paused','cancelled','failed','completed_with_errors')
                     AND (total > sent + failed + bounced OR failed > 0)
                   LIMIT 1""",
                (profile_id,),
            ).fetchone()
            if recoverable:
                raise ValueError("This profile is used by a send that can still be resumed or retried.")
            conn.execute("DELETE FROM email_profiles WHERE id=?", (profile_id,))
            preference = conn.execute(
                "SELECT value FROM app_preferences WHERE key='default_email_profile_id'"
            ).fetchone()
            if preference and preference["value"] == profile_id:
                replacement = conn.execute(
                    "SELECT id FROM email_profiles ORDER BY created_at,id LIMIT 1"
                ).fetchone()
                conn.execute(
                    "UPDATE app_preferences SET value=? WHERE key='default_email_profile_id'",
                    (replacement["id"],),
                )
            return dict(profile)


    def create_durable_run(self, run_id, campaign_id, campaign_name, rows, body, subject,
                           common_attachments, personalised_mapping, profile_id=None, profile_name=None):
        folder = self.run_files / run_id
        folder.mkdir(parents=True, exist_ok=True)
        def save_attachment(item, key):
            filename = str(item.get("filename") or "attachment")[:240]
            path = folder / f"{key}.bin"
            path.write_bytes(item.get("content", b""))
            return {"filename": filename, "maintype": item.get("maintype", "application"),
                    "subtype": item.get("subtype", "octet-stream"), "path": path.name}
        common = [save_attachment(x, f"common_{i}") for i, x in enumerate(common_attachments or [])]
        personal = {}
        for index, items in (personalised_mapping or {}).items():
            personal[str(index)] = [save_attachment(x, f"row{index}_{i}") for i, x in enumerate(items)]
        payload = {"rows": rows, "body": body, "subject": subject or "", "common": common, "personal": personal}
        payload_path = folder / "payload.json"
        payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        now = self._now()
        with self.connect() as conn:
            conn.execute("INSERT INTO send_runs (id,campaign_id,campaign_name,subject,started_at,status,total,payload_path,profile_id,profile_name) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (run_id, campaign_id, campaign_name, subject or "", now, "queued", len(rows), str(payload_path), profile_id, profile_name))
            conn.executemany("INSERT INTO send_run_recipients (run_id,row_index,email,status,updated_at) VALUES (?,?,?,?,?)",
                             [(run_id, i, str(row.get("Email", "")).strip(), "pending", now) for i, row in enumerate(rows)])

    def load_run_payload(self, run_id):
        run = self.get_run(run_id)
        if not run or not run.get("payload_path"):
            raise KeyError("Recoverable send data not found.")
        path = Path(run["payload_path"]).resolve()
        if self.run_files.resolve() not in path.parents or not path.is_file():
            raise ValueError("Send data is unavailable or outside the send storage directory.")
        payload = json.loads(path.read_text(encoding="utf-8"))
        folder = path.parent
        def load_attachment(meta):
            blob = (folder / meta["path"]).resolve()
            if folder not in blob.parents or not blob.is_file():
                raise ValueError("A saved attachment is missing.")
            return {"filename": meta["filename"], "maintype": meta["maintype"],
                    "subtype": meta["subtype"], "content": blob.read_bytes()}
        common = [load_attachment(x) for x in payload["common"]]
        personal = {int(k): [load_attachment(x) for x in v] for k, v in payload["personal"].items()}
        return {"rows": payload["rows"], "body": payload["body"], "subject": payload["subject"],
                "common": common, "personal": personal}

    def recipient_rows(self, run_id):
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM send_run_recipients WHERE run_id=? ORDER BY row_index", (run_id,)).fetchall()]

    def recipient_attachment_counts(self, run_id):
        run = self.get_run(run_id)
        if not run or not run.get("payload_path"):
            return {}
        path = Path(run["payload_path"]).resolve()
        if self.run_files.resolve() not in path.parents or not path.is_file():
            raise ValueError("Send data is unavailable or outside the send storage directory.")
        payload = json.loads(path.read_text(encoding="utf-8"))
        common_count = len(payload.get("common", []))
        personal = payload.get("personal", {})
        return {
            index: common_count + len(personal.get(str(index), []))
            for index in range(len(payload.get("rows", [])))
        }

    def set_recipient(self, run_id, index, status, error="", increment_attempt=False):
        with self.connect() as conn:
            conn.execute("UPDATE send_run_recipients SET status=?,last_error=?,attempts=attempts+?,updated_at=? WHERE run_id=? AND row_index=?",
                         (status, error[:2000], 1 if increment_attempt else 0, self._now(), run_id, index))
            counts = conn.execute("SELECT COUNT(*) total, SUM(status='sent') sent, SUM(status='failed') failed, SUM(status='bounced') bounced FROM send_run_recipients WHERE run_id=?", (run_id,)).fetchone()
            conn.execute("UPDATE send_runs SET total=?,sent=?,failed=?,bounced=? WHERE id=?",
                         (counts["total"], counts["sent"] or 0, counts["failed"] or 0, counts["bounced"] or 0, run_id))

    def mark_bounced(self, run_id, email, explanation):
        with self.connect() as conn:
            rows = conn.execute("SELECT row_index,status FROM send_run_recipients WHERE run_id=? AND lower(email)=lower(?)",
                                (run_id, email.strip())).fetchall()
            changed = []
            for row in rows:
                if row["status"] in ("sent", "bounced"):
                    conn.execute("UPDATE send_run_recipients SET status='bounced',last_error=?,updated_at=? WHERE run_id=? AND row_index=?",
                                 (explanation[:2000], self._now(), run_id, row["row_index"]))
                    changed.append(row["row_index"])
            counts = conn.execute("SELECT COUNT(*) total, SUM(status='sent') sent, SUM(status='failed') failed, SUM(status='bounced') bounced FROM send_run_recipients WHERE run_id=?", (run_id,)).fetchone()
            conn.execute("UPDATE send_runs SET total=?,sent=?,failed=?,bounced=?,status=CASE WHEN status='completed' THEN 'completed_with_errors' ELSE status END WHERE id=?",
                         (counts["total"], counts["sent"] or 0, counts["failed"] or 0, counts["bounced"] or 0, run_id))
            return changed

    def set_run_status(self, run_id, status, log_path=None, finished=False):
        with self.connect() as conn:
            conn.execute("UPDATE send_runs SET status=?,finished_at=?,log_path=COALESCE(?,log_path) WHERE id=?",
                         (status, self._now() if finished else None, log_path, run_id))

    def reset_failed_recipients(self, run_id, indices=None):
        with self.connect() as conn:
            if indices is None:
                conn.execute("UPDATE send_run_recipients SET status='pending',last_error='',updated_at=? WHERE run_id=? AND status='failed'", (self._now(), run_id))
            else:
                for index in indices:
                    conn.execute("UPDATE send_run_recipients SET status='pending',last_error='',updated_at=? WHERE run_id=? AND row_index=? AND status='failed'", (self._now(), run_id, index))
            counts = conn.execute("SELECT SUM(status='sent') sent, SUM(status='failed') failed FROM send_run_recipients WHERE run_id=?", (run_id,)).fetchone()
            conn.execute("UPDATE send_runs SET status='paused',finished_at=NULL,sent=?,failed=? WHERE id=?",
                         (counts["sent"] or 0, counts["failed"] or 0, run_id))

    def get_run_counts(self, run_id):
        with self.connect() as conn:
            r = conn.execute("SELECT COUNT(*) total, SUM(status='sent') sent, SUM(status='failed') failed, SUM(status='bounced') bounced, SUM(status='pending') pending FROM send_run_recipients WHERE run_id=?", (run_id,)).fetchone()
            return {k: (r[k] or 0) for k in ("total", "sent", "failed", "bounced", "pending")}

    def mark_interrupted_runs_paused(self):
        with self.connect() as conn:
            conn.execute("UPDATE send_runs SET status='paused',finished_at=NULL WHERE status IN ('sending','queued','pausing')")


    # Reusable email templates
    def list_templates(self):
        with self.connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM email_templates ORDER BY updated_at DESC")]

    def save_template(self, name, subject, body, category="", template_id=None):
        name = (name or "").strip()
        if not name:
            raise ValueError("Template name is required.")
        now = self._now(); tid = template_id or uuid.uuid4().hex
        with self.connect() as conn:
            if template_id:
                cur = conn.execute("UPDATE email_templates SET name=?,category=?,subject=?,body=?,updated_at=? WHERE id=?",
                                   (name, (category or "").strip(), subject or "", body or "", now, tid))
                if not cur.rowcount: raise KeyError("Template not found.")
            else:
                conn.execute("INSERT INTO email_templates(id,name,category,subject,body,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                             (tid,name,(category or "").strip(),subject or "",body or "",now,now))
        return tid

    def delete_template(self, template_id):
        with self.connect() as conn:
            cur=conn.execute("DELETE FROM email_templates WHERE id=?",(template_id,))
            if not cur.rowcount: raise KeyError("Template not found.")

    # Reusable contact groups. CSV columns are retained as JSON for template variables.
    def import_contacts(self, group_name, description, rows, email_column="Email"):
        group_name=(group_name or "").strip()
        if not group_name: raise ValueError("Group name is required.")
        now=self._now(); gid=None; imported=0; updated=0; skipped=0
        with self.connect() as conn:
            group=conn.execute("SELECT id FROM contact_groups WHERE name=? COLLATE NOCASE",(group_name,)).fetchone()
            if group:
                gid=group["id"]
                conn.execute("UPDATE contact_groups SET description=?,updated_at=? WHERE id=?",(description or "",now,gid))
            else:
                gid=uuid.uuid4().hex
                conn.execute("INSERT INTO contact_groups(id,name,description,created_at,updated_at) VALUES(?,?,?,?,?)",
                             (gid,group_name,description or "",now,now))
            for original_row in rows:
                row = dict(original_row)
                email=(row.get(email_column) or "").strip()
                if not email: skipped+=1; continue
                # Keep a canonical Email field so exported groups can be used directly in Quick Send.
                row["Email"] = email
                display_name = row.get("Name") or row.get("name") or row.get("FullName") or row.get("Full Name") or ""
                existing=conn.execute("SELECT id FROM contacts WHERE email=? COLLATE NOCASE",(email,)).fetchone()
                if existing:
                    cid=existing["id"]; updated+=1
                    conn.execute("UPDATE contacts SET display_name=?,data_json=?,updated_at=? WHERE id=?",
                                 (display_name,json.dumps(row,ensure_ascii=False),now,cid))
                else:
                    cid=uuid.uuid4().hex; imported+=1
                    conn.execute("INSERT INTO contacts(id,email,display_name,data_json,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                                 (cid,email,display_name,json.dumps(row,ensure_ascii=False),now,now))
                conn.execute("INSERT OR IGNORE INTO contact_group_members(group_id,contact_id) VALUES(?,?)",(gid,cid))
        return {"group_id":gid,"imported":imported,"updated":updated,"skipped":skipped,"members":self.group_member_count(gid)}

    def list_groups(self):
        with self.connect() as conn:
            return [dict(r) for r in conn.execute("""SELECT g.*,
                (SELECT COUNT(*) FROM contact_group_members m WHERE m.group_id=g.id) member_count
                FROM contact_groups g ORDER BY g.name COLLATE NOCASE""")]

    def group_contacts(self, group_id):
        with self.connect() as conn:
            group=conn.execute("SELECT * FROM contact_groups WHERE id=?",(group_id,)).fetchone()
            if not group: raise KeyError("Contact group not found.")
            rows=conn.execute("""SELECT c.* FROM contacts c JOIN contact_group_members m ON m.contact_id=c.id
                WHERE m.group_id=? ORDER BY c.email COLLATE NOCASE""",(group_id,)).fetchall()
            return dict(group), [{**dict(r),"data":json.loads(r["data_json"])} for r in rows]

    def group_member_count(self, group_id):
        with self.connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM contact_group_members WHERE group_id=?",(group_id,)).fetchone()[0]

    def delete_group(self, group_id):
        with self.connect() as conn:
            cur=conn.execute("DELETE FROM contact_groups WHERE id=?",(group_id,))
            if not cur.rowcount: raise KeyError("Contact group not found.")

    def analytics(self):
        with self.connect() as conn:
            totals=conn.execute("""SELECT COUNT(*) runs, COALESCE(SUM(total),0) recipients,
                COALESCE(SUM(sent),0) accepted, COALESCE(SUM(failed),0) failed,
                COALESCE(SUM(bounced),0) bounced FROM send_runs""").fetchone()
            statuses=[dict(r) for r in conn.execute("SELECT status,COUNT(*) count FROM send_runs GROUP BY status ORDER BY status")]
            recent=[dict(r) for r in conn.execute("""SELECT id,campaign_name,started_at,status,total,sent,failed,bounced
                FROM send_runs ORDER BY started_at DESC LIMIT 20""")]
            campaign_stats=[dict(r) for r in conn.execute("""SELECT c.id,c.name,COUNT(s.id) runs,
                COALESCE(SUM(s.total),0) recipients,COALESCE(SUM(s.sent),0) accepted,
                COALESCE(SUM(s.failed),0) failed,COALESCE(SUM(s.bounced),0) bounced
                FROM campaigns c LEFT JOIN send_runs s ON s.campaign_id=c.id
                GROUP BY c.id ORDER BY c.updated_at DESC LIMIT 20""")]
            return {"totals":dict(totals),"statuses":statuses,"recent":recent,"campaigns":campaign_stats,
                    "contact_groups":conn.execute("SELECT COUNT(*) FROM contact_groups").fetchone()[0],
                    "contacts":conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],
                    "templates":conn.execute("SELECT COUNT(*) FROM email_templates").fetchone()[0]}


store = CampaignStore()
