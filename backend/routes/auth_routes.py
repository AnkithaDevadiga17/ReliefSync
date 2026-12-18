
import hashlib
import json
import logging
import re
import smtplib
import uuid
from email.message import EmailMessage
from pathlib import Path
import os

from flask import Blueprint, request, jsonify, session, current_app
from werkzeug.utils import secure_filename
from werkzeug.security import (
    check_password_hash,
    generate_password_hash
)
from config.db import get_db_connection
from volunteer_verification import (
    IDENTITY_DIRECTORY,
    create_area_notifications,
    document_fingerprint,
    evaluate_document,
    read_identity_upload,
    run_document_ocr,
    valid_indian_mobile,
)

auth_bp = Blueprint("auth", __name__)

PROOF_EXTENSIONS = {"pdf", "jpg", "jpeg", "png", "webp", "doc", "docx"}
PROOF_MAX_BYTES = 5 * 1024 * 1024
PROOF_DIR = Path(__file__).resolve().parent.parent / "uploads" / "authority_proofs"


def register_volunteer(data, identity_file):
    full_name = str(data.get("full_name") or "").strip()
    email = str(data.get("email") or "").strip().lower()
    phone = str(data.get("phone") or "").strip()
    address = str(data.get("address") or "").strip()
    password = data.get("password") or ""
    skills = str(data.get("skills") or "").strip() or None
    availability = str(data.get("availability") or "available").strip().lower()

    if not full_name or len(full_name) > 100:
        return jsonify({"success": False, "message": "Enter a name up to 100 characters."}), 400
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 150:
        return jsonify({"success": False, "message": "Enter a valid email address."}), 400
    if not valid_indian_mobile(phone):
        return jsonify({"success": False, "message": "Enter a valid 10-digit Indian mobile number."}), 400
    if not address or len(address) > 500:
        return jsonify({"success": False, "message": "Enter an address up to 500 characters."}), 400
    if availability not in {"available", "unavailable"}:
        return jsonify({"success": False, "message": "Choose a valid availability status."}), 400
    try:
        location_id = int(data.get("location_id"))
        if location_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"success": False, "message": "Select a valid affected area."}), 400

    try:
        original_name, extension, mime_type, content = read_identity_upload(identity_file)
        fingerprint = document_fingerprint(content, current_app.secret_key)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400

    password_hash = generate_password_hash(password)
    storage_key = str(uuid.uuid4())
    stored_path = IDENTITY_DIRECTORY / f"{storage_key}.{extension}"
    connection = None
    acquired_locks = []
    initial_commit = False

    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            lock_names = (
                "rs-vp-" + hashlib.sha256(phone.encode("utf-8")).hexdigest()[:55],
                "rs-ve-" + hashlib.sha256(email.encode("utf-8")).hexdigest()[:55],
                "rs-vd-" + fingerprint[:55],
            )
            for lock_name in lock_names:
                cursor.execute("SELECT GET_LOCK(%s, 5) AS acquired", (lock_name,))
                if int((cursor.fetchone() or {}).get("acquired") or 0) != 1:
                    return jsonify({
                        "success": False,
                        "message": "Registration is busy. Please try again.",
                    }), 503
                acquired_locks.append(lock_name)

            cursor.execute(
                "SELECT user_id, account_status FROM users WHERE LOWER(email) = %s",
                (email,),
            )
            if cursor.fetchone():
                return jsonify({
                    "success": False,
                    "message": "An account with this email already exists.",
                }), 409

            phone_digits = (
                "RIGHT(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE("
                "phone, '+', ''), '-', ''), ' ', ''), '(', ''), ')', ''), '.', ''), 10)"
            )
            cursor.execute(
                f"SELECT user_id FROM users WHERE phone IS NOT NULL AND {phone_digits} = %s LIMIT 1",
                (phone,),
            )
            duplicate_phone = cursor.fetchone()
            if not duplicate_phone:
                cursor.execute(
                    f"SELECT volunteer_id FROM volunteers WHERE {phone_digits} = %s LIMIT 1",
                    (phone,),
                )
                duplicate_phone = cursor.fetchone()
            if duplicate_phone:
                return jsonify({
                    "success": False,
                    "message": "A volunteer or account with this phone number already exists.",
                }), 409

            cursor.execute(
                "SELECT volunteer_id FROM volunteers WHERE LOWER(email) = %s LIMIT 1",
                (email,),
            )
            if cursor.fetchone():
                return jsonify({
                    "success": False,
                    "message": "A volunteer profile with this email already exists.",
                }), 409

            cursor.execute(
                """
                SELECT 1
                FROM disaster_areas AS da
                INNER JOIN disasters AS d ON d.disaster_id = da.disaster_id
                WHERE da.location_id = %s
                  AND LOWER(d.status) IN ('reported', 'active', 'monitoring')
                LIMIT 1
                """,
                (location_id,),
            )
            if not cursor.fetchone():
                return jsonify({
                    "success": False,
                    "message": "Select an affected area linked to a current disaster.",
                }), 400

            cursor.execute(
                "SELECT document_id FROM volunteer_identity_documents WHERE fingerprint = %s LIMIT 1",
                (fingerprint,),
            )
            duplicate_document = cursor.fetchone() is not None

            IDENTITY_DIRECTORY.mkdir(parents=True, exist_ok=True)
            stored_path.write_bytes(content)
            try:
                cursor.execute(
                    """
                    INSERT INTO users
                        (full_name, email, password_hash, role, is_active, phone)
                    VALUES (%s, %s, %s, 'volunteer', 1, %s)
                    """,
                    (full_name, email, password_hash, phone),
                )
                user_id = cursor.lastrowid
                cursor.execute(
                    """
                    INSERT INTO volunteers (
                        user_id, location_id, full_name, email, phone, address,
                        skills, availability, verification_status
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'Processing')
                    """,
                    (
                        user_id,
                        location_id,
                        full_name,
                        email,
                        phone,
                        address,
                        skills,
                        availability,
                    ),
                )
                volunteer_id = cursor.lastrowid
                cursor.execute(
                    """
                    INSERT INTO volunteer_identity_documents (
                        volunteer_id, storage_key, original_filename, mime_type,
                        file_size, fingerprint, ocr_status, duplicate_document,
                        verification_flags
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, 'processing', %s, %s)
                    """,
                    (
                        volunteer_id,
                        storage_key,
                        original_name[:255],
                        mime_type,
                        len(content),
                        fingerprint,
                        int(duplicate_document),
                        json.dumps(["processing"]),
                    ),
                )
                document_id = cursor.lastrowid
                connection.commit()
                initial_commit = True
            except Exception:
                connection.rollback()
                stored_path.unlink(missing_ok=True)
                raise

        with connection.cursor() as cursor:
            for lock_name in acquired_locks:
                cursor.execute("SELECT RELEASE_LOCK(%s)", (lock_name,))
        acquired_locks.clear()

        try:
            ocr_result = run_document_ocr(content, mime_type)
            evaluation = evaluate_document(
                full_name,
                ocr_result,
                duplicate_document,
            )
            ocr_status = "completed"
        except Exception:
            current_app.logger.exception(
                "Volunteer identity document OCR failed for document %s.",
                document_id,
            )
            ocr_result = {"readability": "unreadable", "extracted_name": None}
            evaluation = {
                "name_match": "unavailable",
                "flags": ["ocr_failed"],
                "verification_status": "Flagged for Review",
            }
            ocr_status = "failed"

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE volunteer_identity_documents
                    SET ocr_status = %s,
                        extracted_name = %s,
                        readability = %s,
                        name_match = %s,
                        duplicate_document = %s,
                        verification_flags = %s
                    WHERE document_id = %s
                    """,
                    (
                        ocr_status,
                        ocr_result.get("extracted_name"),
                        ocr_result["readability"],
                        evaluation["name_match"],
                        int(duplicate_document),
                        json.dumps(evaluation["flags"]),
                        document_id,
                    ),
                )
                cursor.execute(
                    """
                    UPDATE volunteers
                    SET verification_status = %s
                    WHERE volunteer_id = %s
                    """,
                    (evaluation["verification_status"], volunteer_id),
                )
                cursor.execute(
                    "SELECT registered_at FROM volunteers WHERE volunteer_id = %s",
                    (volunteer_id,),
                )
                volunteer = cursor.fetchone()
                cursor.execute(
                    "SELECT location_name FROM locations WHERE location_id = %s",
                    (location_id,),
                )
                area = cursor.fetchone()
                create_area_notifications(
                    cursor,
                    volunteer_id,
                    full_name,
                    location_id,
                    area["location_name"] if area else "Affected area",
                    volunteer["registered_at"] if volunteer else None,
                    evaluation["verification_status"],
                    evaluation["flags"],
                )
            connection.commit()
        except Exception:
            connection.rollback()
            current_app.logger.exception(
                "Could not save volunteer verification results for volunteer %s.",
                volunteer_id,
            )
            return jsonify({
                "success": True,
                "verification_pending": True,
                "verification_status": "Processing",
                "message": "Registration was saved, but verification could not finish. The application remains in the review queue.",
            }), 201

        email_sent = False
        smtp_host = os.getenv("SMTP_HOST")
        smtp_user = os.getenv("SMTP_USER")
        smtp_password = os.getenv("SMTP_PASSWORD")
        if smtp_host and smtp_user and smtp_password:
            try:
                message = EmailMessage()
                message["Subject"] = "Welcome to ReliefSync volunteer network"
                message["From"] = os.getenv("SMTP_FROM", smtp_user)
                message["To"] = email
                message.set_content(
                    f"Hello {full_name},\n\nYour ReliefSync volunteer registration "
                    "was received and is awaiting identity-document review. "
                    "Sign in to ReliefSync to follow its status.\n\nReliefSync Team"
                )
                with smtplib.SMTP(
                    smtp_host,
                    int(os.getenv("SMTP_PORT", "587")),
                    timeout=10,
                ) as server:
                    server.starttls()
                    server.login(smtp_user, smtp_password)
                    server.send_message(message)
                email_sent = True
            except Exception:
                logging.exception("Could not send volunteer registration email.")

        return jsonify({
            "success": True,
            "verification_pending": True,
            "verification_status": evaluation["verification_status"],
            "message": "Volunteer registration received. Automated checks are complete where possible; an authorized coordinator must review the document before approval.",
            "email_sent": email_sent,
        }), 201
    except Exception:
        if connection:
            connection.rollback()
        if not initial_commit and stored_path.exists():
            stored_path.unlink(missing_ok=True)
        current_app.logger.exception("Could not register volunteer application.")
        return jsonify({
            "success": False,
            "message": "Volunteer registration failed. Please try again.",
        }), 500
    finally:
        if connection:
            if acquired_locks:
                try:
                    with connection.cursor() as cursor:
                        for lock_name in acquired_locks:
                            cursor.execute(
                                "SELECT RELEASE_LOCK(%s)",
                                (lock_name,),
                            )
                except Exception:
                    current_app.logger.exception(
                        "Could not release volunteer registration lock."
                    )
            connection.close()


# -------------------------------
# REGISTER (volunteer, or coordinator / NGO pending admin approval)
# -------------------------------
@auth_bp.route("/register", methods=["POST"])
def register():
    # Coordinator / NGO applications arrive as multipart (they carry a proof file).
    if request.mimetype == "multipart/form-data":
        data = request.form.to_dict()
    else:
        data = request.get_json(silent=True) or {}
    proof_file = request.files.get("proof") if request.mimetype == "multipart/form-data" else None

    full_name = (data.get("full_name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    phone = (data.get("phone") or "").strip()
    skills = (data.get("skills") or "").strip()
    location_id = data.get("location_id") or None

    # Module 14: account type. Admin can never be self-registered.
    account_type = (data.get("account_type") or "volunteer").strip().lower()
    organization_name = (data.get("organization_name") or "").strip()
    registration_reason = (data.get("registration_reason") or "").strip()

    if account_type not in ("volunteer", "coordinator", "ngo"):
        return jsonify({
            "success": False,
            "message": "Choose a valid account type."
        }), 400

    needs_approval = account_type in ("coordinator", "ngo")

    if needs_approval:
        authority_type = " ".join((data.get("authority_type") or "").split())
        designation_office = (data.get("designation_office") or "").strip()
        jurisdiction_text = (data.get("jurisdiction_text") or "").strip()
        if not authority_type or len(authority_type) > 100:
            return jsonify({"success": False, "message": "Say who you are applying as (up to 100 characters)."}), 400
        if account_type == "ngo" and not organization_name:
            return jsonify({
                "success": False,
                "message": "Organisation name is required for an NGO application."
            }), 400
        if not registration_reason or not jurisdiction_text:
            return jsonify({
                "success": False,
                "message": "The area you will manage and the reason are required."
            }), 400
        if (len(organization_name) > 150 or len(registration_reason) > 1000
                or len(designation_office) > 200 or len(jurisdiction_text) > 250):
            return jsonify({
                "success": False,
                "message": "One of the fields is too long."
            }), 400
        if not proof_file or not proof_file.filename:
            return jsonify({
                "success": False,
                "message": "Attach one proof of your authority (appointment letter, ID card or registration certificate)."
            }), 400
        proof_original = secure_filename(proof_file.filename)
        proof_ext = proof_original.rsplit(".", 1)[-1].lower() if "." in proof_original else ""
        if proof_ext not in PROOF_EXTENSIONS:
            return jsonify({"success": False, "message": "Proof must be a PDF, image (JPG, PNG, WEBP) or Word (DOC, DOCX) file."}), 400
        proof_bytes = proof_file.read(PROOF_MAX_BYTES + 1)
        if not proof_bytes or len(proof_bytes) > PROOF_MAX_BYTES:
            return jsonify({"success": False, "message": "Proof must be between 1 byte and 5 MB."}), 400
        magic_ok = (
            proof_bytes.startswith(b"%PDF") if proof_ext == "pdf"
            else proof_bytes.startswith(b"\xff\xd8\xff") if proof_ext in ("jpg", "jpeg")
            else proof_bytes.startswith(b"\x89PNG") if proof_ext == "png"
            else (proof_bytes[:4] == b"RIFF" and proof_bytes[8:12] == b"WEBP") if proof_ext == "webp"
            else proof_bytes.startswith(b"PK\x03\x04") if proof_ext == "docx"
            else proof_bytes.startswith(b"\xd0\xcf\x11\xe0")
        )
        if not magic_ok:
            return jsonify({"success": False, "message": "The proof file does not look like a valid file of its type."}), 400

    if not full_name or not email or not password or not phone:
        return jsonify({
            "success": False,
            "message": "All fields are required."
        }), 400

    if len(password) < 8:
        return jsonify({
            "success": False,
            "message": "Password must contain at least 8 characters."
        }), 400

    if len(phone) < 7 or len(phone) > 20:
        return jsonify({"success": False, "message": "Enter a valid phone number."}), 400

    if location_id not in (None, ""):
        try:
            location_id = int(location_id)
            if location_id <= 0:
                raise ValueError
        except (ValueError, TypeError):
            return jsonify({"success": False, "message": "Select a valid location."}), 400
    else:
        location_id = None

    if not needs_approval:
        return register_volunteer(
            data,
            request.files.get("identity_document"),
        )

    password_hash = generate_password_hash(password)

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT user_id, account_status FROM users WHERE email = %s",
                (email,)
            )
            existing = cursor.fetchone()

            if existing:
                if existing.get("account_status") == "rejected":
                    return jsonify({
                        "success": False,
                        "message": "This email cannot be used to register. Please contact the administrator."
                    }), 409
                if existing.get("account_status") == "pending":
                    return jsonify({
                        "success": False,
                        "message": "A registration with this email is already awaiting admin approval."
                    }), 409
                return jsonify({
                    "success": False,
                    "message": "An account with this email already exists."
                }), 409

            if needs_approval:
                PROOF_DIR.mkdir(parents=True, exist_ok=True)
                saved_name = f"{uuid.uuid4().hex}.{proof_ext}"
                (PROOF_DIR / saved_name).write_bytes(proof_bytes)
                try:
                    cursor.execute(
                        """
                        INSERT INTO users
                        (full_name, email, password_hash, role, is_active,
                         account_status, phone, organization_name, registration_reason,
                         authority_type, designation_office, jurisdiction_text,
                         proof_file, proof_original_name)
                        VALUES (%s, %s, %s, %s, 0, 'pending', %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (full_name, email, password_hash, account_type,
                         phone, organization_name, registration_reason,
                         authority_type, designation_office or None, jurisdiction_text,
                         saved_name, proof_original[:255])
                    )
                    connection.commit()
                except Exception:
                    (PROOF_DIR / saved_name).unlink(missing_ok=True)
                    raise
                return jsonify({
                    "success": True,
                    "pending": True,
                    "message": "Registration received. Your account is awaiting admin approval; you will be able to sign in once it is approved.",
                    "email_sent": False
                }), 201

            cursor.execute(
                """
                INSERT INTO users
                (full_name, email, password_hash, role, is_active)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (full_name, email, password_hash, "volunteer", 1)
            )

            user_id = cursor.lastrowid
            cursor.execute(
                """
                INSERT INTO volunteers
                    (user_id, location_id, full_name, email, phone, skills, availability)
                VALUES (%s, %s, %s, %s, %s, %s, 'available')
                """,
                (user_id, location_id, full_name, email, phone, skills or None)
            )

        connection.commit()

        email_sent = False
        smtp_host = os.getenv("SMTP_HOST")
        smtp_user = os.getenv("SMTP_USER")
        smtp_password = os.getenv("SMTP_PASSWORD")
        if smtp_host and smtp_user and smtp_password:
            try:
                message = EmailMessage()
                message["Subject"] = "Welcome to ReliefSync volunteer network"
                message["From"] = os.getenv("SMTP_FROM", smtp_user)
                message["To"] = email
                message.set_content(
                    f"Hello {full_name},\n\nYour ReliefSync volunteer account has been created. "
                    "You can now sign in using your registered email and password.\n\nReliefSync Team"
                )
                with smtplib.SMTP(smtp_host, int(os.getenv("SMTP_PORT", "587")), timeout=10) as server:
                    server.starttls()
                    server.login(smtp_user, smtp_password)
                    server.send_message(message)
                email_sent = True
            except Exception:
                email_sent = False

        return jsonify({
            "success": True,
            "message": "Volunteer account and volunteer profile created successfully.",
            "email_sent": email_sent
        }), 201

    except Exception:
        if connection:
            connection.rollback()

        return jsonify({
            "success": False,
            "message": "Registration failed. Please try again."
        }), 500

    finally:
        if connection:
            connection.close()


# -------------------------------
# LOGIN
# -------------------------------
@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}

    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        return jsonify({
            "success": False,
            "message": "Email and password are required."
        }), 400

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id, full_name, email,
                       password_hash, role, is_active, account_status
                FROM users
                WHERE email = %s
                """,
                (email,)
            )

            user = cursor.fetchone()

        if not user:
            return jsonify({
                "success": False,
                "message": "Invalid email or password."
            }), 401

        # Module 14: pending / rejected accounts are told why, but only
        # after the password is proven, so statuses are not leaked.
        if user.get("account_status") in ("pending", "rejected"):
            if not check_password_hash(user["password_hash"], password):
                return jsonify({
                    "success": False,
                    "message": "Invalid email or password."
                }), 401
            if user["account_status"] == "pending":
                return jsonify({
                    "success": False,
                    "message": "Your account is awaiting admin approval. You can sign in once it has been approved."
                }), 403
            return jsonify({
                "success": False,
                "message": "Your registration was not approved. Please contact the administrator."
            }), 403

        if not user["is_active"]:
            return jsonify({
                "success": False,
                "message": "Your account is inactive."
            }), 403

        if not check_password_hash(
            user["password_hash"], password
        ):
            return jsonify({
                "success": False,
                "message": "Invalid email or password."
            }), 401

        session.clear()
        session.permanent = True

        session["user_id"] = user["user_id"]
        session["full_name"] = user["full_name"]
        session["email"] = user["email"]
        session["role"] = user["role"]

        return jsonify({
            "success": True,
            "message": "Login successful.",
            "user": {
                "user_id": user["user_id"],
                "full_name": user["full_name"],
                "email": user["email"],
                "role": user["role"]
            }
        }), 200

    except Exception:
        return jsonify({
            "success": False,
            "message": "Login failed due to a server error."
        }), 500

    finally:
        if connection:
            connection.close()


# -------------------------------
# CHECK SESSION
# -------------------------------
@auth_bp.route("/session", methods=["GET"])
def check_session():
    if "user_id" not in session:
        return jsonify({
            "success": False,
            "logged_in": False,
            "message": "Not logged in."
        }), 401

    return jsonify({
        "success": True,
        "logged_in": True,
        "user": {
            "user_id": session["user_id"],
            "full_name": session["full_name"],
            "email": session["email"],
            "role": session["role"]
        }
    }), 200


# -------------------------------
# LOGOUT
# -------------------------------
@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()

    return jsonify({
        "success": True,
        "message": "Logged out successfully."
    }), 200


# -------------------------------
# CHANGE PASSWORD (authenticated user)
# -------------------------------
@auth_bp.route("/change-password", methods=["POST"])
def change_password():
    if not session.get("user_id"):
        return jsonify({"success": False, "message": "Please sign in first."}), 401
    data = request.get_json(silent=True) or {}
    current_password = data.get("current_password") or ""
    new_password = data.get("new_password") or ""
    if len(new_password) < 8:
        return jsonify({"success": False, "message": "New password must contain at least 8 characters."}), 400
    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute("SELECT password_hash FROM users WHERE user_id=%s", (session["user_id"],))
            row = cursor.fetchone()
            if not row or not check_password_hash(row["password_hash"], current_password):
                return jsonify({"success": False, "message": "Current password is incorrect."}), 400
            cursor.execute(
                "UPDATE users SET password_hash=%s WHERE user_id=%s",
                (generate_password_hash(new_password), session["user_id"])
            )
        connection.commit()
        return jsonify({"success": True, "message": "Password changed successfully."}), 200
    except Exception:
        if connection:
            connection.rollback()
        return jsonify({"success": False, "message": "Could not change password."}), 500
    finally:
        if connection:
            connection.close()
