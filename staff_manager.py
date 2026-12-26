
from database import connect


def add_staff(telegram_id, owner_id):
    with connect() as conn:
        owner = conn.execute(
            "SELECT role FROM admins WHERE telegram_id=? AND active=1",
            (str(owner_id),)
        ).fetchone()

        if not owner or owner["role"] != "owner":
            return False

        conn.execute("""
            INSERT INTO admins (telegram_id, role, active)
            VALUES (?, 'staff', 1)
            ON CONFLICT(telegram_id)
            DO UPDATE SET role='staff', active=1
        """, (str(telegram_id),))

        return True


def remove_staff(telegram_id, owner_id):
    with connect() as conn:
        owner = conn.execute(
            "SELECT role FROM admins WHERE telegram_id=? AND active=1",
            (str(owner_id),)
        ).fetchone()

        if not owner or owner["role"] != "owner":
            return False

        conn.execute("""
            UPDATE admins
            SET active=0
            WHERE telegram_id=? AND role='staff'
        """, (str(telegram_id),))

        return True


def list_staff(owner_id):
    with connect() as conn:
        owner = conn.execute(
            "SELECT role FROM admins WHERE telegram_id=? AND active=1",
            (str(owner_id),)
        ).fetchone()

        if not owner or owner["role"] != "owner":
            return []

        return conn.execute("""
            SELECT telegram_id
            FROM admins
            WHERE role='staff' AND active=1
            ORDER BY telegram_id
        """).fetchall()
