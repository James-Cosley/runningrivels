import hashlib
import math
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
import libsql_experimental as libsql
import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="Running Rivals | Track Splits, Streaks & Leaderboards",
    page_icon="🏃",
    layout="wide",
)


# ---------------------------------------------------------
# Database & Auth Helpers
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
            rival TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            run_date TEXT NOT NULL,
            miles REAL NOT NULL,
            minutes REAL NOT NULL,
            notes TEXT DEFAULT ''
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


# ---------------------------------------------------------
# Reusable Help Popover Center
# ---------------------------------------------------------
def render_help_center(webhook_url: str = ""):
    with st.popover("❓ Help & Watch Setup", use_container_width=False):
        st.markdown("### Running Rivals Help Center")
        h_watch, h_garmin, h_app = st.tabs([
            "⌚ Apple Watch",
            "🏃 Garmin & Strava",
            "🔥 Streaks & Rivals",
        ])

        with h_watch:
            st.markdown("**Option A: Automatic Sync (Health Auto Export App)**")
            st.markdown(
                "1. Open **Log / Import Run** and copy your personal **Webhook Sync URL**.\n"
                "2. Install **Health Auto Export** on your iPhone and allow **Workouts** read access.\n"
                "3. Go to **Automations → + → REST API** and enter:\n"
                "   - **URL:** Paste your personal Webhook URL\n"
                "   - **Method:** `POST`\n"
                "   - **Data Type:** `Workouts`\n"
                "   - **Export Format:** `JSON` (**Version `v2`**)\n"
                "   - **Date Range:** `Today` or `Since Last Sync`\n"
                "4. Tap **Manual Export** to test—your run appears in Running Rivals automatically."
            )
            if webhook_url:
                st.caption("Your Personal Webhook URL:")
                st.code(webhook_url, language="text")
            st.markdown("**Option B: Free `.GPX` File Export**")
            st.markdown(
                "Use a free iOS export app (such as **HealthFit** or **RunGap**) to save any Apple Watch "
                "run as a `.gpx` file, then drop it into **Import Watch Workout (.GPX)**."
            )

        with h_garmin:
            st.markdown("**Import from Garmin Connect**")
            st.markdown(
                "1. Open **Garmin Connect** on your computer or phone browser.\n"
                "2. Open your run activity → tap the **⚙️ Gear Icon** (top right) → **Export to GPX**.\n"
                "3. Upload the `.gpx` file in the **⌚ Log / Import Run** tab to auto-fill miles, time, date, and GPS map."
            )
            st.markdown("**Import from Strava**")
            st.markdown(
                "Open any run on `strava.com` → click the **`•••` menu** on the left → **Export GPX**, "
                "then upload it on the **Log / Import Run** tab."
            )

        with h_app:
            st.markdown("**How Streaks, Crews & Rivals Work**")
            st.markdown(
                "- **🔥 Daily Streak:** Log at least one run every calendar day. Missing a full day resets your streak to `0`.\n"
                "- **🏆 Team Crew:** Enter the exact same crew name (e.g., `Ramona XC`) as your teammates in **PR Trophy Case** or at sign-up to filter the leaderboard to your squad.\n"
                "- **⚔️ Rival Matchups:** Pick any runner on the **Head-to-Head Rival** tab to compare mileage and send motivational nudges.\n"
                "- **⏱️ Track Splits Calculator:** Enter any distance and goal time (`MM:SS`) to see 200m, 400m, and cumulative lap splits."
            )


# ---------------------------------------------------------
# GPX File Parser (Garmin / Apple Watch / Strava)
# ---------------------------------------------------------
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

    coords = []
    timestamps = []

    for pt in trkpts:
        lat = float(pt.attrib["lat"])
        lon = float(pt.attrib["lon"])
        coords.append((lat, lon))

        time_el = pt.find("gpx:time", ns)
        if time_el is None:
            time_el = pt.find("{*}time")
        if time_el is not None and time_el.text:
            clean_ts = time_el.text.replace("Z", "+00:00")
            try:
                timestamps.append(datetime.fromisoformat(clean_ts))
            except ValueError:
                pass

    total_meters = 0.0
    for i in range(1, len(coords)):
        lat1, lon1 = map(math.radians, coords[i - 1])
        lat2, lon2 = map(math.radians, coords[i])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        total_meters += 6371000 * 2 * math.asin(math.sqrt(a))

    miles = round(total_meters / 1609.344, 2)

    if len(timestamps) >= 2:
        elapsed_seconds = (timestamps[-1] - timestamps[0]).total_seconds()
        minutes = round(max(elapsed_seconds / 60.0, 0.1), 1)
        run_date = timestamps[0].date()
    else:
        minutes = 0.0
        run_date = datetime.now().date()

    name_el = root.find(".//gpx:trk/gpx:name", ns) or root.find(".//{*}trk/{*}name")
    title = name_el.text.strip() if (name_el is not None and name_el.text) else "Watch Workout"

    map_df = pd.DataFrame(coords, columns=["lat", "lon"])

    return {
        "miles": miles,
        "minutes": minutes,
        "date": run_date,
        "title": title,
        "map_df": map_df,
    }


# ---------------------------------------------------------
# Track Splits Calculator Component
# ---------------------------------------------------------
def render_splits_calculator():
    calc_hdr, calc_help = st.columns([4, 1])
    with calc_hdr:
        st.subheader("⏱️ Track Splits & Race Pace Calculator")
    with calc_help:
        with st.popover("❓ How to use"):
            st.markdown(
                "1. Select your target race distance (`800m` to `10K`).\n"
                "2. Type your goal finish time in `MM:SS` format (e.g., `4:55` or `17:40`).\n"
                "3. View even **200m**, **400m lap**, and **cumulative lap splits** below."
            )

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

    try:
        parts = [float(p) for p in goal_time_str.strip().split(":")]
        if len(parts) == 2:
            total_seconds = parts[0] * 60 + parts[1]
        elif len(parts) == 3:
            total_seconds = parts[0] * 3600 + parts[1] * 60 + parts[2]
        else:
            raise ValueError
    except ValueError:
        st.warning("Enter your goal time as MM:SS (for example, 4:45 or 17:30).")
        return

    sec_per_meter = total_seconds / total_meters
    lap_400_sec = sec_per_meter * 400
    lap_200_sec = sec_per_meter * 200
    mile_pace_sec = sec_per_meter * 1609.344

    def fmt_sec(s):
        m = int(s // 60)
        rem = s % 60
        return f"{m}:{rem:05.2f}" if m > 0 else f"{rem:.2f}s"

    m1, m2, m3 = st.columns(3)
    m1.metric("200m Split", fmt_sec(lap_200_sec))
    m2.metric("400m Lap Split", fmt_sec(lap_400_sec))
    m3.metric("Mile Pace", fmt_sec(mile_pace_sec))

    laps = int(total_meters // 400)
    if laps > 0:
        rows = []
        for lap in range(1, laps + 1):
            cum_sec = lap * lap_400_sec
            rows.append({
                "Lap": f"Lap {lap} ({lap * 400}m)",
                "Lap Split": fmt_sec(lap_400_sec),
                "Cumulative Time": fmt_sec(cum_sec),
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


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
    st.caption("Daily Running Streaks • Team Crew Leaderboards • Garmin & Apple Watch Sync")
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
    left_col, right_col = st.columns([1.1, 1])

    with left_col:
        tab_login, tab_signup = st.tabs(["Sign In", "Create Account"])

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
        render_splits_calculator()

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

cur.execute("SELECT team, pr_1600, pr_3200, pr_5k, rival FROM users WHERE username = ?", (username,))
user_profile = cur.fetchone() or ("", "", "", "", "")
user_team, pr_1600, pr_3200, pr_5k, user_rival = user_profile

cur.execute("SELECT id, run_date, miles, minutes, notes FROM runs WHERE username = ? ORDER BY run_date DESC", (username,))
my_runs = cur.fetchall()

streak_days = calculate_streak([r[1] for r in my_runs])
total_miles = round(sum(float(r[2]) for r in my_runs), 1)

top_l, top_r = st.columns([4, 1])
with top_l:
    st.markdown(f"### Welcome back, **{username}** {f'({user_team})' if user_team else ''}")
with top_r:
    if st.button("Sign Out"):
        st.session_state["user"] = None
        st.rerun()

k1, k2, k3, k4 = st.columns(4)
k1.metric("🔥 Current Streak", f"{streak_days} days")
k2.metric("🛣️ Total Miles", f"{total_miles} mi")
k3.metric("🏃 Total Runs", len(my_runs))
k4.metric("⚔️ Locked Rival", user_rival if user_rival else "None set")

tab_log, tab_board, tab_rival, tab_pr, tab_calc = st.tabs([
    "⌚ Log / Import Run",
    "🏆 Leaderboard & Crew",
    "⚔️ Head-to-Head Rival",
    "🥇 PR Trophy Case",
    "⏱️ Track Splits Calculator",
])

# ---------------------------------------------------------
# Tab 1: Log Run + Garmin / Apple Watch GPX & Webhook Sync
# ---------------------------------------------------------
with tab_log:
    col_import, col_form = st.columns([1, 1.1])

    default_miles = 3.0
    default_minutes = 24.0
    default_date = datetime.now().date()
    default_notes = ""

    with col_import:
        imp_hdr, imp_help = st.columns([3.5, 1])
        with imp_hdr:
            st.subheader("⌚ Import Watch Workout (.GPX)")
        with imp_help:
            with st.popover("❓ Export Guide"):
                st.markdown(
                    "**Garmin Connect:** Open activity → ⚙️ Gear icon → **Export to GPX**.\n\n"
                    "**Strava:** Open run → `•••` menu → **Export GPX**.\n\n"
                    "**Apple Watch:** Export `.gpx` via **HealthFit** / **RunGap**, or use the automatic webhook below."
                )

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
                if not parsed["map_df"].empty:
                    st.map(parsed["map_df"], zoom=13)
            else:
                st.error("Could not find valid GPS trackpoints in that .GPX file.")

        with st.expander("📲 Automatic Apple Watch / Shortcut Sync URL"):
            watch_token = make_watch_token(username)
            webhook_url = f"https://runningrivels.com/webhook/watch?user={username}&token={watch_token}"
            st.caption("Paste this personal URL into Health Auto Export (iOS) or an Apple Shortcut:")
            st.code(webhook_url, language="text")
            with st.popover("❓ Step-by-Step Setup"):
                st.markdown(
                    "1. Open **Health Auto Export** on iPhone → **Automations → + → REST API**.\n"
                    "2. Paste the URL above into the **URL** field.\n"
                    "3. Set **Method** to `POST`, **Data Type** to `Workouts`, and **Export Format** to `JSON` (**v2**).\n"
                    "4. Tap **Manual Export** once to verify your latest run syncs."
                )

    with col_form:
        st.subheader("📝 Save Run to Streak")
        with st.form("log_run_form"):
            run_date = st.date_input("Run Date", value=default_date)
            miles = st.number_input("Distance (miles)", min_value=0.1, max_value=100.0, value=float(default_miles), step=0.1)
            minutes = st.number_input("Duration (minutes)", min_value=1.0, max_value=1000.0, value=float(default_minutes), step=0.5)
            notes = st.text_input("Workout Notes", value=default_notes, placeholder="e.g., 6x800m repeats or easy recovery")
            if st.form_submit_button("Save Run"):
                cur.execute(
                    "INSERT INTO runs (username, run_date, miles, minutes, notes) VALUES (?, ?, ?, ?, ?)",
                    (username, str(run_date), float(miles), float(minutes), notes.strip()),
                )
                conn.commit()
                if hasattr(conn, "sync"):
                    conn.sync()
                st.success("Run saved to your streak!")
                st.rerun()

    if my_runs:
        st.divider()
        st.subheader("📊 Weekly Mileage & Recent Runs")
        df_runs = pd.DataFrame(my_runs, columns=["ID", "Date", "Miles", "Minutes", "Notes"])
        df_runs["Pace (min/mi)"] = (df_runs["Minutes"] / df_runs["Miles"]).round(2)
        st.bar_chart(df_runs.set_index("Date")["Miles"])
        st.dataframe(df_runs[["Date", "Miles", "Minutes", "Pace (min/mi)", "Notes"]], use_container_width=True, hide_index=True)

# ---------------------------------------------------------
# Tab 2: Leaderboard & Team Crew Filter
# ---------------------------------------------------------
with tab_board:
    bd_hdr, bd_help = st.columns([4, 1])
    with bd_hdr:
        st.subheader("🏆 Mileage & Streak Leaderboard")
    with bd_help:
        with st.popover("❓ Crew Rules"):
            st.markdown(
                "Runners with matching **Team Crew** names (set in **PR Trophy Case**) appear together "
                "when you filter by **My Team Crew Only**."
            )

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
            "Streak (Days)": u_streak,
            "Total Miles": u_miles,
            "Runs": len(u_runs),
        })

    df_board = pd.DataFrame(board_rows).sort_values(by=["Total Miles", "Streak (Days)"], ascending=False)
    st.dataframe(df_board, use_container_width=True, hide_index=True)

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
# Tab 4: PR Trophy Case & Team Profile
# ---------------------------------------------------------
with tab_pr:
    st.subheader("🥇 Personal Records & Team Crew")
    with st.form("pr_form"):
        t_in = st.text_input("Team / School Crew", value=user_team)
        p16 = st.text_input("1600m PR", value=pr_1600, placeholder="e.g., 4:38")
        p32 = st.text_input("3200m PR", value=pr_3200, placeholder="e.g., 10:05")
        p5k = st.text_input("5K XC PR", value=pr_5k, placeholder="e.g., 16:42")
        if st.form_submit_button("Update Profile & PRs"):
            cur.execute(
                "UPDATE users SET team = ?, pr_1600 = ?, pr_3200 = ?, pr_5k = ? WHERE username = ?",
                (t_in.strip(), p16.strip(), p32.strip(), p5k.strip(), username),
            )
            conn.commit()
            if hasattr(conn, "sync"):
                conn.sync()
            st.success("Profile and PR Trophy Case updated!")
            st.rerun()

# ---------------------------------------------------------
# Tab 5: Track Splits Calculator
# ---------------------------------------------------------
with tab_calc:
    render_splits_calculator()
