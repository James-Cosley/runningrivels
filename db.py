import hashlib
import os
import secrets
import sqlite3
from datetime import datetime, timedelta

try:
    import libsql_experimental as libsql
    HAS_LIBSQL = True
except Exception:
    libsql = None
    HAS_LIBSQL = False



def _clean_turso_url(raw: str) -> str:
    u = (raw or "").strip().strip('"').strip("'").rstrip("/")
    if u.startswith("https://"):
        u = "libsql://" + u[len("https://"):]
    elif u.startswith("http://"):
        u = "libsql://" + u[len("http://"):]
    return u

def get_conn():
    url = _clean_turso_url(os.environ.get("TURSO_DATABASE_URL", "")).strip()
    token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    if HAS_LIBSQL and url and token:
        try:
            # Direct Turso Cloud connection (bypasses deprecated embedded-replica sync)
            conn = libsql.connect(url, auth_token=token)
            return conn, True
        except Exception as e:
            print(f"[db] Turso direct connect failed ({e}), falling back to local SQLite.")
            conn = sqlite3.connect("running_rivals.db", check_same_thread=False)
            return conn, False
    conn = sqlite3.connect("running_rivals.db", check_same_thread=False)
    return conn, False


def safe_sync(conn, is_turso: bool):
    try:
        conn.commit()
    except Exception:
        pass
    if is_turso and hasattr(conn, "sync"):
        try:
            conn.sync()
        except Exception:
            pass


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"pbkdf2${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash or not stored_hash.startswith("pbkdf2$"):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3:
        return False
    _, salt, _ = parts
    return secrets.compare_digest(hash_password(password, salt), stored_hash)


def init_db():
    conn, is_turso = get_conn()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            display_name TEXT DEFAULT '',
            team TEXT DEFAULT '',
            city TEXT DEFAULT 'San Diego, CA',
            gender TEXT DEFAULT 'M',
            grad_year TEXT DEFAULT '2027',
            bio TEXT DEFAULT '',
            active_rival TEXT DEFAULT '',
            weekly_goal_mi REAL DEFAULT 25.0,
            is_ai_rival INTEGER DEFAULT 0,
            pr_locked INTEGER DEFAULT 0,
            pr_100 TEXT DEFAULT '',
            pr_200 TEXT DEFAULT '',
            pr_400 TEXT DEFAULT '',
            pr_800 TEXT DEFAULT '',
            pr_1200 TEXT DEFAULT '',
            pr_1600 TEXT DEFAULT '',
            pr_3200 TEXT DEFAULT '',
            pr_3mi TEXT DEFAULT '',
            pr_5k TEXT DEFAULT '',
            pr_half TEXT DEFAULT '',
            pr_marathon TEXT DEFAULT '',
            last_pr_sync TEXT DEFAULT '',
            created_at TEXT DEFAULT ''
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            title TEXT DEFAULT 'Run',
            distance_mi REAL NOT NULL,
            duration_min REAL NOT NULL,
            run_type TEXT DEFAULT 'Easy',
            shoe_name TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            run_date TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS kudos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            emoji TEXT DEFAULT '🔥',
            UNIQUE(run_id, username, emoji)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS meets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            meet_name TEXT NOT NULL,
            meet_date TEXT NOT NULL,
            event_name TEXT NOT NULL,
            mark TEXT NOT NULL,
            place TEXT DEFAULT '',
            notes TEXT DEFAULT ''
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS shoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            name TEXT NOT NULL,
            max_miles REAL DEFAULT 400.0,
            retired INTEGER DEFAULT 0
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS team_wods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team TEXT NOT NULL,
            posted_by TEXT NOT NULL,
            title TEXT NOT NULL,
            distance_mi REAL DEFAULT 5.0,
            description TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS nudges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_user TEXT NOT NULL,
            to_user TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS challenges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            creator TEXT NOT NULL,
            opponent TEXT NOT NULL,
            title TEXT NOT NULL,
            target_mi REAL DEFAULT 30.0,
            end_date TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            created_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS polls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team TEXT NOT NULL,
            posted_by TEXT NOT NULL,
            question TEXT NOT NULL,
            opt_a TEXT NOT NULL,
            opt_b TEXT NOT NULL,
            opt_c TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS poll_votes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            poll_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            choice TEXT NOT NULL,
            UNIQUE(poll_id, username)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS team_goals (
            team TEXT PRIMARY KEY,
            weekly_goal_mi REAL DEFAULT 100.0
        )
    """)

    try:
        cur.execute("ALTER TABLE users ADD COLUMN weekly_goal_mi REAL DEFAULT 25.0")
    except Exception:
        pass

    safe_sync(conn, is_turso)
    return conn, is_turso


def current_week_bounds():
    today = datetime.utcnow().date()
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)
    return monday.isoformat(), sunday.isoformat()


def get_weekly_mileage(cur, username: str) -> float:
    mon, sun = current_week_bounds()
    cur.execute(
        "SELECT COALESCE(SUM(distance_mi), 0) FROM runs WHERE username = ? AND run_date BETWEEN ? AND ?",
        (username, mon, sun),
    )
    row = cur.fetchone()
    return round(float(row[0] or 0.0), 2)
