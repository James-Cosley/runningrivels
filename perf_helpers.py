"""
Running Rivals — Performance & Database Health Helpers
Provides a fast DB ping/latency check and 60s cached Feed & Leaderboard loaders.
"""

import time
import streamlit as st


def check_db_health(conn) -> tuple:
    """Return (is_ok, latency_ms) using a lightweight SELECT 1 query."""
    t0 = time.perf_counter()
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1")
        cur.fetchone()
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return (True, ms)
    except Exception:
        return (False, -1.0)


@st.cache_data(ttl=60, show_spinner=False)
def get_cached_feed(_conn, limit: int = 30) -> list:
    """Fetch recent runs for the Feed with a 60-second cache."""
    cur = _conn.cursor()
    try:
        cur.execute(
            """SELECT r.id, r.username, r.title, r.distance_mi, r.duration_min,
                      r.run_type, r.shoe, r.notes, r.run_date,
                      COALESCE(u.team, 'Independent'), COALESCE(r.photo_b64, '')
               FROM runs r
               LEFT JOIN users u ON r.username = u.username
               ORDER BY r.run_date DESC, r.id DESC
               LIMIT ?""",
            (int(limit),),
        )
        return cur.fetchall() or []
    except Exception:
        return []


@st.cache_data(ttl=60, show_spinner=False)
def get_cached_leaderboard(_conn, mon_str: str, sun_str: str) -> list:
    """Fetch weekly leaderboard totals with a 60-second cache."""
    cur = _conn.cursor()
    try:
        cur.execute(
            """SELECT u.username, COALESCE(NULLIF(u.team,''), 'Independent'),
                      COALESCE(SUM(r.distance_mi), 0) AS total_mi,
                      COUNT(r.id) AS run_count
               FROM users u
               LEFT JOIN runs r ON u.username = r.username
                    AND r.run_date BETWEEN ? AND ?
               GROUP BY u.username, u.team
               ORDER BY total_mi DESC""",
            (mon_str, sun_str),
        )
        return cur.fetchall() or []
    except Exception:
        return []


def clear_app_caches():
    """Call after logging a run or editing profile so Feed/Leaderboard update immediately."""
    try:
        get_cached_feed.clear()
        get_cached_leaderboard.clear()
    except Exception:
        pass
