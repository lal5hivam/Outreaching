import argparse
import logging
import mimetypes
import os
import smtplib
import ssl
from contextlib import nullcontext
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

from dotenv import load_dotenv

from lead_sheets import (
    EMAIL_PATTERN,
    SHEET_CONFIGS,
    ensure_headers,
    get_email_sent_column,
    get_sheet_config,
    get_worksheet,
    parse_binary_value,
    row_to_lead,
)


load_dotenv()

logger = logging.getLogger(__name__)

DEFAULT_TEMPLATE = """Dear {first_name},

I came across {company_name} and wanted to connect with you.

Best,
{sender_name}
"""


@dataclass
class LeadEmailRow:
    row_number: int
    email_sent_column: int
    data: dict

    @property
    def email(self):
        return self.data.get("email", "")

    @property
    def name(self):
        return self.data.get("name", "")

    @property
    def first_name(self):
        return self.name.strip().split()[0] if self.name.strip() else ""

    @property
    def template_values(self):
        return {
            **self.data,
            "first_name": self.first_name,
            "sender_name": os.getenv("SENDER_NAME", "").strip() or "Team",
        }


@dataclass
class EmailConfig:
    host: str
    port: int
    username: str
    password: str
    from_address: str
    reply_to: str
    subject: str
    use_tls: bool
    use_ssl: bool
    attachment_files: tuple


def get_bool_env(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def get_required_env(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required in .env.")
    return value


def load_email_config(sheet_key="general"):
    sheet_config = get_sheet_config(sheet_key)
    return EmailConfig(
        host=get_required_env("SMTP_HOST"),
        port=int(os.getenv("SMTP_PORT", "587").strip()),
        username=get_required_env("SMTP_USERNAME"),
        password=get_required_env("SMTP_PASSWORD"),
        from_address=os.getenv("EMAIL_FROM", "").strip()
        or get_required_env("SMTP_USERNAME"),
        reply_to=os.getenv("EMAIL_REPLY_TO", "").strip(),
        subject=os.getenv(sheet_config.subject_env, "").strip()
        or sheet_config.default_subject,
        use_tls=get_bool_env("SMTP_USE_TLS", True),
        use_ssl=get_bool_env("SMTP_USE_SSL", False),
        attachment_files=load_attachment_files(),
    )


class SafeTemplateValues(dict):
    def __missing__(self, key):
        return ""


def render_template(text, values):
    return text.format_map(SafeTemplateValues(values))


def load_template(sheet_key="general"):
    sheet_config = get_sheet_config(sheet_key)
    template_file = (
        os.getenv(sheet_config.template_env, "").strip()
        or sheet_config.default_template_file
    )
    template_path = Path(template_file)
    if template_path.is_file():
        return template_path.read_text(encoding="utf-8")
    return DEFAULT_TEMPLATE


def load_attachment_files():
    attachment_value = os.getenv("EMAIL_ATTACHMENT_FILE", "ls_resume.pdf").strip()
    if not attachment_value:
        return tuple()

    attachment_path = Path(attachment_value)
    if not attachment_path.is_file():
        raise RuntimeError(f"Email attachment file was not found: {attachment_path}")

    return (attachment_path,)


def attach_files(message, attachment_files):
    for attachment_path in attachment_files:
        content_type, _ = mimetypes.guess_type(attachment_path)
        if content_type:
            maintype, subtype = content_type.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"

        message.add_attachment(
            attachment_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=attachment_path.name,
        )


def get_unsent_leads(worksheet, sheet_key="general", limit=None):
    sheet_config = get_sheet_config(sheet_key)
    header_row = ensure_headers(worksheet, sheet_config.key)
    email_sent_column = get_email_sent_column(header_row)
    rows = worksheet.get_all_values()[1:]
    leads = []

    for row_number, row in enumerate(rows, start=2):
        if not any(str(value).strip() for value in row):
            continue

        lead_data = row_to_lead(sheet_config, header_row, row)
        email_sent = parse_binary_value(lead_data.get("email_sent", "0"))
        if email_sent == "1":
            continue
        if email_sent is None:
            logger.warning(
                "Skipping %s row %s because Email Sent is not 0 or 1.",
                sheet_config.key,
                row_number,
            )
            continue

        leads.append(
            LeadEmailRow(
                row_number=row_number,
                email_sent_column=email_sent_column,
                data=lead_data,
            )
        )

        if limit and len(leads) >= limit:
            break

    return leads


def create_message(lead, config, template_text):
    body = render_template(template_text, lead.template_values)
    subject = render_template(config.subject, lead.template_values)

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = config.from_address
    message["To"] = lead.email
    if config.reply_to:
        message["Reply-To"] = config.reply_to
    message.set_content(body)
    attach_files(message, config.attachment_files)
    return message


def connect_smtp(config):
    if config.use_ssl:
        server = smtplib.SMTP_SSL(
            config.host,
            config.port,
            context=ssl.create_default_context(),
        )
    else:
        server = smtplib.SMTP(config.host, config.port)
        if config.use_tls:
            server.starttls(context=ssl.create_default_context())

    server.login(config.username, config.password)
    return server


def send_pending_emails(sheet_key="general", dry_run=False, limit=None):
    sheet_config = get_sheet_config(sheet_key)
    worksheet = get_worksheet(sheet_config.key)
    template_text = load_template(sheet_config.key)
    leads = get_unsent_leads(worksheet, sheet_config.key, limit=limit)

    if not leads:
        logger.info("No unsent %s leads found.", sheet_config.key)
        return 0

    config = None if dry_run else load_email_config(sheet_config.key)
    sent_count = 0

    smtp_context = connect_smtp(config) if config else nullcontext()
    with smtp_context as smtp:
        for lead in leads:
            if not EMAIL_PATTERN.match(lead.email):
                logger.warning(
                    "Skipping %s row %s with invalid email.",
                    sheet_config.key,
                    lead.row_number,
                )
                continue

            if dry_run:
                logger.info(
                    "Dry run: would send %s email to %s <%s>.",
                    sheet_config.key,
                    lead.name or "Unknown",
                    lead.email,
                )
                continue

            message = create_message(lead, config, template_text)
            try:
                smtp.send_message(message)
            except Exception:
                logger.exception(
                    "Failed to send %s email for row %s.",
                    sheet_config.key,
                    lead.row_number,
                )
                continue

            try:
                worksheet.update_cell(
                    lead.row_number,
                    lead.email_sent_column,
                    "1",
                )
            except Exception:
                logger.exception(
                    "Email was sent to %s, but row %s could not be marked sent.",
                    lead.email,
                    lead.row_number,
                )
                continue

            sent_count += 1
            logger.info(
                "Sent %s email to %s and marked row %s as sent.",
                sheet_config.key,
                lead.email,
                lead.row_number,
            )

    if dry_run:
        logger.info(
            "Dry run complete. %s unsent %s lead(s) matched.",
            len(leads),
            sheet_config.key,
        )
    else:
        logger.info(
            "Email automation complete. %s %s email(s) sent.",
            sent_count,
            sheet_config.key,
        )

    return sent_count


def parse_args():
    parser = argparse.ArgumentParser(
        description="Send the configured email template to leads marked Email Sent = 0."
    )
    parser.add_argument(
        "--sheet",
        choices=sorted(SHEET_CONFIGS),
        default="general",
        help="Lead sheet workflow to process.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List matching leads without sending email or updating the sheet.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of unsent leads to process.",
    )
    return parser.parse_args()


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parse_args()
    send_pending_emails(
        sheet_key=args.sheet,
        dry_run=args.dry_run,
        limit=args.limit,
    )


if __name__ == "__main__":
    main()
