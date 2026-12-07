import hashlib
import io
import json
import math
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
import libsql_experimental as libsql
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

st.set_page_config(
    page_title="Running Rivals | Cross-Team Rivals, Negative Splits & Athletic.net Course Converter",
    page_icon="🏃",
    layout="wide",
)


# ---------------------------------------------------------
# Database & Schema Migration Helpers
# ---------------------------------------------------------
def safe_sync(conn):
    if hasattr(conn, "sync"):
        try:
            conn.sync()
        except ValueError:
            pass


def get_db(sync_first: bool = False):
    url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    if url and token:
        conn = libsql.connect("runningrivels.db", sync_url=url, auth_token=token)
        if sync_first:
            safe_sync(conn)
        return conn
    return libsql.connect("runningrivels.db")


@st.cache_resource
def init_db():
    conn = get_db(sync_first=True)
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
            weekly_goal REAL DEFAULT 25.0,
            goal_race_name TEXT DEFAULT '',
            goal_race_date TEXT DEFAULT '',
            pr_100 TEXT DEFAULT '',
            pr_400 TEXT DEFAULT ''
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
            shoe TEXT DEFAULT '',
            start_lat REAL DEFAULT NULL,
            start_lon REAL DEFAULT NULL,
            end_lat REAL DEFAULT NULL,
            end_lon REAL DEFAULT NULL,
            rpe INTEGER DEFAULT 5,
            soreness TEXT DEFAULT 'Fresh',
            elev_gain_ft REAL DEFAULT 0.0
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
    cur.execute("""
        CREATE TABLE IF NOT EXISTS kudos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            giver TEXT NOT NULL,
            UNIQUE(run_id, giver)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS crew_goals (
            team TEXT PRIMARY KEY,
            goal_title TEXT NOT NULL,
            target_miles REAL NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS course_profiles (
            course_name TEXT PRIMARY KEY,
            distance_mi REAL NOT NULL,
            rating_factor REAL NOT NULL,
            sample_count INTEGER DEFAULT 0,
            raw_sample TEXT DEFAULT ''
        )
    """)

    for alter_sql in [
        "ALTER TABLE users ADD COLUMN weekly_goal REAL DEFAULT 25.0",
        "ALTER TABLE users ADD COLUMN goal_race_name TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN goal_race_date TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_100 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_400 TEXT DEFAULT ''",
        "ALTER TABLE runs ADD COLUMN shoe TEXT DEFAULT ''",
        "ALTER TABLE runs ADD COLUMN start_lat REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN start_lon REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN end_lat REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN end_lon REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN rpe INTEGER DEFAULT 5",
        "ALTER TABLE runs ADD COLUMN soreness TEXT DEFAULT 'Fresh'",
        "ALTER TABLE runs ADD COLUMN elev_gain_ft REAL DEFAULT 0.0",
    ]:
        try:
            cur.execute(alter_sql)
        except Exception:
            pass

    conn.commit()
    safe_sync(conn)
    return True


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
    if not time_str:
        return None
    s = str(time_str).strip().lower().rstrip("s")
    try:
        if ":" not in s:
            val = float(s)
            return val if val > 0 else None
        parts = [float(p) for p in s.split(":")]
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
# Universal Athletic.net Course & Meet Converter Engine
# ---------------------------------------------------------
# Built-in baseline factors normalized relative to a flat Track 5000m (1.0000)
BUILTIN_COURSES = {
    "Woodbridge Cross Country Classic (SilverLakes 3.0 mi)": {"dist_mi": 3.00, "factor": 0.9220},
    "Mt. SAC Cross Country Course (2.93 / 3.0 mi)": {"dist_mi": 2.93, "factor": 0.9850},
    "Woodward Park State Meet Course (Fresno 5000m)": {"dist_mi": 3.10686, "factor": 1.0120},
    "Crystal Springs Cross Country Course (2.95 mi)": {"dist_mi": 2.95, "factor": 0.9920},
    "Stanford Golf Course Invitational (5000m)": {"dist_mi": 3.10686, "factor": 1.0060},
    "Balboa Park / Foot Locker Nationals (5000m)": {"dist_mi": 3.10686, "factor": 1.0240},
    "Van Cortlandt Park Championship Course (5000m)": {"dist_mi": 3.10686, "factor": 1.0310},
    "Van Cortlandt Park Varsity (2.5 mi)": {"dist_mi": 2.50, "factor": 0.8180},
    "Glendoveer NXR Northwest Course (5000m)": {"dist_mi": 3.10686, "factor": 1.0180},
    "Flat Track 5000m (Benchmark 1.000)": {"dist_mi": 3.10686, "factor": 1.0000},
    "Flat Track 3200m (2 Mile)": {"dist_mi": 1.98839, "factor": 0.6190},
    "Flat Track 1600m (1 Mile)": {"dist_mi": 0.99419, "factor": 0.2920},
}


def parse_athletic_net_results_block(raw_text: str, max_runners: int = 50):
    """
    Universal parser for ANY Athletic.net Course Records, Meet Results, or Team Season Best table.
    Handles multi-line copied browser blocks (rank, grade, age, initials, athlete name, school, time, PB/SB)
    as well as single-line formats, extracting up to 50 (normalized_name, display_name, seconds) records.
    """
    if not raw_text or not raw_text.strip():
        return [], []

    cleaned = re.sub(r"<[^>]+>", "\n", raw_text)
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]

    named_runners = []
    all_times_sec = []
    time_pattern = re.compile(r"\b(\d{1,2}:\d{2}(?:\.\d{1,2})?)\b")

    noise_tokens = {
        "pb", "sb", "pr", "sr", "jr", "so", "fr", "m", "f", "yr", "gr", "age",
        "mens", "womens", "boys", "girls", "varsity", "jv", "frosh", "soph",
    }

    for idx, ln in enumerate(lines):
        matches = time_pattern.findall(ln)
        if not matches:
            continue

        chosen_sec = None
        chosen_str = None
        for m in matches:
            sec = parse_time_to_seconds(m)
            # Accept any race time from 1:30 (800m) to 59:59 (10K+ XC)
            if sec and 90.0 <= sec <= 3600.0:
                chosen_sec = sec
                chosen_str = m
                break
        if not chosen_sec:
            continue

        all_times_sec.append(chosen_sec)

        # Look for athlete name on the same line before the time, OR in the preceding 1-3 lines
        # (when copied from Athletic.net's responsive web table)
        candidate_pool = []
        before_time = ln.split(chosen_str)[0].strip()
        if before_time:
            candidate_pool.append(before_time)
        for back in range(1, 4):
            if idx - back >= 0:
                prev_ln = lines[idx - back]
                if not time_pattern.search(prev_ln):
                    candidate_pool.append(prev_ln)

        found_name = ""
        for cand in candidate_pool:
            # Split by tabs, pipes, bullets, or double spaces
            parts = re.split(r"[\t|•·]+|\s{2,}", cand)
            for p in parts:
                p_clean = re.sub(r"^\d+[\.\)]\s*", "", p).strip()
                words = p_clean.split()
                # Filter out pure numbers, 2-letter initials (like AA), or noise words
                alpha_words = [
                    w for w in words
                    if any(c.isalpha() for c in w)
                    and w.lower().strip(".") not in noise_tokens
                    and not (len(w) == 2 and w.isupper())
                ]
                if len(alpha_words) >= 2:
                    found_name = " ".join(alpha_words[:3])
                    break
            if found_name:
                break

        if found_name:
            named_runners.append((found_name.lower(), found_name, chosen_sec))

        if len(all_times_sec) >= max_runners:
            break

    return named_runners[:max_runners], all_times_sec[:max_runners]


def fetch_athletic_net_url_text(url: str) -> str:
    req = urllib.request.Request(
        url.strip(),
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        },
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def compute_50_runner_course_conversion(
    named_a,
    times_a,
    named_b,
    times_b,
    input_time_a_sec: float,
):
    """
    Converts any time from Race/Course A to Race/Course B using up to 50 Athletic.net runner times:
    1. Matches runners who raced BOTH Course A and Course B (paired runner-by-runner median ratio).
    2. If fewer than 2 shared runners appear, uses Top-50 rank-paired median ratio across both races.
    """
    map_a = {norm: (orig, sec) for norm, orig, sec in named_a}
    map_b = {norm: (orig, sec) for norm, orig, sec in named_b}
    shared_keys = sorted(set(map_a.keys()) & set(map_b.keys()))

    paired_rows = []
    if len(shared_keys) >= 2:
        ratios = []
        for k in shared_keys:
            orig_name, sec_a = map_a[k]
            _, sec_b = map_b[k]
            ratios.append(sec_b / sec_a)
            paired_rows.append({
                "Matched Athletic.net Runner": orig_name,
                "Race A Time": format_seconds_to_pace(sec_a, True),
                "Race B Time": format_seconds_to_pace(sec_b, True),
                "Diff (B - A)": f"{sec_b - sec_a:+.1f}s",
            })
        ratios.sort()
        median_ratio = ratios[len(ratios) // 2]
        converted_sec = input_time_a_sec * median_ratio
        method_label = (
            f"Matched {len(shared_keys)} shared Athletic.net athletes who ran both courses "
            f"(Conversion Multiplier: {median_ratio:.4f}x)"
        )
        return converted_sec, median_ratio, method_label, pd.DataFrame(paired_rows)

    s_a = sorted(times_a)
    s_b = sorted(times_b)
    n = min(len(s_a), len(s_b), 50)
    s_a = s_a[:n]
    s_b = s_b[:n]

    med_a = s_a[n // 2]
    med_b = s_b[n // 2]

    rank_ratios = [s_b[i] / s_a[i] for i in range(n)]
    rank_ratios.sort()
    median_rank_ratio = rank_ratios[len(rank_ratios) // 2]

    converted_sec = input_time_a_sec * median_rank_ratio
    method_label = (
        f"Compared Top {n} Athletic.net finishers per race "
        f"(Median A: {format_seconds_to_pace(med_a)} vs. Median B: {format_seconds_to_pace(med_b)} | Multiplier: {median_rank_ratio:.4f}x)"
    )
    return converted_sec, median_rank_ratio, method_label, pd.DataFrame()


# ---------------------------------------------------------
# Cross-Event Performance Equalizer (100m Sprinter vs 1600m/5K)
# ---------------------------------------------------------
EVENT_BENCHMARKS = {
    "100m": {"meters": 100.0, "elite_sec": 9.80, "dev_sec": 13.80},
    "200m": {"meters": 200.0, "elite_sec": 19.80, "dev_sec": 28.50},
    "400m": {"meters": 400.0, "elite_sec": 44.00, "dev_sec": 65.00},
    "800m": {"meters": 800.0, "elite_sec": 102.00, "dev_sec": 160.00},
    "1600m (1 Mile)": {"meters": 1609.34, "elite_sec": 225.00, "dev_sec": 365.00},
    "3200m (2 Mile)": {"meters": 3218.69, "elite_sec": 485.00, "dev_sec": 800.00},
    "5000m (5K XC)": {"meters": 5000.0, "elite_sec": 775.00, "dev_sec": 1320.00},
}


def compute_cross_event_points(event_name: str, time_sec: float) -> float:
    ref = EVENT_BENCHMARKS[event_name]
    elite = ref["elite_sec"]
    dev = ref["dev_sec"]
    ratio = math.sqrt(0.5)
    zero_sec = (dev - ratio * elite) / (1.0 - ratio)
    if time_sec >= zero_sec:
        return 0.0
    pts = 1000.0 * (((zero_sec - time_sec) / (zero_sec - elite)) ** 2)
    return round(max(pts, 0.0), 1)


def convert_points_to_event_seconds(points: float, target_event: str) -> float:
    ref = EVENT_BENCHMARKS[target_event]
    elite = ref["elite_sec"]
    dev = ref["dev_sec"]
    ratio = math.sqrt(0.5)
    zero_sec = (dev - ratio * elite) / (1.0 - ratio)
    if points <= 0:
        return zero_sec
    frac = math.sqrt(points / 1000.0)
    return zero_sec - frac * (zero_sec - elite)


# ---------------------------------------------------------
# Positive / Even / Negative Split Generator (Every Race)
# ---------------------------------------------------------
ALL_RACE_DISTANCES = {
    "400m": 400.0,
    "800m": 800.0,
    "1500m": 1500.0,
    "1600m (1 Mile)": 1600.0,
    "3000m": 3000.0,
    "3200m (2 Mile)": 3200.0,
    "5000m (5K)": 5000.0,
    "8000m (8K XC)": 8000.0,
    "10000m (10K)": 10000.0,
    "Half Marathon (13.1 mi)": 21097.5,
    "Marathon (26.2 mi)": 42195.0,
}


def build_split_strategy_table(
    total_meters: float,
    total_seconds: float,
    strategy: str,
    shift_pct: float,
):
    if total_meters <= 5000.0:
        unit_meters = 400.0
        unit_label = "Lap"
    else:
        unit_meters = 1609.344
        unit_label = "Mile"

    num_full = int(total_meters // unit_meters)
    rem_meters = total_meters - (num_full * unit_meters)

    segments = [
        (f"{unit_label} {i + 1} ({int(round((i + 1) * unit_meters))}m)" if unit_label == "Lap" else f"Mile {i + 1}", unit_meters)
        for i in range(num_full)
    ]
    if rem_meters > 10.0:
        if unit_label == "Lap":
            segments.append((f"Final {int(round(rem_meters))}m", rem_meters))
        else:
            segments.append((f"Final {rem_meters / 1609.344:.2f} mi", rem_meters))

    n_seg = len(segments)
    if n_seg == 0:
        return pd.DataFrame(), 0.0

    delta = shift_pct / 100.0
    raw_weights = []
    for i in range(n_seg):
        progress = -1.0 + (2.0 * i / max(n_seg - 1, 1))
        if "Negative" in strategy:
            w = 1.0 - (delta / 2.0) * progress
        elif "Positive" in strategy:
            w = 1.0 + (delta / 2.0) * progress
        else:
            w = 1.0
        raw_weights.append(max(w, 0.5))

    weighted_meters = sum(segments[i][1] * raw_weights[i] for i in range(n_seg))
    base_sec_per_meter = total_seconds / weighted_meters

    rows = []
    cum_sec = 0.0
    first_400_sec = 0.0
    for i, (seg_name, seg_m) in enumerate(segments):
        seg_sec = seg_m * base_sec_per_meter * raw_weights[i]
        cum_sec += seg_sec
        pace_per_mile = (seg_sec / seg_m) * 1609.344
        if i == 0:
            first_400_sec = (seg_sec / seg_m) * 400.0
        rows.append({
            "Segment": seg_name,
            "Segment Split": format_seconds_to_pace(seg_sec, True),
            "Pace (/mi)": f"{format_seconds_to_pace(pace_per_mile)} /mi",
            "Cumulative Clock": format_seconds_to_pace(cum_sec, True),
        })

    return pd.DataFrame(rows), first_400_sec


# ---------------------------------------------------------
# AdSense Display Slot Helper
# ---------------------------------------------------------
def render_adsense_slot(ad_slot_id: str = ""):
    if not ad_slot_id:
        return
    html_code = f"""
    <div style="text-align:center; margin: 8px 0;">
      <script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-8959255234600715"
           crossorigin="anonymous"></script>
      <ins class="adsbygoogle"
           style="display:block"
           data-ad-client="ca-pub-8959255234600715"
           data-ad-slot="{ad_slot_id}"
           data-ad-format="auto"
           data-full-width-responsive="true"></ins>
      <script>(adsbygoogle = window.adsbygoogle || []).push({{}});</script>
    </div>
    """
    components.html(html_code, height=110)


# ---------------------------------------------------------
# Shareable 1080x1920 Story Card PNG Generator
# ---------------------------------------------------------
def generate_story_card_png(title: str, subtitle: str, rows: list[tuple[str, str]]):
    if not HAS_PIL:
        return None
    img = Image.new("RGB", (1080, 1920), color=(11, 19, 43))
    draw = ImageDraw.Draw(img)

    try:
        font_lg = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 64)
        font_md = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 44)
        font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34)
    except Exception:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()
        font_sm = ImageFont.load_default()

    draw.rectangle([60, 120, 1020, 320], fill=(28, 37, 65), outline=(56, 189, 248), width=4)
    draw.text((100, 155), title, fill=(248, 250, 252), font=font_lg)
    draw.text((100, 240), subtitle, fill=(56, 189, 248), font=font_sm)

    y = 400
    for label, val in rows:
        draw.rounded_rectangle([60, y, 1020, y + 185], radius=24, fill=(28, 37, 65))
        draw.text((100, y + 32), label, fill=(148, 163, 184), font=font_sm)
        draw.text((100, y + 92), val, fill=(248, 250, 252), font=font_md)
        y += 225

    draw.text((280, 1780), "runningrivels.com", fill=(56, 189, 248), font=font_md)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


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
    a, b, c = 0.000104, 0.182258, -4.60 - target_vo2
    disc = max(b * b - 4 * a * c, 0.0)
    v_m_per_min = (-b + math.sqrt(disc)) / (2 * a)
    meters_per_sec = v_m_per_min / 60.0
    return 1609.344 / meters_per_sec


# ---------------------------------------------------------
# GPX File Parser with Elevation Gain, GAP, Splits & Privacy Trim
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
        ele_m = None

        time_el = pt.find("gpx:time", ns)
        if time_el is None:
            time_el = pt.find("{*}time")
        if time_el is not None and time_el.text:
            clean_ts = time_el.text.replace("Z", "+00:00")
            try:
                ts = datetime.fromisoformat(clean_ts)
            except ValueError:
                pass

        ele_el = pt.find("gpx:ele", ns)
        if ele_el is None:
            ele_el = pt.find("{*}ele")
        if ele_el is not None and ele_el.text:
            try:
                ele_m = float(ele_el.text)
            except ValueError:
                pass

        points.append((lat, lon, ts, ele_m))

    cum_distances = [0.0]
    total_meters = 0.0
    elev_gain_meters = 0.0
    mile_splits = []
    current_mile = 1
    mile_start_time = points[0][2]

    for i in range(1, len(points)):
        seg_m = haversine_meters(points[i - 1][0], points[i - 1][1], points[i][0], points[i][1])
        total_meters += seg_m
        cum_distances.append(total_meters)

        if points[i][3] is not None and points[i - 1][3] is not None:
            d_ele = points[i][3] - points[i - 1][3]
            if d_ele > 1.0:
                elev_gain_meters += d_ele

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
    elev_gain_ft = round(elev_gain_meters * 3.28084, 0)

    valid_ts = [p[2] for p in points if p[2] is not None]
    if len(valid_ts) >= 2:
        elapsed_seconds = (valid_ts[-1] - valid_ts[0]).total_seconds()
        minutes = round(max(elapsed_seconds / 60.0, 0.1), 1)
        run_date = valid_ts[0].date()
    else:
        minutes = 0.0
        run_date = datetime.now().date()

    gap_pace_str = ""
    if miles > 0 and minutes > 0:
        actual_pace_sec = (minutes * 60.0) / miles
        climb_per_mile = elev_gain_ft / miles
        adjustment_sec = (climb_per_mile / 100.0) * 12.0
        flat_equiv_sec = max(actual_pace_sec - adjustment_sec, 180.0)
        gap_pace_str = format_seconds_to_pace(flat_equiv_sec)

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
        "elev_gain_ft": elev_gain_ft,
        "gap_pace": gap_pace_str,
        "start_lat": points[0][0],
        "start_lon": points[0][1],
        "end_lat": points[-1][0],
        "end_lon": points[-1][1],
        "map_df": pd.DataFrame(trimmed_coords, columns=["lat", "lon"]),
        "splits_df": pd.DataFrame(mile_splits),
    }


def find_matched_course_comparison(my_runs, new_miles, new_minutes, s_lat, s_lon, e_lat, e_lon):
    if s_lat is None or e_lat is None:
        return None
    matches = []
    for r in my_runs:
        if r[6] is not None and r[8] is not None:
            dist_diff = abs(float(r[2]) - new_miles)
            start_gap = haversine_meters(s_lat, s_lon, float(r[6]), float(r[7]))
            end_gap = haversine_meters(e_lat, e_lon, float(r[8]), float(r[9]))
            if dist_diff <= 0.25 and start_gap <= 150.0 and end_gap <= 150.0:
                matches.append(r)

    if not matches:
        return None

    prev = matches[0]
    prev_sec = float(prev[3]) * 60.0
    curr_sec = new_minutes * 60.0
    diff_sec = round(prev_sec - curr_sec)
    if diff_sec > 0:
        return f"Course Match #{len(matches) + 1}: {diff_sec}s faster than your {prev[1]} run on this route!"
    elif diff_sec < 0:
        return f"Course Match #{len(matches) + 1}: {abs(diff_sec)}s slower than your {prev[1]} run on this route."
    return f"Course Match #{len(matches) + 1}: Exact tie with your {prev[1]} effort!"


# ---------------------------------------------------------
# Reusable Help Popover Center
# ---------------------------------------------------------
def render_help_center(webhook_url: str = ""):
    with st.popover("❓ Help & Watch Setup", use_container_width=False):
        st.markdown("### Running Rivals Help Center")
        h_watch, h_shortcut, h_anet, h_rival = st.tabs([
            "⌚ Apple Watch",
            "📱 Free Shortcut",
            "📊 Athletic.net Converter",
            "⚔️ Cross-Team Rivals",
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

        with h_anet:
            st.markdown("**Convert Any Two Races or Courses on Athletic.net**")
            st.markdown(
                "1. Use **Preset Courses** (Woodbridge, Mt. SAC, Woodward Park, Crystal Springs, Stanford, Balboa Park, Van Cortlandt) "
                "OR select **Custom Athletic.net Race (Paste 50 Times)**.\n"
                "2. On **Athletic.net**, open any meet or course record page, highlight the **Top 50 runners**, copy (`Ctrl+C`), and paste directly into the box.\n"
                "3. Save your calibrated course to the shared database so anyone on Running Rivals can convert times to or from that course anytime."
            )

        with h_rival:
            st.markdown("**Cross-School Rivals & 100m vs. 1600m Equalizer**")
            st.markdown(
                "- **Rivals Anywhere:** Lock in any runner on Running Rivals—whether they're on your squad or a rival school.\n"
                "- **Negative & Positive Splits:** Build custom pacing plans for every race from `400m` to the `Marathon`."
            )


# ---------------------------------------------------------
# Track Splits (Positive/Even/Negative), Audio Timer, VDOT & Warm-Up
# ---------------------------------------------------------
def render_splits_and_vdot_tools(default_5k_pr: str = "18:30"):
    sub_splits, sub_vdot, sub_timer, sub_warmup, sub_guides = st.tabs([
        "⏱️ Positive / Negative Splits",
        "📈 VDOT & Workouts",
        "🔊 Split Timer",
        "🏁 Meet Warm-Up",
        "📚 Pacing Guides",
    ])

    with sub_splits:
        c1, c2 = st.columns(2)
        with c1:
            distance_choice = st.selectbox(
                "Race Distance (Every Track & Road Event)",
                list(ALL_RACE_DISTANCES.keys()),
                index=3,
            )
        with c2:
            goal_time_str = st.text_input("Goal Finish Time (MM:SS or HH:MM:SS)", value="5:00")

        s1, s2 = st.columns([1.3, 1])
        with s1:
            split_strategy = st.radio(
                "Split Pacing Strategy",
                ["Even Splits", "Negative Split (Finish Faster)", "Positive Split (Bank Time Early)"],
                horizontal=True,
            )
        with s2:
            if split_strategy == "Even Splits":
                shift_pct = 0.0
                st.caption("Equal pace from gun to tape.")
            else:
                shift_pct = st.slider(
                    "Split Differential (% faster half)",
                    min_value=1.0,
                    max_value=10.0,
                    value=3.0,
                    step=0.5,
                )

        total_meters = ALL_RACE_DISTANCES[distance_choice]
        total_seconds = parse_time_to_seconds(goal_time_str)

        if not total_seconds or total_seconds <= 0:
            st.warning("Enter your goal time as MM:SS (for example, 4:45 or 17:30) or HH:MM:SS (e.g., 1:24:00).")
            lap_400_sec = 75.0
        else:
            avg_sec_per_meter = total_seconds / total_meters
            avg_400_sec = avg_sec_per_meter * 400.0
            avg_200_sec = avg_sec_per_meter * 200.0
            avg_mile_sec = avg_sec_per_meter * 1609.344

            splits_df, opening_400 = build_split_strategy_table(
                total_meters,
                total_seconds,
                split_strategy,
                shift_pct,
            )
            lap_400_sec = opening_400 if opening_400 > 0 else avg_400_sec

            m1, m2, m3 = st.columns(3)
            m1.metric("Avg 200m Pace", format_seconds_to_pace(avg_200_sec, True))
            m2.metric("Avg 400m Pace", format_seconds_to_pace(avg_400_sec, True))
            m3.metric("Avg Mile Pace", format_seconds_to_pace(avg_mile_sec, True))

            if not splits_df.empty:
                st.dataframe(splits_df, use_container_width=True, hide_index=True)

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

    with sub_timer:
        st.caption("Track-side split stopwatch with automatic audio beep every target lap.")
        target_lap_sec = st.number_input("Target Lap Beep Interval (seconds)", min_value=15.0, max_value=600.0, value=round(lap_400_sec, 1), step=0.5)
        timer_html = f"""
        <div style="background:#1c2541; color:#f8fafc; padding:18px; border-radius:12px; font-family:sans-serif;">
          <div style="font-size:42px; font-weight:bold; text-align:center; margin-bottom:12px;" id="clock">00:00.0</div>
          <div style="display:flex; gap:10px; justify-content:center; margin-bottom:14px;">
            <button onclick="startTimer()" style="background:#22c55e; color:#000; border:none; padding:10px 18px; border-radius:8px; font-weight:bold; cursor:pointer;">Start</button>
            <button onclick="recordLap()" style="background:#38bdf8; color:#000; border:none; padding:10px 18px; border-radius:8px; font-weight:bold; cursor:pointer;">Record Lap</button>
            <button onclick="resetTimer()" style="background:#ef4444; color:#fff; border:none; padding:10px 18px; border-radius:8px; font-weight:bold; cursor:pointer;">Reset</button>
          </div>
          <div id="laps" style="font-size:15px; max-height:160px; overflow-y:auto;"></div>
        </div>
        <script>
          let startTime = 0, elapsed = 0, timerId = null, lastLapTime = 0, lapCount = 0, lastBeepIndex = 0;
          const targetBeepMs = {target_lap_sec} * 1000;

          function playBeep() {{
            try {{
              const ctx = new (window.AudioContext || window.webkitAudioContext)();
              const osc = ctx.createOscillator();
              osc.type = 'sine';
              osc.frequency.setValueAtTime(880, ctx.currentTime);
              osc.connect(ctx.destination);
              osc.start();
              osc.stop(ctx.currentTime + 0.2);
            }} catch(e) {{}}
          }}

          function fmt(ms) {{
            const totalSec = ms / 1000;
            const m = Math.floor(totalSec / 60);
            const s = (totalSec % 60).toFixed(1).padStart(4, '0');
            return String(m).padStart(2, '0') + ':' + s;
          }}

          function update() {{
            const now = Date.now();
            elapsed = now - startTime;
            document.getElementById('clock').innerText = fmt(elapsed);
            const beepIdx = Math.floor(elapsed / targetBeepMs);
            if (beepIdx > lastBeepIndex) {{
              lastBeepIndex = beepIdx;
              playBeep();
            }}
          }}

          function startTimer() {{
            if (timerId) return;
            startTime = Date.now() - elapsed;
            timerId = setInterval(update, 50);
          }}

          function recordLap() {{
            if (!elapsed) return;
            lapCount += 1;
            const split = elapsed - lastLapTime;
            lastLapTime = elapsed;
            const div = document.getElementById('laps');
            div.innerHTML = '<div><b>Lap ' + lapCount + ':</b> ' + fmt(split) + ' (Total: ' + fmt(elapsed) + ')</div>' + div.innerHTML;
          }}

          function resetTimer() {{
            clearInterval(timerId);
            timerId = null;
            elapsed = 0; lastLapTime = 0; lapCount = 0; lastBeepIndex = 0;
            document.getElementById('clock').innerText = '00:00.0';
            document.getElementById('laps').innerHTML = '';
          }}
        </script>
        """
        components.html(timer_html, height=270)

    with sub_warmup:
        st.markdown("**🏁 Interactive Meet-Day Warm-Up Routine**")
        race_ev = st.selectbox("Select Today's Event", ["800m / 1600m (Mid-Distance)", "3200m / 5K Cross Country"])
        if "800m" in race_ev:
            steps = [
                "T-60 min: Sip 8–12 oz water/electrolytes; pin hip number & check spike length",
                "T-45 min: 10–12 min easy shakeout jog + light calf/hip mobility",
                "T-25 min: Dynamic drills (A-skips, B-skips, high knees, butt kicks, leg swings)",
                "T-15 min: Put on racing spikes + 4 × 100m progressive strides @ mile pace",
                "T-5 min: Check in with clerk of course & stay loose",
            ]
        else:
            steps = [
                "T-65 min: Course walk (check sharp turns, hills & footing) + sip water",
                "T-45 min: 12–15 min progressive warm-up jog with team",
                "T-25 min: Dynamic drills (leg swings, carioca, lunges, skipping)",
                "T-15 min: Lace spikes/flats + 4 × 100m strides @ 5K race rhythm",
                "T-5 min: Final team huddle at starting box",
            ]
        for idx, s in enumerate(steps):
            st.checkbox(s, key=f"wu_{race_ev}_{idx}")

    with sub_guides:
        st.markdown("**📚 Race Pacing & Training Playbook**")
        with st.expander("Negative vs. Positive Splits: Which Wins More Races?"):
            st.write(
                "Nearly every world record from the 1500m to the Marathon was run with a slight **negative split** (1–2% faster second half), "
                "avoiding early lactate buildup. High school championship XC races often reward a controlled **even or slight negative split** "
                "over the second half of the course."
            )
        with st.expander("Sub-18:00 5K Cross Country Pacing Strategy (5:47 /mi)"):
            st.write(
                "A sub-18:00 5K averages **5:47 per mile**. Run the first mile controlled in **5:45–5:50** rather than sprinting "
                "the opening straightaway, lock onto a teammate's shoulder during Mile 2, and surge over the crest of hills."
            )
        with st.expander("Summer Base Building & The 10% Rule"):
            st.write(
                "Increase weekly mileage by no more than **10% per week**, keep 80% of runs in your Easy (E) zone, "
                "and take a cutback recovery week (75% volume) every 4th week to prevent shin splints and stress reactions."
            )


# ---------------------------------------------------------
# App Initialization & Session State
# ---------------------------------------------------------
init_db()

if "user" not in st.session_state:
    st.session_state["user"] = None

query_crew = st.query_params.get("crew", "").strip()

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
    st.caption("Cross-Team Rivalries • Universal Athletic.net Course Converter • Negative/Positive Splits • VDOT")
with hdr_right:
    st.write("")
    active_webhook = ""
    if st.session_state["user"]:
        u_curr = st.session_state["user"]
        active_webhook = f"https://runningrivels.com/webhook/watch?user={u_curr}&token={make_watch_token(u_curr)}"
    render_help_center(active_webhook)

# ---------------------------------------------------------
# Logged-Out Landing View (Supports ?crew=TeamName Links)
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
                    conn = get_db(sync_first=True)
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
                new_team = st.text_input(
                    "Team / School Crew (optional)",
                    value=query_crew,
                    placeholder="e.g., Ramona XC",
                )
                if st.form_submit_button("Create Account"):
                    if not new_u.strip() or not new_p:
                        st.error("Username and password are required.")
                    else:
                        conn = get_db(sync_first=True)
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
                            safe_sync(conn)
                            st.session_state["user"] = new_u.strip()
                            st.rerun()

        st.divider()
        conn = get_db()
        cur = conn.cursor()
        if query_crew:
            st.subheader(f"🔥 {query_crew} Crew Mileage Leaders")
            cur.execute("""
                SELECT u.username, u.team, COALESCE(SUM(r.miles), 0) as total_miles, COUNT(r.id) as run_count
                FROM users u
                LEFT JOIN runs r ON u.username = r.username
                WHERE u.team = ?
                GROUP BY u.username, u.team
                ORDER BY total_miles DESC
                LIMIT 15
            """, (query_crew,))
        else:
            st.subheader("🔥 Live Community Mileage Leaders")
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
conn = get_db(sync_first=True)
cur = conn.cursor()

cur.execute(
    "SELECT team, pr_1600, pr_3200, pr_5k, rival, weekly_goal, goal_race_name, goal_race_date, pr_100, pr_400 "
    "FROM users WHERE username = ?",
    (username,),
)
user_profile = cur.fetchone() or ("", "", "", "", "", 25.0, "", "", "", "")
user_team, pr_1600, pr_3200, pr_5k, user_rival, weekly_goal, goal_race_name, goal_race_date, pr_100, pr_400 = user_profile
weekly_goal = float(weekly_goal) if weekly_goal else 25.0

cur.execute(
    "SELECT id, run_date, miles, minutes, notes, shoe, start_lat, start_lon, end_lat, end_lon, rpe, soreness, elev_gain_ft "
    "FROM runs WHERE username = ? ORDER BY run_date DESC, id DESC",
    (username,),
)
my_runs = cur.fetchall()

cur.execute("SELECT id, shoe_name, initial_miles FROM shoes WHERE username = ?", (username,))
my_shoes = cur.fetchall()

streak_days = calculate_streak([r[1] for r in my_runs])
total_miles = round(sum(float(r[2]) for r in my_runs), 1)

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

# Live Rival Stats (works across ANY team/school)
rival_week_miles = 0.0
rival_total_miles = 0.0
rival_streak = 0
rival_team_display = ""
if user_rival:
    cur.execute("SELECT team FROM users WHERE username = ?", (user_rival,))
    rt_row = cur.fetchone()
    rival_team_display = rt_row[0] if (rt_row and rt_row[0]) else "Independent"
    cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (user_rival,))
    riv_runs_all = cur.fetchall()
    rival_total_miles = round(sum(float(x[1]) for x in riv_runs_all), 1)
    rival_streak = calculate_streak([x[0] for x in riv_runs_all])
    rival_week_miles = round(
        sum(
            float(x[1])
            for x in riv_runs_all
            if datetime.strptime(str(x[0])[:10], "%Y-%m-%d").date() >= week_start
        ),
        1,
    )

has_weekly_crown = False
crew_weekly_leader = ""
if user_team:
    cur.execute("SELECT username FROM users WHERE team = ?", (user_team,))
    crew_members = [x[0] for x in cur.fetchall()]
    best_wk = -1.0
    for cm in crew_members:
        cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (cm,))
        cm_wk = sum(
            float(x[1])
            for x in cur.fetchall()
            if datetime.strptime(str(x[0])[:10], "%Y-%m-%d").date() >= week_start
        )
        if cm_wk > best_wk and cm_wk > 0:
            best_wk = cm_wk
            crew_weekly_leader = cm
    if crew_weekly_leader == username:
        has_weekly_crown = True

top_l, top_r = st.columns([4, 1])
with top_l:
    crown_badge = " 👑 Weekly Crew Crown Holder" if has_weekly_crown else ""
    st.markdown(f"### Welcome back, **{username}** {f'({user_team})' if user_team else ''}{crown_badge}")
with top_r:
    if st.button("Sign Out"):
        st.session_state["user"] = None
        st.rerun()

# Live Top-of-Dashboard Rival Tug-of-War & Overtake Alert
if user_rival:
    diff_wk = round(week_miles - rival_week_miles, 1)
    combined_wk = max(week_miles + rival_week_miles, 0.1)
    my_share = min(max(week_miles / combined_wk, 0.05), 0.95) if (week_miles > 0 or rival_week_miles > 0) else 0.5
    cross_tag = f" ({rival_team_display})" if rival_team_display else ""

    if diff_wk < 0:
        st.error(
            f"🚨 **RIVAL OVERTAKE ALERT:** **{user_rival}**{cross_tag} leads this week's mileage showdown "
            f"**{rival_week_miles} mi** to **{week_miles} mi** (`+{abs(diff_wk)} mi` ahead)—log a run to reclaim the lead!"
        )
    elif diff_wk > 0:
        st.success(
            f"⚔️ **WEEKLY RIVAL SHOWDOWN:** You lead **{user_rival}**{cross_tag} **{week_miles} mi** to **{rival_week_miles} mi** "
            f"(`+{diff_wk} mi` ahead this week)!"
        )
    else:
        st.info(f"⚔️ **WEEKLY RIVAL SHOWDOWN:** Dead heat with **{user_rival}**{cross_tag} at **{week_miles} mi** each this week!")

    st.progress(my_share, text=f"Weekly Rivalry Tug-of-War: {username} ({week_miles} mi) vs. {user_rival} ({rival_week_miles} mi)")

if len(my_runs) >= 3:
    last_three_rpe = [int(r[10] or 5) for r in my_runs[:3]]
    if all(x >= 8 for x in last_three_rpe):
        st.warning(
            "⚠️ **Recovery Guard Alert:** Your last 3 logged runs were all high-effort (`8+ RPE`). "
            "Consider an Easy recovery run or cross-training day to reduce shin splint / overtraining risk."
        )

if goal_race_name and goal_race_date:
    try:
        r_dt = datetime.strptime(str(goal_race_date)[:10], "%Y-%m-%d").date()
        days_left = (r_dt - today_dt).days
        if days_left >= 0:
            taper_mult = 0.6 if days_left <= 7 else (0.8 if days_left <= 14 else 1.0)
            target_taper_mi = round(weekly_goal * taper_mult, 1)
            st.info(
                f"🏁 **{goal_race_name}** in **{days_left} days** ({r_dt}) — "
                f"Recommended Taper Target This Week: **{target_taper_mi} mi** ({int(taper_mult * 100)}% volume)"
            )
    except ValueError:
        pass

k1, k2, k3, k4 = st.columns(4)
k1.metric("🔥 Current Streak", f"{streak_days} days")
k2.metric("📅 This Week", f"{week_miles} / {weekly_goal:.0f} mi")
k3.metric("🛣️ Lifetime Miles", f"{total_miles} mi")
k4.metric("⚔️ Locked Rival", f"{user_rival} ({rival_team_display})" if user_rival else "None set")

prog_pct = min(week_miles / max(weekly_goal, 1.0), 1.0)
st.progress(prog_pct, text=f"Weekly Mileage Goal Progress: {int(prog_pct * 100)}%")

# Uncomment and insert your AdSense ad unit ID once AdSense flips to 'Ready':
# render_adsense_slot("YOUR_AD_SLOT_ID")

tab_rival, tab_log, tab_feed, tab_board, tab_gear, tab_calc = st.tabs([
    "⚔️ Rivalry Arena & Athletic.net Converter",
    "⌚ Log / Import Run",
    "👊 Crew Activity & Kudos",
    "🏆 Leaderboard & Crew Challenge",
    "👟 Shoes, PRs & Taper",
    "📈 Splits, VDOT & Timer",
])

# ---------------------------------------------------------
# Tab 1: Cross-Team Rivalry Arena & Universal Athletic.net Course Converter
# ---------------------------------------------------------
with tab_rival:
    st.subheader("⚔️ Cross-Team Head-to-Head Rival Arena")
    st.caption("Challenge ANY runner across any school, club, or team crew.")

    cur.execute("SELECT username, team FROM users WHERE username != ? ORDER BY username ASC", (username,))
    all_other_rows = cur.fetchall()

    if all_other_rows:
        search_col, pick_col, lock_col = st.columns([1.3, 2.2, 1])
        with search_col:
            rival_filter_txt = st.text_input("Filter by Name or School", placeholder="e.g., Ramona or Alex")

        filtered_others = [
            (u, t) for u, t in all_other_rows
            if not rival_filter_txt.strip()
            or rival_filter_txt.strip().lower() in u.lower()
            or rival_filter_txt.strip().lower() in (t or "").lower()
        ]
        if not filtered_others:
            filtered_others = all_other_rows

        option_labels = [f"{u} ({t if t else 'Independent'})" for u, t in filtered_others]
        option_usernames = [u for u, _ in filtered_others]
        default_idx = option_usernames.index(user_rival) if user_rival in option_usernames else 0

        with pick_col:
            chosen_label = st.selectbox("Select Any Runner as Your Rival", option_labels, index=default_idx)
            chosen_rival = option_usernames[option_labels.index(chosen_label)]

        with lock_col:
            st.write("")
            st.write("")
            if st.button("🔒 Lock In Rival", use_container_width=True):
                cur.execute("UPDATE users SET rival = ? WHERE username = ?", (chosen_rival, username))
                conn.commit()
                safe_sync(conn)
                st.success(f"Locked in {chosen_rival} as your rival!")
                st.rerun()

        cur.execute(
            "SELECT team, pr_1600, pr_3200, pr_5k, pr_100, pr_400 FROM users WHERE username = ?",
            (chosen_rival,),
        )
        riv_prof = cur.fetchone() or ("", "", "", "", "", "")
        riv_team, riv_1600, riv_3200, riv_5k, riv_100, riv_400 = riv_prof

        cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (chosen_rival,))
        r_runs = cur.fetchall()
        r_miles = round(sum(float(x[1]) for x in r_runs), 1)
        r_wk_miles = round(
            sum(float(x[1]) for x in r_runs if datetime.strptime(str(x[0])[:10], "%Y-%m-%d").date() >= week_start),
            1,
        )
        r_streak = calculate_streak([x[0] for x in r_runs])

        c_me, c_them = st.columns(2)
        with c_me:
            st.info(
                f"### {username} ({user_team or 'You'})\n"
                f"- **This Week:** {week_miles} mi\n"
                f"- **Lifetime Miles:** {total_miles} mi\n"
                f"- **Active Streak:** {streak_days} days"
            )
        with c_them:
            st.warning(
                f"### {chosen_rival} ({riv_team or 'Independent'})\n"
                f"- **This Week:** {r_wk_miles} mi\n"
                f"- **Lifetime Miles:** {r_miles} mi\n"
                f"- **Active Streak:** {r_streak} days"
            )

        st.markdown("**📊 Tale of the Tape — Head-to-Head PR Comparison**")
        tape_rows = []
        pr_pairs = [
            ("100m Dash", pr_100, riv_100),
            ("400m Dash", pr_400, riv_400),
            ("1600m (1 Mile)", pr_1600, riv_1600),
            ("3200m (2 Mile)", pr_3200, riv_3200),
            ("5K Cross Country", pr_5k, riv_5k),
        ]
        for ev_lbl, my_mark, riv_mark in pr_pairs:
            s_me = parse_time_to_seconds(my_mark)
            s_riv = parse_time_to_seconds(riv_mark)
            if s_me and s_riv:
                adv = f"👑 {username}" if s_me < s_riv else (f"👑 {chosen_rival}" if s_riv < s_me else "Tie")
            elif s_me:
                adv = f"👑 {username}"
            elif s_riv:
                adv = f"👑 {chosen_rival}"
            else:
                adv = "-"
            tape_rows.append({
                "Event": ev_lbl,
                username: my_mark or "—",
                chosen_rival: riv_mark or "—",
                "Advantage": adv,
            })
        st.dataframe(pd.DataFrame(tape_rows), use_container_width=True, hide_index=True)

        st.markdown("**🔥 Throw Down the Gauntlet (One-Tap Challenges)**")
        g1, g2, g3 = st.columns(3)
        challenge_to_send = None
        with g1:
            if st.button("🔥 Streak Survival", use_container_width=True):
                challenge_to_send = f"GAUNTLET: First one to miss a daily run this week loses! ({username} vs {chosen_rival})"
        with g2:
            if st.button("⚡ Weekend Mileage Battle", use_container_width=True):
                challenge_to_send = f"GAUNTLET: Beat my weekly mileage ({week_miles} mi) before Sunday night!"
        with g3:
            if st.button("⚖️ Course / Event Showdown", use_container_width=True):
                challenge_to_send = f"GAUNTLET: Check the Course & Event Converter—let's compare our marks!"

        if challenge_to_send:
            cur.execute(
                "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                (username, chosen_rival, challenge_to_send, datetime.now().strftime("%Y-%m-%d %H:%M")),
            )
            conn.commit()
            safe_sync(conn)
            st.success(f"Challenge sent to {chosen_rival}!")

        with st.form("nudge_form"):
            nudge_msg = st.text_input("Custom Rival Trash-Talk / Nudge", value=f"Just logged my miles—your move, {chosen_rival}!")
            if st.form_submit_button("Send Nudge"):
                cur.execute(
                    "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                    (username, chosen_rival, nudge_msg.strip(), datetime.now().strftime("%Y-%m-%d %H:%M")),
                )
                conn.commit()
                safe_sync(conn)
                st.success(f"Nudge sent to {chosen_rival}!")

        story_bytes = generate_story_card_png(
            "RUNNING RIVALS",
            f"{username} vs. {chosen_rival}",
            [
                (f"{username} ({user_team or 'Independent'})", f"{week_miles} mi wk  |  {total_miles} mi total ({streak_days}d streak)"),
                (f"{chosen_rival} ({riv_team or 'Independent'})", f"{r_wk_miles} mi wk  |  {r_miles} mi total ({r_streak}d streak)"),
                ("Rivalry Status", f"{username} leads by {round(week_miles - r_wk_miles, 1)} mi" if week_miles >= r_wk_miles else f"{chosen_rival} leads by {round(r_wk_miles - week_miles, 1)} mi"),
            ],
        )
        if story_bytes:
            st.download_button(
                label="📸 Download Rivalry Showdown Story Card (PNG)",
                data=story_bytes,
                file_name=f"running_rivals_{username}_vs_{chosen_rival}.png",
                mime="image/png",
            )
    else:
        st.info("Invite a friend or rival from another school to create an account so you can lock them in!")

    cur.execute(
        "SELECT sender, message, created_at FROM nudges WHERE receiver = ? ORDER BY id DESC LIMIT 10",
        (username,),
    )
    incoming_nudges = cur.fetchall()
    if incoming_nudges:
        st.divider()
        st.subheader("📩 Incoming Rival Challenges & Nudges")
        for sender, msg, ts in incoming_nudges:
            st.write(f"**{sender}** ({ts}): _{msg}_")

    st.divider()
    # ---------------------------------------------------------
    # Universal Athletic.net Course Converter + Cross-Event Equalizer
    # ---------------------------------------------------------
    st.subheader("⚖️ Universal Athletic.net Course Converter & Event Equalizer")

    conv_course_anet, conv_event_tab, hof_tab = st.tabs([
        "📊 Athletic.net Course-to-Course Converter (Woodbridge ↔ Mt. SAC & Every Race)",
        "⚡ 100m Sprinter vs. 1600m / 5K Equalizer",
        "🏛️ Live Rivalry Hall of Fame",
    ])

    with conv_course_anet:
        st.markdown(
            "Convert times between **any two races or courses ever run on Athletic.net** (e.g., **Woodbridge 3-Mile** ↔ **Mt. SAC**, "
            "**Woodward Park**, **Crystal Springs**, or **any meet/course on Athletic.net** by pasting 50 runner times)."
        )

        # Load saved custom courses from Turso + built-in courses
        cur.execute("SELECT course_name, distance_mi, rating_factor, sample_count FROM course_profiles ORDER BY course_name ASC")
        saved_db_courses = cur.fetchall()

        all_courses_dict = {}
        for c_nm, info in BUILTIN_COURSES.items():
            all_courses_dict[c_nm] = {"dist_mi": info["dist_mi"], "factor": info["factor"], "source": "Built-in Calibration"}
        for c_nm, d_mi, r_fac, s_cnt in saved_db_courses:
            all_courses_dict[f"{c_nm} (Saved Athletic.net • {s_cnt} runners)"] = {
                "dist_mi": float(d_mi),
                "factor": float(r_fac),
                "source": "Saved Athletic.net 50-Runner Data",
            }

        CUSTOM_OPTION = "➕ Custom Athletic.net Race / Course (Paste 50 Runner Times)"
        course_options = [CUSTOM_OPTION] + list(all_courses_dict.keys())

        mode_col1, mode_col2 = st.columns(2)
        with mode_col1:
            sel_course_a = st.selectbox(
                "Select Course / Race A (Your Race)",
                course_options,
                index=1,  # Woodbridge default
                key="sel_ca",
            )
        with mode_col2:
            sel_course_b = st.selectbox(
                "Select Course / Race B (Target Race)",
                course_options,
                index=2,  # Mt. SAC default
                key="sel_cb",
            )

        # Show 50-runner Athletic.net paste boxes whenever either course is Custom OR user wants to calibrate from 50 Athletic.net results
        use_custom_50 = (sel_course_a == CUSTOM_OPTION) or (sel_course_b == CUSTOM_OPTION)
        with st.expander("📋 Paste / Load 50 Athletic.net Times for Any Race Ever Run (Click to Calibrate Any Two Races)", expanded=use_custom_50):
            st.caption(
                "Open any meet or course record list on Athletic.net, highlight up to 50 finishers (Ctrl+C), and paste below—or paste an Athletic.net URL."
            )
            u_col1, u_col2 = st.columns(2)
            with u_col1:
                anet_url_a = st.text_input("Optional Athletic.net URL for Race A", placeholder="https://www.athletic.net/CrossCountry/meet/...")
            with u_col2:
                anet_url_b = st.text_input("Optional Athletic.net URL for Race B", placeholder="https://www.athletic.net/CrossCountry/meet/...")
            if st.button("Auto-Fetch from Athletic.net URLs"):
                for lbl, u_str, state_k in [("Race A", anet_url_a, "anet_raw_a"), ("Race B", anet_url_b, "anet_raw_b")]:
                    if u_str.strip():
                        try:
                            fetched = fetch_athletic_net_url_text(u_str)
                            _, t_check = parse_athletic_net_results_block(fetched, 50)
                            if t_check:
                                st.session_state[state_k] = fetched
                                st.success(f"Loaded {len(t_check)} runner times from {lbl}!")
                            else:
                                st.warning(f"Athletic.net blocked direct bot fetch for {lbl}—highlight & copy the Top 50 rows on Athletic.net and paste below.")
                        except Exception:
                            st.warning(f"Could not auto-fetch {lbl}—copy & paste the Top 50 rows directly into the box below.")

            ca_col, cb_col = st.columns(2)
            with ca_col:
                custom_name_a = st.text_input("Race / Course A Name", value="Woodbridge Varsity Race (Athletic.net)")
                raw_a = st.text_area(
                    "Paste up to 50 Athletic.net Results for Race A",
                    value=st.session_state.get("anet_raw_a", ""),
                    height=180,
                    placeholder="Paste copied rows directly from Athletic.net here...",
                )
            with cb_col:
                custom_name_b = st.text_input("Race / Course B Name", value="Mt. SAC Varsity Race (Athletic.net)")
                raw_b = st.text_area(
                    "Paste up to 50 Athletic.net Results for Race B",
                    value=st.session_state.get("anet_raw_b", ""),
                    height=180,
                    placeholder="Paste copied rows directly from Athletic.net here...",
                )

            named_a, times_a = parse_athletic_net_results_block(raw_a, 50)
            named_b, times_b = parse_athletic_net_results_block(raw_b, 50)
            if times_a or times_b:
                st.caption(f"Parsed **{len(times_a)}** times in Race A and **{len(times_b)}** times in Race B.")

            # Save calibrated course to shared Turso DB so every user can pick it later
            if len(times_a) >= 5 and len(times_b) >= 5:
                if st.button("💾 Save Both Calibrated Athletic.net Courses to Course Library"):
                    med_a = sorted(times_a)[len(times_a) // 2]
                    med_b = sorted(times_b)[len(times_b) // 2]
                    # Normalize Race A around 1.000 and set Race B proportionally
                    fac_a = 1.0000
                    fac_b = round(med_b / med_a, 5)
                    cur.execute(
                        "INSERT INTO course_profiles (course_name, distance_mi, rating_factor, sample_count) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(course_name) DO UPDATE SET rating_factor = excluded.rating_factor, sample_count = excluded.sample_count",
                        (custom_name_a.strip(), 3.0, fac_a, len(times_a)),
                    )
                    cur.execute(
                        "INSERT INTO course_profiles (course_name, distance_mi, rating_factor, sample_count) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(course_name) DO UPDATE SET rating_factor = excluded.rating_factor, sample_count = excluded.sample_count",
                        (custom_name_b.strip(), 3.0, fac_b, len(times_b)),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.success(f"Saved '{custom_name_a.strip()}' and '{custom_name_b.strip()}' to the shared course dropdown!")

        q1, q2 = st.columns(2)
        with q1:
            label_a_display = custom_name_a if sel_course_a == CUSTOM_OPTION else sel_course_a
            your_time_a_str = st.text_input(f"Enter Time on {label_a_display} (MM:SS)", value="15:30")
        with q2:
            label_b_display = custom_name_b if sel_course_b == CUSTOM_OPTION else sel_course_b
            rival_time_b_str = st.text_input(f"Optional: Rival's Time on {label_b_display} (MM:SS)", value="16:35")

        in_sec_a = parse_time_to_seconds(your_time_a_str)
        if in_sec_a:
            if times_a and times_b and use_custom_50:
                conv_sec_b, mult_ratio, method_desc, matched_df = compute_50_runner_course_conversion(
                    named_a,
                    times_a,
                    named_b,
                    times_b,
                    in_sec_a,
                )
            elif sel_course_a != CUSTOM_OPTION and sel_course_b != CUSTOM_OPTION:
                fac_a = all_courses_dict[sel_course_a]["factor"]
                fac_b = all_courses_dict[sel_course_b]["factor"]
                mult_ratio = fac_b / fac_a
                conv_sec_b = in_sec_a * mult_ratio
                method_desc = f"Course Rating Multiplier: {mult_ratio:.4f}x ({sel_course_a} → {sel_course_b})"
                matched_df = pd.DataFrame()
            else:
                conv_sec_b = None
                method_desc = ""
                matched_df = pd.DataFrame()

            if conv_sec_b:
                diff_seconds = round(conv_sec_b - in_sec_a, 1)
                st.success(
                    f"**Equivalent Time on {label_b_display}:** `{format_seconds_to_pace(conv_sec_b, True)}` "
                    f"(`{diff_seconds:+.1f}s` {'slower' if diff_seconds > 0 else 'faster'} than {your_time_a_str})"
                )
                st.caption(method_desc)

                riv_sec_b = parse_time_to_seconds(rival_time_b_str)
                if riv_sec_b:
                    diff_b = round(riv_sec_b - conv_sec_b, 1)
                    if diff_b > 0:
                        st.info(
                            f"🏆 Your `{your_time_a_str}` on **{label_a_display}** converts to **`{format_seconds_to_pace(conv_sec_b, True)}`**—"
                            f"beating your rival's `{rival_time_b_str}` on **{label_b_display}** by **{diff_b} seconds**!"
                        )
                    elif diff_b < 0:
                        st.warning(
                            f"⚔️ Your `{your_time_a_str}` on **{label_a_display}** converts to **`{format_seconds_to_pace(conv_sec_b, True)}`**—"
                            f"trailing your rival's `{rival_time_b_str}` on **{label_b_display}** by **{abs(diff_b)} seconds**."
                        )
                    else:
                        st.info("Exact course-adjusted tie!")

                if not matched_df.empty:
                    with st.expander(f"View {len(matched_df)} Matched Athletic.net Runners Used in Conversion"):
                        st.dataframe(matched_df, use_container_width=True, hide_index=True)
            else:
                st.info("Paste at least 1 runner time in both Race A and Race B above (or pick two built-in courses from the dropdowns).")

    with conv_event_tab:
        ec1, ec2 = st.columns(2)
        event_names = list(EVENT_BENCHMARKS.keys())

        with ec1:
            st.markdown(f"**Runner A ({username})**")
            ev_a = st.selectbox("Runner A Event", event_names, index=4, key="ev_a")
            default_a = pr_1600 if pr_1600 else "4:45"
            time_a_str = st.text_input("Runner A Time (e.g. 11.40 or 4:45)", value=default_a, key="t_a")

        with ec2:
            rival_label_box = user_rival if user_rival else "Rival"
            st.markdown(f"**Runner B ({rival_label_box})**")
            ev_b = st.selectbox("Runner B Event", event_names, index=0, key="ev_b")
            time_b_str = st.text_input("Runner B Time (e.g. 11.35 or 17:30)", value="11.45", key="t_b")

        sec_a = parse_time_to_seconds(time_a_str)
        sec_b = parse_time_to_seconds(time_b_str)

        if sec_a and sec_b:
            pts_a = compute_cross_event_points(ev_a, sec_a)
            pts_b = compute_cross_event_points(ev_b, sec_b)

            equiv_a_in_b = convert_points_to_event_seconds(pts_a, ev_b)
            equiv_b_in_a = convert_points_to_event_seconds(pts_b, ev_a)

            m_a, m_b = st.columns(2)
            m_a.metric(
                f"{username} Performance Score ({ev_a})",
                f"{pts_a} pts",
                delta=f"Equals {format_seconds_to_pace(equiv_a_in_b, True)} in {ev_b}",
            )
            m_b.metric(
                f"{rival_label_box} Performance Score ({ev_b})",
                f"{pts_b} pts",
                delta=f"Equals {format_seconds_to_pace(equiv_b_in_a, True)} in {ev_a}",
            )

            if pts_a > pts_b:
                st.success(
                    f"🏆 **{username}** wins the cross-event matchup by **{round(pts_a - pts_b, 1)} points**! "
                    f"({username}'s `{time_a_str}` {ev_a} equals **`{format_seconds_to_pace(equiv_a_in_b, True)}`** in the {ev_b})."
                )
            elif pts_b > pts_a:
                st.warning(
                    f"🏆 **{rival_label_box}** wins the cross-event matchup by **{round(pts_b - pts_a, 1)} points**! "
                    f"({rival_label_box}'s `{time_b_str}` {ev_b} equals **`{format_seconds_to_pace(equiv_b_in_a, True)}`** in the {ev_a})."
                )
            else:
                st.info("Exact cross-event tie!")

            with st.expander(f"See {username}'s Exact Equivalent Marks Across All Events ({pts_a} pts)"):
                conv_rows = []
                for e_name in event_names:
                    eq_s = convert_points_to_event_seconds(pts_a, e_name)
                    conv_rows.append({
                        "Event": e_name,
                        "Equivalent Mark": format_seconds_to_pace(eq_s, True),
                    })
                st.dataframe(pd.DataFrame(conv_rows), use_container_width=True, hide_index=True)
        else:
            st.info("Enter valid times for both runners (for example `11.40` for 100m or `4:45` for 1600m).")

    with hof_tab:
        st.markdown("**🏛️ Active Rivalries Across Running Rivals**")
        cur.execute("SELECT username, rival, team FROM users WHERE rival != ''")
        rival_pairs = cur.fetchall()
        hof_rows = []
        seen_pairs = set()
        for u1, u2, tm1 in rival_pairs:
            pair_key = tuple(sorted([u1, u2]))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)

            cur.execute("SELECT team FROM users WHERE username = ?", (u2,))
            r2_tm_row = cur.fetchone()
            tm2 = r2_tm_row[0] if (r2_tm_row and r2_tm_row[0]) else "Open"

            cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (u1,))
            w1 = round(sum(float(x[1]) for x in cur.fetchall() if datetime.strptime(str(x[0])[:10], "%Y-%m-%d").date() >= week_start), 1)
            cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (u2,))
            w2 = round(sum(float(x[1]) for x in cur.fetchall() if datetime.strptime(str(x[0])[:10], "%Y-%m-%d").date() >= week_start), 1)

            hof_rows.append({
                "Matchup": f"{u1} ({tm1 or 'Open'}) vs. {u2} ({tm2})",
                "Weekly Score": f"{w1} mi – {w2} mi",
                "Margin": f"{round(abs(w1 - w2), 1)} mi",
            })
        if hof_rows:
            st.dataframe(pd.DataFrame(hof_rows), use_container_width=True, hide_index=True)
        else:
            st.info("Lock in a rival above to appear on the Rivalry Hall of Fame!")

# ---------------------------------------------------------
# Tab 2: Log Run + Elevation GAP GPX Importer & Webhook
# ---------------------------------------------------------
with tab_log:
    col_import, col_form = st.columns([1.05, 1])

    default_miles = 3.0
    default_minutes = 24.0
    default_date = datetime.now().date()
    default_notes = ""
    default_elev = 0.0
    gpx_coords = (None, None, None, None)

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
                default_elev = parsed["elev_gain_ft"]
                default_notes = f"Watch GPX: {parsed['title']}"
                gpx_coords = (parsed["start_lat"], parsed["start_lon"], parsed["end_lat"], parsed["end_lon"])

                st.success(f"Loaded {parsed['miles']} mi in {parsed['minutes']} min ({parsed['date']})")

                if parsed["elev_gain_ft"] > 0 and parsed["gap_pace"]:
                    st.info(
                        f"⛰️ **Elevation Gain:** +{int(parsed['elev_gain_ft'])} ft  |  "
                        f"**Grade-Adjusted Flat Pace (GAP):** `{parsed['gap_pace']} /mi`"
                    )

                course_msg = find_matched_course_comparison(
                    my_runs,
                    parsed["miles"],
                    default_minutes,
                    parsed["start_lat"],
                    parsed["start_lon"],
                    parsed["end_lat"],
                    parsed["end_lon"],
                )
                if course_msg:
                    st.info(f"🔁 **{course_msg}**")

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
            rpe_val = st.slider("Effort Level (RPE 1 = Easy Jog, 10 = All-Out Race)", min_value=1, max_value=10, value=5)
            soreness_val = st.selectbox("How Do Your Legs Feel?", ["Fresh", "Normal", "Tight Calves", "Sore / Heavy"])
            selected_shoe = st.selectbox("Running Shoe (optional)", shoe_options)
            notes = st.text_input("Workout Notes", value=default_notes, placeholder="e.g., 6x800m repeats or easy recovery")
            if st.form_submit_button("Save Run"):
                shoe_val = "" if selected_shoe == "None" else selected_shoe
                cur.execute(
                    "INSERT INTO runs (username, run_date, miles, minutes, notes, shoe, start_lat, start_lon, end_lat, end_lon, rpe, soreness, elev_gain_ft) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        username,
                        str(run_date),
                        float(miles),
                        float(minutes),
                        notes.strip(),
                        shoe_val,
                        gpx_coords[0],
                        gpx_coords[1],
                        gpx_coords[2],
                        gpx_coords[3],
                        int(rpe_val),
                        soreness_val,
                        float(default_elev),
                    ),
                )
                conn.commit()
                safe_sync(conn)
                st.success("Run saved to your streak!")
                st.rerun()

    if my_runs:
        st.divider()
        st.subheader("📊 Mileage Chart & Manage Recent Runs")
        df_runs = pd.DataFrame(
            my_runs,
            columns=["ID", "Date", "Miles", "Minutes", "Notes", "Shoe", "s_lat", "s_lon", "e_lat", "e_lon", "RPE", "Feel", "Elev (ft)"],
        )
        df_runs["Pace"] = df_runs.apply(
            lambda r: f"{format_seconds_to_pace((r['Minutes'] * 60.0) / max(r['Miles'], 0.01))} /mi",
            axis=1,
        )
        st.bar_chart(df_runs.groupby("Date")["Miles"].sum())
        st.dataframe(
            df_runs[["Date", "Miles", "Minutes", "Pace", "RPE", "Feel", "Shoe", "Notes"]],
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
                cur.execute("DELETE FROM kudos WHERE run_id = ?", (del_choices[chosen_del],))
                conn.commit()
                safe_sync(conn)
                st.success("Run removed.")
                st.rerun()

# ---------------------------------------------------------
# Tab 3: Recent Crew Activity Feed & One-Tap Kudos
# ---------------------------------------------------------
with tab_feed:
    st.subheader("👊 Recent Crew & Community Runs")
    feed_scope = st.radio("Feed Filter", ["My Team Crew", "All Runners"], horizontal=True)

    if feed_scope == "My Team Crew" and user_team:
        cur.execute("""
            SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, r.rpe
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE u.team = ?
            ORDER BY r.run_date DESC, r.id DESC
            LIMIT 20
        """, (user_team,))
    else:
        cur.execute("""
            SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, r.rpe
            FROM runs r
            JOIN users u ON r.username = u.username
            ORDER BY r.run_date DESC, r.id DESC
            LIMIT 20
        """)
    recent_feed = cur.fetchall()

    if recent_feed:
        for r_id, r_user, r_team, r_dt, r_mi, r_min, r_note, r_rpe in recent_feed:
            cur.execute("SELECT COUNT(*) FROM kudos WHERE run_id = ?", (r_id,))
            k_count = cur.fetchone()[0]
            pace_str = format_seconds_to_pace((float(r_min) * 60.0) / max(float(r_mi), 0.01))

            fc1, fc2 = st.columns([4.2, 1])
            with fc1:
                crew_tag = f"[{r_team}]" if r_team else ""
                note_txt = f" — _{r_note}_" if r_note else ""
                st.markdown(f"**{r_user}** {crew_tag} ran **{r_mi} mi** in **{r_min} min** (`{pace_str} /mi`, RPE `{r_rpe or 5}/10`) on `{r_dt}`{note_txt}")
            with fc2:
                if st.button(f"👊 Kudos ({k_count})", key=f"kudos_{r_id}"):
                    try:
                        cur.execute("INSERT INTO kudos (run_id, giver) VALUES (?, ?)", (r_id, username))
                        conn.commit()
                        safe_sync(conn)
                        st.rerun()
                    except Exception:
                        st.toast("You already gave kudos on this run!")
    else:
        st.info("No runs logged yet. Log a run to start the activity feed!")

# ---------------------------------------------------------
# Tab 4: Leaderboard, Crew Collective Goal & XC Dual Meet
# ---------------------------------------------------------
with tab_board:
    if user_team:
        st.subheader(f"🚩 {user_team} Collective Season Challenge & Share Link")
        share_url = f"https://runningrivels.com/?crew={user_team.replace(' ', '%20')}"
        st.caption(f"Shareable Team Crew Leaderboard Link: `{share_url}`")

        cur.execute("SELECT goal_title, target_miles FROM crew_goals WHERE team = ?", (user_team,))
        cg = cur.fetchone()
        cg_title = cg[0] if cg else "1,000-Mile Summer & Season Base Challenge"
        cg_target = float(cg[1]) if cg else 1000.0

        cur.execute("""
            SELECT COALESCE(SUM(r.miles), 0)
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE u.team = ?
        """, (user_team,))
        crew_total_miles = round(float(cur.fetchone()[0]), 1)
        cg_pct = min(crew_total_miles / max(cg_target, 1.0), 1.0)
        st.write(f"**{cg_title}:** `{crew_total_miles} / {cg_target:.0f} mi` ({int(cg_pct * 100)}%)")
        st.progress(cg_pct)

        with st.expander("✏️ Edit Team Crew Collective Goal"):
            with st.form("crew_goal_form"):
                new_cg_title = st.text_input("Challenge Name", value=cg_title)
                new_cg_target = st.number_input("Target Collective Miles", min_value=50.0, max_value=50000.0, value=cg_target, step=50.0)
                if st.form_submit_button("Save Crew Challenge"):
                    cur.execute(
                        "INSERT INTO crew_goals (team, goal_title, target_miles) VALUES (?, ?, ?) "
                        "ON CONFLICT(team) DO UPDATE SET goal_title = excluded.goal_title, target_miles = excluded.target_miles",
                        (user_team, new_cg_title.strip(), float(new_cg_target)),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.success("Crew challenge updated!")
                    st.rerun()
        st.divider()

    b_col, xc_col = st.columns([1.25, 1])

    with b_col:
        st.subheader("🏆 Mileage & Weekly Crown Leaderboard")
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
            u_wk_miles = round(
                sum(float(x[1]) for x in u_runs if datetime.strptime(str(x[0])[:10], "%Y-%m-%d").date() >= week_start),
                1,
            )
            u_streak = calculate_streak([x[0] for x in u_runs])
            display_name = f"👑 {u_name}" if (u_name == crew_weekly_leader and u_tm == user_team) else u_name
            board_rows.append({
                "Runner": display_name,
                "Team Crew": u_tm or "Independent",
                "This Week": u_wk_miles,
                "Streak": f"{u_streak}d",
                "Total Miles": u_miles,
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
                st.info("Both crews need at least one runner with a saved 5K PR in **Shoes, PRs & Taper**.")
        else:
            st.info("Once two different Team Crews join and enter 5K PRs, run a live cross country dual meet here!")

# ---------------------------------------------------------
# Tab 5: Running Shoe Mileage Tracker, PR Trophy Case & Taper Planner
# ---------------------------------------------------------
with tab_gear:
    g_left, g_right = st.columns(2)

    with g_left:
        st.subheader("🥇 Personal Records (Sprints & Distance), Goal Race & Taper")
        default_race_dt = datetime.now().date() + timedelta(days=21)
        if goal_race_date:
            try:
                default_race_dt = datetime.strptime(str(goal_race_date)[:10], "%Y-%m-%d").date()
            except ValueError:
                pass

        with st.form("pr_form"):
            t_in = st.text_input("Team / School Crew", value=user_team)
            wg_in = st.number_input("Weekly Mileage Goal (miles)", min_value=1.0, max_value=200.0, value=weekly_goal, step=1.0)
            gr_name = st.text_input("Target Championship Meet (optional)", value=goal_race_name, placeholder="e.g., League Finals or CIF Prelims")
            gr_date = st.date_input("Target Meet Date", value=default_race_dt)
            p100 = st.text_input("100m Dash PR (seconds)", value=pr_100, placeholder="e.g., 11.45")
            p400 = st.text_input("400m Dash PR", value=pr_400, placeholder="e.g., 52.8 or 0:52.8")
            p16 = st.text_input("1600m PR", value=pr_1600, placeholder="e.g., 4:38")
            p32 = st.text_input("3200m PR", value=pr_3200, placeholder="e.g., 10:05")
            p5k = st.text_input("5K XC PR", value=pr_5k, placeholder="e.g., 16:42")
            if st.form_submit_button("Save Profile, PRs & Taper Plan"):
                cur.execute(
                    "UPDATE users SET team = ?, weekly_goal = ?, goal_race_name = ?, goal_race_date = ?, "
                    "pr_100 = ?, pr_400 = ?, pr_1600 = ?, pr_3200 = ?, pr_5k = ? WHERE username = ?",
                    (t_in.strip(), float(wg_in), gr_name.strip(), str(gr_date), p100.strip(), p400.strip(), p16.strip(), p32.strip(), p5k.strip(), username),
                )
                conn.commit()
                safe_sync(conn)
                st.success("Profile, PRs, and Taper Plan updated!")
                st.rerun()

        pr_story = generate_story_card_png(
            "PR TROPHY CASE",
            f"{username} • {user_team or 'Running Rivals'}",
            [
                ("100m / 400m PRs", f"{pr_100 or '—'}  |  {pr_400 or '—'}"),
                ("1600m / 3200m PRs", f"{pr_1600 or '—'}  |  {pr_3200 or '—'}"),
                ("5K Cross Country PR", pr_5k or "Not set"),
                ("Active Running Streak", f"{streak_days} Days ({total_miles} Lifetime Miles)"),
            ],
        )
        if pr_story:
            st.download_button(
                label="📸 Download PR Trophy Story Card (PNG)",
                data=pr_story,
                file_name=f"running_rivals_prs_{username}.png",
                mime="image/png",
            )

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
                    safe_sync(conn)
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
# Tab 6: Positive/Negative Splits, VDOT Race Predictor, Timer & Meet Warm-Up
# ---------------------------------------------------------
with tab_calc:
    render_splits_and_vdot_tools(default_5k_pr=pr_5k if pr_5k else "18:30")
