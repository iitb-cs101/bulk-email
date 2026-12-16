# Bulk Email Manager

[![Python](https://img.shields.io/badge/Python-3.x-blue?logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.x-black?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

Bulk Email Manager is a local web app for sending personalized HTML emails to recipients from a CSV file. It also helps you manage reusable campaigns, contact groups, templates, attachments, and send reports.

## Features

- **Personalized email:** Use CSV columns in the subject and message, for example `{{Name}}`.
- **Quick Send:** Upload a recipient CSV, compose a message, preview it, send a test, and review recipients before sending. Saving a campaign is optional.
- **Attachments:** Send shared files to everyone or match individual files to recipients by an identifier.
- **Reusable work:** Save campaigns, contact groups, and email templates for later.
- **Sending and reports:** Monitor progress, pause or retry sends, download recipient-level logs, and review campaign analytics.
- **Mail profiles and bounces:** Configure SMTP profiles and optionally monitor bounce reports through IMAP.

## Installation

You need Python 3. Create a virtual environment and install the dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Start the app:

```bash
python app.py
```

Then open <http://127.0.0.1:5000>.

> **Local use only:** This app has no login and is intended for one operator on the local machine. Do not expose it to a network. Email profile passwords are stored in the local SQLite database and are not encrypted at rest.

## Usage

1. Open **Settings** and configure an SMTP profile for your mail server.
2. Prepare a CSV with an `Email` column. Add any other columns you want to use for personalization:

   ```csv
   Email,Name
   alex@example.com,Alex
   ```

3. Open **Quick Send**, upload the CSV, and compose your subject and message. Use column names as placeholders, such as `Hello {{Name}}`.
4. Optionally add shared or recipient-specific attachments, preview the message, and send a test email.
5. Review the recipients and confirm the send. Track progress and download the results from **Reports**.

You can save the workflow as a campaign, or manage reusable contacts and templates, whenever you need them. Quick Send works without saving any of these.
