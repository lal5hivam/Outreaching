import logging
import os

from flask import Flask, jsonify, render_template, request

from lead_sheets import append_lead, get_sheet_config, read_leads, validate_lead


app = Flask(__name__)
logger = logging.getLogger(__name__)


def invalid_sheet_response(sheet_key):
    return (
        jsonify(
            {
                "ok": False,
                "message": f"Unknown lead sheet: {sheet_key}.",
            }
        ),
        404,
    )


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/leads")
def get_general_leads():
    return get_leads("general")


@app.get("/api/<sheet_key>/leads")
def get_leads(sheet_key):
    try:
        config = get_sheet_config(sheet_key)
        leads = read_leads(config.key)
    except ValueError:
        return invalid_sheet_response(sheet_key)
    except Exception:
        logger.exception("Unable to read %s leads from Google Sheets.", sheet_key)
        return (
            jsonify(
                {
                    "ok": False,
                    "message": "The lead list could not be loaded. Check server configuration.",
                }
            ),
            500,
        )

    return jsonify({"ok": True, "sheet": config.key, "leads": leads})


@app.post("/api/send-pending-emails")
def send_general_pending_lead_emails():
    return send_pending_lead_emails("general")


@app.post("/api/<sheet_key>/send-pending-emails")
def send_pending_lead_emails(sheet_key):
    try:
        config = get_sheet_config(sheet_key)
    except ValueError:
        return invalid_sheet_response(sheet_key)

    try:
        from send_lead_emails import send_pending_emails

        sent_count = send_pending_emails(sheet_key=config.key)
    except Exception:
        logger.exception("Unable to send pending %s lead emails.", config.key)
        return (
            jsonify(
                {
                    "ok": False,
                    "message": "Pending emails could not be sent. Check SMTP and Google Sheet configuration.",
                }
            ),
            500,
        )

    return jsonify(
        {
            "ok": True,
            "sheet": config.key,
            "sent_count": sent_count,
            "message": f"{sent_count} pending {config.label.lower()} email(s) sent.",
        }
    )


@app.post("/api/leads")
def add_general_lead():
    return add_lead("general")


@app.post("/api/<sheet_key>/leads")
def add_lead(sheet_key):
    try:
        config = get_sheet_config(sheet_key)
    except ValueError:
        return invalid_sheet_response(sheet_key)

    payload = request.get_json(silent=True) or request.form
    lead, errors = validate_lead(payload, config.key)
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400

    try:
        append_lead(config.key, lead)
    except Exception:
        logger.exception("Unable to append %s lead to Google Sheets.", config.key)
        return (
            jsonify(
                {
                    "ok": False,
                    "message": "The lead could not be saved. Check server configuration.",
                }
            ),
            500,
        )

    return (
        jsonify(
            {
                "ok": True,
                "sheet": config.key,
                "message": f"{config.label} lead added successfully.",
            }
        ),
        201,
    )


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "").lower() == "true")
