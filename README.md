# Lead Capture Form

A Flask app that stores outreach leads in Google Sheets and can send templated
emails to leads that have not been contacted yet.

The app supports two workflows:

```text
general -> Sheet1 -> email_template.txt
role    -> Sheet2 -> role_email_template.txt
```

## Google Sheets Setup

Google Sheets does not allow an unauthenticated Python program to edit a
spreadsheet solely because its sharing setting is "Anyone with the link can
edit." This app uses a Google service account for API access.

1. In Google Cloud Console, create or select a project.
2. Enable the **Google Sheets API** for that project.
3. Create a **Service Account** and download its JSON key.
4. Place the JSON file in this directory as `service-account.json`.
5. Open the JSON key, copy the `client_email` value, and share the Google Sheet
   with that email as an **Editor**.
6. Copy `.env.example` to `.env`.
7. Paste the spreadsheet link into `GOOGLE_SHEET_URL`.
8. Keep `GOOGLE_WORKSHEET_NAME=Sheet1` and `GOOGLE_ROLE_WORKSHEET_NAME=Sheet2`,
   or change them if your tab names differ.

Do not commit `.env` or `service-account.json`; both are excluded by
`.gitignore`.

## Run It

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
py app.py
```

Open `http://127.0.0.1:5000`.

Each workflow has separate buttons to:

```text
Show list
Add entry
Send pending emails
```

## Stored Columns

General Sheet1 records:

```text
Submitted At | Name | Company Name | LinkedIn Account | Email | Email Sent
```

Role-specific Sheet2 records:

```text
Submitted At | Name | Company Name | LinkedIn Account | Email | Job Title | Job ID | Job Link | Email Sent
```

`Email Sent` is stored as `1` when an email has been sent and `0` when it has
not.

## Email Setup

Add the SMTP settings from `.env.example` to your `.env`. For Gmail, use an app
password rather than your normal account password.

General outreach uses:

```text
EMAIL_SUBJECT=Quick note for {company_name}
EMAIL_TEMPLATE_FILE=email_template.txt
```

Role-specific outreach uses:

```text
ROLE_EMAIL_SUBJECT=Regarding {job_title} at {company_name}
ROLE_EMAIL_TEMPLATE_FILE=role_email_template.txt
```

Both outreach flows attach the resume configured by:

```text
EMAIL_ATTACHMENT_FILE=ls_resume.pdf
```

Keep `ls_resume.pdf` in the project root, or update `EMAIL_ATTACHMENT_FILE` to
the correct file path.

Available placeholders include:

```text
{name}
{first_name}
{company_name}
{linkedin_url}
{email}
{submitted_at}
{sender_name}
{job_title}
{job_id}
{job_link}
```

The job placeholders are populated for Sheet2 role-specific leads.
`{first_name}` is generated from the first word of the sheet's `{name}` value.

## Send Pending Emails

Preview general Sheet1 emails without sending:

```powershell
py send_lead_emails.py --sheet general --dry-run
```

Preview role-specific Sheet2 emails without sending:

```powershell
py send_lead_emails.py --sheet role --dry-run
```

Send all pending general emails:

```powershell
py send_lead_emails.py --sheet general
```

Send all pending role-specific emails:

```powershell
py send_lead_emails.py --sheet role
```

Send only the first 5 pending role-specific emails:

```powershell
py send_lead_emails.py --sheet role --limit 5
```

You can also send pending emails from the browser. The Sheet1 and Sheet2 send
buttons are separate and use their own templates.
