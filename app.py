import csv
import io
import os
import re
import time
import uuid
import threading
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from dotenv import load_dotenv

from email_sender import EmailSender

load_dotenv()

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB CSV limit

UPLOAD_DIR = Path("uploads")
LOG_DIR = Path("send_logs")
UPLOAD_DIR.mkdir(exist_ok=True)
LOG_DIR.mkdir(exist_ok=True)

jobs = {}
jobs_lock = threading.Lock()

# Supports {{Name}} and #Name. Names are matched exactly to CSV headers.
DOUBLE_VAR_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
HASH_VAR_RE = re.compile(r"(?<![\w#])#([A-Za-z_][A-Za-z0-9 _.-]*)")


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


def replace_variables(html, row):
    def double_replace(m):
        key = m.group(1).strip()
        return str(row.get(key, m.group(0)))

    html = DOUBLE_VAR_RE.sub(double_replace, html or "")

    def hash_replace(m):
        key = m.group(1).strip()
        return str(row.get(key, m.group(0)))

    return HASH_VAR_RE.sub(hash_replace, html)


def parse_csv(file_storage):
    raw = file_storage.read()
    text = raw.decode("utf-8-sig")
    sample = text[:8192]

    try:
        dialect = csv.Sniffer().sniff(sample)
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    headers = reader.fieldnames or []
    headers = [h.strip() if h else "" for h in headers]
    rows = []
    for raw_row in reader:
        row = {}
        for key, value in raw_row.items():
            clean_key = key.strip() if key else ""
            row[clean_key] = (value or "").strip()
        if any(v != "" for v in row.values()):
            rows.append(row)
    return headers, rows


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
    jobs[token] = {"headers": headers, "rows": rows, "filename": file.filename}
    return jsonify(
        token=token,
        filename=file.filename,
        headers=headers,
        row_count=len(rows),
        preview=rows[:3],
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

    variables = extract_variables(body)
    headers = job["headers"]
    missing = [v for v in variables if v not in headers]

    empty_emails = []
    for i, row in enumerate(job["rows"], start=2):
        if not row.get("Email", "").strip():
            empty_emails.append(i)

    return jsonify(
        valid=(not missing and not empty_emails and bool(subject.strip())),
        variables=variables,
        missing_variables=missing,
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
            "subject": replace_variables(subject, row),
            "body": replace_variables(body, row),
        })
    return jsonify(previews=previews)


@app.post("/api/test-email")
def test_email():
    data = request.get_json(force=True)
    token = data.get("token")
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

    variables = extract_variables(body)
    missing = [v for v in variables if v not in job["headers"]]
    if missing:
        return jsonify(error="Unknown variables: " + ", ".join(missing)), 400

    if not subject.strip():
        return jsonify(error="Subject cannot be blank when sending."), 400

    row = job["rows"][row_index]
    try:
        sender = EmailSender.from_environment()
        sender.send(
            to_address=test_address,
            subject=replace_variables(subject, row),
            html_body=replace_variables(body, row),
        )
        return jsonify(message=f"Test email sent to {test_address}.")
    except Exception as exc:
        return jsonify(error=f"Test email failed: {exc}"), 500


def run_send_job(job_id, rows, body, subject):
    with jobs_lock:
        jobs[job_id]["status"] = "sending"
        jobs[job_id]["total"] = len(rows)

    try:
        sender = EmailSender.from_environment()
        delay = float(os.getenv("SEND_DELAY_SECONDS", "2"))
        log_path = LOG_DIR / f"{job_id}.csv"

        with log_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["timestamp", "row", "email", "status", "error"])

            for idx, row in enumerate(rows, start=1):
                with jobs_lock:
                    if jobs[job_id]["cancel_requested"]:
                        jobs[job_id]["status"] = "cancelled"
                        jobs[job_id]["finished"] = True
                        break

                address = row.get("Email", "").strip()
                try:
                    sender.send(
                        to_address=address,
                        subject=replace_variables(subject, row),
                        html_body=replace_variables(body, row),
                    )
                    status = "sent"
                    error = ""
                    with jobs_lock:
                        jobs[job_id]["sent"] += 1
                except Exception as exc:
                    status = "failed"
                    error = str(exc)
                    with jobs_lock:
                        jobs[job_id]["failed"] += 1

                writer.writerow([
                    datetime.now().isoformat(timespec="seconds"),
                    idx,
                    address,
                    status,
                    error,
                ])
                f.flush()

                with jobs_lock:
                    jobs[job_id]["processed"] = idx

                if idx < len(rows) and delay > 0:
                    time.sleep(delay)
            else:
                with jobs_lock:
                    jobs[job_id]["status"] = "completed"
                    jobs[job_id]["finished"] = True

        with jobs_lock:
            jobs[job_id]["log_file"] = str(log_path)
    except Exception as exc:
        with jobs_lock:
            jobs[job_id]["status"] = "failed"
            jobs[job_id]["fatal_error"] = str(exc)
            jobs[job_id]["finished"] = True


@app.post("/api/send")
def send():
    data = request.get_json(force=True)
    token = data.get("token")
    body = data.get("body", "")
    subject = data.get("subject", "")

    job = jobs.get(token)
    if not job:
        return jsonify(error="CSV upload has expired or is unavailable."), 400

    variables = extract_variables(body)
    missing = [v for v in variables if v not in job["headers"]]
    if missing:
        return jsonify(error="Unknown variables: " + ", ".join(missing)), 400
    if not subject.strip():
        return jsonify(error="Subject cannot be blank."), 400
    if not job["rows"]:
        return jsonify(error="CSV contains no data rows."), 400

    empty_email_rows = [
        i for i, row in enumerate(job["rows"], start=2)
        if not row.get("Email", "").strip()
    ]
    if empty_email_rows:
        return jsonify(
            error=f"{len(empty_email_rows)} CSV row(s) have a blank Email field.",
            rows=empty_email_rows[:50]
        ), 400

    job_id = uuid.uuid4().hex
    with jobs_lock:
        jobs[job_id] = {
            "status": "starting",
            "processed": 0,
            "sent": 0,
            "failed": 0,
            "total": len(job["rows"]),
            "cancel_requested": False,
            "finished": False,
            "log_file": None,
        }

    thread = threading.Thread(
        target=run_send_job,
        args=(job_id, job["rows"], body, subject),
        daemon=True,
    )
    thread.start()
    return jsonify(job_id=job_id)


@app.get("/api/status/<job_id>")
def status(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify(error="Job not found."), 404
        return jsonify(job)


@app.post("/api/cancel/<job_id>")
def cancel(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify(error="Job not found."), 404
        if job["finished"]:
            return jsonify(error="The job has already finished."), 400
        job["cancel_requested"] = True
        return jsonify(message="Cancellation requested.")


@app.get("/api/log/<job_id>")
def log(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job.get("log_file"):
            return jsonify(error="Log is not ready."), 404
        path = Path(job["log_file"])
    if not path.exists():
        return jsonify(error="Log is not available."), 404
    from flask import send_file
    return send_file(path, as_attachment=True, download_name=path.name)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
