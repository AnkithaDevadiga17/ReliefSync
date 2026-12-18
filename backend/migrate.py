"""Apply the SQL files in backend/migrations/ once each, in name order.

    cd backend
    python migrate.py            # apply anything not yet applied
    python migrate.py --status   # list applied and pending migrations

Each file is recorded in the schema_migrations table after it succeeds, so
running the command again is safe. Migrations only add things; none of them
drops or rewrites existing data. Take a database backup before the first run.
"""

import re
import sys
from pathlib import Path

from config.db import get_db_connection

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def split_statements(sql_text):
    """Split a SQL file on semicolons, ignoring full-line '--' comments."""
    lines = [
        line for line in sql_text.splitlines()
        if not line.strip().startswith("--")
    ]
    return [
        statement.strip()
        for statement in "\n".join(lines).split(";")
        if statement.strip()
    ]


def ensure_table(cursor):
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version VARCHAR(100) NOT NULL PRIMARY KEY,
            applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )


def applied_versions(cursor):
    cursor.execute("SELECT version FROM schema_migrations")
    return {row["version"] for row in cursor.fetchall()}


def main(argv):
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    for path in files:
        if not re.match(r"^\d{3}_[a-z0-9_]+\.sql$", path.name):
            raise SystemExit(f"Bad migration file name: {path.name}")

    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            ensure_table(cursor)
            connection.commit()
            done = applied_versions(cursor)

            if "--status" in argv:
                for path in files:
                    state = "applied" if path.name in done else "PENDING"
                    print(f"{state:8} {path.name}")
                return

            pending = [path for path in files if path.name not in done]
            if not pending:
                print("Database is up to date.")
                return

            for path in pending:
                print(f"Applying {path.name} ...")
                for statement in split_statements(path.read_text(encoding="utf-8")):
                    cursor.execute(statement)
                cursor.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)",
                    (path.name,),
                )
                connection.commit()
                print("  done")
    finally:
        connection.close()


if __name__ == "__main__":
    main(sys.argv[1:])
