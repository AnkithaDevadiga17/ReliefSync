"""Module 15: admin notifications and the public admin contact details."""

import logging

from flask import Blueprint, jsonify, request, session

from config.db import get_db_connection

workflow_bp = Blueprint("workflow", __name__)

CONTACT_KEYS = (
    "contact_name",
    "contact_designation",
    "contact_phone",
    "contact_email",
    "contact_hours",
)
CONTACT_MAX = 200


def add_notification(cursor, notif_type, title, message=None, link=None, ref_id=None):
    """Insert an admin notification using the caller's cursor/transaction."""
    cursor.execute(
        "INSERT INTO notifications (notif_type, title, message, link, ref_id) "
        "VALUES (%s, %s, %s, %s, %s)",
        (notif_type, title[:150], (message or "")[:500] or None, link, ref_id),
    )


def _is_admin():
    return str(session.get("role", "")).lower() == "admin"


def _read_contact(cursor):
    cursor.execute(
        "SELECT setting_key, setting_value FROM app_settings WHERE setting_key LIKE 'contact_%'"
    )
    found = {row["setting_key"]: row["setting_value"] for row in cursor.fetchall()}
    return {key: found.get(key) or "" for key in CONTACT_KEYS}


@workflow_bp.route("/public/contact", methods=["GET"])
def public_contact():
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            return jsonify({"success": True, "data": _read_contact(cursor)}), 200
    except Exception:
        logging.exception("Could not load admin contact")
        return jsonify({"success": True, "data": {k: "" for k in CONTACT_KEYS}}), 200
    finally:
        if connection:
            connection.close()


@workflow_bp.route("/settings/contact", methods=["PUT"])
def update_contact():
    if not _is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"success": False, "message": "Invalid request data."}), 400

    values = {}
    for key in CONTACT_KEYS:
        value = str(data.get(key) or "").strip()
        if len(value) > CONTACT_MAX:
            return jsonify({"success": False, "message": "A contact value is too long."}), 400
        values[key] = value

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            for key, value in values.items():
                cursor.execute("DELETE FROM app_settings WHERE setting_key = %s", (key,))
                cursor.execute(
                    "INSERT INTO app_settings (setting_key, setting_value, updated_by) VALUES (%s, %s, %s)",
                    (key, value, session.get("user_id")),
                )
        connection.commit()
        return jsonify({"success": True, "message": "Contact details saved."}), 200
    except Exception:
        if connection:
            connection.rollback()
        logging.exception("Could not save admin contact")
        return jsonify({"success": False, "message": "Unable to save contact details."}), 500
    finally:
        if connection:
            connection.close()


@workflow_bp.route("/notifications", methods=["GET"])
def list_notifications():
    if not _is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT notification_id, notif_type, title, message, link, ref_id, is_read, created_at "
                "FROM notifications WHERE recipient_user_id IS NULL "
                "ORDER BY created_at DESC, notification_id DESC LIMIT 30"
            )
            rows = cursor.fetchall()
            cursor.execute(
                "SELECT COUNT(*) AS n FROM notifications "
                "WHERE recipient_user_id IS NULL AND is_read = 0"
            )
            unread = int(cursor.fetchone()["n"])
        return jsonify({"success": True, "data": rows, "unread": unread}), 200
    except Exception:
        logging.exception("Could not load notifications")
        return jsonify({"success": False, "message": "Unable to load notifications."}), 500
    finally:
        if connection:
            connection.close()


@workflow_bp.route("/notifications/read", methods=["POST"])
def mark_notifications_read():
    if not _is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403
    data = request.get_json(silent=True) or {}
    ids = data.get("ids")
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            if ids is None:
                cursor.execute(
                    "UPDATE notifications SET is_read = 1 "
                    "WHERE recipient_user_id IS NULL AND is_read = 0"
                )
            else:
                if not isinstance(ids, list):
                    return jsonify({"success": False, "message": "Invalid request data."}), 400
                for raw in ids[:100]:
                    try:
                        nid = int(raw)
                    except (TypeError, ValueError):
                        return jsonify({"success": False, "message": "Invalid request data."}), 400
                    cursor.execute(
                        "UPDATE notifications SET is_read = 1 "
                        "WHERE notification_id = %s AND recipient_user_id IS NULL",
                        (nid,),
                    )
        connection.commit()
        return jsonify({"success": True}), 200
    except Exception:
        if connection:
            connection.rollback()
        logging.exception("Could not update notifications")
        return jsonify({"success": False, "message": "Unable to update notifications."}), 500
    finally:
        if connection:
            connection.close()
