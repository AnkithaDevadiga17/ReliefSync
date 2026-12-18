import hashlib
import hmac
import io
import os
import re
from difflib import SequenceMatcher
from pathlib import Path

from werkzeug.utils import secure_filename


IDENTITY_MAX_BYTES = 5 * 1024 * 1024
IDENTITY_EXTENSIONS = {"pdf", "jpg", "jpeg", "png"}
IDENTITY_DIRECTORY = (
    Path(__file__).resolve().parent
    / "private_uploads"
    / "volunteer_identity"
)


def valid_indian_mobile(phone):
    return bool(re.fullmatch(r"[6-9]\d{9}", str(phone or "").strip()))


def read_identity_upload(upload):
    if not upload or not upload.filename:
        raise ValueError("Upload an identity document.")

    original_name = secure_filename(upload.filename)
    extension = (
        original_name.rsplit(".", 1)[-1].lower()
        if "." in original_name
        else ""
    )
    if extension not in IDENTITY_EXTENSIONS:
        raise ValueError("Identity documents must be PDF, JPG, JPEG or PNG.")

    content = upload.stream.read(IDENTITY_MAX_BYTES + 1)
    if not content or len(content) > IDENTITY_MAX_BYTES:
        raise ValueError("Identity documents must be between 1 byte and 5 MB.")

    signatures = {
        "pdf": content.startswith(b"%PDF-"),
        "jpg": content.startswith(b"\xff\xd8\xff"),
        "jpeg": content.startswith(b"\xff\xd8\xff"),
        "png": content.startswith(b"\x89PNG\r\n\x1a\n"),
    }
    if not signatures[extension]:
        raise ValueError("The uploaded file does not match its file type.")

    mime_type = "application/pdf" if extension == "pdf" else (
        "image/png" if extension == "png" else "image/jpeg"
    )

    if mime_type.startswith("image/"):
        try:
            from PIL import Image

            with Image.open(io.BytesIO(content)) as image:
                if image.width * image.height > 40000000:
                    raise ValueError("The uploaded image dimensions are too large.")
                image.verify()
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("The uploaded image is invalid or unreadable.") from exc

    if mime_type == "application/pdf":
        try:
            import pymupdf

            with pymupdf.open(stream=content, filetype="pdf") as document:
                if document.page_count < 1:
                    raise ValueError("The uploaded PDF has no pages.")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("The uploaded PDF is invalid or unreadable.") from exc

    return original_name, extension, mime_type, content


def document_fingerprint(content, secret=None):
    key = secret or os.getenv("VOLUNTEER_DOCUMENT_FINGERPRINT_KEY") or os.getenv(
        "SECRET_KEY", ""
    )
    if len(key) < 32:
        raise RuntimeError(
            "Configure a fingerprint key of at least 32 characters."
        )
    return hmac.new(
        key.encode("utf-8"),
        content,
        hashlib.sha256,
    ).hexdigest()


def normalize_name(value):
    return " ".join(re.findall(r"[a-z]+", str(value or "").casefold()))


def extract_person_name(ocr_text):
    lines = [re.sub(r"\s+", " ", line).strip() for line in ocr_text.splitlines()]
    for index, line in enumerate(lines):
        label = re.match(r"^(?:name|नाम)\s*[:\-]?\s*(.*)$", line, re.IGNORECASE)
        if not label:
            continue
        candidate = label.group(1).strip()
        if not candidate and index + 1 < len(lines):
            candidate = lines[index + 1]
        if _is_name_candidate(candidate):
            return candidate[:120]

    excluded = (
        "government",
        "india",
        "unique identification",
        "date of birth",
        "address",
        "male",
        "female",
    )
    for line in lines[:12]:
        if any(term in line.casefold() for term in excluded):
            continue
        if _is_name_candidate(line):
            return line[:120]
    return None


def _is_name_candidate(value):
    words = re.findall(r"[A-Za-z][A-Za-z'.-]*", value or "")
    return (
        1 <= len(words) <= 5
        and len("".join(words)) >= 4
        and not re.search(r"\d", value or "")
    )


def compare_person_names(registered_name, extracted_name):
    registered = normalize_name(registered_name)
    extracted = normalize_name(extracted_name)
    if not registered or not extracted:
        return "unavailable"
    if registered == extracted:
        return "matched"
    return (
        "matched"
        if SequenceMatcher(None, registered, extracted).ratio() >= 0.88
        else "mismatch"
    )


def run_document_ocr(content, mime_type):
    import pytesseract
    from PIL import Image

    configured_tesseract = os.getenv("TESSERACT_CMD", "").strip()
    if configured_tesseract:
        pytesseract.pytesseract.tesseract_cmd = configured_tesseract

    images = []
    if mime_type == "application/pdf":
        import pymupdf

        with pymupdf.open(stream=content, filetype="pdf") as document:
            for page in document[:5]:
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
                images.append(Image.open(io.BytesIO(pixmap.tobytes("png"))))
    else:
        images.append(Image.open(io.BytesIO(content)))

    text = "\n".join(
        pytesseract.image_to_string(image, timeout=15)
        for image in images
    )
    readable = (
        len(re.findall(r"[A-Za-z]", text)) >= 12
        and len(re.findall(r"[A-Za-z]{2,}", text)) >= 2
    )
    return {
        "readability": "readable" if readable else "unreadable",
        "extracted_name": extract_person_name(text) if readable else None,
    }


def evaluate_document(registered_name, ocr_result, duplicate):
    flags = []
    if ocr_result["readability"] != "readable":
        flags.append("document_unreadable")

    name_match = compare_person_names(
        registered_name,
        ocr_result.get("extracted_name"),
    )
    if name_match == "unavailable":
        flags.append("name_not_found")
    elif name_match == "mismatch":
        flags.append("name_mismatch")
    if duplicate:
        flags.append("possible_duplicate_document")

    return {
        "name_match": name_match,
        "flags": flags,
        "verification_status": (
            "Checks Passed" if not flags else "Flagged for Review"
        ),
    }


def create_area_notifications(
    cursor,
    volunteer_id,
    full_name,
    area_id,
    area_name,
    submitted_at,
    verification_status,
    flags,
):
    """Notify only active coordinators assigned to this exact disaster area."""
    cursor.execute(
        """
        SELECT
            u.user_id,
            GROUP_CONCAT(
                DISTINCT CONCAT(d.disaster_type, ' #', d.disaster_id)
                ORDER BY d.disaster_id
                SEPARATOR ', '
            ) AS disasters
        FROM user_disaster_scope AS uds
        INNER JOIN users AS u
            ON u.user_id = uds.user_id
        INNER JOIN disaster_areas AS da
            ON da.disaster_id = uds.disaster_id
           AND da.location_id = %s
        INNER JOIN disasters AS d
            ON d.disaster_id = da.disaster_id
        WHERE LOWER(u.role) IN ('coordinator', 'ngo')
          AND u.is_active = 1
          AND u.account_status = 'active'
          AND LOWER(d.status) IN ('reported', 'active', 'monitoring')
          AND (
              NOT EXISTS (
                  SELECT 1
                  FROM user_area_scope AS limited_area
                  WHERE limited_area.user_id = u.user_id
                    AND limited_area.disaster_id = d.disaster_id
              )
              OR EXISTS (
                  SELECT 1
                  FROM user_area_scope AS matching_area
                  WHERE matching_area.user_id = u.user_id
                    AND matching_area.disaster_id = d.disaster_id
                    AND matching_area.location_id = da.location_id
              )
          )
        GROUP BY u.user_id
        """,
        (area_id,),
    )
    coordinators = cursor.fetchall()
    submitted = submitted_at.strftime("%d %b %Y, %H:%M") if submitted_at else "now"
    base_message = (
        f"Area: {area_name}. Submitted: {submitted}. "
        "Review the identity document and verification checks."
    )

    for coordinator in coordinators:
        recipient_id = coordinator["user_id"]
        details = base_message
        if coordinator.get("disasters"):
            details = f"{details} Disasters: {coordinator['disasters']}."
        notification_types = [("new_volunteer", f"New volunteer: {full_name}")]
        if verification_status == "Flagged for Review":
            notification_types.append(
                ("verification_flag", f"Verification needs review: {full_name}")
            )
        if "possible_duplicate_document" in flags:
            notification_types.append(
                ("duplicate_document", f"Possible duplicate document: {full_name}")
            )

        for notif_type, title in notification_types:
            cursor.execute(
                """
                SELECT notification_id
                FROM notifications
                WHERE recipient_user_id = %s
                  AND notif_type = %s
                  AND ref_id = %s
                  AND (notif_type = 'new_volunteer' OR created_at >= %s)
                LIMIT 1
                """,
                (recipient_id, notif_type, volunteer_id, submitted_at),
            )
            if cursor.fetchone():
                continue
            cursor.execute(
                """
                INSERT INTO notifications (
                    recipient_user_id, notif_type, title, message, link, ref_id
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    recipient_id,
                    notif_type,
                    title[:150],
                    details[:500],
                    f"/volunteer-verifications/{volunteer_id}",
                    volunteer_id,
                ),
            )

    return len(coordinators)
