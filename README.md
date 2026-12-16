<div align="center">
  <img src="docs/logo.svg" alt="Bulk Email Manager Logo" width="115" />
  <h1>Bulk Email Manager</h1>
  <p>Send personalised bulk emails from a CSV — safely and privately on your own computer.</p>

  <p>
    <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white" alt="Python" /></a>
    <a href="https://flask.palletsprojects.com/"><img src="https://img.shields.io/badge/Flask-3.x-000000?logo=flask&logoColor=white" alt="Flask" /></a>
    <a href="https://www.sqlite.org/"><img src="https://img.shields.io/badge/SQLite-Local%20DB-003B57?logo=sqlite&logoColor=white" alt="SQLite" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/github/license/iitb-cs101/bulk-email" alt="License" /></a>
    <a href="https://github.com/iitb-cs101/bulk-email/issues"><img src="https://img.shields.io/github/issues/iitb-cs101/bulk-email" alt="GitHub Issues" /></a>
    <a href="https://github.com/iitb-cs101/bulk-email/commits"><img src="https://img.shields.io/github/last-commit/iitb-cs101/bulk-email" alt="Last Commit" /></a>
  </p>
</div>

## Introduction

**Bulk Email Manager** is a simple web app that runs on your own computer and helps you send personalised emails to many people at once.

Upload a CSV file, write your message with placeholders like `{{Name}}`, attach shared or individual files, and send everything safely through your own email account. Because it runs locally on your machine, your contact lists, attachments, and email credentials stay private.

---

## Features

- **Quick Send workflow** – Send a one-time batch of emails in 4 easy steps without having to save contacts or create a campaign.
- **Easy personalisation** – Insert CSV columns into your subject and message using `{{ColumnName}}` (for example, `{{Name}}`, `{{RollNumber}}`, or `{{Marks}}`).
- **Rich-text editor** – Format emails with headings, bold text, lists, and links, then preview how each recipient's email will look.
- **Shared & individual attachments** – Send the same file to everyone, or upload a ZIP/TAR archive and automatically match individual files (such as `260010001.pdf`) to each recipient.
- **Test email & final review** – Send a test email to yourself and check every recipient's attachments before starting the real send.
- **Safe sending queue** – Control sending speed with delays and batch pauses, and pause, resume, cancel, or retry failed emails anytime.
- **Multiple email profiles** – Save different SMTP and IMAP accounts under Settings and choose which one to send from.
- **Reports & bounce tracking** – View send history, download CSV logs, import bounce emails manually, or monitor your inbox automatically over IMAP.
- **Reusable templates, contacts & campaigns** – Optionally save email templates, contact groups (with support for merging extra CSV data), and past campaigns for later use.
- **Local & private** – Runs only on `127.0.0.1` (your computer) and stores all data locally in SQLite.

---

## Installation

### Prerequisites

- **Python 3.9 or newer**
- An email account with **SMTP access** (for sending emails)

### Steps

1. **Clone the repository**

   ```bash
   git clone https://github.com/iitb-cs101/bulk-email.git
   cd bulk-email
   ```

2. **Create and activate a virtual environment**

   On macOS / Linux:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

   On Windows:

   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   ```

3. **Install dependencies**

   ```bash
   pip install -r requirements.txt
   ```

4. **Start the app**

   ```bash
   python app.py
   ```

5. **Open in your browser**

   Go to [http://127.0.0.1:5000](http://127.0.0.1:5000).

> **Note:** This app is designed for local use on your own device only. Do not expose it to the public internet.

---

## Usage

### 1. Set up your email profile

Open **Settings** from the left sidebar and enter your **SMTP** details (host, port, username, password, and From address). You can also add **IMAP** details if you want automatic bounce tracking, and adjust delays or batch sizes. Click **Save settings** when done.

![Settings page showing email profiles, SMTP, IMAP, and sending controls](docs/screenshots/settings.png)

### 2. View your Dashboard

The **Dashboard** gives you a quick summary of recent email runs, saved contacts, groups, and templates, along with shortcuts to common tasks.

![Dashboard overview with activity stats and quick actions](docs/screenshots/dashboard.png)

### 3. Upload recipients in Quick Send

Open **Quick Send** and upload a CSV file that includes an `Email` column. The app previews the first few rows so you can check your data.

![Quick Send Step 1 showing uploaded CSV recipients preview](docs/screenshots/quick-send-recipients.png)

In **Step 2 (Attachments)**, you can optionally add:
- **Common attachments** sent to everyone.
- **Personalised attachments** inside a `.zip` or `.tar` archive, matched automatically to each recipient by filename (for example, `260010001.pdf` matches a recipient whose `RollNumber` is `260010001`).

### 4. Write, preview, and send your email

In **Step 3 (Compose)**, write your subject and message. Click any CSV column chip (such as `{{Name}}` or `{{Marks}}`) to insert it into your email.

![Quick Send Step 3 showing email composer with CSV variables](docs/screenshots/quick-send-compose.png)

Before sending:
- Click **Validate** to check for missing fields or typos in variable names.
- Click **Preview** to see how emails look for individual recipients.
- Use **Test email** to send a sample message to your own inbox.
- Continue to **Step 4 (Review & send)** to check the recipient list and attachments, then confirm to start sending.

### 5. Track results in Reports

Open **Reports** to view campaign summaries, check each recipient's status, download CSV send logs, or resume/retry incomplete runs.

![Reports page showing campaign performance and send history](docs/screenshots/reports.png)

You can also use the sidebar to manage saved **Campaigns**, **Contacts & Groups**, and **Email Templates** whenever you want to reuse them.

---

## Tech Stack

| Layer | Technologies |
| --- | --- |
| **Backend** | Python 3, Flask, `python-dotenv` |
| **Frontend** | HTML5, CSS3, Vanilla JavaScript, [Quill](https://quilljs.com/) rich-text editor |
| **Database & Storage** | SQLite (`bulk_email.sqlite3`) and local file storage (`campaign_data/`, `send_logs/`) |
| **Email & Archives** | Python standard library (`smtplib`, `imaplib`, `email`, `zipfile`, `tarfile`) |
| **Testing** | Python `unittest` (`python -m unittest discover -s tests -v`) |
