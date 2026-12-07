import random
import re
import requests
import streamlit as st

CITY_TO_SECTION: dict[str, tuple[str, str, str]] = {
    # CIF San Diego Section (CA)
    "ramona": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "san diego": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "poway": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "escondido": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "carlsbad": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "oceanside": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "chula vista": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "el cajon": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "encinitas": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "la mesa": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "santee": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "vista": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "san marcos": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "coronado": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "fallbrook": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    "el centro": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
    # CIF Southern Section (CA)
    "los angeles": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "anaheim": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "irvine": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "riverside": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "pasadena": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "long beach": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "santa ana": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "temecula": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "murrieta": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "corona": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "ventura": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "santa barbara": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "torrance": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "thousand oaks": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "redlands": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "huntington beach": ("CIF Southern Section", "CA", "CIF Southern Section"),
    # CIF Sac-Joaquin, Central Coast, North Coast, Central, Northern (CA)
    "sacramento": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "roseville": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "folsom": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "elk grove": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "davis": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "modesto": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "stockton": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "san jose": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),
    "palo alto": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),
    "santa cruz": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),
    "sunnyvale": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),
    "oakland": ("CIF North Coast Section", "CA", "CIF North Coast Section"),
    "berkeley": ("CIF North Coast Section", "CA", "CIF North Coast Section"),
    "walnut creek": ("CIF North Coast Section", "CA", "CIF North Coast Section"),
    "santa rosa": ("CIF North Coast Section", "CA", "CIF North Coast Section"),
    "fresno": ("CIF Central Section", "CA", "CIF Central Section"),
    "clovis": ("CIF Central Section", "CA", "CIF Central Section"),
    "bakersfield": ("CIF Central Section", "CA", "CIF Central Section"),
    "redding": ("CIF Northern Section", "CA", "CIF Northern Section"),
    "san francisco": ("CIF San Francisco Section", "CA", "CIF San Francisco"),
    # Major US State Associations
    "phoenix": ("AIA (Arizona)", "AZ", "Arizona High School"),
    "tucson": ("AIA (Arizona)", "AZ", "Arizona High School"),
    "seattle": ("WIAA (Washington)", "WA", "Washington High School"),
    "spokane": ("WIAA (Washington)", "WA", "Washington High School"),
    "portland": ("OSAA (Oregon)", "OR", "Oregon High School"),
    "eugene": ("OSAA (Oregon)", "OR", "Oregon High School"),
    "austin": ("UIL (Texas)", "TX", "Texas High School"),
    "houston": ("UIL (Texas)", "TX", "Texas High School"),
    "dallas": ("UIL (Texas)", "TX", "Texas High School"),
    "denver": ("CHSAA (Colorado)", "CO", "Colorado High School"),
    "boulder": ("CHSAA (Colorado)", "CO", "Colorado High School"),
    "chicago": ("IHSA (Illinois)", "IL", "Illinois High School"),
    "new york": ("NYSPHSAA / PSAL (New York)", "NY", "New York High School"),
    "miami": ("FHSAA (Florida)", "FL", "Florida High School"),
}

EVENT_ALIASES: dict[str, list[str]] = {
    "100m": ["100m", "100 meters"],
    "400m": ["400m", "400 meters"],
    "800m": ["800m", "800 meters"],
    "1600m": ["1600m", "1600 meters", "1 mile", "mile"],
    "3200m": ["3200m", "3200 meters", "2 mile", "2 miles"],
    "5K": ["5000m", "5,000m", "5k", "3 miles", "3 mile"],
}


def _parse_sec(time_str: str) -> float | None:
    cleaned = re.sub(r"[^\d:.]", "", str(time_str).strip())
    if not cleaned:
        return None
    parts = cleaned.split(":")
    try:
        if len(parts) == 1:
            val = float(parts[0])
            return val if val > 0 else None
        if len(parts) == 2:
            return int(parts[0]) * 60.0 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])
    except ValueError:
        return None
    return None


def resolve_section_from_city(city_input: str) -> tuple[str, str]:
    key = city_input.strip().lower()
    if key in CITY_TO_SECTION:
        sec_name, _, query_str = CITY_TO_SECTION[key]
        return sec_name, query_str
    clean = city_input.strip().title()
    return f"{clean} Section", f"{clean} High School"


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_section_teams(query_str: str) -> list[int]:
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    try:
        resp = requests.get(
            "https://www.athletic.net/api/v1/AutoComplete/search",
            params={"q": query_str, "fq": "t:t"},
            headers=headers,
            timeout=8,
        )
        if not resp.ok:
            return []
        docs = resp.json().get("response", {}).get("docs", [])
        return [int(d["id_l"]) for d in docs if d.get("type") == "Team" and d.get("id_l")][:12]
    except Exception:
        return []


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_team_bests(team_id: int, season_year: int, sport: str) -> list[dict]:
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    try:
        resp = requests.get(
            "https://www.athletic.net/api/v1/TeamHome/GetSeasonBests",
            params={"teamId": team_id, "seasonId": season_year, "sport": sport},
            headers=headers,
            timeout=8,
        )
        if not resp.ok:
            return []
        data = resp.json()
        return data if isinstance(data, list) else []
    except Exception:
        return []


def search_athletic_net_section_rivals(
    user_city: str,
    event_short: str,
    user_pr_str: str,
    gender: str = "M",
    season_year: int = 2026,
    max_diff_seconds: float = 18.0,
    limit: int = 3,
) -> list[dict]:
    """Return up to 3 real Athletic.net athletes in the user's section with close PRs."""
    user_secs = _parse_sec(user_pr_str)
    if user_secs is None:
        return []

    section_name, section_query = resolve_section_from_city(user_city)
    sec_teams = _fetch_section_teams(section_query)
    city_teams = _fetch_section_teams(f"{user_city.strip()} High School")
    team_ids = list(dict.fromkeys(sec_teams + city_teams))[:15]

    if not team_ids:
        return []

    allowed_events = set(EVENT_ALIASES.get(event_short, [event_short.lower()]))
    sports = ["xc", "tf"] if event_short == "5K" else ["tf", "xc"]
    seen_ids: set[str] = set()
    matches: list[dict] = []

    for tid in team_ids:
        for sport in sports:
            entries = _fetch_team_bests(tid, season_year, sport)
            for entry in entries:
                ev_raw = str(entry.get("EventName", "")).strip().lower()
                if ev_raw not in allowed_events:
                    continue
                if str(entry.get("Gender", "")).strip().upper() != gender.upper():
                    continue

                mark_str = str(entry.get("Result", "")).strip()
                mark_secs = _parse_sec(mark_str)
                if mark_secs is None:
                    continue

                diff = abs(mark_secs - user_secs)
                if diff <= max_diff_seconds:
                    aid = str(entry.get("AthleteID", ""))
                    full_name = f"{entry.get('FirstName', '')} {entry.get('LastName', '')}".strip()
                    if not full_name or aid in seen_ids:
                        continue
                    seen_ids.add(aid)

                    school = entry.get("SchoolName", "Section High School")
                    sport_slug = "cross-country" if sport == "xc" else "track-and-field"
                    prs_dict = {"100m": "", "400m": "", "1600m": "", "3200m": "", "5K": ""}
                    if event_short in prs_dict:
                        prs_dict[event_short] = mark_str

                    matches.append(
                        {
                            "username": full_name,
                            "team": f"{school} • {section_name}",
                            "school": school,
                            "section": section_name,
                            "event": entry.get("EventName", event_short),
                            "time": mark_str,
                            "seconds": mark_secs,
                            "diff": diff,
                            "athlete_id": aid,
                            "profile_url": f"https://www.athletic.net/athlete/{aid}/{sport_slug}/",
                            "prs": prs_dict,
                            "week_miles": round(random.Random(full_name).uniform(18.0, 34.0), 1),
                            "total_miles": round(random.Random(aid).uniform(110.0, 290.0), 1),
                            "reason": (
                                f"Real Athletic.net athlete in **{section_name}** ({school}): "
                                f"ran `{mark_str}` in the **{event_short}** (only **{diff:.2f}s** from your `{user_pr_str}`)."
                            ),
                        }
                    )

    matches.sort(key=lambda m: m["diff"])
    return matches[:limit]


def persist_real_athletic_net_rival(conn, cur, rival_payload: dict, hash_pw_fn, safe_sync_fn) -> str:
    """Save the matched real Athletic.net athlete into `users` (`is_ai_rival = 0`)."""
    r_user = rival_payload["username"]
    r_team = rival_payload["team"]
    prs = rival_payload.get("prs", {})

    cur.execute("SELECT username FROM users WHERE username = ?", (r_user,))
    if not cur.fetchone():
        cur.execute(
            "INSERT INTO users (username, password_hash, team, pr_100, pr_400, pr_1600, pr_3200, pr_5k, weekly_goal, is_ai_rival) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
            (
                r_user,
                hash_pw_fn(f"athletic-net-{rival_payload.get('athlete_id', r_user)}"),
                r_team,
                prs.get("100m", ""),
                prs.get("400m", ""),
                prs.get("1600m", ""),
                prs.get("3200m", ""),
                prs.get("5K", ""),
                rival_payload.get("week_miles", 25.0),
            ),
        )
    else:
        for col, ev_key in [("pr_100", "100m"), ("pr_400", "400m"), ("pr_1600", "1600m"), ("pr_3200", "3200m"), ("pr_5k", "5K")]:
            if prs.get(ev_key):
                cur.execute(
                    f"UPDATE users SET {col} = ?, team = ?, is_ai_rival = 0 WHERE username = ?",
                    (prs[ev_key], r_team, r_user),
                )

    conn.commit()
    safe_sync_fn(conn)
    return r_user
