"""
Running Rivals — Part 3: Seasons, Side Challenges, Weekly Awards & Timeline
Adds virtual XP-based side challenges (no real money), weekly award titles,
automated rivalry milestones, and a head-to-head activity feed.
"""

import datetime as dt
import streamlit as st


# =====================================================================
# 1. SCHEMA
# =====================================================================

def ensure_arcade_schema(conn):
    cur = conn.cursor()
    for sql in (
        """
        CREATE TABLE IF NOT EXISTS rival_side_challenges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            creator TEXT NOT NULL,
            opponent TEXT NOT NULL,
            challenge_type TEXT NOT NULL,
            target_value REAL NOT NULL,
            week_start TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            winner TEXT,
            created_at TEXT
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS rival_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_a TEXT NOT NULL,
            user_b TEXT NOT NULL,
            event_text TEXT NOT NULL,
            created_at TEXT
        )
        """,
    ):
        try:
            cur.execute(sql)
            conn.commit()
        except Exception:
            pass


def _safe_exec(cur, sql: str, params=()):
    try:
        cur.execute(sql, tuple(params))
        return cur.fetchall() or []
    except Exception:
        return []


def _this_monday_iso() -> str:
    today = dt.date.today()
    return (today - dt.timedelta(days=today.weekday())).isoformat()


# =====================================================================
# 2. SEASON & WEEKLY AWARDS ENGINE
# =====================================================================

def get_current_season_info():
    """Return (season_name, days_left_in_quarter)."""
    today = dt.date.today()
    q = (today.month - 1) // 3 + 1
    names = {1: "Winter Base Season", 2: "Spring Track Season", 3: "Summer Miles Season", 4: "Fall XC Season"}
    next_q_month = q * 3 + 1
    if next_q_month > 12:
        end_d = dt.date(today.year + 1, 1, 1)
    else:
        end_d = dt.date(today.year, next_q_month, 1)
    days_left = max(0, (end_d - today).days)
    return f"Q{q} {today.year} — {names[q]}", days_left


def compute_weekly_awards(profiles: dict, active_list: list, me_p: dict) -> list:
    """Compute fun awards across you + your active rivals."""
    pool = [me_p] + [profiles[u] for u in active_list if u in profiles]
    if len(pool) < 2:
        return []

    awards = []
    top_mi = max(pool, key=lambda p: p["wk_miles"])
    if top_mi["wk_miles"] > 0:
        awards.append(("👑 Mileage Leader", top_mi["display_name"], f"{top_mi['wk_miles']:.1f} mi"))

    top_str = max(pool, key=lambda p: p["streak"])
    if top_str["streak"] > 0:
        awards.append(("🔥 Iron Streak", top_str["display_name"], f"{top_str['streak']} days"))

    top_lng = max(pool, key=lambda p: p["wk_longest"])
    if top_lng["wk_longest"] > 0:
        awards.append(("🏔️ Long Run Boss", top_lng["display_name"], f"{top_lng['wk_longest']:.1f} mi"))

    top_con = max(pool, key=lambda p: p["wk_consistency"])
    if top_con["wk_consistency"] > 0:
        awards.append(("📅 Most Consistent", top_con["display_name"], f"{top_con['wk_consistency']} days/wk"))

    return awards


# =====================================================================
# 3. SIDE CHALLENGES (BRAGGING RIGHTS ONLY)
# =====================================================================

CHALLENGE_TYPES = {
    "First to X Miles This Week": "miles",
    "Longest Single Run This Week": "longest",
    "Most Days Run This Week": "days",
}


def _create_side_challenge(conn, creator: str, opponent: str, ctype: str, target: float):
    cur = conn.cursor()
    mon = _this_monday_iso()
    try:
        cur.execute(
            """INSERT INTO rival_side_challenges
               (creator, opponent, challenge_type, target_value, week_start, status, created_at)
               VALUES (?, ?, ?, ?, ?, 'active', ?)""",
            (creator, opponent, ctype, float(target), mon, dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M")),
        )
        cur.execute(
            "INSERT INTO rival_events (user_a, user_b, event_text, created_at) VALUES (?, ?, ?, ?)",
            (creator, opponent, f"{creator} issued a side challenge: {ctype} ({target})", dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
    except Exception:
        pass


def _get_side_challenges(conn, my_user: str):
    cur = conn.cursor()
    mon = _this_monday_iso()
    return _safe_exec(
        cur,
        """SELECT id, creator, opponent, challenge_type, target_value, status
           FROM rival_side_challenges
           WHERE week_start = ? AND (creator = ? OR opponent = ?)
           ORDER BY id DESC LIMIT 10""",
        (mon, my_user, my_user),
    )


def _get_recent_events(conn, my_user: str, limit: int = 8):
    cur = conn.cursor()
    return _safe_exec(
        cur,
        """SELECT event_text, created_at FROM rival_events
           WHERE user_a = ? OR user_b = ?
           ORDER BY id DESC LIMIT ?""",
        (my_user, my_user, limit),
    )


# =====================================================================
# 4. UI RENDERERS
# =====================================================================

def render_season_and_awards(profiles: dict, active_list: list, me_p: dict):
    season_name, days_left = get_current_season_info()
    st.markdown(f"**🗓️ {season_name}** · `{days_left} days left`")

    awards = compute_weekly_awards(profiles, active_list, me_p)
    if awards:
        cols = st.columns(len(awards))
        for col, (title, winner, stat) in zip(cols, awards):
            col.metric(title, winner, stat)


def render_side_challenges_panel(conn, my_user: str, active_list: list, profiles: dict):
    ensure_arcade_schema(conn)
    with st.expander("🎲 Weekly Side Challenges (Bragging Rights)", expanded=False):
        if active_list:
            c1, c2, c3 = st.columns([2, 2, 1])
            with c1:
                opp = st.selectbox(
                    "Opponent",
                    active_list,
                    format_func=lambda u: profiles[u]["display_name"],
                    key="sc_opp",
                )
            with c2:
                ctype_label = st.selectbox("Challenge", list(CHALLENGE_TYPES.keys()), key="sc_type")
            with c3:
                target = st.number_input("Target", min_value=1.0, max_value=150.0, value=15.0, step=1.0, key="sc_target")

            if st.button("Issue Challenge ⚔️", key="sc_btn"):
                _create_side_challenge(conn, my_user, opp, CHALLENGE_TYPES[ctype_label], target)
                st.toast("Side challenge created!")
                st.rerun()

        rows = _get_side_challenges(conn, my_user)
        if rows:
            st.markdown("**This Week's Active Side Challenges**")
            for _id, creator, opponent, ctype, target, status in rows:
                other_u = opponent if creator == my_user else creator
                other_name = profiles.get(other_u, {}).get("display_name", other_u)
                st.write(f"• **{creator}** vs **{other_name}** — `{ctype}` target **`{target:g}`**")
        else:
            st.caption("No side challenges issued yet this week.")

        events = _get_recent_events(conn, my_user, limit=5)
        if events:
            st.markdown("**Recent Rivalry Activity**")
            for text, ts in events:
                st.caption(f"{ts} — {text}")
