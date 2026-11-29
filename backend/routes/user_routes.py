
from flask import Blueprint, request, jsonify, session
from werkzeug.security import generate_password_hash
from config.db import get_db_connection

user_bp = Blueprint("users", __name__)


# -----------------------------------
# ADMIN AUTHORIZATION
# -----------------------------------
def is_admin():
    return (
        "user_id" in session
        and session.get("role") == "admin"
    )


# -----------------------------------
# GET ALL USERS
# Admin only
# -----------------------------------
@user_bp.route("/users", methods=["GET"])
def get_users():

    if not is_admin():
        return jsonify({
            "success": False,
            "message": "Admin access required."
        }), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    user_id,
                    full_name,
                    email,
                    role,
                    is_active,
                    created_at
                FROM users
                ORDER BY created_at DESC
            """)

            users = cursor.fetchall()

        return jsonify({
            "success": True,
            "users": users
        }), 200

    except Exception:
        return jsonify({
            "success": False,
            "message": "Unable to retrieve users."
        }), 500

    finally:
        if connection:
            connection.close()


# -----------------------------------
# CREATE COORDINATOR OR NGO
# Admin only
# -----------------------------------
@user_bp.route("/users", methods=["POST"])
def create_user():

    if not is_admin():
        return jsonify({
            "success": False,
            "message": "Admin access required."
        }), 403

    data = request.get_json(silent=True) or {}

    full_name = (data.get("full_name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    role = (data.get("role") or "").strip().lower()

    if not full_name or not email or not password or not role:
        return jsonify({
            "success": False,
            "message": "All fields are required."
        }), 400

    if role not in ["coordinator", "ngo"]:
        return jsonify({
            "success": False,
            "message": "Only Coordinator and NGO accounts can be created here."
        }), 400

    if len(password) < 8:
        return jsonify({
            "success": False,
            "message": "Password must contain at least 8 characters."
        }), 400

    if len(full_name) > 100 or len(email) > 150:
        return jsonify({
            "success": False,
            "message": "Name or email exceeds the allowed length."
        }), 400

    password_hash = generate_password_hash(password)

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            cursor.execute(
                "SELECT user_id FROM users WHERE email = %s",
                (email,)
            )

            if cursor.fetchone():
                return jsonify({
                    "success": False,
                    "message": "An account with this email already exists."
                }), 409

            cursor.execute("""
                INSERT INTO users
                (full_name, email, password_hash, role, is_active)
                VALUES (%s, %s, %s, %s, %s)
            """, (
                full_name,
                email,
                password_hash,
                role,
                1
            ))

        connection.commit()

        return jsonify({
            "success": True,
            "message": f"{role.capitalize()} account created successfully."
        }), 201

    except Exception:
        if connection:
            connection.rollback()

        return jsonify({
            "success": False,
            "message": "Unable to create user."
        }), 500

    finally:
        if connection:
            connection.close()


# -----------------------------------
# ACTIVATE / DEACTIVATE USER
# Admin only
# -----------------------------------
@user_bp.route("/users/<int:user_id>/status", methods=["PATCH"])
def update_user_status(user_id):

    if not is_admin():
        return jsonify({
            "success": False,
            "message": "Admin access required."
        }), 403

    data = request.get_json(silent=True) or {}

    if "is_active" not in data or not isinstance(data["is_active"], bool):
        return jsonify({
            "success": False,
            "message": "A valid is_active value is required."
        }), 400

    new_status = data["is_active"]

    # Prevent an admin from deactivating their own account.
    if user_id == session.get("user_id") and not new_status:
        return jsonify({
            "success": False,
            "message": "You cannot deactivate your own account."
        }), 400

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT user_id FROM users WHERE user_id = %s",
                (user_id,)
            )

            if not cursor.fetchone():
                return jsonify({
                    "success": False,
                    "message": "User not found."
                }), 404

            cursor.execute("""
                UPDATE users
                SET is_active = %s
                WHERE user_id = %s
            """, (1 if new_status else 0, user_id))

        connection.commit()

        return jsonify({
            "success": True,
            "message": "User status updated successfully."
        }), 200

    except Exception:
        if connection:
            connection.rollback()

        return jsonify({
            "success": False,
            "message": "Unable to update user status."
        }), 500

    finally:
        if connection:
            connection.close()


# -----------------------------------
# ASSIGNED SCOPE (Module 10)
# Admin only. Applies to coordinator and NGO users.
# -----------------------------------
SCOPED_ROLES = {"coordinator", "ngo"}


def _scoped_user(cursor, user_id):
    cursor.execute(
        "SELECT user_id, full_name, role FROM users WHERE user_id = %s",
        (user_id,)
    )
    user = cursor.fetchone()
    if not user or str(user["role"]).lower() not in SCOPED_ROLES:
        return None
    return user


@user_bp.route("/users/<int:user_id>/scope", methods=["GET"])
def get_user_scope(user_id):

    if not is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            if not _scoped_user(cursor, user_id):
                return jsonify({
                    "success": False,
                    "message": "Only coordinator and NGO users have an assigned scope."
                }), 404

            cursor.execute("""
                SELECT d.disaster_id, d.disaster_type, d.status
                FROM disasters AS d
                ORDER BY d.disaster_id DESC
            """)
            disasters = cursor.fetchall()

            cursor.execute(
                "SELECT disaster_id FROM user_disaster_scope WHERE user_id = %s",
                (user_id,)
            )
            assigned = {row["disaster_id"] for row in cursor.fetchall()}

            cursor.execute(
                "SELECT disaster_id, location_id FROM user_area_scope WHERE user_id = %s",
                (user_id,)
            )
            narrowed = {}
            for row in cursor.fetchall():
                narrowed.setdefault(row["disaster_id"], []).append(row["location_id"])

            cursor.execute("""
                SELECT da.disaster_id, l.location_id, l.location_name
                FROM disaster_areas AS da
                INNER JOIN locations AS l ON l.location_id = da.location_id
                ORDER BY l.location_name
            """)
            areas = {}
            for row in cursor.fetchall():
                areas.setdefault(row["disaster_id"], []).append({
                    "location_id": row["location_id"],
                    "location_name": row["location_name"]
                })

        for disaster in disasters:
            disaster["assigned"] = disaster["disaster_id"] in assigned
            disaster["areas"] = areas.get(disaster["disaster_id"], [])
            disaster["area_ids"] = narrowed.get(disaster["disaster_id"], [])

        return jsonify({"success": True, "data": disasters}), 200

    except Exception:
        import logging
        logging.exception("Could not load user scope")
        return jsonify({"success": False, "message": "Unable to load assigned scope."}), 500

    finally:
        if connection:
            connection.close()


@user_bp.route("/users/<int:user_id>/scope", methods=["PUT"])
def set_user_scope(user_id):
    """
    Body: {"disasters": [{"disaster_id": 5, "area_ids": [31]}, ...]}
    An empty/missing area_ids list means every area of that disaster.
    The submitted list REPLACES the user's current scope.
    """

    if not is_admin():
        return jsonify({"success": False, "message": "Admin access required."}), 403

    data = request.get_json(silent=True)

    if not isinstance(data, dict) or not isinstance(data.get("disasters"), list):
        return jsonify({"success": False, "message": "Invalid request data."}), 400

    wanted = {}

    for item in data["disasters"]:
        if not isinstance(item, dict):
            return jsonify({"success": False, "message": "Invalid request data."}), 400
        try:
            disaster_id = int(item.get("disaster_id"))
            area_ids = sorted({int(x) for x in (item.get("area_ids") or [])})
        except (ValueError, TypeError):
            return jsonify({"success": False, "message": "Invalid disaster or area."}), 400
        if disaster_id <= 0 or any(x <= 0 for x in area_ids):
            return jsonify({"success": False, "message": "Invalid disaster or area."}), 400
        wanted[disaster_id] = area_ids

    connection = None

    try:
        connection = get_db_connection()

        with connection.cursor() as cursor:

            if not _scoped_user(cursor, user_id):
                return jsonify({
                    "success": False,
                    "message": "Only coordinator and NGO users have an assigned scope."
                }), 404

            for disaster_id, area_ids in wanted.items():

                cursor.execute(
                    "SELECT disaster_id FROM disasters WHERE disaster_id = %s",
                    (disaster_id,)
                )
                if not cursor.fetchone():
                    return jsonify({"success": False, "message": "A selected disaster does not exist."}), 400

                for location_id in area_ids:
                    cursor.execute(
                        "SELECT 1 FROM disaster_areas WHERE disaster_id = %s AND location_id = %s",
                        (disaster_id, location_id)
                    )
                    if not cursor.fetchone():
                        return jsonify({
                            "success": False,
                            "message": "A selected area is not an affected area of that disaster."
                        }), 400

            cursor.execute("DELETE FROM user_area_scope WHERE user_id = %s", (user_id,))
            cursor.execute("DELETE FROM user_disaster_scope WHERE user_id = %s", (user_id,))

            for disaster_id, area_ids in wanted.items():
                cursor.execute(
                    "INSERT INTO user_disaster_scope (user_id, disaster_id, assigned_by) VALUES (%s, %s, %s)",
                    (user_id, disaster_id, session.get("user_id"))
                )
                for location_id in area_ids:
                    cursor.execute(
                        "INSERT INTO user_area_scope (user_id, disaster_id, location_id) VALUES (%s, %s, %s)",
                        (user_id, disaster_id, location_id)
                    )

        connection.commit()

        return jsonify({"success": True, "message": "Assigned scope saved."}), 200

    except Exception:
        if connection:
            connection.rollback()
        import logging
        logging.exception("Could not save user scope")
        return jsonify({"success": False, "message": "Unable to save assigned scope."}), 500

    finally:
        if connection:
            connection.close()

