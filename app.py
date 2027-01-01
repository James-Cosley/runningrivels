import base64
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st

import db
# [cleaned] import strava_an_pack
# [cleaned] import anet_100_pack
# [cleaned] import strava_anet_pro
# [cleaned] import strava_anet_50
# [cleaned] import account_manager
import rival_challenges
from rival_challenges import compute_mileage_handicap
import extras
import matcher
import watch_sync

st.set_page_config(page_title="Running Rivals", page_icon="🏃", layout="wide")

# --- Clean & Larger Running Rivals Styling ---
st.markdown("""
<style>
  .stMainBlockContainer {
    max-width: 1180px;
    padding-top: 2.2rem;
    padding-bottom: 3.5rem;
    padding-left: 2rem;
    padding-right: 2rem;
  }
  /* Bigger, easier-to-tap top tabs */
  button[data-baseweb="tab"] {
    font-size: 1.08rem !important;
    font-weight: 600 !important;
    padding: 0.65rem 1.2rem !important;
  }
  /* Cleaner, roomier bordered cards */
  div[data-testid="stVerticalBlockBorderWrapper"] {
    border-radius: 14px !important;
    padding: 1.1rem 1.25rem !important;
    box-shadow: 0 2px 10px rgba(0, 0, 0, 0.04);
  }
  /* Slightly taller, cleaner buttons */
  .stButton > button {
    border-radius: 10px !important;
    padding: 0.5rem 1.1rem !important;
    font-weight: 600 !important;
  }
</style>
""", unsafe_allow_html=True)

# [cleaned] strava_an_pack.inject_strava_an_polish()


st.markdown("""
<style>
  /* Clean white Activity Feed + Official Stats base */
  html, body, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
    background-color: #FFFFFF !important;
    color: #111827 !important;
  }
  [data-testid="stSidebar"] {
    background-color: #F7F7FA !important;
    border-right: 1px solid #E5E7EB !important;
  }
  .block-container {
    max-width: 1080px;
    padding-top: 1.5rem;
    padding-bottom: 3rem;
  }

  /* Activity Feed-style tabs */
  button[data-baseweb="tab"] {
    font-weight: 700 !important;
    font-size: 0.95rem !important;
    color: #4B5563 !important;
    padding: 0.6rem 1rem !important;
  }
  button[data-baseweb="tab"][aria-selected="true"] {
    color: #FC4C02 !important;
    border-bottom: 3px solid #FC4C02 !important;
  }

  /* Crisp white activity & rival cards */
  .rr-card, [data-testid="stVerticalBlockBorderWrapper"] {
    background: #FFFFFF !important;
    border: 1px solid #E5E7EB !important;
    border-radius: 12px !important;
    box-shadow: 0 1px 3px rgba(17, 24, 39, 0.05) !important;
  }

  /* Official Stats-style PR & stat chips */
  .rr-chip {
    display: inline-block;
    background: #F3F4F6;
    color: #111827;
    border: 1px solid #E5E7EB;
    border-radius: 999px;
    padding: 4px 12px;
    font-size: 0.82rem;
    font-weight: 600;
    margin-right: 6px;
  }

  /* Activity Feed orange primary buttons */
  .stButton > button[kind="primary"] {
    background-color: #FC4C02 !important;
    color: #FFFFFF !important;
    border: none !important;
    border-radius: 8px !important;
    font-weight: 700 !important;
  }
  .stButton > button[kind="primary"]:hover {
    background-color: #E34402 !important;
  }

  /* Metric styling */
  [data-testid="stMetric"] {
    background: #F9FAFB;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
    padding: 10px 14px;
  }
  [data-testid="stMetricValue"] {
    color: #111827 !important;
    font-weight: 800 !important;
  }
  [data-testid="stMetricLabel"] {
    color: #6B7280 !important;
    font-weight: 600 !important;
  }

  /* Clean Official Stats data tables */
  [data-testid="stDataFrame"] {
    border: 1px solid #E5E7EB;
    border-radius: 10px;
    overflow: hidden;
  }
</style>
""", unsafe_allow_html=True)


st.markdown("""
<style>
  .rr-card {
    background: #ffffff;
    border: 1px solid #e5e7eb;
    border-radius: 14px;
    padding: 16px 18px;
    margin-bottom: 10px;
    color: #111827;
  }
  .rr-muted { color: #6b7280; font-size: 0.88rem; }
  .rr-badge {
    display: inline-block;
    background: #fc4c02;
    color: #ffffff;
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 0.78rem;
    font-weight: 600;
  }
  .rr-crown {
    display: inline-block;
    background: #f59e0b;
    color: #111827;
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 0.78rem;
    font-weight: 700;
  }
  .rr-chip {
    display: inline-block;
    background: #f3f4f6;
    color: #111827;
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 0.78rem;
    font-weight: 600;
    margin-right: 4px;
  }
</style>
""", unsafe_allow_html=True)

conn, is_turso = db.init_db()
cur = conn.cursor()

@st.cache_data(ttl=60, show_spinner=False)
def _cached_handicap_stats(_cur_dummy=None):
    return cur.execute(
        """
        SELECT u.username,
               COALESCE(u.display_name, u.username) AS dn,
               COALESCE(SUM(CASE WHEN r.run_date >= date('now', '-28 days') THEN r.distance_mi ELSE 0 END), 0) / 4.0 AS base_mi,
               COALESCE(SUM(CASE WHEN r.run_date >= date('now', '-7 days') THEN r.distance_mi ELSE 0 END), 0) AS wk_mi
        FROM users u
        LEFT JOIN runs r ON u.username = r.username
        GROUP BY u.username, u.display_name
        """
    ).fetchall()

# Safe migrations for new columns & tables
for sql in [
    "ALTER TABLE runs ADD COLUMN photo_b64 TEXT DEFAULT ''",
    "ALTER TABLE runs ADD COLUMN group_tags TEXT DEFAULT ''",
    "ALTER TABLE shoes ADD COLUMN price REAL DEFAULT 0.0",
    "ALTER TABLE users ADD COLUMN sync_token TEXT DEFAULT ''",
    """CREATE TABLE IF NOT EXISTS run_comments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id INTEGER NOT NULL,
        username TEXT NOT NULL,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
]:
    try:
        cur.execute(sql)
        db.safe_sync(conn, is_turso)
    except Exception:
        pass


def get_user(username: str):
    cur.execute(
        """SELECT username, display_name, team, city, gender, grad_year, bio, active_rival, weekly_goal_mi,
                  pr_100, pr_200, pr_400, pr_800, pr_1200, pr_1600, pr_3200, pr_3mi, pr_5k, pr_half, pr_marathon
           FROM users WHERE username = ?""",
        (username,),
    )
    row = cur.fetchone()
    if not row:
        return None
    keys = [
        "username", "display_name", "team", "city", "gender", "grad_year", "bio", "active_rival", "weekly_goal_mi",
        "pr_100", "pr_200", "pr_400", "pr_800", "pr_1200", "pr_1600", "pr_3200", "pr_3mi", "pr_5k", "pr_half", "pr_marathon",
    ]
    return dict(zip(keys, row))


def get_weekly_crown():
    mon_str, sun_str = db.current_week_bounds()
    cur.execute(
        """SELECT username, COALESCE(SUM(distance_mi), 0) AS total
           FROM runs WHERE run_date BETWEEN ? AND ?
           GROUP BY username ORDER BY total DESC LIMIT 1""",
        (mon_str, sun_str),
    )
    row = cur.fetchone()
    return (row[0], round(float(row[1]), 1)) if row else (None, 0.0)


def render_heatmap(username: str):
    today = datetime.utcnow().date()
    start = today - timedelta(days=83)
    cur.execute(
        "SELECT run_date, SUM(distance_mi) FROM runs WHERE username=? AND run_date >= ? GROUP BY run_date",
        (username, start.isoformat()),
    )
    day_map = {r[0]: float(r[1] or 0) for r in cur.fetchall()}

    def cell_color(mi: float) -> str:
        if mi <= 0:
            return "#ebedf0"
        if mi < 3:
            return "#fed7aa"
        if mi < 6:
            return "#fb923c"
        if mi < 10:
            return "#f97316"
        return "#c2410c"

    cells = []
    for i in range(84):
        d = start + timedelta(days=i)
        mi = day_map.get(d.isoformat(), 0.0)
        cells.append(
            f"<div title='{d.isoformat()}: {mi:.1f} mi' "
            f"style='width:14px;height:14px;border-radius:3px;background:{cell_color(mi)};'></div>"
        )
    html = (
        "<div style='display:grid;grid-template-columns:repeat(12,14px);gap:4px;margin:6px 0 4px 0;'>"
        + "".join(cells)
        + "</div><div class='rr-muted'>12-week consistency heatmap (hover any square for mileage)</div>"
    )
    st.markdown(html, unsafe_allow_html=True)


def auth_screen():
    crew_prefill = ""
    try:
        crew_prefill = str(st.query_params.get("crew", "")).strip()
    except Exception:
        pass

    st.markdown("""
    <style>
      .rr-auth-wrap {
        max-width: 440px;
        margin: 2rem auto 1rem auto;
        background: #ffffff;
        border: 1px solid #e5e7eb;
        border-radius: 16px;
        padding: 28px 30px;
        box-shadow: 0 4px 18px rgba(0,0,0,0.06);
        color: #111827;
      }
      .rr-auth-footer {
        max-width: 440px;
        margin: 1.5rem auto 0 auto;
        text-align: center;
        color: #6b7280;
        font-size: 0.82rem;
      }
    </style>
    """, unsafe_allow_html=True)

    _, center, _ = st.columns([1, 2, 1])
    with center:
        st.markdown("## 🏃 Running Rivals")
        rival_challenges.render_prelogin_rival_picker()
        st.divider()
        st.caption("Sign In • Activity Feed • Official PRs • Rival Battles")
        if crew_prefill:
            st.success(f"You were invited to join **{crew_prefill}**! Create your account below.")

        t_login, t_signup = st.tabs(["Sign In", "Create One"])

        with t_login:
            u = st.text_input("Email Address or Username*", key="login_user").strip()
            show_pw = st.checkbox("Show Password", value=False, key="login_show_pw")
            p_val = st.text_input(
                "Password*",
                type="default" if show_pw else "password",
                key="login_pw",
            )
            c_rem, c_fgt = st.columns([1, 1])
            remember = c_rem.checkbox("Remember Me", value=True, key="login_rem")
            if c_fgt.button("Forgot Password?", key="login_fgt"):
                st.info("Ask your team admin or use your recovery email to reset your password.")

            if st.button("Sign In", type="primary", use_container_width=True, key="login_submit"):
                cur.execute("SELECT password_hash FROM users WHERE username = ?", (u,))
                row = cur.fetchone()
                if row and db.verify_password(p_val, row[0]):
                    st.session_state["user"] = u
                    st.session_state["remember_me"] = remember
                    st.rerun()
                else:
                    st.error("Invalid email/username or password.")

        with t_signup:
            with st.form("signup_form"):
                u = st.text_input("Email Address or Username*").strip()
                dname = st.text_input("Display Name").strip()
                team = st.text_input("School / Team", value=crew_prefill).strip()
                city = st.text_input("City, State", value="San Diego, CA").strip()
                gender = st.selectbox("Division", ["M", "F"])
                p_new = st.text_input("Password*", type="password")
                if st.form_submit_button("Create Account", type="primary", use_container_width=True):
                    if not u or len(p_new) < 4:
                        st.error("Enter a username/email and a password (4+ chars).")
                    else:
                        cur.execute("SELECT username FROM users WHERE username = ?", (u,))
                        if cur.fetchone():
                            st.error("Account already exists.")
                        else:
                            cur.execute(
                                "INSERT INTO users (username, password_hash, display_name, team, city, gender, created_at) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (u, db.hash_password(p_new), dname or u, team, city, gender, datetime.utcnow().strftime("%Y-%m-%d")),
                            )
                            db.safe_sync(conn, is_turso)
                            st.session_state["user"] = u
                            st.rerun()

        st.markdown(
            """
            <div class="rr-auth-footer">
              Copyright © 2026 Running Rivals<br>
              Terms of Use &nbsp;•&nbsp; Privacy Policy &nbsp;•&nbsp; Security
            </div>
            """,
            unsafe_allow_html=True,
        )


# ==================== APPLE WATCH WEBHOOK (?sync_token=...) ====================
try:
    _qp = st.query_params
    _tok = str(_qp.get("sync_token", "")).strip()
    if _tok:
        cur.execute("SELECT username FROM users WHERE sync_token = ? LIMIT 1", (_tok,))
        _u_row = cur.fetchone()
        if _u_row:
            _w_user = _u_row[0]
            _w_title = str(_qp.get("title", "Apple Watch Run")).strip() or "Apple Watch Run"
            _w_dist = round(float(_qp.get("dist", 0) or 0), 2)
            _w_min = round(max(1.0, float(_qp.get("min", 30) or 30)), 1)
            _w_date = str(_qp.get("date", datetime.utcnow().date().isoformat()))[:10]
            if _w_dist > 0:
                cur.execute(
                    "SELECT 1 FROM runs WHERE username=? AND run_date=? AND ABS(distance_mi - ?) < 0.05 LIMIT 1",
                    (_w_user, _w_date, _w_dist),
                )
                if cur.fetchone():
                    st.info(f"? Already logged: **{_w_title}** ({_w_dist:.2f} mi on {_w_date}).")
                else:
                    cur.execute(
                        "INSERT INTO runs (username, title, distance_mi, duration_min, run_type, notes, run_date, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (_w_user, _w_title, _w_dist, _w_min, "Easy", "Synced via Apple Watch Shortcut", _w_date, datetime.utcnow().isoformat()),
                    )
                    db.safe_sync(conn, is_turso)
                    st.success(f"⌚ Apple Watch run logged for **{_w_user}**: **{_w_title}** ({_w_dist:.2f} mi • {_w_min:.1f} min)!")
        else:
            st.warning("? Invalid Apple Watch sync_token.")
except Exception as _we:
    st.warning(f"Watch sync notice: {_we}")

if "user" not in st.session_state:
    auth_screen()
    st.stop()

me = get_user(st.session_state["user"])
if not me:
    st.session_state.pop("user", None)
    st.rerun()

crown_user, crown_mi = get_weekly_crown()
mon_str, sun_str = db.current_week_bounds()

h_left, h_right = st.columns([4, 1])
with h_left:
    crown_html = f" &nbsp;<span class='rr-crown'>👑 {crown_user} ({crown_mi} mi)</span>" if crown_user else ""
    st.markdown(
        f"### 🏃 Running Rivals &nbsp;<span class='rr-badge'>{me['team'] or 'Free Agent'}</span>{crown_html}",
        unsafe_allow_html=True,
    )
with h_right:
    if st.button("Log Out"):
        st.session_state.pop("user", None)
        st.rerun()

cur.execute(
    "SELECT from_user, message, created_at FROM nudges WHERE to_user = ? ORDER BY id DESC LIMIT 2",
    (me["username"],),
)
for n_from, n_msg, n_dt in cur.fetchall():
    st.info(f"📣 **{n_from}** nudged you ({n_dt}): {n_msg}")

tab_feed, tab_rivals, tab_rank, tab_team, tab_pro, tab_profile = st.tabs([
    "📰 Feed", "⚔️ Rivals", "🏆 Rankings & Meets", "👥 Team Hub", "⚡ Pro", "👤 Profile"
])

# ==================== TAB 1: FEED ====================
with tab_feed:
    # --- rr_dashboard_upgrades_v1 ---
    import datetime as _udt
    import urllib.parse as _uup

    # 1. Ensure next_race table exists (safe for SQLite & Turso)
    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS user_next_race (
                username TEXT PRIMARY KEY,
                race_name TEXT,
                race_date TEXT
            )
        """)
    except Exception:
        pass

    # 2. Load 7-day mileage, days left in week, and consecutive streak
    _today = _udt.date.today()
    _week_start = _today - _udt.timedelta(days=_today.weekday())
    _days_left = 6 - _today.weekday()
    _wk_mi_live = 0.0
    _streak_wks = 0
    _off_used_by_week = {}
    try:
        cur.execute(
            "SELECT COALESCE(SUM(distance), 0) FROM runs WHERE username = ? AND run_date >= ?",
            (me["username"], _week_start.isoformat()),
        )
        _r = cur.fetchone()
        _wk_mi_live = float(_r[0] or 0.0) if _r else 0.0

        # Daily streak with 1 allowed off day per calendar week (Mon-Sun)
        _since_streak = (_today - _udt.timedelta(days=365)).isoformat()
        cur.execute(
            "SELECT DISTINCT run_date FROM runs WHERE username = ? AND run_date >= ?",
            (me["username"], _since_streak),
        )
        _run_dates = {str(row[0])[:10] for row in cur.fetchall() if row and row[0]}

        _off_used_by_week = {}
        _streak_days = 0
        for _d_back in range(0, 365):
            _d = _today - _udt.timedelta(days=_d_back)
            _d_str = _d.isoformat()
            _wk_key = _d.isocalendar()[:2]  # (year, iso_week)
            if _d_str in _run_dates:
                _streak_days += 1
            elif _d_back == 0:
                # Today isn't over yet — don't burn the off day or break the streak yet
                continue
            else:
                _used = _off_used_by_week.get(_wk_key, 0)
                if _used < 1:
                    _off_used_by_week[_wk_key] = _used + 1
                    continue
                break
        _streak_wks = _streak_days
    except Exception:
        pass

    # 3. Load saved Next Race countdown
    _saved_race_name = st.session_state.get("next_race_pick", "")
    _saved_race_date = ""
    try:
        cur.execute(
            "SELECT race_name, race_date FROM user_next_race WHERE username = ?",
            (me["username"],),
        )
        _nr_row = cur.fetchone()
        if _nr_row:
            _saved_race_name = _nr_row[0] or _saved_race_name
            _saved_race_date = _nr_row[1] or ""
    except Exception:
        pass


    # 4. One-tap ?crew= invite link & shareable group-chat text
    with st.expander("🔗 Invite Teammates & Share Challenge", expanded=False):
        _default_crew = (me.get("team") or me.get("city") or me["username"]).strip()
        _crew_name = st.text_input("Team / Crew Name", value=_default_crew, key="rr_crew_slug_in").strip()
        _slug = _uup.quote(_crew_name.lower().replace(" ", "-")) if _crew_name else "team"
        _invite_url = f"https://runningrivals.net/?crew={_slug}"
        _share_msg = (
            f"I'm at {_wk_mi_live:.1f} mi this week on Running Rivals — "
            f"think you can beat my handicap? {_invite_url}"
        )
        st.caption("Team Invite Link:")
        st.code(_invite_url, language=None)
        st.caption("Copy-and-paste message for your group chat:")
        st.code(_share_msg, language=None)

    from pace_lab import render_pace_lab
    render_pace_lab()
    # Upcoming local races & suggested picks
    @st.cache_data(ttl=21600, show_spinner=False)
    def _cached_upcoming_races(city_q: str, ev_q: str):
        import matcher
        return matcher.search_upcoming_races(city_q, ev_q, limit=6)

    with st.expander("📅 Upcoming Races Near You", expanded=False):
        default_city = (me.get("city") or "").strip()
        rc_c1, rc_c2 = st.columns([3, 1])
        with rc_c1:
            race_city = st.text_input(
                "Your City / Area",
                value=default_city,
                placeholder="e.g., San Diego, CA",
                key="rr_local_race_city",
            ).strip()
        with rc_c2:
            race_ev = st.selectbox(
                "Focus",
                ["1600m", "800m", "3200m", "5K XC", "5K Road", "10K"],
                key="rr_local_race_ev",
            )
        if race_city:
            with st.spinner(f"Checking upcoming races near {race_city}..."):
                local_races = _cached_upcoming_races(race_city, race_ev)
            if not local_races:
                st.caption("No upcoming races found right now. Try a larger nearby city.")
            else:
                suggested = [r for r in local_races if r.get("suggested")]
                others = [r for r in local_races if not r.get("suggested")]
                if suggested:
                    st.markdown("**Suggested for You**")
                    for idx, r in enumerate(suggested):
                        c_info, c_btn = st.columns([4, 1])
                        with c_info:
                            st.markdown(
                                f"⭐ **{r.get('name', 'Race')}** — {r.get('date', 'TBD')} • "
                                f"{r.get('distance', '')} • {r.get('location', race_city)}"
                            )
                            if r.get("reason"):
                                st.caption(r["reason"])
                        with c_btn:
                            if st.button("Set Next Race", key=f"rr_set_race_{idx}"):
                                _rname = r.get("name", "")
                                _rdate = str(r.get("date", "") or "")
                                st.session_state["next_race_pick"] = _rname
                                try:
                                    cur.execute(
                                        "INSERT INTO user_next_race (username, race_name, race_date) VALUES (?, ?, ?) "
                                        "ON CONFLICT(username) DO UPDATE SET race_name=excluded.race_name, race_date=excluded.race_date",
                                        (me["username"], _rname, _rdate),
                                    )
                                    conn.commit()
                                except Exception:
                                    pass
                                st.success(f"Saved: {_rname}")
                if others:
                    st.markdown("**More Upcoming Nearby**")
                    for r in others:
                        st.markdown(
                            f"- **{r.get('name', 'Race')}** — {r.get('date', 'TBD')} • "
                            f"{r.get('distance', '')} • {r.get('location', race_city)}"
                        )
        else:
            st.caption("Enter your city above to see upcoming races and our picks for you.")

    # Today's Suggested Workout
    import datetime as _dt
    with st.expander("🏃 Today's Suggested Workout", expanded=True):
        _w_c1, _w_c2 = st.columns([2, 2])
        with _w_c1:
            _w_ev = st.selectbox(
                "Training Focus",
                ["1600m", "800m", "3200m", "5K XC", "5K Road", "10K"],
                key="rr_workout_ev",
            )
        with _w_c2:
            _w_feel = st.selectbox(
                "How are you feeling today?",
                ["Good / Normal", "Legs feel heavy / tired", "Fresh & ready to push"],
                key="rr_workout_feel",
            )

        # Pull last 7 days of logged mileage from DB (safe fallback if schema differs)
        _wk_miles = 0.0
        try:
            _since = (_dt.date.today() - _dt.timedelta(days=7)).isoformat()
            cur.execute(
                "SELECT COALESCE(SUM(distance), 0) FROM runs WHERE username = ? AND run_date >= ?",
                (me["username"], _since),
            )
            _row = cur.fetchone()
            _wk_miles = float(_row[0] or 0.0) if _row else 0.0
        except Exception:
            _wk_miles = float(me.get("avg_weekly_miles") or 0.0)

        # Scale factor relative to a 20 mi/wk baseline (clamped 0.7x to 1.4x)
        _base_mi = _wk_miles if _wk_miles >= 3.0 else float(me.get("avg_weekly_miles") or 20.0)
        _scale = max(0.7, min(1.4, _base_mi / 20.0))

        def _rng(lo: int, hi: int) -> str:
            return f"{round(lo * _scale / 5) * 5}–{round(hi * _scale / 5) * 5} min"

        _dow = _dt.date.today().weekday()  # 0=Mon .. 6=Sun
        _plan = {
            0: ("Easy Run + Strides", f"{_rng(25, 35)} easy conversational pace, then 4×100m relaxed strides."),
            1: ("Track / Speed Session", f"Warm up {_rng(10, 15)}, then {_w_ev}-paced repeats with full jog recovery, cool down 10 min."),
            2: ("Easy Recovery Run", f"{_rng(20, 30)} very easy pace to keep legs loose."),
            3: ("Tempo / Threshold", f"Warm up 10 min, {_rng(15, 20)} comfortably hard steady effort, cool down 10 min."),
            4: ("Pre-Meet / Shakeout", f"{_rng(15, 20)} easy jog + dynamic drills and 3–4 light strides."),
            5: ("Long Run (or Race Day)", f"{_rng(40, 55)} steady aerobic pace — keep it controlled."),
            6: ("Rest or Light Cross-Training", f"Take a full rest day, stretch, or do {_rng(20, 30)} easy cycling/walking."),
        }
        _title, _desc = _plan[_dow]

        if _w_feel == "Legs feel heavy / tired":
            _title = "Recovery Swap: Easy Day or Rest"
            _desc = f"Listen to your body — swap today for {_rng(15, 25)} very easy jogging, light stretching, or a full rest day."
        elif _w_feel == "Fresh & ready to push" and _dow in (0, 2, 4):
            _desc += " Since you're feeling good, keep the final mile slightly quicker while staying relaxed."

        st.markdown(f"**{_title}**")
        st.write(_desc)
        if _wk_miles >= 3.0:
            st.caption(f"Scaled to your recent 7-day mileage (**{_wk_miles:.1f} mi**). Always adjust based on your coach's plan and how your body feels.")
        else:
            st.caption("Using default baseline (~20 mi/wk) until you log a few runs. Always adjust based on your coach's plan and how your body feels.")

    my_wk = db.get_weekly_mileage(cur, me["username"])
    goal_mi = float(me.get("weekly_goal_mi") or 25.0)
    cur.execute("SELECT run_date FROM runs WHERE username = ?", (me["username"],))
    my_dates = [r[0] for r in cur.fetchall()]
    my_streak = extras.calc_streak(my_dates)
    try:
        import pro_plan
        _reward_user = me["username"] if "me" in dir() and isinstance(me, dict) else st.session_state.get("username", "")
        _awarded, _spots_left = pro_plan.claim_14_day_streak_reward(conn, _reward_user, int(my_streak or 0))
        if _awarded:
            st.balloons()
            st.success(f"🔥 14-Day Streak! You claimed 1 of the 5 Founding Pro spots (free for 1 year). {_spots_left} spots left!")
        elif _spots_left > 0:
            st.caption(f"🔥 14-Day Streak Challenge: {_spots_left}/5 free 1-year Pro spots remaining!")
        _awarded50, _spots50 = pro_plan.claim_50_day_streak_reward(conn, _reward_user, int(my_streak or 0))
        if _awarded50:
            st.balloons()
            st.success(f"🏆 50-Day Streak! You claimed 1 of the 10 Pro spots (1 year added!). {_spots50} spots left!")
        elif _spots50 > 0:
            st.caption(f"🏆 50-Day Streak Challenge: {_spots50}/10 free 1-year Pro spots remaining!")
    except Exception:
        pass
    cur.execute("SELECT COALESCE(SUM(distance_mi),0), COUNT(*) FROM runs WHERE username = ?", (me["username"],))
    tot_mi, tot_runs = cur.fetchone()
    cur.execute("SELECT COUNT(*) FROM meets WHERE username = ?", (me["username"],))
    tot_meets = cur.fetchone()[0]
    my_badges = extras.earn_badges(float(tot_mi or 0), int(tot_runs or 0), my_streak, int(tot_meets or 0))

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("This Week", f"{my_wk:.1f} / {goal_mi:.0f} mi")
    _freeze_limit = 2 if (_reward_user in _pro_set if "_pro_set" in dir() else False) else 1
    try:
        import pro_plan
        _freeze_limit = 2 if pro_plan.is_user_pro(conn, _reward_user) else 1
    except Exception:
        pass
    c2.metric("Daily Streak", f"{my_streak} days", f"{_freeze_limit} off-day/wk freeze")
    c3.metric("Active Rival", me["active_rival"] or "None")
    c4.metric("All-Time Miles", f"{float(tot_mi or 0):.1f} mi")
    st.progress(min(1.0, my_wk / goal_mi) if goal_mi > 0 else 0.0)
    if my_badges:
        st.markdown(" ".join(f"<span class='rr-chip'>{b}</span>" for b in my_badges), unsafe_allow_html=True)

    with st.expander("🗓️ 12-Week Consistency Heatmap", expanded=False):
        render_heatmap(me["username"])

    with st.expander("➕ Log a Run (with optional photo)", expanded=False):
        with st.form("log_run_form", clear_on_submit=True):
            fc1, fc2, fc3 = st.columns(3)
            title = fc1.text_input("Title", value="Afternoon Run")
            dist = fc2.number_input("Distance (mi)", min_value=0.1, max_value=100.0, value=4.0, step=0.1)
            dur = fc3.number_input("Duration (min)", min_value=1.0, max_value=600.0, value=30.0, step=0.5)
            fc4, fc5, fc6 = st.columns(3)
            rtype = fc4.selectbox("Type", ["Easy", "Workout", "Long Run", "Tempo", "Race", "Recovery"])
            rdate = fc5.date_input("Date", value=datetime.utcnow().date())
            cur.execute("SELECT name FROM shoes WHERE username = ? AND retired = 0", (me["username"],))
            shoe_opts = [""] + [r[0] for r in cur.fetchall()]
            shoe = fc6.selectbox("Shoe", shoe_opts)
            group_tags = st.text_input("Run With (Group Tags)", placeholder="e.g. alex, maya", key="run_group_tags")
            notes = st.text_area("Notes", placeholder="Splits, weather, how it felt...")
            photo_up = st.file_uploader("Attach Run Photo (auto-compressed)", type=["png", "jpg", "jpeg"])
            if st.form_submit_button("Post Run", type="primary"):
                photo_b64 = ""
                if photo_up is not None:
                    try:
                        photo_b64 = extras.compress_image_to_b64(photo_up)
                    except Exception as e:
                        st.warning(f"Photo skipped: {e}")
                cur.execute(
                    "INSERT INTO runs (username, title, distance_mi, duration_min, run_type, shoe_name, notes, run_date, created_at, photo_b64, group_tags) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (me["username"], title, dist, dur, rtype, shoe, notes, rdate.isoformat(), datetime.utcnow().isoformat(), photo_b64, group_tags.strip()),
                )
                db.safe_sync(conn, is_turso)
                st.success("Run posted!")
                st.rerun()

    cur.execute(
        """SELECT r.id, r.username, r.title, r.distance_mi, r.duration_min, r.run_type, r.shoe_name, r.notes, r.run_date,
                  u.team, COALESCE(r.photo_b64, '')
           FROM runs r LEFT JOIN users u ON r.username = u.username
           ORDER BY r.run_date DESC, r.id DESC LIMIT 30"""
    )
    runs = cur.fetchall()
    if not runs:
        st.info("No runs yet—log your first run above!")
    _run_ids = [r[0] for r in runs]
    _kudos_map = {}
    _cmts_map = {}
    if _run_ids:
        _rph = ",".join("?" for _ in _run_ids)
        _run_ids_t = tuple(_run_ids)
        for _krid, _kem, _kcnt in cur.execute(
            f"SELECT run_id, emoji, COUNT(*) FROM kudos WHERE run_id IN ({_rph}) GROUP BY run_id, emoji",
            _run_ids_t,
        ).fetchall():
            _kudos_map[(_krid, _kem)] = _kcnt
        for _crid, _cu, _cb in cur.execute(
            f"SELECT run_id, username, body FROM run_comments WHERE run_id IN ({_rph}) ORDER BY id ASC",
            _run_ids_t,
        ).fetchall():
            _cmts_map.setdefault(_crid, [])
            if len(_cmts_map[_crid]) < 5:
                _cmts_map[_crid].append((_cu, _cb))

    try:
        import pro_plan
        _banner_user = me["username"] if isinstance(me, dict) else (st.session_state.get("username") or "")
        if _banner_user:
            pro_plan.render_admin_payment_banner(conn, _banner_user)
    except Exception:
        pass
    try:
        import pwa_install
        pwa_install.render_get_app_button()
    except Exception:
        pass
    _pro_set = set()
    try:
        cur.execute("SELECT username FROM users WHERE COALESCE(is_pro, 0) = 1")
        _pro_set = {str(r[0]) for r in (cur.fetchall() or [])}
    except Exception:
        pass
    for rid, uname, title, dist, dur, rtype, shoe, notes, rdate, uteam, photo_b64 in runs:
        pace_sec = (dur * 60.0) / dist if dist > 0 else 0
        pace_str = f"{int(pace_sec // 60)}:{int(pace_sec % 60):02d}/mi"
        st.markdown(
            f"<div class='rr-card'><b>{uname}{' ⚡ PRO' if uname in _pro_set else ''}</b> <span class='rr-muted'>• {uteam or 'Independent'} • {rdate} • {rtype}</span>"
            f"<br><span style='font-size:1.1rem;font-weight:700;'>{title}</span>"
            f"<br><b>{dist:.2f} mi</b> &nbsp;|&nbsp; <b>{dur:.1f} min</b> &nbsp;|&nbsp; <b>{pace_str}</b>"
            f"{f' &nbsp;|&nbsp; 👟 {shoe}' if shoe else ''}"
            f"{f'<br><span class=rr-muted>{notes}</span>' if notes else ''}</div>",
            unsafe_allow_html=True,
        )
        if photo_b64:
            try:
                st.image(base64.b64decode(photo_b64), use_container_width=True)
            except Exception:
                pass
        r_cols = st.columns([1, 1, 1, 1, 4])
        for idx, em in enumerate(["🔥", "⚡", "👏", "💪"]):
            cnt = _kudos_map.get((rid, em), 0)
            if r_cols[idx].button(f"{em} {cnt}", key=f"k_{rid}_{em}"):
                try:
                    cur.execute("INSERT INTO kudos (run_id, username, emoji) VALUES (?, ?, ?)", (rid, me["username"], em))
                    db.safe_sync(conn, is_turso)
                    st.rerun()
                except Exception:
                    pass
        if uname == me["username"]:
            with r_cols[4].expander("Edit / Delete"):
                with st.form(f"edit_{rid}"):
                    nt = st.text_input("Title", value=title)
                    nd = st.number_input("Miles", value=float(dist), step=0.1)
                    nm = st.number_input("Minutes", value=float(dur), step=0.5)
                    b1, b2 = st.columns(2)
                    if b1.form_submit_button("Save"):
                        cur.execute("UPDATE runs SET title=?, distance_mi=?, duration_min=? WHERE id=?", (nt, nd, nm, rid))
                        db.safe_sync(conn, is_turso)
                        st.rerun()
                    if b2.form_submit_button("Delete"):
                        cur.execute("DELETE FROM runs WHERE id=?", (rid,))
                        db.safe_sync(conn, is_turso)
                        st.rerun()

        cmts = _cmts_map.get(rid, [])
        with st.expander(f"💬 Comments ({len(cmts)})"):
            for cu, cb in cmts:
                st.markdown(f"**{cu}:** {cb}")
            with st.form(f"cmt_form_{rid}", clear_on_submit=True):
                c_txt = st.text_input("Add comment", label_visibility="collapsed", placeholder="Drop kudos or trash talk...")
                if st.form_submit_button("Post"):
                    if c_txt.strip():
                        cur.execute(
                            "INSERT INTO run_comments (run_id, username, body, created_at) VALUES (?,?,?,?)",
                            (rid, me["username"], c_txt.strip(), datetime.utcnow().strftime("%Y-%m-%d %H:%M")),
                        )
                        db.safe_sync(conn, is_turso)
                        st.rerun()

# ==================== TAB 2: RIVALS ====================
with tab_rivals:
    rival_challenges.save_pending_rival_if_any(conn, me)
    rival_challenges.render_rival_challenges(conn, me)
    st.divider()
    st.subheader("Head-to-Head Weekly Battle")
    rival_name = me["active_rival"]
    if rival_name:
        top_a, top_b = st.columns([4, 1])
        equalizer = top_a.toggle("Equalizer Mode (% of Weekly Goal)", value=False)
        if top_b.button("Clear Rival"):
            cur.execute("UPDATE users SET active_rival = '' WHERE username = ?", (me["username"],))
            db.safe_sync(conn, is_turso)
            st.rerun()

        my_wk = db.get_weekly_mileage(cur, me["username"])
        rv_wk = db.get_weekly_mileage(cur, rival_name)
        my_goal = float(me.get("weekly_goal_mi") or 25.0)
        cur.execute("SELECT COALESCE(weekly_goal_mi, 25.0) FROM users WHERE username = ?", (rival_name,))
        rg_row = cur.fetchone()
        rv_goal = float(rg_row[0]) if rg_row else 25.0

        rc1, rc2, rc3 = st.columns(3)
        if equalizer:
            my_pct = round((my_wk / my_goal) * 100, 1) if my_goal > 0 else 0.0
            rv_pct = round((rv_wk / rv_goal) * 100, 1) if rv_goal > 0 else 0.0
            rc1.metric(me["display_name"] or me["username"], f"{my_pct}%")
            rc2.metric(rival_name, f"{rv_pct}%")
            rc3.metric("Equalized Gap", f"{my_pct - rv_pct:+.1f}%")
        else:
            rc1.metric(me["display_name"] or me["username"], f"{my_wk:.1f} mi")
            rc2.metric(rival_name, f"{rv_wk:.1f} mi")
            rc3.metric("Gap", f"{my_wk - rv_wk:+.1f} mi")

        png_bytes = extras.generate_story_card_png(
            me["display_name"] or me["username"],
            rival_name,
            my_wk,
            rv_wk,
            me["team"] or "Running Rivals",
        )
        st.download_button(
            "📸 Download 1080×1920 Story Card (PNG)",
            data=png_bytes,
            file_name=f"rivalry_{me['username']}_vs_{rival_name}.png",
            mime="image/png",
        )

        n1, n2 = st.columns([3, 1])
        nudge_msg = n1.text_input("Send a quick nudge", value="Your turn to log miles today! 🏃", key="nudge_in")
        if n2.button("Nudge Rival"):
            cur.execute(
                "INSERT INTO nudges (from_user, to_user, message, created_at) VALUES (?, ?, ?, ?)",
                (me["username"], rival_name, nudge_msg, datetime.utcnow().strftime("%Y-%m-%d %H:%M")),
            )
            db.safe_sync(conn, is_turso)
            st.success(f"Nudge sent to {rival_name}!")

        mon = datetime.fromisoformat(mon_str).date()
        days = [(mon + timedelta(days=i)).isoformat() for i in range(7)]
        _ph = ",".join("?" for _ in days)
        _daily_map = {}
        for _u, _rd, _dm in cur.execute(
            f"SELECT username, run_date, COALESCE(SUM(distance_mi),0) FROM runs WHERE username IN (?,?) AND run_date IN ({_ph}) GROUP BY username, run_date",
            (me["username"], rival_name, *days),
        ).fetchall():
            _daily_map[(_u, _rd)] = float(_dm or 0.0)
        chart_rows = [
            {
                "Day": d[-5:],
                me["username"]: _daily_map.get((me["username"], d), 0.0),
                rival_name: _daily_map.get((rival_name, d), 0.0),
            }
            for d in days
        ]
        st.bar_chart(pd.DataFrame(chart_rows).set_index("Day"))

        with st.expander("🏟️ Virtual Track Race Simulator"):
            sc1, sc2, sc3 = st.columns(3)
            sim_dist = sc1.selectbox("Race Distance", [800, 1600, 3200], index=1)
            col_map = {800: "pr_800", 1600: "pr_1600", 3200: "pr_3200"}
            default_my = me.get(col_map[sim_dist]) or ("2:05.00" if sim_dist == 800 else ("4:55.00" if sim_dist == 1600 else "10:30.00"))
            my_sim_pr = sc2.text_input("Your Time", value=default_my, key="sim_my")
            cur.execute(f"SELECT COALESCE({col_map[sim_dist]}, '') FROM users WHERE username=?", (rival_name,))
            rv_row = cur.fetchone()
            default_rv = (rv_row[0] if rv_row and rv_row[0] else default_my)
            rv_sim_pr = sc3.text_input(f"{rival_name}'s Time", value=default_rv, key="sim_rv")
            s_me = matcher.parse_pr_to_seconds(my_sim_pr)
            s_rv = matcher.parse_pr_to_seconds(rv_sim_pr)
            if s_me > 0 and s_rv > 0:
                sim_rows = extras.simulate_track_race(me["username"], s_me, rival_name, s_rv, sim_dist)
                st.dataframe(pd.DataFrame(sim_rows), use_container_width=True, hide_index=True)

        with st.expander("🎯 Custom Rival Challenges"):
            with st.form("chal_form", clear_on_submit=True):
                cc1, cc2, cc3 = st.columns(3)
                ch_title = cc1.text_input("Challenge Title", value="First to 30 miles")
                ch_target = cc2.number_input("Target (mi)", min_value=1.0, max_value=500.0, value=30.0, step=1.0)
                ch_end = cc3.date_input("End Date", value=datetime.utcnow().date() + timedelta(days=7))
                if st.form_submit_button("Launch Challenge"):
                    cur.execute(
                        "INSERT INTO challenges (creator, opponent, title, target_mi, end_date, created_at) VALUES (?,?,?,?,?,?)",
                        (me["username"], rival_name, ch_title, ch_target, ch_end.isoformat(), datetime.utcnow().strftime("%Y-%m-%d")),
                    )
                    db.safe_sync(conn, is_turso)
                    st.success("Challenge launched!")
                    st.rerun()
            cur.execute(
                "SELECT title, target_mi, end_date, creator, opponent FROM challenges WHERE creator=? OR opponent=? ORDER BY id DESC LIMIT 5",
                (me["username"], me["username"]),
            )
            for ct, cm, ce, ccr, cop in cur.fetchall():
                st.write(f"• **{ct}** ({cm:.0f} mi) — {ccr} vs {cop} • ends `{ce}`")
    else:
        st.info("No active rival yet. Pick one below!")

    st.divider()
    st.subheader("Find a Rival")
    mc1, mc2, mc3 = st.columns(3)
    ev = mc1.selectbox("Event", matcher.EVENTS, index=5)
    my_col = matcher.EVENT_TO_DB_COL.get(ev, "pr_1600")
    pr_val = mc2.text_input("Your PR", value=me.get(my_col, "") or "5:00.00")
    search_mode = mc3.selectbox("Source", ["Local DB (Instant • 0 Quota)", "Official Stats (Web Lookup)"])

    if st.button("Match Rivals", type="primary"):
        if search_mode.startswith("Local DB"):
            st.session_state["rival_matches"] = matcher.match_local_db_rivals(
                cur, me["username"], ev, pr_val, me.get("gender", "M")
            )
        else:
            with st.spinner("Searching Official Stats (1 call)..."):
                found = matcher.search_athletic_net_one_call(me.get("city", ""), ev, pr_val, me.get("gender", "M"))
                for f in found:
                    matcher.persist_external_rival(conn, is_turso, cur, f, db.hash_password, db.safe_sync)
                st.session_state["rival_matches"] = found
                if not found and matcher.LAST_ERROR:
                    st.error(f"Match error: {matcher.LAST_ERROR}")

    for idx, m in enumerate(st.session_state.get("rival_matches", [])):
        col_a, col_b = st.columns([4, 1])
        col_a.markdown(
            f"**{m['display_name']}** ({m['school']}) — `{m['event']}: {m['pr_display']}` "
            f"• Gap: `{m['diff']:+.2f}s` • _{m['source']}_"
        )
        if col_b.button("Lock Rival", key=f"lock_{idx}_{m['username']}"):
            cur.execute("UPDATE users SET active_rival = ? WHERE username = ?", (m["username"], me["username"]))
            db.safe_sync(conn, is_turso)
            st.success(f"Locked {m['display_name']} as your rival!")
            st.rerun()

# ==================== TAB 3: RANKINGS & MEETS ====================
with tab_rank:
    st.subheader("Weekly Mileage Leaderboard")
    cur.execute(
        """SELECT u.username, COALESCE(NULLIF(u.team,''),'Independent'),
                  COALESCE(SUM(r.distance_mi), 0) AS wk_mi
           FROM users u
           LEFT JOIN runs r ON u.username = r.username AND r.run_date BETWEEN ? AND ?
           GROUP BY u.username, u.team
           ORDER BY wk_mi DESC
           LIMIT 25""",
        (mon_str, sun_str),
    )
    lb_rows = cur.fetchall()
    if lb_rows:
        st.dataframe(pd.DataFrame(lb_rows, columns=["Athlete", "Team", "Weekly Miles"]), use_container_width=True, hide_index=True)

        # Handicapped Weekly Mileage Score (% of 4-week baseline, capped at 110%)
        st.markdown("#### ⚖️ Handicapped Weekly Mileage Leaderboard")
        st.caption("Scored as % of each runner's 4-week average baseline (capped at 110% to reward healthy consistency).")
        _h_rows = []
        _my_base_row = cur.execute(
            "SELECT COALESCE(SUM(distance_mi), 0) / 4.0 FROM runs WHERE username = ? AND run_date >= date('now', '-28 days')",
            (me["username"],),
        ).fetchone()
        _my_base = float(_my_base_row[0]) if _my_base_row and _my_base_row[0] else 10.0
        _my_wk_row = cur.execute(
            "SELECT COALESCE(SUM(distance_mi), 0) FROM runs WHERE username = ? AND run_date >= date('now', '-7 days')",
            (me["username"],),
        ).fetchone()
        _my_wk = float(_my_wk_row[0]) if _my_wk_row and _my_wk_row[0] else 0.0

        _stats = _cached_handicap_stats()

        for _u, _dn, _u_base_raw, _u_wk_raw in _stats:
            _u_base = float(_u_base_raw) if _u_base_raw else 10.0
            _u_wk = float(_u_wk_raw) if _u_wk_raw else 0.0
            _hc = compute_mileage_handicap(me["username"], _my_base, _u, _u_base, _my_wk, _u_wk)
            _h_rows.append({
                "Runner": _dn,
                "This Week (mi)": round(_u_wk, 2),
                "4-Wk Avg (mi/wk)": round(_u_base, 1),
                "Handicap Score (%)": _hc["rival_score"],
            })
        if _h_rows:
            _h_rows.sort(key=lambda x: x["Handicap Score (%)"], reverse=True)
            st.dataframe(_h_rows, use_container_width=True, hide_index=True)


    st.divider()
    st.subheader("⏱️ Race Split & Training Pace Zones")
    pc1, pc2 = st.columns(2)
    calc_ev = pc1.selectbox("Distance", ["800m", "1600m", "3200m", "5K", "10K"], index=1)
    calc_time = pc2.text_input("Target Finish Time", value=me.get("pr_1600") or "4:50.00")
    t_sec = matcher.parse_pr_to_seconds(calc_time)
    dist_map = {"800m": 800, "1600m": 1600, "3200m": 3200, "5K": 5000, "10K": 10000}
    d_m = dist_map[calc_ev]
    if t_sec > 0:
        per_400 = t_sec / (d_m / 400.0)
        per_mi = t_sec / (d_m / 1609.34)
        st.caption(f"Per 400m lap: **{matcher.format_seconds_to_pr(per_400)}**  •  Per Mile: **{matcher.format_seconds_to_pr(per_mi)}**")
        zones = extras.training_pace_zones(per_mi)
        st.dataframe(pd.DataFrame([{"Zone": k, "Pace Range": v} for k, v in zones.items()]), use_container_width=True, hide_index=True)

        with st.expander("🔊 Dual-Tone Ghost Audio Pacer (Track Beeps)"):
            st.caption("Sets an audible split beep in your browser matching your target 400m lap pace.")
            beep_every_m = st.selectbox("Beep Interval", [100, 200, 400], index=1, key="pacer_int")
            interval_sec = round(per_400 * (beep_every_m / 400.0), 2)
            st.write(f"Beep every **{interval_sec:.2f}s** ({beep_every_m}m split)")
            st.components.v1.html(
                f"""
                <div style="font-family:sans-serif;padding:6px 0;">
                  <button id="startP" style="background:#fc4c02;color:#fff;border:none;border-radius:8px;padding:8px 16px;font-weight:700;cursor:pointer;">? Start Pacer</button>
                  <button id="stopP" style="background:#374151;color:#fff;border:none;border-radius:8px;padding:8px 16px;font-weight:700;cursor:pointer;margin-left:8px;">? Stop</button>
                  <span id="pStat" style="margin-left:12px;font-size:14px;color:#4b5563;">Ready</span>
                </div>
                <script>
                  let timer = null, ctx = null, beat = 0;
                  function beep(freq, dur) {{
                    if (!ctx) ctx = new (window.AudioContext || window.webkitAudioContext)();
                    const o = ctx.createOscillator();
                    const g = ctx.createGain();
                    o.type = "sine"; o.frequency.value = freq;
                    o.connect(g); g.connect(ctx.destination);
                    o.start(); g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + dur);
                    o.stop(ctx.currentTime + dur);
                  }}
                  document.getElementById("startP").onclick = () => {{
                    if (timer) clearInterval(timer);
                    beat = 0;
                    document.getElementById("pStat").innerText = "Running ({interval_sec}s splits)";
                    beep(880, 0.18);
                    timer = setInterval(() => {{
                      beat++;
                      beep(beat % 2 === 0 ? 880 : 660, 0.15);
                    }}, {int(interval_sec * 1000)});
                  }};
                  document.getElementById("stopP").onclick = () => {{
                    if (timer) clearInterval(timer);
                    timer = null;
                    document.getElementById("pStat").innerText = "Stopped";
                  }};
                </script>
                """,
                height=65,
            )

        with st.expander("⏱️ Live Track Lap Split Timer"):
            st.caption("Tap Start when you launch, tap Lap every 400m to capture exact splits.")
            st.components.v1.html(
                """
                <div style="font-family:sans-serif;padding:8px 0;">
                  <div id="ltClock" style="font-size:28px;font-weight:700;font-variant-numeric:tabular-nums;margin-bottom:8px;">00:00.00</div>
                  <button id="ltStart" style="background:#fc4c02;color:#fff;border:none;border-radius:8px;padding:7px 14px;font-weight:700;cursor:pointer;">? Start</button>
                  <button id="ltLap" style="background:#111827;color:#fff;border:none;border-radius:8px;padding:7px 14px;font-weight:700;cursor:pointer;margin-left:6px;">⏱️ Lap</button>
                  <button id="ltReset" style="background:#6b7280;color:#fff;border:none;border-radius:8px;padding:7px 14px;font-weight:700;cursor:pointer;margin-left:6px;">? Reset</button>
                  <ul id="ltLaps" style="margin:10px 0 0 0;padding-left:18px;font-size:13px;color:#111827;"></ul>
                </div>
                <script>
                  let startTs = 0, lastLapTs = 0, running = false, raf = null, lapNum = 0;
                  function fmt(ms) {
                    const s = Math.floor(ms / 1000);
                    const m = Math.floor(s / 60);
                    const remS = s % 60;
                    const cs = Math.floor((ms % 1000) / 10);
                    return String(m).padStart(2,'0') + ':' + String(remS).padStart(2,'0') + '.' + String(cs).padStart(2,'0');
                  }
                  function tick() {
                    if (!running) return;
                    document.getElementById('ltClock').innerText = fmt(performance.now() - startTs);
                    raf = requestAnimationFrame(tick);
                  }
                  document.getElementById('ltStart').onclick = () => {
                    if (!running) {
                      startTs = performance.now(); lastLapTs = startTs; running = true; lapNum = 0;
                      document.getElementById('ltLaps').innerHTML = '';
                      tick();
                    }
                  };
                  document.getElementById('ltLap').onclick = () => {
                    if (!running) return;
                    const now = performance.now();
                    lapNum++;
                    const split = fmt(now - lastLapTs);
                    const total = fmt(now - startTs);
                    lastLapTs = now;
                    const li = document.createElement('li');
                    li.innerText = 'Lap ' + lapNum + ': ' + split + '  (total ' + total + ')';
                    document.getElementById('ltLaps').prepend(li);
                  };
                  document.getElementById('ltReset').onclick = () => {
                    running = false; if (raf) cancelAnimationFrame(raf);
                    document.getElementById('ltClock').innerText = '00:00.00';
                    document.getElementById('ltLaps').innerHTML = '';
                  };
                </script>
                """,
                height=190,
            )



    st.divider()
    st.subheader("Meet Results & PR Progression")
    prog_ev = st.selectbox("View Progression Event", matcher.EVENTS, index=5, key="prog_ev")
    cur.execute(
        "SELECT meet_date, mark FROM meets WHERE username=? AND event_name=? ORDER BY meet_date ASC",
        (me["username"], prog_ev),
    )
    p_rows = cur.fetchall()
    if p_rows:
        pdf = pd.DataFrame(
            [{"Date": d, "Seconds": matcher.parse_pr_to_seconds(mk)} for d, mk in p_rows if matcher.parse_pr_to_seconds(mk) > 0]
        )
        if not pdf.empty:
            st.line_chart(pdf.set_index("Date"))

    with st.expander("➕ Log Meet Result"):
        with st.form("meet_form", clear_on_submit=True):
            m1, m2, m3 = st.columns(3)
            mname = m1.text_input("Meet Name")
            mdate = m2.date_input("Date", value=datetime.utcnow().date())
            mev = m3.selectbox("Event", matcher.EVENTS, index=5, key="meet_ev")
            m4, m5 = st.columns(2)
            mmark = m4.text_input("Mark / Time", placeholder="e.g. 4:52.10")
            mplace = m5.text_input("Place", placeholder="e.g. 3rd Varsity")
            mnotes = st.text_input("Notes")
            if st.form_submit_button("Save Meet Result", type="primary"):
                if mname and mmark:
                    cur.execute(
                        "INSERT INTO meets (username, meet_name, meet_date, event_name, mark, place, notes) VALUES (?,?,?,?,?,?,?)",
                        (me["username"], mname, mdate.isoformat(), mev, mmark, mplace, mnotes),
                    )
                    db.safe_sync(conn, is_turso)
                    st.success("Meet result saved!")
                    st.rerun()

    cur.execute(
        "SELECT meet_date, username, meet_name, event_name, mark, place FROM meets ORDER BY meet_date DESC LIMIT 25"
    )
    m_rows = cur.fetchall()
    if m_rows:
        st.dataframe(pd.DataFrame(m_rows, columns=["Date", "Athlete", "Meet", "Event", "Mark", "Place"]), use_container_width=True, hide_index=True)

# ==================== TAB 4: TEAM HUB ====================
with tab_team:
    my_team = me["team"] or "Independent"
    st.subheader(f"Team Hub — {my_team}")
    invite_url = f"https://www.runningrivels.com/?crew={my_team.replace(' ', '%20')}"
    st.code(invite_url, language="text")
    st.caption("Share this invite link with teammates—it auto-fills your team name when they sign up!")

    # --- First Team to 500 Miles Pro Challenge ---
    try:
        import pro_plan
        if my_team and my_team != "Independent":
            cur.execute(
                """SELECT COALESCE(SUM(r.distance_mi), 0)
                   FROM runs r JOIN users u ON r.username = u.username
                   WHERE u.team = ?""",
                (my_team,),
            )
            _team_alltime_mi = float(cur.fetchone()[0] or 0)
            _awarded_team, _winner_name = pro_plan.claim_team_500_mile_reward(conn, my_team, _team_alltime_mi)
            if _awarded_team:
                st.balloons()
                st.success(f"🏆 {my_team} hit 500 miles FIRST! Every member gets Running Rivals Pro for 1 year!")
            elif _winner_name:
                st.info(f"🏆 First Team to 500 Miles Challenge won by **{_winner_name}**!")
            else:
                st.progress(
                    min(1.0, _team_alltime_mi / 500.0),
                    text=f"Team 500-Mile Pro Challenge: {_team_alltime_mi:.1f} / 500 mi",
                )
    except Exception:
        pass

    cur.execute("SELECT weekly_goal_mi FROM team_goals WHERE team = ?", (my_team,))
    tg_row = cur.fetchone()
    crew_goal = float(tg_row[0]) if tg_row else 100.0
    cur.execute(
        """SELECT COALESCE(SUM(r.distance_mi), 0)
           FROM runs r JOIN users u ON r.username = u.username
           WHERE u.team = ? AND r.run_date BETWEEN ? AND ?""",
        (my_team, mon_str, sun_str),
    )
    crew_done = float(cur.fetchone()[0] or 0.0)
    gc1, gc2 = st.columns([3, 1])
    gc1.metric("Crew Weekly Mileage", f"{crew_done:.1f} / {crew_goal:.0f} mi")
    new_cg = gc2.number_input("Set Goal", min_value=10.0, max_value=5000.0, value=crew_goal, step=10.0, key="cg_in")
    if gc2.button("Save Goal"):
        cur.execute("INSERT OR REPLACE INTO team_goals (team, weekly_goal_mi) VALUES (?, ?)", (my_team, new_cg))
        db.safe_sync(conn, is_turso)
        st.rerun()
    st.progress(min(1.0, crew_done / crew_goal) if crew_goal > 0 else 0.0)

    # Team Hype MVP (most kudos given)
    cur.execute(
        """SELECT k.username, COUNT(*) AS cnt
           FROM kudos k JOIN users u ON k.username = u.username
           WHERE u.team = ?
           GROUP BY k.username ORDER BY cnt DESC LIMIT 1""",
        (my_team,),
    )
    _hype = cur.fetchone()
    if _hype:
        st.success(f"🔥 **Team Hype MVP:** {_hype[0]} ({_hype[1]} reactions given!)")

    # Monthly Team Leader
    _month_prefix = datetime.utcnow().strftime("%Y-%m")
    cur.execute(
        """SELECT u.username, COALESCE(SUM(r.distance_mi), 0) AS mo_mi
           FROM users u JOIN runs r ON u.username = r.username
           WHERE u.team = ? AND r.run_date LIKE ?
           GROUP BY u.username ORDER BY mo_mi DESC LIMIT 5""",
        (my_team, f"{_month_prefix}%"),
    )
    _mo_rows = cur.fetchall()
    if _mo_rows:
        with st.expander(f"🏆 {_month_prefix} Monthly Team Leaders"):
            st.dataframe(
                pd.DataFrame(_mo_rows, columns=["Athlete", "Monthly Miles"]),
                use_container_width=True,
                hide_index=True,
            )



    with st.expander("📢 Post Team WOD"):
        with st.form("wod_form", clear_on_submit=True):
            wt = st.text_input("Workout Title", placeholder="e.g. 6x800m @ 5K pace")
            wd = st.number_input("Est. Distance (mi)", min_value=0.5, max_value=30.0, value=5.0, step=0.5)
            wdesc = st.text_area("Details / Warmup / Cooldown")
            if st.form_submit_button("Post WOD", type="primary"):
                if wt:
                    cur.execute(
                        "INSERT INTO team_wods (team, posted_by, title, distance_mi, description, created_at) VALUES (?,?,?,?,?,?)",
                        (my_team, me["username"], wt, wd, wdesc, datetime.utcnow().strftime("%Y-%m-%d %H:%M")),
                    )
                    db.safe_sync(conn, is_turso)
                    st.success("WOD posted!")
                    st.rerun()

    cur.execute(
        "SELECT id, posted_by, title, distance_mi, description, created_at FROM team_wods WHERE team=? ORDER BY id DESC LIMIT 10",
        (my_team,),
    )
    for wid, pby, wt, wd, wdesc, wdt in cur.fetchall():
        wc1, wc2 = st.columns([4, 1])
        wc1.markdown(f"<div class='rr-card'><b>{wt}</b> <span class='rr-muted'>• {wd} mi • posted by {pby} ({wdt})</span><br>{wdesc}</div>", unsafe_allow_html=True)
        if wc2.button("1-Tap Log", key=f"wod_log_{wid}"):
            cur.execute(
                "INSERT INTO runs (username, title, distance_mi, duration_min, run_type, notes, run_date, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (me["username"], f"WOD: {wt}", float(wd), float(wd) * 8.0, "Workout", wdesc, datetime.utcnow().date().isoformat(), datetime.utcnow().isoformat()),
            )
            db.safe_sync(conn, is_turso)
            st.success(f"Logged {wt}!")
            st.rerun()

    st.subheader("📊 Meet Polls")
    with st.expander("➕ Create Meet Poll"):
        with st.form("poll_form", clear_on_submit=True):
            pq = st.text_input("Question", placeholder="Saturday morning long run location?")
            pa = st.text_input("Option A", value="Trail")
            pb = st.text_input("Option B", value="Track")
            pc = st.text_input("Option C (optional)", value="")
            if st.form_submit_button("Post Poll"):
                if pq and pa and pb:
                    cur.execute(
                        "INSERT INTO polls (team, posted_by, question, opt_a, opt_b, opt_c, created_at) VALUES (?,?,?,?,?,?,?)",
                        (my_team, me["username"], pq, pa, pb, pc, datetime.utcnow().strftime("%Y-%m-%d")),
                    )
                    db.safe_sync(conn, is_turso)
                    st.rerun()

    cur.execute("SELECT id, question, opt_a, opt_b, opt_c, posted_by FROM polls WHERE team=? ORDER BY id DESC LIMIT 5", (my_team,))
    for pid, pq, pa, pb, pc, ppby in cur.fetchall():
        st.markdown(f"**{pq}** <span class='rr-muted'>• by {ppby}</span>", unsafe_allow_html=True)
        opts = [o for o in [pa, pb, pc] if o]
        pcols = st.columns(len(opts))
        for i, opt in enumerate(opts):
            cur.execute("SELECT COUNT(*) FROM poll_votes WHERE poll_id=? AND choice=?", (pid, opt))
            vc = cur.fetchone()[0]
            if pcols[i].button(f"{opt} ({vc})", key=f"pv_{pid}_{i}"):
                cur.execute("INSERT OR REPLACE INTO poll_votes (poll_id, username, choice) VALUES (?,?,?)", (pid, me["username"], opt))
                db.safe_sync(conn, is_turso)
                st.rerun()

    st.subheader("Team Roster")
    cur.execute(
        "SELECT username, grad_year, gender, pr_800, pr_1600, pr_3200, pr_5k FROM users WHERE team=? ORDER BY username",
        (my_team,),
    )
    r_rows = cur.fetchall()
    if r_rows:
        st.dataframe(pd.DataFrame(r_rows, columns=["Athlete", "Grad", "Div", "800m", "1600m", "3200m", "5K"]), use_container_width=True, hide_index=True)

# ==================== TAB 5: PROFILE ====================
with tab_profile:
    st.subheader("Athlete Profile & PRs")
    _saved_prs = [(ev_n, me.get(matcher.EVENT_TO_DB_COL[ev_n], "")) for ev_n in matcher.EVENTS if me.get(matcher.EVENT_TO_DB_COL[ev_n], "")]
    if _saved_prs:
        _chips = " ".join(
            f"<span class='rr-chip' style='background:#fff7ed;border:1px solid #fdba74;margin-bottom:4px;'>🏅 {ev_n}: <b>{val}</b></span>"
            for ev_n, val in _saved_prs
        )
        st.markdown(f"<div style='margin-bottom:10px;'>{_chips}</div>", unsafe_allow_html=True)

    with st.form("profile_form"):
        p1, p2, p3, p4 = st.columns(4)
        dname = p1.text_input("Display Name", value=me["display_name"] or me["username"])
        team = p2.text_input("School / Team", value=me["team"] or "")
        city = p3.text_input("City, State", value=me["city"] or "")
        wgoal = p4.number_input("Weekly Goal (mi)", min_value=1.0, max_value=200.0, value=float(me.get("weekly_goal_mi") or 25.0), step=1.0)
        p5, p6 = st.columns(2)
        grad = p5.text_input("Grad Year", value=me["grad_year"] or "2027")
        gender = p6.selectbox("Division", ["M", "F"], index=0 if (me["gender"] or "M").startswith("M") else 1)
        bio = st.text_area("Bio", value=me["bio"] or "")

        st.markdown("**Personal Records**")
        pr_inputs = {}
        cols = st.columns(4)
        for i, ev_name in enumerate(matcher.EVENTS):
            col_key = matcher.EVENT_TO_DB_COL[ev_name]
            pr_inputs[col_key] = cols[i % 4].text_input(ev_name, value=me.get(col_key, "") or "", key=f"pr_{col_key}")

        if st.form_submit_button("Save Profile & PRs", type="primary"):
            sets = ["display_name=?", "team=?", "city=?", "weekly_goal_mi=?", "grad_year=?", "gender=?", "bio=?", "pr_locked=1"]
            vals = [dname, team, city, wgoal, grad, gender, bio]
            for ck, cv in pr_inputs.items():
                sets.append(f"{ck}=?")
                vals.append(cv.strip())
            vals.append(me["username"])
            cur.execute(f"UPDATE users SET {', '.join(sets)} WHERE username=?", tuple(vals))
            db.safe_sync(conn, is_turso)
            st.success("Profile & PRs saved!")
            st.rerun()

    st.divider()
    st.subheader("👟 Shoe Tracker")
    with st.form("shoe_form", clear_on_submit=True):
        sc1, sc2, sc3 = st.columns([3, 1, 1])
        sname = sc1.text_input("Add Shoe", placeholder="e.g. Nike Pegasus 41")
        smax = sc2.number_input("Max Miles", min_value=50.0, max_value=1000.0, value=400.0, step=50.0)
        sprice = sc3.number_input("Price ($)", min_value=0.0, max_value=600.0, value=140.0, step=5.0)
        if st.form_submit_button("Add Shoe"):
            if sname.strip():
                cur.execute("INSERT INTO shoes (username, name, max_miles, price) VALUES (?, ?, ?, ?)", (me["username"], sname.strip(), smax, sprice))
                db.safe_sync(conn, is_turso)
                st.rerun()

    cur.execute("SELECT name, max_miles FROM shoes WHERE username=? AND retired=0", (me["username"],))
    for sname, smax in cur.fetchall():
        cur.execute("SELECT COALESCE(SUM(distance_mi),0) FROM runs WHERE username=? AND shoe_name=?", (me["username"], sname))
        used = float(cur.fetchone()[0] or 0)
        pct = min(1.0, used / smax) if smax > 0 else 0.0
        st.write(f"**{sname}** — {used:.1f} / {smax:.0f} mi")
        st.progress(pct)

    st.divider()
    st.subheader("📥 Activity Feed CSV Import & Data Export")
    cur.execute(
        "SELECT run_date, title, distance_mi, duration_min, run_type, shoe_name, notes FROM runs WHERE username=? ORDER BY run_date DESC",
        (me["username"],),
    )
    exp_rows = cur.fetchall()
    if exp_rows:
        exp_df = pd.DataFrame(exp_rows, columns=["Date", "Title", "Miles", "Minutes", "Type", "Shoe", "Notes"])
        st.download_button(
            "⬇️ Export My Runs (CSV)",
            data=exp_df.to_csv(index=False).encode("utf-8"),
            file_name=f"{me['username']}_runs_backup.csv",
            mime="text/csv",
        )

    up_csv = st.file_uploader("Upload Activity Feed activities.csv", type=["csv"])
    if up_csv is not None and st.button("Import Runs from CSV"):
        try:
            df = pd.read_csv(up_csv)
            imported = 0
            for _, row in df.iterrows():
                act_type = str(row.get("Activity Type", "")).lower()
                if act_type and "run" not in act_type:
                    continue
                r_title = str(row.get("Activity Name", "Activity Feed Run"))
                try:
                    d_parsed = pd.to_datetime(row.get("Activity Date")).date().isoformat()
                except Exception:
                    d_parsed = datetime.utcnow().date().isoformat()
                dist_val = float(row.get("Distance", 0) or 0)
                if dist_val > 50:
                    dist_val = dist_val / 1609.34
                dur_val = float(row.get("Elapsed Time", 0) or 0) / 60.0
                if dist_val <= 0:
                    continue
                cur.execute(
                    "SELECT 1 FROM runs WHERE username=? AND run_date=? AND ABS(distance_mi - ?) < 0.05 LIMIT 1",
                    (me["username"], d_parsed, dist_val),
                )
                if cur.fetchone():
                    continue
                cur.execute(
                    "INSERT INTO runs (username, title, distance_mi, duration_min, run_type, notes, run_date, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (me["username"], r_title, round(dist_val, 2), round(max(1.0, dur_val), 1), "Easy", "Imported from Activity Feed CSV", d_parsed, datetime.utcnow().isoformat()),
                )
                imported += 1
            db.safe_sync(conn, is_turso)
            st.success(f"Imported {imported} new runs (duplicates skipped)!")
            st.rerun()
        except Exception as e:
            st.error(f"CSV import error: {e}")


# [cleaned] anet_100_pack.render_anet_100_pack(conn, me)


# [cleaned] strava_anet_pro.render_strava_anet_pro(conn, me)


# [cleaned] strava_anet_50.render_sa50_pack(conn, me)


# [cleaned] account_manager.render_edit_profile(conn, me)

# [cleaned] strava_an_pack.render_footer()


# --- Athletic Feed & Stats Theme ---
st.markdown("""
<style>
  /* Crisp light neutral canvas with bold athletic orange accents */
  .stApp {
    background-color: #F7F7FA;
  }
  .stMainBlockContainer {
    max-width: 1180px;
    padding-top: 2rem;
    padding-bottom: 3.5rem;
    padding-left: 2rem;
    padding-right: 2rem;
  }
  /* Bold tab bar with active orange underline */
  div[data-baseweb="tab-list"] {
    gap: 0.5rem;
    border-bottom: 2px solid #E5E7EB;
    padding-bottom: 0;
  }
  button[data-baseweb="tab"] {
    font-size: 1.06rem !important;
    font-weight: 700 !important;
    color: #4B5563 !important;
    padding: 0.7rem 1.25rem !important;
    background: transparent !important;
  }
  button[data-baseweb="tab"][aria-selected="true"] {
    color: #FC4C02 !important;
    border-bottom: 3px solid #FC4C02 !important;
  }
  /* Crisp white cards with subtle border and lift */
  div[data-testid="stVerticalBlockBorderWrapper"] {
    background-color: #FFFFFF !important;
    border: 1px solid #E5E7EB !important;
    border-radius: 12px !important;
    padding: 1.15rem 1.35rem !important;
    box-shadow: 0 1px 4px rgba(15, 23, 42, 0.05) !important;
  }
  /* Strong tabular-style metrics for PRs, splits, and points */
  div[data-testid="stMetricValue"] {
    font-weight: 800 !important;
    font-variant-numeric: tabular-nums !important;
    color: #111827 !important;
  }
  div[data-testid="stMetricLabel"] {
    font-weight: 600 !important;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: #6B7280 !important;
  }
  /* High-contrast primary buttons */
  .stButton > button[kind="primary"] {
    background-color: #FC4C02 !important;
    border-color: #FC4C02 !important;
    color: #FFFFFF !important;
    font-weight: 700 !important;
    border-radius: 8px !important;
  }
  .stButton > button {
    border-radius: 8px !important;
    font-weight: 600 !important;
  }
</style>
""", unsafe_allow_html=True)


# ==================== TAB: PRO ====================
with tab_pro:
    try:
        import pro_plan
        _pro_user = st.session_state.get("user") or st.session_state.get("username") or ""
        if isinstance(_pro_user, dict):
            _pro_user = _pro_user.get("username", "")
        pro_plan.render_pro_tab(conn, _pro_user)
    except Exception as _pe:
        st.error(f"Could not load Running Rivals Pro: {_pe}")
