import base64
import csv
import hashlib
import hmac
import io
import json
import math
import os
import pathlib
import re
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import libsql_experimental as libsql
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

SITE_URL = os.environ.get("CANONICAL_URL", "https://www.runningrivels.com").strip().rstrip("/")
SITE_DISPLAY = SITE_URL.replace("https://", "").replace("http://", "")

try:
    from rival_matcher import (
        EVENT_TO_DB_COL,
        auto_sync_athlete_prs,
        fetch_full_athlete_prs,
        persist_real_athletic_net_rival,
        resolve_section_from_city,
        search_athletic_net_by_name_or_school,
        search_athletic_net_section_rivals,
    )
except ImportError:
    import rival_matcher as _rm

    EVENT_TO_DB_COL = getattr(
        _rm,
        "EVENT_TO_DB_COL",
        {
            "100m": "pr_100",
            "200m": "pr_200",
            "400m": "pr_400",
            "800m": "pr_800",
            "1200m": "pr_1200",
            "1600m": "pr_1600",
            "3 Mile": "pr_3mi",
            "5K": "pr_5k",
            "Half Marathon": "pr_half",
            "Marathon": "pr_marathon",
        },
    )
    auto_sync_athlete_prs = getattr(
        _rm,
        "auto_sync_athlete_prs",
        lambda conn, cur, target_username, school_hint="", force=False, respect_manual_lock=True: {},
    )
    fetch_full_athlete_prs = getattr(
        _rm,
        "fetch_full_athlete_prs",
        lambda athlete_name, school_or_team="": {},
    )
    persist_real_athletic_net_rival = _rm.persist_real_athletic_net_rival
    resolve_section_from_city = _rm.resolve_section_from_city
    search_athletic_net_section_rivals = _rm.search_athletic_net_section_rivals
    search_athletic_net_by_name_or_school = getattr(
        _rm,
        "search_athletic_net_by_name_or_school",
        lambda q, gender="M", season_year=2026, limit=8: [],
    )

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def _build_pwa_icon_b64(size: int = 192) -> str:
    if not HAS_PIL:
        return ""
    img = Image.new("RGB", (size, size), color=(15, 23, 42))
    draw = ImageDraw.Draw(img)
    pad = int(size * 0.08)
    draw.rounded_rectangle([pad, pad, size - pad, size - pad], radius=int(size * 0.22), fill=(2, 132, 199))
    try:
        fnt = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", int(size * 0.42))
    except Exception:
        fnt = ImageFont.load_default()
    draw.text((int(size * 0.20), int(size * 0.27)), "RR", fill=(255, 255, 255), font=fnt)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def _patch_streamlit_index_html():
    try:
        idx = pathlib.Path(st.__file__).parent / "static" / "index.html"
        html = idx.read_text(encoding="utf-8")
        if "<title>Streamlit</title>" in html:
            html = html.replace(
                "<title>Streamlit</title>",
                "<title>Running Rivals | Match Your PR &amp; Race Weekly Mileage</title>",
            )
            icon_b64 = _build_pwa_icon_b64(192)
            icon_tag = f'<link rel="apple-touch-icon" href="data:image/png;base64,{icon_b64}" />\n' if icon_b64 else ""
            seo_head = (
                '<meta name="description" content="Running Rivals: Match with runners near your PR, log workouts, map routes, import Strava data, and race weekly mileage." />\n'
                '<meta name="apple-mobile-web-app-capable" content="yes" />\n'
                '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />\n'
                '<meta name="apple-mobile-web-app-title" content="Running Rivals" />\n'
                '<meta name="theme-color" content="#0f172a" />\n'
                f"{icon_tag}"
                f'<link rel="canonical" href="{SITE_URL}/" />\n'
                "</head>"
            )
            html = html.replace("</head>", seo_head)
        html = re.sub(
            r"<noscript>.*?</noscript>",
            "<noscript>Running Rivals — Match your PR across 100m to Marathon, log runs, map routes, import Strava data, and race weekly mileage head-to-head.</noscript>",
            html,
            flags=re.DOTALL,
        )
        idx.write_text(html, encoding="utf-8")
    except Exception:
        pass


_patch_streamlit_index_html()

st.set_page_config(
    page_title="Running Rivals",
    page_icon="🏃",
    layout="wide",
    initial_sidebar_state="collapsed",
    menu_items={
        "About": "Running Rivals — Match your PR, map runs, import Strava data, and race weekly mileage."
    },
)

# ---------------------------------------------------------
# Standardized 11-Event Catalog, Presets & Contest Modes
# ---------------------------------------------------------
STANDARD_EVENTS = [
    "100m",
    "200m",
    "400m",
    "800m",
    "1200m",
    "1600m",
    "3 Mile",
    "5K",
    "Half Marathon",
    "Marathon",
    "Custom",
]

DEFAULT_EVENT_MARKS = {
    "100m": "11.80",
    "200m": "24.10",
    "400m": "54.00",
    "800m": "2:06.0",
    "1200m": "3:22.0",
    "1600m": "4:55",
    "3 Mile": "17:10",
    "5K": "17:45",
    "Half Marathon": "1:24:30",
    "Marathon": "2:58:00",
    "Custom": "9:45",
}

CONTEST_MODES = ["Weekly Mileage", "Active Days", "Best Effort Points", "Equalizer Points"]

SURFACE_XP_MULTIPLIERS = {
    "Road": 1.00,
    "Treadmill": 0.95,
    "Track": 1.10,
    "Grass / XC": 1.15,
    "Dirt / Trail": 1.20,
}

REACTION_OPTIONS = ["Fire", "Speed", "Beast", "Coming For You"]

WORKOUT_PRESETS = {
    "Easy": {
        "miles": 4.0,
        "minutes": 32.0,
        "surface": "Road",
        "rpe": 4,
        "notes": "Easy conversational miles + 4×100m strides",
    },
    "Long Run": {
        "miles": 9.0,
        "minutes": 70.0,
        "surface": "Dirt / Trail",
        "rpe": 6,
        "notes": "Steady aerobic long run",
    },
    "Tempo": {
        "miles": 6.0,
        "minutes": 42.0,
        "surface": "Road",
        "rpe": 7,
        "notes": "2 mi warm-up + 20 min threshold tempo + 1 mi cool-down",
    },
    "Intervals": {
        "miles": 5.5,
        "minutes": 40.0,
        "surface": "Track",
        "rpe": 8,
        "notes": "Track workout: 5×1000m @ 5K pace (2:00 rest)",
    },
    "Race": {
        "miles": 3.1,
        "minutes": 18.5,
        "surface": "Grass / XC",
        "rpe": 10,
        "notes": "Race effort — official finish time:",
    },
}


# ---------------------------------------------------------
# SEO Metadata & PWA Manifest Injector
# ---------------------------------------------------------
def inject_seo_and_pwa():
    icon_192 = _build_pwa_icon_b64(192)
    icon_512 = _build_pwa_icon_b64(512)
    manifest_obj = {
        "name": "Running Rivals",
        "short_name": "RunRivals",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0f172a",
        "theme_color": "#0f172a",
        "description": "Match your PR across 100m to Marathon and race weekly mileage head-to-head.",
        "icons": [],
    }
    if icon_192:
        manifest_obj["icons"].append({"src": f"data:image/png;base64,{icon_192}", "sizes": "192x192", "type": "image/png"})
    if icon_512:
        manifest_obj["icons"].append({"src": f"data:image/png;base64,{icon_512}", "sizes": "512x512", "type": "image/png"})

    manifest_b64 = base64.b64encode(json.dumps(manifest_obj).encode("utf-8")).decode("utf-8")

    schema_json = {
        "@context": "https://schema.org",
        "@type": "WebApplication",
        "name": "Running Rivals",
        "alternateName": ["RunningRivels", "Running Rivals Analytics"],
        "url": SITE_URL,
        "applicationCategory": "SportsApplication",
        "operatingSystem": "Web, iOS, Android",
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        "description": (
            "Running Rivals is a competitive running log and team analytics platform featuring "
            "Athletic.net rival matchmaking across 100m to Marathon, automatic PR syncing, Strava archive imports, "
            "interactive route mapping, team chat, course conversion, and NCAA recruiting standards."
        ),
    }
    seo_html = f"""
    <script>
      (function() {{
        try {{
          const doc = window.parent.document;
          const head = doc.head;
          const setMeta = (attrName, attrVal, content) => {{
            let tag = head.querySelector(`meta[${{attrName}}="${{attrVal}}"]`);
            if (!tag) {{
              tag = doc.createElement('meta');
              tag.setAttribute(attrName, attrVal);
              head.appendChild(tag);
            }}
            tag.setAttribute('content', content);
          }};
          setMeta('name', 'description', 'Running Rivals: Match with runners near your PR, map routes, import Strava data, and race weekly mileage.');
          setMeta('name', 'robots', 'index, follow');
          setMeta('name', 'apple-mobile-web-app-capable', 'yes');
          setMeta('name', 'apple-mobile-web-app-title', 'Running Rivals');
          setMeta('name', 'theme-color', '#0f172a');
          setMeta('property', 'og:title', 'Running Rivals | Match Your PR & Race Weekly Mileage');
          setMeta('property', 'og:description', 'Match with runners near your PR, map runs, import Strava exports, and track team mileage.');
          setMeta('property', 'og:type', 'website');
          setMeta('property', 'og:url', '{SITE_URL}');

          let man = head.querySelector('link[rel="manifest"]');
          if (!man) {{
            man = doc.createElement('link');
            man.setAttribute('rel', 'manifest');
            head.appendChild(man);
          }}
          man.setAttribute('href', 'data:application/manifest+json;base64,{manifest_b64}');

          let canon = head.querySelector('link[rel="canonical"]');
          if (!canon) {{
            canon = doc.createElement('link');
            canon.setAttribute('rel', 'canonical');
            head.appendChild(canon);
          }}
          canon.setAttribute('href', '{SITE_URL}');

          let ld = head.querySelector('script[type="application/ld+json"]');
          if (!ld) {{
            ld = doc.createElement('script');
            ld.setAttribute('type', 'application/ld+json');
            head.appendChild(ld);
          }}
          ld.textContent = {json.dumps(json.dumps(schema_json))};
        }} catch(e) {{}}
      }})();
    </script>
    """
    components.html(seo_html, height=0)


# ---------------------------------------------------------
# Image Compressor (Auto-Rotate + 1080px JPEG Compression)
# ---------------------------------------------------------
def compress_uploaded_photo_to_b64(uploaded_file, max_width: int = 1080, quality: int = 78) -> str:
    if uploaded_file is None:
        return ""
    uploaded_file.seek(0)
    raw_bytes = uploaded_file.read()
    if not HAS_PIL:
        return base64.b64encode(raw_bytes).decode("utf-8")
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "P", "LA"):
            bg = Image.new("RGB", img.size, (15, 23, 42))
            if img.mode == "P":
                img = img.convert("RGBA")
            bg.paste(img, mask=img.split()[-1] if "A" in img.mode else None)
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        w, h = img.size
        if w > max_width:
            new_h = int(round(h * (max_width / float(w))))
            img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)

        out_buf = io.BytesIO()
        img.save(out_buf, format="JPEG", quality=quality, optimize=True)
        return base64.b64encode(out_buf.getvalue()).decode("utf-8")
    except Exception:
        return base64.b64encode(raw_bytes).decode("utf-8")


# ---------------------------------------------------------
# Interactive Virtual Track Race Simulator (HTML5 Canvas)
# ---------------------------------------------------------
def render_virtual_track_race_simulator(
    user_name: str,
    rival_name: str,
    event_name: str,
    user_sec: float,
    rival_sec: float,
    user_mark_str: str,
    rival_mark_str: str,
):
    dist_m = ALL_RACE_DISTANCES.get(event_name, 1600.0)
    winner = user_name if user_sec < rival_sec else (rival_name if rival_sec < user_sec else "Tie")
    gap_sec = abs(round(user_sec - rival_sec, 2))
    avg_speed = dist_m / max(min(user_sec, rival_sec), 1.0)
    gap_meters = round(gap_sec * avg_speed, 1)

    sim_html = f"""
    <div style="background:#1e293b; color:#f8fafc; padding:14px; border-radius:10px; border:1px solid #334155; font-family:Inter, sans-serif;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
        <div style="font-weight:700; font-size:15px;">{event_name} Virtual Track Showdown</div>
        <div id="simClock" style="font-variant-numeric:tabular-nums; font-weight:700; color:#38bdf8;">0.00s</div>
      </div>
      <canvas id="trackCanvas" width="760" height="190" style="width:100%; height:190px; background:#0f172a; border-radius:8px; border:1px solid #334155;"></canvas>
      <div style="display:flex; gap:10px; align-items:center; margin-top:10px;">
        <button onclick="startSim()" style="background:#0284c7; color:#fff; border:none; padding:7px 14px; border-radius:6px; font-weight:600; cursor:pointer;">Replay Race (5x Speed)</button>
        <span id="simResult" style="font-size:13px; color:#cbd5e1;">
          Projected Winner: <b>{winner}</b> ({f'by {gap_sec}s / ~{gap_meters}m' if gap_sec > 0 else 'Dead Heat'})
        </span>
      </div>
    </div>
    <script>
      const canvas = document.getElementById('trackCanvas');
      const ctx = canvas.getContext('2d');
      const uName = {json.dumps(user_name)};
      const rName = {json.dumps(rival_name)};
      const uMark = {json.dumps(user_mark_str)};
      const rMark = {json.dumps(rival_mark_str)};
      const uSec = {float(user_sec)};
      const rSec = {float(rival_sec)};
      const maxSec = Math.max(uSec, rSec);
      let animId = null;
      let startTs = null;

      function drawTrack(uProg, rProg) {{
        const W = canvas.width;
        const H = canvas.height;
        ctx.clearRect(0, 0, W, H);
        ctx.fillStyle = '#7f1d1d';
        ctx.fillRect(24, 34, W - 48, 120);
        ctx.strokeStyle = '#f8fafc';
        ctx.lineWidth = 2;
        ctx.strokeRect(24, 34, W - 48, 120);

        ctx.beginPath();
        ctx.moveTo(24, 94);
        ctx.lineTo(W - 24, 94);
        ctx.strokeStyle = 'rgba(248,250,252,0.45)';
        ctx.stroke();

        const finishX = W - 64;
        ctx.beginPath();
        ctx.moveTo(finishX, 34);
        ctx.lineTo(finishX, 154);
        ctx.strokeStyle = '#38bdf8';
        ctx.lineWidth = 3;
        ctx.stroke();

        const startX = 48;
        const span = finishX - startX;
        const ux = startX + Math.min(uProg, 1.0) * span;
        const rx = startX + Math.min(rProg, 1.0) * span;

        ctx.beginPath();
        ctx.arc(ux, 64, 12, 0, Math.PI * 2);
        ctx.fillStyle = '#38bdf8';
        ctx.fill();
        ctx.fillStyle = '#f8fafc';
        ctx.font = 'bold 13px Inter, sans-serif';
        ctx.fillText(uName + ' (' + uMark + ')', Math.min(ux + 16, W - 210), 68);

        ctx.beginPath();
        ctx.arc(rx, 124, 12, 0, Math.PI * 2);
        ctx.fillStyle = '#f59e0b';
        ctx.fill();
        ctx.fillStyle = '#f8fafc';
        ctx.fillText(rName + ' (' + rMark + ')', Math.min(rx + 16, W - 210), 128);
      }}

      function step(ts) {{
        if (!startTs) startTs = ts;
        const simElapsed = ((ts - startTs) / 1000) * (maxSec / 4.5);
        document.getElementById('simClock').innerText = Math.min(simElapsed, maxSec).toFixed(2) + 's';
        drawTrack(simElapsed / uSec, simElapsed / rSec);
        if (simElapsed < maxSec) {{
          animId = requestAnimationFrame(step);
        }}
      }}

      function startSim() {{
        if (animId) cancelAnimationFrame(animId);
        startTs = null;
        animId = requestAnimationFrame(step);
      }}

      drawTrack(1.0, 1.0);
    </script>
    """
    components.html(sim_html, height=255)


# ---------------------------------------------------------
# GitHub-Style 12-Week Training Calendar Heatmap
# ---------------------------------------------------------
def render_training_heatmap(runs_rows, today_dt):
    day_miles = {}
    for r in runs_rows:
        d = parse_run_date_safe(r[1])
        day_miles[d] = round(day_miles.get(d, 0.0) + float(r[2] or 0.0), 1)

    curr_wk = get_week_start(today_dt)
    start_grid = curr_wk - timedelta(days=7 * 11)

    cells_html = []
    for w in range(12):
        col_html = ['<div style="display:flex; flex-direction:column; gap:4px;">']
        for dow in range(7):
            cell_dt = start_grid + timedelta(days=(w * 7 + dow))
            mi = day_miles.get(cell_dt, 0.0)
            if mi <= 0:
                bg = "#1e293b"
            elif mi < 4.0:
                bg = "#0369a1"
            elif mi < 7.5:
                bg = "#0ea5e9"
            else:
                bg = "#f59e0b"
            title_str = f"{cell_dt}: {mi} mi"
            col_html.append(
                f'<div title="{title_str}" style="width:16px; height:16px; border-radius:3px; background:{bg}; border:1px solid #334155;"></div>'
            )
        col_html.append("</div>")
        cells_html.append("".join(col_html))

    grid_html = f"""
    <div style="background:#131c31; border:1px solid #334155; border-radius:8px; padding:12px;">
      <div style="font-size:13px; font-weight:600; color:#f8fafc; margin-bottom:8px;">
        12-Week Consistency Heatmap <span style="color:#94a3b8; font-weight:400;">(Sky = Easy/Tempo • Gold = 7.5+ mi Long Run)</span>
      </div>
      <div style="display:flex; gap:5px; overflow-x:auto;">
        {"".join(cells_html)}
      </div>
    </div>
    """
    st.markdown(grid_html, unsafe_allow_html=True)


# ---------------------------------------------------------
# Timezone & Date Utilities
# ---------------------------------------------------------
def get_local_now() -> datetime:
    tz_name = os.environ.get("APP_TIMEZONE", "America/Los_Angeles").strip() or "America/Los_Angeles"
    try:
        return datetime.now(ZoneInfo(tz_name))
    except Exception:
        return datetime.now()


def get_local_today():
    return get_local_now().date()


def get_week_start(ref_date=None):
    d = ref_date or get_local_today()
    return d - timedelta(days=d.weekday())


def parse_run_date_safe(date_val):
    try:
        return datetime.strptime(str(date_val)[:10], "%Y-%m-%d").date()
    except Exception:
        return get_local_today()


# ---------------------------------------------------------
# Database Connection & Schema Migrations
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
            recovery_pin_hash TEXT DEFAULT '',
            team TEXT DEFAULT '',
            pr_1600 TEXT DEFAULT '',
            pr_3200 TEXT DEFAULT '',
            pr_5k TEXT DEFAULT '',
            rival TEXT DEFAULT '',
            rivals_list TEXT DEFAULT '[]',
            contest_mode TEXT DEFAULT 'Weekly Mileage',
            weekly_goal REAL DEFAULT 25.0,
            goal_race_name TEXT DEFAULT '',
            goal_race_date TEXT DEFAULT '',
            pr_100 TEXT DEFAULT '',
            pr_400 TEXT DEFAULT '',
            is_ai_rival INTEGER DEFAULT 0,
            last_pr_sync TEXT DEFAULT '',
            pr_locked INTEGER DEFAULT 0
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
            route_coords TEXT DEFAULT '',
            rpe INTEGER DEFAULT 5,
            soreness TEXT DEFAULT 'Fresh',
            elev_gain_ft REAL DEFAULT 0.0,
            surface TEXT DEFAULT 'Road',
            photo_b64 TEXT DEFAULT '',
            is_public INTEGER DEFAULT 1,
            tagged_runners TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS follows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            follower TEXT NOT NULL,
            following TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(follower, following)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS pr_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            event_name TEXT NOT NULL,
            mark_str TEXT NOT NULL,
            seconds REAL NOT NULL,
            recorded_date TEXT NOT NULL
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
        CREATE TABLE IF NOT EXISTS rival_challenges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            creator TEXT NOT NULL,
            rival TEXT NOT NULL,
            title TEXT NOT NULL,
            challenge_type TEXT NOT NULL,
            target_val REAL NOT NULL,
            week_start TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS run_reactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            giver TEXT NOT NULL,
            reaction TEXT NOT NULL,
            UNIQUE(run_id, giver, reaction)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS shoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            shoe_name TEXT NOT NULL,
            initial_miles REAL DEFAULT 0.0,
            price REAL DEFAULT 0.0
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
        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            author TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS team_chat (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team TEXT NOT NULL,
            author TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS team_wod (
            team TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            miles REAL NOT NULL,
            minutes REAL NOT NULL,
            surface TEXT NOT NULL,
            rpe INTEGER NOT NULL,
            notes TEXT NOT NULL,
            posted_by TEXT NOT NULL,
            updated_at TEXT NOT NULL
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
        CREATE TABLE IF NOT EXISTS team_polls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team TEXT NOT NULL,
            question TEXT NOT NULL,
            opt_a TEXT NOT NULL,
            opt_b TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS team_poll_votes (
            poll_id INTEGER NOT NULL,
            voter TEXT NOT NULL,
            choice TEXT NOT NULL,
            PRIMARY KEY (poll_id, voter)
        )
    """)

    for alter_sql in [
        "ALTER TABLE users ADD COLUMN recovery_pin_hash TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN rivals_list TEXT DEFAULT '[]'",
        "ALTER TABLE users ADD COLUMN contest_mode TEXT DEFAULT 'Weekly Mileage'",
        "ALTER TABLE users ADD COLUMN weekly_goal REAL DEFAULT 25.0",
        "ALTER TABLE users ADD COLUMN goal_race_name TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN goal_race_date TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_100 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_200 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_400 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_800 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_1200 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_3mi TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_half TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_marathon TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_custom_event TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_custom_time TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN is_ai_rival INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN last_pr_sync TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_locked INTEGER DEFAULT 0",
        "ALTER TABLE runs ADD COLUMN shoe TEXT DEFAULT ''",
        "ALTER TABLE runs ADD COLUMN start_lat REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN start_lon REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN end_lat REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN end_lon REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN route_coords TEXT DEFAULT ''",
        "ALTER TABLE runs ADD COLUMN rpe INTEGER DEFAULT 5",
        "ALTER TABLE runs ADD COLUMN soreness TEXT DEFAULT 'Fresh'",
        "ALTER TABLE runs ADD COLUMN elev_gain_ft REAL DEFAULT 0.0",
        "ALTER TABLE runs ADD COLUMN surface TEXT DEFAULT 'Road'",
        "ALTER TABLE runs ADD COLUMN photo_b64 TEXT DEFAULT ''",
        "ALTER TABLE runs ADD COLUMN is_public INTEGER DEFAULT 1",
        "ALTER TABLE runs ADD COLUMN tagged_runners TEXT DEFAULT ''",
        "ALTER TABLE shoes ADD COLUMN price REAL DEFAULT 0.0",
    ]:
        try:
            cur.execute(alter_sql)
        except Exception:
            pass

    try:
        conn.commit()
    except Exception:
        pass
    safe_sync(conn)
    return True


def hash_password(pw: str) -> str:
    salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
    return f"pbkdf2${salt}${dk}"


def verify_password(pw: str, stored_hash: str) -> bool:
    if not stored_hash:
        return False
    if stored_hash.startswith("pbkdf2$"):
        parts = stored_hash.split("$", 2)
        if len(parts) != 3:
            return False
        _, salt, expected_dk = parts
        actual_dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
        return hmac.compare_digest(actual_dk, expected_dk)
    legacy = hashlib.sha256(pw.encode("utf-8")).hexdigest()
    return hmac.compare_digest(legacy, stored_hash)


def make_watch_token(username: str) -> str:
    secret = os.environ.get("TURSO_AUTH_TOKEN", "runningrivels-secret-salt")
    raw = f"{username.strip().lower()}:{secret}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def make_remember_token(username: str, days: int = 30) -> str:
    secret = os.environ.get("TURSO_AUTH_TOKEN", "runningrivels-secret-salt").encode("utf-8")
    exp = int((datetime.utcnow() + timedelta(days=days)).timestamp())
    payload = f"{username.strip()}:{exp}"
    sig = hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    raw = f"{payload}:{sig}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("utf-8")


def verify_remember_token(token: str) -> str | None:
    if not token:
        return None
    try:
        decoded = base64.urlsafe_b64decode(token.encode("utf-8")).decode("utf-8")
        username, exp_str, sig = decoded.rsplit(":", 2)
        if int(exp_str) < int(datetime.utcnow().timestamp()):
            return None
        secret = os.environ.get("TURSO_AUTH_TOKEN", "runningrivels-secret-salt").encode("utf-8")
        expected_sig = hmac.new(secret, f"{username}:{exp_str}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
        if hmac.compare_digest(sig, expected_sig):
            return username
    except Exception:
        return None
    return None


def calculate_streak(dates_list) -> int:
    if not dates_list:
        return 0
    unique_days = sorted({parse_run_date_safe(d) for d in dates_list}, reverse=True)
    today = get_local_today()
    if unique_days[0] < today - timedelta(days=1):
        return 0
    streak = 1
    for i in range(1, len(unique_days)):
        if unique_days[i - 1] - unique_days[i] == timedelta(days=1):
            streak += 1
        else:
            break
    return streak


def compute_weekly_goal_streak(runs_rows, weekly_goal_mi: float, today_dt) -> int:
    if not runs_rows or weekly_goal_mi <= 0:
        return 0
    curr_wk = get_week_start(today_dt)
    streak = 0
    for w in range(1, 26):
        w_start = curr_wk - timedelta(days=7 * w)
        w_end = w_start + timedelta(days=6)
        w_sum = sum(float(r[2]) for r in runs_rows if w_start <= parse_run_date_safe(r[1]) <= w_end)
        if w_sum >= weekly_goal_mi:
            streak += 1
        else:
            break
    curr_sum = sum(float(r[2]) for r in runs_rows if parse_run_date_safe(r[1]) >= curr_wk)
    if curr_sum >= weekly_goal_mi:
        streak += 1
    return streak


def compute_total_runner_xp(runs_rows) -> tuple[int, str, int]:
    total_xp = 0
    for r in runs_rows:
        mi = float(r[2] or 0.0)
        elev = float(r[13] or 0.0)
        surf = str(r[14] or "Road")
        mult = SURFACE_XP_MULTIPLIERS.get(surf, 1.0)
        run_xp = int(round((mi * 100.0 * mult) + (elev / 25.0)))
        total_xp += max(run_xp, 10)

    tiers = [
        (0, "Rookie"),
        (1500, "JV Contender"),
        (4000, "Varsity Letter"),
        (9000, "All-League"),
        (18000, "All-Section"),
        (35000, "State Finalist"),
        (65000, "All-American"),
    ]
    rank_title = tiers[0][1]
    next_cap = tiers[1][0]
    for idx, (thresh, title) in enumerate(tiers):
        if total_xp >= thresh:
            rank_title = title
            next_cap = tiers[idx + 1][0] if idx + 1 < len(tiers) else thresh + 25000
    return total_xp, rank_title, next_cap


def compute_race_countdown_plan(goal_race_name: str, goal_race_date_str: str, weekly_goal_mi: float, today_dt):
    if not goal_race_name or not goal_race_date_str:
        return None
    try:
        r_date = datetime.strptime(goal_race_date_str[:10], "%Y-%m-%d").date()
    except Exception:
        return None
    days_out = (r_date - today_dt).days
    if days_out < 0:
        return None
    if days_out <= 7:
        phase = "Race Week Taper (50% Volume)"
        rec_mi = round(weekly_goal_mi * 0.50, 1)
        tip = "Cut volume in half, keep 4×100m strides 48h out, and prioritize 8+ hrs sleep."
    elif days_out <= 14:
        phase = "Pre-Taper Sharpening (75% Volume)"
        rec_mi = round(weekly_goal_mi * 0.75, 1)
        tip = "Maintain race-pace intensity on Tuesday, drop long run length by 25%."
    elif days_out <= 28:
        phase = "Peak Specificity Block (100% Volume)"
        rec_mi = round(weekly_goal_mi, 1)
        tip = "Hit goal-pace intervals and lock in hydration and fueling habits."
    else:
        phase = "Aerobic Base & Strength Build"
        rec_mi = round(weekly_goal_mi, 1)
        tip = "Build consistent aerobic volume, hill strides, and core strength."
    return {
        "race_name": goal_race_name,
        "days_out": days_out,
        "phase": phase,
        "rec_miles": rec_mi,
        "tip": tip,
    }


def generate_ai_coach_debrief(
    last_run_row,
    my_week_mi: float,
    weekly_goal_mi: float,
    acwr_ratio: float,
    rival_name: str,
    riv_week_mi: float,
) -> str:
    if not last_run_row:
        return "Log your first run today to unlock personalized recovery pacing, injury-risk load checks, and rival catch-up advice."
    mi = float(last_run_row[2])
    mins = float(last_run_row[3])
    rpe = int(last_run_row[11] or 5)
    surf = str(last_run_row[14] or "Road")
    pace_s = format_seconds_to_pace((mins * 60.0) / max(mi, 0.01))

    if acwr_ratio > 1.35:
        load_msg = f"Your acute:chronic workload ratio is **{acwr_ratio}x** (high spike)—make tomorrow an easy recovery jog or mobility day."
    elif rpe >= 8:
        load_msg = f"High-effort session (`RPE {rpe}/10` on {surf} at `{pace_s}/mi`)—follow up with 30–40 min easy aerobic recovery tomorrow."
    else:
        load_msg = f"Controlled aerobic work (`{mi} mi` at `{pace_s}/mi`, `RPE {rpe}/10`)—you're primed for a quality workout next."

    if rival_name:
        diff = round(my_week_mi - riv_week_mi, 1)
        if diff < 0:
            riv_msg = f"You trail **{rival_name}** by **{abs(diff)} mi** this week."
        elif diff > 0:
            riv_msg = f"You lead **{rival_name}** by **+{diff} mi** this week."
        else:
            riv_msg = f"You're dead even with **{rival_name}** at **{my_week_mi} mi**."
        return f"{load_msg} {riv_msg}"

    rem = max(0.0, round(weekly_goal_mi - my_week_mi, 1))
    return f"{load_msg} **{rem} mi** remaining to hit your `{weekly_goal_mi} mi` weekly goal."


def compute_earned_badges(total_miles: float, streak_days: int, run_count: int) -> list[str]:
    badges = []
    if run_count >= 1:
        badges.append("First Run")
    if streak_days >= 7:
        badges.append("7-Day Streak")
    if streak_days >= 30:
        badges.append("30-Day Streak")
    if total_miles >= 50:
        badges.append("50 Mi Club")
    if total_miles >= 100:
        badges.append("100 Mi Club")
    if total_miles >= 250:
        badges.append("250 Mi Season")
    if total_miles >= 500:
        badges.append("500 Mi Club")
    return badges


def compute_acwr(runs_rows, today_dt) -> tuple[float, float, float]:
    last_7_mi = sum(
        float(r[2]) for r in runs_rows
        if 0 <= (today_dt - parse_run_date_safe(r[1])).days <= 6
    )
    last_28_mi = sum(
        float(r[2]) for r in runs_rows
        if 0 <= (today_dt - parse_run_date_safe(r[1])).days <= 27
    )
    chronic_weekly_avg = last_28_mi / 4.0
    ratio = round(last_7_mi / max(chronic_weekly_avg, 1.0), 2) if chronic_weekly_avg > 0 else 1.0
    return round(last_7_mi, 1), round(chronic_weekly_avg, 1), ratio


def compute_rivalry_series_record(my_runs, rival_runs, today_dt, weeks_back: int = 8) -> tuple[int, int, int, int]:
    wins, losses, ties = 0, 0, 0
    consecutive_wins = 0
    streak_broken = False
    curr_wk_start = get_week_start(today_dt)
    for w in range(weeks_back):
        w_start = curr_wk_start - timedelta(days=7 * w)
        w_end = w_start + timedelta(days=6)
        m_sum = sum(float(r[2]) for r in my_runs if w_start <= parse_run_date_safe(r[1]) <= w_end)
        r_sum = sum(float(x[1]) for x in rival_runs if w_start <= parse_run_date_safe(x[0]) <= w_end)
        if m_sum == 0 and r_sum == 0:
            continue
        if m_sum > r_sum:
            wins += 1
            if not streak_broken:
                consecutive_wins += 1
        elif r_sum > m_sum:
            losses += 1
            streak_broken = True
        else:
            ties += 1
            streak_broken = True
    return wins, losses, ties, consecutive_wins


def compute_last_week_recap(my_runs, rival_runs, today_dt) -> tuple[float, float]:
    curr_wk_start = get_week_start(today_dt)
    last_wk_start = curr_wk_start - timedelta(days=7)
    last_wk_end = curr_wk_start - timedelta(days=1)
    my_last = round(
        sum(float(r[2]) for r in my_runs if last_wk_start <= parse_run_date_safe(r[1]) <= last_wk_end),
        1,
    )
    riv_last = round(
        sum(float(x[1]) for x in rival_runs if last_wk_start <= parse_run_date_safe(x[0]) <= last_wk_end),
        1,
    )
    return my_last, riv_last


def build_daily_race_df(my_runs, riv_runs_all, week_start_dt, my_name: str, rival_name: str) -> pd.DataFrame:
    day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    rows = []
    cum_me = 0.0
    cum_riv = 0.0
    for idx, d_lbl in enumerate(day_names):
        day_dt = week_start_dt + timedelta(days=idx)
        m_day = sum(float(r[2]) for r in my_runs if parse_run_date_safe(r[1]) == day_dt)
        r_day = sum(float(x[1]) for x in riv_runs_all if parse_run_date_safe(x[0]) == day_dt)
        cum_me = round(cum_me + m_day, 1)
        cum_riv = round(cum_riv + r_day, 1)
        rows.append({
            "Day": f"{idx + 1}. {d_lbl}",
            my_name: cum_me,
            rival_name: cum_riv,
        })
    return pd.DataFrame(rows).set_index("Day")


def compute_best_weekly_effort_points(run_tuples, week_start_dt) -> float:
    best_pts = 0.0
    for r_dt, r_mi, r_min in run_tuples:
        if parse_run_date_safe(r_dt) >= week_start_dt and float(r_mi) > 0 and float(r_min) > 0:
            meters = float(r_mi) * 1609.344
            sec = float(r_min) * 60.0
            pts = compute_cross_event_points("Custom", sec, custom_meters=meters)
            if pts > best_pts:
                best_pts = pts
    return round(best_pts, 1)


def compute_equalizer_weekly_score(run_tuples, week_start_dt) -> float:
    total_eq = 0.0
    for r_dt, r_mi, r_min in run_tuples:
        if parse_run_date_safe(r_dt) >= week_start_dt and float(r_mi) > 0 and float(r_min) > 0:
            meters = float(r_mi) * 1609.344
            sec = float(r_min) * 60.0
            pts = compute_cross_event_points("Custom", sec, custom_meters=meters)
            total_eq += (pts / 10.0) * float(r_mi)
    return round(total_eq, 1)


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
    hours = int(sec // 3600)
    rem_after_hr = sec % 3600
    mins = int(rem_after_hr // 60)
    rem = rem_after_hr % 60
    if hours > 0:
        whole_sec = int(round(rem))
        if whole_sec == 60:
            mins += 1
            whole_sec = 0
        if mins == 60:
            hours += 1
            mins = 0
        return f"{hours}:{mins:02d}:{whole_sec:02d}"
    if include_hundredths:
        return f"{mins}:{rem:05.2f}" if mins > 0 else f"{rem:.2f}s"
    whole_sec = int(round(rem))
    if whole_sec == 60:
        mins += 1
        whole_sec = 0
    return f"{mins}:{whole_sec:02d}"


def check_and_record_automatic_pr(conn, cur, username: str, miles: float, minutes: float, run_date_str: str, my_all_prs: dict) -> str | None:
    if miles <= 0 or minutes <= 0:
        return None
    total_sec = minutes * 60.0
    distance_windows = [
        ("1600m", 0.98, 1.02, "pr_1600"),
        ("3 Mile", 2.95, 3.04, "pr_3mi"),
        ("5K", 3.05, 3.16, "pr_5k"),
        ("Half Marathon", 13.0, 13.25, "pr_half"),
        ("Marathon", 26.0, 26.45, "pr_marathon"),
    ]
    for ev_name, min_mi, max_mi, db_col in distance_windows:
        if min_mi <= miles <= max_mi:
            old_mark = my_all_prs.get(ev_name, "")
            old_sec = parse_time_to_seconds(old_mark)
            new_mark = format_seconds_to_pace(total_sec, include_hundredths=(ev_name == "1600m"))
            if old_sec is None or total_sec < (old_sec - 0.5):
                cur.execute(f"UPDATE users SET {db_col} = ? WHERE username = ?", (new_mark, username))
                cur.execute(
                    "INSERT INTO pr_history (username, event_name, mark_str, seconds, recorded_date) VALUES (?, ?, ?, ?, ?)",
                    (username, ev_name, new_mark, float(total_sec), run_date_str),
                )
                try:
                    conn.commit()
                except Exception:
                    pass
                safe_sync(conn)
                if old_sec:
                    diff_s = round(old_sec - total_sec, 1)
                    return f"NEW {ev_name} PR! {new_mark} (beat previous {old_mark} by {diff_s}s)"
                return f"FIRST {ev_name} PR RECORDED: {new_mark}!"
    return None


# ---------------------------------------------------------
# Athletic.net Course-to-Course Converter
# ---------------------------------------------------------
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
    "Flat Track 3 Mile (4828m)": {"dist_mi": 3.00, "factor": 0.9620},
    "Flat Track 1600m (1 Mile)": {"dist_mi": 0.99419, "factor": 0.2920},
}


def convert_athletic_net_courses(race_a_query: str, race_b_query: str, time_a_str: str, time_a_sec: float):
    for name_a, info_a in BUILTIN_COURSES.items():
        if race_a_query.strip().lower() == name_a.lower():
            for name_b, info_b in BUILTIN_COURSES.items():
                if race_b_query.strip().lower() == name_b.lower():
                    mult = info_b["factor"] / info_a["factor"]
                    return {
                        "converted_sec": time_a_sec * mult,
                        "multiplier": mult,
                        "race_a_resolved": name_a,
                        "race_b_resolved": name_b,
                        "dist_a": f"{info_a['dist_mi']:.2f} mi",
                        "dist_b": f"{info_b['dist_mi']:.2f} mi",
                        "explanation": "Calibrated using official course distance and terrain factors.",
                        "sample_comparisons": [
                            {"Tier": "Top 10 Varsity Boys", "Course A": format_seconds_to_pace(860 * info_a["factor"]), "Course B": format_seconds_to_pace(860 * info_b["factor"])},
                            {"Tier": "Top 50 Varsity Boys", "Course A": format_seconds_to_pace(920 * info_a["factor"]), "Course B": format_seconds_to_pace(920 * info_b["factor"])},
                            {"Tier": "Top 50 Varsity Girls", "Course A": format_seconds_to_pace(1065 * info_a["factor"]), "Course B": format_seconds_to_pace(1065 * info_b["factor"])},
                        ],
                        "source": "Course Rating Engine",
                    }

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        prompt = f"""You are a cross country and track statistician using Athletic.net data.
A runner ran {time_a_str} ({time_a_sec:.2f} seconds) at "{race_a_query}".
Convert this exact performance to an equivalent finish time at "{race_b_query}".
Respond ONLY with valid JSON (no markdown fences) matching this exact schema:
{{
  "race_a_resolved": "Full official race/course name",
  "race_b_resolved": "Full official race/course name",
  "dist_a": "e.g. 3.00 miles or 5000m",
  "dist_b": "e.g. 2.93 miles or 5000m",
  "multiplier": 1.0683,
  "converted_seconds": 993.5,
  "explanation": "1-sentence explanation referencing course distance and terrain.",
  "sample_comparisons": [
    {{"Tier": "Top 10 Varsity Boys", "Course A": "14:20", "Course B": "15:18"}},
    {{"Tier": "Top 50 Varsity Boys", "Course A": "15:05", "Course B": "16:07"}},
    {{"Tier": "Top 50 Varsity Girls", "Course A": "17:30", "Course B": "18:42"}}
  ]
}}"""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.1},
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw_json = json.loads(resp.read().decode("utf-8"))
            text_out = raw_json["candidates"][0]["content"]["parts"][0]["text"].strip()
            text_out = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_out).strip()
            parsed = json.loads(text_out)
            mult = float(parsed.get("multiplier", 1.0))
            conv_s = float(parsed.get("converted_seconds", time_a_sec * mult))
            if 0.3 < mult < 3.5:
                conv_s = time_a_sec * mult
            return {
                "converted_sec": conv_s,
                "multiplier": mult,
                "race_a_resolved": parsed.get("race_a_resolved", race_a_query),
                "race_b_resolved": parsed.get("race_b_resolved", race_b_query),
                "dist_a": parsed.get("dist_a", "3.0 mi / 5K"),
                "dist_b": parsed.get("dist_b", "3.0 mi / 5K"),
                "explanation": parsed.get("explanation", "Calibrated from course records and distance factors."),
                "sample_comparisons": parsed.get("sample_comparisons", []),
                "source": "Athletic.net Course Database",
            }
        except Exception:
            pass

    def match_builtin_fuzzy(q: str):
        ql = q.lower()
        for k, v in BUILTIN_COURSES.items():
            if any(tok in ql for tok in ["woodbridge", "silverlakes"]) and "woodbridge" in k.lower():
                return k, v
            if any(tok in ql for tok in ["mt. sac", "mt sac", "mtsac"]) and "mt. sac" in k.lower():
                return k, v
            if any(tok in ql for tok in ["woodward", "state meet", "fresno"]) and "woodward" in k.lower():
                return k, v
            if "crystal" in ql and "crystal" in k.lower():
                return k, v
            if "stanford" in ql and "stanford" in k.lower():
                return k, v
            if any(tok in ql for tok in ["balboa", "foot locker", "footlocker"]) and "balboa" in k.lower():
                return k, v
            if "cortlandt" in ql and "cortlandt" in k.lower():
                return k, v
            if any(tok in ql for tok in ["glendoveer", "nxr"]) and "glendoveer" in k.lower():
                return k, v
            if "3 mile" in ql and "3 mile" in k.lower():
                return k, v
            if "1600" in ql and "1600" in k.lower():
                return k, v
        return q, {"dist_mi": 3.10686, "factor": 1.0050}

    res_a, info_a = match_builtin_fuzzy(race_a_query)
    res_b, info_b = match_builtin_fuzzy(race_b_query)
    mult = info_b["factor"] / info_a["factor"]
    return {
        "converted_sec": time_a_sec * mult,
        "multiplier": mult,
        "race_a_resolved": res_a,
        "race_b_resolved": res_b,
        "dist_a": f"{info_a['dist_mi']:.2f} mi",
        "dist_b": f"{info_b['dist_mi']:.2f} mi",
        "explanation": "Calibrated using baseline course ratings and distance factors.",
        "sample_comparisons": [],
        "source": "Course Rating Engine",
    }


# ---------------------------------------------------------
# Cross-Event Performance Equalizer & Recruiting Standards
# ---------------------------------------------------------
EVENT_BENCHMARKS = {
    "100m": {"meters": 100.0, "elite_sec": 9.80, "dev_sec": 13.80},
    "200m": {"meters": 200.0, "elite_sec": 19.80, "dev_sec": 28.50},
    "400m": {"meters": 400.0, "elite_sec": 44.00, "dev_sec": 65.00},
    "800m": {"meters": 800.0, "elite_sec": 102.00, "dev_sec": 160.00},
    "1200m": {"meters": 1200.0, "elite_sec": 162.00, "dev_sec": 260.00},
    "1600m": {"meters": 1609.34, "elite_sec": 225.00, "dev_sec": 365.00},
    "3 Mile": {"meters": 4828.03, "elite_sec": 745.00, "dev_sec": 1265.00},
    "5K": {"meters": 5000.0, "elite_sec": 775.00, "dev_sec": 1320.00},
    "Half Marathon": {"meters": 21097.5, "elite_sec": 3480.00, "dev_sec": 6300.00},
    "Marathon": {"meters": 42195.0, "elite_sec": 7260.00, "dev_sec": 13800.00},
}


def compute_custom_event_benchmark(custom_meters: float) -> dict:
    m = max(float(custom_meters), 50.0)
    elite_sec = 9.80 * ((m / 100.0) ** 1.075)
    dev_sec = 13.80 * ((m / 100.0) ** 1.125)
    return {"meters": m, "elite_sec": elite_sec, "dev_sec": dev_sec}


def compute_cross_event_points(event_name: str, time_sec: float, custom_meters: float = 3000.0) -> float:
    ref = EVENT_BENCHMARKS.get(event_name) or compute_custom_event_benchmark(custom_meters)
    elite = ref["elite_sec"]
    dev = ref["dev_sec"]
    ratio = math.sqrt(0.5)
    zero_sec = (dev - ratio * elite) / (1.0 - ratio)
    if time_sec >= zero_sec:
        return 0.0
    pts = 1000.0 * (((zero_sec - time_sec) / (zero_sec - elite)) ** 2)
    return round(max(pts, 0.0), 1)


def convert_points_to_event_seconds(points: float, target_event: str, custom_meters: float = 3000.0) -> float:
    ref = EVENT_BENCHMARKS.get(target_event) or compute_custom_event_benchmark(custom_meters)
    elite = ref["elite_sec"]
    dev = ref["dev_sec"]
    ratio = math.sqrt(0.5)
    zero_sec = (dev - ratio * elite) / (1.0 - ratio)
    if points <= 0:
        return zero_sec
    frac = math.sqrt(points / 1000.0)
    return zero_sec - frac * (zero_sec - elite)


RECRUITING_STANDARDS = {
    "Boys / Men": {
        "100m": {"NCAA D1 Scholarship": 10.55, "NCAA D1 Walk-On / D2": 10.85, "NCAA D3 / NAIA": 11.25},
        "200m": {"NCAA D1 Scholarship": 21.30, "NCAA D1 Walk-On / D2": 21.95, "NCAA D3 / NAIA": 22.80},
        "400m": {"NCAA D1 Scholarship": 47.50, "NCAA D1 Walk-On / D2": 49.20, "NCAA D3 / NAIA": 51.50},
        "800m": {"NCAA D1 Scholarship": 112.0, "NCAA D1 Walk-On / D2": 116.0, "NCAA D3 / NAIA": 122.0},
        "1600m": {"NCAA D1 Scholarship": 252.0, "NCAA D1 Walk-On / D2": 262.0, "NCAA D3 / NAIA": 276.0},
        "3 Mile": {"NCAA D1 Scholarship": 880.0, "NCAA D1 Walk-On / D2": 920.0, "NCAA D3 / NAIA": 975.0},
        "5K": {"NCAA D1 Scholarship": 915.0, "NCAA D1 Walk-On / D2": 955.0, "NCAA D3 / NAIA": 1015.0},
    },
    "Girls / Women": {
        "100m": {"NCAA D1 Scholarship": 11.75, "NCAA D1 Walk-On / D2": 12.15, "NCAA D3 / NAIA": 12.75},
        "200m": {"NCAA D1 Scholarship": 24.10, "NCAA D1 Walk-On / D2": 24.95, "NCAA D3 / NAIA": 26.20},
        "400m": {"NCAA D1 Scholarship": 55.20, "NCAA D1 Walk-On / D2": 57.80, "NCAA D3 / NAIA": 61.50},
        "800m": {"NCAA D1 Scholarship": 131.0, "NCAA D1 Walk-On / D2": 137.0, "NCAA D3 / NAIA": 146.0},
        "1600m": {"NCAA D1 Scholarship": 295.0, "NCAA D1 Walk-On / D2": 310.0, "NCAA D3 / NAIA": 332.0},
        "3 Mile": {"NCAA D1 Scholarship": 1030.0, "NCAA D1 Walk-On / D2": 1085.0, "NCAA D3 / NAIA": 1170.0},
        "5K": {"NCAA D1 Scholarship": 1070.0, "NCAA D1 Walk-On / D2": 1130.0, "NCAA D3 / NAIA": 1220.0},
    },
}

ALL_RACE_DISTANCES = {
    "100m": 100.0,
    "200m": 200.0,
    "400m": 400.0,
    "800m": 800.0,
    "1200m": 1200.0,
    "1600m": 1600.0,
    "3 Mile": 4828.03,
    "5K": 5000.0,
    "Half Marathon": 21097.5,
    "Marathon": 42195.0,
    "Custom": 3000.0,
}


def build_split_strategy_table(
    total_meters: float,
    total_seconds: float,
    strategy: str,
    shift_pct: float,
):
    if total_meters <= 400.0:
        unit_meters = 100.0
        unit_label = "100m"
    elif total_meters <= 5000.0:
        unit_meters = 400.0
        unit_label = "Lap"
    else:
        unit_meters = 1609.344
        unit_label = "Mile"

    num_full = int(total_meters // unit_meters)
    rem_meters = total_meters - (num_full * unit_meters)

    segments = []
    for i in range(num_full):
        if unit_label == "100m":
            segments.append((f"{(i + 1) * 100}m", unit_meters))
        elif unit_label == "Lap":
            segments.append((f"Lap {i + 1} ({int(round((i + 1) * unit_meters))}m)", unit_meters))
        else:
            segments.append((f"Mile {i + 1}", unit_meters))

    if rem_meters > 10.0:
        if unit_label in ("100m", "Lap"):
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
            "Split": format_seconds_to_pace(seg_sec, True),
            "Pace": f"{format_seconds_to_pace(pace_per_mile)}/mi",
            "Clock": format_seconds_to_pace(cum_sec, True),
        })

    return pd.DataFrame(rows), first_400_sec


def generate_story_card_png(title: str, subtitle: str, rows: list[tuple[str, str]]):
    if not HAS_PIL:
        return None
    img = Image.new("RGB", (1080, 1920), color=(15, 23, 42))
    draw = ImageDraw.Draw(img)

    try:
        font_lg = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 60)
        font_md = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 42)
        font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 32)
    except Exception:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()
        font_sm = ImageFont.load_default()

    draw.rectangle([60, 120, 1020, 320], fill=(30, 41, 59), outline=(14, 165, 233), width=4)
    draw.text((100, 155), title, fill=(248, 250, 252), font=font_lg)
    draw.text((100, 240), subtitle, fill=(56, 189, 248), font=font_sm)

    y = 400
    for label, val in rows:
        draw.rounded_rectangle([60, y, 1020, y + 185], radius=16, fill=(30, 41, 59))
        draw.text((100, y + 32), label, fill=(148, 163, 184), font=font_sm)
        draw.text((100, y + 92), val, fill=(248, 250, 252), font=font_md)
        y += 225

    draw.text((280, 1780), SITE_DISPLAY, fill=(56, 189, 248), font=font_md)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def compute_vdot(distance_meters: float, time_seconds: float) -> float:
    t_min = time_seconds / 60.0
    v = distance_meters / t_min
    vo2 = -4.60 + 0.182258 * v + 0.000104 * (v ** 2)
    pct_max = 0.8 + 0.1894393 * math.exp(-0.012778 * t_min) + 0.2989558 * math.exp(-0.1932605 * t_min)
    return vo2 / pct_max


def predict_race_seconds_from_vdot(vdot: float, target_meters: float) -> float:
    low, high = 1.0, 360.0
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


def altitude_vo2_retention(elevation_ft: float) -> float:
    km = max(0.0, elevation_ft * 0.0003048)
    return max(0.75, 1.0 - 0.0065 * (km ** 1.35))


def haversine_meters(lat1, lon1, lat2, lon2) -> float:
    r_lat1, r_lon1 = map(math.radians, (lat1, lon1))
    r_lat2, r_lon2 = map(math.radians, (lat2, lon2))
    dlat = r_lat2 - r_lat1
    dlon = r_lon2 - r_lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(r_lat1) * math.cos(r_lat2) * math.sin(dlon / 2) ** 2
    return 6371000.0 * 2.0 * math.asin(math.sqrt(a))


def parse_gpx_bytes(raw_bytes: bytes):
    tree = ET.parse(io.BytesIO(raw_bytes))
    root = tree.getroot()
    ns = {"gpx": "http://www.topografix.com/GPX/1/1"}
    trkpts = root.findall(".//gpx:trkpt", ns) or root.findall(".//{*}trkpt")
    if len(trkpts) < 2:
        return None

    points = []
    for pt in trkpts:
        lat = float(pt.attrib["lat"])
        lon = float(pt.attrib["lon"])
        ts = None
        ele_m = None
        time_el = pt.find("gpx:time", ns) or pt.find("{*}time")
        if time_el is not None and time_el.text:
            try:
                ts = datetime.fromisoformat(time_el.text.replace("Z", "+00:00"))
            except ValueError:
                pass
        ele_el = pt.find("gpx:ele", ns) or pt.find("{*}ele")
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
                    "Split": f"{format_seconds_to_pace(split_sec)}/mi",
                    "Clock": format_seconds_to_pace((pt_ts - points[0][2]).total_seconds()),
                })
                mile_start_time = pt_ts
            else:
                mile_splits.append({"Mile": f"Mile {current_mile}", "Split": "—", "Clock": "—"})
            current_mile += 1

    miles = round(total_meters / 1609.344, 2)
    elev_gain_ft = round(elev_gain_meters * 3.28084, 0)
    valid_ts = [p[2] for p in points if p[2] is not None]
    if len(valid_ts) >= 2:
        minutes = round(max((valid_ts[-1] - valid_ts[0]).total_seconds() / 60.0, 0.1), 1)
        run_date = valid_ts[0].date()
    else:
        minutes = 0.0
        run_date = get_local_today()

    gap_pace_str = ""
    if miles > 0 and minutes > 0:
        actual_pace_sec = (minutes * 60.0) / miles
        climb_per_mile = elev_gain_ft / miles
        flat_equiv_sec = max(actual_pace_sec - (climb_per_mile / 100.0) * 12.0, 180.0)
        gap_pace_str = format_seconds_to_pace(flat_equiv_sec)

    trimmed_coords = [
        [round(points[i][0], 5), round(points[i][1], 5)]
        for i in range(len(points))
        if 150.0 <= cum_distances[i] <= max(total_meters - 150.0, 150.0)
    ]
    if len(trimmed_coords) < 2:
        trimmed_coords = [[round(p[0], 5), round(p[1], 5)] for p in points]
    if len(trimmed_coords) > 120:
        step = len(trimmed_coords) / 120.0
        trimmed_coords = [trimmed_coords[int(i * step)] for i in range(120)]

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
        "route_coords": trimmed_coords,
        "map_df": pd.DataFrame(trimmed_coords, columns=["lat", "lon"]),
        "splits_df": pd.DataFrame(mile_splits),
    }


def parse_gpx_file(uploaded_file):
    uploaded_file.seek(0)
    return parse_gpx_bytes(uploaded_file.read())


def _parse_strava_date(raw_date: str) -> str:
    raw_date = str(raw_date or "").strip()
    for fmt in ("%b %d, %Y, %I:%M:%S %p", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%m/%d/%Y %H:%M:%S", "%Y-%m-%d"):
        try:
            return str(datetime.strptime(raw_date, fmt).date())
        except ValueError:
            continue
    return str(get_local_today())


def parse_strava_bulk_export(uploaded_file) -> list[dict]:
    uploaded_file.seek(0)
    raw = uploaded_file.read()
    fname = uploaded_file.name.lower()
    extracted_runs = []

    def parse_activities_csv_text(csv_text: str, gpx_lookup: dict | None = None):
        reader = csv.DictReader(io.StringIO(csv_text))
        for row in reader:
            act_type = (row.get("Activity Type") or row.get("type") or "").strip().lower()
            if act_type and "run" not in act_type:
                continue
            raw_dist = row.get("Distance") or row.get("distance") or "0"
            try:
                dist_val = float(str(raw_dist).replace(",", ""))
            except ValueError:
                dist_val = 0.0
            miles = round(dist_val / 1609.344, 2) if dist_val > 500 else round(dist_val * 0.621371, 2)

            raw_time = row.get("Moving Time") or row.get("Elapsed Time") or row.get("moving_time") or "0"
            try:
                sec_val = float(str(raw_time).replace(",", ""))
            except ValueError:
                sec_val = 0.0
            minutes = round(max(sec_val / 60.0, 0.1), 1)
            if miles < 0.1 or minutes < 0.5:
                continue

            run_dt = _parse_strava_date(row.get("Activity Date") or row.get("start_date_local") or "")
            act_name = (row.get("Activity Name") or row.get("name") or "Strava Run").strip()
            act_desc = (row.get("Activity Description") or "").strip()
            notes = f"{act_name} — {act_desc}".strip(" —") if act_desc else act_name
            shoe = (row.get("Activity Gear") or "").strip()

            elev_raw = row.get("Elevation Gain") or "0"
            try:
                elev_ft = round(float(str(elev_raw).replace(",", "")) * 3.28084, 0)
            except ValueError:
                elev_ft = 0.0

            s_lat = s_lon = e_lat = e_lon = None
            r_coords_json = ""
            rel_file = (row.get("Filename") or "").strip()
            if gpx_lookup and rel_file:
                base_fn = os.path.basename(rel_file).lower()
                if base_fn in gpx_lookup:
                    gpx_parsed = gpx_lookup[base_fn]
                    s_lat, s_lon = gpx_parsed["start_lat"], gpx_parsed["start_lon"]
                    e_lat, e_lon = gpx_parsed["end_lat"], gpx_parsed["end_lon"]
                    r_coords_json = json.dumps(gpx_parsed["route_coords"])

            extracted_runs.append({
                "run_date": run_dt,
                "miles": miles,
                "minutes": minutes,
                "notes": notes,
                "shoe": shoe,
                "elev_gain_ft": elev_ft,
                "start_lat": s_lat,
                "start_lon": s_lon,
                "end_lat": e_lat,
                "end_lon": e_lon,
                "route_coords": r_coords_json,
            })

    if fname.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            gpx_map = {}
            for member in zf.namelist():
                if member.lower().endswith(".gpx"):
                    try:
                        parsed_g = parse_gpx_bytes(zf.read(member))
                        if parsed_g:
                            gpx_map[os.path.basename(member).lower()] = parsed_g
                    except Exception:
                        pass
            csv_members = [m for m in zf.namelist() if m.lower().endswith("activities.csv")]
            if csv_members:
                parse_activities_csv_text(zf.read(csv_members[0]).decode("utf-8", errors="ignore"), gpx_lookup=gpx_map)
            else:
                for g_info in gpx_map.values():
                    extracted_runs.append({
                        "run_date": str(g_info["date"]),
                        "miles": g_info["miles"],
                        "minutes": g_info["minutes"] or 25.0,
                        "notes": g_info["title"],
                        "shoe": "",
                        "elev_gain_ft": g_info["elev_gain_ft"],
                        "start_lat": g_info["start_lat"],
                        "start_lon": g_info["start_lon"],
                        "end_lat": g_info["end_lat"],
                        "end_lon": g_info["end_lon"],
                        "route_coords": json.dumps(g_info["route_coords"]),
                    })
    else:
        parse_activities_csv_text(raw.decode("utf-8", errors="ignore"))

    return extracted_runs


def render_interactive_route_mapper(center_lat: float = 33.042, center_lon: float = -116.868):
    map_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
      <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
      <style>
        body {{ margin: 0; font-family: Inter, sans-serif; background: #0f172a; color: #f8fafc; }}
        #toolbar {{
          display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
          padding: 8px 10px; background: #1e293b; border-bottom: 1px solid #334155;
        }}
        button {{
          background: #0284c7; color: #fff; border: none; padding: 6px 12px;
          border-radius: 6px; font-weight: 600; cursor: pointer; font-size: 13px;
        }}
        button.sec {{ background: #334155; }}
        button.danger {{ background: #dc2626; }}
        #map {{ height: 320px; width: 100%; }}
        #status {{ font-size: 13px; font-weight: 600; color: #38bdf8; margin-left: auto; }}
        #outputBox {{
          padding: 8px 10px; background: #131c31; font-size: 12px;
          display: flex; gap: 8px; align-items: center;
        }}
        input {{
          flex: 1; background: #1e293b; color: #f8fafc; border: 1px solid #334155;
          padding: 6px 8px; border-radius: 6px; font-size: 12px;
        }}
      </style>
    </head>
    <body>
      <div id="toolbar">
        <button type="button" onclick="locateMe()">My Location</button>
        <button type="button" class="sec" onclick="undoPoint()">Undo Point</button>
        <button type="button" class="danger" onclick="clearMap()">Clear</button>
        <span id="status">Tap map to draw route: 0.00 mi</span>
      </div>
      <div id="map"></div>
      <div id="outputBox">
        <input id="routePayload" readonly placeholder="Tap points on the map above, then copy route code..." />
        <button type="button" onclick="copyPayload()">Copy Route</button>
      </div>
      <script>
        const map = L.map('map').setView([{center_lat}, {center_lon}], 13);
        L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
          maxZoom: 19,
          attribution: '&copy; OpenStreetMap'
        }}).addTo(map);

        let pts = [];
        let markers = [];
        let poly = L.polyline([], {{ color: '#0284c7', weight: 5 }}).addTo(map);

        function haversineMiles(lat1, lon1, lat2, lon2) {{
          const R = 3958.8;
          const dLat = (lat2 - lat1) * Math.PI / 180;
          const dLon = (lon2 - lon1) * Math.PI / 180;
          const a = Math.sin(dLat/2)**2 + Math.cos(lat1*Math.PI/180)*Math.cos(lat2*Math.PI/180)*Math.sin(dLon/2)**2;
          return R * 2 * Math.asin(Math.sqrt(a));
        }}

        function recalc() {{
          poly.setLatLngs(pts);
          let miles = 0;
          for (let i = 1; i < pts.length; i++) {{
            miles += haversineMiles(pts[i-1][0], pts[i-1][1], pts[i][0], pts[i][1]);
          }}
          const rounded = Math.round(miles * 100) / 100;
          document.getElementById('status').innerText = 'Route Distance: ' + rounded.toFixed(2) + ' mi (' + pts.length + ' pts)';
          if (pts.length >= 2) {{
            document.getElementById('routePayload').value = JSON.stringify({{ miles: rounded, coords: pts }});
          }} else {{
            document.getElementById('routePayload').value = '';
          }}
        }}

        map.on('click', function(e) {{
          const lat = Math.round(e.latlng.lat * 100000) / 100000;
          const lng = Math.round(e.latlng.lng * 100000) / 100000;
          pts.push([lat, lng]);
          const m = L.circleMarker([lat, lng], {{ radius: 5, color: '#38bdf8', fillOpacity: 1 }}).addTo(map);
          markers.push(m);
          recalc();
        }});

        function undoPoint() {{
          if (pts.length > 0) {{
            pts.pop();
            const m = markers.pop();
            if (m) map.removeLayer(m);
            recalc();
          }}
        }}

        function clearMap() {{
          pts = [];
          markers.forEach(m => map.removeLayer(m));
          markers = [];
          recalc();
        }}

        function locateMe() {{
          if (navigator.geolocation) {{
            navigator.geolocation.getCurrentPosition(pos => {{
              map.setView([pos.coords.latitude, pos.coords.longitude], 14);
            }});
          }}
        }}

        function copyPayload() {{
          const box = document.getElementById('routePayload');
          if (!box.value) return;
          box.select();
          navigator.clipboard.writeText(box.value);
          document.getElementById('status').innerText = 'Copied! Paste into Map Route box below.';
        }}
      </script>
    </body>
    </html>
    """
    components.html(map_html, height=415)


def render_help_center(webhook_url: str = ""):
    with st.popover("Help & Sync", use_container_width=False):
        turso_url = os.getenv("TURSO_DATABASE_URL", "").strip()
        turso_token = os.getenv("TURSO_AUTH_TOKEN", "").strip()
        is_cloud_synced = bool(turso_url and turso_token)
        status_label = "Turso Cloud Active" if is_cloud_synced else "Local SQLite Mode"

        st.markdown(
            f"""
            <div class="white-card" style="background-color: #FFFFFF; border: 1px solid #000000; border-radius: 6px; padding: 0.5rem 0.75rem; font-size: 0.85rem; margin-bottom: 0.6rem;">
                <strong>Database:</strong> {status_label}
            </div>
            """,
            unsafe_allow_html=True,
        )

        h_strava, h_watch, h_pwa = st.tabs(["Strava Import", "iOS Shortcut", "Install App"])
        with h_strava:
            st.markdown(
                "1. On Strava.com go to **Settings → My Account → Download or Delete Your Account → Request Your Archive**.\n"
                "2. Upload the `.ZIP` file (or `activities.csv`) inside **Log Run → Import Strava Data** (duplicates are automatically skipped)."
            )
        with h_watch:
            st.markdown(
                "Trigger this URL from **Apple Shortcuts** (`Get Contents of URL`) to auto-log any watch workout in 1 tap:"
            )
            if webhook_url:
                st.code(webhook_url, language="text")

        with h_pwa:
            st.markdown(
                "**iPhone (Safari):** Tap the **Share** icon (`↑`) at the bottom → **Add to Home Screen**.\n\n"
                "**Android (Chrome):** Tap the `⋮` menu → **Install App** or **Add to Home Screen**."
            )


def render_splits_and_vdot_tools(
    default_5k_pr: str = "18:30",
    target_weekly_miles: float = 30.0,
    rival_ghost_options: dict | None = None,
    current_user: str = "",
    current_team: str = "",
):
    sub_splits, sub_vdot, sub_plan, sub_env, sub_track, sub_timer, sub_warmup = st.tabs([
        "Splits",
        "VDOT",
        "7-Day Plan",
        "Weather & Altitude",
        "Lane Staggers",
        "Ghost Lap Timer",
        "Warm-Up",
    ])

    with sub_splits:
        c1, c2 = st.columns(2)
        with c1:
            distance_choice = st.selectbox("Distance", STANDARD_EVENTS, index=5, key="split_dist_sel")
            custom_split_meters = 3000.0
            if distance_choice == "Custom":
                custom_split_meters = st.number_input("Meters", min_value=50.0, max_value=100000.0, value=3000.0, step=100.0, key="split_custom_m")
        with c2:
            goal_time_str = st.text_input("Target Time", value=DEFAULT_EVENT_MARKS.get(distance_choice, "5:00"), key="split_goal_time")

        s1, s2 = st.columns([1.3, 1])
        with s1:
            split_strategy = st.radio("Pacing", ["Even Splits", "Negative Split", "Positive Split"], horizontal=True)
        with s2:
            shift_pct = 0.0 if split_strategy == "Even Splits" else st.slider("Shift (%)", 1.0, 10.0, 3.0, 0.5)

        total_meters = custom_split_meters if distance_choice == "Custom" else ALL_RACE_DISTANCES[distance_choice]
        total_seconds = parse_time_to_seconds(goal_time_str)

        if not total_seconds or total_seconds <= 0:
            st.warning("Enter a valid time (e.g., 4:55 or 17:45).")
            lap_400_sec = 75.0
        else:
            avg_sec_per_meter = total_seconds / total_meters
            splits_df, opening_400 = build_split_strategy_table(total_meters, total_seconds, split_strategy, shift_pct)
            lap_400_sec = opening_400 if opening_400 > 0 else (avg_sec_per_meter * 400.0)

            m1, m2, m3 = st.columns(3)
            m1.metric("200m Pace", format_seconds_to_pace(avg_sec_per_meter * 200.0, True))
            m2.metric("400m Pace", format_seconds_to_pace(avg_sec_per_meter * 400.0, True))
            m3.metric("Mile Pace", format_seconds_to_pace(avg_sec_per_meter * 1609.344, True))

            if not splits_df.empty:
                st.dataframe(splits_df, use_container_width=True, hide_index=True)

            # UPGRADE 12: 1-Tap Post Splits to Team Chat
            if current_user and current_team:
                if st.button("Post Split Sheet to Team Message Board", key="post_splits_chat_btn"):
                    conn_s = get_db(sync_first=True)
                    cur_s = conn_s.cursor()
                    msg_txt = (
                        f"[Split Sheet] {distance_choice} @ {goal_time_str} ({split_strategy}) — "
                        f"400m: {format_seconds_to_pace(avg_sec_per_meter * 400.0, True)} | "
                        f"Mile: {format_seconds_to_pace(avg_sec_per_meter * 1609.344, True)}/mi"
                    )
                    cur_s.execute(
                        "INSERT INTO team_chat (team, author, body, created_at) VALUES (?, ?, ?, ?)",
                        (current_team, current_user, msg_txt, get_local_now().strftime("%Y-%m-%d %H:%M")),
                    )
                    try:
                        conn_s.commit()
                    except Exception:
                        pass
                    safe_sync(conn_s)
                    st.success("Posted split sheet to Team Message Board!")

    with sub_vdot:
        vc1, vc2 = st.columns(2)
        with vc1:
            ref_dist_label = st.selectbox("Event", ["1600m", "3 Mile", "5K", "Half Marathon", "Marathon"], index=2)
        with vc2:
            ref_time_input = st.text_input("Finish Time", value=default_5k_pr if default_5k_pr else "18:30")

        ref_meters_map = {"1600m": 1600.0, "3 Mile": 4828.03, "5K": 5000.0, "Half Marathon": 21097.5, "Marathon": 42195.0}
        ref_sec = parse_time_to_seconds(ref_time_input)
        if not ref_sec or ref_sec < 180:
            st.warning("Enter a valid race time (e.g., 4:45 or 18:30).")
            vdot_score = 52.0
        else:
            vdot_score = compute_vdot(ref_meters_map[ref_dist_label], ref_sec)
            st.metric("VDOT Score", f"{vdot_score:.1f}")

            easy_slow = pace_per_mile_from_vo2_fraction(vdot_score, 0.62)
            easy_fast = pace_per_mile_from_vo2_fraction(vdot_score, 0.70)
            thresh_pace = pace_per_mile_from_vo2_fraction(vdot_score, 0.88)
            interval_pace = pace_per_mile_from_vo2_fraction(vdot_score, 0.98)
            rep_pace = pace_per_mile_from_vo2_fraction(vdot_score, 1.05)

            p_col, r_col = st.columns(2)
            with p_col:
                st.markdown("**Training Paces**")
                paces_df = pd.DataFrame([
                    {"Zone": "Easy", "Pace": f"{format_seconds_to_pace(easy_fast)}–{format_seconds_to_pace(easy_slow)}/mi"},
                    {"Zone": "Threshold", "Pace": f"{format_seconds_to_pace(thresh_pace)}/mi"},
                    {"Zone": "Interval", "Pace": f"{format_seconds_to_pace(interval_pace)}/mi ({format_seconds_to_pace(interval_pace / 4.023, True)}/400m)"},
                    {"Zone": "Repetition", "Pace": f"{format_seconds_to_pace(rep_pace)}/mi ({format_seconds_to_pace(rep_pace / 8.046, True)}/200m)"},
                ])
                st.dataframe(paces_df, use_container_width=True, hide_index=True)

            with r_col:
                st.markdown("**Race Equivalents**")
                eq_rows = []
                for label, dist_m in [("800m", 800.0), ("1600m", 1600.0), ("3 Mile", 4828.03), ("5K", 5000.0), ("Half Marathon", 21097.5), ("Marathon", 42195.0)]:
                    pred_s = predict_race_seconds_from_vdot(vdot_score, dist_m)
                    eq_rows.append({"Distance": label, "Time": format_seconds_to_pace(pred_s)})
                st.dataframe(pd.DataFrame(eq_rows), use_container_width=True, hide_index=True)

    with sub_plan:
        pc1, pc2 = st.columns(2)
        with pc1:
            plan_miles = st.number_input("Weekly Miles", min_value=10.0, max_value=120.0, value=float(target_weekly_miles), step=2.0)
        with pc2:
            plan_focus = st.selectbox("Phase", ["Base Building", "Mid-Season Speed", "Championship Taper"])

        easy_p = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.66))
        tempo_p = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.88))
        int_400 = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.98) / 4.023, True)

        if "Base" in plan_focus:
            w_schedule = [
                ("Mon", f"{round(plan_miles * 0.16, 1)} mi Easy + 4×100m strides", f"{easy_p}/mi"),
                ("Tue", f"{round(plan_miles * 0.18, 1)} mi Fartlek (6×2 min surge)", f"{tempo_p}/mi"),
                ("Wed", f"{round(plan_miles * 0.14, 1)} mi Recovery", f"{easy_p}/mi"),
                ("Thu", f"{round(plan_miles * 0.18, 1)} mi Hill Repeats", f"{easy_p}/mi"),
                ("Fri", f"{round(plan_miles * 0.10, 1)} mi Shakeout", f"{easy_p}/mi"),
                ("Sat", f"{round(plan_miles * 0.24, 1)} mi Long Run", f"{easy_p}→{tempo_p}"),
                ("Sun", "Rest / Mobility", "Rest"),
            ]
        elif "Mid-Season" in plan_focus:
            w_schedule = [
                ("Mon", f"{round(plan_miles * 0.15, 1)} mi Easy + Strides", f"{easy_p}/mi"),
                ("Tue", f"{round(plan_miles * 0.18, 1)} mi 5×1000m (2:00 rest)", f"{int_400}/400m"),
                ("Wed", f"{round(plan_miles * 0.14, 1)} mi Recovery", f"{easy_p}/mi"),
                ("Thu", f"{round(plan_miles * 0.18, 1)} mi 3×1 Mi Tempo (1:00 rest)", f"{tempo_p}/mi"),
                ("Fri", f"{round(plan_miles * 0.12, 1)} mi Shakeout + Strides", f"{easy_p}/mi"),
                ("Sat", f"{round(plan_miles * 0.23, 1)} mi Race / Long Run", "Race Pace"),
                ("Sun", "Rest / Mobility", "Rest"),
            ]
        else:
            taper_mi = round(plan_miles * 0.65, 1)
            w_schedule = [
                ("Mon", f"{round(taper_mi * 0.20, 1)} mi Easy + Strides", f"{easy_p}/mi"),
                ("Tue", f"{round(taper_mi * 0.24, 1)} mi 4×400m @ Race Pace", f"{int_400}/400m"),
                ("Wed", f"{round(taper_mi * 0.18, 1)} mi Recovery", f"{easy_p}/mi"),
                ("Thu", f"{round(taper_mi * 0.20, 1)} mi Easy + 3×200m", f"{easy_p}/mi"),
                ("Fri", f"{round(taper_mi * 0.18, 1)} mi 15 min Shakeout", f"{easy_p}/mi"),
                ("Sat", "RACE DAY", "Peak"),
                ("Sun", "Rest", "Rest"),
            ]
        st.dataframe(pd.DataFrame(w_schedule, columns=["Day", "Workout", "Pace"]), use_container_width=True, hide_index=True)

    with sub_env:
        e1, e2, e3 = st.columns(3)
        with e1:
            st.markdown("**Altitude**")
            alt_time_str = st.text_input("Sea-Level Time", value="17:30")
            elev_ft = st.number_input("Elevation (ft)", min_value=0, max_value=12000, value=5400, step=200)
            alt_sec = parse_time_to_seconds(alt_time_str)
            if alt_sec:
                ret = altitude_vo2_retention(elev_ft)
                alt_equiv_sec = alt_sec / ret
                st.metric(f"At {elev_ft:,} ft", format_seconds_to_pace(alt_equiv_sec, True), delta=f"+{round(alt_equiv_sec - alt_sec, 1)}s", delta_color="inverse")
        with e2:
            st.markdown("**Heat & Humidity**")
            base_pace_str = st.text_input("Pace (/mi)", value="6:00")
            temp_f = st.slider("Temp (°F)", 50, 105, 82)
            humidity_pct = st.slider("Humidity (%)", 10, 100, 55)
            bp_sec = parse_time_to_seconds(base_pace_str)
            if bp_sec:
                heat_pen = max(0.0, (temp_f - 60) * 0.45) + max(0.0, (humidity_pct - 50) * 0.12)
                st.metric("Adjusted Pace", f"{format_seconds_to_pace(bp_sec + heat_pen)}/mi", delta=f"+{heat_pen:.1f}s/mi", delta_color="inverse")
        with e3:
            st.markdown("**Wind & Fueling**")
            wind_mph = st.slider("Wind (mph)", -20, 25, 12)
            wind_delta_sec = round(wind_mph * 0.85 if wind_mph > 0 else wind_mph * 0.45, 1)
            body_wt = st.number_input("Weight (lbs)", 80, 300, 140, 2)
            st.metric("Wind Impact", f"{wind_delta_sec:+.1f}s/mi", delta="Headwind" if wind_delta_sec > 0 else "Tailwind", delta_color="inverse" if wind_delta_sec > 0 else "normal")
            st.caption(f"Pre-race: `{round(body_wt * 0.8)}g` carbs + `{round(body_wt * 0.12)} oz` water.")

    with sub_track:
        lane_rows = []
        for lane in range(1, 9):
            extra_per_lap = round((lane - 1) * 7.67, 2)
            lane_rows.append({
                "Lane": f"Lane {lane}",
                "200m": f"+{round(extra_per_lap / 2.0, 2)} m",
                "400m": f"+{extra_per_lap} m",
                "1600m": f"+{round(extra_per_lap * 4.0, 1)} m",
            })
        st.dataframe(pd.DataFrame(lane_rows), use_container_width=True, hide_index=True)

    # UPGRADE 3: Dual-Tone Ghost Pace Audio Beep Pacer
    with sub_timer:
        default_beep = round(lap_400_sec, 1)
        if rival_ghost_options:
            ghost_labels = ["Custom / Splits Tab Pace"] + list(rival_ghost_options.keys())
            picked_ghost = st.selectbox("Rival Ghost Pace Beep (400m Lap)", ghost_labels, key="ghost_beep_sel")
            if picked_ghost != "Custom / Splits Tab Pace":
                default_beep = round(rival_ghost_options[picked_ghost], 1)

        target_lap_sec = st.number_input("Target 400m Split (sec) — High Beep = On Pace, Low Tone = Behind", min_value=10.0, max_value=600.0, value=float(default_beep), step=0.1)
        timer_html = f"""
        <div style="background:#1e293b; color:#f8fafc; padding:16px; border-radius:10px; border:1px solid #334155; font-family:Inter, sans-serif;">
          <div style="font-size:38px; font-weight:700; text-align:center; margin-bottom:10px; font-variant-numeric:tabular-nums;" id="clock">00:00.0</div>
          <div style="display:flex; gap:8px; justify-content:center; margin-bottom:12px;">
            <button onclick="startTimer()" style="background:#16a34a; color:#fff; border:none; padding:9px 16px; border-radius:6px; font-weight:600; cursor:pointer;">Start</button>
            <button onclick="recordLap()" style="background:#0284c7; color:#fff; border:none; padding:9px 16px; border-radius:6px; font-weight:600; cursor:pointer;">Split</button>
            <button onclick="resetTimer()" style="background:#dc2626; color:#fff; border:none; padding:9px 16px; border-radius:6px; font-weight:600; cursor:pointer;">Reset</button>
          </div>
          <div id="laps" style="font-size:14px; max-height:150px; overflow-y:auto;"></div>
        </div>
        <script>
          let startTime = 0, elapsed = 0, timerId = null, lastLapTime = 0, lapCount = 0, lastBeepIndex = 0;
          const targetBeepMs = {target_lap_sec} * 1000;
          function playTone(freqHz) {{
            try {{
              const ctx = new (window.AudioContext || window.webkitAudioContext)();
              const osc = ctx.createOscillator();
              osc.type = 'sine';
              osc.frequency.setValueAtTime(freqHz, ctx.currentTime);
              osc.connect(ctx.destination);
              osc.start();
              osc.stop(ctx.currentTime + 0.22);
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
              playTone(920);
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
            const deltaSec = ((split - targetBeepMs) / 1000).toFixed(1);
            const onPace = split <= targetBeepMs;
            playTone(onPace ? 1046 : 440);
            const tag = onPace ? '<span style="color:#38bdf8;">(ON PACE ' + deltaSec + 's)</span>' : '<span style="color:#f59e0b;">(BEHIND +' + deltaSec + 's)</span>';
            const div = document.getElementById('laps');
            div.innerHTML = '<div><b>Lap ' + lapCount + ':</b> ' + fmt(split) + ' ' + tag + '</div>' + div.innerHTML;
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
        components.html(timer_html, height=250)

    with sub_warmup:
        race_ev = st.selectbox("Category", ["Track (100m – 1600m)", "Distance & XC (3 Mile – Marathon)"])
        if "Track" in race_ev:
            steps = [
                "T-60 min: Hydrate (8–12 oz) & check spikes",
                "T-45 min: 10–12 min easy warm-up jog",
                "T-25 min: Dynamic drills (A-skips, B-skips, leg swings)",
                "T-15 min: Put on spikes + 4×100m strides",
                "T-5 min: Check in at clerk",
            ]
        else:
            steps = [
                "T-65 min: Walk key course turns & hydrate",
                "T-45 min: 12–15 min team warm-up jog",
                "T-25 min: Dynamic mobility drills",
                "T-15 min: Racing shoes + 4×100m strides",
                "T-5 min: Line up at start box",
            ]
        for idx, s in enumerate(steps):
            st.checkbox(s, key=f"wu_{race_ev}_{idx}")


# ---------------------------------------------------------
# App Initialization, iOS Watch URL Logger & Remember-Me Session
# ---------------------------------------------------------
init_db()
inject_seo_and_pwa()

# UPGRADE 14: Apple Shortcuts / Watch URL Auto-Logger (?watch_log=1&user=...&token=...&mi=5.0&min=38.0)
if st.query_params.get("watch_log") == "1":
    w_user = st.query_params.get("user", "").strip()
    w_tok = st.query_params.get("token", "").strip()
    try:
        w_mi = float(st.query_params.get("mi", "0"))
        w_min = float(st.query_params.get("min", "0"))
    except ValueError:
        w_mi, w_min = 0.0, 0.0
    w_note = st.query_params.get("notes", "Apple Watch Shortcut Run").strip()
    if w_user and w_mi > 0 and w_min > 0 and hmac.compare_digest(w_tok, make_watch_token(w_user)):
        conn_w = get_db(sync_first=True)
        cur_w = conn_w.cursor()
        cur_w.execute(
            "INSERT INTO runs (username, run_date, miles, minutes, notes, rpe, surface, is_public) VALUES (?, ?, ?, ?, ?, 5, 'Road', 1)",
            (w_user, str(get_local_today()), w_mi, w_min, w_note),
        )
        try:
            conn_w.commit()
        except Exception:
            pass
        safe_sync(conn_w)
        st.session_state["user"] = w_user
        st.toast(f"Watch run logged: {w_mi} mi in {w_min} min!")
    try:
        for k in ["watch_log", "user", "token", "mi", "min", "notes"]:
            if k in st.query_params:
                del st.query_params[k]
    except Exception:
        pass

if "user" not in st.session_state:
    st.session_state["user"] = None
if "remember_token_to_save" not in st.session_state:
    st.session_state["remember_token_to_save"] = None
if "clear_remember_token" not in st.session_state:
    st.session_state["clear_remember_token"] = False
if "pending_rival" not in st.session_state:
    st.session_state["pending_rival"] = ""
if "pending_pr" not in st.session_state:
    st.session_state["pending_pr"] = ("1600m", "4:55")

url_rem_tok = st.query_params.get("rem", "").strip()
if not st.session_state["user"] and url_rem_tok:
    valid_u = verify_remember_token(url_rem_tok)
    if valid_u:
        st.session_state["user"] = valid_u
    try:
        del st.query_params["rem"]
    except Exception:
        pass

if st.session_state.get("clear_remember_token"):
    components.html(
        "<script>try{window.parent.localStorage.removeItem('rr_rem_tok');}catch(e){}</script>",
        height=0,
    )
    st.session_state["clear_remember_token"] = False
elif st.session_state.get("remember_token_to_save"):
    tok_js = json.dumps(st.session_state["remember_token_to_save"])
    components.html(
        f"<script>try{{window.parent.localStorage.setItem('rr_rem_tok', {tok_js});}}catch(e){{}}</script>",
        height=0,
    )
    st.session_state["remember_token_to_save"] = None
elif not st.session_state["user"] and not url_rem_tok:
    components.html(
        """
        <script>
          try {
            const tok = window.parent.localStorage.getItem('rr_rem_tok');
            if (tok) {
              const u = new URL(window.parent.location.href);
              if (!u.searchParams.get('rem')) {
                u.searchParams.set('rem', tok);
                window.parent.location.replace(u.toString());
              }
            }
          } catch(e) {}
        </script>
        """,
        height=0,
    )

query_crew = st.query_params.get("crew", "").strip()

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

    html, body, [class*="css"] {
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    }
    .stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"], [data-testid="stSidebar"] {
        background-color: #0f172a !important;
        color: #f8fafc !important;
    }
    .stApp p, .stApp span, .stApp label, .stApp h1, .stApp h2, .stApp h3, .stApp h4,
    .stApp li, .stApp small, .stApp strong, .stApp em,
    .stApp div[data-testid="stCaptionContainer"],
    .stApp div[data-testid="stMetricValue"],
    .stApp div[data-testid="stMetricLabel"] {
        color: #f8fafc !important;
    }
    [data-testid="stAlert"] p,
    [data-testid="stAlert"] span,
    [data-testid="stAlert"] strong,
    [data-testid="stAlert"] em,
    [data-testid="stAlert"] div {
        color: #000000 !important;
    }
    .white-card,
    .white-card div,
    .white-card span,
    .white-card strong,
    .white-card a,
    .white-card p {
        color: #000000 !important;
    }
    [data-testid="stMetricValue"] {
        font-variant-numeric: tabular-nums;
        font-weight: 700 !important;
    }
    input, textarea, [data-baseweb="select"] > div, [data-baseweb="input"] > div {
        background-color: #1e293b !important;
        color: #f8fafc !important;
        border: 1px solid #334155 !important;
        border-radius: 6px !important;
    }
    [data-baseweb="popover"], [data-baseweb="menu"], ul[role="listbox"], li[role="option"] {
        background-color: #1e293b !important;
        color: #f8fafc !important;
    }
    li[role="option"]:hover {
        background-color: #334155 !important;
    }
    button[kind="secondary"], button[kind="primary"], [data-testid="stFormSubmitButton"] button,
    [data-testid="stDownloadButton"] button, [data-testid="stPopover"] button {
        background-color: #1e293b !important;
        color: #f8fafc !important;
        border: 1px solid #475569 !important;
        border-radius: 6px !important;
        font-weight: 600 !important;
    }
    button[kind="primary"], [data-testid="stFormSubmitButton"] button[kind="primary"] {
        background-color: #0284c7 !important;
        border-color: #0284c7 !important;
        color: #ffffff !important;
    }
    [data-testid="stExpander"], [data-testid="stForm"], [data-testid="stVerticalBlockBorderWrapper"] {
        background-color: #131c31 !important;
        border-color: #334155 !important;
        border-radius: 8px !important;
    }
    button[data-baseweb="tab"] p {
        color: #94a3b8 !important;
        font-weight: 500 !important;
    }
    button[data-baseweb="tab"][aria-selected="true"] p {
        color: #38bdf8 !important;
        font-weight: 700 !important;
    }
    code {
        background-color: #1e293b !important;
        color: #38bdf8 !important;
        border: 1px solid #334155;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

hdr_left, hdr_right = st.columns([4, 1.2])
with hdr_left:
    st.title("Running Rivals")
    st.caption("Match your PR. Race weekly mileage.")
with hdr_right:
    st.write("")
    active_webhook = ""
    if st.session_state["user"]:
        u_curr = st.session_state["user"]
        active_webhook = f"{SITE_URL}/?watch_log=1&user={u_curr}&token={make_watch_token(u_curr)}&mi=4.0&min=30.0"
    render_help_center(active_webhook)

# ---------------------------------------------------------
# Logged-Out Landing View
# ---------------------------------------------------------
if not st.session_state["user"]:
    match_col, auth_col = st.columns([1.15, 1.0])

    with match_col:
        with st.container(border=True):
            st.subheader("1. Find Your Rival")
            match_mode = st.radio(
                "Mode",
                ["Match by PR", "Search Name / School"],
                horizontal=True,
                key="guest_rival_mode",
            )

            if match_mode == "Match by PR":
                g_col0, g_col1, g_col2, g_col3 = st.columns([1.2, 0.9, 1.1, 1.1])
                with g_col0:
                    guest_city = st.text_input("City (optional)", placeholder="Ramona", key="guest_city_in")
                with g_col1:
                    guest_gender = st.selectbox("Division", ["M", "F"], key="guest_gen_sel")
                with g_col2:
                    guest_ev = st.selectbox("Event", STANDARD_EVENTS, index=5, key="guest_ev_sel")
                with g_col3:
                    default_guest_mark = DEFAULT_EVENT_MARKS.get(guest_ev, "4:55")
                    guest_pr = st.text_input("Your PR", value=default_guest_mark, key="guest_pr_in")

                guest_custom_ev_name = ""
                if guest_ev == "Custom":
                    guest_custom_ev_name = st.text_input("Event Name", placeholder="e.g., 3200m", key="guest_custom_ev_in")

                if st.button("Match Rival", type="primary", use_container_width=True):
                    with st.spinner("Matching..."):
                        sec_matches = search_athletic_net_section_rivals(
                            user_city=guest_city,
                            event_short=guest_ev,
                            user_pr_str=guest_pr,
                            gender=guest_gender,
                            custom_event_label=guest_custom_ev_name,
                        )
                    if sec_matches:
                        conn_g = get_db(sync_first=True)
                        cur_g = conn_g.cursor()
                        for m_item in sec_matches:
                            persist_real_athletic_net_rival(conn_g, cur_g, m_item, hash_password, safe_sync)
                        st.session_state["guest_candidate_list"] = sec_matches
                        st.session_state["guest_matched_rival"] = sec_matches[0]
                        st.session_state["pending_pr"] = (guest_ev, guest_pr)
                    else:
                        st.warning("No match found. Try searching by name or school.")

                if st.session_state.get("guest_candidate_list"):
                    cand_opts = [f"{c['username']} — {c['time']} ({c['school']})" for c in st.session_state["guest_candidate_list"]]
                    picked_idx = st.selectbox("Top Matches", range(len(cand_opts)), format_func=lambda i: cand_opts[i], key="guest_pick_closest_sel")
                    st.session_state["guest_matched_rival"] = st.session_state["guest_candidate_list"][picked_idx]

            else:
                m_c1, m_c2, m_c3 = st.columns([2.0, 0.9, 1.1])
                with m_c1:
                    manual_q = st.text_input("Name or School", placeholder="Grant Beasley, Poway...", key="guest_manual_q")
                with m_c2:
                    manual_gen = st.selectbox("Division", ["M", "F"], key="guest_manual_gen")
                with m_c3:
                    st.write("")
                    st.write("")
                    if st.button("Search", type="primary", use_container_width=True):
                        conn_g = get_db(sync_first=True)
                        cur_g = conn_g.cursor()
                        cur_g.execute(
                            "SELECT username, team, pr_1600, pr_5k FROM users WHERE COALESCE(is_ai_rival, 0) = 0 AND (username LIKE ? OR team LIKE ?) LIMIT 10",
                            (f"%{manual_q.strip()}%", f"%{manual_q.strip()}%"),
                        )
                        local_users = [
                            {
                                "username": r[0],
                                "team": r[1] or "Member",
                                "school": r[1] or "Running Rivals",
                                "section": "Community",
                                "event": "1600m / 5K",
                                "time": r[2] or r[3] or "Active",
                                "diff": 0.0,
                                "profile_url": SITE_URL,
                                "reason": f"Running Rivals member ({r[1] or 'Independent'}).",
                            }
                            for r in cur_g.fetchall()
                        ]
                        anet_hits = search_athletic_net_by_name_or_school(manual_q, gender=manual_gen)
                        for item in anet_hits:
                            persist_real_athletic_net_rival(conn_g, cur_g, item, hash_password, safe_sync)
                        combined_hits = local_users + anet_hits
                        if combined_hits:
                            st.session_state["guest_manual_hits"] = combined_hits
                            st.session_state["guest_matched_rival"] = combined_hits[0]
                        else:
                            st.info("No runner found. Try another name or school.")

                if st.session_state.get("guest_manual_hits"):
                    hit_labels = [f"{h['username']} ({h['school']} • {h['time']})" for h in st.session_state["guest_manual_hits"]]
                    sel_hit = st.selectbox("Select Rival", range(len(hit_labels)), format_func=lambda i: hit_labels[i], key="guest_manual_pick")
                    st.session_state["guest_matched_rival"] = st.session_state["guest_manual_hits"][sel_hit]

            matched = st.session_state.get("guest_matched_rival")
            if matched:
                st.session_state["pending_rival"] = matched["username"]
                profile_link = matched.get("profile_url", "https://www.athletic.net")
                gap_txt = f" • Gap: <strong>{matched['diff']:.2f}s</strong>" if matched.get("diff", 0) > 0 else ""
                st.markdown(
                    f"""
                    <div class="white-card" style="background-color: #FFFFFF; border: 1px solid #000000; border-radius: 8px; padding: 0.85rem 1rem; margin-top: 0.6rem;">
                        <div style="font-size: 1.05rem; font-weight: 700;">
                            Rival: <a href="{profile_link}" target="_blank" style="text-decoration: underline;">{matched['username']}</a> ({matched['school']})
                        </div>
                        <div style="font-size: 0.9rem; margin-top: 0.2rem;">
                            {matched['event']}: <strong>{matched['time']}</strong>{gap_txt}
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

    with auth_col:
        with st.container(border=True):
            st.subheader("2. Start Racing")
            tab_signup, tab_login, tab_reset = st.tabs(["Create Account", "Sign In", "Reset Password"])

            with tab_signup:
                with st.form("signup_form"):
                    new_u = st.text_input("Username")
                    new_p = st.text_input("Password", type="password")
                    new_pin = st.text_input("4-Digit Recovery PIN", max_chars=6, placeholder="e.g., 1600")
                    new_team = st.text_input("Team or School (optional)", value=query_crew, placeholder="e.g., Ramona XC")
                    remember_signup = st.checkbox("Remember me for 30 days", value=True, key="rem_signup")
                    if st.form_submit_button("Create Account", type="primary", use_container_width=True):
                        if not new_u.strip() or not new_p:
                            st.error("Enter a username and password.")
                        elif len(new_pin.strip()) < 4:
                            st.error("Enter a 4-digit Recovery PIN.")
                        else:
                            conn = get_db(sync_first=True)
                            cur = conn.cursor()
                            cur.execute("SELECT username FROM users WHERE username = ?", (new_u.strip(),))
                            if cur.fetchone():
                                st.error("Username already taken.")
                            else:
                                locked_riv = (
                                    st.session_state["pending_rival"]
                                    if st.session_state["pending_rival"] != new_u.strip()
                                    else ""
                                )
                                init_rivals_json = json.dumps([locked_riv]) if locked_riv else "[]"
                                p_ev, p_val = st.session_state["pending_pr"]
                                db_col = EVENT_TO_DB_COL.get(p_ev, "pr_1600")
                                cur.execute(
                                    f"INSERT INTO users (username, password_hash, recovery_pin_hash, team, rival, rivals_list, {db_col}) "
                                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    (
                                        new_u.strip(),
                                        hash_password(new_p),
                                        hash_password(new_pin.strip()),
                                        new_team.strip(),
                                        locked_riv,
                                        init_rivals_json,
                                        p_val,
                                    ),
                                )
                                try:
                                    conn.commit()
                                except Exception:
                                    pass
                                auto_sync_athlete_prs(conn, cur, new_u.strip(), school_hint=new_team.strip(), force=False, respect_manual_lock=True)
                                safe_sync(conn)
                                st.session_state["user"] = new_u.strip()
                                if remember_signup:
                                    st.session_state["remember_token_to_save"] = make_remember_token(new_u.strip())
                                st.rerun()

            with tab_login:
                with st.form("login_form"):
                    u_in = st.text_input("Username")
                    p_in = st.text_input("Password", type="password")
                    remember_login = st.checkbox("Remember me for 30 days", value=True, key="rem_login")
                    if st.form_submit_button("Sign In", type="primary", use_container_width=True):
                        conn = get_db(sync_first=True)
                        cur = conn.cursor()
                        cur.execute(
                            "SELECT username, password_hash FROM users WHERE username = ?",
                            (u_in.strip(),),
                        )
                        row = cur.fetchone()
                        if row and verify_password(p_in, row[1]):
                            logged_u = row[0]
                            if not str(row[1]).startswith("pbkdf2$"):
                                cur.execute(
                                    "UPDATE users SET password_hash = ? WHERE username = ?",
                                    (hash_password(p_in), logged_u),
                                )
                            if st.session_state["pending_rival"] and st.session_state["pending_rival"] != logged_u:
                                cur.execute(
                                    "UPDATE users SET rival = ? WHERE username = ?",
                                    (st.session_state["pending_rival"], logged_u),
                                )
                            try:
                                conn.commit()
                            except Exception:
                                pass
                            safe_sync(conn)
                            st.session_state["user"] = logged_u
                            if remember_login:
                                st.session_state["remember_token_to_save"] = make_remember_token(logged_u)
                            else:
                                st.session_state["clear_remember_token"] = True
                            st.rerun()
                        else:
                            st.error("Invalid username or password.")

            with tab_reset:
                with st.form("reset_pw_form"):
                    r_u = st.text_input("Username")
                    r_pin = st.text_input("Recovery PIN", type="password", max_chars=6)
                    r_new_p = st.text_input("New Password", type="password")
                    if st.form_submit_button("Reset Password", type="primary", use_container_width=True):
                        conn = get_db(sync_first=True)
                        cur = conn.cursor()
                        cur.execute(
                            "SELECT username, COALESCE(recovery_pin_hash, '') FROM users WHERE username = ?",
                            (r_u.strip(),),
                        )
                        r_row = cur.fetchone()
                        if not r_row or not r_row[1]:
                            st.error("Account not found or no PIN set.")
                        elif not verify_password(r_pin.strip(), r_row[1]):
                            st.error("Incorrect Recovery PIN.")
                        elif len(r_new_p) < 4:
                            st.error("Password must be at least 4 characters.")
                        else:
                            cur.execute(
                                "UPDATE users SET password_hash = ? WHERE username = ?",
                                (hash_password(r_new_p), r_row[0]),
                            )
                            try:
                                conn.commit()
                            except Exception:
                                pass
                            safe_sync(conn)
                            st.success("Password updated! Switch to Sign In.")

    st.divider()
    left_col, right_col = st.columns([1.05, 1.15])

    with left_col:
        conn = get_db()
        cur = conn.cursor()
        if query_crew:
            st.subheader(f"{query_crew} Leaderboard")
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
            st.subheader("Leaderboard")
            cur.execute("""
                SELECT u.username, u.team, COALESCE(SUM(r.miles), 0) as total_miles, COUNT(r.id) as run_count
                FROM users u
                LEFT JOIN runs r ON u.username = r.username
                WHERE COALESCE(u.is_ai_rival, 0) = 0
                GROUP BY u.username, u.team
                ORDER BY total_miles DESC
                LIMIT 10
            """)

        leaders = cur.fetchall()
        if leaders:
            df_lead = pd.DataFrame(leaders, columns=["Athlete", "Team", "Miles", "Runs"])
            df_lead["Miles"] = df_lead["Miles"].round(1)
            st.dataframe(df_lead, use_container_width=True, hide_index=True)
        else:
            st.markdown(
                """
                <div class="white-card" style="background-color: #FFFFFF; border: 1px solid #000000; border-radius: 6px; padding: 0.75rem 1rem; font-weight: 500;">
                    Create an account to claim #1 on the leaderboard.
                </div>
                """,
                unsafe_allow_html=True,
            )

    with right_col:
        st.subheader("Recent Runs")
        cur.execute("""
            SELECT r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, COALESCE(r.photo_b64, '')
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE COALESCE(r.is_public, 1) = 1
            ORDER BY r.run_date DESC, r.id DESC
            LIMIT 5
        """)
        pub_posts = cur.fetchall()
        if pub_posts:
            for p_user, p_team, p_dt, p_mi, p_min, p_note, p_photo in pub_posts:
                p_pace = format_seconds_to_pace((float(p_min) * 60.0) / max(float(p_mi), 0.01))
                with st.container(border=True):
                    st.markdown(f"**{p_user}** {f'({p_team})' if p_team else ''}  •  `{p_dt}`")
                    st.caption(f"{p_mi} mi in {p_min} min ({p_pace}/mi)")
                    if p_note:
                        st.write(p_note)
                    if p_photo:
                        st.image(base64.b64decode(p_photo), use_container_width=True)
        else:
            st.caption("No runs posted yet.")

    with st.expander("Pace, VDOT & Track Tools", expanded=False):
        render_splits_and_vdot_tools()

    st.divider()
    st.caption(f"Running Rivals • {SITE_DISPLAY}")
    st.stop()
# ---------------------------------------------------------
# Logged-In Workspace (Part 2 of 2 — All 15 Upgrades Active)
# ---------------------------------------------------------
conn = get_db(sync_first=True)
cur = conn.cursor()
user = st.session_state["user"]

cur.execute("""
    SELECT team, pr_1600, pr_3200, pr_5k, rival,
           COALESCE(rivals_list, '[]'), COALESCE(contest_mode, 'Weekly Mileage'),
           COALESCE(weekly_goal, 25.0), COALESCE(goal_race_name, ''), COALESCE(goal_race_date, ''),
           COALESCE(pr_100, ''), COALESCE(pr_400, ''),
           COALESCE(pr_200, ''), COALESCE(pr_800, ''), COALESCE(pr_1200, ''),
           COALESCE(pr_3mi, ''), COALESCE(pr_half, ''), COALESCE(pr_marathon, ''),
           COALESCE(pr_custom_event, ''), COALESCE(pr_custom_time, '')
    FROM users WHERE username = ?
""", (user,))
user_profile = cur.fetchone()
if not user_profile:
    st.session_state["user"] = None
    st.rerun()

(
    my_team,
    my_1600,
    my_3200,
    my_5k,
    my_rival,
    rivals_list_raw,
    my_contest_mode,
    my_weekly_goal,
    my_goal_race,
    my_goal_date,
    my_100,
    my_400,
    my_200,
    my_800,
    my_1200,
    my_3mi,
    my_half,
    my_marathon,
    my_custom_ev,
    my_custom_tm,
) = user_profile

my_all_prs = {
    "100m": my_100,
    "200m": my_200,
    "400m": my_400,
    "800m": my_800,
    "1200m": my_1200,
    "1600m": my_1600,
    "3 Mile": my_3mi,
    "5K": my_5k,
    "Half Marathon": my_half,
    "Marathon": my_marathon,
    "Custom": my_custom_tm,
}

try:
    saved_rivals = json.loads(rivals_list_raw) if rivals_list_raw else []
except Exception:
    saved_rivals = []
if my_rival and my_rival not in saved_rivals:
    saved_rivals.insert(0, my_rival)
saved_rivals = [r for r in saved_rivals if r and r != user]

if saved_rivals:
    if st.session_state.get("active_rival_select") not in saved_rivals:
        st.session_state["active_rival_select"] = saved_rivals[0]
    active_rival = st.session_state["active_rival_select"]
else:
    active_rival = ""

if active_rival:
    auto_sync_athlete_prs(conn, cur, active_rival, force=False, respect_manual_lock=True)

cur.execute("""
    SELECT id, run_date, miles, minutes, notes, COALESCE(shoe, ''),
           start_lat, start_lon, end_lat, end_lon, COALESCE(route_coords, ''),
           COALESCE(rpe, 5), COALESCE(soreness, 'Fresh'), COALESCE(elev_gain_ft, 0.0),
           COALESCE(surface, 'Road'), COALESCE(photo_b64, ''), COALESCE(is_public, 1),
           COALESCE(tagged_runners, '')
    FROM runs WHERE username = ? ORDER BY run_date DESC, id DESC
""", (user,))
my_runs = cur.fetchall()

today = get_local_today()
week_start = get_week_start(today)
last_week_start = week_start - timedelta(days=7)
last_week_end = week_start - timedelta(days=1)

# UPGRADE 1: Monday Morning Weekly Crown Champion Lookup
cur.execute("""
    SELECT username, COALESCE(SUM(miles), 0) as lw_mi
    FROM runs
    WHERE run_date >= ? AND run_date <= ?
    GROUP BY username
    HAVING lw_mi > 0
    ORDER BY lw_mi DESC
    LIMIT 1
""", (str(last_week_start), str(last_week_end)))
weekly_crown_row = cur.fetchone()
weekly_crown_holder = weekly_crown_row[0] if weekly_crown_row else ""
weekly_crown_miles = round(float(weekly_crown_row[1]), 1) if weekly_crown_row else 0.0

my_total_miles = round(sum(float(r[2]) for r in my_runs), 1)
my_week_miles = round(sum(float(r[2]) for r in my_runs if parse_run_date_safe(r[1]) >= week_start), 1)
my_week_elev = round(sum(float(r[13] or 0.0) for r in my_runs if parse_run_date_safe(r[1]) >= week_start), 0)
my_week_active_days = len({parse_run_date_safe(r[1]) for r in my_runs if parse_run_date_safe(r[1]) >= week_start})
my_week_best_pts = compute_best_weekly_effort_points([(r[1], r[2], r[3]) for r in my_runs], week_start)
my_week_eq_pts = compute_equalizer_weekly_score([(r[1], r[2], r[3]) for r in my_runs], week_start)
my_streak = calculate_streak([r[1] for r in my_runs])
my_goal_streak = compute_weekly_goal_streak(my_runs, float(my_weekly_goal or 25.0), today)
my_xp, my_rank_title, my_next_xp = compute_total_runner_xp(my_runs)
my_badges = compute_earned_badges(my_total_miles, my_streak, len(my_runs))
acute_7d, chronic_28d, acwr_ratio = compute_acwr(my_runs, today)

# UPGRADE 7: Shoe Rotation Mileage + Cost-Per-Mile ($/mi) + Retirement Alerts
cur.execute("SELECT id, shoe_name, initial_miles, COALESCE(price, 0.0) FROM shoes WHERE username = ?", (user,))
my_shoes = cur.fetchall()
shoe_stats_list = []
retired_shoe_alerts = []
for s_id, s_name, init_mi, s_price in my_shoes:
    logged_on_shoe = sum(float(r[2]) for r in my_runs if r[5] == s_name)
    tot_mi = round(float(init_mi or 0.0) + logged_on_shoe, 1)
    cost_per_mi = round(float(s_price) / tot_mi, 2) if (s_price and tot_mi > 0) else 0.0
    shoe_stats_list.append({
        "id": s_id,
        "name": s_name,
        "miles": tot_mi,
        "price": float(s_price or 0.0),
        "cost_per_mi": cost_per_mi,
    })
    if tot_mi >= 350.0:
        retired_shoe_alerts.append(f"**{s_name}** (`{tot_mi} mi` — consider retiring soon!)")

# Top User Bar + Reigning Weekly Crown Badge
crown_tag = " • `Reigning Weekly Crown`" if weekly_crown_holder == user else ""
u_left, u_mid, u_right = st.columns([3.2, 1.8, 1.0])
with u_left:
    st.markdown(
        f"**{user}**{crown_tag} • `{my_rank_title}` (`{my_xp:,} XP`) • "
        f"{f'Team: **{my_team}**' if my_team else 'Independent'}"
    )
with u_mid:
    if len(saved_rivals) > 1:
        active_rival = st.selectbox(
            "Active Rival",
            saved_rivals,
            key="active_rival_select",
            label_visibility="collapsed",
        )
    elif active_rival:
        st.markdown(f"Rival: **{active_rival}**")
with u_right:
    if st.button("Sign Out", use_container_width=True):
        st.session_state["user"] = None
        st.session_state["clear_remember_token"] = True
        st.rerun()

# Nudge Alerts
cur.execute(
    "SELECT id, sender, message, created_at FROM nudges WHERE receiver = ? ORDER BY id DESC LIMIT 2",
    (user,),
)
recent_nudges = cur.fetchall()
if recent_nudges:
    for n_id, n_sender, n_msg, n_dt in recent_nudges:
        n_c1, n_c2 = st.columns([5, 1])
        with n_c1:
            st.info(f"**{n_sender}** nudged you: {n_msg}")
        with n_c2:
            if st.button("Dismiss", key=f"dismiss_nudge_{n_id}", use_container_width=True):
                cur.execute("DELETE FROM nudges WHERE id = ?", (n_id,))
                try:
                    conn.commit()
                except Exception:
                    pass
                safe_sync(conn)
                st.rerun()

tab_dash, tab_rivals, tab_log, tab_team, tab_profile = st.tabs([
    "Dashboard",
    "Rivals",
    "Log Run",
    "Team",
    "Profile & Tools",
])

# =========================================================
# TAB 1: DASHBOARD
# =========================================================
with tab_dash:
    riv_week_miles = 0.0
    riv_week_elev = 0.0
    riv_week_days = 0
    riv_week_pts = 0.0
    riv_week_eq_pts = 0.0
    riv_total_miles = 0.0
    riv_runs_all = []
    riv_profile_row = None

    if active_rival:
        cur.execute("""
            SELECT team, pr_1600, pr_3200, pr_5k,
                   COALESCE(pr_100, ''), COALESCE(pr_400, ''),
                   COALESCE(pr_200, ''), COALESCE(pr_800, ''), COALESCE(pr_1200, ''),
                   COALESCE(pr_3mi, ''), COALESCE(pr_half, ''), COALESCE(pr_marathon, '')
            FROM users WHERE username = ?
        """, (active_rival,))
        riv_profile_row = cur.fetchone()
        cur.execute(
            "SELECT run_date, miles, minutes, COALESCE(elev_gain_ft, 0.0) FROM runs WHERE username = ? ORDER BY run_date DESC",
            (active_rival,),
        )
        riv_runs_all = cur.fetchall()
        riv_total_miles = round(sum(float(x[1]) for x in riv_runs_all), 1)
        riv_week_miles = round(sum(float(x[1]) for x in riv_runs_all if parse_run_date_safe(x[0]) >= week_start), 1)
        riv_week_elev = round(sum(float(x[3] or 0.0) for x in riv_runs_all if parse_run_date_safe(x[0]) >= week_start), 0)
        riv_week_days = len({parse_run_date_safe(x[0]) for x in riv_runs_all if parse_run_date_safe(x[0]) >= week_start})
        riv_week_pts = compute_best_weekly_effort_points([(x[0], x[1], x[2]) for x in riv_runs_all], week_start)
        riv_week_eq_pts = compute_equalizer_weekly_score([(x[0], x[1], x[2]) for x in riv_runs_all], week_start)

    # Top KPI Strip
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("This Week", f"{my_week_miles} mi", delta=f"Goal: {my_weekly_goal} mi")
    m2.metric("Season Total", f"{my_total_miles} mi", delta=f"{len(my_runs)} runs")
    m3.metric("Streaks", f"{my_streak}d • {my_goal_streak}w", delta="Daily • Goal Weeks")
    m4.metric("ACWR Load", f"{acwr_ratio}x", delta="Optimal" if 0.8 <= acwr_ratio <= 1.3 else "Caution")

    # Monday Weekly Crown Recap Banner
    if weekly_crown_holder:
        st.success(f"**Weekly Crown Champion:** **{weekly_crown_holder}** led all runners last week with **{weekly_crown_miles} miles**!")

    # Shoe Retirement Alert
    if retired_shoe_alerts:
        st.warning("Shoe Mileage Alert: " + " • ".join(retired_shoe_alerts))

    # AI Coach Debrief Banner
    coach_text = generate_ai_coach_debrief(
        my_runs[0] if my_runs else None,
        my_week_miles,
        float(my_weekly_goal or 25.0),
        acwr_ratio,
        active_rival,
        riv_week_miles,
    )
    st.info(f"**AI Coach Debrief:** {coach_text}")

    # Meet-Day Peak & Taper Countdown
    taper_plan = compute_race_countdown_plan(my_goal_race, my_goal_date, float(my_weekly_goal or 25.0), today)
    if taper_plan:
        with st.container(border=True):
            tc1, tc2 = st.columns([3, 1.3])
            with tc1:
                st.markdown(f"**Target Meet: {taper_plan['race_name']}** — `{taper_plan['days_out']} days out`")
                st.caption(f"**{taper_plan['phase']}** • {taper_plan['tip']}")
            with tc2:
                st.metric("Taper Target", f"{taper_plan['rec_miles']} mi/wk")

    # Weekly Goal & XP Level Progress
    g_col, xp_col = st.columns(2)
    with g_col:
        goal_pct = min(my_week_miles / max(float(my_weekly_goal or 25.0), 1.0), 1.0)
        st.progress(goal_pct, text=f"Weekly Goal: {my_week_miles} / {my_weekly_goal} mi ({int(goal_pct * 100)}%)")
    with xp_col:
        xp_pct = min(my_xp / max(float(my_next_xp), 1.0), 1.0)
        st.progress(xp_pct, text=f"Rank: {my_rank_title} ({my_xp:,} / {my_next_xp:,} XP)")

    if my_badges:
        st.caption("Badges: " + "  •  ".join(f"`{b}`" for b in my_badges))

    # Head-to-Head Rival Arena
    st.divider()
    if not active_rival:
        st.warning("No rival locked yet. Open the **Rivals** tab to match with someone near your PR.")
    else:
        st.subheader(f"Weekly Race: {user} vs. {active_rival}")
        # UPGRADE 5: Cross-Event "Equalizer Points" Contest Mode
        if my_contest_mode == "Active Days":
            my_score, riv_score, unit_lbl = my_week_active_days, riv_week_days, "days"
        elif my_contest_mode == "Best Effort Points":
            my_score, riv_score, unit_lbl = my_week_best_pts, riv_week_pts, "pts"
        elif my_contest_mode == "Equalizer Points":
            my_score, riv_score, unit_lbl = my_week_eq_pts, riv_week_eq_pts, "eq-pts"
        else:
            my_score, riv_score, unit_lbl = my_week_miles, riv_week_miles, "mi"

        margin = round(my_score - riv_score, 1)
        wins_8w, losses_8w, ties_8w, win_streak_w = compute_rivalry_series_record(my_runs, riv_runs_all, today)
        last_my_w, last_riv_w = compute_last_week_recap(my_runs, riv_runs_all, today)

        # UPGRADE 4: Rival Win-Streak & Upset Alert Banner
        if win_streak_w >= 3:
            st.success(f"**Dominant Streak:** You are on a **{win_streak_w}-week win streak** against {active_rival}!")
        elif wins_8w == 1 and losses_8w >= 3 and margin > 0:
            st.warning(f"**Upset Alert:** You are snapping {active_rival}'s multi-week streak this week!")

        c_me, c_mid, c_riv = st.columns([1.3, 1.0, 1.3])
        with c_me:
            st.metric(f"{user} ({my_contest_mode})", f"{my_score} {unit_lbl}", delta=f"{my_streak}d streak")
        with c_mid:
            if margin > 0:
                st.success(f"Leading by **+{margin} {unit_lbl}**")
            elif margin < 0:
                st.warning(f"Trailing by **{abs(margin)} {unit_lbl}**")
            else:
                st.info(f"Tied at **{my_score} {unit_lbl}**")
            st.caption(f"8-Wk Series: **{wins_8w}W–{losses_8w}L–{ties_8w}T** • Last Wk: `{last_my_w}` vs `{last_riv_w}` mi")
        with c_riv:
            st.metric(f"{active_rival}", f"{riv_score} {unit_lbl}", delta=f"{riv_total_miles} mi season")

        race_df = build_daily_race_df(my_runs, riv_runs_all, week_start, user, active_rival)
        st.line_chart(race_df, height=220)

        # Custom Head-to-Head Weekly Rival Challenges
        cur.execute("""
            SELECT id, creator, title, challenge_type, target_val
            FROM rival_challenges
            WHERE week_start = ?
              AND ((creator = ? AND rival = ?) OR (creator = ? AND rival = ?))
            ORDER BY id DESC LIMIT 1
        """, (str(week_start), user, active_rival, active_rival, user))
        active_chal = cur.fetchone()

        if active_chal:
            ch_id, ch_creator, ch_title, ch_type, ch_target = active_chal
            if ch_type == "Elevation Climb (ft)":
                u_val, r_val, ch_unit = my_week_elev, riv_week_elev, "ft"
            elif ch_type == "Active Days":
                u_val, r_val, ch_unit = float(my_week_active_days), float(riv_week_days), "days"
            else:
                u_val, r_val, ch_unit = my_week_miles, riv_week_miles, "mi"

            with st.container(border=True):
                cc_head, cc_del = st.columns([4.2, 1])
                with cc_head:
                    st.markdown(f"**Weekly Side-Bet: {ch_title}** (by {ch_creator})")
                with cc_del:
                    if st.button("Clear Bet", key=f"del_chal_{ch_id}", use_container_width=True):
                        cur.execute("DELETE FROM rival_challenges WHERE id = ?", (ch_id,))
                        try:
                            conn.commit()
                        except Exception:
                            pass
                        safe_sync(conn)
                        st.rerun()

                b1, b2 = st.columns(2)
                with b1:
                    st.progress(min(u_val / max(float(ch_target), 1.0), 1.0), text=f"{user}: {u_val:g} / {ch_target:g} {ch_unit}")
                with b2:
                    st.progress(min(r_val / max(float(ch_target), 1.0), 1.0), text=f"{active_rival}: {r_val:g} / {ch_target:g} {ch_unit}")
        else:
            with st.expander(f"Create a Weekly Head-to-Head Challenge with {active_rival}", expanded=False):
                with st.form("new_rival_chal_form"):
                    rc1, rc2, rc3 = st.columns([2, 1.4, 1])
                    ch_t_in = rc1.text_input("Challenge Name", value="First to 30 Miles")
                    ch_type_in = rc2.selectbox("Metric", ["Weekly Mileage (mi)", "Elevation Climb (ft)", "Active Days"])
                    ch_goal_in = rc3.number_input("Target", min_value=1.0, max_value=50000.0, value=30.0, step=1.0)
                    if st.form_submit_button("Start Weekly Challenge", type="primary", use_container_width=True):
                        cur.execute("""
                            INSERT INTO rival_challenges (creator, rival, title, challenge_type, target_val, week_start, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                        """, (
                            user,
                            active_rival,
                            ch_t_in.strip() or "Weekly Showdown",
                            ch_type_in,
                            float(ch_goal_in),
                            str(week_start),
                            get_local_now().strftime("%Y-%m-%d %H:%M"),
                        ))
                        try:
                            conn.commit()
                        except Exception:
                            pass
                        safe_sync(conn)
                        st.rerun()

        # Quick Nudge Bar
        nudge_c1, nudge_c2 = st.columns([3.5, 1])
        with nudge_c1:
            nudge_msg = st.text_input(
                "Send Nudge",
                value=f"Let's see those miles this week! I'm at {my_week_miles} mi.",
                key="dash_nudge_input",
                label_visibility="collapsed",
            )
        with nudge_c2:
            if st.button("Nudge Rival", use_container_width=True):
                cur.execute(
                    "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                    (user, active_rival, nudge_msg.strip(), get_local_now().strftime("%Y-%m-%d %H:%M")),
                )
                try:
                    conn.commit()
                except Exception:
                    pass
                safe_sync(conn)
                st.success(f"Nudge sent to {active_rival}!")

        # Virtual Track Race Simulator + PR Table
        if riv_profile_row:
            riv_prs_map = {
                "100m": riv_profile_row[4],
                "200m": riv_profile_row[6],
                "400m": riv_profile_row[5],
                "800m": riv_profile_row[7],
                "1200m": riv_profile_row[8],
                "1600m": riv_profile_row[1],
                "3 Mile": riv_profile_row[9],
                "5K": riv_profile_row[3],
                "Half Marathon": riv_profile_row[10],
                "Marathon": riv_profile_row[11],
            }
            shared_events = [
                ev for ev in ["100m", "200m", "400m", "800m", "1200m", "1600m", "3 Mile", "5K"]
                if parse_time_to_seconds(my_all_prs.get(ev, "")) and parse_time_to_seconds(riv_prs_map.get(ev, ""))
            ]
            if shared_events:
                with st.expander("Virtual Track Race Simulator (Head-to-Head PR Replay)", expanded=False):
                    sim_ev = st.selectbox("Select Race Distance", shared_events, key="sim_ev_sel")
                    u_m_str = my_all_prs[sim_ev]
                    r_m_str = riv_prs_map[sim_ev]
                    render_virtual_track_race_simulator(
                        user_name=user,
                        rival_name=active_rival,
                        event_name=sim_ev,
                        user_sec=parse_time_to_seconds(u_m_str),
                        rival_sec=parse_time_to_seconds(r_m_str),
                        user_mark_str=u_m_str,
                        rival_mark_str=r_m_str,
                    )

            with st.expander("Head-to-Head PR Comparison (100m – Marathon)", expanded=False):
                pr_comp_rows = []
                for ev_k in ["100m", "200m", "400m", "800m", "1200m", "1600m", "3 Mile", "5K", "Half Marathon", "Marathon"]:
                    m_mark = my_all_prs.get(ev_k, "")
                    r_mark = riv_prs_map.get(ev_k, "")
                    if m_mark or r_mark:
                        m_s = parse_time_to_seconds(m_mark)
                        r_s = parse_time_to_seconds(r_mark)
                        edge = "—"
                        if m_s and r_s:
                            diff_s = round(r_s - m_s, 2)
                            edge = f"You +{abs(diff_s)}s" if diff_s > 0 else (f"{active_rival} +{abs(diff_s)}s" if diff_s < 0 else "Even")
                        pr_comp_rows.append({"Event": ev_k, user: m_mark or "—", active_rival: r_mark or "—", "Edge": edge})
                if pr_comp_rows:
                    st.dataframe(pd.DataFrame(pr_comp_rows), use_container_width=True, hide_index=True)

    # Social Feed with Tagged Teammates, Kudos, Reaction Chips & Hype MVP
    st.divider()
    feed_hdr, hype_hdr = st.columns([3, 1.3])
    with feed_hdr:
        st.subheader("Activity Feed")
    with hype_hdr:
        # UPGRADE 9: Hype MVP Leaderboard
        cur.execute("""
            SELECT giver, COUNT(*) as cnt FROM (
                SELECT giver FROM kudos
                UNION ALL
                SELECT giver FROM run_reactions
            ) GROUP BY giver ORDER BY cnt DESC LIMIT 1
        """)
        hype_row = cur.fetchone()
        if hype_row:
            st.caption(f"Hype MVP: **{hype_row[0]}** (`{hype_row[1]}` reactions)")

    cur.execute("""
        SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes,
               COALESCE(r.surface, 'Road'), COALESCE(r.rpe, 5), COALESCE(r.elev_gain_ft, 0.0),
               COALESCE(r.photo_b64, ''), COALESCE(r.route_coords, ''), COALESCE(r.tagged_runners, '')
        FROM runs r
        JOIN users u ON r.username = u.username
        WHERE COALESCE(r.is_public, 1) = 1 OR r.username = ? OR COALESCE(r.tagged_runners, '') LIKE ?
        ORDER BY r.run_date DESC, r.id DESC
        LIMIT 12
    """, (user, f"%{user}%"))
    feed_rows = cur.fetchall()

    if not feed_rows:
        st.caption("No runs logged yet. Head to **Log Run** to post your first workout!")
    else:
        for f_id, f_user, f_team, f_dt, f_mi, f_min, f_notes, f_surf, f_rpe, f_elev, f_photo, f_coords, f_tags in feed_rows:
            f_pace = format_seconds_to_pace((float(f_min) * 60.0) / max(float(f_mi), 0.01))
            f_xp = int(round((float(f_mi) * 100.0 * SURFACE_XP_MULTIPLIERS.get(f_surf, 1.0)) + (float(f_elev) / 25.0)))
            crown_icon = " [Weekly Crown]" if f_user == weekly_crown_holder else ""
            with st.container(border=True):
                h1, h2 = st.columns([4, 1.4])
                with h1:
                    st.markdown(f"**{f_user}**{crown_icon} {f'({f_team})' if f_team else ''} • `{f_dt}`")
                with h2:
                    st.caption(f"`+{f_xp} XP` • `{f_surf}`")

                st.write(
                    f"**{f_mi} mi** in **{f_min} min** (`{f_pace}/mi`) • RPE `{f_rpe}/10`"
                    + (f" • Climb `{int(f_elev)} ft`" if f_elev > 0 else "")
                )
                # UPGRADE 8: Display Group Run Tagged Teammates
                if f_tags:
                    st.caption(f"Ran with: **{f_tags}**")
                if f_notes:
                    st.write(f_notes)
                if f_photo:
                    st.image(base64.b64decode(f_photo), use_container_width=True)
                if f_coords:
                    try:
                        pts_list = json.loads(f_coords)
                        if isinstance(pts_list, list) and len(pts_list) >= 2:
                            st.map(pd.DataFrame(pts_list, columns=["lat", "lon"]), zoom=12)
                    except Exception:
                        pass

                cur.execute("SELECT COUNT(*) FROM kudos WHERE run_id = ?", (f_id,))
                kudos_cnt = int(cur.fetchone()[0] or 0)
                cur.execute("SELECT reaction, COUNT(*) FROM run_reactions WHERE run_id = ? GROUP BY reaction", (f_id,))
                rx_counts = dict(cur.fetchall())

                rx_cols = st.columns([1.1, 1, 1, 1, 1.4])
                with rx_cols[0]:
                    if st.button(f"Kudos ({kudos_cnt})", key=f"kudos_btn_{f_id}", use_container_width=True):
                        try:
                            cur.execute("INSERT INTO kudos (run_id, giver) VALUES (?, ?)", (f_id, user))
                            conn.commit()
                            safe_sync(conn)
                            st.rerun()
                        except Exception:
                            pass
                for r_idx, r_lbl in enumerate(REACTION_OPTIONS):
                    with rx_cols[r_idx + 1]:
                        cnt = rx_counts.get(r_lbl, 0)
                        btn_txt = f"{r_lbl} ({cnt})" if cnt > 0 else r_lbl
                        if st.button(btn_txt, key=f"rx_{f_id}_{r_lbl}", use_container_width=True):
                            try:
                                cur.execute(
                                    "INSERT INTO run_reactions (run_id, giver, reaction) VALUES (?, ?, ?)",
                                    (f_id, user, r_lbl),
                                )
                                conn.commit()
                                safe_sync(conn)
                                st.rerun()
                            except Exception:
                                pass

                cur.execute("SELECT author, body FROM comments WHERE run_id = ? ORDER BY id ASC", (f_id,))
                for c_auth, c_body in cur.fetchall():
                    st.caption(f"**{c_auth}:** {c_body}")

                cc1, cc2 = st.columns([4, 1])
                with cc1:
                    new_c = st.text_input("Add comment", key=f"c_in_{f_id}", label_visibility="collapsed", placeholder="Drop a comment...")
                with cc2:
                    if st.button("Post", key=f"c_btn_{f_id}", use_container_width=True) and new_c.strip():
                        cur.execute(
                            "INSERT INTO comments (run_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                            (f_id, user, new_c.strip(), get_local_now().strftime("%Y-%m-%d %H:%M")),
                        )
                        try:
                            conn.commit()
                        except Exception:
                            pass
                        safe_sync(conn)
                        st.rerun()


# =========================================================
# TAB 2: RIVALS
# =========================================================
with tab_rivals:
    st.subheader("Find & Manage Rivals")
    r_mode = st.radio("Search Mode", ["Match by PR", "Search Name / School", "Active Rivals & Sync"], horizontal=True)

    if r_mode == "Match by PR":
        rc0, rc1, rc2, rc3 = st.columns([1.2, 0.9, 1.1, 1.1])
        with rc0:
            r_city = st.text_input("City (optional)", value="Ramona", key="in_r_city")
        with rc1:
            r_gen = st.selectbox("Division", ["M", "F"], key="in_r_gen")
        with rc2:
            r_ev = st.selectbox("Event", STANDARD_EVENTS, index=5, key="in_r_ev")
        with rc3:
            def_pr = my_all_prs.get(r_ev) or DEFAULT_EVENT_MARKS.get(r_ev, "4:55")
            r_pr = st.text_input("Target PR", value=def_pr, key="in_r_pr")

        r_custom_lbl = st.text_input("Custom Event Name", placeholder="e.g., 3200m") if r_ev == "Custom" else ""

        if st.button("Search Section Rivals", type="primary"):
            with st.spinner("Searching Athletic.net & section roster..."):
                found_list = search_athletic_net_section_rivals(
                    user_city=r_city,
                    event_short=r_ev,
                    user_pr_str=r_pr,
                    gender=r_gen,
                    custom_event_label=r_custom_lbl,
                )
            if found_list:
                for item in found_list:
                    persist_real_athletic_net_rival(conn, cur, item, hash_password, safe_sync)
                st.session_state["in_r_candidates"] = found_list
            else:
                st.warning("No close match found. Try widening your PR or searching by name/school.")

        if st.session_state.get("in_r_candidates"):
            for idx, cand in enumerate(st.session_state["in_r_candidates"]):
                with st.container(border=True):
                    c_a, c_b = st.columns([3.5, 1.2])
                    with c_a:
                        st.markdown(f"**{cand['username']}** — {cand['school']}")
                        st.caption(f"{cand['event']}: `{cand['time']}` • Gap: `{cand['diff']:.2f}s`")
                    with c_b:
                        if st.button("Add Rival", key=f"add_cand_{idx}", type="primary", use_container_width=True):
                            if cand["username"] not in saved_rivals and cand["username"] != user:
                                saved_rivals.insert(0, cand["username"])
                            cur.execute(
                                "UPDATE users SET rival = ?, rivals_list = ? WHERE username = ?",
                                (cand["username"], json.dumps(saved_rivals), user),
                            )
                            try:
                                conn.commit()
                            except Exception:
                                pass
                            safe_sync(conn)
                            st.session_state["active_rival_select"] = cand["username"]
                            st.success(f"Locked in {cand['username']}!")
                            st.rerun()

    elif r_mode == "Search Name / School":
        sc1, sc2, sc3 = st.columns([2.2, 0.9, 1.1])
        with sc1:
            q_name = st.text_input("Athlete Name or High School", placeholder="Ramona, Poway, Evan Morales...")
        with sc2:
            q_gen = st.selectbox("Division", ["M", "F"], key="in_q_gen")
        with sc3:
            st.write("")
            st.write("")
            if st.button("Search", type="primary", use_container_width=True, key="in_q_btn"):
                cur.execute(
                    "SELECT username, team, pr_1600, pr_5k FROM users WHERE username != ? AND (username LIKE ? OR team LIKE ?) LIMIT 10",
                    (user, f"%{q_name.strip()}%", f"%{q_name.strip()}%"),
                )
                db_hits = [
                    {
                        "username": r[0],
                        "school": r[1] or "Running Rivals",
                        "event": "1600m / 5K",
                        "time": r[2] or r[3] or "Active",
                        "diff": 0.0,
                    }
                    for r in cur.fetchall()
                ]
                anet_res = search_athletic_net_by_name_or_school(q_name, gender=q_gen)
                for it in anet_res:
                    persist_real_athletic_net_rival(conn, cur, it, hash_password, safe_sync)
                st.session_state["in_name_hits"] = db_hits + anet_res

        if st.session_state.get("in_name_hits"):
            for idx, hit in enumerate(st.session_state["in_name_hits"]):
                with st.container(border=True):
                    ha, hb = st.columns([3.5, 1.2])
                    with ha:
                        st.markdown(f"**{hit['username']}** ({hit['school']})")
                        st.caption(f"{hit['event']}: `{hit['time']}`")
                    with hb:
                        if st.button("Lock Rival", key=f"lock_hit_{idx}", type="primary", use_container_width=True):
                            if hit["username"] not in saved_rivals and hit["username"] != user:
                                saved_rivals.insert(0, hit["username"])
                            cur.execute(
                                "UPDATE users SET rival = ?, rivals_list = ? WHERE username = ?",
                                (hit["username"], json.dumps(saved_rivals), user),
                            )
                            try:
                                conn.commit()
                            except Exception:
                                pass
                            safe_sync(conn)
                            st.session_state["active_rival_select"] = hit["username"]
                            st.rerun()

    else:
        if not saved_rivals:
            st.info("You haven't added any rivals yet.")
        else:
            for r_name in saved_rivals:
                cur.execute("SELECT team, pr_1600, pr_5k, COALESCE(pr_locked, 0), COALESCE(last_pr_sync, '') FROM users WHERE username = ?", (r_name,))
                r_info = cur.fetchone()
                with st.container(border=True):
                    ra, rb, rc = st.columns([3, 1.3, 1])
                    with ra:
                        st.markdown(f"**{r_name}** {f'({r_info[0]})' if r_info and r_info[0] else ''}")
                        if r_info:
                            st.caption(f"1600m: `{r_info[1] or '—'}` • 5K: `{r_info[2] or '—'}` • Last Sync: `{r_info[4] or 'Never'}`")
                    with rb:
                        if st.button("Sync Rival PRs Now", key=f"sync_riv_{r_name}", use_container_width=True):
                            auto_sync_athlete_prs(conn, cur, r_name, force=True, respect_manual_lock=False)
                            safe_sync(conn)
                            st.success(f"Refreshed {r_name}!")
                            st.rerun()
                    with rc:
                        if st.button("Remove", key=f"rem_riv_{r_name}", use_container_width=True):
                            new_list = [x for x in saved_rivals if x != r_name]
                            new_primary = new_list[0] if new_list else ""
                            cur.execute(
                                "UPDATE users SET rival = ?, rivals_list = ? WHERE username = ?",
                                (new_primary, json.dumps(new_list), user),
                            )
                            try:
                                conn.commit()
                            except Exception:
                                pass
                            safe_sync(conn)
                            st.rerun()

            if active_rival:
                with st.expander(f"Edit {active_rival}'s PRs Manually (Locks Auto-Overwrite)", expanded=False):
                    cur.execute("SELECT pr_1600, pr_5k, pr_800, pr_3mi FROM users WHERE username = ?", (active_rival,))
                    e_row = cur.fetchone() or ("", "", "", "")
                    with st.form("edit_rival_prs_form"):
                        ec1, ec2, ec3, ec4 = st.columns(4)
                        nv_800 = ec1.text_input("800m", value=e_row[2] or "")
                        nv_1600 = ec2.text_input("1600m", value=e_row[0] or "")
                        nv_3mi = ec3.text_input("3 Mile", value=e_row[3] or "")
                        nv_5k = ec4.text_input("5K", value=e_row[1] or "")
                        if st.form_submit_button("Save & Lock Rival PRs", type="primary"):
                            cur.execute(
                                "UPDATE users SET pr_800 = ?, pr_1600 = ?, pr_3mi = ?, pr_5k = ?, pr_locked = 1 WHERE username = ?",
                                (nv_800.strip(), nv_1600.strip(), nv_3mi.strip(), nv_5k.strip(), active_rival),
                            )
                            try:
                                conn.commit()
                            except Exception:
                                pass
                            safe_sync(conn)
                            st.success(f"Saved & locked PRs for {active_rival}.")
                            st.rerun()


# =========================================================
# TAB 3: LOG RUN (PRESETS, GPX, STRAVA DEDUP, ROUTE, EDIT/DELETE)
# =========================================================
with tab_log:
    st.subheader("Log & Manage Workouts")
    log_mode = st.tabs(["Manual / Preset", "Upload Watch .GPX", "Import Strava Data", "Draw Route Map", "Edit / Delete My Runs"])

    with log_mode[0]:
        preset_choice = st.radio("Workout Template", list(WORKOUT_PRESETS.keys()), horizontal=True, key="preset_sel")
        p_def = WORKOUT_PRESETS[preset_choice]

        with st.form("manual_run_form"):
            lc1, lc2, lc3 = st.columns(3)
            with lc1:
                run_dt_in = st.date_input("Date", value=today)
            with lc2:
                miles_in = st.number_input("Miles", min_value=0.1, max_value=100.0, value=float(p_def["miles"]), step=0.1)
            with lc3:
                mins_in = st.number_input("Minutes", min_value=0.5, max_value=1440.0, value=float(p_def["minutes"]), step=0.5)

            lc4, lc5, lc6 = st.columns(3)
            with lc4:
                surf_opts = list(SURFACE_XP_MULTIPLIERS.keys())
                surf_idx = surf_opts.index(p_def["surface"]) if p_def["surface"] in surf_opts else 0
                surface_in = st.selectbox("Surface (+XP Multiplier)", surf_opts, index=surf_idx)
            with lc5:
                rpe_in = st.slider("Effort RPE (1–10)", 1, 10, int(p_def["rpe"]))
            with lc6:
                elev_in = st.number_input("Elevation Gain (ft)", min_value=0.0, max_value=20000.0, value=0.0, step=25.0)

            sc_col, tag_col, vis_col = st.columns([1.4, 1.5, 1])
            with sc_col:
                shoe_opts = ["None"] + [s["name"] for s in shoe_stats_list]
                picked_shoe = st.selectbox("Running Shoe", shoe_opts)
            with tag_col:
                # UPGRADE 8: Group Run Teammate Tagging
                tagged_in = st.text_input("Tag Teammates (optional)", placeholder="e.g., @Evan, @Maya")
            with vis_col:
                st.write("")
                st.write("")
                is_pub_in = st.checkbox("Public Feed", value=True)

            route_json_in = st.text_input("Map Route JSON (optional — paste from Draw Route Map)", placeholder='{"miles": 4.2, "coords": [...]}')
            notes_in = st.text_area("Workout Notes", value=p_def["notes"], height=75)
            photo_up = st.file_uploader("Attach Run Photo (auto-compressed)", type=["png", "jpg", "jpeg"])

            if st.form_submit_button("Save Workout", type="primary", use_container_width=True):
                photo_b64_str = compress_uploaded_photo_to_b64(photo_up)
                coords_str = ""
                s_lat = s_lon = e_lat = e_lon = None
                if route_json_in.strip():
                    try:
                        parsed_rt = json.loads(route_json_in.strip())
                        c_arr = parsed_rt.get("coords", [])
                        if len(c_arr) >= 2:
                            coords_str = json.dumps(c_arr)
                            s_lat, s_lon = c_arr[0][0], c_arr[0][1]
                            e_lat, e_lon = c_arr[-1][0], c_arr[-1][1]
                    except Exception:
                        pass

                shoe_val = "" if picked_shoe == "None" else picked_shoe
                cur.execute("""
                    INSERT INTO runs (
                        username, run_date, miles, minutes, notes, shoe,
                        start_lat, start_lon, end_lat, end_lon, route_coords,
                        rpe, elev_gain_ft, surface, photo_b64, is_public, tagged_runners
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    user,
                    str(run_dt_in),
                    float(miles_in),
                    float(mins_in),
                    notes_in.strip(),
                    shoe_val,
                    s_lat,
                    s_lon,
                    e_lat,
                    e_lon,
                    coords_str,
                    int(rpe_in),
                    float(elev_in),
                    surface_in,
                    photo_b64_str,
                    1 if is_pub_in else 0,
                    tagged_in.strip(),
                ))
                try:
                    conn.commit()
                except Exception:
                    pass
                pr_banner = check_and_record_automatic_pr(conn, cur, user, float(miles_in), float(mins_in), str(run_dt_in), my_all_prs)
                safe_sync(conn)
                earned_xp = int(round((float(miles_in) * 100.0 * SURFACE_XP_MULTIPLIERS.get(surface_in, 1.0)) + (float(elev_in) / 25.0)))
                st.success(f"Logged {miles_in} mi (+{earned_xp} XP)!")
                if pr_banner:
                    st.balloons()
                    st.success(pr_banner)
                st.rerun()

    with log_mode[1]:
        gpx_up = st.file_uploader("Upload Garmin / Coros / Apple Watch .GPX", type=["gpx"])
        if gpx_up is not None:
            parsed_gpx = parse_gpx_file(gpx_up)
            if not parsed_gpx:
                st.error("Could not parse trackpoints from that GPX file.")
            else:
                st.success(
                    f"**{parsed_gpx['title']}** • `{parsed_gpx['miles']} mi` in `{parsed_gpx['minutes']} min` • "
                    f"Climb `{int(parsed_gpx['elev_gain_ft'])} ft` • GAP `{parsed_gpx['gap_pace']}/mi`"
                )
                if not parsed_gpx["map_df"].empty:
                    st.map(parsed_gpx["map_df"], zoom=13)
                if not parsed_gpx["splits_df"].empty:
                    st.dataframe(parsed_gpx["splits_df"], use_container_width=True, hide_index=True)

                if st.button("Save GPX Run to Log", type="primary", use_container_width=True):
                    cur.execute("""
                        INSERT INTO runs (
                            username, run_date, miles, minutes, notes,
                            start_lat, start_lon, end_lat, end_lon, route_coords,
                            rpe, elev_gain_ft, surface, is_public
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 6, ?, 'Road', 1)
                    """, (
                        user,
                        str(parsed_gpx["date"]),
                        float(parsed_gpx["miles"]),
                        float(parsed_gpx["minutes"] or 25.0),
                        f"{parsed_gpx['title']} (GAP {parsed_gpx['gap_pace']}/mi)",
                        parsed_gpx["start_lat"],
                        parsed_gpx["start_lon"],
                        parsed_gpx["end_lat"],
                        parsed_gpx["end_lon"],
                        json.dumps(parsed_gpx["route_coords"]),
                        float(parsed_gpx["elev_gain_ft"]),
                    ))
                    try:
                        conn.commit()
                    except Exception:
                        pass
                    safe_sync(conn)
                    st.success("GPX workout saved!")
                    st.rerun()

    with log_mode[2]:
        st.caption("Upload your Strava `export_xxxx.zip` or `activities.csv` (duplicate runs are automatically skipped).")
        strava_up = st.file_uploader("Select Strava .ZIP or .CSV", type=["zip", "csv"])
        if strava_up is not None:
            imported_list = parse_strava_bulk_export(strava_up)
            # UPGRADE 15: Strava Duplicate-Run Guard
            existing_keys = {(str(r[1])[:10], round(float(r[2]), 2)) for r in my_runs}
            fresh_runs = [
                it for it in imported_list
                if (str(it["run_date"])[:10], round(float(it["miles"]), 2)) not in existing_keys
            ]
            skipped_cnt = len(imported_list) - len(fresh_runs)
            st.info(f"Found **{len(fresh_runs)}** new runs (`{skipped_cnt}` duplicates skipped).")
            if fresh_runs and st.button(f"Import {len(fresh_runs)} New Runs", type="primary"):
                for item in fresh_runs:
                    cur.execute("""
                        INSERT INTO runs (
                            username, run_date, miles, minutes, notes, shoe,
                            start_lat, start_lon, end_lat, end_lon, route_coords,
                            rpe, elev_gain_ft, surface, is_public
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 5, ?, 'Road', 1)
                    """, (
                        user,
                        item["run_date"],
                        item["miles"],
                        item["minutes"],
                        item["notes"],
                        item["shoe"],
                        item["start_lat"],
                        item["start_lon"],
                        item["end_lat"],
                        item["end_lon"],
                        item["route_coords"],
                        item["elev_gain_ft"],
                    ))
                try:
                    conn.commit()
                except Exception:
                    pass
                safe_sync(conn)
                st.success(f"Imported {len(fresh_runs)} new runs!")
                st.rerun()

    with log_mode[3]:
        st.caption("Click points along your running path, click **Copy Route**, then paste into **Manual / Preset → Map Route JSON**.")
        render_interactive_route_mapper()

    # UPGRADE 13: Personal Run Log Edit & Delete Drawer
    with log_mode[4]:
        if not my_runs:
            st.caption("No runs logged yet.")
        else:
            run_choices = {
                f"#{r[0]} • {r[1]} — {r[2]} mi in {r[3]} min ({r[14]})": r
                for r in my_runs[:30]
            }
            picked_run_lbl = st.selectbox("Select Run to Edit or Delete", list(run_choices.keys()))
            sel_r = run_choices[picked_run_lbl]
            with st.form("edit_existing_run_form"):
                ed1, ed2, ed3 = st.columns(3)
                ed_dt = ed1.text_input("Date (YYYY-MM-DD)", value=str(sel_r[1]))
                ed_mi = ed2.number_input("Miles", min_value=0.1, max_value=100.0, value=float(sel_r[2]), step=0.1)
                ed_min = ed3.number_input("Minutes", min_value=0.5, max_value=1440.0, value=float(sel_r[3]), step=0.5)
                ed_notes = st.text_input("Notes", value=sel_r[4] or "")
                b_save, b_del = st.columns(2)
                if b_save.form_submit_button("Update Run", type="primary", use_container_width=True):
                    cur.execute(
                        "UPDATE runs SET run_date = ?, miles = ?, minutes = ?, notes = ? WHERE id = ? AND username = ?",
                        (ed_dt.strip(), float(ed_mi), float(ed_min), ed_notes.strip(), sel_r[0], user),
                    )
                    try:
                        conn.commit()
                    except Exception:
                        pass
                    safe_sync(conn)
                    st.success("Run updated!")
                    st.rerun()
                if b_del.form_submit_button("Delete Run", use_container_width=True):
                    cur.execute("DELETE FROM runs WHERE id = ? AND username = ?", (sel_r[0], user))
                    try:
                        conn.commit()
                    except Exception:
                        pass
                    safe_sync(conn)
                    st.warning("Run deleted.")
                    st.rerun()


# =========================================================
# TAB 4: TEAM HUB (CREW GOAL, WOD, MEET POLLS & CHAT)
# =========================================================
with tab_team:
    if not my_team:
        st.info("You haven't joined a team yet. Add your school or club name in **Profile & Tools** to unlock Team Crew Goals, WOD, Polls, and Chat.")
    else:
        st.subheader(f"{my_team} Team Hub")
        st.caption(f"Invite teammates directly: `{SITE_URL}/?crew={my_team.replace(' ', '%20')}`")

        # UPGRADE 6: Team Crew Mileage Goal Progress Bar
        cur.execute("""
            SELECT COALESCE(SUM(r.miles), 0)
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE u.team = ?
        """, (my_team,))
        crew_season_miles = round(float(cur.fetchone()[0] or 0.0), 1)
        cur.execute("SELECT goal_title, target_miles FROM crew_goals WHERE team = ?", (my_team,))
        cg_row = cur.fetchone()
        cg_title = cg_row[0] if cg_row else f"{my_team} Season Goal"
        cg_target = float(cg_row[1]) if cg_row else 1000.0
        st.progress(
            min(crew_season_miles / max(cg_target, 1.0), 1.0),
            text=f"{cg_title}: {crew_season_miles:,.1f} / {cg_target:,.0f} mi ({int(min(crew_season_miles / max(cg_target, 1.0), 1.0) * 100)}%)",
        )
        with st.expander("Set Team Crew Mileage Goal", expanded=False):
            with st.form("crew_goal_form"):
                cg1, cg2 = st.columns([2.2, 1])
                new_cg_title = cg1.text_input("Crew Goal Title", value=cg_title)
                new_cg_target = cg2.number_input("Target Miles", min_value=50.0, max_value=50000.0, value=cg_target, step=50.0)
                if st.form_submit_button("Save Crew Goal", type="primary"):
                    cur.execute("""
                        INSERT INTO crew_goals (team, goal_title, target_miles) VALUES (?, ?, ?)
                        ON CONFLICT(team) DO UPDATE SET goal_title=excluded.goal_title, target_miles=excluded.target_miles
                    """, (my_team, new_cg_title.strip(), float(new_cg_target)))
                    try:
                        conn.commit()
                    except Exception:
                        pass
                    safe_sync(conn)
                    st.rerun()

        # Team Workout of the Day (WOD) + 1-Tap Logging
        cur.execute("""
            SELECT title, miles, minutes, surface, rpe, notes, posted_by, updated_at
            FROM team_wod WHERE team = ?
        """, (my_team,))
        wod_row = cur.fetchone()

        if wod_row:
            w_title, w_mi, w_min, w_surf, w_rpe, w_notes, w_by, w_dt = wod_row
            w_pace = format_seconds_to_pace((float(w_min) * 60.0) / max(float(w_mi), 0.01))
            with st.container(border=True):
                wc1, wc2 = st.columns([3.2, 1.3])
                with wc1:
                    st.markdown(f"**Workout of the Day: {w_title}** (Posted by {w_by} • `{w_dt}`)")
                    st.write(f"**{w_mi} mi** in **{w_min} min** (`{w_pace}/mi`) • `{w_surf}` • RPE `{w_rpe}/10`")
                    if w_notes:
                        st.caption(w_notes)
                with wc2:
                    st.write("")
                    if st.button("1-Tap Log This WOD", type="primary", use_container_width=True):
                        cur.execute("""
                            INSERT INTO runs (
                                username, run_date, miles, minutes, notes, rpe, surface, is_public
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                        """, (
                            user,
                            str(today),
                            float(w_mi),
                            float(w_min),
                            f"[Team WOD] {w_title}: {w_notes}".strip(": "),
                            int(w_rpe),
                            w_surf,
                        ))
                        try:
                            conn.commit()
                        except Exception:
                            pass
                        safe_sync(conn)
                        st.success(f"Logged {w_mi} mi Team WOD!")
                        st.rerun()

        with st.expander("Post / Update Team Workout of the Day", expanded=False):
            with st.form("team_wod_form"):
                wt1, wt2, wt3 = st.columns([2, 1, 1])
                wod_t = wt1.text_input("Workout Title", value=wod_row[0] if wod_row else "Tuesday Track Threshold")
                wod_m = wt2.number_input("Miles", min_value=0.5, max_value=30.0, value=float(wod_row[1]) if wod_row else 5.5, step=0.5)
                wod_min = wt3.number_input("Minutes", min_value=2.0, max_value=300.0, value=float(wod_row[2]) if wod_row else 38.0, step=1.0)
                wt4, wt5 = st.columns(2)
                wod_s = wt4.selectbox("Surface", list(SURFACE_XP_MULTIPLIERS.keys()), index=2)
                wod_r = wt5.slider("Target RPE", 1, 10, int(wod_row[4]) if wod_row else 7)
                wod_n = st.text_input("Details", value=wod_row[5] if wod_row else "2 mi warm-up + 4×1000m @ 5K pace + 1 mi cool-down")
                if st.form_submit_button("Publish Team WOD", type="primary"):
                    cur.execute("""
                        INSERT INTO team_wod (team, title, miles, minutes, surface, rpe, notes, posted_by, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(team) DO UPDATE SET
                            title=excluded.title, miles=excluded.miles, minutes=excluded.minutes,
                            surface=excluded.surface, rpe=excluded.rpe, notes=excluded.notes,
                            posted_by=excluded.posted_by, updated_at=excluded.updated_at
                    """, (
                        my_team,
                        wod_t.strip(),
                        float(wod_m),
                        float(wod_min),
                        wod_s,
                        int(wod_r),
                        wod_n.strip(),
                        user,
                        get_local_now().strftime("%Y-%m-%d %H:%M"),
                    ))
                    try:
                        conn.commit()
                    except Exception:
                        pass
                    safe_sync(conn)
                    st.rerun()

        # UPGRADE 10: Team Meet-Day & Carpool Polls
        cur.execute("SELECT id, question, opt_a, opt_b, created_by FROM team_polls WHERE team = ? ORDER BY id DESC LIMIT 1", (my_team,))
        poll_row = cur.fetchone()
        if poll_row:
            p_id, p_q, p_a, p_b, p_by = poll_row
            cur.execute("SELECT choice, COUNT(*) FROM team_poll_votes WHERE poll_id = ? GROUP BY choice", (p_id,))
            v_map = dict(cur.fetchall())
            va_cnt, vb_cnt = int(v_map.get("A", 0)), int(v_map.get("B", 0))
            with st.container(border=True):
                st.markdown(f"**Team Poll:** {p_q} *(by {p_by})*")
                pc1, pc2 = st.columns(2)
                if pc1.button(f"{p_a} ({va_cnt} votes)", key=f"vote_a_{p_id}", use_container_width=True):
                    cur.execute("""
                        INSERT INTO team_poll_votes (poll_id, voter, choice) VALUES (?, ?, 'A')
                        ON CONFLICT(poll_id, voter) DO UPDATE SET choice='A'
                    """, (p_id, user))
                    try:
                        conn.commit()
                    except Exception:
                        pass
                    safe_sync(conn)
                    st.rerun()
                if pc2.button(f"{p_b} ({vb_cnt} votes)", key=f"vote_b_{p_id}", use_container_width=True):
                    cur.execute("""
                        INSERT INTO team_poll_votes (poll_id, voter, choice) VALUES (?, ?, 'B')
                        ON CONFLICT(poll_id, voter) DO UPDATE SET choice='B'
                    """, (p_id, user))
                    try:
                        conn.commit()
                    except Exception:
                        pass
                    safe_sync(conn)
                    st.rerun()

        with st.expander("Create Team Poll", expanded=False):
            with st.form("new_team_poll_form"):
                pq_in = st.text_input("Question", value="Saturday Meet Warm-Up Time?")
                pa_col, pb_col = st.columns(2)
                pa_in = pa_col.text_input("Option A", value="7:30 AM at Track")
                pb_in = pb_col.text_input("Option B", value="8:00 AM at Bus")
                if st.form_submit_button("Post Poll", type="primary"):
                    cur.execute(
                        "INSERT INTO team_polls (team, question, opt_a, opt_b, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (my_team, pq_in.strip(), pa_in.strip(), pb_in.strip(), user, get_local_now().strftime("%Y-%m-%d %H:%M")),
                    )
                    try:
                        conn.commit()
                    except Exception:
                        pass
                    safe_sync(conn)
                    st.rerun()

        cur.execute("""
            SELECT u.username, COALESCE(SUM(r.miles), 0) as wk_mi, COUNT(r.id) as wk_runs
            FROM users u
            LEFT JOIN runs r ON u.username = r.username AND r.run_date >= ?
            WHERE u.team = ?
            GROUP BY u.username
            ORDER BY wk_mi DESC
        """, (str(week_start), my_team))
        team_roster = cur.fetchall()
        team_wk_total = round(sum(float(x[1]) for x in team_roster), 1)
        st.metric(f"{my_team} Weekly Mileage", f"{team_wk_total} mi", delta=f"{len(team_roster)} runners")

        if team_roster:
            df_team = pd.DataFrame(team_roster, columns=["Runner", "This Week (mi)", "Runs"])
            df_team["This Week (mi)"] = df_team["This Week (mi)"].round(1)
            st.dataframe(df_team, use_container_width=True, hide_index=True)

        st.divider()
        st.markdown("**Team Message Board**")
        cur.execute("SELECT author, body, created_at FROM team_chat WHERE team = ? ORDER BY id DESC LIMIT 15", (my_team,))
        for ch_auth, ch_body, ch_dt in reversed(cur.fetchall()):
            st.markdown(f"**{ch_auth}** `{ch_dt}`: {ch_body}")

        tc1, tc2 = st.columns([4, 1])
        with tc1:
            team_msg = st.text_input("Message teammates", key="team_chat_in", label_visibility="collapsed", placeholder="Post practice time, meet info, or hype...")
        with tc2:
            if st.button("Send", key="team_chat_btn", use_container_width=True) and team_msg.strip():
                cur.execute(
                    "INSERT INTO team_chat (team, author, body, created_at) VALUES (?, ?, ?, ?)",
                    (my_team, user, team_msg.strip(), get_local_now().strftime("%Y-%m-%d %H:%M")),
                )
                try:
                    conn.commit()
                except Exception:
                    pass
                safe_sync(conn)
                st.rerun()


# =========================================================
# TAB 5: PROFILE, HEATMAP, PR CHART, CALCULATORS & SHOES
# =========================================================
with tab_profile:
    p_tab1, p_tab2, p_tab3 = st.tabs(["Profile, Heatmap & PRs", "Calculators & Recruiting", "Shoes & Export"])

    with p_tab1:
        # UPGRADE 11: 12-Week Training Calendar Heatmap
        render_training_heatmap(my_runs, today)
        st.write("")

        # UPGRADE 2: PR Progression Timeline Chart
        cur.execute(
            "SELECT recorded_date, event_name, mark_str, seconds FROM pr_history WHERE username = ? ORDER BY recorded_date ASC, id ASC",
            (user,),
        )
        pr_hist_rows = cur.fetchall()
        if pr_hist_rows:
            st.subheader("PR Progression Timeline")
            pr_evs = sorted({r[1] for r in pr_hist_rows})
            sel_pr_ev = st.selectbox("Select Event", pr_evs, key="pr_hist_ev_sel")
            ev_pts = [(r[0], float(r[3])) for r in pr_hist_rows if r[1] == sel_pr_ev]
            if ev_pts:
                st.line_chart(pd.DataFrame(ev_pts, columns=["Date", "Seconds"]).set_index("Date"), height=200)

        st.subheader("Athlete Profile & Official PRs")
        if st.button("AI Auto-Fill My PRs from Athletic.net", type="secondary"):
            with st.spinner(f"Searching Athletic.net for {user}..."):
                my_fetched = fetch_full_athlete_prs(user, school_or_team=my_team)
            if my_fetched.get("found"):
                fetched_map = my_fetched["prs"]
                set_parts = []
                vals = []
                for ev_k, mk_v in fetched_map.items():
                    col = EVENT_TO_DB_COL.get(ev_k)
                    if col and mk_v:
                        set_parts.append(f"{col} = ?")
                        vals.append(mk_v)
                if my_fetched.get("school") and not my_team:
                    set_parts.append("team = ?")
                    vals.append(my_fetched["school"])
                if set_parts:
                    vals.append(user)
                    cur.execute(f"UPDATE users SET {', '.join(set_parts)} WHERE username = ?", tuple(vals))
                    try:
                        conn.commit()
                    except Exception:
                        pass
                    safe_sync(conn)
                    st.success(f"Populated {len(fetched_map)} PRs from Athletic.net!")
                    st.rerun()
            else:
                st.info("No public Athletic.net marks found automatically—enter your PRs manually below.")

        with st.form("profile_save_form"):
            pf1, pf2, pf3 = st.columns(3)
            with pf1:
                team_in = st.text_input("Team / School", value=my_team or "")
            with pf2:
                goal_in = st.number_input("Weekly Mileage Goal", min_value=5.0, max_value=150.0, value=float(my_weekly_goal or 25.0), step=1.0)
            with pf3:
                mode_idx = CONTEST_MODES.index(my_contest_mode) if my_contest_mode in CONTEST_MODES else 0
                mode_in = st.selectbox("Rival Contest Mode", CONTEST_MODES, index=mode_idx)

            gr1, gr2 = st.columns(2)
            with gr1:
                goal_race_in = st.text_input("Target Championship Meet (for Taper Countdown)", value=my_goal_race or "", placeholder="e.g., CIF San Diego Section Finals")
            with gr2:
                default_r_dt = today + timedelta(days=21)
                if my_goal_date:
                    try:
                        default_r_dt = datetime.strptime(my_goal_date[:10], "%Y-%m-%d").date()
                    except Exception:
                        pass
                goal_date_in = st.date_input("Target Meet Date", value=default_r_dt)

            st.markdown("**Personal Records (100m – Marathon)**")
            pr_r1 = st.columns(5)
            in_100 = pr_r1[0].text_input("100m", value=my_100 or "")
            in_200 = pr_r1[1].text_input("200m", value=my_200 or "")
            in_400 = pr_r1[2].text_input("400m", value=my_400 or "")
            in_800 = pr_r1[3].text_input("800m", value=my_800 or "")
            in_1200 = pr_r1[4].text_input("1200m", value=my_1200 or "")

            pr_r2 = st.columns(5)
            in_1600 = pr_r2[0].text_input("1600m", value=my_1600 or "")
            in_3mi = pr_r2[1].text_input("3 Mile", value=my_3mi or "")
            in_5k = pr_r2[2].text_input("5K", value=my_5k or "")
            in_half = pr_r2[3].text_input("Half Marathon", value=my_half or "")
            in_mara = pr_r2[4].text_input("Marathon", value=my_marathon or "")

            if st.form_submit_button("Save Profile & PRs", type="primary", use_container_width=True):
                cur.execute("""
                    UPDATE users SET
                        team = ?, weekly_goal = ?, contest_mode = ?,
                        goal_race_name = ?, goal_race_date = ?,
                        pr_100 = ?, pr_200 = ?, pr_400 = ?, pr_800 = ?, pr_1200 = ?,
                        pr_1600 = ?, pr_3mi = ?, pr_5k = ?, pr_half = ?, pr_marathon = ?
                    WHERE username = ?
                """, (
                    team_in.strip(),
                    float(goal_in),
                    mode_in,
                    goal_race_in.strip(),
                    str(goal_date_in),
                    in_100.strip(),
                    in_200.strip(),
                    in_400.strip(),
                    in_800.strip(),
                    in_1200.strip(),
                    in_1600.strip(),
                    in_3mi.strip(),
                    in_5k.strip(),
                    in_half.strip(),
                    in_mara.strip(),
                    user,
                ))
                for ev_label, mk_str in [
                    ("100m", in_100), ("200m", in_200), ("400m", in_400), ("800m", in_800),
                    ("1600m", in_1600), ("3 Mile", in_3mi), ("5K", in_5k),
                ]:
                    sec_v = parse_time_to_seconds(mk_str)
                    if sec_v and mk_str.strip() != my_all_prs.get(ev_label, ""):
                        cur.execute(
                            "INSERT INTO pr_history (username, event_name, mark_str, seconds, recorded_date) VALUES (?, ?, ?, ?, ?)",
                            (user, ev_label, mk_str.strip(), float(sec_v), str(today)),
                        )
                try:
                    conn.commit()
                except Exception:
                    pass
                safe_sync(conn)
                st.success("Profile & PRs saved!")
                st.rerun()

    with p_tab2:
        ghost_opts = {}
        if riv_profile_row:
            if riv_profile_row[1]:
                s16 = parse_time_to_seconds(riv_profile_row[1])
                if s16:
                    ghost_opts[f"{active_rival} 1600m ({riv_profile_row[1]})"] = s16 / 4.0
            if riv_profile_row[3]:
                s5k = parse_time_to_seconds(riv_profile_row[3])
                if s5k:
                    ghost_opts[f"{active_rival} 5K ({riv_profile_row[3]})"] = s5k / 12.5

        render_splits_and_vdot_tools(
            default_5k_pr=my_5k or "18:30",
            target_weekly_miles=float(my_weekly_goal or 30.0),
            rival_ghost_options=ghost_opts,
            current_user=user,
            current_team=my_team or "",
        )

        st.divider()
        st.subheader("XC Course-to-Course Converter")
        cc_a, cc_b, cc_c = st.columns([1.4, 1.4, 1])
        course_names = list(BUILTIN_COURSES.keys())
        with cc_a:
            c_from = st.selectbox("Course A", course_names, index=0)
        with cc_b:
            c_to = st.selectbox("Course B", course_names, index=2)
        with cc_c:
            c_time = st.text_input("Time on Course A", value=my_3mi or "17:10")
        c_sec = parse_time_to_seconds(c_time)
        if c_sec:
            conv = convert_athletic_net_courses(c_from, c_to, c_time, c_sec)
            st.metric(f"Equivalent on {conv['race_b_resolved']}", format_seconds_to_pace(conv["converted_sec"]))
            st.caption(conv["explanation"])

        st.divider()
        st.subheader("NCAA Recruiting Standards Checker")
        rc_div = st.radio("Recruiting Division", ["Boys / Men", "Girls / Women"], horizontal=True)
        rec_rows = []
        for ev_k, stds in RECRUITING_STANDARDS[rc_div].items():
            u_mk = my_all_prs.get(ev_k, "")
            u_s = parse_time_to_seconds(u_mk)
            status = "Enter PR"
            if u_s:
                if u_s <= stds["NCAA D1 Scholarship"]:
                    status = "D1 Scholarship Range"
                elif u_s <= stds["NCAA D1 Walk-On / D2"]:
                    status = "D1 Walk-On / D2 Range"
                elif u_s <= stds["NCAA D3 / NAIA"]:
                    status = "D3 / NAIA Range"
                else:
                    gap = round(u_s - stds["NCAA D3 / NAIA"], 1)
                    status = f"-{gap}s to D3/NAIA"
            rec_rows.append({
                "Event": ev_k,
                "Your PR": u_mk or "—",
                "D1 Scholarship": format_seconds_to_pace(stds["NCAA D1 Scholarship"], True),
                "D1 Walk-On / D2": format_seconds_to_pace(stds["NCAA D1 Walk-On / D2"], True),
                "D3 / NAIA": format_seconds_to_pace(stds["NCAA D3 / NAIA"], True),
                "Status": status,
            })
        st.dataframe(pd.DataFrame(rec_rows), use_container_width=True, hide_index=True)

    with p_tab3:
        st.subheader("Shoe Rotation & Cost-Per-Mile Tracker")
        with st.form("add_shoe_form"):
            sh1, sh2, sh3 = st.columns([2, 1, 1])
            new_shoe_name = sh1.text_input("Shoe Model", placeholder="e.g., Nike Pegasus 41")
            init_shoe_mi = sh2.number_input("Starting Miles", min_value=0.0, max_value=1000.0, value=0.0, step=5.0)
            shoe_price_in = sh3.number_input("Price ($)", min_value=0.0, max_value=500.0, value=140.0, step=5.0)
            if st.form_submit_button("Add Shoe") and new_shoe_name.strip():
                cur.execute(
                    "INSERT INTO shoes (username, shoe_name, initial_miles, price) VALUES (?, ?, ?, ?)",
                    (user, new_shoe_name.strip(), float(init_shoe_mi), float(shoe_price_in)),
                )
                try:
                    conn.commit()
                except Exception:
                    pass
                safe_sync(conn)
                st.rerun()

        for sh in shoe_stats_list:
            pct_wear = min(sh["miles"] / 400.0, 1.0)
            cpm_txt = f" • `${sh['cost_per_mi']:.2f}/mi`" if sh["cost_per_mi"] > 0 else ""
            retire_txt = " [RETIRE SOON]" if sh["miles"] >= 350.0 else ""
            st.progress(pct_wear, text=f"{sh['name']}: {sh['miles']} / 400 mi{cpm_txt}{retire_txt}")

        st.divider()
        st.subheader("Shareable Story Card & CSV Export")
        if HAS_PIL:
            card_bytes = generate_story_card_png(
                f"{user.upper()} • {my_rank_title.upper()}",
                f"Week: {my_week_miles} mi • Streak: {my_streak}d • XP: {my_xp:,}",
                [
                    ("THIS WEEK", f"{my_week_miles} mi ({my_week_active_days} active days)"),
                    ("ACTIVE RIVAL", f"vs. {active_rival or 'Open'}: {my_week_miles} vs {riv_week_miles} mi"),
                    ("SEASON TOTAL", f"{my_total_miles} mi across {len(my_runs)} workouts"),
                    ("1600M / 5K PR", f"{my_1600 or '—'}  •  {my_5k or '—'}"),
                ],
            )
            if card_bytes:
                st.download_button(
                    "Download 1080×1920 Story Card (PNG)",
                    data=card_bytes,
                    file_name=f"running_rivals_{user}.png",
                    mime="image/png",
                )

        if my_runs:
            export_df = pd.DataFrame(
                [(r[1], r[2], r[3], r[14], r[11], r[13], r[5], r[4]) for r in my_runs],
                columns=["Date", "Miles", "Minutes", "Surface", "RPE", "Elevation_ft", "Shoe", "Notes"],
            )
            st.download_button(
                "Download Training Log (CSV)",
                data=export_df.to_csv(index=False).encode("utf-8"),
                file_name=f"running_rivals_{user}_log.csv",
                mime="text/csv",
            )
