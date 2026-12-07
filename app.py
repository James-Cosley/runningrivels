import hashlib
import math
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
import libsql_experimental as libsql
import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="Running Rivals | VDOT, Splits, Streaks & XC Leaderboards",
    page_icon="🏃",
    layout="wide",
)


# ---------------------------------------------------------
# Database & Schema Migration Helpers
# ---------------------------------------------------------
def get_db():
    url = os.environ.get("TURSO_DATABASE_URL", "")
    token = os.environ.get("TURSO_AUTH_TOKEN", "")
    if url and token:
        conn = libsql.connect("runningrivels.db", sync_url=url, auth_token=token)
        conn.sync()
        return conn
    return libsql.connect("runningrivels.db")


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            team TEXT DEFAULT '',
            pr_1600 TEXT DEFAULT '',
            pr_3200 TEXT DEFAULT '',
            pr_5k TEXT DEFAULT '',
            rival TEXT DEFAULT '',
            weekly_goal REAL DEFAULT 25.0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            run_date TEXT NOT NULL,
            miles REAL NOT NULL,
            minutes REAL NOT NULL,
            notes TEXT DEFAULT '',
            shoe TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS nudges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender TEXT NOT NULL,
            receiver TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS shoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            shoe_name TEXT NOT NULL,
            initial_miles REAL DEFAULT 0.0
        )
    """)
    # Safe column migrations for existing databases
    for alter_sql in [
        "ALTER TABLE users ADD COLUMN weekly_goal REAL DEFAULT 25.0",
        "ALTER TABLE runs ADD COLUMN shoe TEXT DEFAULT ''",
    ]:
        try:
            cur.execute(alter_sql)
        except Exception:
            pass

    conn.commit()
    if hasattr(conn, "sync"):
        conn.sync()


def hash_password(pw: str) -> str:
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()


def make_watch_token(username: str) -> str:
    secret = os.environ.get("TURSO_AUTH_TOKEN", "runningrivels-secret-salt")
    raw = f"{username.strip().lower()}:{secret}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def calculate_streak(dates_list) -> int:
    if not dates_list:
        return 0
    unique_days = sorted({datetime.strptime(str(d)[:10], "%Y-%m-%d").date() for d in dates_list}, reverse=True)
    today = datetime.now().date()
    if unique_days[0] < today - timedelta(days=1):
        return 0
    streak = 1
    for i in range(1, len(unique_days)):
        if unique_days[i - 1] - unique_days[i] == timedelta(days=1):
            streak += 1
        else:
            break
    return streak


def parse_time_to_seconds(time_str: str):
    if not time_str or ":" not in str(time_str):
        return None
    try:
        parts = [float(p) for p in str(time_str).strip().split(":")]
        if len(parts) == 2:
            return parts[0] * 60.0 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600.0 + parts[1] * 60.0 + parts[2]
    except ValueError:
        return None
    return None


def format_seconds_to_pace(sec: float, include_hundredths: bool = False) -> str:
    if sec <= 0:
        return "0:00"
    mins = int(sec // 60)
    rem = sec % 60
    if include_hundredths:
        return f"{mins}:{rem:05.2f}" if mins > 0 else f"{rem:.2f}s"
    whole_sec = int(round(rem))
    if whole_sec == 60:
        mins += 1
        whole_sec = 0
    return f"{mins}:{whole_sec:02d}"


# ---------------------------------------------------------
# Jack Daniels VDOT Formula Engine
# ---------------------------------------------------------
def compute_vdot(distance_meters: float, time_seconds: float) -> float:
    t_min = time_seconds / 60.0
    v = distance_meters / t_min
    vo2 = -4.60 + 0.182258 * v + 0.000104 * (v ** 2)
    pct_max = 0.8 + 0.1894393 * math.exp(-0.012778 * t_min) + 0.2989558 * math.exp(-0.1932605 * t_min)
    return vo2 / pct_max


def predict_race_seconds_from_vdot(vdot: float, target_meters: float) -> float:
    low, high = 1.0, 240.0
    for _ in range(45):
        mid = (low + high) / 2.0
        est_vdot = compute_vdot(target_meters, mid * 60.0)
        if est_vdot > vdot:
            low = mid
        else:
            high = mid
    return ((low + high) / 2.0) * 60.0


def pace_per_mile_from_vo2_fraction(vdot: float, fraction: float) -> float:
    target_vo2 = vdot * fraction
    # Invert VO2 = -4.60 + 0.182258*v + 0.000104*v^2
    a = 0.000104
    b = 0.182258
    c = -4.60 - target_vo2
    disc = max(b * b - 4 * a * c, 0.0)
    v_m_per_min = (-b + math.sqrt(disc)) / (2 * a)
    meters_per_sec = v_m_per_min / 60.0
    return 1609.344 / meters_per_sec


# ---------------------------------------------------------
# GPX File Parser with Mile Splits & 200m Home Privacy Trim
# ---------------------------------------------------------
def haversine_meters(lat1, lon1, lat2, lon2) -> float:
    r_lat1, r_lon1 = map(math.radians, (lat1, lon1))
    r_lat2, r_lon2 = map(math.radians, (lat2, lon2))
    dlat = r_lat2 - r_lat1
    dlon = r_lon2 - r_lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(r_lat1) * math.cos(r_lat2) * math.sin(dlon / 2) ** 2
    return 6371000.0 * 2.0 * math.asin(math.sqrt(a))


def parse_gpx_file(uploaded_file):
    uploaded_file.seek(0)
    tree = ET.parse(uploaded_file)
    root = tree.getroot()

    ns = {"gpx": "http://www.topografix.com/GPX/1/1"}
    trkpts = root.findall(".//gpx:trkpt", ns)
    if not trkpts:
        trkpts = root.findall(".//{*}trkpt")

    if len(trkpts) < 2:
        return None

    points = []
    for pt in trkpts:
        lat = float(pt.attrib["lat"])
        lon = float(pt.attrib["lon"])
        ts = None
        time_el = pt.find("gpx:time", ns)
        if time_el is None:
            time_el = pt.find("{*}time")
        if time_el is not None and time_el.text:
            clean_ts = time_el.text.replace("Z", "+00:00")
            try:
                ts = datetime.fromisoformat(clean_ts)
            except ValueError:
                pass
        points.append((lat, lon, ts))

    cum_distances = [0.0]
    total_meters = 0.0
    mile_splits = []
    current_mile = 1
    mile_start_time = points[0][2]

    for i in range(1, len(points)):
        seg_m = haversine_meters(points[i - 1][0], points[i - 1][1], points[i][0], points[i][1])
        total_meters += seg_m
        cum_distances.append(total_meters)

        if total_meters >= current_mile * 1609.344:
            pt_ts = points[i][2]
            if mile_start_time and pt_ts:
                split_sec = (pt_ts - mile_start_time).total_seconds()
                mile_splits.append({
                    "Mile": f"Mile {current_mile}",
                    "Split Pace": f"{format_seconds_to_pace(split_sec)} /mi",
                    "Cumulative": format_seconds_to_pace((pt_ts - points[0][2]).total_seconds()),
                })
                mile_start_time = pt_ts
            else:
                mile_splits.append({
                    "Mile": f"Mile {current_mile}",
                    "Split Pace": "No timestamps",
                    "Cumulative": "-",
                })
            current_mile += 1

    # Partial final mile split if > 0.15 miles remaining
    rem_meters = total_meters - (current_mile - 1) * 1609.344
    if rem_meters > 240 and points[-1][2] and mile_start_time:
        rem_miles = rem_meters / 1609.344
        rem_sec = (points[-1][2] - mile_start_time).total_seconds()
        pace_sec = rem_sec / rem_miles
        mile_splits.append({
            "Mile": f"Final {rem_miles:.2f} mi",
            "Split Pace": f"{format_seconds_to_pace(pace_sec)} /mi",
            "Cumulative": format_seconds_to_pace((points[-1][2] - points[0][2]).total_seconds()),
        })

    miles = round(total_meters / 1609.344, 2)

    valid_ts = [p[2] for p in points if p[2] is not None]
    if len(valid_ts) >= 2:
        elapsed_seconds = (valid_ts[-1] - valid_ts[0]).total_seconds()
        minutes = round(max(elapsed_seconds / 60.0, 0.1), 1)
        run_date = valid_ts[0].date()
    else:
        minutes = 0.0
        run_date = datetime.now().date()

    # Privacy trim: strip first 200m and last 200m from displayed map coordinates
    trimmed_coords = [
        (points[i][0], points[i][1])
        for i in range(len(points))
        if 200.0 <= cum_distances[i] <= max(total_meters - 200.0, 200.0)
    ]
    if len(trimmed_coords) < 2:
        trimmed_coords = [(p[0], p[1]) for p in points]

    name_el = root.find(".//gpx:trk/gpx:name", ns) or root.find(".//{*}trk/{*}name")
    title = name_el.text.strip() if (name_el is not None and name_el.text) else "Watch Workout"

    return {
        "miles": miles,
        "minutes": minutes,
        "date": run_date,
        "title": title,
        "map_df": pd.DataFrame(trimmed_coords, columns=["lat", "lon"]),
        "splits_df": pd.DataFrame(mile_splits),
    }


# ---------------------------------------------------------
# Reusable Help Popover Center
# ---------------------------------------------------------
def render_help_center(webhook_url: str = ""):
    with st.popover("❓ Help & Watch Setup", use_container_width=False):
        st.markdown("### Running Rivals Help Center")
        h_watch, h_shortcut, h_garmin, h_vdot = st.tabs([
            "⌚ Apple Watch",
            "📱 Free Shortcut",
            "🏃 Garmin/Strava",
            "📈 VDOT & XC",
        ])

        with h_watch:
            st.markdown("**Automatic Sync via Health Auto Export**")
            st.markdown(
                "1. Copy your personal **Webhook Sync URL** on the **Log / Import Run** tab.\n"
                "2. Install **Health Auto Export** on iPhone and grant **Workouts** read permission.\n"
                "3. Open **Automations → + → REST API** and set:\n"
                "   - **URL:** Your personal Webhook URL\n"
                "   - **Method:** `POST`\n"
                "   - **Data Type:** `Workouts`\n"
                "   - **Export Format:** `JSON` (**Version `v2`**)\n"
                "   - **Date Range:** `Today` or `Since Last Sync`\n"
                "4. Tap **Manual Export** once to test."
            )
            if webhook_url:
                st.code(webhook_url, language="text")

        with h_shortcut:
            st.markdown("**100% Free iOS Apple Shortcut Auto-Sync**")
            st.markdown(
                "1. Open the built-in **Shortcuts** app on iPhone → tap **+**.\n"
                "2. Add **Find Health Samples**: Type = `Workouts`, Sort = `Start Date (Latest First)`, Limit = `1`.\n"
                "3. Add **Get Contents of URL**:\n"
                "   - **URL:** Paste your Webhook URL\n"
                "   - **Method:** `POST` | **Request Body:** `JSON`\n"
                "   - Keys: `miles` (Distance), `minutes` (Duration), `date` (Start Date `YYYY-MM-DD`).\n"
                "4. In **Automation**, trigger this shortcut whenever the **Fitness** app closes."
            )

        with h_garmin:
            st.markdown("**Import `.GPX` Workouts with Mile Splits**")
            st.markdown(
                "- **Garmin Connect:** Open run → **⚙️ Gear Icon** → **Export to GPX**.\n"
                "- **Strava:** Open run → **`•••` menu** → **Export GPX**.\n"
                "- **Privacy Built-In:** Route previews automatically trim the first and last **200 meters** so your home address stays hidden."
            )

        with h_vdot:
            st.markdown("**VDOT Training Zones & XC Dual Meets**")
            st.markdown(
                "- **Easy (E):** Conversational recovery & daily mileage (`62–70%` VDOT).\n"
                "- **Threshold (T):** Comfortably hard tempo pace (`~88%` VDOT).\n"
                "- **Interval (I):** 3–5 min VO2max repeats (`~98–100%` VDOT).\n"
                "- **Repetition (R):** Fast 200m–400m economy reps (`~105%` VDOT).\n"
                "- **XC Virtual Dual Meet:** Scores top 5 runners per Team Crew (`1+2+3+4+5`, lowest score wins)."
            )


# ---------------------------------------------------------
# Track Splits & VDOT Training Calculator
# ---------------------------------------------------------
def render_splits_and_vdot_tools(default_5k_pr: str = "18:30"):
    sub_splits, sub_vdot = st.tabs([
        "⏱️ Track Lap Splits",
        "📈 VDOT Race Predictor & Workout Builder",
    ])

    with sub_splits:
        c1, c2 = st.columns(2)
        with c1:
            distance_choice = st.selectbox(
                "Race Distance",
                ["800m", "1600m (1 Mile)", "3200m (2 Mile)", "5000m (5K)", "10000m (10K)"],
                index=1,
            )
        with c2:
            goal_time_str = st.text_input("Goal Time (MM:SS)", value="5:00")

        dist_meters_map = {
            "800m": 800,
            "1600m (1 Mile)": 1600,
            "3200m (2 Mile)": 3200,
            "5000m (5K)": 5000,
            "10000m (10K)": 10000,
        }
        total_meters = dist_meters_map[distance_choice]
        total_seconds = parse_time_to_seconds(goal_time_str)

        if not total_seconds or total_seconds <= 0:
            st.warning("Enter your goal time as MM:SS (for example, 4:45 or 17:30).")
        else:
            sec_per_meter = total_seconds / total_meters
            lap_400_sec = sec_per_meter * 400
            lap_200_sec = sec_per_meter * 200
            mile_pace_sec = sec_per_meter * 1609.344

            m1, m2, m3 = st.columns(3)
            m1.metric("200m Split", format_seconds_to_pace(lap_200_sec, True))
            m2.metric("400m Lap Split", format_seconds_to_pace(lap_400_sec, True))
            m3.metric("Mile Pace", format_seconds_to_pace(mile_pace_sec, True))

            laps = int(total_meters // 400)
            if laps > 0:
                rows = [
                    {
                        "Lap": f"Lap {lap} ({lap * 400}m)",
                        "Lap Split": format_seconds_to_pace(lap_400_sec, True),
                        "Cumulative Time": format_seconds_to_pace(lap * lap_400_sec, True),
                    }
                    for lap in range(1, laps + 1)
                ]
                st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    with sub_vdot:
        vc1, vc2 = st.columns(2)
        with vc1:
            ref_dist_label = st.selectbox(
                "Recent Race Distance",
                ["1600m", "3200m", "5K (5000m)", "10K (10000m)"],
                index=2,
            )
        with vc2:
            ref_time_input = st.text_input(
                "Recent Race Time (MM:SS)",
                value=default_5k_pr if default_5k_pr else "18:30",
            )

        ref_meters_map = {
            "1600m": 1600.0,
            "3200m": 3200.0,
            "5K (5000m)": 5000.0,
            "10K (10000m)": 10000.0,
        }
        ref_sec = parse_time_to_seconds(ref_time_input)
        if not ref_sec or ref_sec < 180:
            st.warning("Enter a valid race time (e.g., 4:45 for 1600m or 18:30 for 5K).")
        else:
            vdot_score = compute_vdot(ref_meters_map[ref_dist_label], ref_sec)
            st.metric("🎯 Your Current VDOT Fitness Score", f"{vdot_score:.1f}")

            easy_slow = pace_per_mile_from_vo2_fraction(vdot_score, 0.62)
            easy_fast = pace_per_mile_from_vo2_fraction(vdot_score, 0.70)
            thresh_pace = pace_per_mile_from_vo2_fraction(vdot_score, 0.88)
            interval_pace = pace_per_mile_from_vo2_fraction(vdot_score, 0.98)
            rep_pace = pace_per_mile_from_vo2_fraction(vdot_score, 1.05)

            p_col, r_col = st.columns(2)
            with p_col:
                st.markdown("**🔥 Prescribed Training Paces (per Mile)**")
                paces_df = pd.DataFrame([
                    {"Zone": "Easy (E) — Daily & Long Runs", "Target Pace": f"{format_seconds_to_pace(easy_fast)} – {format_seconds_to_pace(easy_slow)} /mi"},
                    {"Zone": "Threshold (T) — Tempo Runs", "Target Pace": f"{format_seconds_to_pace(thresh_pace)} /mi"},
                    {"Zone": "Interval (I) — VO2max Repeats", "Target Pace": f"{format_seconds_to_pace(interval_pace)} /mi ({format_seconds_to_pace(interval_pace / 4.023, True)} /400m)"},
                    {"Zone": "Repetition (R) — Speed & Form", "Target Pace": f"{format_seconds_to_pace(rep_pace)} /mi ({format_seconds_to_pace(rep_pace / 8.046, True)} /200m)"},
                ])
                st.dataframe(paces_df, use_container_width=True, hide_index=True)

            with r_col:
                st.markdown("**🏅 Equivalent Race Predictions**")
                eq_rows = []
                for label, dist_m in [("800m", 800.0), ("1600m", 1600.0), ("3200m", 3200.0), ("5K", 5000.0), ("10K", 10000.0)]:
                    pred_s = predict_race_seconds_from_vdot(vdot_score, dist_m)
                    eq_rows.append({"Distance": label, "Predicted Time": format_seconds_to_pace(pred_s)})
                st.dataframe(pd.DataFrame(eq_rows), use_container_width=True, hide_index=True)

            workout_type = st.selectbox(
                "Generate Custom Track Session",
                [
                    "VO2max 800m Repeats (6 × 800m)",
                    "Lactate Threshold Cruise Miles (4 × 1600m)",
                    "Speed Economy 200m Repeats (8 × 200m)",
                ],
            )
            if "800m" in workout_type:
                rep_800 = (interval_pace / 1609.344) * 800.0
                st.info(f"**Workout:** 2 mi Easy warm-up → **6 × 800m @ {format_seconds_to_pace(rep_800, True)}** (2:00 jog rest) → 1.5 mi Easy cool-down.")
            elif "1600m" in workout_type:
                st.info(f"**Workout:** 2 mi Easy warm-up → **4 × 1 Mile @ {format_seconds_to_pace(thresh_pace)}** (1:00 standing/jog rest) → 1.5 mi Easy cool-down.")
            else:
                rep_200 = (rep_pace / 1609.344) * 200.0
                st.info(f"**Workout:** 2 mi Easy warm-up + drills → **8 × 200m @ {format_seconds_to_pace(rep_200, True)}** (200m walk/jog recovery) → 1.5 mi Easy cool-down.")


# ---------------------------------------------------------
# App Initialization & Session State
# ---------------------------------------------------------
init_db()

if "user" not in st.session_state:
    st.session_state["user"] = None

st.markdown(
    """
    <style>
    .stApp { background-color: #0b132b; color: #f8fafc; }
    </style>
    """,
    unsafe_allow_html=True,
)

hdr_left, hdr_right = st.columns([4, 1.3])
with hdr_left:
    st.title("🏃 RUNNING RIVALS")
    st.caption("Free VDOT Paces • Mile-by-Mile GPX Splits • Shoe Tracker • XC Virtual Dual Meets")
with hdr_right:
    st.write("")
    active_webhook = ""
    if st.session_state["user"]:
        u_curr = st.session_state["user"]
        active_webhook = f"https://runningrivels.com/webhook/watch?user={u_curr}&token={make_watch_token(u_curr)}"
    render_help_center(active_webhook)

# ---------------------------------------------------------
# Logged-Out Landing View
# ---------------------------------------------------------
if not st.session_state["user"]:
    left_col, right_col = st.columns([1.05, 1.15])

    with left_col:
        tab_login, tab_signup = st.tabs(["Sign In", "Create Free Account"])

        with tab_login:
            with st.form("login_form"):
                u_in = st.text_input("Username")
                p_in = st.text_input("Password", type="password")
                if st.form_submit_button("Sign In"):
                    conn = get_db()
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT username FROM users WHERE username = ? AND password_hash = ?",
                        (u_in.strip(), hash_password(p_in)),
                    )
                    row = cur.fetchone()
                    if row:
                        st.session_state["user"] = row[0]
                        st.rerun()
                    else:
                        st.error("Invalid username or password.")

        with tab_signup:
            with st.form("signup_form"):
                new_u = st.text_input("Choose a Username")
                new_p = st.text_input("Choose a Password", type="password")
                new_team = st.text_input("Team / School Crew (optional)", placeholder="e.g., Ramona XC")
                if st.form_submit_button("Create Account"):
                    if not new_u.strip() or not new_p:
                        st.error("Username and password are required.")
                    else:
                        conn = get_db()
                        cur = conn.cursor()
                        cur.execute("SELECT username FROM users WHERE username = ?", (new_u.strip(),))
                        if cur.fetchone():
                            st.error("That username is already taken.")
                        else:
                            cur.execute(
                                "INSERT INTO users (username, password_hash, team) VALUES (?, ?, ?)",
                                (new_u.strip(), hash_password(new_p), new_team.strip()),
                            )
                            conn.commit()
                            if hasattr(conn, "sync"):
                                conn.sync()
                            st.session_state["user"] = new_u.strip()
                            st.rerun()

        st.divider()
        st.subheader("🔥 Live Community Mileage Leaders")
        conn = get_db()
        cur = conn.cursor()
        cur.execute("""
            SELECT u.username, u.team, COALESCE(SUM(r.miles), 0) as total_miles, COUNT(r.id) as run_count
            FROM users u
            LEFT JOIN runs r ON u.username = r.username
            GROUP BY u.username, u.team
            ORDER BY total_miles DESC
            LIMIT 10
        """)
        leaders = cur.fetchall()
        if leaders:
            df_lead = pd.DataFrame(leaders, columns=["Runner", "Crew", "Total Miles", "Runs"])
            df_lead["Total Miles"] = df_lead["Total Miles"].round(1)
            st.dataframe(df_lead, use_container_width=True, hide_index=True)
        else:
            st.info("Create an account to claim #1 on the mileage leaderboard.")

    with right_col:
        render_splits_and_vdot_tools()

    with st.expander("Privacy Policy & Terms"):
        st.write(
            "Running Rivals stores your username, logged workout mileage, and optional race PRs "
            "to power team leaderboards and running streak tracking. Google AdSense may use cookies "
            "to serve relevant ads."
        )
    st.stop()


# ---------------------------------------------------------
# Logged-In Dashboard
# ---------------------------------------------------------
username = st.session_state["user"]
conn = get_db()
cur = conn.cursor()

cur.execute("SELECT team, pr_1600, pr_3200, pr_5k, rival, weekly_goal FROM users WHERE username = ?", (username,))
user_profile = cur.fetchone() or ("", "", "", "", "", 25.0)
user_team, pr_1600, pr_3200, pr_5k, user_rival, weekly_goal = user_profile
weekly_goal = float(weekly_goal) if weekly_goal else 25.0

cur.execute(
    "SELECT id, run_date, miles, minutes, notes, shoe FROM runs WHERE username = ? ORDER BY run_date DESC, id DESC",
    (username,),
)
my_runs = cur.fetchall()

cur.execute("SELECT id, shoe_name, initial_miles FROM shoes WHERE username = ?", (username,))
my_shoes = cur.fetchall()

streak_days = calculate_streak([r[1] for r in my_runs])
total_miles = round(sum(float(r[2]) for r in my_runs), 1)

# Calculate current Monday-to-Sunday weekly mileage
today_dt = datetime.now().date()
week_start = today_dt - timedelta(days=today_dt.weekday())
week_miles = round(
    sum(
        float(r[2])
        for r in my_runs
        if datetime.strptime(str(r[1])[:10], "%Y-%m-%d").date() >= week_start
    ),
    1,
)

top_l, top_r = st.columns([4, 1])
with top_l:
    st.markdown(f"### Welcome back, **{username}** {f'({user_team})' if user_team else ''}")
with top_r:
    if st.button("Sign Out"):
        st.session_state["user"] = None
        st.rerun()

k1, k2, k3, k4 = st.columns(4)
k1.metric("🔥 Current Streak", f"{streak_days} days")
k2.metric("📅 This Week", f"{week_miles} / {weekly_goal:.0f} mi")
k3.metric("🛣️ Lifetime Miles", f"{total_miles} mi")
k4.metric("⚔️ Locked Rival", user_rival if user_rival else "None set")

prog_pct = min(week_miles / max(weekly_goal, 1.0), 1.0)
st.progress(prog_pct, text=f"Weekly Mileage Goal Progress: {int(prog_pct * 100)}%")

tab_log, tab_board, tab_rival, tab_gear, tab_calc = st.tabs([
    "⌚ Log / Import Run",
    "🏆 Leaderboard & XC Dual Meet",
    "⚔️ Head-to-Head Rival",
    "👟 Shoes, PRs & Goals",
    "📈 VDOT & Track Splits",
])

# ---------------------------------------------------------
# Tab 1: Log Run + Garmin / Apple Watch GPX Mile Splits & Webhook
# ---------------------------------------------------------
with tab_log:
    col_import, col_form = st.columns([1.05, 1])

    default_miles = 3.0
    default_minutes = 24.0
    default_date = datetime.now().date()
    default_notes = ""

    with col_import:
        st.subheader("⌚ Import Watch Workout (.GPX)")
        gpx_file = st.file_uploader(
            "Upload a .GPX export from Garmin Connect, Apple Watch, or Strava",
            type=["gpx"],
            key="gpx_uploader",
        )
        if gpx_file is not None:
            parsed = parse_gpx_file(gpx_file)
            if parsed:
                default_miles = parsed["miles"]
                default_minutes = parsed["minutes"] if parsed["minutes"] > 0 else 24.0
                default_date = parsed["date"]
                default_notes = f"Watch GPX: {parsed['title']}"
                st.success(f"Loaded {parsed['miles']} mi in {parsed['minutes']} min ({parsed['date']})")

                if not parsed["splits_df"].empty:
                    st.markdown("**⏱️ Mile-by-Mile Splits (Free)**")
                    st.dataframe(parsed["splits_df"], use_container_width=True, hide_index=True)

                if not parsed["map_df"].empty:
                    st.caption("Route preview (first & last 200m trimmed for home privacy):")
                    st.map(parsed["map_df"], zoom=13)
            else:
                st.error("Could not find valid GPS trackpoints in that .GPX file.")

        with st.expander("📲 Automatic Apple Watch / Shortcut Sync URL"):
            watch_token = make_watch_token(username)
            webhook_url = f"https://runningrivels.com/webhook/watch?user={username}&token={watch_token}"
            st.caption("Paste this personal URL into Health Auto Export (iOS) or your Apple Shortcut:")
            st.code(webhook_url, language="text")

    with col_form:
        st.subheader("📝 Save Run to Streak")
        shoe_options = ["None"] + [s[1] for s in my_shoes]
        with st.form("log_run_form"):
            run_date = st.date_input("Run Date", value=default_date)
            miles = st.number_input("Distance (miles)", min_value=0.1, max_value=100.0, value=float(default_miles), step=0.01)
            minutes = st.number_input("Duration (minutes)", min_value=1.0, max_value=1000.0, value=float(default_minutes), step=0.1)
            selected_shoe = st.selectbox("Running Shoe (optional)", shoe_options)
            notes = st.text_input("Workout Notes", value=default_notes, placeholder="e.g., 6x800m repeats or easy recovery")
            if st.form_submit_button("Save Run"):
                shoe_val = "" if selected_shoe == "None" else selected_shoe
                cur.execute(
                    "INSERT INTO runs (username, run_date, miles, minutes, notes, shoe) VALUES (?, ?, ?, ?, ?, ?)",
                    (username, str(run_date), float(miles), float(minutes), notes.strip(), shoe_val),
                )
                conn.commit()
                if hasattr(conn, "sync"):
                    conn.sync()
                st.success("Run saved to your streak!")
                st.rerun()

    if my_runs:
        st.divider()
        st.subheader("📊 Mileage Chart & Manage Recent Runs")
        df_runs = pd.DataFrame(my_runs, columns=["ID", "Date", "Miles", "Minutes", "Notes", "Shoe"])
        df_runs["Pace"] = df_runs.apply(
            lambda r: f"{format_seconds_to_pace((r['Minutes'] * 60.0) / max(r['Miles'], 0.01))} /mi",
            axis=1,
        )
        st.bar_chart(df_runs.groupby("Date")["Miles"].sum())
        st.dataframe(
            df_runs[["Date", "Miles", "Minutes", "Pace", "Shoe", "Notes"]],
            use_container_width=True,
            hide_index=True,
        )

        with st.expander("🗑️ Delete an Accidental or Duplicate Run"):
            del_choices = {
                f"#{r[0]} — {r[1]} | {r[2]} mi in {r[3]} min ({r[4] or 'No notes'})": r[0]
                for r in my_runs
            }
            chosen_del = st.selectbox("Select run to remove", list(del_choices.keys()))
            if st.button("Delete Selected Run"):
                cur.execute("DELETE FROM runs WHERE id = ? AND username = ?", (del_choices[chosen_del], username))
                conn.commit()
                if hasattr(conn, "sync"):
                    conn.sync()
                st.success("Run removed.")
                st.rerun()

# ---------------------------------------------------------
# Tab 2: Leaderboard & 5-Runner XC Virtual Dual Meet Simulator
# ---------------------------------------------------------
with tab_board:
    b_col, xc_col = st.columns([1.2, 1])

    with b_col:
        st.subheader("🏆 Mileage & Streak Leaderboard")
        crew_filter = st.selectbox("Filter by Team Crew", ["All Runners", "My Team Crew Only"])

        if crew_filter == "My Team Crew Only" and user_team:
            cur.execute("SELECT username, team FROM users WHERE team = ?", (user_team,))
        else:
            cur.execute("SELECT username, team FROM users")
        all_users = cur.fetchall()

        board_rows = []
        for u_name, u_tm in all_users:
            cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (u_name,))
            u_runs = cur.fetchall()
            u_miles = round(sum(float(x[1]) for x in u_runs), 1)
            u_streak = calculate_streak([x[0] for x in u_runs])
            board_rows.append({
                "Runner": u_name,
                "Team Crew": u_tm or "Independent",
                "Streak": f"{u_streak}d",
                "Total Miles": u_miles,
                "Runs": len(u_runs),
            })

        df_board = pd.DataFrame(board_rows).sort_values(by=["Total Miles"], ascending=False)
        st.dataframe(df_board, use_container_width=True, hide_index=True)

    with xc_col:
        st.subheader("🎽 XC 5-Runner Virtual Dual Meet")
        st.caption("Compares top 5 runners per Team Crew using official 5K PR displacement scoring (lowest score wins).")
        cur.execute("SELECT DISTINCT team FROM users WHERE team != ''")
        teams_list = [t[0] for t in cur.fetchall()]

        if len(teams_list) >= 2:
            t1 = st.selectbox("Home Team Crew", teams_list, index=0)
            t2 = st.selectbox("Visiting Team Crew", teams_list, index=1)

            def get_crew_5k_runners(tm_name):
                cur.execute("SELECT username, pr_5k FROM users WHERE team = ?", (tm_name,))
                valid = []
                for rn, p5 in cur.fetchall():
                    sec = parse_time_to_seconds(p5)
                    if sec and sec > 600:
                        valid.append((rn, tm_name, sec, p5))
                return sorted(valid, key=lambda x: x[2])[:5]

            r_t1 = get_crew_5k_runners(t1)
            r_t2 = get_crew_5k_runners(t2)

            if r_t1 and r_t2:
                combined = sorted(r_t1 + r_t2, key=lambda x: x[2])
                score_1, score_2 = 0, 0
                meet_rows = []
                for place, (rn, tm, sec, p5_str) in enumerate(combined, start=1):
                    if tm == t1:
                        score_1 += place
                    else:
                        score_2 += place
                    meet_rows.append({"Place": f"#{place}", "Runner": rn, "Crew": tm, "5K PR": p5_str})

                s1_col, s2_col = st.columns(2)
                s1_col.metric(f"{t1} Score", f"{score_1} pts")
                s2_col.metric(f"{t2} Score", f"{score_2} pts")
                st.dataframe(pd.DataFrame(meet_rows), use_container_width=True, hide_index=True)
            else:
                st.info("Both crews need at least one runner with a saved 5K PR in **Shoes, PRs & Goals**.")
        else:
            st.info("Once two different Team Crews join and enter 5K PRs, run a live cross country dual meet here!")

# ---------------------------------------------------------
# Tab 3: Head-to-Head Rival & Nudges
# ---------------------------------------------------------
with tab_rival:
    st.subheader("⚔️ Head-to-Head Rival Matchup")
    cur.execute("SELECT username FROM users WHERE username != ?", (username,))
    other_runners = [r[0] for r in cur.fetchall()]

    if other_runners:
        default_idx = other_runners.index(user_rival) if user_rival in other_runners else 0
        chosen_rival = st.selectbox("Select Your Rival", other_runners, index=default_idx)
        if st.button("Lock In Rival"):
            cur.execute("UPDATE users SET rival = ? WHERE username = ?", (chosen_rival, username))
            conn.commit()
            if hasattr(conn, "sync"):
                conn.sync()
            st.success(f"Locked in {chosen_rival} as your rival!")
            st.rerun()

        cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (chosen_rival,))
        r_runs = cur.fetchall()
        r_miles = round(sum(float(x[1]) for x in r_runs), 1)
        r_streak = calculate_streak([x[0] for x in r_runs])

        c_me, c_them = st.columns(2)
        with c_me:
            st.info(f"**{username} (You)**\n\n- Total Miles: **{total_miles} mi**\n- Active Streak: **{streak_days} days**")
        with c_them:
            st.warning(f"**{chosen_rival} (Rival)**\n\n- Total Miles: **{r_miles} mi**\n- Active Streak: **{r_streak} days**")

        with st.form("nudge_form"):
            nudge_msg = st.text_input("Send a Rival Nudge", value=f"Just logged my miles—your move, {chosen_rival}!")
            if st.form_submit_button("Send Nudge"):
                cur.execute(
                    "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                    (username, chosen_rival, nudge_msg.strip(), datetime.now().strftime("%Y-%m-%d %H:%M")),
                )
                conn.commit()
                if hasattr(conn, "sync"):
                    conn.sync()
                st.success(f"Nudge sent to {chosen_rival}!")
    else:
        st.info("Invite a teammate to create an account so you can lock them in as your rival.")

    cur.execute(
        "SELECT sender, message, created_at FROM nudges WHERE receiver = ? ORDER BY id DESC LIMIT 10",
        (username,),
    )
    incoming_nudges = cur.fetchall()
    if incoming_nudges:
        st.divider()
        st.subheader("📩 Incoming Rival Nudges")
        for sender, msg, ts in incoming_nudges:
            st.write(f"**{sender}** ({ts}): _{msg}_")

# ---------------------------------------------------------
# Tab 4: Running Shoe Mileage Tracker, PR Trophy Case & Weekly Goal
# ---------------------------------------------------------
with tab_gear:
    g_left, g_right = st.columns(2)

    with g_left:
        st.subheader("🥇 Personal Records, Crew & Weekly Goal")
        with st.form("pr_form"):
            t_in = st.text_input("Team / School Crew", value=user_team)
            wg_in = st.number_input("Weekly Mileage Goal (miles)", min_value=1.0, max_value=200.0, value=weekly_goal, step=1.0)
            p16 = st.text_input("1600m PR", value=pr_1600, placeholder="e.g., 4:38")
            p32 = st.text_input("3200m PR", value=pr_3200, placeholder="e.g., 10:05")
            p5k = st.text_input("5K XC PR", value=pr_5k, placeholder="e.g., 16:42")
            if st.form_submit_button("Save Profile, PRs & Goal"):
                cur.execute(
                    "UPDATE users SET team = ?, weekly_goal = ?, pr_1600 = ?, pr_3200 = ?, pr_5k = ? WHERE username = ?",
                    (t_in.strip(), float(wg_in), p16.strip(), p32.strip(), p5k.strip(), username),
                )
                conn.commit()
                if hasattr(conn, "sync"):
                    conn.sync()
                st.success("Profile, PRs, and weekly goal updated!")
                st.rerun()

    with g_right:
        st.subheader("👟 Running Shoe Mileage Tracker (400-Mi Alert)")
        with st.form("add_shoe_form"):
            s_name = st.text_input("Add New Shoe Pair", placeholder="e.g., Nike Pegasus 41 or Hoka Mach 6")
            s_init = st.number_input("Starting Miles Already on Shoe", min_value=0.0, max_value=1000.0, value=0.0, step=5.0)
            if st.form_submit_button("Add Shoe"):
                if s_name.strip():
                    cur.execute(
                        "INSERT INTO shoes (username, shoe_name, initial_miles) VALUES (?, ?, ?)",
                        (username, s_name.strip(), float(s_init)),
                    )
                    conn.commit()
                    if hasattr(conn, "sync"):
                        conn.sync()
                    st.success(f"Added {s_name.strip()}!")
                    st.rerun()

        if my_shoes:
            for s_id, s_nm, s_ini in my_shoes:
                logged_on_shoe = sum(float(r[2]) for r in my_runs if r[5] == s_nm)
                total_shoe_mi = round(float(s_ini) + logged_on_shoe, 1)
                status_tag = "⚠️ Replace Soon (400+ mi)" if total_shoe_mi >= 400.0 else "✅ Healthy Cushion"
                st.write(f"**{s_nm}** — `{total_shoe_mi} / 400 mi` ({status_tag})")
                st.progress(min(total_shoe_mi / 400.0, 1.0))
        else:
            st.info("Add your daily trainers above, then pick them when logging a run to track shoe wear.")

# ---------------------------------------------------------
# Tab 5: VDOT Race Predictor & Track Splits Calculator
# ---------------------------------------------------------
with tab_calc:
    render_splits_and_vdot_tools(default_5k_pr=pr_5k if pr_5k else "18:30")
