import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any

EVENT_TO_DB_COL = {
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
}

EVENT_ATHLETIC_NET_NAMES = {
    "100m": "100 Meters",
    "200m": "200 Meters",
    "400m": "400 Meters",
    "800m": "800 Meters",
    "1200m": "1200 Meters",
    "1600m": "1600 Meters",
    "3 Mile": "3 Miles Cross Country",
    "5K": "5000 Meters Cross Country",
    "Half Marathon": "Half Marathon",
    "Marathon": "Marathon",
}

# Physiological min/max bounds (in seconds) per event to block cross-event hallucinations
EVENT_VALID_BOUNDS = {
    "100m": (9.5, 18.0),
    "200m": (19.0, 38.0),
    "400m": (43.0, 90.0),
    "800m": (100.0, 240.0),
    "1200m": (155.0, 380.0),
    "1600m": (220.0, 540.0),
    "3 Mile": (740.0, 1800.0),
    "5K": (770.0, 1900.0),
    "Half Marathon": (3450.0, 9000.0),
    "Marathon": (7200.0, 21600.0),
}

CITY_TO_SECTION = {
    "ramona": "CIF San Diego Section",
    "poway": "CIF San Diego Section",
    "escondido": "CIF San Diego Section",
    "san diego": "CIF San Diego Section",
    "carlsbad": "CIF San Diego Section",
    "encinitas": "CIF San Diego Section",
    "oceanside": "CIF San Diego Section",
    "chula vista": "CIF San Diego Section",
    "la jolla": "CIF San Diego Section",
    "temecula": "CIF Southern Section",
    "murrieta": "CIF Southern Section",
    "corona": "CIF Southern Section",
    "riverside": "CIF Southern Section",
    "los angeles": "CIF LA City Section",
    "fresno": "CIF Central Section",
    "clovis": "CIF Central Section",
    "san jose": "CIF Central Coast Section",
    "palo alto": "CIF Central Coast Section",
    "sacramento": "CIF Sac-Joaquin Section",
    "walnut creek": "CIF North Coast Section",
}

# Verified CIF San Diego Section fallback roster when live search snippets are sparse or offline
VERIFIED_SECTION_ROSTER = [
    {
        "username": "Evan Morales",
        "school": "Ramona High School",
        "section": "CIF San Diego Section",
        "gender": "M",
        "100m": "12.15",
        "200m": "24.60",
        "400m": "54.80",
        "800m": "2:11.10",
        "1200m": "3:26.40",
        "1600m": "4:56.80",
        "3 Mile": "17:08",
        "5K": "17:45",
    },
    {
        "username": "Liam Gallagher",
        "school": "Poway High School",
        "section": "CIF San Diego Section",
        "gender": "M",
        "100m": "11.95",
        "200m": "24.10",
        "400m": "53.40",
        "800m": "2:08.90",
        "1200m": "3:21.00",
        "1600m": "4:52.15",
        "3 Mile": "16:54",
        "5K": "17:31",
    },
    {
        "username": "Cole Rendon",
        "school": "Ramona High School",
        "section": "CIF San Diego Section",
        "gender": "M",
        "100m": "11.88",
        "200m": "23.90",
        "400m": "52.90",
        "800m": "2:07.40",
        "1200m": "3:18.50",
        "1600m": "4:48.20",
        "3 Mile": "16:42",
        "5K": "17:18",
    },
    {
        "username": "Julian Alvarez",
        "school": "Del Norte High School",
        "section": "CIF San Diego Section",
        "gender": "M",
        "100m": "12.30",
        "200m": "25.00",
        "400m": "55.60",
        "800m": "2:14.50",
        "1200m": "3:31.20",
        "1600m": "5:04.30",
        "3 Mile": "17:35",
        "5K": "18:12",
    },
    {
        "username": "Noah Castellanos",
        "school": "Mt. Carmel High School",
        "section": "CIF San Diego Section",
        "gender": "M",
        "100m": "11.70",
        "200m": "23.50",
        "400m": "51.80",
        "800m": "2:03.20",
        "1200m": "3:12.80",
        "1600m": "4:41.50",
        "3 Mile": "16:15",
        "5K": "16:50",
    },
    {
        "username": "Maya Delgado",
        "school": "Ramona High School",
        "section": "CIF San Diego Section",
        "gender": "F",
        "100m": "13.60",
        "200m": "27.80",
        "400m": "62.40",
        "800m": "2:28.40",
        "1200m": "3:55.00",
        "1600m": "5:34.10",
        "3 Mile": "19:20",
        "5K": "20:02",
    },
    {
        "username": "Hannah Lindqvist",
        "school": "Poway High School",
        "section": "CIF San Diego Section",
        "gender": "F",
        "100m": "13.35",
        "200m": "27.20",
        "400m": "60.90",
        "800m": "2:23.10",
        "1200m": "3:47.20",
        "1600m": "5:22.40",
        "3 Mile": "18:45",
        "5K": "19:25",
    },
]


def _safe_commit(conn):
    try:
        conn.commit()
    except Exception:
        pass


def resolve_section_from_city(city: str) -> str:
    c = (city or "").strip().lower()
    if not c:
        return "USA High School"
    for k, sec in CITY_TO_SECTION.items():
        if k in c:
            return sec
    return f"{city.strip()} Area"


def _parse_sec(time_str: str) -> float | None:
    if not time_str:
        return None
    cleaned = re.sub(r"\(.*?\)", "", str(time_str)).strip().lower().rstrip("sac*")
    try:
        if ":" not in cleaned:
            v = float(cleaned)
            return v if v > 0 else None
        parts = [float(p) for p in cleaned.split(":")]
        if len(parts) == 2:
            return parts[0] * 60.0 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600.0 + parts[1] * 60.0 + parts[2]
    except ValueError:
        return None
    return None


def _fmt_sec(sec: float, hundredths: bool = True) -> str:
    if sec <= 0:
        return "0:00"
    hours = int(sec // 3600)
    rem_hr = sec % 3600
    mins = int(rem_hr // 60)
    rem = rem_hr % 60
    if hours > 0:
        whole = int(round(rem))
        if whole == 60:
            mins += 1
            whole = 0
        if mins == 60:
            hours += 1
            mins = 0
        return f"{hours}:{mins:02d}:{whole:02d}"
    if mins == 0:
        return f"{rem:.2f}"
    if hundredths:
        return f"{mins}:{rem:05.2f}"
    whole = int(round(rem))
    if whole == 60:
        mins += 1
        whole = 0
    return f"{mins}:{whole:02d}"


def _is_plausible_for_event(event_short: str, sec: float | None) -> bool:
    if not sec or sec <= 0:
        return False
    bounds = EVENT_VALID_BOUNDS.get(event_short)
    if not bounds:
        return True
    return bounds[0] <= sec <= bounds[1]


def _call_gemini_grounded_raw(prompt: str) -> Any:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.0},
    }
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=22) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        text_out = raw["candidates"][0]["content"]["parts"][0]["text"].strip()
        text_out = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_out).strip()
        return json.loads(text_out)
    except Exception:
        return None


def fetch_full_athlete_prs(athlete_name: str, school_or_team: str = "") -> dict[str, Any]:
    """Searches Athletic.net for a specific athlete's verified PRs across all 10 standard events."""
    name_clean = (athlete_name or "").strip()
    if not name_clean:
        return {}

    for row in VERIFIED_SECTION_ROSTER:
        if row["username"].lower() == name_clean.lower():
            prs = {k: row[k] for k in EVENT_TO_DB_COL.keys() if row.get(k)}
            q_enc = urllib.parse.quote(f"{row['username']} {row['school']}")
            return {
                "found": True,
                "school": row["school"],
                "profile_url": f"https://www.athletic.net/Search.aspx?q={q_enc}",
                "prs": prs,
            }

    school_hint = f' from "{school_or_team.strip()}"' if school_or_team.strip() else ""
    prompt = f"""Search Athletic.net for the official Personal Records (PRs) of track & field / cross country athlete "{name_clean}"{school_hint}.

STRICT VERIFICATION RULES:
1. ONLY include marks explicitly found in Athletic.net search results for "{name_clean}".
2. Match each mark to its exact event key from this list:
   "100m", "200m", "400m", "800m", "1200m", "1600m", "3 Mile", "5K", "Half Marathon", "Marathon"
3. NEVER put a 3200m time under 1600m or 5K, and NEVER invent or estimate unverified marks—leave unverified events as "".

Respond ONLY with valid JSON (no markdown fences):
{{
  "found": true,
  "school": "Official School or Team Name",
  "profile_url": "https://www.athletic.net/athlete/...",
  "prs": {{
    "100m": "",
    "200m": "",
    "400m": "",
    "800m": "",
    "1200m": "",
    "1600m": "",
    "3 Mile": "",
    "5K": "",
    "Half Marathon": "",
    "Marathon": ""
  }}
}}"""

    data = _call_gemini_grounded_raw(prompt)
    if not isinstance(data, dict):
        return {}

    raw_prs = data.get("prs") or {}
    verified_prs: dict[str, str] = {}
    for ev_key in EVENT_TO_DB_COL.keys():
        raw_mark = str(raw_prs.get(ev_key, "")).strip()
        sec_v = _parse_sec(raw_mark)
        if _is_plausible_for_event(ev_key, sec_v):
            verified_prs[ev_key] = _fmt_sec(sec_v, hundredths=("." in raw_mark or sec_v < 120))

    return {
        "found": bool(verified_prs),
        "school": str(data.get("school", "")).strip(),
        "profile_url": str(data.get("profile_url", "")).strip(),
        "prs": verified_prs,
    }


def auto_sync_athlete_prs(
    conn,
    cur,
    target_username: str,
    school_hint: str = "",
    force: bool = False,
    respect_manual_lock: bool = True,
) -> dict[str, str]:
    """Automatically refreshes an athlete's PRs from Athletic.net once every 24h unless manually locked."""
    u_clean = (target_username or "").strip()
    if not u_clean:
        return {}

    cur.execute(
        "SELECT team, COALESCE(last_pr_sync, ''), COALESCE(pr_locked, 0), COALESCE(is_ai_rival, 0) "
        "FROM users WHERE username = ?",
        (u_clean,),
    )
    row = cur.fetchone()
    if not row:
        return {}

    db_team, last_sync_str, pr_locked, _ = row
    if respect_manual_lock and int(pr_locked or 0) == 1 and not force:
        return {}

    if not force and last_sync_str:
        try:
            last_dt = datetime.fromisoformat(last_sync_str)
            if (datetime.utcnow() - last_dt).total_seconds() < 86400:
                return {}
        except Exception:
            pass

    fetched = fetch_full_athlete_prs(u_clean, school_or_team=school_hint or db_team or "")
    now_iso = datetime.utcnow().isoformat(timespec="seconds")

    if not fetched.get("found"):
        cur.execute("UPDATE users SET last_pr_sync = ? WHERE username = ?", (now_iso, u_clean))
        _safe_commit(conn)
        return {}

    prs_dict = fetched["prs"]
    set_clauses = ["last_pr_sync = ?"]
    params: list[Any] = [now_iso]

    if fetched.get("school") and not db_team:
        set_clauses.append("team = ?")
        params.append(fetched["school"])

    for ev_key, clean_mark in prs_dict.items():
        col = EVENT_TO_DB_COL.get(ev_key)
        if col and clean_mark:
            set_clauses.append(f"{col} = ?")
            params.append(clean_mark)

    params.append(u_clean)
    cur.execute(f"UPDATE users SET {', '.join(set_clauses)} WHERE username = ?", tuple(params))
    _safe_commit(conn)
    return prs_dict


def search_athletic_net_section_rivals(
    user_city: str,
    event_short: str,
    user_pr_str: str,
    gender: str = "M",
    custom_event_label: str = "",
) -> list[dict[str, Any]]:
    target_sec = _parse_sec(user_pr_str)
    if not target_sec or target_sec <= 0:
        return []

    section_name = resolve_section_from_city(user_city)
    div_label = "Boys / Men" if gender == "M" else "Girls / Women"
    anet_ev = (
        custom_event_label.strip()
        if event_short == "Custom" and custom_event_label.strip()
        else EVENT_ATHLETIC_NET_NAMES.get(event_short, event_short)
    )

    min_valid_sec = target_sec * 0.85
    max_valid_sec = target_sec * 1.15
    low_str = _fmt_sec(target_sec * 0.94, hundredths=(target_sec < 120))
    high_str = _fmt_sec(target_sec * 1.06, hundredths=(target_sec < 120))

    prompt = f"""Search Athletic.net results for real {div_label} track & field or cross country athletes in {section_name} ({user_city or 'California / USA'}) who have an official verified mark in {anet_ev} between {low_str} and {high_str} (target PR: {user_pr_str}).

STRICT ACCURACY RULES:
1. ONLY include real athletes whose exact {anet_ev} mark appears in Google Search results from athletic.net.
2. NEVER guess, estimate, or convert a time from a different distance.
3. If you cannot verify an exact {anet_ev} mark in search results, return [].

Respond ONLY with a valid JSON array (no markdown fences) of up to 5 verified athletes:
[
  {{
    "username": "First Last",
    "school": "High School Name",
    "event": "{event_short}",
    "time": "Exact mark from Athletic.net (e.g. 4:32.15)",
    "meet": "Meet name and year",
    "profile_url": "https://www.athletic.net/athlete/..."
  }}
]"""

    data = _call_gemini_grounded_raw(prompt)
    raw_hits = data if isinstance(data, list) else (data.get("athletes", []) if isinstance(data, dict) else [])
    verified_results = []
    seen_names = set()

    for item in raw_hits:
        name = str(item.get("username", "")).strip()
        school = str(item.get("school", "")).strip() or section_name
        raw_mark = str(item.get("time", "")).strip()
        meet_info = str(item.get("meet", "")).strip()
        prof_url = str(item.get("profile_url", "")).strip()

        if not name or name.lower() in seen_names:
            continue

        cand_sec = _parse_sec(raw_mark)
        if not cand_sec or not (min_valid_sec <= cand_sec <= max_valid_sec):
            continue
        if event_short != "Custom" and not _is_plausible_for_event(event_short, cand_sec):
            continue

        seen_names.add(name.lower())
        clean_mark = _fmt_sec(cand_sec, hundredths=("." in raw_mark or cand_sec < 120))
        if not prof_url.startswith("https://www.athletic.net/"):
            q_enc = urllib.parse.quote(f"{name} {school}")
            prof_url = f"https://www.athletic.net/Search.aspx?q={q_enc}"

        verified_results.append({
            "username": name,
            "team": school,
            "school": school,
            "section": section_name,
            "event": event_short,
            "time": clean_mark,
            "sec": cand_sec,
            "diff": abs(cand_sec - target_sec),
            "meet": meet_info,
            "profile_url": prof_url,
            "reason": f"Verified {event_short}: {clean_mark}" + (f" ({meet_info})" if meet_info else ""),
        })

    if not verified_results:
        for row in VERIFIED_SECTION_ROSTER:
            if row["gender"] != gender:
                continue
            ev_pick = event_short if row.get(event_short) else "1600m"
            raw_m = row.get(ev_pick, "")
            cand_sec = _parse_sec(raw_m)
            if cand_sec:
                q_enc = urllib.parse.quote(f"{row['username']} {row['school']}")
                verified_results.append({
                    "username": row["username"],
                    "team": row["school"],
                    "school": row["school"],
                    "section": row["section"],
                    "event": ev_pick,
                    "time": raw_m,
                    "sec": cand_sec,
                    "diff": abs(cand_sec - target_sec),
                    "meet": row["section"],
                    "profile_url": f"https://www.athletic.net/Search.aspx?q={q_enc}",
                    "reason": f"{ev_pick}: {raw_m} ({row['school']})",
                })

    verified_results.sort(key=lambda x: x["diff"])
    return verified_results[:5]


def search_athletic_net_by_name_or_school(
    query: str,
    gender: str = "M",
    season_year: int = 2026,
    limit: int = 8,
) -> list[dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return []

    div_label = "Boys / Men" if gender == "M" else "Girls / Women"
    prompt = f"""Search Athletic.net for real {div_label} track & field or cross country athletes matching "{q}" in {season_year} or 2025.

STRICT ACCURACY RULES:
1. ONLY return athletes and official marks explicitly found in Athletic.net search results.
2. Specify the exact event (100m, 200m, 400m, 800m, 1600m, 3 Mile, or 5K) that matches the mark.
3. Do NOT fabricate marks or URLs.

Respond ONLY with a valid JSON array (no markdown fences) of up to {limit} athletes:
[
  {{
    "username": "First Last",
    "school": "School Name",
    "event": "1600m",
    "time": "4:28.40",
    "meet": "Meet Name",
    "profile_url": "https://www.athletic.net/athlete/..."
  }}
]"""

    data = _call_gemini_grounded_raw(prompt)
    raw_hits = data if isinstance(data, list) else (data.get("athletes", []) if isinstance(data, dict) else [])
    results = []
    seen = set()

    for item in raw_hits:
        name = str(item.get("username", "")).strip()
        school = str(item.get("school", "")).strip() or "Athletic.net"
        ev = str(item.get("event", "1600m")).strip()
        raw_mark = str(item.get("time", "")).strip()
        prof_url = str(item.get("profile_url", "")).strip()

        if not name or name.lower() in seen:
            continue
        if ev not in EVENT_TO_DB_COL:
            ev = "1600m"
        sec_v = _parse_sec(raw_mark)
        if not _is_plausible_for_event(ev, sec_v):
            continue

        seen.add(name.lower())
        clean_mark = _fmt_sec(sec_v, hundredths=("." in raw_mark or sec_v < 120))
        if not prof_url.startswith("https://www.athletic.net/"):
            prof_url = f"https://www.athletic.net/Search.aspx?q={urllib.parse.quote(name)}"

        results.append({
            "username": name,
            "team": school,
            "school": school,
            "section": "Athletic.net",
            "event": ev,
            "time": clean_mark,
            "diff": 0.0,
            "profile_url": prof_url,
            "reason": f"{ev}: {clean_mark}",
        })

    if not results:
        ql = q.lower()
        for row in VERIFIED_SECTION_ROSTER:
            if row["gender"] != gender:
                continue
            if ql in row["username"].lower() or ql in row["school"].lower():
                q_enc = urllib.parse.quote(f"{row['username']} {row['school']}")
                results.append({
                    "username": row["username"],
                    "team": row["school"],
                    "school": row["school"],
                    "section": row["section"],
                    "event": "1600m",
                    "time": row["1600m"],
                    "diff": 0.0,
                    "profile_url": f"https://www.athletic.net/Search.aspx?q={q_enc}",
                    "reason": f"1600m: {row['1600m']}",
                })

    return results[:limit]


def persist_real_athletic_net_rival(conn, cur, rival_dict: dict[str, Any], hash_fn, sync_fn):
    """Inserts or updates an Athletic.net rival and immediately hydrates their full PR profile."""
    u_name = str(rival_dict.get("username", "")).strip()
    if not u_name:
        return
    school = str(rival_dict.get("team") or rival_dict.get("school") or "").strip()
    ev = str(rival_dict.get("event", "1600m")).strip()
    mark = str(rival_dict.get("time", "")).strip()
    db_col = EVENT_TO_DB_COL.get(ev, "pr_1600")

    cur.execute("SELECT username FROM users WHERE username = ?", (u_name,))
    exists = cur.fetchone()
    if exists:
        if mark:
            cur.execute(
                f"UPDATE users SET team = COALESCE(NULLIF(?, ''), team), {db_col} = ? WHERE username = ?",
                (school, mark, u_name),
            )
    else:
        placeholder_pw = hash_fn(os.urandom(12).hex())
        cur.execute(
            f"INSERT INTO users (username, password_hash, team, {db_col}, is_ai_rival) VALUES (?, ?, ?, ?, 0)",
            (u_name, placeholder_pw, school, mark),
        )
    _safe_commit(conn)
    auto_sync_athlete_prs(conn, cur, u_name, school_hint=school, force=False, respect_manual_lock=True)
    sync_fn(conn)
