import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime

EVENTS = [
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
    "3 Mile XC": "pr_3mi",
    "5K": "pr_5k",
    "5K XC": "pr_5k",
    "Half Marathon": "pr_half",
    "Marathon": "pr_marathon",
}

LAST_GEMINI_ERROR = ""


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


_parse_time_to_sec = parse_pr_to_seconds
_format_sec_to_str = format_seconds_to_pr


def resolve_section_from_city(city: str) -> str:
    c = (city or "").strip().lower()
    if not c:
        return "San Diego Section, CA"
    san_diego_cities = {
        "ramona", "escondido", "poway", "san diego", "julian", "valley center",
        "san marcos", "vista", "oceanside", "carlsbad", "encinitas", "santee",
        "el cajon", "la mesa", "chula vista", "national city", "fallbrook",
        "alpine", "lakeside", "coronado", "del mar", "solana beach",
    }
    if any(k in c for k in san_diego_cities):
        return "San Diego Section, CA"
    if any(k in c for k in ("los angeles", "long beach", "pasadena", "irvine", "anaheim", "riverside", "san bernardino", "corona", "temecula", "murrieta")):
        return "Southern Section, CA"
    if any(k in c for k in ("san francisco", "oakland", "san jose", "fremont", "palo alto")):
        return "Central Coast / North Coast Section, CA"
    if any(k in c for k in ("sacramento", "roseville", "folsom", "elk grove")):
        return "Sac-Joaquin Section, CA"
    if any(k in c for k in ("fresno", "bakersfield", "clovis", "visalia")):
        return "Central Section, CA"
    return city.strip()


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
    match = re.search(r"\[.*\]", cleaned, flags=re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass
    return []


def _call_gemini_grounded_json(prompt: str, temperature: float = 0.2):
    global LAST_GEMINI_ERROR
    LAST_GEMINI_ERROR = ""

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        LAST_GEMINI_ERROR = "GEMINI_API_KEY is missing in Render Environment Variables."
        print(f"[rival_matcher] {LAST_GEMINI_ERROR}", flush=True)
        return []

    models_to_try = [
        ("gemini-3.5-flash-lite", "google_search"),
        ("gemini-3.8-flash", "google_search"),
    ]
    errors = []

    for model_name, tool_key in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "tools": [{tool_key: {}}],
            "generationConfig": {"temperature": temperature},
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            parts = raw.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            full_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            parsed = _extract_json_array(full_text)
            if parsed:
                LAST_GEMINI_ERROR = ""
                return parsed
            err_msg = f"{model_name} returned no parseable JSON array. Preview: {full_text[:200]}"
            errors.append(err_msg)
            print(f"[rival_matcher] {err_msg}", flush=True)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", errors="ignore")[:300]
            except Exception:
                pass
            err_msg = f"{model_name} HTTP {e.code}: {body}"
            errors.append(err_msg)
            print(f"[rival_matcher] {err_msg}", flush=True)
        except Exception as e:
            err_msg = f"{model_name} request error: {e}"
            errors.append(err_msg)
            print(f"[rival_matcher] {err_msg}", flush=True)

    LAST_GEMINI_ERROR = " | ".join(errors)
    return []


def _normalize_rival_dict(item: dict, event_name: str, target_sec: float, section_label: str) -> dict:
    name = str(item.get("username") or "").strip()
    school = str(item.get("school") or "High School").strip()
    pr_disp = str(item.get("time") or item.get("pr_display") or "").strip()
    pr_val = parse_pr_to_seconds(item.get("pr_sec") or pr_disp) or target_sec
    if not pr_disp and pr_val > 0:
        pr_disp = format_seconds_to_pr(pr_val)
    diff = round(pr_val - target_sec, 2) if target_sec > 0 else 0.0
    all_prs = item.get("all_prs") if isinstance(item.get("all_prs"), dict) else {}
    if event_name and pr_disp and event_name not in all_prs:
        all_prs[event_name] = pr_disp

    return {
        "username": name,
        "school": school,
        "team": school,
        "section": str(item.get("section") or section_label).strip(),
        "event": str(item.get("event") or event_name).strip(),
        "time": pr_disp,
        "pr_display": pr_disp,
        "pr_sec": round(pr_val, 2),
        "diff": diff,
        "diff_sec": diff,
        "all_prs": all_prs,
        "profile_url": str(item.get("profile_url") or "https://www.athletic.net").strip(),
        "reason": str(item.get("reason") or f"{name} ({event_name}) on Athletic.net.").strip(),
    }


def persist_real_athletic_net_rival(conn, cur, rival_dict: dict, hash_password_fn=None, safe_sync_fn=None):
    """Inserts or updates a matched Athletic.net athlete in the users table."""
    uname = str(rival_dict.get("username") or "").strip()
    if not uname:
        return
    school = str(rival_dict.get("school") or rival_dict.get("team") or "High School").strip()
    event_name = str(rival_dict.get("event") or "1600m").strip()
    pr_disp = str(rival_dict.get("time") or rival_dict.get("pr_display") or "").strip()
    pr_sec = parse_pr_to_seconds(rival_dict.get("pr_sec") or pr_disp)
    if not pr_disp and pr_sec > 0:
        pr_disp = format_seconds_to_pr(pr_sec)

    all_prs = rival_dict.get("all_prs") if isinstance(rival_dict.get("all_prs"), dict) else {}
    if event_name and pr_disp and event_name not in all_prs:
        all_prs[event_name] = pr_disp

    if callable(hash_password_fn):
        pw_hash = hash_password_fn(f"an-rival-{uname}")
    else:
        pw_hash = "pbkdf2$static$" + hashlib.sha256(f"an-rival-{uname}".encode("utf-8")).hexdigest()

    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M")

    cur.execute("SELECT username FROM users WHERE username = ?", (uname,))
    if cur.fetchone() is None:
        try:
            cur.execute(
                """
                INSERT INTO users (username, password_hash, team, is_ai_rival, last_pr_sync)
                VALUES (?, ?, ?, 1, ?)
                """,
                (uname, pw_hash, school, now_str),
            )
        except Exception:
            try:
                cur.execute(
                    "INSERT INTO users (username, password_hash, team) VALUES (?, ?, ?)",
                    (uname, pw_hash, school),
                )
            except Exception:
                pass

    for ev_key, ev_val in all_prs.items():
        col_name = EVENT_TO_DB_COL.get(ev_key)
        val_str = str(ev_val or "").strip()
        if col_name and val_str:
            try:
                cur.execute(
                    f"UPDATE users SET {col_name} = ? WHERE username = ? AND COALESCE(pr_locked, 0) = 0",
                    (val_str, uname),
                )
            except Exception:
                pass

    db_col = EVENT_TO_DB_COL.get(event_name)
    if db_col and pr_disp:
        try:
            cur.execute(
                f"UPDATE users SET team = COALESCE(NULLIF(team, ''), ?), {db_col} = ? WHERE username = ? AND COALESCE(pr_locked, 0) = 0",
                (school, pr_disp, uname),
            )
        except Exception:
            pass

    try:
        conn.commit()
    except Exception:
        pass
    if callable(safe_sync_fn):
        try:
            safe_sync_fn(conn)
        except Exception:
            pass
    elif hasattr(conn, "sync"):
        try:
            conn.sync()
        except Exception:
            pass


def search_athletic_net_section_rivals(
    user_city: str,
    event_short: str,
    user_pr_str: str,
    gender: str = "M",
    custom_event_label: str = "",
    exclude_usernames: list[str] | None = None,
    limit: int = 8,
) -> list[dict]:
    """Real-only cascading Athletic.net search via Gemini + Google Search grounding."""
    city_label = (user_city or "").strip() or "San Diego, CA"
    section_label = resolve_section_from_city(city_label)
    event_name = custom_event_label.strip() if (event_short == "Custom" and custom_event_label.strip()) else event_short
    target_sec = parse_pr_to_seconds(user_pr_str) or 300.0
    target_disp = format_seconds_to_pr(target_sec)
    gender_word = "Girls" if str(gender).upper().startswith("F") else "Boys"
    exclude_set = {x.strip().lower() for x in (exclude_usernames or []) if x and x.strip()}
    exclude_clause = f"Exclude these already-shown runners: {', '.join(exclude_set)}." if exclude_set else ""

    event_hint = (
        '3 Mile Cross Country (or "3 Miles" XC race mark)'
        if event_name in ("3 Mile", "3 Mile XC")
        else f"{event_name}"
    )

    scopes = [
        f"in high schools near {city_label}",
        f"in high schools across {section_label}",
        "in California high schools",
        "in United States high schools",
    ]

    results = []
    for scope in scopes:
        if len(results) >= limit:
            break
        prompt = f"""Search site:athletic.net for {limit} REAL high school {gender_word} Track & Field or Cross Country athletes {scope} who have run the {event_hint} near {target_disp} ({target_sec:.1f} seconds).

Rules:
1. Every athlete MUST be a real high school runner found on athletic.net. NEVER invent placeholder names or pacers.
2. Include athletes within +/- 15% of {target_disp}.
3. {exclude_clause}
4. Return ONLY a JSON array (no markdown fences, no commentary):
[
  {{
    "username": "Athlete Full Name",
    "school": "High School Name",
    "event": "{event_name}",
    "pr_sec": {round(target_sec, 2)},
    "pr_display": "{target_disp}",
    "all_prs": {{"1600m": "4:48.10", "3200m": "10:15.40", "5K": "16:42.0"}},
    "profile_url": "https://www.athletic.net/athlete/...",
    "reason": "1-sentence scouting note citing school, league, and Athletic.net PR"
  }}
]"""
        raw_list = _call_gemini_grounded_json(prompt, temperature=0.2 if exclude_set else 0.1)
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            name = str(item.get("username") or "").strip()
            if not name or name.lower() in exclude_set:
                continue
            if "pacer #" in name.lower() or "benchmark" in name.lower():
                continue
            exclude_set.add(name.lower())
            results.append(_normalize_rival_dict(item, event_name, target_sec, section_label))

        if LAST_GEMINI_ERROR and not results:
            break

    results.sort(key=lambda r: abs(r["diff"]))
    return results[:limit]


search_athletic_net_local_rivals = search_athletic_net_section_rivals


def search_athletic_net_by_name_or_school(
    query: str,
    gender: str = "M",
    season_year: int = 2026,
    event_name: str = "1600m",
    limit: int = 8,
) -> list[dict]:
    q = (query or "").strip()
    if not q:
        return []
    gender_word = "Girls" if str(gender).upper().startswith("F") else "Boys"
    prompt = f"""Search site:athletic.net for up to {limit} REAL high school {gender_word} Track & Field or Cross Country athletes matching "{q}" around {season_year} (preferred event: {event_name}).
Return ONLY a JSON array (no markdown fences):
[
  {{
    "username": "Athlete Full Name",
    "school": "High School Name",
    "event": "{event_name}",
    "pr_sec": 290.5,
    "pr_display": "4:50.50",
    "all_prs": {{"1600m": "4:50.50", "3200m": "10:22.00"}},
    "profile_url": "https://www.athletic.net/athlete/...",
    "reason": "1-sentence Athletic.net bio summary"
  }}
]"""
    raw_list = _call_gemini_grounded_json(prompt, temperature=0.15)
    results = []
    for item in raw_list:
        if not isinstance(item, dict) or not str(item.get("username") or "").strip():
            continue
        results.append(_normalize_rival_dict(item, str(item.get("event") or event_name), 0.0, "Athletic.net"))
    return results[:limit]


def fetch_full_athlete_prs(athlete_name: str, school_or_team: str = "") -> dict:
    prompt = f"""Search site:athletic.net for "{athlete_name}" ({school_or_team}) high school track & cross country personal records.
Return ONLY a JSON array with 1 object (no markdown fences):
[
  {{
    "school": "High School Name",
    "prs": {{
      "800m": "2:04.10",
      "1600m": "4:42.50",
      "3200m": "10:12.00",
      "5K": "16:35.0"
    }}
  }}
]"""
    parsed_list = _call_gemini_grounded_json(prompt, temperature=0.1)
    if not parsed_list or not isinstance(parsed_list[0], dict):
        return {"found": False, "school": "", "prs": {}}
    first = parsed_list[0]
    prs = first.get("prs") if isinstance(first.get("prs"), dict) else {}
    return {
        "found": bool(prs),
        "school": str(first.get("school") or "").strip(),
        "prs": prs,
    }


fetch_full_athletic_net_prs = fetch_full_athlete_prs


def auto_sync_athlete_prs(
    conn,
    cur,
    target_username: str,
    school_hint: str = "",
    force: bool = False,
    respect_manual_lock: bool = True,
) -> dict:
    uname = (target_username or "").strip()
    if not uname:
        return {}

    if respect_manual_lock and not force:
        try:
            cur.execute("SELECT COALESCE(pr_locked, 0) FROM users WHERE username = ?", (uname,))
            row = cur.fetchone()
            if row and int(row[0] or 0) == 1:
                return {}
        except Exception:
            pass

    res = fetch_full_athlete_prs(uname, school_or_team=school_hint)
    if not res.get("found") or not res.get("prs"):
        return {}

    prs = res["prs"]
    school = res.get("school") or school_hint
    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M")

    updated = {}
    for ev_key, ev_val in prs.items():
        col_name = EVENT_TO_DB_COL.get(ev_key)
        val_str = str(ev_val or "").strip()
        if col_name and val_str:
            try:
                cur.execute(
                    f"UPDATE users SET {col_name} = ?, last_pr_sync = ? WHERE username = ?",
                    (val_str, now_str, uname),
                )
                updated[ev_key] = val_str
            except Exception:
                pass

    if school:
        try:
            cur.execute(
                "UPDATE users SET team = COALESCE(NULLIF(team, ''), ?), last_pr_sync = ? WHERE username = ?",
                (school, now_str, uname),
            )
        except Exception:
            pass

    if force:
        try:
            cur.execute("UPDATE users SET pr_locked = 0 WHERE username = ?", (uname,))
        except Exception:
            pass

    try:
        conn.commit()
    except Exception:
        pass
    if hasattr(conn, "sync"):
        try:
            conn.sync()
        except Exception:
            pass

    return updated
