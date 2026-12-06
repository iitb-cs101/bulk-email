# Bulk Email Manager

A local Flask application for composing and sending personalised HTML emails from a CSV. The Quick Send workflow does not require saving contacts or creating a campaign.


## Redesigned interface

The application now uses a sidebar-based workspace with separate pages for Dashboard, Quick Send, Campaigns, Contacts & Groups, Email Templates, Reports and Settings. Quick Send is presented as a four-step workflow (Recipients, Attachments, Compose, Review & Send). It remains a one-time workflow and does not require saving a campaign or contact group. The Dashboard provides activity summaries and quick actions; detailed campaign statistics are available under Reports.

## Current features

- CSV upload; the CSV must contain an `Email` column.
- Personalised subject and HTML body using `{{ColumnName}}` or `#ColumnName`.
- Rich-text editor (Quill), variable insertion, validation and preview.
- Test emails using a selected CSV row.
- Common attachments sent to every recipient.
- Recipient-specific attachments matched by an identifier column.
- Archive processing for ZIP, TAR, TAR.GZ, TGZ, TAR.BZ2, TBZ2, TAR.XZ and TXZ.
- Multiple files per recipient and multiple common files.
- Recipient-wise attachment review before sending.
- Unmatched and ambiguous attachment reports; ambiguous matches block sending.
- Background batch sending, progress monitoring and cancellation.
- Downloadable CSV report with each recipient's latest status, attachment count and error details.
- Named email profiles with separate SMTP and IMAP settings, selectable for each test or send; global sending controls remain configurable from Settings.
- Saved campaigns with recipient data, message content and attachments persisted locally.
- Campaign list, open/update, duplicate and delete operations.
- Reusable email templates with a dedicated editor for template name, category, subject and rich-text message body; create/edit templates without first composing a Quick Send email. Templates can be applied to Quick Send.
- Reusable contact groups with CSV preview, selectable email-column mapping, email-based upsert, CSV export and loading a group into Quick Send.
- Analytics dashboard for send runs, recipients accepted by the mail server, bounces, immediate failures, contacts, groups and templates.
- Campaign performance report with CSV export.
- Persistent send-history records with downloadable logs, including Quick Send runs.
- Report history shows the email subject for Quick Send runs and lets you delete inactive history records, recipient details, and stored send files without deleting saved campaigns.
- SQLite metadata database; campaign payloads and attachment bytes are stored under `campaign_data/`.
- Local-only Flask server with loopback and same-origin request checks.

## Architecture

The application is a single-process Flask service. The browser UI and JSON/multipart API are served from the same origin; there is no separate frontend server or external database.

```text
Browser (templates/index.html + static/app.js/style.css)
       | same-origin HTTP requests
       v
    app.py ───────────────> CampaignStore ──> SQLite + local files
       |
       ├──> Send worker ──> EmailSender ─────> SMTP server
       |
       └──> Profile monitor ──> IMAP monitor ─> IMAP server
```

### Main components

| Component | Responsibility |
|---|---|
| `templates/index.html`, `static/app.js`, `static/style.css` | Single-page workspace, forms, previews, campaign/contact/template management, send progress and reports. |
| `app.py` | Flask routes and orchestration: validates uploads, manages in-memory Quick Send jobs, creates send runs, and exposes settings and reports APIs. |
| `attachments.py`, `data_merge.py` | Safely reads supported archives, matches personalized attachments, and merges activity-specific recipient data. |
| `campaign_store.py` | SQLite schema and persistence for profiles, settings, campaigns, contacts, templates, send runs and recipient statuses; writes campaign and send-run files. |
| `email_sender.py` | Sends each recipient message through the SMTP server configured by that run's selected profile. |
| `imap_bounce_monitor.py`, `bounce_utils.py` | Checks each configured profile mailbox read-only and parses delivery-failure reports to update matching run recipients. |

### Request and send lifecycle

1. The browser uploads a CSV and optional attachments to Flask. Upload size, CSV columns, archive members and recipient-to-file matches are validated. An upload token refers to the current composition in process memory; restarting the app before sending discards that unsaved composition.
2. The operator reviews recipients and attachments. Saving a campaign writes its manifest and attachment blobs to disk and stores campaign metadata in SQLite.
3. Confirming a send writes a durable snapshot of recipient rows, message content and attachments before the background worker starts. The run stores the selected profile ID and name so resume/retry uses that profile.
4. The worker sends pending recipients over SMTP, updates recipient/run states in SQLite, and writes a CSV log. The browser polls the API for progress; an interrupted run is recoverable from the durable snapshot.
5. When IMAP is configured for a profile, its monitor checks that mailbox and associates new bounce reports with eligible recipients from runs sent using the same profile.

### Persistent state

| Location | Contents |
|---|---|
| `bulk_email.sqlite3` | Email profiles and credentials, global send settings, campaign metadata, contacts/groups, templates, send-run summaries and recipient statuses. |
| `campaign_data/<campaign-id>/` | Saved campaign manifest, recipient rows and attachment blobs. |
| `campaign_data/send_runs/<run-id>/` | Durable send snapshot and attachment blobs used for resume/retry. |
| `send_logs/<run-id>.csv` | Recipient-level send results and error details. |

Quick Send composition data is held in memory until a campaign is saved or sending begins. Send snapshots and logs remain until their history entry is deleted. Back up `bulk_email.sqlite3` together with `campaign_data/`; include `send_logs/` if you need downloadable logs after restoring.

### Deployment and security boundary

This is intended for one operator on the local machine, not as a multi-user or network service. The app rejects non-loopback clients and cross-origin state-changing requests, and has no login system. Do not expose it through a network-facing reverse proxy or WSGI server; separate local processes on the same device are not isolated by authentication.

SMTP and IMAP connections verify server certificates. SMTP authentication requires TLS. Profile passwords are stored in the local SQLite database and omitted from API responses, but are **not encrypted at rest**; the database file is restricted to owner-only permissions. Protect the database, campaign/send data, logs and backups as sensitive personal information.

## 1. Setup

Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

No environment file is required. Configure SMTP/IMAP profiles and sending controls under **Settings**; configuration is stored in the local SQLite database. When upgrading an existing installation, any remaining values in `.env` are imported once and can then be removed.

## 2. Start

```bash
python app.py
```

Open <http://127.0.0.1:5000>.

The app rejects requests from non-loopback clients and cross-origin state changes. Do not expose it through a network-facing reverse proxy or WSGI server.

## 3. Quick Send workflow

1. Upload a CSV containing an `Email` column.
2. Optionally add common attachments. These are sent to every recipient.
3. Optionally upload one or more supported archives containing personalised files.
4. Select the identifier column in the CSV (for example, `RollNumber`, `ApplicationNumber` or `CandidateID`).
5. Archive members are matched by exact filename stem, case-insensitively. For example, `260010001.pdf` matches the CSV identifier `260010001`. Files in subfolders are matched using their basename.
6. Click **Process attachments** and inspect the match report.
7. Compose the subject and body. Insert CSV variables as needed.
8. Validate, preview and send a test email.
9. Click **Review recipients**. Inspect the attachment list for each recipient and check the confirmation box.
10. Confirm sending. Monitor progress and download the send log.

No campaign or contact list needs to be saved. Uploaded CSV and attachment data are held in application memory for the active server process and are not added to a permanent contact database unless you explicitly save a campaign. To save the current workflow, enter a campaign name below the email editor and click **Save campaign**. Saved campaigns preserve the CSV rows, email subject/body and uploaded attachment files. You can reopen, update or delete them from the Campaigns section. Quick Send remains available without saving anything.

## 4. Attachment matching rules

- Common attachments are included with every recipient's email.
- Personalised files match only when the filename stem exactly matches one recipient identifier. For example, `260010001.pdf` matches `260010001`.
- Multiple files with the same recipient stem are all attached to that recipient, regardless of extension.
- Nested archive paths are ignored for matching; only the final filename is used.
- Unmatched files are reported and are not sent.
- If an identifier occurs more than once in the CSV and a file matches it, the match is marked ambiguous and sending is blocked. Correct the CSV or archive before sending.
- Recipients without a personalised file are shown in the review. They can still receive common attachments, or no attachment if none were uploaded.

Supported archive formats use Python's standard library: ZIP, TAR, TAR.GZ, TGZ, TAR.BZ2, TBZ2, TAR.XZ and TXZ. Individual files of any type can be uploaded as common attachments.

## 5. Upload and archive safety limits

Defaults:

- Maximum HTTP upload request: 300 MB.
- Maximum individual archive member: 25 MB.
- Maximum expanded archive size: 200 MB per archive.
- Maximum archive members: 2,000.
- Maximum combined attachment data per recipient upload: 200 MB.

The maximum HTTP upload size can be changed under **Settings**. Archive-specific limits use the defaults above; deployments that need different limits can set `MAX_ATTACHMENT_FILE_BYTES`, `MAX_ATTACHMENT_TOTAL_BYTES`, and `MAX_ARCHIVE_FILES` in the server process environment.

Archives are read in memory and are not extracted to filesystem paths. Directory entries and links/special files are skipped. Archive filenames are reduced to safe basenames before they are displayed or attached.

## 6. Email variables

Preferred:

```text
Dear {{Name}},
Your application number is {{ApplicationNumber}}.
```

Also accepted:

```text
Dear #Name,
```

Variable names must exactly match CSV column titles after trimming whitespace.

## 7. Application settings and SMTP configuration

Create named email profiles under **Settings**. Each profile has its own SMTP host, port, username, password and From address, plus IMAP host, login, mailbox and polling interval. Authenticated SMTP connections require TLS, and SMTP/IMAP certificates are verified. The selected default profile is preselected for Quick Send; choose a different profile for a test email or before sending. Automatic bounce monitoring runs for every profile with complete IMAP credentials.

Profile credentials and general sending controls are stored in the local SQLite database, which the application restricts to owner-only access. Password fields are never prefilled or returned by the profile API. Leave a password blank to keep it, or select its clear-password checkbox to remove it.

SMTP credentials are only used by the local application. Configure the SMTP server provided by your organisation; the application does not run its own mail server.

## 8. Campaign persistence

Email profiles, campaign metadata and send-history summaries are stored in `bulk_email.sqlite3`. Campaign recipient data and attachment contents are stored under `campaign_data/`. Back up both locations together. Deleting a campaign removes its saved recipient data and attachments; send-history summaries remain, but are no longer linked to the deleted campaign. Quick Send campaigns are not persisted as editable campaigns, although their send-history summaries and logs are retained.

## 9. Templates, contacts and analytics (Phases 4–6)

### Email templates

The Email Templates page has its own editor. Select **New template** and enter a template name, optional category, subject, and message body. You do not need to upload a CSV, open Quick Send, or create a campaign to save a template. Use placeholders such as `{{Name}}` or `{{RollNumber}}`; they remain in the template and are substituted when the template is used with recipient data. Saved templates can be edited, deleted, or applied to Quick Send.

### Contact groups

Enter a group name, choose a CSV, and select **Preview CSV**. The application displays the first rows and lets you choose which CSV column contains email addresses (for example, `Email`, `Email Address`, or `ContactEmail`). The selected address is normalised into an `Email` field so the group can be loaded directly into Quick Send. All other CSV columns are retained for personalisation, such as `Name`, `RollNumber`, `Department`, `Marks`, or `ExamCentre`. Contacts are keyed by email address (case-insensitive). Re-importing an address updates its saved fields and adds it to the selected group; it does not create a duplicate contact. A group can be exported as CSV or loaded into Quick Send. Deleting a group removes the group membership but retains the contact records. Quick Send remains independent and does not automatically save its uploaded CSV to contacts.

### Analytics and reports

The dashboard summarises send runs, recipients, messages accepted by the configured SMTP server, bounced messages, immediate sending failures, saved contacts, groups and templates. Campaign performance can be exported as CSV. SMTP acceptance is not the same as confirmed delivery; the application does not claim delivery without a reliable delivery notification.

### Database and backups

The SQLite database now also stores templates, contacts and groups. Back up `bulk_email.sqlite3` together with `campaign_data/`. Contact records retain the imported CSV columns as structured data so they can be exported or reused in future workflows. Treat this data as student/candidate personal information and protect the database and backups accordingly.

The Quill editor library is currently loaded from jsDelivr. For a fully offline installation, bundle Quill locally in a later update.

## 10. Tests

Run the application unit tests (attachments, campaigns, durable queue, bounce parsing, templates, contacts and analytics):

```bash
python -m unittest discover -s tests -v
```


## Phase 3: reliable sending queue

The send queue stores a durable snapshot of the recipients, message, and attachments before sending begins. Recipient-level status and attempt counts are stored in SQLite. This supports:

- Pause after the current SMTP operation and resume pending recipients.
- Retry failed recipients without resending recipients already marked sent. If a run still has pending recipients, resume those first; the UI keeps retry and resume as separate operations.
- Retry selected failed recipients by calling `POST /api/retry/<run_id>` with `{"indices": [0, 3]}` (zero-based CSV row indexes), or omit indices to retry all failed recipients.
- Recover interrupted runs after a server restart. They are marked `paused`, not automatically sent again. Use the Resume button under Reports > Recent send history.
- Delete inactive history entries from Reports. Active runs cannot be deleted; deleting a history entry removes its recipient records, durable send snapshot, and log, but leaves any saved campaign intact.
- Configure throttling with Email delay, Batch size, and Batch pause under **Settings**.

The durable send snapshots and attachment blobs are stored under `campaign_data/send_runs/`. Back up this directory together with `bulk_email.sqlite3`. The queue avoids intentionally resending recipients whose SMTP send was recorded as successful. As with any SMTP system, a process crash in the tiny interval after the mail server accepts a message but before the success state is committed can leave an uncertain outcome; SMTP does not provide exactly-once delivery guarantees. Check the send log or mail-server records before manually retrying in that rare case.

The application still uses the existing in-memory upload token for a not-yet-started Quick Send composition. Once the user confirms the final review and starts sending, the complete run snapshot becomes durable.


## Delivery status and bounce reports (Phase 3.1)

The recipient table distinguishes these states:

- **Sent to mail server**: the configured SMTP server accepted the message. This does not prove that it reached the recipient's inbox.
- **Bounced**: a later delivery-failure report was imported and matched to this recipient.
- **Sending failed**: the application encountered an immediate SMTP or connection error.
- **Waiting to send**: the recipient remains in the queue.

The downloaded send CSV reflects the latest stored recipient status, including bounce reports received after the original send.

### Importing a bounce notification

If automatic IMAP monitoring is not configured, a bounce notification can still be imported manually:

1. Open the relevant send run under **Reports > Recent send history**.
2. Choose **View recipient details / import bounce**.
3. Upload the bounce message as an `.eml` or `.txt` file, or paste its complete contents.
4. Select **Process bounce notification**.

The application extracts the recipient and delivery diagnostic, finds the matching address in that send run, and changes its status to **Bounced**. The details show a plain-language explanation and retain the technical diagnostic. The bounce must contain a `Final-Recipient` or `Original-Recipient` field (or a recognisable equivalent in the text). The recipient must match an address in that specific send run.

Bounced recipients are not included in the retry-failed action. Correct the address or otherwise resolve the cause before starting a new send.

### Automatic bounce monitoring (IMAP)

The application can monitor each configured profile mailbox for new bounce notifications. Profile-specific IMAP values are managed under **Settings**. The incoming connection uses IMAP over SSL/TLS and standard username/password authentication. Each profile pairs its incoming settings with its outgoing SMTP settings.

When IMAP credentials are saved under Settings, the app checks that profile's inbox at the configured interval. It uses read-only mailbox selection and `BODY.PEEK[]`; it does not mark messages read, move them, or delete them. The first check establishes a UID baseline so old mail is not mistakenly applied to new campaigns. Subsequent new failure reports are parsed and matched to the most recent send run with that recipient marked as accepted by the SMTP server. Matching is by recipient address, so if the same address has been used in multiple campaigns, verify the campaign history before relying on the association.

The monitor exposes `/api/bounce-monitor/status`, `/api/bounce-monitor/test` (POST), and `/api/bounce-monitor/check-now` (POST) for status, connection testing, and manual checks. A successful SMTP submission still means only **Sent to mail server**; the application marks **Bounced** only after it receives a matching failure report. It does not claim positive delivery confirmation unless the mail system provides one.

If credentials are not configured, automatic monitoring remains off and manual bounce import continues to work.

## Redesigned workspace navigation

The interface uses a client-side workspace navigation model. Select Dashboard, Quick Send, Campaigns, Contacts & Groups, Email Templates, Reports, or Settings from the sidebar. The dashboard quick-action tiles and page heading compose button open the corresponding workspace. Quick Send uses a four-step flow: Recipients, Attachments, Compose, and Review & Send. The current workspace is reflected in the URL fragment so it can be bookmarked within the local application.

The Campaigns page lists saved campaigns only. Recent send history and campaign performance reports are available under Reports.


## Additional recipient data (campaign-specific CSV)

When a saved contact group is loaded into Quick Send using **Use in Quick Send**, the **Additional recipient data** panel appears so the current send can be enriched with one or more CSV files. This is intended for data that changes per activity (for example, lab venue, machine number, marks, exam centre, or interview slot) and should not be written back to the reusable Contacts database. Uploading a CSV directly in Quick Send does not show this optional panel.

1. In **Contacts & Groups**, load a saved contact group into Quick Send.
2. In **Additional recipient data**, choose another CSV.
3. Select the matching column in the recipient list and the matching column in the additional CSV (for example, `Roll` in both files).
4. Click **Merge additional data**. New columns become available as email variables, such as `{{LabVenue}}` and `{{MachineNumber}}`.
5. Review the match summary. Extra rows that do not belong to the recipient list are ignored; recipients without a matching row remain in the list with blank additional fields.
6. Compose the message and validate it. If a variable used in the subject or body is blank for any recipient, sending is blocked and the affected fields are reported.

Additional CSVs are merged in sequence, so more than one file can be added to the same send. Column-name collisions are rejected rather than overwriting recipient information. Matching is exact after trimming surrounding whitespace and ignoring letter case. Duplicate matching keys are rejected. Saving a campaign preserves the merged recipient data; the saved Contacts are unchanged.
