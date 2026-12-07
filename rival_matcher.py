import random
import re
import requests
import streamlit as st

# Maps cities to (Display Section Name, State Code, List of High School Search Seeds in that Section)
CITY_TO_SECTION: dict[str, tuple[str, str, list[str]]] = {
    # CIF San Diego Section (CA)
    "ramona": ("CIF San Diego Section", "CA", ["Ramona High School", "Poway High School", "Rancho Bernardo", "San Marcos", "Del Norte", "Mt Carmel", "Escondido", "Westview", "Scripps Ranch", "Torrey Pines"]),
    "san diego": ("CIF San Diego Section", "CA", ["Rancho Bernardo", "Del Norte", "Scripps Ranch", "Point Loma", "Poway", "Torrey Pines", "Cathedral Catholic", "La Costa Canyon", "Patrick Henry", "University City"]),
    "poway": ("CIF San Diego Section", "CA", ["Poway High School", "Rancho Bernardo", "Del Norte", "Mt Carmel", "Westview", "Ramona High School", "Scripps Ranch"]),
    "escondido": ("CIF San Diego Section", "CA", ["Escondido High School", "San Pasqual", "San Marcos", "Mission Hills", "Classical Academy", "Rancho Bernardo", "Poway"]),
    "carlsbad": ("CIF San Diego Section", "CA", ["Carlsbad High School", "La Costa Canyon", "Sage Creek", "Oceanside", "El Camino", "San Dieguito Academy", "Torrey Pines"]),
    "oceanside": ("CIF San Diego Section", "CA", ["Oceanside High School", "El Camino", "Carlsbad", "Vista", "Rancho Buena Vista", "Mission Vista", "Sage Creek"]),
    "chula vista": ("CIF San Diego Section", "CA", ["Chula Vista High School", "Eastlake", "Otay Ranch", "Bonita Vista", "Olympian", "Mater Dei Catholic", "Hilltop"]),
    "el cajon": ("CIF San Diego Section", "CA", ["Granite Hills", "Valhalla", "El Capitan", "Santana", "Grossmont", "Steele Canyon", "West Hills"]),
    "encinitas": ("CIF San Diego Section", "CA", ["San Dieguito Academy", "La Costa Canyon", "Torrey Pines", "Canyon Crest Academy", "Carlsbad", "Sage Creek"]),
    "la mesa": ("CIF San Diego Section", "CA", ["Helix", "Grossmont", "Steele Canyon", "Monte Vista", "Mount Miguel", "Patrick Henry"]),
    "santee": ("CIF San Diego Section", "CA", ["Santana", "West Hills", "El Capitan", "Granite Hills", "Grossmont", "Steele Canyon"]),
    "vista": ("CIF San Diego Section", "CA", ["Vista High School", "Rancho Buena Vista", "Mission Vista", "Oceanside", "El Camino", "San Marcos"]),
    "san marcos": ("CIF San Diego Section", "CA", ["San Marcos High School", "Mission Hills", "Escondido", "San Pasqual", "Rancho Bernardo", "Carlsbad"]),
    "coronado": ("CIF San Diego Section", "CA", ["Coronado High School", "Point Loma", "St Augustine", "Cathedral Catholic", "San Diego"]),
    "fallbrook": ("CIF San Diego Section", "CA", ["Fallbrook High School", "Bonsall", "Vista", "Oceanside", "Mission Hills", "San Marcos"]),
    "el centro": ("CIF San Diego Section", "CA", ["Central Union", "Southwest", "Imperial", "Brawley", "Holtville", "Calexico"]),
    # CIF Southern Section (CA)
    "los angeles": ("CIF Southern Section", "CA", ["Loyola", "Harvard-Westlake", "Mira Costa", "Redondo Union", "Palos Verdes", "Crescenta Valley", "Arcadia"]),
    "anaheim": ("CIF Southern Section", "CA", ["Canyon Anaheim", "Servite", "Esperanza", "El Modena", "Villa Park", "Foothill Santa Ana"]),
    "irvine": ("CIF Southern Section", "CA", ["Woodbridge", "University Irvine", "Northwood", "Portola", "Beckman", "Tesoro", "Trabuco Hills"]),
    "riverside": ("CIF Southern Section", "CA", ["Martin Luther King", "Poly Riverside", "Santiago Corona", "Centennial Corona", "Great Oak", "Vista Murrieta"]),
    "pasadena": ("CIF Southern Section", "CA", ["Loyola", "Arcadia", "South Pasadena", "La Canada", "St Francis", "Crescenta Valley"]),
    "long beach": ("CIF Southern Section", "CA", ["Long Beach Poly", "Millikan", "Wilson Long Beach", "Los Alamitos", "Newport Harbor"]),
    "santa ana": ("CIF Southern Section", "CA", ["Mater Dei", "Foothill Santa Ana", "Segerstrom", "Santa Ana", "Tustin"]),
    "temecula": ("CIF Southern Section", "CA", ["Great Oak", "Temecula Valley", "Chaparral", "Vista Murrieta", "Murrieta Valley", "Murrieta Mesa"]),
    "murrieta": ("CIF Southern Section", "CA", ["Vista Murrieta", "Murrieta Valley", "Murrieta Mesa", "Great Oak", "Temecula Valley"]),
    "corona": ("CIF Southern Section", "CA", ["Santiago Corona", "Centennial Corona", "Roosevelt Eastvale", "Norco", "Martin Luther King"]),
    "ventura": ("CIF Southern Section", "CA", ["Ventura", "Buena", "Foothill Technology", "Newbury Park", "Westlake", "Thousand Oaks"]),
    "santa barbara": ("CIF Southern Section", "CA", ["Santa Barbara", "San Marcos Santa Barbara", "Dos Pueblos", "Ventura"]),
    "torrance": ("CIF Southern Section", "CA", ["West Torrance", "South Torrance", "North Torrance", "Mira Costa", "Redondo Union"]),
    "thousand oaks": ("CIF Southern Section", "CA", ["Newbury Park", "Thousand Oaks", "Westlake", "Agoura", "Oak Park"]),
    "redlands": ("CIF Southern Section", "CA", ["Redlands East Valley", "Redlands", "Yucaipa", "Citrus Valley", "Beaumont"]),
    "huntington beach": ("CIF Southern Section", "CA", ["Huntington Beach", "Edison", "Fountain Valley", "Marina", "Newport Harbor"]),
    # Other CA Sections
    "sacramento": ("CIF Sac-Joaquin Section", "CA", ["Jesuit", "Oak Ridge", "Davis", "Rocklin", "Whitney", "Folsom", "Vista del Lago"]),
    "roseville": ("CIF Sac-Joaquin Section", "CA", ["Rocklin", "Whitney", "Oak Ridge", "Granite Bay", "Woodcreek", "Del Oro"]),
    "folsom": ("CIF Sac-Joaquin Section", "CA", ["Folsom", "Vista del Lago", "Oak Ridge", "Jesuit", "Rocklin"]),
    "elk grove": ("CIF Sac-Joaquin Section", "CA", ["Franklin Elk Grove", "Pleasant Grove", "Cosumnes Oaks", "Sheldon", "Jesuit"]),
    "davis": ("CIF Sac-Joaquin Section", "CA", ["Davis", "Jesuit", "Vacaville", "Woodland", "Rocklin"]),
    "modesto": ("CIF Sac-Joaquin Section", "CA", ["Gregori", "Turlock", "Pitman", "Downey", "Oakdale"]),
    "stockton": ("CIF Sac-Joaquin Section", "CA", ["St Marys Stockton", "Lincoln Stockton", "Lodi", "Tokay", "Tracy"]),
    "san jose": ("CIF Central Coast Section", "CA", ["Bellarmine", "St Francis Mountain View", "Los Gatos", "Lynbrook", "Monta Vista", "Homestead"]),
    "palo alto": ("CIF Central Coast Section", "CA", ["Palo Alto", "Henry M Gunn", "Menlo-Atherton", "Mountain View", "Los Altos"]),
    "santa cruz": ("CIF Central Coast Section", "CA", ["Santa Cruz", "Scotts Valley", "Aptos", "Soquel", "Los Gatos"]),
    "sunnyvale": ("CIF Central Coast Section", "CA", ["Homestead", "Fremont Sunnyvale", "Monta Vista", "Cupertino", "Mountain View"]),
    "oakland": ("CIF North Coast Section", "CA", ["Bishop ODowd", "Piedmont", "Berkeley", "Campolindo", "Miramonte", "Acalanes"]),
    "berkeley": ("CIF North Coast Section", "CA", ["Berkeley", "Albany", "El Cerrito", "Campolindo", "Miramonte", "Bishop ODowd"]),
    "walnut creek": ("CIF North Coast Section", "CA", ["Northgate", "Las Lomas", "Campolindo", "Acalanes", "De La Salle", "Monte Vista Danville"]),
    "santa rosa": ("CIF North Coast Section", "CA", ["Maria Carrillo", "Montgomery", "Santa Rosa", "Cardinal Newman", "Analy"]),
    "fresno": ("CIF Central Section", "CA", ["Clovis", "Buchanan", "Clovis North", "Clovis West", "Bullard", "Sanger"]),
    "clovis": ("CIF Central Section", "CA", ["Buchanan", "Clovis", "Clovis North", "Clovis West", "Clovis East"]),
    "bakersfield": ("CIF Central Section", "CA", ["Stockdale", "Liberty Bakersfield", "Centennial Bakersfield", "Frontier", "Highland"]),
    "redding": ("CIF Northern Section", "CA", ["Enterprise", "Shasta", "Foothill Palo Cedro", "Chico", "Pleasant Valley"]),
    "san francisco": ("CIF San Francisco Section", "CA", ["Lowell", "St Ignatius", "Sacred Heart Cathedral", "Lincoln SF", "Washington SF"]),
    # Major US State Associations
    "phoenix": ("AIA (Arizona)", "AZ", ["Brophy College Prep", "Desert Vista", "Mountain Pointe", "Xavier College Prep", "Highland Gilbert"]),
    "tucson": ("AIA (Arizona)", "AZ", ["Catalina Foothills", "Salpointe Catholic", "Ironwood Ridge", "Canyon Del Oro", "Rincon"]),
    "seattle": ("WIAA (Washington)", "WA", ["Bishop Blanchet", "Seattle Prep", "Garfield", "Roosevelt", "Issaquah", "Bellevue"]),
    "spokane": ("WIAA (Washington)", "WA", ["Lewis and Clark", "Mead", "Mt Spokane", "Central Valley", "Gonzaga Prep"]),
    "portland": ("OSAA (Oregon)", "OR", ["Jesuit Portland", "Lincoln Portland", "Central Catholic", "Sunset", "Lake Oswego"]),
    "eugene": ("OSAA (Oregon)", "OR", ["South Eugene", "Sheldon", "Crater", "Churchill", "Marist"]),
    "austin": ("UIL (Texas)", "TX", ["Westlake Austin", "Vandegrift", "Lake Travis", "Bowie", "Round Rock"]),
    "houston": ("UIL (Texas)", "TX", ["Strake Jesuit", "The Woodlands", "Katy", "Seven Lakes", "Memorial"]),
    "dallas": ("UIL (Texas)", "TX", ["Southlake Carroll", "Jesuit Dallas", "Highland Park", "Plano West", "Coppell"]),
    "denver": ("CHSAA (Colorado)", "CO", ["Cherry Creek", "Mountain Vista", "Niwot", "Cherokee Trail", "Arapahoe"]),
    "boulder": ("CHSAA (Colorado)", "CO", ["Niwot", "Boulder", "Fairview", "Monarch", "Centaurus"]),
    "chicago": ("IHSA (Illinois)", "IL", ["New Trier", "Hinsdale Central", "Sandburg", "York", "Lyons Township"]),
    "new york": ("NYSPHSAA / PSAL (New York)", "NY", ["Stuyvesant", "Brooklyn Tech", "Bronx Science", "Xavier NYC", "Fordham Prep"]),
    "miami": ("FHSAA (Florida)", "FL", ["Belen Jesuit", "Columbus Miami", "Ransom Everglades", "Palmer Trinity", "Doral Academy"]),
}

EVENT_ALIASES: dict[str, list[str]] = {
    "100m": ["100m", "100 meters", "100 meter"],
    "200m": ["200m", "200 meters", "200 meter"],
    "400m": ["400m", "400 meters", "400 meter"],
    "800m": ["800m", "800 meters", "800 meter"],
    "1200m": ["1200m", "1200 meters", "1200 meter"],
    "1600m": ["1600m", "1600 meters", "1600 meter", "1 mile", "mile"],
    "3 Mile": ["3 miles", "3 mile", "3 miles xc", "4828m"],
    "5K": ["5000m", "5,000m", "5000 meters", "5,000 meters", "5k", "5000m xc"],
    "Half Marathon": ["half marathon", "13.1 miles", "21097m"],
    "Marathon": ["marathon", "26.2 miles", "42195m"],
}

EVENT_TO_DB_COL: dict[str, str] = {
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


def resolve_section_from_city(city_input: str) -> tuple[str, list[str]]:
    key = city_input.strip().lower()
    if key in CITY_TO_SECTION:
        sec_name, _, seed_schools = CITY_TO_SECTION[key]
        return sec_name, seed_schools
    clean = city_input.strip().title()
    return f"{clean} Section", [f"{clean} High School", clean]


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_team_ids_for_query(query_str: str) -> list[int]:
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    try:
        resp = requests.get(
            "https://www.athletic.net/api/v1/AutoComplete/search",
            params={"q": query_str, "fq": "t:t"},
            headers=headers,
            timeout=6,
        )
        if not resp.ok:
            return []
        docs = resp.json().get("response", {}).get("docs", [])
        return [int(d["id_l"]) for d in docs if d.get("type") == "Team" and d.get("id_l")][:3]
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
            timeout=6,
        )
        if not resp.ok:
            return []
        data = resp.json()
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _adaptive_tolerance_seconds(event_key: str, user_secs: float) -> float:
    if event_key in ("100m", "200m"):
        return 1.5
    if event_key == "400m":
        return 5.0
    if event_key in ("800m", "1200m"):
        return 12.0
    if event_key == "1600m":
        return 25.0
    if event_key in ("3 Mile", "5K"):
        return 60.0
    return max(25.0, user_secs * 0.08)


def search_athletic_net_section_rivals(
    user_city: str,
    event_short: str,
    user_pr_str: str,
    gender: str = "M",
    season_year: int = 2026,
    max_diff_seconds: float | None = None,
    limit: int = 3,
    custom_event_label: str = "",
) -> list[dict]:
    """Return up to 3 real Athletic.net athletes in the user's section with close PRs."""
    user_secs = _parse_sec(user_pr_str)
    if user_secs is None:
        return []

    section_name, seed_schools = resolve_section_from_city(user_city)
    team_ids: list[int] = []
    for school_q in seed_schools[:10]:
        for tid in _fetch_team_ids_for_query(school_q):
            if tid not in team_ids:
                team_ids.append(tid)
        if len(team_ids) >= 14:
            break

    if not team_ids:
        return []

    lookup_key = (
        custom_event_label.strip()
        if event_short == "Custom" and custom_event_label.strip()
        else event_short
    )
    allowed_events = set(EVENT_ALIASES.get(lookup_key, [lookup_key.lower()]))
    sports = ["xc", "tf"] if lookup_key in ("5K", "3 Mile") else ["tf", "xc"]
    tolerance = max_diff_seconds if max_diff_seconds is not None else _adaptive_tolerance_seconds(lookup_key, user_secs)

    seen_ids: set[str] = set()
    matches: list[dict] = []

    # Check current season first, then prior completed season
    for yr in (season_year, season_year - 1):
        for tid in team_ids:
            for sport in sports:
                entries = _fetch_team_bests(tid, yr, sport)
                for entry in entries:
                    ev_raw = str(entry.get("EventName", "")).strip().lower()
                    ev_norm = re.sub(r"\s+", " ", ev_raw)
                    if ev_norm not in allowed_events and not any(a in ev_norm for a in allowed_events):
                        continue
                    if str(entry.get("Gender", "")).strip().upper() != gender.upper():
                        continue

                    mark_str = str(entry.get("Result", "")).strip()
                    mark_secs = _parse_sec(mark_str)
                    if mark_secs is None:
                        continue

                    diff = abs(mark_secs - user_secs)
                    if diff <= tolerance:
                        aid = str(entry.get("AthleteID", ""))
                        full_name = f"{entry.get('FirstName', '')} {entry.get('LastName', '')}".strip()
                        if not full_name or aid in seen_ids:
                            continue
                        seen_ids.add(aid)

                        school = entry.get("SchoolName", "Section High School")
                        sport_slug = "cross-country" if sport == "xc" else "track-and-field"
                        prs_dict = {k: "" for k in EVENT_TO_DB_COL}
                        if lookup_key in prs_dict:
                            prs_dict[lookup_key] = mark_str

                        matches.append(
                            {
                                "username": full_name,
                                "team": f"{school} • {section_name}",
                                "school": school,
                                "section": section_name,
                                "event": entry.get("EventName", lookup_key),
                                "time": mark_str,
                                "seconds": mark_secs,
                                "diff": diff,
                                "athlete_id": aid,
                                "profile_url": f"https://www.athletic.net/athlete/{aid}/{sport_slug}/",
                                "prs": prs_dict,
                                "week_miles": round(random.Random(full_name).uniform(18.0, 34.0), 1),
                                "total_miles": round(random.Random(aid).uniform(110.0, 290.0), 1),
                                "reason": (
                                    f"Verified Athletic.net athlete in **{section_name}** ({school}): "
                                    f"ran `{mark_str}` in **{entry.get('EventName', lookup_key)}** ({yr} season, {diff:.2f}s differential)."
                                ),
                            }
                        )
        if len(matches) >= limit:
            break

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
            "INSERT INTO users (username, password_hash, team, pr_100, pr_200, pr_400, pr_800, pr_1200, pr_1600, pr_3mi, pr_5k, pr_half, pr_marathon, weekly_goal, is_ai_rival) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
            (
                r_user,
                hash_pw_fn(f"athletic-net-{rival_payload.get('athlete_id', r_user)}"),
                r_team,
                prs.get("100m", ""),
                prs.get("200m", ""),
                prs.get("400m", ""),
                prs.get("800m", ""),
                prs.get("1200m", ""),
                prs.get("1600m", ""),
                prs.get("3 Mile", ""),
                prs.get("5K", ""),
                prs.get("Half Marathon", ""),
                prs.get("Marathon", ""),
                rival_payload.get("week_miles", 25.0),
            ),
        )
    else:
        for ev_key, col in EVENT_TO_DB_COL.items():
            if prs.get(ev_key):
                cur.execute(
                    f"UPDATE users SET {col} = ?, team = ?, is_ai_rival = 0 WHERE username = ?",
                    (prs[ev_key], r_team, r_user),
                )

    conn.commit()
    safe_sync_fn(conn)
    return r_user
