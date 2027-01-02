"""
Running Rivals — Smart Matchmaking & Head-to-Head Rivalry Engine
Includes PR/mileage/streak-based rival matching, live tug-of-war bars,
projected finishes, weekly mini-battles, nudges, and 4-week history.
"""

import datetime as dt
import math
import streamlit as st
try:
    import rival_extras
except Exception:
    rival_extras = None
try:
    import rival_arcade
except Exception:
    rival_arcade = None

try:
    from pro_plan import get_max_rivals
except Exception:
    def get_max_rivals(conn, username: str) -> int:
        return 5


# =====================================================================
# 1. SCHEMA & SAFETY HELPERS
# =====================================================================

def ensure_rival_schema(conn):
    """Create rival_challenges and rival_nudges tables if missing."""
    cur = conn.cursor()
    for sql in (
        """
        CREATE TABLE IF NOT EXISTS rival_challenges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            challenger TEXT NOT NULL,
            opponent TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            created_at TEXT,
            UNIQUE(challenger, opponent)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_runs_user_date ON runs(username, run_date)",
        "CREATE INDEX IF NOT EXISTS idx_runs_date ON runs(run_date)",
        "CREATE INDEX IF NOT EXISTS idx_rival_challenger ON rival_challenges(challenger, status)",
        "CREATE INDEX IF NOT EXISTS idx_nudges_receiver ON rival_nudges(receiver)",
        """
        CREATE TABLE IF NOT EXISTS rival_nudges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender TEXT NOT NULL,
            receiver TEXT NOT NULL,
            message TEXT NOT NULL,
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
    """Execute SQL safely with tuple params for Turso/libsql compatibility."""
    try:
        cur.execute(sql, tuple(params))
        return cur.fetchall() or []
    except Exception:
        return []


def _parse_pr_seconds(pr_str):
    """Parse '4:52' or '16:30.5' or '1:02:10' into total seconds."""
    if not pr_str:
        return None
    s = str(pr_str).strip()
    if not s or s.lower() in ("none", "n/a", "-"):
        return None
    parts = s.split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        return float(s)
    except Exception:
        return None


def _fmt_sec(sec):
    if sec is None:
        return "—"
    sec = int(round(sec))
    m, s = divmod(sec, 60)
    return f"{m}:{s:02d}"


def _week_bounds(today=None, weeks_ago=0):
    """Return (monday_date, sunday_date) ISO strings."""
    d = today or dt.date.today()
    mon = d - dt.timedelta(days=d.weekday()) - dt.timedelta(weeks=weeks_ago)
    sun = mon + dt.timedelta(days=6)
    return mon.isoformat(), sun.isoformat()


def _calc_streak(date_strs):
    """Simple consecutive-day streak calculator allowing today to be unlogged."""
    if not date_strs:
        return 0
    days = {dt.date.fromisoformat(str(x)[:10]) for x in date_strs if x}
    today = dt.date.today()
    cur_d = today if today in days else today - dt.timedelta(days=1)
    streak = 0
    while cur_d in days:
        streak += 1
        cur_d -= dt.timedelta(days=1)
    return streak


# =====================================================================
# 2. RUNNER STATS LOADER
# =====================================================================

def _load_all_runner_profiles(conn):
    """Load user profiles + 7-day, 28-day, streak, and PR metrics."""
    cur = conn.cursor()
    today = dt.date.today()
    mon_str, sun_str = _week_bounds(today, 0)
    since_28 = (today - dt.timedelta(days=28)).isoformat()
    since_90 = (today - dt.timedelta(days=90)).isoformat()

    users_rows = _safe_exec(
        cur,
        """SELECT username,
                  COALESCE(display_name, username),
                  COALESCE(team, ''),
                  COALESCE(city, ''),
                  COALESCE(grad_year, ''),
                  COALESCE(pr_800, ''),
                  COALESCE(pr_1600, ''),
                  COALESCE(pr_3200, ''),
                  COALESCE(pr_5k, ''),
                  COALESCE(is_pro, 0)
           FROM users""",
    )

    profiles = {}
    for row in users_rows:
        u = str(row[0])
        profiles[u] = {
            "username": u,
            "display_name": str(row[1] or u),
            "team": str(row[2] or ""),
            "city": str(row[3] or ""),
            "grad_year": str(row[4] or ""),
            "pr_800": _parse_pr_seconds(row[5]),
            "pr_1600": _parse_pr_seconds(row[6]),
            "pr_3200": _parse_pr_seconds(row[7]),
            "pr_5k": _parse_pr_seconds(row[8]),
            "is_pro": bool(int(row[9] or 0)),
            "wk_miles": 0.0,
            "wk_runs": 0,
            "wk_days": set(),
            "wk_longest": 0.0,
            "mi_28d": 0.0,
            "dates_90d": [],
            "streak": 0,
            "avg_wk_miles": 0.0,
        }

    runs_rows = _safe_exec(
        cur,
        """SELECT username, distance_mi, run_date
           FROM runs
           WHERE run_date >= ?""",
        (since_90,),
    )
    for uname, dist, rdate in runs_rows:
        u = str(uname)
        if u not in profiles:
            continue
        p = profiles[u]
        d_mi = float(dist or 0.0)
        d_str = str(rdate or "")[:10]
        if not d_str:
            continue
        p["dates_90d"].append(d_str)
        if d_str >= since_28:
            p["mi_28d"] += d_mi
        if mon_str <= d_str <= sun_str:
            p["wk_miles"] += d_mi
            p["wk_runs"] += 1
            p["wk_days"].add(d_str)
            if d_mi > p["wk_longest"]:
                p["wk_longest"] = d_mi

    for p in profiles.values():
        p["streak"] = _calc_streak(p["dates_90d"])
        p["avg_wk_miles"] = round(p["mi_28d"] / 4.0, 1)
        p["wk_consistency"] = len(p["wk_days"])

    return profiles


def _load_4wk_history(conn, user_a: str, user_b: str):
    """Return list of dicts for the last 4 weeks comparing user_a vs user_b."""
    cur = conn.cursor()
    today = dt.date.today()
    history = []
    for w in range(4):
        mon_s, sun_s = _week_bounds(today, w)
        rows = _safe_exec(
            cur,
            """SELECT username, COALESCE(SUM(distance_mi), 0)
               FROM runs
               WHERE username IN (?, ?) AND run_date BETWEEN ? AND ?
               GROUP BY username""",
            (user_a, user_b, mon_s, sun_s),
        )
        totals = {str(r[0]): float(r[1] or 0) for r in rows}
        label = "This Week" if w == 0 else f"{w} wk{'s' if w > 1 else ''} ago"
        history.append({
            "Week": label,
            user_a: round(totals.get(user_a, 0.0), 1),
            user_b: round(totals.get(user_b, 0.0), 1),
            "Winner": "You" if totals.get(user_a, 0) > totals.get(user_b, 0)
            else ("Tie" if totals.get(user_a, 0) == totals.get(user_b, 0) else user_b),
        })
    return history


# =====================================================================
# 3. SMART MATCHMAKING ALGORITHM
# =====================================================================

def compute_match_score(me_p: dict, other_p: dict):
    """
    Score how closely matched two runners are (0-100).
    Returns (score_int, reasons_list).
    """
    score = 0
    reasons = []

    # 1. Average Weekly Mileage Closeness (up to 40 pts)
    my_avg = max(me_p["avg_wk_miles"], me_p["wk_miles"])
    ot_avg = max(other_p["avg_wk_miles"], other_p["wk_miles"])
    diff_mi = abs(my_avg - ot_avg)
    if my_avg == 0 and ot_avg == 0:
        score += 15
        reasons.append("🆕 Fresh start")
    elif diff_mi <= 2.0:
        score += 40
        reasons.append(f"⚡ Within {diff_mi:.1f} mi/wk")
    elif diff_mi <= 5.0:
        score += 32
        reasons.append(f"⚡ Within {diff_mi:.1f} mi/wk")
    elif diff_mi <= 10.0:
        score += 22
        reasons.append(f"📏 {diff_mi:.1f} mi/wk gap")
    elif diff_mi <= 20.0:
        score += 12
    else:
        score += 4

    # 2. PR Closeness (up to 30 pts) — checks 1600m, 3200m, 5k
    best_pr_pts = 0
    best_pr_reason = None
    for key, label, tight, mid in (
        ("pr_1600", "1600m", 10, 25),
        ("pr_3200", "3200m", 20, 50),
        ("pr_5k", "5K", 30, 75),
    ):
        a, b = me_p.get(key), other_p.get(key)
        if a and b:
            d = abs(a - b)
            if d <= tight and 30 > best_pr_pts:
                best_pr_pts = 30
                best_pr_reason = f"⏱️ {label} within {int(d)}s"
            elif d <= mid and 20 > best_pr_pts:
                best_pr_pts = 20
                best_pr_reason = f"⏱️ {label} within {int(d)}s"
            elif d <= mid * 2 and 10 > best_pr_pts:
                best_pr_pts = 10
                best_pr_reason = f"⏱️ Similar {label}"
    score += best_pr_pts
    if best_pr_reason:
        reasons.append(best_pr_reason)

    # 3. Streak Similarity (up to 15 pts)
    s_diff = abs(me_p["streak"] - other_p["streak"])
    if s_diff <= 2 and (me_p["streak"] > 0 or other_p["streak"] > 0):
        score += 15
        reasons.append(f"🔥 Similar streak ({other_p['streak']}d)")
    elif s_diff <= 5:
        score += 10
    elif other_p["streak"] >= 3:
        score += 5

    # 4. Same Team / City / Grad Year bonuses (up to 15 pts)
    if me_p["team"] and me_p["team"].lower() == other_p["team"].lower():
        score += 8
        reasons.append("👥 Teammate")
    if me_p["city"] and me_p["city"].lower() == other_p["city"].lower():
        score += 4
        reasons.append("📍 Same city")
    if me_p["grad_year"] and me_p["grad_year"] == other_p["grad_year"]:
        score += 3
        reasons.append(f"🎓 Class of {other_p['grad_year']}")

    return min(100, int(score)), reasons


# =====================================================================
# 4. ACTIVE RIVALS CRUD & NUDGES
# =====================================================================

def _get_active_rivals(conn, my_user: str):
    cur = conn.cursor()
    rows = _safe_exec(
        cur,
        """SELECT opponent FROM rival_challenges
           WHERE challenger = ? AND status = 'active'""",
        (my_user,),
    )
    return [str(r[0]) for r in rows]


def _add_rival(conn, my_user: str, opponent: str):
    cur = conn.cursor()
    try:
        cur.execute(
            """INSERT OR REPLACE INTO rival_challenges (challenger, opponent, status, created_at)
               VALUES (?, ?, 'active', ?)""",
            (my_user, opponent, dt.datetime.utcnow().isoformat()),
        )
        conn.commit()
        _load_all_runner_profiles_cached.clear()
    except Exception:
        pass


def _remove_rival(conn, my_user: str, opponent: str):
    cur = conn.cursor()
    try:
        cur.execute(
            "DELETE FROM rival_challenges WHERE challenger = ? AND opponent = ?",
            (my_user, opponent),
        )
        conn.commit()
        _load_all_runner_profiles_cached.clear()
    except Exception:
        pass


def _send_nudge(conn, sender: str, receiver: str, message: str):
    cur = conn.cursor()
    try:
        cur.execute(
            """INSERT INTO rival_nudges (sender, receiver, message, created_at)
               VALUES (?, ?, ?, ?)""",
            (sender, receiver, message, dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
    except Exception:
        pass


def _get_recent_nudges(conn, my_user: str, limit: int = 5):
    cur = conn.cursor()
    return _safe_exec(
        cur,
        """SELECT sender, message, created_at FROM rival_nudges
           WHERE receiver = ?
           ORDER BY id DESC LIMIT ?""",
        (my_user, limit),
    )


# =====================================================================
# 5. MAIN UI RENDERER
# =====================================================================

@st.cache_data(ttl=60, show_spinner=False)
def _load_all_runner_profiles_cached(_conn):
    return _load_all_runner_profiles(_conn)


def render_rivals_tab(conn, my_user: str):
    """Render the upgraded Smart Matchmaking & Head-to-Head Rivals tab."""
    ensure_rival_schema(conn)
    if not my_user:
        st.info("Sign in to find closely matched rivals.")
        return

    profiles = _load_all_runner_profiles_cached(conn)
    if my_user not in profiles:
        st.warning("Runner profile not found yet. Log a run or update your profile!")
        return

    me_p = profiles[my_user]
    max_rivals = get_max_rivals(conn, my_user)
    active_list = [u for u in _get_active_rivals(conn, my_user) if u in profiles]

    # --- Top Summary Metrics ---
    winning = sum(1 for u in active_list if me_p["wk_miles"] > profiles[u]["wk_miles"])
    trailing = sum(1 for u in active_list if me_p["wk_miles"] < profiles[u]["wk_miles"])
    combined_mi = me_p["wk_miles"] + sum(profiles[u]["wk_miles"] for u in active_list)

    st.markdown(f"### ⚔️ Active Rivals ({len(active_list)}/{max_rivals})")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Active Rivals", f"{len(active_list)} / {max_rivals}")
    m2.metric("Winning This Week", f"{winning} 🔥")
    m3.metric("Trailing", f"{trailing} ⚡")
    m4.metric("Rival Pool Miles", f"{combined_mi:.1f} mi")

    # --- Incoming Nudges Inbox ---
    nudges = _get_recent_nudges(conn, my_user, limit=3)
    if nudges:
        with st.expander(f"📣 Recent Rival Nudges ({len(nudges)})", expanded=False):
            for snd, msg, ts in nudges:
                st.write(f"**{snd}**: _{msg}_ · `{ts}`")

    st.divider()

    # --- Rivalry Rank, XP & Weekly Nemesis Banner ---
    if rival_extras:
        rival_extras.render_rival_xp_banner(active_list, me_p, profiles)

    # --- Season Banner & Weekly Awards ---
    if rival_arcade:
        rival_arcade.render_season_and_awards(profiles, active_list, me_p)
        rival_arcade.render_side_challenges_panel(conn, my_user, active_list, profiles)

    # --- Active Rival Head-to-Head Cards ---
    if active_list:
        sort_opt = st.radio(
            "Sort Active Rivals:",
            ["Closest Race", "Biggest Lead", "Alphabetical"],
            horizontal=True,
            key="rival_sort_mode",
        )
        if sort_opt == "Closest Race":
            active_list.sort(key=lambda u: abs(me_p["wk_miles"] - profiles[u]["wk_miles"]))
        elif sort_opt == "Biggest Lead":
            active_list.sort(key=lambda u: -(me_p["wk_miles"] - profiles[u]["wk_miles"]))
        else:
            active_list.sort(key=lambda u: profiles[u]["display_name"].lower())

        days_elapsed = max(1, dt.date.today().weekday() + 1)
        days_left = max(0, 7 - days_elapsed)

        for opp_u in active_list:
            op = profiles[opp_u]
            diff = me_p["wk_miles"] - op["wk_miles"]
            total_pair = me_p["wk_miles"] + op["wk_miles"]
            ratio = 0.5 if total_pair == 0 else min(1.0, max(0.0, me_p["wk_miles"] / total_pair))
            match_pct, reasons = compute_match_score(me_p, op)

            # Projected Sunday finish based on current pace
            my_proj = (me_p["wk_miles"] / days_elapsed) * 7.0
            op_proj = (op["wk_miles"] / days_elapsed) * 7.0

            pro_tag = " ⚡ PRO" if op["is_pro"] else ""
            if diff > 0.05:
                status = f"🔥 **Leading by +{diff:.1f} mi**"
            elif diff < -0.05:
                status = f"⚡ **Behind by {abs(diff):.1f} mi**"
            else:
                status = "🤝 **Dead Heat**"

            with st.container(border=True):
                h1, h2 = st.columns([3, 1])
                with h1:
                    st.markdown(
                        f"#### {op['display_name']}{pro_tag} · `{match_pct}% Match`  \n"
                        f"{status} · Team: `{op['team'] or 'Independent'}`"
                    )
                with h2:
                    if st.button("Remove", key=f"rm_rival_{opp_u}"):
                        _remove_rival(conn, my_user, opp_u)
                        st.rerun()

                # Tug-of-war bar
                st.progress(
                    ratio,
                    text=f"You: {me_p['wk_miles']:.1f} mi  |  {op['display_name']}: {op['wk_miles']:.1f} mi",
                )

                # Mini-Battles Row
                b1, b2, b3, b4 = st.columns(4)
                b1.metric("Proj. Sunday Finish", f"{my_proj:.1f} vs {op_proj:.1f} mi")
                b2.metric("Streak War", f"{me_p['streak']}d vs {op['streak']}d")
                b3.metric("Days Run This Wk", f"{me_p['wk_consistency']} vs {op['wk_consistency']}")
                b4.metric("Longest Run", f"{me_p['wk_longest']:.1f} vs {op['wk_longest']:.1f} mi")

                if reasons:
                    st.caption("Match factors: " + " • ".join(reasons))

                # Action buttons: Nudge + 4-week history
                a1, a2, a3 = st.columns([2, 2, 2])
                with a1:
                    if st.button("👋 Send Catch-Up Nudge", key=f"nudge1_{opp_u}"):
                        _send_nudge(conn, my_user, opp_u, f"Coming for you this week! ({me_p['wk_miles']:.1f} mi logged)")
                        st.toast(f"Sent nudge to {op['display_name']}!")
                with a2:
                    if diff < 0:
                        need = abs(diff) + 0.1
                        st.caption(f"🎯 Run **{need:.1f} mi** to take the lead today ({days_left}d left in week)")
                    else:
                        st.caption(f"🛡️ Hold pace — {days_left}d left this week")

                if rival_extras:
                    rival_extras.render_rival_deep_panel(conn, my_user, opp_u, me_p, op, _send_nudge)

                with st.expander(f"📊 4-Week History vs {op['display_name']}", expanded=False):
                    hist = _load_4wk_history(conn, my_user, opp_u)
                    st.dataframe(hist, use_container_width=True, hide_index=True)
    else:
        st.info("You don't have any active rivals yet. Pick one of your **Closest Matches** below!")

    st.divider()

    # --- Smart Matchmaker Recommendations ---
    st.markdown("### 🎯 Best Rival Matches For You")
    st.caption("Ranked automatically by weekly mileage closeness, PR times, active streak, and team/class.")

    if len(active_list) >= max_rivals:
        st.warning(
            f"You have reached the maximum of **{max_rivals} active challenges**. "
            "Remove a rival above (or unlock Pro for 10) to add a new one."
        )
        return

    f1, f2 = st.columns(2)
    with f1:
        only_same_team = st.checkbox("Same team only", value=False, key="match_same_team")
    with f2:
        search_q = st.text_input("Search by name or team", placeholder="Optional filter...", key="match_search").strip().lower()

    candidates = []
    for u, op in profiles.items():
        if u == my_user or u in active_list:
            continue
        if only_same_team and (not me_p["team"] or me_p["team"].lower() != op["team"].lower()):
            continue
        if search_q and search_q not in op["display_name"].lower() and search_q not in op["team"].lower():
            continue
        score, reasons = compute_match_score(me_p, op)
        candidates.append((score, op, reasons))

    candidates.sort(key=lambda x: (-x[0], abs(me_p["wk_miles"] - x[1]["wk_miles"])))

    if not candidates:
        st.info("No matching runners found with those filters.")
        return

    for score, op, reasons in candidates[:12]:
        pro_tag = " ⚡ PRO" if op["is_pro"] else ""
        with st.container(border=True):
            c1, c2 = st.columns([4, 1])
            with c1:
                st.markdown(
                    f"**{op['display_name']}{pro_tag}** · `{score}% Match`  \n"
                    f"Team: `{op['team'] or 'Independent'}` • Avg: `{op['avg_wk_miles']:.1f} mi/wk` • "
                    f"Streak: `{op['streak']}d` • 1600m: `{_fmt_sec(op['pr_1600'])}`"
                )
                if reasons:
                    st.caption(" • ".join(reasons))
            with c2:
                if st.button("Challenge ⚔️", key=f"add_rival_{op['username']}", type="primary"):
                    _add_rival(conn, my_user, op["username"])
                    st.rerun()


# =====================================================================
# 6. COMPATIBILITY WRAPPERS FOR app.py
# =====================================================================

def compute_mileage_handicap(*args, **kwargs) -> dict:
    """
    Backwards-compatible mileage handicap helper.
    Supports both:
      - 2 args: (my_avg_mi, rival_avg_mi) -> returns float ratio
      - 6 args: (me_user, my_base, opp_user, opp_base, my_wk, opp_wk) -> returns handicap dict
    """
    if len(args) == 2:
        try:
            a = max(0.1, float(args[0] or 0.0))
            b = max(0.1, float(args[1] or 0.0))
            return round(a / b, 2)
        except Exception:
            return 1.0

    if len(args) >= 6:
        me_user, my_base, opp_user, opp_base, my_wk, opp_wk = args[:6]
        try:
            a_base = max(0.1, float(my_base or 0.0))
            b_base = max(0.1, float(opp_base or 0.0))
            a_wk = float(my_wk or 0.0)
            b_wk = float(opp_wk or 0.0)
            ratio = round(a_base / b_base, 2)
            a_pct = round((a_wk / a_base) * 100.0, 1)
            b_pct = round((b_wk / b_base) * 100.0, 1)
            return {
                "ratio": ratio,
                "me": me_user,
                "opp": opp_user,
                "my_base": a_base,
                "opp_base": b_base,
                "my_wk": a_wk,
                "opp_wk": b_wk,
                "my_pct": a_pct,
                "opp_pct": b_pct,
                "my_score": a_pct,
                "rival_score": b_pct,
                "diff_pct": round(a_pct - b_pct, 1),
            }
        except Exception:
            pass

    return {"ratio": 1.0, "my_pct": 0.0, "opp_pct": 0.0, "my_score": 0.0, "rival_score": 0.0, "diff_pct": 0.0}


def render_prelogin_rival_picker():
    """Optional pre-login teaser hook expected by app.py line 319."""
    return None


def save_pending_rival_if_any(conn, me):
    """Handle any pending rival username saved in session_state."""
    try:
        pending = st.session_state.pop("pending_rival", None)
        my_user = me["username"] if isinstance(me, dict) else str(me or "")
        if pending and my_user and str(pending) != my_user:
            ensure_rival_schema(conn)
            _add_rival(conn, my_user, str(pending))
    except Exception:
        pass


def render_rival_challenges(conn, me):
    """Entry point called by app.py line 860 (accepts me dict or username str)."""
    my_user = me["username"] if isinstance(me, dict) else str(me or "")
    render_rivals_tab(conn, my_user)
