import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import gspread
from dotenv import load_dotenv
from google.oauth2.service_account import Credentials


load_dotenv()

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
BINARY_TRUE_VALUES = {"1", "true", "yes", "on"}
BINARY_FALSE_VALUES = {"0", "false", "no", "off", ""}


@dataclass(frozen=True)
class LeadSheetConfig:
    key: str
    label: str
    worksheet_env: str
    default_worksheet: str
    template_env: str
    default_template_file: str
    subject_env: str
    default_subject: str
    fields: tuple
    required_fields: frozenset
    url_fields: frozenset = frozenset()

    @property
    def headers(self):
        return [header for _, header in self.fields]

    @property
    def field_keys(self):
        return [key for key, _ in self.fields]

    @property
    def header_to_key(self):
        return {header: key for key, header in self.fields}


GENERAL_CONFIG = LeadSheetConfig(
    key="general",
    label="General Lead Outreach",
    worksheet_env="GOOGLE_WORKSHEET_NAME",
    default_worksheet="Sheet1",
    template_env="EMAIL_TEMPLATE_FILE",
    default_template_file="email_template.txt",
    subject_env="EMAIL_SUBJECT",
    default_subject="Quick note for {company_name}",
    fields=(
        ("submitted_at", "Submitted At"),
        ("name", "Name"),
        ("company_name", "Company Name"),
        ("linkedin_url", "LinkedIn Account"),
        ("email", "Email"),
        ("email_sent", "Email Sent"),
    ),
    required_fields=frozenset(
        {"name", "company_name", "linkedin_url", "email"}
    ),
)

ROLE_CONFIG = LeadSheetConfig(
    key="role",
    label="Role Specific Outreach",
    worksheet_env="GOOGLE_ROLE_WORKSHEET_NAME",
    default_worksheet="Sheet2",
    template_env="ROLE_EMAIL_TEMPLATE_FILE",
    default_template_file="role_email_template.txt",
    subject_env="ROLE_EMAIL_SUBJECT",
    default_subject="Regarding {job_title} at {company_name}",
    fields=(
        ("submitted_at", "Submitted At"),
        ("name", "Name"),
        ("company_name", "Company Name"),
        ("linkedin_url", "LinkedIn Account"),
        ("email", "Email"),
        ("job_title", "Job Title"),
        ("job_id", "Job ID"),
        ("job_link", "Job Link"),
        ("email_sent", "Email Sent"),
    ),
    required_fields=frozenset(
        {
            "name",
            "company_name",
            "linkedin_url",
            "email",
            "job_title",
            "job_id",
        }
    ),
    url_fields=frozenset({"job_link"}),
)

SHEET_CONFIGS = {
    GENERAL_CONFIG.key: GENERAL_CONFIG,
    ROLE_CONFIG.key: ROLE_CONFIG,
}

# Compatibility alias for older imports/tests that referenced the Sheet1 headers.
HEADERS = GENERAL_CONFIG.headers


def get_sheet_config(sheet_key="general"):
    try:
        return SHEET_CONFIGS[sheet_key]
    except KeyError as exc:
        raise ValueError(f"Unknown lead sheet: {sheet_key}") from exc


def get_field_label(config, field_key):
    for key, header in config.fields:
        if key == field_key:
            return header
    return field_key.replace("_", " ").title()


def parse_binary_value(value):
    if isinstance(value, bool):
        return "1" if value else "0"

    text_value = str(value).strip().lower()
    if text_value in BINARY_TRUE_VALUES:
        return "1"
    if text_value in BINARY_FALSE_VALUES:
        return "0"
    return None


def validate_url(value, errors, field_key, label, require_linkedin=False):
    if not value:
        return

    parsed_link = urlparse(value)
    hostname = parsed_link.hostname or ""
    if parsed_link.scheme not in ("http", "https"):
        errors[field_key] = f"Enter a valid {label} URL."
        return

    if require_linkedin and not (
        hostname == "linkedin.com" or hostname.endswith(".linkedin.com")
    ):
        errors[field_key] = "Enter a valid LinkedIn URL."


def validate_lead(payload, sheet_key="general"):
    config = get_sheet_config(sheet_key)
    email_sent = parse_binary_value(payload.get("email_sent", "0"))
    lead = {}
    errors = {}

    for field_key in config.field_keys:
        if field_key == "submitted_at":
            continue
        if field_key == "email_sent":
            lead[field_key] = email_sent or "0"
            continue
        lead[field_key] = str(payload.get(field_key, "")).strip()

    for field_key in config.required_fields:
        if not lead.get(field_key):
            errors[field_key] = f"{get_field_label(config, field_key)} is required."

    if lead.get("email") and not EMAIL_PATTERN.match(lead["email"]):
        errors["email"] = "Enter a valid email address."

    if email_sent is None:
        errors["email_sent"] = "Email sent must be a binary value: 0 or 1."

    validate_url(
        lead.get("linkedin_url", ""),
        errors,
        "linkedin_url",
        "LinkedIn",
        require_linkedin=True,
    )
    for field_key in config.url_fields:
        validate_url(
            lead.get(field_key, ""),
            errors,
            field_key,
            get_field_label(config, field_key),
        )

    return lead, errors


def get_worksheet(sheet_key="general"):
    config = get_sheet_config(sheet_key)
    sheet_url = os.getenv("GOOGLE_SHEET_URL", "").strip()
    credential_file = os.getenv(
        "GOOGLE_SERVICE_ACCOUNT_FILE", "service-account.json"
    ).strip()
    worksheet_name = (
        os.getenv(config.worksheet_env, "").strip() or config.default_worksheet
    )

    if not sheet_url:
        raise RuntimeError("GOOGLE_SHEET_URL has not been configured.")
    if not Path(credential_file).is_file():
        raise RuntimeError(
            "Google service-account credential file was not found. "
            "Set GOOGLE_SERVICE_ACCOUNT_FILE in .env."
        )

    credentials = Credentials.from_service_account_file(
        credential_file, scopes=SCOPES
    )
    client = gspread.authorize(credentials)
    spreadsheet = client.open_by_url(sheet_url)
    return spreadsheet.worksheet(worksheet_name)


def ensure_headers(worksheet, sheet_key="general"):
    config = get_sheet_config(sheet_key)
    header_row = worksheet.row_values(1)
    if not header_row:
        worksheet.append_row(config.headers, value_input_option="RAW")
        return config.headers

    updated_headers = list(header_row)
    for header in config.headers:
        if header not in updated_headers:
            updated_headers.append(header)
            worksheet.update_cell(1, len(updated_headers), header)

    return updated_headers


def row_to_lead(config, header_row, row):
    values = row + [""] * (len(header_row) - len(row))
    lead = {key: "" for key in config.field_keys}

    for header, value in zip(header_row, values):
        field_key = config.header_to_key.get(header)
        if field_key:
            lead[field_key] = value

    lead["email_sent"] = lead.get("email_sent") or "0"
    return lead


def lead_to_row(config, header_row, lead):
    field_values = {
        "submitted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **lead,
    }
    return [
        field_values.get(config.header_to_key.get(header, ""), "")
        for header in header_row
    ]


def append_lead(sheet_key, lead):
    config = get_sheet_config(sheet_key)
    worksheet = get_worksheet(config.key)
    header_row = ensure_headers(worksheet, config.key)
    worksheet.append_row(
        lead_to_row(config, header_row, lead),
        value_input_option="RAW",
    )


def read_leads(sheet_key="general", include_row_number=False):
    config = get_sheet_config(sheet_key)
    worksheet = get_worksheet(config.key)
    header_row = ensure_headers(worksheet, config.key)
    rows = worksheet.get_all_values()[1:]
    leads = []

    for row_number, row in enumerate(rows, start=2):
        if not any(str(value).strip() for value in row):
            continue

        lead = row_to_lead(config, header_row, row)
        if include_row_number:
            lead["row_number"] = row_number
        leads.append(lead)

    return leads


def get_email_sent_column(header_row):
    return header_row.index("Email Sent") + 1
