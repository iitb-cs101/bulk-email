import csv
import html as html_module
import io
import ipaddress
import math
import re
import sqlite3
import shutil
import threading
import time
import uuid
from datetime import datetime
from email.utils import parseaddr
from pathlib import Path
from urllib.parse import urlsplit

from attachments import (MAX_ARCHIVE_FILES, MAX_TOTAL_BYTES, attachment_record,
                          build_mapping, unpack_archive)

from flask import Flask, jsonify, render_template, request
from dotenv import dotenv_values

from email_sender import EmailSender, friendly_connection_error
from campaign_store import GLOBAL_SETTING_DEFAULTS, store
from data_merge import merge_additional_rows
from imap_bounce_monitor import IMAPBounceMonitor

LEGACY_ENV_FILE = Path(__file__).resolve().with_name(".env")

app = Flask(__name__)
profile_bounce_monitors = {}
app.config["MAX_CONTENT_LENGTH"] = int(GLOBAL_SETTING_DEFAULTS["max_upload_bytes"])

@app.before_request
def enforce_local_access():
    try:
        remote_address = ipaddress.ip_address(request.remote_addr or "")
    except ValueError:
        return jsonify(error="This application is available only from this device."), 403
    if remote_address.version == 6 and remote_address.ipv4_mapped:
        remote_address = remote_address.ipv4_mapped
    if not remote_address.is_loopback:
        return jsonify(error="This application is available only from this device."), 403

    host = urlsplit(f"//{request.host}").hostname
    if host not in {"localhost", "127.0.0.1", "::1"}:
        return jsonify(error="This application is available only through localhost."), 403

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        source = request.headers.get("Origin") or request.headers.get("Referer")
        if source:
            parsed_source = urlsplit(source)
            if parsed_source.scheme != request.scheme or parsed_source.netloc.lower() != request.host.lower():
                return jsonify(error="Cross-origin requests are not allowed."), 403


UPLOAD_DIR = Path("uploads")
LOG_DIR = Path("send_logs")
UPLOAD_DIR.mkdir(exist_ok=True)
LOG_DIR.mkdir(exist_ok=True)

jobs = {}
jobs_lock = threading.Lock()
run_lifecycle_lock = threading.Lock()
run_controls = {}

# Supports {{Name}} and #Name. Names are matched exactly to CSV headers.
DOUBLE_VAR_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
HASH_VAR_RE = re.compile(r"(?<![\w#])#([A-Za-z_][A-Za-z0-9 _.-]*)")


def public_settings():
    profiles, default_id = ensure_email_profiles()
    profile = next(profile for profile in profiles if profile["id"] == default_id)
    return {
        "smtp_host": profile["smtp_host"],
        "smtp_port": str(profile["smtp_port"]),
        "smtp_use_tls": bool(profile["smtp_use_tls"]),
        "smtp_username": profile["smtp_username"],
        "smtp_password_set": bool(profile["smtp_password"]),
        "from_address": profile["from_address"],
        "imap_host": profile["imap_host"],
        "imap_port": str(profile["imap_port"]),
        "imap_security": profile["imap_security"],
        "imap_username": profile["imap_username"],
        "imap_password_set": bool(profile["imap_password"]),
        "imap_mailbox": profile["imap_mailbox"],
        "imap_poll_seconds": str(profile["imap_poll_seconds"]),
        **store.get_global_settings(),
    }


def setting_text(data, name, label, preserve_whitespace=False):
    value = data.get(name, "")
    if not isinstance(value, str) or any(char in value for char in ("\r", "\n", "\0")):
        raise ValueError(f"{label} must be a single line of text.")
    return value if preserve_whitespace else value.strip()


def setting_integer(data, name, label, minimum, maximum=2**63 - 1):
    value = data.get(name)
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a whole number.")
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a whole number.") from None
    if parsed < minimum or parsed > maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return str(parsed)


def setting_seconds(data, name, label):
    value = data.get(name)
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a number.")
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number.") from None
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError(f"{label} must be a finite number of at least 0.")
    return str(parsed)


def settings_control_values(data):
    return {
        "send_delay_seconds": setting_seconds(data, "send_delay_seconds", "Email delay"),
        "batch_size": setting_integer(data, "batch_size", "Batch size", 1),
        "batch_pause_seconds": setting_seconds(data, "batch_pause_seconds", "Batch pause"),
        "max_upload_bytes": setting_integer(data, "max_upload_bytes", "Maximum upload size", 1),
    }


def legacy_email_profile(values):
    return {
        "smtp_host": values.get("SMTP_HOST") or "smtp.cse.iitb.ac.in",
        "smtp_port": int(values.get("SMTP_PORT") or "25"),
        "smtp_use_tls": (values.get("SMTP_USE_TLS") or "true").lower() in ("1", "true", "yes", "on"),
        "smtp_username": values.get("SMTP_USERNAME") or "",
        "smtp_password": values.get("SMTP_PASSWORD") or "",
        "from_address": values.get("FROM_ADDRESS") or "",
        "imap_host": values.get("IMAP_HOST") or "imap.cse.iitb.ac.in",
        "imap_port": int(values.get("IMAP_PORT") or "993"),
        "imap_security": (values.get("IMAP_SECURITY") or "SSL_TLS").upper(),
        "imap_username": values.get("IMAP_USERNAME") or values.get("SMTP_USERNAME") or "",
        "imap_password": values.get("IMAP_PASSWORD") or values.get("SMTP_PASSWORD") or "",
        "imap_mailbox": values.get("IMAP_MAILBOX") or "INBOX",
        "imap_poll_seconds": max(30, int(values.get("IMAP_POLL_SECONDS") or "60")),
    }


def default_email_profile():
    return {
        "smtp_host": "smtp.cse.iitb.ac.in", "smtp_port": 25, "smtp_use_tls": True,
        "smtp_username": "example@cse.iitb.ac.in", "smtp_password": "",
        "from_address": "example@cse.iitb.ac.in",
        "imap_host": "imap.cse.iitb.ac.in", "imap_port": 993, "imap_security": "SSL_TLS",
        "imap_username": "example@cse.iitb.ac.in", "imap_password": "",
        "imap_mailbox": "INBOX", "imap_poll_seconds": 60,
    }


def ensure_email_profiles():
    profiles = store.list_email_profiles()
    if not profiles:
        profile = store.save_email_profile(uuid.uuid4().hex, "Default", default_email_profile())
        store.set_default_email_profile(profile["id"])
        profiles = [profile]
    default_id = store.default_email_profile_id()
    if not any(profile["id"] == default_id for profile in profiles):
        default_id = profiles[0]["id"]
        store.set_default_email_profile(default_id)
    default_profile = next(profile for profile in profiles if profile["id"] == default_id)
    store.assign_unprofiled_runs(default_id, default_profile["name"])
    return profiles, default_id


def migrate_legacy_settings():
    profiles = store.list_email_profiles()
    saved_settings = store.get_global_settings(persisted_only=True)
    missing_settings = set(GLOBAL_SETTING_DEFAULTS) - set(saved_settings)
    legacy_values = {}
    if (not profiles or missing_settings) and LEGACY_ENV_FILE.is_file():
        legacy_values = dotenv_values(LEGACY_ENV_FILE)

    if not profiles:
        profile = store.save_email_profile(
            uuid.uuid4().hex, "Default",
            legacy_email_profile(legacy_values) if legacy_values else default_email_profile(),
        )
        store.set_default_email_profile(profile["id"])

    if missing_settings:
        defaults = store.get_global_settings()
        controls = settings_control_values({
            "send_delay_seconds": legacy_values.get("SEND_DELAY_SECONDS") or defaults["send_delay_seconds"],
            "batch_size": legacy_values.get("BATCH_SIZE") or legacy_values.get("SEND_BATCH_SIZE") or defaults["batch_size"],
            "batch_pause_seconds": legacy_values.get("BATCH_PAUSE_SECONDS") or legacy_values.get("SEND_BATCH_PAUSE_SECONDS") or defaults["batch_pause_seconds"],
            "max_upload_bytes": legacy_values.get("MAX_UPLOAD_BYTES") or defaults["max_upload_bytes"],
        })
        store.save_global_settings({key: value for key, value in controls.items() if key in missing_settings})

    profiles, default_id = ensure_email_profiles()
    app.config["MAX_CONTENT_LENGTH"] = int(store.get_global_settings()["max_upload_bytes"])
    return profiles, default_id


def requested_email_profile_id(value, default_id):
    if value is None or value == "":
        return default_id
    if not isinstance(value, str):
        raise ValueError("Profile ID must be a string.")
    return value


def public_email_profile(profile):
    return {
        key: profile[key]
        for key in (
            "id", "name", "smtp_host", "smtp_port", "smtp_use_tls", "smtp_username",
            "from_address", "imap_host", "imap_port", "imap_security", "imap_username",
            "imap_mailbox", "imap_poll_seconds", "created_at", "updated_at",
        )
    } | {
        "smtp_use_tls": bool(profile.get("smtp_use_tls")),
        "smtp_password_set": bool(profile.get("smtp_password")),
        "imap_password_set": bool(profile.get("imap_password")),
    }


def normalized_email_profile(data, existing=None):
    name = setting_text(data, "name", "Profile name")
    if not name or len(name) > 80:
        raise ValueError("Profile name must contain 1 to 80 characters.")

    if not isinstance(data.get("smtp_use_tls"), bool):
        raise ValueError("Use TLS must be selected or cleared.")
    if not data["smtp_use_tls"]:
        raise ValueError("SMTP TLS is required to protect account credentials.")
    security = setting_text(data, "imap_security", "IMAP security").upper()
    if security != "SSL_TLS":
        raise ValueError("IMAP security must be SSL/TLS.")

    clear_smtp = data.get("clear_smtp_password", False)
    clear_imap = data.get("clear_imap_password", False)
    if not isinstance(clear_smtp, bool) or not isinstance(clear_imap, bool):
        raise ValueError("Password clear options must be boolean.")

    def profile_password(key, clear, label):
        value = setting_text(data, key, label, preserve_whitespace=True)
        if clear:
            return ""
        if value:
            return value
        return (existing or {}).get(key, "")

    return name, {
        "smtp_host": setting_text(data, "smtp_host", "SMTP host"),
        "smtp_port": int(setting_integer(data, "smtp_port", "SMTP port", 1, 65535)),
        "smtp_use_tls": int(data["smtp_use_tls"]),
        "smtp_username": setting_text(data, "smtp_username", "SMTP username"),
        "smtp_password": profile_password("smtp_password", clear_smtp, "SMTP password"),
        "from_address": setting_text(data, "from_address", "From address"),
        "imap_host": setting_text(data, "imap_host", "IMAP host"),
        "imap_port": int(setting_integer(data, "imap_port", "IMAP port", 1, 65535)),
        "imap_security": security,
        "imap_username": setting_text(data, "imap_username", "IMAP username"),
        "imap_password": profile_password("imap_password", clear_imap, "IMAP password"),
        "imap_mailbox": setting_text(data, "imap_mailbox", "IMAP mailbox"),
        "imap_poll_seconds": int(setting_integer(data, "imap_poll_seconds", "IMAP poll interval", 30)),
    }


migrate_legacy_settings()


def profile_imap_config(profile_id):
    profile = store.get_email_profile(profile_id)
    if not profile:
        raise RuntimeError("The email profile for this mailbox monitor no longer exists.")
    return {
        "host": profile["imap_host"],
        "port": int(profile["imap_port"]),
        "security": profile["imap_security"],
        "username": profile["imap_username"],
        "password": profile["imap_password"],
        "mailbox": profile["imap_mailbox"],
        "interval": max(30, int(profile["imap_poll_seconds"])),
    }


def profile_bounce_monitor(profile_id):
    monitor = profile_bounce_monitors.get(profile_id)
    if monitor is None:
        monitor = IMAPBounceMonitor(store, lambda: profile_imap_config(profile_id), profile_id=profile_id)
        profile_bounce_monitors[profile_id] = monitor
    return monitor


def sync_profile_bounce_monitors():
    profiles = store.list_email_profiles()
    profile_ids = {profile["id"] for profile in profiles}
    for profile in profiles:
        monitor = profile_bounce_monitor(profile["id"])
        if monitor.configured():
            monitor.start()
        else:
            monitor.stop()
    for profile_id in set(profile_bounce_monitors) - profile_ids:
        profile_bounce_monitors.pop(profile_id).stop()


def extract_variables(html):
    vars_found = []
    for match in DOUBLE_VAR_RE.finditer(html or ""):
        name = match.group(1).strip()
        if name not in vars_found:
            vars_found.append(name)

    # #Name is supported, but avoid treating ordinary hashtags as variables.
    for match in HASH_VAR_RE.finditer(html or ""):
        name = match.group(1).strip()
        # Stop at common punctuation/HTML boundaries.
        name = re.split(r"[\s<>,;:!?()\[\]{}]+", name)[0].strip()
        if name and name not in vars_found:
            vars_found.append(name)
    return vars_found



def replace_variables(html, row, escape_values=True):
    def double_replace(m):
        key = m.group(1).strip()
        value = row.get(key, m.group(0))
        return html_module.escape(str(value), quote=True) if escape_values else str(value)

    html = DOUBLE_VAR_RE.sub(double_replace, html or "")

    def hash_replace(m):
        key = m.group(1).strip()
        value = row.get(key, m.group(0))
        return html_module.escape(str(value), quote=True) if escape_values else str(value)

    return HASH_VAR_RE.sub(hash_replace, html)


def parse_csv(file_storage):
    raw = file_storage.read()
    text = raw.decode("utf-8-sig")
    sample = text[:8192]

    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    headers = reader.fieldnames or []
    headers = [h.strip() if h else "" for h in headers]
    rows = []
    for row_number, raw_row in enumerate(reader, start=2):
        row = {}
        for key, value in raw_row.items():
            if key is None:
                extras = [str(item).strip() for item in (value or []) if str(item or "").strip()]
                if extras:
                    raise ValueError(
                        f"Row {row_number} has extra column(s) without a header. "
                        "Wrap values containing commas in quotes or add a column header."
                    )
                continue
            clean_key = key.strip() if key else ""
            row[clean_key] = (value or "").strip()
        if any(v != "" for v in row.values()):
            rows.append(row)
    return headers, rows



@app.get("/api/templates")
def list_templates():
    return jsonify(templates=store.list_templates())


@app.post("/api/templates")
def save_template():
    data=request.get_json(force=True)
    try:
        template_id=store.save_template(data.get("name"),data.get("subject"),data.get("body"),
                                        data.get("category", ""),data.get("id") or None)
        return jsonify(message="Template saved.",id=template_id)
    except KeyError as exc: return jsonify(error=str(exc)),404
    except Exception as exc: return jsonify(error=str(exc)),400


@app.delete("/api/templates/<template_id>")
def delete_template(template_id):
    try:
        store.delete_template(template_id); return jsonify(message="Template deleted.")
    except KeyError as exc: return jsonify(error=str(exc)),404


@app.get("/api/contact-groups")
def list_contact_groups():
    return jsonify(groups=store.list_groups())


@app.post("/api/contact-groups/preview")
def preview_contact_group():
    uploaded=request.files.get("csv")
    if not uploaded: return jsonify(error="Choose a CSV file."),400
    try:
        headers,rows=parse_csv(uploaded)
        if not headers: return jsonify(error="The CSV appears to be empty or has no header row."),400
        candidates=[h for h in headers if h.strip().lower() in ("email","email address","e-mail","mail")]
        return jsonify(headers=headers,preview=rows[:8],total=len(rows),suggested_email_column=(candidates[0] if candidates else ""))
    except Exception as exc: return jsonify(error=f"Could not read CSV: {exc}"),400


@app.post("/api/contact-groups/import")
def import_contact_group():
    uploaded=request.files.get("csv")
    if not uploaded: return jsonify(error="Choose a CSV file."),400
    try:
        headers,rows=parse_csv(uploaded)
        email_column=request.form.get("email_column", "Email")
        if email_column not in headers: return jsonify(error="Choose a valid email address column."),400
        result=store.import_contacts(request.form.get("name", ""),request.form.get("description", ""),rows,email_column)
        return jsonify(message="Contacts imported into the group.",**result)
    except Exception as exc: return jsonify(error=f"Could not import contacts: {exc}"),400


@app.get("/api/contact-groups/<group_id>/csv")
def export_contact_group(group_id):
    try: group,contacts=store.group_contacts(group_id)
    except KeyError as exc: return jsonify(error=str(exc)),404
    rows=[c["data"] for c in contacts]
    fields=[]
    for row in rows:
        for key in row:
            if key not in fields: fields.append(key)
    if "Email" not in fields: fields.insert(0,"Email")
    output=io.StringIO(); writer=csv.DictWriter(output,fieldnames=fields,extrasaction="ignore")
    writer.writeheader(); writer.writerows(rows)
    from flask import Response
    safe=re.sub(r"[^A-Za-z0-9_-]+","_",group["name"]).strip("_") or "contacts"
    return Response(output.getvalue(),mimetype="text/csv",headers={"Content-Disposition":f'attachment; filename="{safe}.csv"'})


@app.delete("/api/contact-groups/<group_id>")
def delete_contact_group(group_id):
    try: store.delete_group(group_id); return jsonify(message="Contact group deleted.")
    except KeyError as exc: return jsonify(error=str(exc)),404


@app.get("/api/analytics")
def analytics():
    return jsonify(store.analytics())


@app.get("/api/analytics/export.csv")
def export_analytics():
    data=store.analytics(); output=io.StringIO(); writer=csv.writer(output)
    writer.writerow(["Campaign","Send runs","Recipients","Accepted by mail server","Bounced","Sending failures"])
    for item in data["campaigns"]:
        writer.writerow([item["name"],item["runs"],item["recipients"],item["accepted"],item["bounced"],item["failed"]])
    from flask import Response
    return Response(output.getvalue(),mimetype="text/csv",headers={"Content-Disposition":'attachment; filename="campaign-analytics.csv"'})


@app.get("/api/campaigns")
def list_campaigns():
    fields = ("id", "name", "created_at", "updated_at", "recipient_count", "subject", "send_count", "last_status")
    return jsonify(campaigns=[{k: item.get(k) for k in fields} for item in store.list_campaigns()])


@app.post("/api/campaigns")
def save_campaign():
    data = request.get_json(force=True)
    token = data.get("token")
    job = jobs.get(token)
    if not job:
        return jsonify(error="CSV upload has expired or is unavailable."), 400
    try:
        campaign_id = store.save(data.get("name", ""), job,
                                 data.get("subject", ""), data.get("body", ""),
                                 data.get("campaign_id") or None)
        job["campaign_id"] = campaign_id
        job["campaign_name"] = data.get("name", "").strip()
        return jsonify(message="Campaign saved.", campaign_id=campaign_id)
    except Exception as exc:
        return jsonify(error=f"Could not save campaign: {exc}"), 500


@app.get("/api/campaigns/<campaign_id>")
def load_campaign(campaign_id):
    try:
        saved = store.load(campaign_id)
    except KeyError:
        return jsonify(error="Campaign not found."), 404
    except Exception as exc:
        return jsonify(error=f"Could not load campaign: {exc}"), 500
    token = uuid.uuid4().hex
    saved["job"]["campaign_id"] = campaign_id
    saved["job"]["campaign_name"] = saved["campaign"]["name"]
    jobs[token] = saved["job"]
    campaign_public = {k: saved["campaign"].get(k) for k in
                       ("id", "name", "created_at", "updated_at", "recipient_count", "subject", "body")}
    matched = sum(1 for items in saved["job"]["personalised_mapping"].values() if items)
    return jsonify(token=token, campaign=campaign_public, headers=saved["job"]["headers"],
                   row_count=len(saved["job"]["rows"]), preview=saved["job"]["rows"][:3],
                   email_check=analyze_recipient_emails(saved["job"]["rows"]),
                   common_attachments=[x["filename"] for x in saved["job"]["common_attachments"]],
                   personalised_file_count=len(saved["job"]["personalised_files"]),
                   matched_recipients=matched,
                   recipients_without_personalised_attachment=len(saved["job"]["rows"]) - matched,
                   attachment_identifier=saved["job"].get("attachment_identifier"),
                   attachment_report=saved["job"].get("attachment_report") or {},
                   additional_data_reports=saved["job"].get("additional_data_reports") or [])


@app.post("/api/campaigns/<campaign_id>/duplicate")
def duplicate_campaign(campaign_id):
    data=request.get_json(silent=True) or {}
    try:
        new_id=store.duplicate(campaign_id,data.get("name"))
        return jsonify(message="Campaign duplicated.",campaign_id=new_id)
    except KeyError: return jsonify(error="Campaign not found."),404
    except Exception as exc: return jsonify(error=f"Could not duplicate campaign: {exc}"),500


@app.delete("/api/campaigns/<campaign_id>")
def delete_campaign(campaign_id):
    try:
        store.delete(campaign_id)
        return jsonify(message="Campaign deleted.")
    except KeyError:
        return jsonify(error="Campaign not found."), 404
    except Exception as exc:
        return jsonify(error=f"Could not delete campaign: {exc}"), 500


@app.get("/api/history")
def send_history():
    runs = store.list_runs()
    for run in runs:
        run["has_log"] = bool(run.get("log_path"))
        run["recoverable"] = bool(run.get("payload_path"))
        elapsed_seconds, eta_seconds = _run_timing_metrics(run["id"], run, int(run.get("pending") or 0))
        run["elapsed_seconds"] = elapsed_seconds
        run["eta_seconds"] = eta_seconds
        run.pop("payload_path", None)
        run.pop("log_path", None)
    return jsonify(runs=runs)


@app.get("/api/history/<run_id>/log")
def historical_log(run_id):
    return current_send_log(run_id)


def history_artifact_paths(run):
    payload_dir = None
    log_file = None
    payload_path = run.get("payload_path")
    if payload_path:
        path = Path(payload_path).resolve()
        payload_dir = path.parent
        if (path.name != "payload.json" or payload_dir.name != run["id"]
                or payload_dir.parent != store.run_files.resolve()):
            raise ValueError("Stored payload path is outside the send-run directory.")

    log_path = run.get("log_path")
    if log_path:
        log_file = Path(log_path).resolve()
        if log_file.parent != LOG_DIR.resolve() or log_file.name != f'{run["id"]}.csv':
            raise ValueError("Stored log path is outside the send-log directory.")
    return payload_dir, log_file


@app.delete("/api/history/<run_id>")
def delete_send_history(run_id):
    with run_lifecycle_lock:
        with jobs_lock:
            control = run_controls.get(run_id)
            thread = control.get("thread") if control else None
            if thread and thread.is_alive():
                return jsonify(error="Active send history cannot be deleted. Stop or pause the send first."), 409
        existing_run = store.get_run(run_id)
        if not existing_run:
            return jsonify(error="Send history not found."), 404
        try:
            payload_dir, log_file = history_artifact_paths(existing_run)
        except ValueError:
            app.logger.exception("Invalid stored file path for send history %s.", run_id)
            return jsonify(error="Send history contains an invalid stored-file path and was not deleted."), 500
        try:
            store.delete_run(run_id)
        except KeyError:
            return jsonify(error="Send history not found."), 404
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        with jobs_lock:
            run_controls.pop(run_id, None)
            jobs.pop(run_id, None)

    try:
        if payload_dir and payload_dir.exists():
            shutil.rmtree(payload_dir)
        if log_file and log_file.exists():
            log_file.unlink()
    except (OSError, ValueError):
        app.logger.exception("Send history %s was deleted, but stored files could not be fully removed.", run_id)
        return jsonify(error="Send history was deleted, but its stored files could not be fully removed."), 500
    return jsonify(message="Send history deleted.")


def current_send_log(run_id):
    from flask import Response, send_file
    run = store.get_run(run_id)
    if not run or not run.get("log_path"):
        return jsonify(error="Send log is not available."), 404
    path = Path(run["log_path"]).resolve()
    if LOG_DIR.resolve() not in path.parents or not path.is_file():
        return jsonify(error="Send log is not available."), 404
    recipients = store.recipient_rows(run_id)
    if not recipients:
        return send_file(path, as_attachment=True, download_name=path.name)
    attachment_counts = store.recipient_attachment_counts(run_id)
    if not attachment_counts:
        with path.open(newline="", encoding="utf-8") as log_file:
            for entry in csv.DictReader(log_file):
                if entry.get("row") and entry.get("attachment_count"):
                    attachment_counts[int(entry["row"]) - 1] = int(entry["attachment_count"])
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["timestamp", "row", "email", "attachment_count", "status", "error"])
    for recipient in recipients:
        row_index = recipient["row_index"]
        writer.writerow([
            recipient["updated_at"], row_index + 1, recipient["email"],
            attachment_counts.get(row_index, 0), recipient["status"], recipient["last_error"],
        ])
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{path.name}"'},
    )


@app.route("/")
def index():
    return render_template("index.html")


@app.post("/api/upload")
def upload():
    file = request.files.get("csv")
    if not file or not file.filename.lower().endswith(".csv"):
        return jsonify(error="Please upload a CSV file."), 400

    try:
        headers, rows = parse_csv(file)
    except Exception as exc:
        return jsonify(error=f"Could not read CSV: {exc}"), 400

    if not headers:
        return jsonify(error="The CSV has no header row."), 400

    if "Email" not in headers:
        return jsonify(
            error='The CSV must contain an "Email" column.',
            headers=headers
        ), 400

    token = uuid.uuid4().hex
    jobs[token] = {"headers": headers, "rows": rows, "filename": file.filename,
                   "common_attachments": [], "personalised_files": [],
                   "personalised_mapping": {i: [] for i in range(len(rows))},
                   "attachment_identifier": None, "attachment_report": None, "reviewed": False,
                   "additional_data_reports": []}
    return jsonify(
        token=token,
        filename=file.filename,
        headers=headers,
        row_count=len(rows),
        preview=rows[:3],
        email_check=analyze_recipient_emails(rows),
    )


@app.post("/api/additional-data")
def add_campaign_data():
    token = request.form.get("token", "")
    uploaded = request.files.get("csv")
    job = jobs.get(token)
    if not job:
        return jsonify(error="Upload recipients first. The current recipient list is no longer available."), 400
    if not uploaded or not uploaded.filename.lower().endswith(".csv"):
        return jsonify(error="Choose an additional CSV file."), 400
    try:
        extra_headers, extra_rows = parse_csv(uploaded)
        if not extra_headers or not extra_rows:
            raise ValueError("The additional CSV must contain a header row and at least one data row.")
        base_key = request.form.get("base_key", "").strip()
        extra_key = request.form.get("extra_key", "").strip()
        merged, merged_headers, report = merge_additional_rows(
            job["rows"], job["headers"], extra_headers, extra_rows, base_key, extra_key
        )
        job["rows"] = merged
        job["headers"] = merged_headers
        report["filename"] = uploaded.filename
        job.setdefault("additional_data_reports", []).append(report)
        job["reviewed"] = False
        return jsonify(message="Additional recipient data merged successfully.", headers=merged_headers,
                       row_count=len(merged), preview=merged[:3], report=report,
                       email_check=analyze_recipient_emails(merged),
                       reports=job["additional_data_reports"])
    except Exception as exc:
        return jsonify(error=f"Could not merge additional data: {exc}"), 400


@app.post("/api/attachments")
def upload_attachments():
    token = request.form.get("token", "")
    identifier_column = request.form.get("identifier_column", "").strip()
    job = jobs.get(token)
    if not job:
        return jsonify(error="CSV upload has expired or is unavailable."), 400

    if identifier_column and identifier_column not in job["headers"]:
        return jsonify(error="The selected identifier column is not in the CSV."), 400

    try:
        common = []
        total_common = 0
        for uploaded in request.files.getlist("common_files"):
            if not uploaded or not uploaded.filename:
                continue
            content = uploaded.read()
            total_common += len(content)
            common.append(attachment_record(uploaded.filename, content))

        archive_files = []
        archive_names = []
        for uploaded in request.files.getlist("archives"):
            if not uploaded or not uploaded.filename:
                continue
            archive_names.append(uploaded.filename)
            content = uploaded.read()
            archive_files.extend(unpack_archive(uploaded.filename, content))

        if len(archive_files) > MAX_ARCHIVE_FILES:
            raise ValueError(f"Archives contain more than {MAX_ARCHIVE_FILES} files in total.")
        if total_common + sum(len(item["content"]) for item in archive_files) > MAX_TOTAL_BYTES:
            raise ValueError(f"The combined attachment data exceeds the {MAX_TOTAL_BYTES // (1024 * 1024)} MB limit.")
        if len(common) > 100:
            raise ValueError("You can upload at most 100 common attachments at once.")

        mapping_result = {"mapping": {i: [] for i in range(len(job["rows"]))},
                          "unmatched": [], "ambiguous": []}
        if archive_files:
            if not identifier_column:
                raise ValueError("Select the recipient identifier column to match archive files.")
            mapping_result = build_mapping(job["rows"], identifier_column, archive_files)

        job["common_attachments"] = common
        job["personalised_files"] = archive_files
        job["personalised_mapping"] = mapping_result["mapping"]
        job["attachment_identifier"] = identifier_column or None
        job["attachment_report"] = {
            "archive_names": archive_names,
            "unmatched": mapping_result["unmatched"],
            "ambiguous": mapping_result["ambiguous"],
        }
        job["reviewed"] = False

        matched_recipients = sum(1 for files in mapping_result["mapping"].values() if files)
        return jsonify(
            common_count=len(common), personalised_file_count=len(archive_files),
            matched_recipients=matched_recipients,
            recipients_without_personalised_attachment=len(job["rows"]) - matched_recipients,
            unmatched=mapping_result["unmatched"], ambiguous=mapping_result["ambiguous"],
            identifier_column=identifier_column,
        )
    except Exception as exc:
        return jsonify(error=f"Could not process attachments: {exc}"), 400


@app.get("/api/review/<token>")
def recipient_review(token):
    job = jobs.get(token)
    if not job:
        return jsonify(error="CSV upload has expired or is unavailable."), 404

    rows = []
    mapping = job.get("personalised_mapping", {})
    for index, row in enumerate(job["rows"]):
        personal = mapping.get(index, mapping.get(str(index), []))
        names = [item["filename"] for item in job.get("common_attachments", [])]
        names.extend(item["filename"] for item in personal)
        rows.append({
            "row_number": index + 2,
            "identifier": row.get(job.get("attachment_identifier") or "", ""),
            "name": row.get("Name") or row.get("name") or "",
            "email": row.get("Email", ""),
            "attachments": names,
            "personalised_count": len(personal),
        })

    report = job.get("attachment_report") or {"unmatched": [], "ambiguous": []}
    job["reviewed"] = True
    return jsonify(
        recipients=rows,
        recipient_count=len(rows),
        common_attachments=[a["filename"] for a in job.get("common_attachments", [])],
        personalised_file_count=len(job.get("personalised_files", [])),
        unmatched=report.get("unmatched", []),
        ambiguous=report.get("ambiguous", []),
        identifier_column=job.get("attachment_identifier"),
        send_stats=_send_plan_stats(len(rows)),
    )


@app.post("/api/validate")
def validate():
    data = request.get_json(force=True)
    token = data.get("token")
    body = data.get("body", "")
    subject = data.get("subject", "")

    job = jobs.get(token)
    if not job:
        return jsonify(error="CSV upload has expired or is unavailable."), 400

    variables = list(dict.fromkeys(extract_variables(body) + extract_variables(subject)))
    headers = job["headers"]
    missing = [v for v in variables if v not in headers]
    missing_values = []
    for i, row in enumerate(job["rows"], start=2):
        for variable in variables:
            if variable in headers and not str(row.get(variable, "")).strip():
                missing_values.append({"row": i, "email": row.get("Email", ""), "field": variable})
                if len(missing_values) >= 100:
                    break
        if len(missing_values) >= 100:
            break

    empty_emails = []
    for i, row in enumerate(job["rows"], start=2):
        if not row.get("Email", "").strip():
            empty_emails.append(i)

    return jsonify(
        valid=(not missing and not missing_values and not empty_emails and bool(subject.strip())),
        variables=variables,
        missing_variables=missing,
        missing_values=missing_values,
        missing_value_count=sum(1 for row in job["rows"] for variable in variables if variable in headers and not str(row.get(variable, "")).strip()),
        empty_email_rows=empty_emails[:50],
        empty_email_count=len(empty_emails),
        row_count=len(job["rows"]),
        subject_present=bool(subject.strip()),
    )


@app.post("/api/preview")
def preview():
    data = request.get_json(force=True)
    token = data.get("token")
    body = data.get("body", "")
    subject = data.get("subject", "")

    job = jobs.get(token)
    if not job:
        return jsonify(error="CSV upload has expired or is unavailable."), 400

    if not job["rows"]:
        return jsonify(error="The CSV contains no data rows."), 400

    previews = []
    for row in job["rows"][:3]:
        previews.append({
            "to": row.get("Email", ""),
            "subject": replace_variables(subject, row, escape_values=False),
            "body": replace_variables(body, row),
        })
    return jsonify(previews=previews)


@app.post("/api/test-email")
def test_email():
    data = request.get_json(force=True)
    token = data.get("token")
    profile_id = data.get("profile_id")
    body = data.get("body", "")
    subject = data.get("subject", "")
    test_address = data.get("test_address", "").strip()
    row_index = int(data.get("row_index", 0))

    if not test_address:
        return jsonify(error="Enter a test email address."), 400

    job = jobs.get(token)
    if not job or not job["rows"]:
        return jsonify(error="Upload a CSV with at least one data row first."), 400

    if row_index < 0 or row_index >= len(job["rows"]):
        return jsonify(error="Invalid preview row."), 400

    variables = list(dict.fromkeys(extract_variables(body) + extract_variables(subject)))
    missing = [v for v in variables if v not in job["headers"]]
    if missing:
        return jsonify(error="Unknown variables: " + ", ".join(missing)), 400
    blank_fields = [v for v in variables if not str(job["rows"][row_index].get(v, "")).strip()]
    if blank_fields:
        return jsonify(error="The selected sample recipient has blank values for: " + ", ".join(blank_fields)), 400

    if not subject.strip():
        return jsonify(error="Subject cannot be blank when sending."), 400

    _, default_profile_id = ensure_email_profiles()
    try:
        profile_id = requested_email_profile_id(profile_id, default_profile_id)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    profile = store.get_email_profile(profile_id)
    if not profile:
        return jsonify(error="Select a valid email profile."), 400
    try:
        sender = EmailSender.from_profile(profile)
    except (RuntimeError, ValueError) as exc:
        return jsonify(error=str(exc)), 400

    row = job["rows"][row_index]
    try:
        sender.send(
            to_address=test_address,
            subject=replace_variables(subject, row, escape_values=False),
            html_body=replace_variables(body, row),
            attachments=(job.get("common_attachments", []) +
                         job.get("personalised_mapping", {}).get(row_index, [])),
        )
        return jsonify(message=f"Test email sent to {test_address}.")
    except Exception as exc:
        return jsonify(error=f"Test email failed: {exc}"), 500


def _control(run_id):
    with jobs_lock:
        return run_controls.setdefault(run_id, {
            "pause": threading.Event(),
            "stop": threading.Event(),
            "thread": None,
        })


def _send_plan_stats(total, delay=None, batch_size=None, batch_pause=None):
    settings = store.get_global_settings()
    email_delay = max(0.0, float(settings["send_delay_seconds"] if delay is None else delay))
    size = max(1, int(settings["batch_size"] if batch_size is None else batch_size))
    pause = max(0.0, float(settings["batch_pause_seconds"] if batch_pause is None else batch_pause))
    total_emails = max(0, int(total or 0))
    batch_count = math.ceil(total_emails / size) if total_emails > 0 else 0
    estimated_total = (
        total_emails * 1.0
        + max(0, total_emails - 1) * email_delay
        + max(0, batch_count - 1) * pause
    ) if total_emails > 0 else 0.0
    return {
        "total_emails": total_emails,
        "send_delay_seconds": email_delay,
        "batch_size": size,
        "batch_count": batch_count,
        "batch_pause_seconds": pause,
        "estimated_total_seconds": round(estimated_total, 1),
    }


def _iso_duration_seconds(started_at, finished_at=None):
    if not started_at:
        return None
    try:
        start_dt = datetime.fromisoformat(started_at)
        end_dt = datetime.fromisoformat(finished_at) if finished_at else datetime.now(start_dt.tzinfo)
        return max(0.0, (end_dt - start_dt).total_seconds())
    except ValueError:
        return None


def _run_timing_metrics(run_id, run, pending):
    state = run["status"]
    finished = state in ("completed", "completed_with_errors", "cancelled", "failed")
    active = state in ("queued", "sending", "pausing")
    now_mono = time.monotonic()

    with jobs_lock:
        control = run_controls.get(run_id)
        snapshot = dict(control) if control else {}
        recent = list(control.get("recent_send_durations") or []) if control else []

    elapsed_seconds = None
    run_started_mono = snapshot.get("run_started_mono")
    if run_started_mono is not None:
        if finished and snapshot.get("run_finished_mono") is not None:
            elapsed_seconds = max(0.0, snapshot["run_finished_mono"] - run_started_mono)
        elif state == "paused" and snapshot.get("paused_mono") is not None:
            elapsed_seconds = max(0.0, snapshot["paused_mono"] - run_started_mono)
        elif active:
            elapsed_seconds = max(0.0, now_mono - run_started_mono)
    if elapsed_seconds is None:
        if finished:
            elapsed_seconds = _iso_duration_seconds(run.get("started_at"), run.get("finished_at"))
        elif active:
            elapsed_seconds = _iso_duration_seconds(run.get("started_at"))

    eta_seconds = None
    if finished:
        eta_seconds = 0.0
    elif active and pending > 0:
        settings = store.get_global_settings()
        delay = float(snapshot.get("delay", settings["send_delay_seconds"]))
        batch_size = max(1, int(snapshot.get("batch_size", settings["batch_size"])))
        batch_pause = float(snapshot.get("batch_pause", settings["batch_pause_seconds"]))
        avg_send = (sum(recent) / len(recent)) if recent else 1.0
        session_processed = int(snapshot.get("session_processed") or 0)
        in_flight_start = snapshot.get("in_flight_started_mono")
        in_flight_elapsed = min(avg_send, max(0.0, now_mono - in_flight_start)) if in_flight_start is not None else 0.0
        wait_until_mono = snapshot.get("wait_until_mono")
        current_wait_remaining = max(0.0, wait_until_mono - now_mono) if wait_until_mono is not None else 0.0
        remaining_send = max(0.0, pending * avg_send - in_flight_elapsed)
        remaining_delays = max(0, pending - 1) * delay
        remaining_batches = ((session_processed + pending - 1) // batch_size) - (session_processed // batch_size)
        remaining_batch_pauses = max(0, remaining_batches) * batch_pause
        eta_seconds = max(0.0, current_wait_remaining + remaining_send + remaining_delays + remaining_batch_pauses)

    return (
        round(elapsed_seconds, 1) if elapsed_seconds is not None else None,
        round(eta_seconds, 1) if eta_seconds is not None else None,
    )


def start_durable_worker(run_id):
    control = _control(run_id)
    with jobs_lock:
        if control.get("thread") and control["thread"].is_alive():
            return False
        control["pause"].clear()
        control["stop"].clear()
        now_mono = time.monotonic()
        if control.get("run_started_mono") is None:
            control["run_started_mono"] = now_mono
        control["run_finished_mono"] = None
        control["paused_mono"] = None
        control["session_started_mono"] = now_mono
        control["session_processed"] = 0
        control["recent_send_durations"] = []
        control["in_flight_started_mono"] = None
        control["wait_until_mono"] = None
        thread = threading.Thread(target=run_send_job, args=(run_id,), daemon=True)
        control["thread"] = thread
    thread.start()
    return True


def run_send_job(run_id):
    control = _control(run_id)
    try:
        payload = store.load_run_payload(run_id)
        run = store.get_run(run_id)
        profile = store.get_email_profile(run["profile_id"]) if run and run.get("profile_id") else None
        if not profile:
            raise RuntimeError("The email profile for this send no longer exists.")
        sender = EmailSender.from_profile(profile)
        settings = store.get_global_settings()
        delay = max(0.0, float(settings["send_delay_seconds"]))
        batch_size = max(1, int(settings["batch_size"]))
        batch_pause = max(0.0, float(settings["batch_pause_seconds"]))
        with jobs_lock:
            control["delay"] = delay
            control["batch_size"] = batch_size
            control["batch_pause"] = batch_pause
        log_path = LOG_DIR / f"{run_id}.csv"
        write_header = not log_path.exists() or log_path.stat().st_size == 0
        store.set_run_status(run_id, "sending", finished=False)
        with log_path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if write_header:
                writer.writerow(["timestamp", "row", "email", "attachment_count", "status", "error"])
            processed_this_run = 0
            pending_recipients = [r for r in store.recipient_rows(run_id) if r["status"] == "pending"]
            for pos, recipient in enumerate(pending_recipients):
                if control["stop"].is_set():
                    store.set_run_status(run_id, "cancelled", str(log_path), finished=True)
                    with jobs_lock:
                        control["run_finished_mono"] = time.monotonic()
                        control["in_flight_started_mono"] = None
                        control["wait_until_mono"] = None
                    break
                if control["pause"].is_set():
                    store.set_run_status(run_id, "paused", str(log_path), finished=False)
                    with jobs_lock:
                        control["paused_mono"] = time.monotonic()
                        control["in_flight_started_mono"] = None
                        control["wait_until_mono"] = None
                    break
                idx = recipient["row_index"]
                row = payload["rows"][idx]
                address = row.get("Email", "").strip()
                attachments = payload["common"] + payload["personal"].get(idx, [])
                send_started = time.monotonic()
                with jobs_lock:
                    control["in_flight_started_mono"] = send_started
                    control["wait_until_mono"] = None
                try:
                    sender.send(to_address=address, subject=replace_variables(payload["subject"], row, escape_values=False),
                                html_body=replace_variables(payload["body"], row), attachments=attachments)
                    result, error = "sent", ""
                except Exception as exc:
                    result, error = "failed", str(exc)
                send_duration = max(0.0, time.monotonic() - send_started)
                store.set_recipient(run_id, idx, result, error, increment_attempt=True)
                writer.writerow([datetime.now().isoformat(timespec="seconds"), idx + 1, address,
                                 len(attachments), result, error])
                f.flush()
                processed_this_run += 1
                with jobs_lock:
                    control["in_flight_started_mono"] = None
                    control["session_processed"] = processed_this_run
                    recent = control.setdefault("recent_send_durations", [])
                    recent.append(send_duration)
                    if len(recent) > 15:
                        del recent[:-15]
                has_more = pos < len(pending_recipients) - 1
                if not has_more:
                    continue
                hit_batch_boundary = (processed_this_run % batch_size == 0) and batch_pause > 0
                total_wait = (delay if delay > 0 else 0.0) + (batch_pause if hit_batch_boundary else 0.0)
                if total_wait > 0:
                    with jobs_lock:
                        control["wait_until_mono"] = time.monotonic() + total_wait
                    if delay and control["pause"].wait(delay):
                        store.set_run_status(run_id, "paused", str(log_path), finished=False)
                        with jobs_lock:
                            control["paused_mono"] = time.monotonic()
                            control["wait_until_mono"] = None
                        break
                    if hit_batch_boundary and control["pause"].wait(batch_pause):
                        store.set_run_status(run_id, "paused", str(log_path), finished=False)
                        with jobs_lock:
                            control["paused_mono"] = time.monotonic()
                            control["wait_until_mono"] = None
                        break
                    with jobs_lock:
                        control["wait_until_mono"] = None
            else:
                counts = store.get_run_counts(run_id)
                final = "completed_with_errors" if (counts["failed"] or counts.get("bounced")) else "completed"
                store.set_run_status(run_id, final, str(log_path), finished=True)
                with jobs_lock:
                    control["run_finished_mono"] = time.monotonic()
                    control["in_flight_started_mono"] = None
                    control["wait_until_mono"] = None
        counts = store.get_run_counts(run_id)
        run = store.get_run(run_id)
        if counts["pending"] == 0 and run["status"] in ("paused", "cancelled"):
            final_state = "completed_with_errors" if (counts["failed"] or counts.get("bounced")) else "completed"
            store.set_run_status(run_id, final_state, str(log_path), finished=True)
            with jobs_lock:
                control["run_finished_mono"] = time.monotonic()
                control["in_flight_started_mono"] = None
            run = store.get_run(run_id)
        with jobs_lock:
            jobs[run_id] = {"status": run["status"], "processed": counts["sent"] + counts["failed"] + counts.get("bounced", 0),
                            "sent": counts["sent"], "failed": counts["failed"], "bounced": counts.get("bounced", 0), "pending": counts["pending"],
                            "total": counts["total"], "finished": run["status"] in
                            ("completed", "completed_with_errors", "cancelled", "failed"), "log_file": str(log_path)}
    except Exception as exc:
        store.set_run_status(run_id, "failed", finished=True)
        with jobs_lock:
            control["run_finished_mono"] = time.monotonic()
            control["in_flight_started_mono"] = None
            jobs[run_id] = {"status": "failed", "finished": True, "fatal_error": str(exc)}


# Runs interrupted by a server restart are made resumable, never silently restarted.
store.mark_interrupted_runs_paused()


@app.post("/api/send")
def send():
    data = request.get_json(force=True)
    token, body, subject = data.get("token"), data.get("body", ""), data.get("subject", "")
    job = jobs.get(token)
    if not job:
        return jsonify(error="CSV upload has expired or is unavailable."), 400
    if not job.get("reviewed"):
        return jsonify(error="Review the recipient list and attachments before sending."), 400
    variables = list(dict.fromkeys(extract_variables(body) + extract_variables(subject)))
    missing = [v for v in variables if v not in job["headers"]]
    if missing:
        return jsonify(error="Unknown variables: " + ", ".join(missing)), 400
    missing_values = [{"row": i + 2, "email": row.get("Email", ""), "fields": [v for v in variables if not str(row.get(v, "")).strip()]}
                      for i, row in enumerate(job["rows"]) if any(not str(row.get(v, "")).strip() for v in variables)]
    if missing_values:
        return jsonify(error=f"Some recipients have blank values for fields used in the email ({len(missing_values)} affected). Correct the additional data before sending.", missing_rows=missing_values[:50]), 400
    if not subject.strip() or not job["rows"]:
        return jsonify(error="Subject and at least one recipient are required."), 400
    empty_rows = [i for i, row in enumerate(job["rows"], start=2) if not row.get("Email", "").strip()]
    if empty_rows:
        return jsonify(error=f"{len(empty_rows)} CSV row(s) have a blank Email field.", rows=empty_rows[:50]), 400
    report = job.get("attachment_report") or {}
    if report.get("ambiguous"):
        return jsonify(error="Resolve ambiguous recipient attachment matches before sending.", ambiguous=report["ambiguous"]), 400
    _, default_profile_id = ensure_email_profiles()
    try:
        profile_id = requested_email_profile_id(data.get("profile_id"), default_profile_id)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    with run_lifecycle_lock:
        profile = store.get_email_profile(profile_id)
        if not profile:
            return jsonify(error="Select a valid email profile."), 400
        try:
            EmailSender.from_profile(profile)
        except (RuntimeError, ValueError) as exc:
            return jsonify(error=str(exc)), 400
        run_id = uuid.uuid4().hex
        try:
            store.create_durable_run(run_id, job.get("campaign_id"), job.get("campaign_name"), job["rows"],
                                     body, subject, job.get("common_attachments", []), job.get("personalised_mapping", {}),
                                     profile_id, profile["name"])
        except Exception as exc:
            return jsonify(error=f"Could not prepare durable send queue: {exc}"), 500
        start_durable_worker(run_id)
    return jsonify(job_id=run_id)


@app.post("/api/pause/<job_id>")
def pause_send(job_id):
    if not store.get_run(job_id):
        return jsonify(error="Send run not found."), 404
    _control(job_id)["pause"].set()
    store.set_run_status(job_id, "pausing", finished=False)
    return jsonify(message="Pause requested. The current email, if any, will finish first.")


@app.post("/api/resume/<job_id>")
def resume_send(job_id):
    with run_lifecycle_lock:
        if not store.get_run(job_id):
            return jsonify(error="Send run not found."), 404
        if store.get_run_counts(job_id)["pending"] == 0:
            return jsonify(error="There are no pending recipients to send."), 400
        store.set_run_status(job_id, "queued", finished=False)
        start_durable_worker(job_id)
        return jsonify(message="Sending resumed for pending recipients only.")


@app.post("/api/retry/<job_id>")
def retry_failed(job_id):
    with run_lifecycle_lock:
        if not store.get_run(job_id):
            return jsonify(error="Send run not found."), 404
        data = request.get_json(silent=True) or {}
        indices = data.get("indices")
        if indices is not None and (not isinstance(indices, list) or any(not isinstance(x, int) for x in indices)):
            return jsonify(error="indices must be a list of zero-based recipient indexes."), 400
        counts_before = store.get_run_counts(job_id)
        if counts_before["failed"] == 0:
            return jsonify(error="There are no failed recipients to retry."), 400
        if counts_before["pending"] > 0:
            return jsonify(error="Resume pending recipients first. Retrying failures is kept separate to avoid mixing the two operations."), 400
        store.reset_failed_recipients(job_id, indices)
        if store.get_run_counts(job_id)["pending"] == 0:
            return jsonify(error="There are no selected failed recipients to retry."), 400
        store.set_run_status(job_id, "queued", finished=False)
        start_durable_worker(job_id)
        return jsonify(message="Retry started for failed recipients only.")


@app.get("/api/status/<job_id>")
def status(job_id):
    run = store.get_run(job_id)
    if not run:
        return jsonify(error="Job not found."), 404
    counts = store.get_run_counts(job_id)
    state = run["status"]
    elapsed_seconds, eta_seconds = _run_timing_metrics(job_id, run, counts["pending"])
    with jobs_lock:
        control = run_controls.get(job_id)
        delay = control.get("delay") if control else None
        batch_size = control.get("batch_size") if control else None
        batch_pause = control.get("batch_pause") if control else None
    send_stats = _send_plan_stats(counts["total"], delay=delay, batch_size=batch_size, batch_pause=batch_pause)
    return jsonify(status=state, profile_name=run.get("profile_name"),
                    processed=counts["sent"] + counts["failed"] + counts.get("bounced", 0), sent=counts["sent"],
                    failed=counts["failed"], bounced=counts.get("bounced", 0), pending=counts["pending"], total=counts["total"],
                    finished=state in ("completed", "completed_with_errors", "cancelled", "failed"),
                    started_at=run.get("started_at"), finished_at=run.get("finished_at"),
                    elapsed_seconds=elapsed_seconds, eta_seconds=eta_seconds, send_stats=send_stats,
                    log_file=run.get("log_path"), recipients=store.recipient_rows(job_id))





@app.post("/api/cancel/<job_id>")
def cancel(job_id):
    if not store.get_run(job_id):
        return jsonify(error="Job not found."), 404
    _control(job_id)["stop"].set()
    return jsonify(message="Cancellation requested. The current email, if any, will finish first.")


@app.get("/api/log/<job_id>")
def log(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job.get("log_file"):
            return jsonify(error="Log is not ready."), 404
    return current_send_log(job_id)


@app.get("/api/bounce-monitor/status")
def bounce_monitor_status():
    profiles, default_id = ensure_email_profiles()
    monitors = []
    for profile in profiles:
        monitor = profile_bounce_monitor(profile["id"])
        status_data = monitor.status()
        monitors.append({
            "profile_id": profile["id"],
            "profile_name": profile["name"],
            **status_data,
        })
    return jsonify(profiles=monitors, default_profile_id=default_id)


@app.post("/api/bounce-monitor/test")
def bounce_monitor_test():
    data = request.get_json(silent=True) or {}
    _, default_id = ensure_email_profiles()
    try:
        profile_id = requested_email_profile_id(data.get("profile_id"), default_id)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    if not store.get_email_profile(profile_id):
        return jsonify(error="Select a valid email profile."), 400
    monitor = profile_bounce_monitor(profile_id)
    try:
        return jsonify(message="IMAP connection successful.", **monitor.test_connection())
    except Exception as exc:
        return jsonify(error=f"IMAP connection failed: {exc}"), 400


@app.get("/api/profiles")
def list_email_profiles():
    profiles, default_id = ensure_email_profiles()
    return jsonify(
        profiles=[public_email_profile(profile) for profile in profiles],
        default_profile_id=default_id,
    )


@app.post("/api/profiles")
def create_email_profile():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Profile settings must be sent as a JSON object."), 400
    profiles, default_id = ensure_email_profiles()
    profile_id = uuid.uuid4().hex
    if "smtp_host" in data:
        try:
            name, values = normalized_email_profile(data, existing=None)
            profile = store.save_email_profile(profile_id, name, values)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        sync_profile_bounce_monitors()
        return jsonify(profile=public_email_profile(profile)), 201

    try:
        source_id = requested_email_profile_id(data.get("clone_from_id"), default_id)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    source = store.get_email_profile(source_id)
    if not source:
        return jsonify(error="The profile to copy was not found."), 404
    try:
        name = setting_text(data, "name", "Profile name")
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    if not name:
        existing_names = {profile["name"].casefold() for profile in profiles}
        suffix = 2
        name = f"Profile {suffix}"
        while name.casefold() in existing_names:
            suffix += 1
            name = f"Profile {suffix}"
    values = {key: source[key] for key in (
        "smtp_host", "smtp_port", "smtp_use_tls", "smtp_username", "smtp_password", "from_address",
        "imap_host", "imap_port", "imap_security", "imap_username", "imap_password",
        "imap_mailbox", "imap_poll_seconds",
    )}
    try:
        profile = store.save_email_profile(profile_id, name, values)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    sync_profile_bounce_monitors()
    return jsonify(profile=public_email_profile(profile)), 201


@app.put("/api/profiles/<profile_id>")
def update_email_profile(profile_id):
    existing = store.get_email_profile(profile_id)
    if not existing:
        return jsonify(error="Email profile not found."), 404
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Profile settings must be sent as a JSON object."), 400
    try:
        name, values = normalized_email_profile(data, existing)
        profile = store.save_email_profile(profile_id, name, values)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    sync_profile_bounce_monitors()
    return jsonify(profile=public_email_profile(profile))


@app.delete("/api/profiles/<profile_id>")
def delete_email_profile(profile_id):
    with run_lifecycle_lock:
        try:
            store.delete_email_profile(profile_id)
        except KeyError as exc:
            return jsonify(error=str(exc)), 404
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
    profiles, default_id = ensure_email_profiles()
    sync_profile_bounce_monitors()
    return jsonify(
        message="Email profile deleted.",
        profiles=[public_email_profile(profile) for profile in profiles],
        default_profile_id=default_id,
    )


@app.put("/api/profiles/<profile_id>/default")
def set_default_email_profile(profile_id):
    try:
        store.set_default_email_profile(profile_id)
    except KeyError as exc:
        return jsonify(error=str(exc)), 404
    return jsonify(message="Default sending profile updated.", default_profile_id=profile_id)


@app.get("/api/settings")
def get_app_settings():
    return jsonify(settings=public_settings())


@app.put("/api/settings")
def update_app_settings():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Settings must be sent as a JSON object."), 400
    try:
        updates = settings_control_values(data)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    try:
        store.save_global_settings(updates)
    except sqlite3.Error as exc:
        return jsonify(error=f"Could not save application settings: {exc}"), 500
    app.config["MAX_CONTENT_LENGTH"] = int(updates["max_upload_bytes"])
    return jsonify(message="Settings saved. Send controls apply to new runs.",
                   settings=public_settings())


def _extract_valid_email(value):
    _, addr = parseaddr(value or "")
    addr = (addr or "").strip()
    if not addr or "@" not in addr or any(char.isspace() for char in addr):
        return ""
    local, domain = addr.rsplit("@", 1)
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        return ""
    return addr


def analyze_recipient_emails(rows):
    """Detect blank, malformed, and duplicate Email values with 1-based spreadsheet row numbers."""
    blank_rows = []
    invalid = []
    seen = {}
    for index, row in enumerate(rows or []):
        row_number = index + 2
        raw_email = (row.get("Email") or "").strip()
        if not raw_email:
            blank_rows.append(row_number)
            continue
        valid_email = _extract_valid_email(raw_email)
        if not valid_email:
            invalid.append({"row": row_number, "email": raw_email})
            continue
        key = valid_email.casefold()
        if key not in seen:
            seen[key] = {"email": valid_email, "rows": []}
        seen[key]["rows"].append(row_number)
    duplicates = [entry for entry in seen.values() if len(entry["rows"]) > 1]
    return {
        "blank_rows": blank_rows,
        "invalid": invalid,
        "duplicates": duplicates,
    }


def _resolve_candidate_profile(data):
    if not isinstance(data, dict):
        raise ValueError("Settings must be sent as a JSON object.")
    profile_id = data.get("profile_id")
    existing = None
    if profile_id:
        if not isinstance(profile_id, str):
            raise ValueError("Select a valid email profile.")
        existing = store.get_email_profile(profile_id.strip())
    return normalized_email_profile(data, existing=existing)


@app.post("/api/settings/test-connection")
def test_settings_connection():
    data = request.get_json(silent=True)
    try:
        _, values = _resolve_candidate_profile(data)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400

    # Test SMTP
    from_addr = values["from_address"] or values["smtp_username"]
    if values["smtp_host"] and values["smtp_username"] and values["smtp_password"] and not _extract_valid_email(from_addr):
        smtp_result = {
            "ok": False,
            "status": "error",
            "message": f"SMTP failed: '{from_addr}' does not look like a valid email address.",
        }
    else:
        try:
            sender = EmailSender.from_profile(values)
            sender.test_connection()
            smtp_result = {
                "ok": True,
                "status": "ok",
                "message": f"SMTP ({values['smtp_host']}:{values['smtp_port']}) — Login successful.",
            }
        except Exception as exc:
            smtp_result = {
                "ok": False,
                "status": "error",
                "message": friendly_connection_error("SMTP", values["smtp_host"], values["smtp_port"], exc),
            }

    # Test IMAP
    mailbox = values["imap_mailbox"] or "INBOX"
    if not values["imap_host"] and not values["imap_username"] and not values["imap_password"]:
        imap_result = {
            "ok": True,
            "status": "skipped",
            "message": "IMAP — Not configured (skipped).",
        }
    else:
        missing_imap = [label for label, val in (
            ("IMAP host", values["imap_host"]),
            ("IMAP username", values["imap_username"]),
            ("IMAP password", values["imap_password"]),
        ) if not val]
        if missing_imap:
            imap_result = {
                "ok": False,
                "status": "error",
                "message": "IMAP failed: Missing " + ", ".join(missing_imap) + ".",
            }
        else:
            imap_cfg = {
                "host": values["imap_host"],
                "port": int(values["imap_port"]),
                "security": values["imap_security"],
                "username": values["imap_username"],
                "password": values["imap_password"],
                "mailbox": mailbox,
                "interval": int(values["imap_poll_seconds"]),
            }
            try:
                IMAPBounceMonitor(None, config_provider=lambda: imap_cfg).test_connection()
                imap_result = {
                    "ok": True,
                    "status": "ok",
                    "message": f"IMAP ({values['imap_host']}:{values['imap_port']} / {mailbox}) — Connected and mailbox found.",
                }
            except Exception as exc:
                imap_result = {
                    "ok": False,
                    "status": "error",
                    "message": friendly_connection_error("IMAP", values["imap_host"], values["imap_port"], exc, mailbox=mailbox),
                }

    return jsonify(ok=bool(smtp_result["ok"] and imap_result["ok"]), smtp=smtp_result, imap=imap_result)


@app.post("/api/settings/test-email")
def send_settings_self_test_email():
    data = request.get_json(silent=True)
    try:
        name, values = _resolve_candidate_profile(data)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400

    target = _extract_valid_email(values["from_address"] or values["smtp_username"])
    if not target:
        return jsonify(error="Enter a valid email address before sending a test email."), 400

    try:
        sender = EmailSender.from_profile(values)
        html_body = (
            "<p>This is a test email from <strong>Bulk Email Manager</strong>.</p>"
            "<p><br></p>"
            f"<p>Your outgoing SMTP settings for profile <strong>{html_module.escape(name)}</strong> "
            f"({html_module.escape(values['smtp_host'])}:{values['smtp_port']}) are working properly.</p>"
        )
        sender.send(
            to_address=target,
            subject="Bulk Email Manager — Test email",
            html_body=html_body,
        )
        return jsonify(message=f"Test email sent to {target}. Check your inbox to confirm delivery.")
    except Exception as exc:
        return jsonify(error=friendly_connection_error("SMTP", values["smtp_host"], values["smtp_port"], exc)), 400


@app.post("/api/bounce-monitor/check-now")
def bounce_monitor_check_now():
    data = request.get_json(silent=True) or {}
    _, default_id = ensure_email_profiles()
    try:
        profile_id = requested_email_profile_id(data.get("profile_id"), default_id)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    if not store.get_email_profile(profile_id):
        return jsonify(error="Select a valid email profile."), 400
    monitor = profile_bounce_monitor(profile_id)
    try:
        monitor.check_once()
        return jsonify(message="Mailbox checked. New bounce reports, if any, have been processed.")
    except Exception as exc:
        return jsonify(error=f"Could not check mailbox: {exc}"), 400


if __name__ == "__main__":
    ensure_email_profiles()
    sync_profile_bounce_monitors()
    app.run(host="127.0.0.1", port=5000, debug=False)
