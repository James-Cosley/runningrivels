import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime

EVENTS = [
    "100m", "200m", "400m", "800m", "1200m",
    "1600m", "3200m", "3 Mile", "5K", "Half Marathon", "Marathon",
]

EVENT_TO_DB_COL = {
    "100m": "pr_100",
    "200m": "pr_200",
    "400m": "pr_400",
    "800m": "pr_800",
    "1200m": "pr_1200",
    "1600m": "pr_1600",
    "3200m": "pr_3200",
    "3 Mile": "pr_3mi",
    "5K": "pr_5k",
    "Half Marathon": "pr_half",
    "Marathon": "pr_marathon",
}

LAST_ERROR = ""


def parse_pr_to_seconds(val) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val or "").strip().lower().replace("s", "")
    if not s:
        return 0.0
    if ":" in s:
        parts = s.split(":")
        try:
            if len(parts) == 2:
                return float(parts[0]) * 60.0 + float(parts[1])
            if len(parts) == 3:
                return float(parts[0]) * 3600.0 + float(parts[1]) * 60.0 + float(parts[2])
        except ValueError:
            return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def format_seconds_to_pr(sec: float) -> str:
    if not sec or sec <= 0:
        return ""
    mins = int(sec // 60)
    rem = sec % 60
    return f"{mins}:{rem:05.2f}" if mins > 0 else f"{rem:.2f}"


def match_local_db_rivals(cur, my_username: str, event_name: str, my_pr_str: str, gender: str = "M", limit: int = 10) -> list[dict]:
    col = EVENT_TO_DB_COL.get(event_name, "pr_1600")
    target_sec = parse_pr_to_seconds(my_pr_str)
    cur.execute(
        f"""
        SELECT username, display_name, team, city, gender, {col}
        FROM users
        WHERE username != ? AND {col} IS NOT NULL AND TRIM({col}) != ''
        """,
        (my_username,),
    )
    rows = cur.fetchall()
    matches = []
    for r in rows:
        uname, dname, team, city, g, pr_str = r
        if gender and g and str(g).upper()[:1] != str(gender).upper()[:1]:
            continue
        sec = parse_pr_to_seconds(pr_str)
        if sec <= 0:
            continue
        diff = round(sec - target_sec, 2) if target_sec > 0 else 0.0
        matches.append({
            "username": uname,
            "display_name": dname or uname,
            "school": team or "Independent",
            "city": city or "",
            "event": event_name,
            "pr_display": pr_str,
            "pr_sec": sec,
            "diff": diff,
            "source": "Local DB",
        })
    matches.sort(key=lambda x: abs(x["diff"]))
    return matches[:limit]


def _extract_json_array(raw_text: str) -> list:
    if not raw_text:
        return []
    cleaned = re.sub(r"```(?:json)?\s*|\s*```", "", raw_text, flags=re.DOTALL).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            return [parsed]
    except Exception:
        pass
    m = re.search(r"\[.*\]", cleaned, flags=re.DOTALL)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass
    return []


def search_athletic_net_one_call(city: str, event_name: str, pr_str: str, gender: str = "M", limit: int = 6) -> list[dict]:
    global LAST_ERROR
    LAST_ERROR = ""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        LAST_ERROR = "GEMINI_API_KEY is not set in Render Environment Variables."
        return []

    target_sec = parse_pr_to_seconds(pr_str) or 300.0
    target_disp = format_seconds_to_pr(target_sec)
    gword = "Girls" if str(gender).upper().startswith("F") else "Boys"

    prompt = (
        f'Search site:athletic.net for up to {limit} real high school {gword} runners '
        f'near {city or "San Diego, CA"} (or California) in the {event_name} near {target_disp}. '
        f'Return ONLY a JSON array: '
        f'[{{"username":"Full Name","school":"School Name","event":"{event_name}",'
        f'"pr_display":"{target_disp}","pr_sec":{round(target_sec, 2)}}}]'
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={api_key}"
    payload = {
        "generationConfig": {"responseMimeType": "application/json"},
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.15},
    }
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        parts = raw.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        items = _extract_json_array(text)
        out = []
        for it in items:
            if not isinstance(it, dict):
                continue
            name = str(it.get("username") or "").strip()
            if not name:
                continue
            p_disp = str(it.get("pr_display") or target_disp).strip()
            p_sec = parse_pr_to_seconds(it.get("pr_sec") or p_disp) or target_sec
            out.append({
                "username": name,
                "display_name": name,
                "school": str(it.get("school") or "High School").strip(),
                "city": city or "",
                "event": event_name,
                "pr_display": p_disp,
                "pr_sec": p_sec,
                "diff": round(p_sec - target_sec, 2),
                "source": "Verified Stats",
            })
        if not out:
            LAST_ERROR = f"Lookup returned no parseable athletes. Raw preview: {text[:160]!r}"
        return out[:limit]
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")[:220]
        LAST_ERROR = f"HTTP {e.code}: {body}"
        return []
    except Exception as e:
        LAST_ERROR = str(e)
        return []


def persist_external_rival(conn, is_turso, cur, rival: dict, hash_pw_fn, sync_fn):
    uname = rival["username"].strip()
    if not uname:
        return
    col = EVENT_TO_DB_COL.get(rival.get("event", "1600m"), "pr_1600")
    cur.execute("SELECT username FROM users WHERE username = ?", (uname,))
    if cur.fetchone() is None:
        cur.execute(
            f"INSERT INTO users (username, password_hash, display_name, team, city, is_ai_rival, {col}, last_pr_sync, created_at) "
            f"VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)",
            (
                uname,
                hash_pw_fn(f"an-{uname}"),
                uname,
                rival.get("school", ""),
                rival.get("city", ""),
                rival.get("pr_display", ""),
                datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
                datetime.utcnow().strftime("%Y-%m-%d"),
            ),
        )
    sync_fn(conn, is_turso)


def search_upcoming_races(city: str, event_name: str = "5K", limit: int = 6) -> list[dict]:
    """Finds upcoming local races and marks 2-3 as suggested based on event_name."""
    global LAST_ERROR
    LAST_ERROR = ""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        LAST_ERROR = "GEMINI_API_KEY is not set in Render Environment Variables."
        return []
    city_clean = (city or "").strip()
    if not city_clean:
        return []

    prompt = (
        f"List up to {limit} upcoming running, track, cross country, or road races "
        f"near {city_clean}. Mark 2 or 3 of the best fits for a {event_name} runner "
        f"with suggested=true. Return ONLY a JSON array of objects with keys: "
        f"name, date, location, distance, suggested (boolean), reason (short 1-line note)."
    )
    try:
        import urllib.request, json
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"gemini-2.0-flash:generateContent?key={api_key}"
        )
        body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        items = _extract_json_array(text)
        return items if isinstance(items, list) else []
    except Exception as e:
        LAST_ERROR = str(e)
        return []
