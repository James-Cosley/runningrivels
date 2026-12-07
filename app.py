import gc
import os
import re
import hashlib
import pathlib
import urllib.parse
import requests
from datetime import datetime, timedelta
import pandas as pd
import tornado.web
from tornado.routing import Rule, PathMatches
import streamlit as st
import libsql_experimental as libsql

# ---------------------------------------------------------
# 1. SERVE /ads.txt & INJECT ADSENSE INTO STATIC <head>
# ---------------------------------------------------------
class AdsTxtHandler(tornado.web.RequestHandler):
    def get(self):
        self.set_header("Content-Type", "text/plain; charset=utf-8")
        self.write("google.com, pub-8959255234600715, DIRECT, f08c47fec0942fa0\n")


def register_ads_txt():
    for obj in gc.get_objects():
        if isinstance(obj, tornado.web.Application):
            if not getattr(obj, "_ads_txt_registered", False):
                rule = Rule(PathMatches(r"/ads\.txt"), AdsTxtHandler)
                obj.default_router.rules.insert(0, rule)
                obj._ads_txt_registered = True


def inject_adsense_into_head():
    adsense_tags = (
        '<meta name="google-adsense-account" content="ca-pub-8959255234600715">\n    '
        '<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-8959255234600715" '
        'crossorigin="anonymous"></script>'
    )
    index_path = pathlib.Path(st.__file__).parent / "static" / "index.html"
    html = index_path.read_text(encoding="utf-8")
    if "ca-pub-8959255234600715" not in html:
        html = html.replace("<head>", f"<head>\n    {adsense_tags}", 1)
        index_path.write_text(html, encoding="utf-8")


register_ads_txt()
inject_adsense_into_head()

# ---------------------------------------------------------
# 2. PAGE CONFIG (MUST BE FIRST STREAMLIT COMMAND)
# ---------------------------------------------------------
st.set_page_config(
    page_title="Running Rivals — Daily Running Streaks, Splits Calculator & Leaderboard",
    page_icon="🏃",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------
# 3. TURSO CLOUD DATABASE WRAPPER (AUTOMATIC SYNC ON COMMIT)
# ---------------------------------------------------------
class TursoConnection:
    def __init__(self, conn, is_cloud=False):
        self._conn = conn
        self._is_cloud = is_cloud

    def commit(self):
        self._conn.commit()
        if self._is_cloud:
            self._conn.sync()

    def __getattr__(self, name):
        return getattr(self._conn, name)


def get_db():
    url = os.getenv("TURSO_DATABASE_URL")
    token = os.getenv("TURSO_AUTH_TOKEN")
    if url and token:
        conn = libsql.connect("runningrivals.db", sync_url=url, auth_token=token)
        conn.sync()
        return TursoConnection(conn, is_cloud=True)
    return TursoConnection(libsql.connect("runningrivals.db"), is_cloud=False)


# ---------------------------------------------------------
# 4. DARK ATHLETIC THEME STYLING
# ---------------------------------------------------------
st.markdown("""
<style>
    ::-webkit-scrollbar {
        width: 10px;
        height: 10px;
        background: #000000 !important;
    }
    ::-webkit-scrollbar-track {
        background: #000000 !important;
    }
    ::-webkit-scrollbar-thumb {
        background: #1d4ed8 !important;
        border-radius: 5px;
    }

    .stApp, [data-testid="stHeader"], [data-testid="stToolbar"],
    [data-testid="stAppViewContainer"], .main, section {
        background: linear-gradient(135deg, #000000 0%, #050d21 100%) !important;
        background-color: #000000 !important;
        color: #ffffff !important;
        font-size: 1.05rem;
    }

    p, label, span, div, li, h1, h2, h3, h4, small, strong, em, a,
    .stMarkdown, [data-testid="stCaptionContainer"], [data-testid="stText"] {
        color: #ffffff !important;
    }

    h1, h2, h3, h4 {
        font-weight: 700 !important;
    }

    .big-main-title {
        font-size: 4rem !important;
        font-weight: 900 !important;
        letter-spacing: 5px;
        text-align: center;
        margin: 0.5rem 0 1rem 0 !important;
        color: #ffffff !important;
    }

    .widget-card {
        background: linear-gradient(135deg, #030712 0%, #0a193d 100%) !important;
        border: 1px solid #3b82f6 !important;
        border-radius: 12px;
        padding: 1.4rem;
        margin-bottom: 0.8rem;
        min-height: 155px;
    }

    [data-testid="stSidebar"], [data-testid="stSidebar"] > div {
        background: linear-gradient(180deg, #000000 0%, #07122b 100%) !important;
        border-right: 1px solid #1d4ed8 !important;
    }

    .tier-box {
        background: linear-gradient(135deg, #000000 0%, #0a193d 100%) !important;
        border: 1px solid #3b82f6 !important;
        border-radius: 8px;
        padding: 1rem;
        margin: 0.6rem 0;
        color: #ffffff !important;
    }

    input, select, textarea,
    [data-baseweb="input"], [data-baseweb="input"] > div,
    [data-baseweb="base-input"], [data-baseweb="base-input"] > div,
    [data-baseweb="select"], [data-baseweb="select"] > div,
    [data-baseweb="select"] div,
    [data-testid="stSelectbox"] > div,
    [data-testid="stSelectbox"] div,
    [data-testid="stNumberInput"] div,
    [data-testid="stTextInput"] div,
    [data-testid="stDateInput"] div {
        background-color: #060f24 !important;
        color: #ffffff !important;
        border-color: #2563eb !important;
    }

    [data-baseweb="popover"], [data-baseweb="popover"] > div,
    [data-baseweb="menu"], [data-baseweb="menu"] > div,
    [data-baseweb="menu"] ul, [data-baseweb="menu"] li,
    [data-baseweb="calendar"], [data-baseweb="calendar"] div,
    [data-baseweb="calendar"] button, [data-baseweb="calendar"] select,
    [role="listbox"], [role="listbox"] div, [role="listbox"] li,
    [role="option"], [role="grid"], [role="gridcell"], [role="columnheader"] {
        background-color: #050c1d !important;
        color: #ffffff !important;
    }

    [role="option"]:hover,
    [role="option"][aria-selected="true"],
    ul[role="listbox"] li:hover,
    [data-baseweb="calendar"] [aria-selected="true"],
    [data-baseweb="calendar"] button:hover {
        background-color: #1d4ed8 !important;
        color: #ffffff !important;
    }

    [data-testid="stNumberInput"] button {
        background-color: #0a193d !important;
        color: #ffffff !important;
        border-color: #2563eb !important;
    }

    [data-testid="stMetric"] {
        background: linear-gradient(135deg, #030712 0%, #0a193d 100%) !important;
        border: 1px solid #1d4ed8 !important;
        border-radius: 8px;
        padding: 0.75rem 1rem;
    }
    [data-testid="stMetricValue"] {
        color: #ffffff !important;
        font-size: 1.75rem !important;
        font-weight: 700 !important;
    }
    [data-testid="stMetricLabel"] p {
        color: #ffffff !important;
        font-size: 0.95rem !important;
    }

    .stButton > button, [data-testid="stFormSubmitButton"] > button {
        background: linear-gradient(135deg, #050b1a 0%, #102a63 100%) !important;
        color: #ffffff !important;
        border: 1px solid #3b82f6 !important;
        font-weight: 700 !important;
        font-size: 1rem !important;
    }
    .stButton > button:hover, [data-testid="stFormSubmitButton"] > button:hover {
        background: linear-gradient(135deg, #0a193d 0%, #1d4ed8 100%) !important;
        border-color: #60a5fa !important;
    }

    .card, .rival-card {
        background: linear-gradient(135deg, #030712 0%, #0b1d45 100%) !important;
        border: 1px solid #2563eb !important;
        border-radius: 10px;
        padding: 1.2rem;
        margin-bottom: 1rem;
        color: #ffffff !important;
    }

    [data-testid="stForm"],
    [data-testid="stExpander"],
    [data-testid="stExpander"] > details,
    [data-testid="stExpander"] summary,
    [data-testid="stAlert"],
    [data-testid="stAlert"] > div,
    [data-testid="stDataFrame"],
    [data-testid="stDataFrame"] > div {
        background: linear-gradient(135deg, #030712 0%, #091738 100%) !important;
        background-color: #050c1d !important;
        border: 1px solid #2563eb !important;
        border-radius: 8px !important;
        color: #ffffff !important;
    }
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# 5. DATABASE SETUP & MIGRATIONS
# ---------------------------------------------------------
def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT,
            full_name TEXT,
            gems INTEGER DEFAULT 0,
            streak_freezes INTEGER DEFAULT 0,
            frozen_dates TEXT DEFAULT '',
            selected_rival TEXT DEFAULT '',
            weekly_goal REAL DEFAULT 25.0,
            shoe_name TEXT DEFAULT 'Daily Trainers',
            shoe_miles REAL DEFAULT 0.0,
            team_name TEXT DEFAULT ''
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            run_date TEXT,
            miles REAL,
            minutes REAL,
            run_type TEXT,
            race_name TEXT,
            source TEXT,
            week_id TEXT
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS challenge_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            challenge_date TEXT,
            status TEXT,
            gems_earned INTEGER
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS athletic_2026_races (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            athlete_name TEXT,
            meet_name TEXT,
            event_name TEXT,
            finish_time TEXT,
            minutes REAL,
            miles REAL,
            race_year INTEGER DEFAULT 2026,
            UNIQUE(athlete_name, meet_name, event_name, finish_time)
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS rival_nudges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_name TEXT,
            recipient_name TEXT,
            message TEXT,
            sent_at TEXT
        )
    """)

    u_cols = [row[1] for row in c.execute("PRAGMA table_info(users)").fetchall()]
    migrations = [
        ("full_name", "TEXT"),
        ("gems", "INTEGER DEFAULT 0"),
        ("streak_freezes", "INTEGER DEFAULT 0"),
        ("frozen_dates", "TEXT DEFAULT ''"),
        ("selected_rival", "TEXT DEFAULT ''"),
        ("weekly_goal", "REAL DEFAULT 25.0"),
        ("shoe_name", "TEXT DEFAULT 'Daily Trainers'"),
        ("shoe_miles", "REAL DEFAULT 0.0"),
        ("team_name", "TEXT DEFAULT ''")
    ]
    for col_name, col_def in migrations:
        if col_name not in u_cols:
            c.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")

    r_cols = [row[1] for row in c.execute("PRAGMA table_info(runs)").fetchall()]
    if "run_type" not in r_cols:
        c.execute("ALTER TABLE runs ADD COLUMN run_type TEXT DEFAULT 'Training Run'")
    if "source" not in r_cols:
        c.execute("ALTER TABLE runs ADD COLUMN source TEXT DEFAULT 'Manual'")

    conn.commit()
    conn.close()

init_db()

def hash_pw(password):
    return hashlib.sha256(password.encode()).hexdigest()

def get_week_id_from_date(dt_obj):
    year, week, _ = dt_obj.isocalendar()
    return f"{year}-W{week:02d}"

def format_seconds(total_sec):
    total_sec = int(round(total_sec))
    mins = total_sec // 60
    secs = total_sec % 60
    return f"{mins}:{secs:02d}"

def format_hms(total_sec):
    total_sec = int(round(total_sec))
    hrs = total_sec // 3600
    rem = total_sec % 3600
    mins = rem // 60
    secs = rem % 60
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"

def predict_race_times(avg_pace_min_per_mi):
    t1_sec = avg_pace_min_per_mi * 60.0
    distances = [
        ("1600m", 0.9942),
        ("5K (3.11 mi)", 3.10686),
        ("10K (6.21 mi)", 6.21371),
        ("Half Marathon", 13.1094),
    ]
    return {label: format_hms(t1_sec * (d2 ** 1.06)) for label, d2 in distances}

def calculate_running_streak(run_dates_list, frozen_dates_csv):
    active_dates = set(run_dates_list)
    if frozen_dates_csv:
        for d in frozen_dates_csv.split(","):
            if d.strip():
                active_dates.add(d.strip())

    today = datetime.today().date()
    yesterday = today - timedelta(days=1)

    if today.strftime("%Y-%m-%d") in active_dates:
        cursor = today
    elif yesterday.strftime("%Y-%m-%d") in active_dates:
        cursor = yesterday
    else:
        return 0

    streak = 0
    while cursor.strftime("%Y-%m-%d") in active_dates:
        streak += 1
        cursor -= timedelta(days=1)
    return streak

def render_public_splits_calculator():
    st.subheader("⏱️ Track Splits & Training Pace Calculator")
    st.caption("Calculate 400m lap splits and personalized training zones from any goal race time.")
    calc_distances = {
        "800m (2 Laps)": 800,
        "1600m (4 Laps)": 1600,
        "1 Mile (1609m)": 1609.34,
        "3200m (8 Laps)": 3200,
        "5K (5,000m)": 5000,
        "10K (10,000m)": 10000,
    }
    c1, c2, c3 = st.columns([2, 1, 1])
    sel_dist = c1.selectbox("Race Distance", list(calc_distances.keys()), index=4, key="pub_calc_dist")
    goal_min = c2.number_input("Goal Minutes", min_value=1, max_value=180, value=18, step=1, key="pub_calc_min")
    goal_sec = c3.number_input("Goal Seconds", min_value=0, max_value=59, value=30, step=1, key="pub_calc_sec")

    total_sec = goal_min * 60 + goal_sec
    meters = calc_distances[sel_dist]
    sec_per_400 = total_sec / (meters / 400.0)
    sec_per_mile = total_sec / (meters / 1609.34)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("400m Lap Split", format_seconds(sec_per_400))
    m2.metric("Goal Mile Pace", f"{format_seconds(sec_per_mile)} /mi")
    m3.metric("Tempo Pace (+25s/mi)", f"{format_seconds(sec_per_mile + 25)} /mi")
    m4.metric("Easy Run Pace (+75s/mi)", f"{format_seconds(sec_per_mile + 75)} /mi")

# ---------------------------------------------------------
# 6. DAILY CHALLENGES & 2026 ATHLETIC.NET GRABBER
# ---------------------------------------------------------
DAILY_CHALLENGES = [
    {
        "base_title": "Run 4 x 400m Repeats",
        "base_desc": "Run 4 laps (400m each, ~1.0 mile total) with 90s rest between reps.",
        "hard_title": "DOUBLE OR NOTHING: Run 8 x 400m Repeats",
        "hard_desc": "Double the volume: complete 8 x 400m repeats (~2.0 miles total) at faster than 5K pace."
    },
    {
        "base_title": "Run 6 or More Miles",
        "base_desc": "Log a single run or combined daily mileage of at least 6.0 miles.",
        "hard_title": "DOUBLE OR NOTHING: Run 10 or More Miles",
        "hard_desc": "Push into double digits: log at least 10.0 miles today."
    },
    {
        "base_title": "20-Minute Tempo Effort",
        "base_desc": "Run for at least 20 continuous minutes at a steady tempo pace.",
        "hard_title": "DOUBLE OR NOTHING: 40-Minute Progression Run",
        "hard_desc": "Run for at least 40 minutes, finishing the last 10 minutes faster than you started."
    },
    {
        "base_title": "5K Distance Grind (3.1 Miles)",
        "base_desc": "Complete at least 3.1 miles today.",
        "hard_title": "DOUBLE OR NOTHING: 10K Distance Grind (6.2 Miles)",
        "hard_desc": "Complete at least 6.2 miles today without skipping a step."
    },
    {
        "base_title": "6 x 200m Speed Strides",
        "base_desc": "Log your daily run plus 6 fast 200m strides.",
        "hard_title": "DOUBLE OR NOTHING: 12 x 200m Sprint Ladder",
        "hard_desc": "Complete 12 fast 200m repeats with short jog recoveries."
    },
    {
        "base_title": "45-Minute Endurance Run",
        "base_desc": "Stay on your feet running for at least 45 minutes today.",
        "hard_title": "DOUBLE OR NOTHING: 75-Minute Long Run",
        "hard_desc": "Complete a 75-minute endurance run today."
    },
    {
        "base_title": "5-Mile Sunday Shakeout",
        "base_desc": "Log at least 5.0 miles to close out the training week.",
        "hard_title": "DOUBLE OR NOTHING: 9-Mile Sunday Long Run",
        "hard_desc": "Log at least 9.0 miles to cap off your week."
    }
]

def get_todays_challenge():
    day_idx = datetime.today().toordinal() % len(DAILY_CHALLENGES)
    return DAILY_CHALLENGES[day_idx]

EVENT_MILES_MAP = {
    "800m": 0.497, "800": 0.497,
    "1500m": 0.932, "1500": 0.932,
    "1600m": 0.994, "1600": 0.994, "1 mile": 1.0, "mile": 1.0,
    "3000m": 1.864, "3000": 1.864,
    "3200m": 1.988, "3200": 1.988, "2 mile": 2.0,
    "5000m": 3.107, "5000": 3.107, "5k": 3.107,
    "8k": 4.971, "10000m": 6.214, "10k": 6.214
}

def parse_time_to_minutes(time_str):
    parts = time_str.strip().split(":")
    try:
        if len(parts) == 2:
            return round(int(parts[0]) + float(parts[1]) / 60.0, 2)
        elif len(parts) == 3:
            return round(int(parts[0]) * 60 + int(parts[1]) + float(parts[2]) / 60.0, 2)
    except ValueError:
        return None
    return None

def grab_2026_athletic_net_races(search_term):
    query = f'site:athletic.net "2026" "{search_term}"'
    search_url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    athletic_link = f"https://www.athletic.net/Search.aspx?q={urllib.parse.quote(search_term)}"

    added = 0
    try:
        resp = requests.get(search_url, headers=headers, timeout=8)
        clean_text = re.sub(r"<[^>]+>", " ", resp.text)
        clean_text = re.sub(r"\s+", " ", clean_text)

        snippets = re.findall(r"(.{0,90}2026.{0,120}\b\d{1,2}:\d{2}(?:\.\d{1,2})?\b.{0,60})", clean_text)
        conn = get_db()
        c = conn.cursor()

        for snip in snippets[:10]:
            tm_match = re.search(r"\b(\d{1,2}:\d{2}(?:\.\d{1,2})?)\b", snip)
            if not tm_match:
                continue
            raw_time = tm_match.group(1)
            mins = parse_time_to_minutes(raw_time)
            if not mins or not (1.5 <= mins <= 120.0):
                continue

            ev_name = "5K / Track"
            ev_miles = 3.107
            low_snip = snip.lower()
            for k, m_val in EVENT_MILES_MAP.items():
                if k in low_snip:
                    ev_name = k.upper()
                    ev_miles = m_val
                    break

            try:
                c.execute(
                    """INSERT INTO athletic_2026_races (athlete_name, meet_name, event_name, finish_time, minutes, miles, race_year)
                       VALUES (?, ?, ?, ?, ?, ?, 2026)""",
                    (search_term.title(), f"2026 Athletic.net ({search_term})", ev_name, raw_time, mins, ev_miles)
                )
                added += 1
            except Exception:
                pass

        conn.commit()
        conn.close()
    except Exception:
        pass

    return added, athletic_link

def get_rival_candidates(current_username, current_full_name):
    conn = get_db()
    users_df = pd.read_sql_query("SELECT username, full_name, team_name FROM users", conn)
    runs_all = pd.read_sql_query("SELECT username, miles, minutes FROM runs", conn)
    races_2026 = pd.read_sql_query(
        "SELECT athlete_name, meet_name, event_name, finish_time, minutes, miles FROM athletic_2026_races WHERE race_year = 2026",
        conn
    )
    conn.close()

    candidates = []

    for _, u_row in users_df.iterrows():
        uname = u_row["username"]
        if uname == current_username:
            continue
        dname = u_row["full_name"] if u_row["full_name"] else uname
        tname = f" [{u_row['team_name']}]" if u_row.get("team_name") else ""
        u_runs = runs_all[runs_all["username"] == uname]
        tot_mi = u_runs["miles"].sum() if not u_runs.empty else 0.0
        tot_min = u_runs["minutes"].sum() if not u_runs.empty else 0.0
        if tot_mi > 0:
            pace = round(tot_min / tot_mi, 2)
            est_5k = format_seconds(int(pace * 3.10686 * 60))
            candidates.append({
                "Rival Name": f"{dname}{tname}",
                "Source": "RunningRivals Member",
                "Event / Activity": f"{tot_mi:.1f} mi logged",
                "Pace (min/mi)": pace,
                "5K Est. Time": est_5k
            })

    for _, r_row in races_2026.iterrows():
        ath = r_row["athlete_name"]
        if ath.lower() == current_full_name.lower() or ath.lower() == current_username.lower():
            continue
        pace = round(r_row["minutes"] / r_row["miles"], 2)
        est_5k = format_seconds(int(pace * 3.10686 * 60))
        candidates.append({
            "Rival Name": f"{ath} ({r_row['event_name']})",
            "Source": "2026 Athletic.net",
            "Event / Activity": f"{r_row['meet_name']} — {r_row['finish_time']}",
            "Pace (min/mi)": pace,
            "5K Est. Time": est_5k
        })

    return pd.DataFrame(candidates)

# ---------------------------------------------------------
# 7. SESSION STATE & AUTHENTICATION VIEW (PUBLIC TOOLS + SEO)
# ---------------------------------------------------------
if "logged_in_user" not in st.session_state:
    st.session_state.logged_in_user = None
if "active_page" not in st.session_state:
    st.session_state.active_page = "🏠 Front Page"

def go_to_page(page_name):
    st.session_state.active_page = page_name

if not st.session_state.logged_in_user:
    st.markdown('<div class="big-main-title">RUNNING RIVALS</div>', unsafe_allow_html=True)
    st.markdown(
        """
        <p style="text-align:center; max-width:780px; margin:0 auto 1.5rem auto;">
        <strong>Running Rivals</strong> is a free daily running streak tracker, track splits calculator, and 2026 Athletic.net rival matcher built for cross country, track, and distance runners.
        </p>
        """,
        unsafe_allow_html=True,
    )
    
    tab_login, tab_signup = st.tabs(["Sign In", "Create Account"])
    
    with tab_login:
        with st.form("login_form"):
            u_in = st.text_input("Username")
            p_in = st.text_input("Password", type="password")
            if st.form_submit_button("Sign In"):
                conn = get_db()
                c = conn.cursor()
                c.execute("SELECT password_hash FROM users WHERE username = ?", (u_in.strip(),))
                row = c.fetchone()
                conn.close()
                if row and row[0] == hash_pw(p_in):
                    st.session_state.logged_in_user = u_in.strip()
                    st.session_state.active_page = "🏠 Front Page"
                    st.rerun()
                else:
                    st.error("Invalid username or password.")

    with tab_signup:
        with st.form("signup_form"):
            new_u = st.text_input("Choose Username")
            full_n = st.text_input("Your Full Name (for 2026 Athletic.net race lookup)")
            team_n = st.text_input("School / Club Team Crew (optional, e.g. Ramona XC)")
            new_p = st.text_input("Choose Password", type="password")
            if st.form_submit_button("Create Account"):
                if not new_u.strip() or not new_p:
                    st.warning("Please enter both a username and password.")
                else:
                    try:
                        conn = get_db()
                        c = conn.cursor()
                        c.execute(
                            "INSERT INTO users (username, password_hash, full_name, team_name, gems, streak_freezes, frozen_dates) VALUES (?, ?, ?, ?, 0, 0, '')",
                            (new_u.strip(), hash_pw(new_p), full_n.strip() or new_u.strip(), team_n.strip())
                        )
                        conn.commit()
                        conn.close()
                        st.session_state.logged_in_user = new_u.strip()
                        st.session_state.active_page = "🏠 Front Page"
                        st.rerun()
                    except Exception:
                        st.error("Username already taken.")

    st.divider()
    render_public_splits_calculator()

    st.divider()
    # Public Top 5 Mileage & Streak Preview Board
    conn = get_db()
    pub_users = pd.read_sql_query("SELECT username, full_name, team_name FROM users", conn)
    pub_runs = pd.read_sql_query("SELECT username, miles, week_id FROM runs", conn)
    conn.close()
    if not pub_users.empty and not pub_runs.empty:
        st.subheader("🏆 Live Community Mileage Leaders")
        top_rows = []
        for _, ur in pub_users.iterrows():
            uruns = pub_runs[pub_runs["username"] == ur["username"]]
            if not uruns.empty:
                top_rows.append({
                    "Runner": ur["full_name"] or ur["username"],
                    "Team Crew": ur["team_name"] or "Independent",
                    "Weeks Active": uruns["week_id"].nunique(),
                    "Total Miles": round(uruns["miles"].sum(), 1)
                })
        if top_rows:
            top_df = pd.DataFrame(top_rows).sort_values(by="Total Miles", ascending=False).head(5).reset_index(drop=True)
            top_df.index += 1
            st.dataframe(top_df, use_container_width=True)

    st.divider()
    f1, f2, f3 = st.columns(3)
    with f1:
        st.markdown("""
        <div class="card">
            <h4>🔥 Daily Running Streaks</h4>
            <p>Log your daily training runs to keep your streak alive, earn Gems from daily workouts, and unlock Streak Freezes for rest days.</p>
        </div>
        """, unsafe_allow_html=True)
    with f2:
        st.markdown("""
        <div class="card">
            <h4>⚔️ AI Rival Matchmaking</h4>
            <p>Compare your training pace and 5K equivalent times against teammates or 2026 Athletic.net race performances.</p>
        </div>
        """, unsafe_allow_html=True)
    with f3:
        st.markdown("""
        <div class="card">
            <h4>🏅 PR Trophy Case & Shoe Log</h4>
            <p>Track personal records, predict 1600m to Half Marathon race times, and monitor mileage on your running shoes.</p>
        </div>
        """, unsafe_allow_html=True)

    with st.expander("About Running Rivals & Privacy Policy"):
        st.write(
            "Running Rivals stores your training logs, streak history, and leaderboard stats securely so you can track progress across devices. "
            "We never sell personal data. Third-party vendors, including Google AdSense, may use cookies to serve ads based on prior visits."
        )
    st.stop()

# ---------------------------------------------------------
# 8. LOAD USER DATA
# ---------------------------------------------------------
user = st.session_state.logged_in_user
today_str = datetime.today().strftime("%Y-%m-%d")
yesterday_str = (datetime.today() - timedelta(days=1)).strftime("%Y-%m-%d")
current_week_id = get_week_id_from_date(datetime.today())

conn = get_db()
user_row = conn.execute(
    "SELECT full_name, gems, streak_freezes, frozen_dates, selected_rival, weekly_goal, shoe_name, shoe_miles, team_name FROM users WHERE username = ?",
    (user,)
).fetchone()
runs_df = pd.read_sql_query("SELECT * FROM runs WHERE username = ? ORDER BY run_date DESC, id DESC", conn, params=(user,))
today_challenge_row = conn.execute(
    "SELECT id, status, gems_earned FROM challenge_logs WHERE username = ? AND challenge_date = ?",
    (user, today_str)
).fetchone()
nudges_df = pd.read_sql_query(
    "SELECT id, sender_name, message, sent_at FROM rival_nudges WHERE recipient_name LIKE ? ORDER BY id DESC LIMIT 3",
    conn,
    params=(f"%{user}%",)
)
conn.close()

saved_full_name = user_row[0] if (user_row and user_row[0]) else user
user_gems = user_row[1] if (user_row and user_row[1] is not None) else 0
streak_freezes = user_row[2] if (user_row and user_row[2] is not None) else 0
frozen_dates_csv = user_row[3] if (user_row and user_row[3]) else ""
saved_rival = user_row[4] if (user_row and user_row[4]) else ""
weekly_goal = user_row[5] if (user_row and user_row[5]) else 25.0
shoe_name = user_row[6] if (user_row and user_row[6]) else "Daily Trainers"
shoe_miles = user_row[7] if (user_row and user_row[7] is not None) else 0.0
team_name = user_row[8] if (user_row and user_row[8]) else ""

total_miles = runs_df["miles"].sum() if not runs_df.empty else 0.0
total_minutes = runs_df["minutes"].sum() if not runs_df.empty else 0.0
weeks_trained = runs_df["week_id"].nunique() if not runs_df.empty else 0
this_week_miles = runs_df[runs_df["week_id"] == current_week_id]["miles"].sum() if not runs_df.empty else 0.0
avg_pace = round(total_minutes / total_miles, 2) if total_miles > 0 else None
run_dates_list = runs_df["run_date"].tolist() if not runs_df.empty else []
current_streak = calculate_running_streak(run_dates_list, frozen_dates_csv)

# Personal Records (PRs)
if not runs_df.empty:
    valid_runs = runs_df[runs_df["miles"] > 0].copy()
    valid_runs["pace"] = valid_runs["minutes"] / valid_runs["miles"]
    fastest_mile_pace = valid_runs["pace"].min()
    longest_run_mi = valid_runs["miles"].max()
else:
    fastest_mile_pace = None
    longest_run_mi = 0.0

# ---------------------------------------------------------
# 9. SIDEBAR NAVIGATION
# ---------------------------------------------------------
PAGES = [
    "🏠 Front Page",
    "⚔️ Find a Rival",
    "📝 Log a Run & Training Weeks",
    "🏅 2026 Athletic.net Leaderboard",
    "🎯 Daily Challenges & Streak"
]

with st.sidebar:
    st.header(f"Runner: {saved_full_name}")
    if team_name:
        st.caption(f"🏫 Crew: **{team_name}**")
    nav_choice = st.radio(
        "Navigate",
        PAGES,
        index=PAGES.index(st.session_state.active_page) if st.session_state.active_page in PAGES else 0
    )
    if nav_choice != st.session_state.active_page:
        st.session_state.active_page = nav_choice
        st.rerun()

    st.markdown(f"""
    <div class="tier-box">
        <strong>🔥 Running Streak:</strong> {current_streak} Day(s)<br>
        <strong>💎 Gems:</strong> {user_gems}<br>
        <strong>⚡ Avg Pace:</strong> {f"{avg_pace:.2f} min/mi" if avg_pace else "Log a run"}<br>
        <strong>👟 {shoe_name}:</strong> {shoe_miles:.1f} / 400 mi
    </div>
    """, unsafe_allow_html=True)

    if st.button("Sign Out"):
        st.session_state.logged_in_user = None
        st.rerun()

page = st.session_state.active_page

# ==============================================================================
# PAGE 1: FRONT PAGE (BIG "RUNNING RIVALS" + WIDGETS + PR TROPHY CASE + PREDICTOR)
# ==============================================================================
if page == "🏠 Front Page":
    st.markdown('<div class="big-main-title">RUNNING RIVALS</div>', unsafe_allow_html=True)

    if not nudges_df.empty:
        latest_n = nudges_df.iloc[0]
        st.info(f"📣 **Rival Nudge from {latest_n['sender_name']}** ({latest_n['sent_at']}): {latest_n['message']}")

    w1, w2, w3 = st.columns(3)

    with w1:
        st.markdown(f"""
        <div class="widget-card">
            <h3>🔥 Running Streak</h3>
            <p style="font-size:2.2rem; font-weight:800; margin:0.2rem 0;">{current_streak} Day(s)</p>
            <p>💎 {user_gems} Gems • 🧊 {streak_freezes} Freeze(s)</p>
        </div>
        """, unsafe_allow_html=True)
        if st.button("🎯 View Daily Challenge & Streak", use_container_width=True):
            go_to_page("🎯 Daily Challenges & Streak")
            st.rerun()

    with w2:
        st.markdown(f"""
        <div class="widget-card">
            <h3>📝 Training Log</h3>
            <p style="font-size:2.2rem; font-weight:800; margin:0.2rem 0;">{total_miles:.1f} mi</p>
            <p>{weeks_trained} Week(s) Trained • {total_minutes:.0f} Mins</p>
        </div>
        """, unsafe_allow_html=True)
        if st.button("➕ Log a Run", use_container_width=True):
            go_to_page("📝 Log a Run & Training Weeks")
            st.rerun()

    with w3:
        rival_display = saved_rival if saved_rival else "No Rival Selected Yet"
        st.markdown(f"""
        <div class="widget-card">
            <h3>⚔️ Current Rival</h3>
            <p style="font-size:1.35rem; font-weight:800; margin:0.4rem 0;">{rival_display}</p>
            <p>Your Pace: {f"{avg_pace:.2f} min/mi" if avg_pace else "Log a run first"}</p>
        </div>
        """, unsafe_allow_html=True)
        if st.button("⚔️ Find a Rival", use_container_width=True):
            go_to_page("⚔️ Find a Rival")
            st.rerun()

    st.divider()

    # Personal Records (PR) Trophy Case
    st.subheader("🏆 Personal Records (PR) Trophy Case")
    pr1, pr2, pr3 = st.columns(3)
    pr1.metric("🥇 Fastest Single-Run Pace", f"{fastest_mile_pace:.2f} min/mi" if fastest_mile_pace else "--")
    pr2.metric("🥈 Longest Single Run", f"{longest_run_mi:.1f} miles" if longest_run_mi > 0 else "--")
    pr3.metric("🥉 Lifetime Distance", f"{total_miles:.1f} miles")

    # Weekly Mileage Goal Progress Bar
    st.subheader(f"📈 This Week's Mileage Goal ({current_week_id}): {this_week_miles:.1f} / {weekly_goal:.1f} mi")
    pct = min(1.0, float(this_week_miles) / float(weekly_goal)) if weekly_goal > 0 else 0.0
    st.progress(pct)

    with st.expander("⚙️ Update Weekly Goal, Team Crew & Running Shoes"):
        g1, g2, g3, g4 = st.columns([1, 1.5, 1.5, 1])
        new_goal = g1.number_input("Weekly Goal (mi)", min_value=1.0, max_value=200.0, value=float(weekly_goal), step=1.0)
        new_team = g2.text_input("Team / Club Crew", value=team_name, placeholder="e.g., Ramona XC")
        new_shoe = g3.text_input("Active Shoe Model", value=shoe_name)
        reset_shoe = g4.checkbox("Reset Shoe Miles to 0")
        if st.button("Save Gear, Team & Goal Settings"):
            conn = get_db()
            updated_shoe_mi = 0.0 if reset_shoe else shoe_miles
            conn.execute(
                "UPDATE users SET weekly_goal = ?, team_name = ?, shoe_name = ?, shoe_miles = ? WHERE username = ?",
                (new_goal, new_team.strip(), new_shoe.strip() or "Daily Trainers", updated_shoe_mi, user)
            )
            conn.commit()
            conn.close()
            st.success("Updated weekly goal, team crew, and shoe tracker!")
            st.rerun()

    if shoe_miles >= 350:
        st.warning(f"👟 Your **{shoe_name}** have **{shoe_miles:.1f} miles** on them—consider rotating in a fresh pair soon!")

    # Race Time Predictor Cards
    st.subheader("⏱️ AI Race Time Predictor (Based on Your Training Pace)")
    if avg_pace:
        preds = predict_race_times(avg_pace)
        p1, p2, p3, p4 = st.columns(4)
        p1.metric("1600m Prediction", preds["1600m"])
        p2.metric("5K Prediction", preds["5K (3.11 mi)"])
        p3.metric("10K Prediction", preds["10K (6.21 mi)"])
        p4.metric("Half Marathon", preds["Half Marathon"])
    else:
        st.info("Log at least one run to unlock your predicted 1600m, 5K, 10K, and Half Marathon race times!")

    # Today's Challenge Banner
    todays_ch = get_todays_challenge()
    st.markdown(f"""
    <div class="card">
        <h4>🎯 Today's Challenge (+5 💎 Gems)</h4>
        <p><strong>{todays_ch['base_title']}</strong> — {todays_ch['base_desc']}</p>
    </div>
    """, unsafe_allow_html=True)

# ==============================================================================
# PAGE 2: FIND A RIVAL (CHOOSE MANUALLY, AI MATCHMAKER, & RIVAL NUDGES)
# ==============================================================================
elif page == "⚔️ Find a Rival":
    st.title("⚔️ Find a Rival")
    st.caption("Choose a rival manually from the roster or let AI pick a rival whose pace/time is closest to yours.")

    rivals_df = get_rival_candidates(user, saved_full_name)

    if rivals_df.empty:
        st.info("No other runners or 2026 Athletic.net results are loaded yet. Go to **2026 Athletic.net Leaderboard** to grab 2026 race times, or have teammates create accounts!")
    else:
        col_manual, col_ai = st.columns(2)

        with col_manual:
            st.markdown("""
            <div class="card">
                <h4>👤 Choose Your Rival Manually</h4>
                <p>Select any runner from the list below to lock them in as your rival.</p>
            </div>
            """, unsafe_allow_html=True)
            chosen_rival = st.selectbox("Select a Rival:", rivals_df["Rival Name"].tolist())
            if st.button("Lock In Selected Rival", use_container_width=True):
                conn = get_db()
                conn.execute("UPDATE users SET selected_rival = ? WHERE username = ?", (chosen_rival, user))
                conn.commit()
                conn.close()
                st.success(f"Locked in **{chosen_rival}** as your rival!")
                st.rerun()

        with col_ai:
            st.markdown("""
            <div class="card">
                <h4>🤖 AI Rival Matchmaker</h4>
                <p>AI compares your pace against every runner and picks the closest time match.</p>
            </div>
            """, unsafe_allow_html=True)
            if st.button("🤖 AI Pick a Rival Close to My Time", use_container_width=True):
                target_pace = avg_pace if avg_pace is not None else rivals_df["Pace (min/mi)"].median()
                rivals_df["pace_gap"] = (rivals_df["Pace (min/mi)"] - target_pace).abs()
                best_row = rivals_df.sort_values(by="pace_gap", ascending=True).iloc[0]
                ai_picked_name = best_row["Rival Name"]

                conn = get_db()
                conn.execute("UPDATE users SET selected_rival = ? WHERE username = ?", (ai_picked_name, user))
                conn.commit()
                conn.close()
                st.success(f"AI matched you with **{ai_picked_name}** ({best_row['Pace (min/mi)']:.2f} min/mi)!")
                st.rerun()

        active_rival_name = saved_rival if saved_rival in rivals_df["Rival Name"].values else rivals_df.iloc[0]["Rival Name"]
        r_info = rivals_df[rivals_df["Rival Name"] == active_rival_name].iloc[0]

        st.divider()
        st.markdown(f"""
        <div class="rival-card">
            <h3>⚔️ Active Matchup: {saved_full_name} vs. {r_info['Rival Name']}</h3>
            <p><strong>Source:</strong> {r_info['Source']} • <strong>Benchmark:</strong> {r_info['Event / Activity']}</p>
        </div>
        """, unsafe_allow_html=True)

        # Send Competitive Nudge to Rival
        if r_info["Source"] == "RunningRivals Member":
            n1, n2 = st.columns([3, 1])
            nudge_msg = n1.selectbox(
                "Send a Competitive Nudge:",
                [
                    "Just logged a run — your move! 🔥",
                    "Coming for your 5K time this week ⚔️",
                    "Don't let your running streak break today! 🏃",
                    "See you on top of the weekly mileage board 🏆"
                ]
            )
            if n2.button("📣 Send Nudge", use_container_width=True):
                conn = get_db()
                conn.execute(
                    "INSERT INTO rival_nudges (sender_name, recipient_name, message, sent_at) VALUES (?, ?, ?, ?)",
                    (saved_full_name, r_info["Rival Name"], nudge_msg, today_str)
                )
                conn.commit()
                conn.close()
                st.success(f"Sent nudge to {r_info['Rival Name']}!")

        m1, m2, m3 = st.columns(3)
        r_pace = r_info["Pace (min/mi)"]
        if avg_pace is not None:
            diff = round(avg_pace - r_pace, 2)
            u_5k = int(avg_pace * 3.10686 * 60)
            r_5k = int(r_pace * 3.10686 * 60)
            sec_diff = u_5k - r_5k

            m1.metric(
                "Pace Comparison (min/mi)",
                f"{avg_pace:.2f} vs {r_pace:.2f}",
                delta=f"{abs(diff):.2f} min/mi {'faster' if diff <= 0 else 'slower'}",
                delta_color="normal" if diff <= 0 else "inverse"
            )
            m2.metric(
                "5K Equivalent Time",
                f"{format_seconds(u_5k)} vs {r_info['5K Est. Time']}",
                delta=f"{abs(sec_diff)}s {'ahead' if sec_diff <= 0 else 'behind'}",
                delta_color="normal" if sec_diff <= 0 else "inverse"
            )
        else:
            m1.metric("Pace Comparison (min/mi)", f"-- vs {r_pace:.2f}", delta="Log a run to compare")
            m2.metric("5K Equivalent Time", f"-- vs {r_info['5K Est. Time']}", delta="Log a run to compare")

        m3.metric("Rival Source", r_info["Source"])

        st.subheader("All Available Rivals")
        st.dataframe(rivals_df[["Rival Name", "Source", "Event / Activity", "Pace (min/mi)", "5K Est. Time"]], use_container_width=True, hide_index=True)

# ==============================================================================
# PAGE 3: LOG A RUN & TRAINING WEEKS LEADERBOARD (WITH TEAM FILTER & CHART)
# ==============================================================================
elif page == "📝 Log a Run & Training Weeks":
    st.title("📝 Log a Run & Training Weeks Leaderboard")
    with st.form("log_training_run", clear_on_submit=True):
        c1, c2, c3, c4, c5 = st.columns(5)
        r_date = c1.date_input("Date", value=datetime.today())
        r_type = c2.selectbox("Run Type", ["Training Run", "4x400m Repeats", "Long Run", "Tempo Run", "Easy Run", "Race"])
        r_miles = c3.number_input("Miles Run", min_value=0.1, max_value=100.0, value=4.0, step=0.1)
        r_mins = c4.number_input("Minutes Run", min_value=0.5, max_value=1000.0, value=30.0, step=0.5)
        r_title = c5.text_input("Notes / Workout Title", placeholder="e.g., Morning Run")

        if st.form_submit_button("Save Run & Extend Streak"):
            wk = get_week_id_from_date(r_date)
            conn = get_db()
            conn.execute(
                """INSERT INTO runs (username, run_date, miles, minutes, run_type, race_name, source, week_id)
                   VALUES (?, ?, ?, ?, ?, ?, 'Training Log', ?)""",
                (user, str(r_date), r_miles, r_mins, r_type, r_title.strip() or r_type, wk)
            )
            conn.execute(
                "UPDATE users SET shoe_miles = COALESCE(shoe_miles, 0) + ? WHERE username = ?",
                (r_miles, user)
            )
            conn.commit()
            conn.close()
            st.success(f"Logged {r_miles} miles ({r_mins} mins) for week {wk} and added to your {shoe_name}!")
            st.rerun()

    st.divider()
    st.subheader("🏆 Training Weeks Leaderboard (Total Weeks, Minutes & Miles)")
    conn = get_db()
    all_users_df = pd.read_sql_query("SELECT username, full_name, team_name FROM users", conn)
    all_runs_df = pd.read_sql_query("SELECT username, run_date, miles, minutes, run_type, race_name, week_id FROM runs", conn)
    conn.close()

    filter_crew = False
    if team_name:
        filter_crew = st.checkbox(f"🏫 Show only my Team Crew ({team_name})")

    lb_rows = []
    for _, u_r in all_users_df.iterrows():
        uname = u_r["username"]
        u_team = u_r["team_name"] if u_r.get("team_name") else "Independent"
        if filter_crew and u_team.lower() != team_name.lower():
            continue
        dname = u_r["full_name"] if u_r["full_name"] else uname
        u_runs = all_runs_df[all_runs_df["username"] == uname]
        wks = u_runs["week_id"].nunique() if not u_runs.empty else 0
        mins = round(u_runs["minutes"].sum(), 1) if not u_runs.empty else 0.0
        mls = round(u_runs["miles"].sum(), 2) if not u_runs.empty else 0.0
        lb_rows.append({
            "Runner": f"{dname} (You)" if uname == user else dname,
            "Team Crew": u_team,
            "Weeks Trained": wks,
            "Total Minutes Run": mins,
            "Total Miles Run": mls
        })

    if lb_rows:
        train_lb = pd.DataFrame(lb_rows).sort_values(
            by=["Weeks Trained", "Total Miles Run", "Total Minutes Run"],
            ascending=[False, False, False]
        ).reset_index(drop=True)
        train_lb.index += 1
        train_lb.index.name = "Rank"
        st.dataframe(train_lb, use_container_width=True)

    st.subheader("📊 Weekly Mileage Chart & Training Breakdown")
    if runs_df.empty:
        st.info("No runs logged yet. Log your first run above to start your training weeks and running streak!")
    else:
        weekly_summary = runs_df.groupby("week_id", as_index=False).agg(
            Runs=("id", "count"),
            Minutes=("minutes", "sum"),
            Miles=("miles", "sum")
        ).sort_values("week_id", ascending=True)

        st.bar_chart(weekly_summary.set_index("week_id")["Miles"])

        display_weekly = weekly_summary.sort_values("week_id", ascending=False).copy()
        display_weekly.columns = ["Training Week", "Runs Logged", "Total Minutes", "Total Miles"]
        st.dataframe(display_weekly, use_container_width=True, hide_index=True)

# ==============================================================================
# PAGE 4: 2026 ATHLETIC.NET RACES LEADERBOARD
# ==============================================================================
elif page == "🏅 2026 Athletic.net Leaderboard":
    st.title("🏅 2026 Athletic.net Races Leaderboard")
    st.caption("Grab 2026 race results from Athletic.net or add a 2026 race to rank on the board and unlock rivals.")

    with st.form("grab_2026_form"):
        c_s1, c_s2 = st.columns([3, 1])
        search_athlete_or_meet = c_s1.text_input("Search Runner Name or 2026 Meet on Athletic.net:", value=saved_full_name)
        submitted_grab = c_s2.form_submit_button("🔎 Grab 2026 Races")

    if submitted_grab and search_athlete_or_meet.strip():
        with st.spinner(f"Grabbing 2026 Athletic.net races for {search_athlete_or_meet.strip()}..."):
            added_cnt, ext_link = grab_2026_athletic_net_races(search_athlete_or_meet.strip())
            if added_cnt > 0:
                st.success(f"Grabbed {added_cnt} new 2026 race result(s) from Athletic.net!")
                st.rerun()
            else:
                st.warning(f"No new public 2026 race snippets auto-extracted for **{search_athlete_or_meet.strip()}**. [View directly on Athletic.net]({ext_link}) or add your 2026 race below:")

    with st.expander("➕ Add a 2026 Athletic.net Race Result Manually"):
        with st.form("add_2026_race_manual", clear_on_submit=True):
            m1, m2, m3, m4, m5 = st.columns(5)
            r26_athlete = m1.text_input("Runner Name", value=saved_full_name)
            r26_meet = m2.text_input("2026 Meet Name", placeholder="e.g., 2026 League Finals")
            r26_event = m3.selectbox("Event", ["800m", "1600m", "1 Mile", "3200m", "5K", "10K"])
            r26_time = m4.text_input("Official Time (MM:SS.ss)", placeholder="e.g., 17:45.20")
            r26_miles = m5.number_input("Distance (Miles)", min_value=0.1, max_value=50.0, value=3.11, step=0.01)

            if st.form_submit_button("Save 2026 Race"):
                parsed_mins = parse_time_to_minutes(r26_time)
                if not r26_meet.strip() or not parsed_mins:
                    st.error("Enter a meet name and valid time like 4:42.10 or 17:45.")
                else:
                    conn = get_db()
                    try:
                        conn.execute(
                            """INSERT INTO athletic_2026_races (athlete_name, meet_name, event_name, finish_time, minutes, miles, race_year)
                               VALUES (?, ?, ?, ?, ?, ?, 2026)""",
                            (r26_athlete.strip(), r26_meet.strip(), r26_event, r26_time.strip(), parsed_mins, r26_miles)
                        )
                        conn.commit()
                        st.success("2026 race added to the leaderboard!")
                    except Exception:
                        st.warning("This exact 2026 race entry is already on the leaderboard.")
                    conn.close()
                    st.rerun()

    conn = get_db()
    races_2026_df = pd.read_sql_query(
        "SELECT athlete_name, meet_name, event_name, finish_time, minutes, miles FROM athletic_2026_races WHERE race_year = 2026",
        conn
    )
    conn.close()

    if races_2026_df.empty:
        st.info("No 2026 races grabbed yet. Use the search bar above to pull 2026 Athletic.net races or add a 2026 race result.")
    else:
        races_2026_df["Pace (min/mi)"] = (races_2026_df["minutes"] / races_2026_df["miles"]).round(2)
        races_2026_df = races_2026_df.sort_values(by=["Pace (min/mi)", "minutes"], ascending=[True, True]).reset_index(drop=True)
        races_2026_df.index += 1
        races_2026_df.index.name = "Rank"
        display_2026 = races_2026_df[["athlete_name", "meet_name", "event_name", "finish_time", "Pace (min/mi)"]]
        display_2026.columns = ["Runner", "2026 Meet", "Event", "Official Time", "Pace (min/mi)"]
        st.dataframe(display_2026, use_container_width=True)

# ==============================================================================
# PAGE 5: DAILY CHALLENGES, DOUBLE OR NOTHING, & RUNNING STREAK PROTECTION
# ==============================================================================
elif page == "🎯 Daily Challenges & Streak":
    st.title("🎯 Daily Challenges & Running Streak")
    col_ch, col_st = st.columns([3, 2])

    with col_ch:
        st.subheader("Today's Daily Challenge")
        challenge = get_todays_challenge()

        if today_challenge_row is None:
            st.markdown(f"""
            <div class="card">
                <h4>Standard Challenge (+5 💎 Gems)</h4>
                <p><strong>{challenge['base_title']}</strong></p>
                <p>{challenge['base_desc']}</p>
            </div>
            """, unsafe_allow_html=True)

            b1, b2 = st.columns(2)
            with b1:
                if st.button("✅ Complete Standard Challenge (+5 Gems)"):
                    conn = get_db()
                    conn.execute(
                        "INSERT INTO challenge_logs (username, challenge_date, status, gems_earned) VALUES (?, ?, 'completed_standard', 5)",
                        (user, today_str)
                    )
                    conn.execute("UPDATE users SET gems = gems + 5 WHERE username = ?", (user,))
                    conn.commit()
                    conn.close()
                    st.rerun()

            with b2:
                if st.button("🎲 Go Double or Nothing (10 Gems or 0!)"):
                    conn = get_db()
                    conn.execute(
                        "INSERT INTO challenge_logs (username, challenge_date, status, gems_earned) VALUES (?, ?, 'double_or_nothing_active', 0)",
                        (user, today_str)
                    )
                    conn.commit()
                    conn.close()
                    st.rerun()

        else:
            status = today_challenge_row[1]
            if status == "double_or_nothing_active":
                st.markdown(f"""
                <div class="rival-card">
                    <h4>🎲 DOUBLE OR NOTHING ACTIVE (10 💎 Gems on the Line!)</h4>
                    <p><strong>{challenge['hard_title']}</strong></p>
                    <p>{challenge['hard_desc']}</p>
                </div>
                """, unsafe_allow_html=True)

                d1, d2 = st.columns(2)
                with d1:
                    if st.button("🏆 I Completed the Harder Challenge! (+10 Gems)"):
                        conn = get_db()
                        conn.execute(
                            "UPDATE challenge_logs SET status = 'completed_double', gems_earned = 10 WHERE id = ?",
                            (today_challenge_row[0],)
                        )
                        conn.execute("UPDATE users SET gems = gems + 10 WHERE username = ?", (user,))
                        conn.commit()
                        conn.close()
                        st.rerun()
                with d2:
                    if st.button("💀 Failed / Forfeit Challenge (0 Gems)"):
                        conn = get_db()
                        conn.execute(
                            "UPDATE challenge_logs SET status = 'failed_double', gems_earned = 0 WHERE id = ?",
                            (today_challenge_row[0],)
                        )
                        conn.commit()
                        conn.close()
                        st.rerun()

            elif status == "completed_standard":
                st.success("🎉 You completed today's challenge and earned **+5 Gems**! Come back tomorrow for a new challenge.")
            elif status == "completed_double":
                st.success("🔥 CLUTCH! You won Double or Nothing today and earned **+10 Gems**!")
            elif status == "failed_double":
                st.error("💀 Double or Nothing lost today (0 Gems earned). Try again tomorrow!")

    with col_st:
        st.subheader("🔥 Running Streak & Gem Shop")
        st.markdown(f"""
        <div class="card">
            <h3>Current Streak: {current_streak} Day(s)</h3>
            <p>Log a run every day to build your streak. If you miss a day, use Gems to protect your streak!</p>
            <p><strong>💎 Your Gems:</strong> {user_gems} Gems<br>
            <strong>🧊 Streak Freezes Available:</strong> {streak_freezes}</p>
        </div>
        """, unsafe_allow_html=True)

        if st.button("🧊 Buy Streak Freeze (15 Gems)"):
            if user_gems >= 15:
                conn = get_db()
                conn.execute(
                    "UPDATE users SET gems = gems - 15, streak_freezes = streak_freezes + 1 WHERE username = ?",
                    (user,)
                )
                conn.commit()
                conn.close()
                st.success("Purchased 1 Streak Freeze for 15 Gems!")
                st.rerun()
            else:
                st.error("You need 15 Gems to buy a Streak Freeze. Complete daily challenges to earn Gems!")

        frozen_set = set(d.strip() for d in frozen_dates_csv.split(",") if d.strip())
        if yesterday_str not in run_dates_list and yesterday_str not in frozen_set:
            st.warning(f"Missed yesterday ({yesterday_str})? Use a Streak Freeze to bridge the gap:")
            if st.button(f"🛡️ Protect Streak for Yesterday ({yesterday_str})"):
                if streak_freezes > 0:
                    frozen_set.add(yesterday_str)
                    new_csv = ",".join(sorted(frozen_set))
                    conn = get_db()
                    conn.execute(
                        "UPDATE users SET streak_freezes = streak_freezes - 1, frozen_dates = ? WHERE username = ?",
                        (new_csv, user)
                    )
                    conn.commit()
                    conn.close()
                    st.success(f"Streak protected for {yesterday_str}!")
                    st.rerun()
                else:
                    st.error("You don't have any Streak Freezes. Buy one above for 15 Gems first!")
