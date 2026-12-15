import json
import os
import re
import urllib.request
from datetime import datetime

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


def _parse_sec(time_str: str) -> float | None:
    if not time_str:
        return None
    s = str(time_str).strip().lower().rstrip("s")
    try:
        if ":" not in s:
            v = float(s)
            return v if v > 0 else None
        parts = [float(p) for p in s.split(":")]
        if len(parts) == 2:
            return parts[0] * 60.0 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600.0 + parts[1] * 60.0 + parts[2]
    except ValueError:
        return None
    return None


def _call_gemini_grounded_json(prompt: str, temperature: float = 0.2):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
        },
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
        text_out = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        text_out = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_out, flags=re.DOTALL).strip()
        return json.loads(text_out)
    except Exception:
        return None


def resolve_section_from_city(user_city: str) -> str:
    city = (user_city or "").strip()
    if not city:
        return "California / CIF San Diego Section"
    cl = city.lower()
    if any(k in cl for k in ["ramona", "poway", "escondido", "san diego", "carlsbad", "oceanside", "la costa", "torrey", "del norte", "mt. carmel", "scripps", "cathedral", "valhalla", "grossmont", "steele canyon", "helix"]):
        return f"{city} (CIF San Diego Section, CA)"
    if any(k in cl for k in ["dana hills", "newbury", "trabuco", "miramonte", "corona", "riverside", "orange", "los angeles", "ventura", "great oak", "ayala", "claremont"]):
        return f"{city} (CIF Southern Section, CA)"
    if any(k in cl for k in ["clovis", "fresno", "buchanan", "bakersfield"]):
        return f"{city} (CIF Central Section, CA)"
    if any(k in cl for k in ["san jose", "palo alto", "mountain view", "los altos", "bellarmine", "st. francis", "san francisco", "oakland", "walnut creek", "dublin", "granada"]):
        return f"{city} (CIF Central Coast / North Coast Section, CA)"
    return f"{city} area & local high school / club running section"


def search_athletic_net_section_rivals(
    user_city: str,
    event_short: str,
    user_pr_str: str,
    gender: str = "M",
    custom_event_label: str = "",
    exclude_usernames: list[str] | None = None,
    limit: int = 8,
) -> list[dict]:
    """
    Dynamically searches site:athletic.net via Gemini Google Search Grounding
    for real runners near `user_city` whose PRs match `user_pr_str`.
    Supports pagination/expansion via `exclude_usernames` so users can keep
    discovering new local rivals instead of hitting a static 5-person cap.
    """
    target_event = custom_event_label.strip() if (event_short == "Custom" and custom_event_label.strip()) else event_short
    section_label = resolve_section_from_city(user_city)
    div_label = "Boys / Men" if gender == "M" else "Girls / Women"
    target_sec = _parse_sec(user_pr_str)
    exclude_list = [x.strip() for x in (exclude_usernames or []) if x and x.strip()]
    exclude_clause = f"Do NOT include any of these already-found athletes: {', '.join(exclude_list)}." if exclude_list else ""

    prompt = f"""Search site:athletic.net for {limit} REAL {div_label} track & field or cross country runners competing near {section_label} whose personal record (PR) in the {target_event} is close to {user_pr_str}.

Strict rules:
1. Every athlete MUST be a real runner found on athletic.net from a school or running club near {section_label} (prioritize schools within 25 miles or the same league/section first).
2. Match athletes whose {target_event} PR is within roughly 1% to 4% of {user_pr_str} (slightly faster and slightly slower).
3. {exclude_clause}
4. Include any other event PRs you find for each athlete on Athletic.net (e.g., 800m, 1600m, 3 Mile, 5K) in "all_prs".
5. Return ONLY a valid JSON array (no markdown, no explanation) of up to {limit} objects with this exact schema:
[
  {{
    "username": "Full Athlete Name",
    "school": "High School or Club Name",
    "team": "High School or Club Name",
    "section": "{section_label}",
    "event": "{target_event}",
    "time": "4:52.18",
    "all_prs": {{"1600m": "4:52.18", "3 Mile": "16:58.4"}},
    "profile_url": "https://www.athletic.net/athlete/...",
    "reason": "1-sentence note citing their school, league/meet, and PR comparison"
  }}
]"""

    raw_list = _call_gemini_grounded_json(prompt, temperature=0.3 if exclude_list else 0.15)
    if not isinstance(raw_list, list):
        return []

    seen_lower = {x.lower() for x in exclude_list}
    cleaned = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        name = str(item.get("username") or item.get("name") or "").strip()
        if not name or name.lower() in seen_lower:
            continue
        seen_lower.add(name.lower())

        mark_str = str(item.get("time") or "").strip()
        cand_sec = _parse_sec(mark_str)
        diff_sec = round(cand_sec - target_sec, 2) if (cand_sec and target_sec) else 0.0
        school = str(item.get("school") or item.get("team") or "Local High School").strip()

        all_prs = item.get("all_prs") if isinstance(item.get("all_prs"), dict) else {}
        if mark_str and target_event in EVENT_TO_DB_COL and target_event not in all_prs:
            all_prs[target_event] = mark_str

        cleaned.append({
            "username": name,
            "school": school,
            "team": school,
            "section": str(item.get("section") or section_label).strip(),
            "event": target_event,
            "time": mark_str or user_pr_str,
            "diff": diff_sec,
            "all_prs": all_prs,
            "profile_url": str(item.get("profile_url") or "https://www.athletic.net").strip(),
            "reason": str(item.get("reason") or f"{school} runner near {section_label} ({target_event}: {mark_str}).").strip(),
        })

    if target_sec:
        cleaned.sort(key=lambda r: abs(float(r.get("diff", 999.0))))
    return cleaned[:limit]


def search_athletic_net_by_name_or_school(
    query_str: str,
    gender: str = "M",
    season_year: int = 2026,
    limit: int = 10,
) -> list[dict]:
    q = (query_str or "").strip()
    if not q:
        return []
    div_label = "Boys / Men" if gender == "M" else "Girls / Women"
    prompt = f"""Search site:athletic.net for up to {limit} real {div_label} track & field or cross country runners matching "{q}" (athlete name or high school/club roster, {season_year - 1}–{season_year} seasons).
Return ONLY a valid JSON array (no markdown) with this schema:
[
  {{
    "username": "Full Athlete Name",
    "school": "High School or Club Name",
    "team": "High School or Club Name",
    "section": "City / State Section",
    "event": "Primary Event (e.g. 1600m or 5K)",
    "time": "Best PR string",
    "all_prs": {{"1600m": "4:48.10", "5K": "16:45.0"}},
    "profile_url": "https://www.athletic.net/athlete/...",
    "reason": "1-sentence summary of their recent Athletic.net marks"
  }}
]"""
    raw_list = _call_gemini_grounded_json(prompt, temperature=0.15)
    if not isinstance(raw_list, list):
        return []

    results = []
    for item in raw_list[:limit]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("username") or "").strip()
        if not name:
            continue
        school = str(item.get("school") or item.get("team") or "Athletic.net").strip()
        results.append({
            "username": name,
            "school": school,
            "team": school,
            "section": str(item.get("section") or "Athletic.net").strip(),
            "event": str(item.get("event") or "1600m").strip(),
            "time": str(item.get("time") or "Active").strip(),
            "diff": 0.0,
            "all_prs": item.get("all_prs") if isinstance(item.get("all_prs"), dict) else {},
            "profile_url": str(item.get("profile_url") or "https://www.athletic.net").strip(),
            "reason": str(item.get("reason") or f"Athletic.net athlete ({school}).").strip(),
        })
    return results


def fetch_full_athlete_prs(athlete_name: str, school_or_team: str = "") -> dict:
    """
    Returns {"found": bool, "school": str, "prs": dict} matching app.py's AI Auto-Fill schema.
    """
    name = (athlete_name or "").strip()
    if not name:
        return {"found": False, "school": "", "prs": {}}
    prompt = f"""Search site:athletic.net for "{name}" ({school_or_team}) and extract their high school/club name and verified personal records (PRs).
Return ONLY a valid JSON object (no markdown) with this schema:
{{
  "school": "High School or Club Name",
  "prs": {{
    "1600m": "4:49.12",
    "3 Mile": "16:42.0",
    "5K": "17:15.3"
  }}
}}
Only include keys inside "prs" from: ["100m", "200m", "400m", "800m", "1200m", "1600m", "3 Mile", "5K", "Half Marathon", "Marathon"]."""
    parsed = _call_gemini_grounded_json(prompt, temperature=0.1)
    if not isinstance(parsed, dict):
        return {"found": False, "school": "", "prs": {}}
    raw_prs = parsed.get("prs") if isinstance(parsed.get("prs"), dict) else parsed
    clean_prs = {k: str(v).strip() for k, v in raw_prs.items() if k in EVENT_TO_DB_COL and str(v).strip()}
    school_found = str(parsed.get("school") or "").strip()
    return {
        "found": bool(clean_prs),
        "school": school_found,
        "prs": clean_prs,
    }


def persist_real_athletic_net_rival(conn, cur, rival_dict: dict, hash_password_fn, safe_sync_fn) -> None:
    uname = str(rival_dict.get("username") or "").strip()
    if not uname:
        return
    school = str(rival_dict.get("school") or rival_dict.get("team") or "Athletic.net").strip()
    all_prs = dict(rival_dict.get("all_prs") or {})
    ev = str(rival_dict.get("event") or "").strip()
    tm = str(rival_dict.get("time") or "").strip()
    if ev in EVENT_TO_DB_COL and tm and ev not in all_prs:
        all_prs[ev] = tm

    cur.execute("SELECT username, COALESCE(pr_locked, 0) FROM users WHERE username = ?", (uname,))
    existing = cur.fetchone()
    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M")

    if not existing:
        pw_hash = hash_password_fn(f"anet-rival-{uname}")
        cur.execute(
            """
            INSERT INTO users (username, password_hash, team, is_ai_rival, last_pr_sync, pr_locked)
            VALUES (?, ?, ?, 1, ?, 0)
            """,
            (uname, pw_hash, school, now_str),
        )
    elif int(existing[1] or 0) == 1:
        return

    for ev_key, mark_val in all_prs.items():
        col = EVENT_TO_DB_COL.get(ev_key)
        if col and mark_val:
            cur.execute(f"UPDATE users SET {col} = ? WHERE username = ?", (mark_val, uname))

    cur.execute("UPDATE users SET team = COALESCE(NULLIF(team, ''), ?), last_pr_sync = ? WHERE username = ?", (school, now_str, uname))
    try:
        conn.commit()
    except Exception:
        pass
    safe_sync_fn(conn)


def auto_sync_athlete_prs(
    conn,
    cur,
    target_username: str,
    school_hint: str = "",
    force: bool = False,
    respect_manual_lock: bool = True,
) -> dict:
    cur.execute("SELECT team, COALESCE(pr_locked, 0), COALESCE(last_pr_sync, '') FROM users WHERE username = ?", (target_username,))
    row = cur.fetchone()
    if not row:
        return {}
    team_val, pr_locked, last_sync = row[0] or school_hint, int(row[1] or 0), row[2] or ""
    if respect_manual_lock and pr_locked == 1 and not force:
        return {}
    if not force and last_sync:
        try:
            prev_dt = datetime.strptime(last_sync[:16], "%Y-%m-%d %H:%M")
            if (datetime.utcnow() - prev_dt).total_seconds() < 86400:
                return {}
        except ValueError:
            pass

    fetched = fetch_full_athlete_prs(target_username, team_val)
    prs = fetched.get("prs", {}) if fetched.get("found") else {}
    if prs:
        for ev_key, mark_val in prs.items():
            col = EVENT_TO_DB_COL.get(ev_key)
            if col and mark_val:
                cur.execute(f"UPDATE users SET {col} = ? WHERE username = ?", (mark_val, target_username))
        cur.execute(
            "UPDATE users SET last_pr_sync = ? WHERE username = ?",
            (datetime.utcnow().strftime("%Y-%m-%d %H:%M"), target_username),
        )
        try:
            conn.commit()
        except Exception:
            pass
        safe_sync_fn(conn)
    return prs
