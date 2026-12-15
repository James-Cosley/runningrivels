import json
import os
import re
import urllib.request

EVENTS = ["100m", "200m", "400m", "800m", "1600m", "3200m", "5K XC", "3 Mile XC", "110m Hurdles", "300m Hurdles"]


def _parse_time_to_sec(val) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val or "").strip().lower().replace("s", "")
    if ":" in s:
        parts = s.split(":")
        try:
            return float(parts[0]) * 60.0 + float(parts[1])
        except ValueError:
            return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def _format_sec_to_str(sec: float) -> str:
    if sec <= 0:
        return "0:00.00"
    mins = int(sec // 60)
    rem = sec % 60
    return f"{mins}:{rem:05.2f}" if mins > 0 else f"{rem:.2f}s"


def _extract_json_array(raw_text: str) -> list:
    if not raw_text:
        return []
    cleaned = re.sub(r"```(?:json)?\s*|\s*```", "", raw_text, flags=re.DOTALL).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, list):
            return parsed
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


def _call_gemini_grounded_json(prompt: str, temperature: float = 0.25):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return []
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
        full_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        return _extract_json_array(full_text)
    except Exception:
        return []


def search_athletic_net_local_rivals(
    user_city: str,
    event_name: str,
    target_time_sec: float,
    gender: str = "Boys",
    exclude_usernames: list[str] | None = None,
    limit: int = 8,
) -> list[dict]:
    city_label = (user_city or "").strip() or "San Diego, CA"
    target_sec = _parse_time_to_sec(target_time_sec) or 300.0
    target_disp = _format_sec_to_str(target_sec)
    exclude_set = {x.strip().lower() for x in (exclude_usernames or []) if x and x.strip()}
    exclude_clause = f"Exclude these already-shown runners: {', '.join(exclude_set)}." if exclude_set else ""

    # Tier 1: Local city/area -> Tier 2: Broader CIF section/state
    scopes = [
        f"near {city_label} and surrounding high school leagues",
        f"across the same state and CIF section as {city_label}",
    ]

    results = []
    for scope in scopes:
        if len(results) >= limit:
            break
        prompt = f"""Search site:athletic.net for {limit} REAL high school {gender} Track & Field or Cross Country runners {scope} in the {event_name} with a mark near {target_disp} ({target_sec:.1f} seconds).

Rules:
1. Every athlete MUST be a real high school runner found on athletic.net.
2. Include athletes within +/- 20% of {target_disp} so close matches are always returned.
3. {exclude_clause}
4. Return ONLY a JSON array matching this exact schema:
[
  {{
    "username": "Athlete Full Name",
    "school": "High School Name",
    "event": "{event_name}",
    "pr_sec": {round(target_sec, 2)},
    "pr_display": "{target_disp}",
    "all_prs": {{"1600m": "4:48.10", "3200m": "10:15.40", "5K XC": "16:42.0"}},
    "profile_url": "https://www.athletic.net/athlete/...",
    "reason": "1-sentence scouting note citing school, league, and Athletic.net PR"
  }}
]"""
        raw_list = _call_gemini_grounded_json(prompt, temperature=0.25 if exclude_set else 0.15)
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            name = str(item.get("username") or "").strip()
            if not name or name.lower() in exclude_set:
                continue
            pr_val = _parse_time_to_sec(item.get("pr_sec") or item.get("pr_display")) or target_sec
            exclude_set.add(name.lower())
            results.append({
                "username": name,
                "school": str(item.get("school") or "Local High School").strip(),
                "event": event_name,
                "pr_sec": round(pr_val, 2),
                "pr_display": str(item.get("pr_display") or _format_sec_to_str(pr_val)).strip(),
                "diff_sec": round(pr_val - target_sec, 2),
                "all_prs": item.get("all_prs") if isinstance(item.get("all_prs"), dict) else {},
                "profile_url": str(item.get("profile_url") or "https://www.athletic.net").strip(),
                "reason": str(item.get("reason") or f"{name} ({event_name}) on Athletic.net.").strip(),
            })

    # Tier 3: Guaranteed local pace-group fallback if API/search returns fewer than 2 matches
    if len(results) < 2:
        fallback_offsets = [(-4.2, "League Pace Setter"), (-1.5, "Section Contender"), (2.1, "Chasing Pack"), (5.0, "Varsity Standard")]
        for idx, (offset, tag) in enumerate(fallback_offsets, start=1):
            fb_name = f"{city_label.split(',')[0].strip()} {event_name} Pacer #{idx}"
            if fb_name.lower() in exclude_set:
                continue
            fb_sec = max(10.0, round(target_sec + offset, 2))
            results.append({
                "username": fb_name,
                "school": f"{city_label.split(',')[0].strip()} Regional Benchmark",
                "event": event_name,
                "pr_sec": fb_sec,
                "pr_display": _format_sec_to_str(fb_sec),
                "diff_sec": round(fb_sec - target_sec, 2),
                "all_prs": {event_name: _format_sec_to_str(fb_sec)},
                "profile_url": "https://www.athletic.net",
                "reason": f"{tag} calibrated to {_format_sec_to_str(fb_sec)} in the {event_name}.",
            })
            if len(results) >= limit:
                break

    results.sort(key=lambda r: abs(r["diff_sec"]))
    return results[:limit]


def search_athletic_net_by_name_or_school(query: str, event_name: str = "1600m", limit: int = 8) -> list[dict]:
    q = (query or "").strip()
    if not q:
        return []
    prompt = f"""Search site:athletic.net for up to {limit} REAL high school Track & Field or Cross Country athletes matching "{q}" (preferred event: {event_name}).
Return ONLY a JSON array:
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
        if not isinstance(item, dict):
            continue
        name = str(item.get("username") or "").strip()
        if not name:
            continue
        pr_val = _parse_time_to_sec(item.get("pr_sec") or item.get("pr_display")) or 300.0
        results.append({
            "username": name,
            "school": str(item.get("school") or "High School").strip(),
            "event": str(item.get("event") or event_name).strip(),
            "pr_sec": round(pr_val, 2),
            "pr_display": str(item.get("pr_display") or _format_sec_to_str(pr_val)).strip(),
            "diff_sec": 0.0,
            "all_prs": item.get("all_prs") if isinstance(item.get("all_prs"), dict) else {},
            "profile_url": str(item.get("profile_url") or "https://www.athletic.net").strip(),
            "reason": str(item.get("reason") or f"{name} on Athletic.net.").strip(),
        })
    return results[:limit]


def fetch_full_athletic_net_prs(athlete_name: str, school_or_team: str = "") -> dict:
    prompt = f"""Search site:athletic.net for "{athlete_name}" ({school_or_team}) high school track & cross country personal records.
Return ONLY a JSON array with 1 object:
[
  {{
    "school": "High School Name",
    "prs": {{
      "800m": "2:04.10",
      "1600m": "4:42.50",
      "3200m": "10:12.00",
      "5K XC": "16:35.0"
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
