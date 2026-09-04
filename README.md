# Email Sender

A local Flask web application for composing and sending personalized HTML emails from a CSV.

## Features

- Rich-text email editor; no need to write `<br>`, `<ul>`, etc.
- CSV upload with first three rows shown for reference.
- Dynamic variables using `{{ColumnName}}` or `#ColumnName`.
- CSV/template validation before sending.
- Clickable variable buttons for insertion.
- Preview of the first three personalized emails.
- Test email using any of the first ten CSV rows.
- Batch sending with progress.
- Cancel button for an in-progress batch.
- Configurable delay between emails.
- CSV send log showing sent/failed rows.
- SMTP configuration kept in `.env`, not in Python source.
- Blank subject by default.
- Local-only Flask server.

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

Create the real environment file:

```bash
cp .env.example .env
```

Edit `.env` and enter your SMTP settings.

**Do not commit `.env` to Git. It is already in `.gitignore`.**

## 2. Start

```bash
python app.py
```

Open:

```text
http://127.0.0.1:5000
```

## 3. Workflow

1. Upload a CSV. It must contain an `Email` column.
2. The first three rows are displayed immediately.
3. Write the subject. It starts blank.
4. Write the body in the rich-text editor.
5. Insert variables by clicking the detected CSV columns.
6. Click Validate.
7. Click Preview to inspect personalized emails.
8. Enter your own email address and send a test email.
9. Click SEND EMAILS.
10. Watch progress and cancel if needed.
11. Download the final send log.

## Variable syntax

Preferred:

```text
Dear {{Name}},
Your mentor is {{TAName}}.
```

Also accepted:

```text
Dear #Name,
Your mentor is #TAName.
```

Variable names must exactly match CSV column titles after trimming whitespace.

## Security note

The application is bound to `127.0.0.1`, so it is intended for use on the local machine.

SMTP credentials are read only from `.env`.

The rich-text editor library is loaded from jsDelivr when the browser opens the page. If you need the application to work completely offline, the Quill JavaScript/CSS files can be bundled locally in a later version.
