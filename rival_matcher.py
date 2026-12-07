import re
import requests
import streamlit as st

# Map cities (lowercase) -> (Section Name, State Code, Search Query)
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
    "imperial": ("CIF San Diego Section", "CA", "CIF San Diego Section"),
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
    "ontario": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "fontana": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "ventura": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "santa barbara": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "torrance": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "fullerton": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "huntington beach": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "newport beach": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "redlands": ("CIF Southern Section", "CA", "CIF Southern Section"),
    "thousand oaks": ("CIF Southern Section", "CA", "CIF Southern Section"),

    # CIF Sac-Joaquin Section (CA)
    "sacramento": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "roseville": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "folsom": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "elk grove": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "modesto": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "stockton": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "davis": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "rocklin": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),
    "vacaville": ("CIF Sac-Joaquin Section", "CA", "CIF Sac-Joaquin Section"),

    # CIF Central Coast Section (CA)
    "san jose": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),
    "sunnyvale": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),
    "mountain view": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),
    "palo alto": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),
    "santa cruz": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),
    "salinas": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),
    "san mateo": ("CIF Central Coast Section", "CA", "CIF Central Coast Section"),

    # CIF North Coast Section (CA)
    "oakland": ("CIF North Coast Section", "CA", "CIF North Coast Section"),
    "berkeley": ("CIF North Coast Section", "CA", "CIF North Coast Section"),
    "fremont": ("CIF North Coast Section", "CA", "CIF North Coast Section"),
    "walnut creek": ("CIF North Coast Section", "CA", "CIF North Coast Section"),
    "santa rosa": ("CIF North Coast Section", "CA", "CIF North Coast Section"),
    "dublin": ("CIF North Coast Section", "CA", "CIF North Coast Section"),
    "pleasanton": ("CIF North Coast Section", "CA", "CIF North Coast Section"),

    # CIF Central Section & Northern Section (CA)
    "fresno": ("CIF Central Section", "CA", "CIF Central Section"),
    "clovis": ("CIF Central Section", "CA", "CIF Central Section"),
    "bakersfield": ("CIF Central Section", "CA", "CIF Central Section"),
    "visalia": ("CIF Central Section", "CA", "CIF Central Section"),
    "redding": ("CIF Northern Section", "CA", "CIF Northern Section"),
    "chico": ("CIF Northern Section", "CA", "CIF Northern Section"),
    "san francisco": ("CIF San Francisco Section", "CA", "CIF San Francisco"),

    # Major US State Associations
    "phoenix": ("AIA (Arizona)", "AZ", "Arizona High School"),
    "scottsdale": ("AIA (Arizona)", "AZ", "Arizona High School"),
    "tucson": ("AIA (Arizona)", "AZ", "Arizona High School"),
    "seattle": ("WIAA (Washington)", "WA", "Washington High School"),
    "bellevue": ("WIAA (Washington)", "WA", "Washington High School"),
    "spokane": ("WIAA (Washington)", "WA", "Washington High School"),
    "portland": ("OSAA (Oregon)", "OR", "Oregon High School"),
    "eugene": ("OSAA (Oregon)", "OR", "Oregon High School"),
    "beaverton": ("OSAA (Oregon)", "OR", "Oregon High School"),
    "austin": ("UIL (Texas)", "TX", "Texas High School"),
    "houston": ("UIL (Texas)", "TX", "Texas High School"),
    "dallas": ("UIL (Texas)", "TX", "Texas High School"),
    "san antonio": ("UIL (Texas)", "TX", "Texas High School"),
    "denver": ("CHSAA (Colorado)", "CO", "Colorado High School"),
    "boulder": ("CHSAA (Colorado)", "CO", "Colorado High School"),
    "colorado springs": ("CHSAA (Colorado)", "CO", "Colorado High School"),
    "chicago": ("IHSA (Illinois)", "IL", "Illinois High School"),
    "naperville": ("IHSA (Illinois)", "IL", "Illinois High School"),
    "new york": ("NYSPHSAA / PSAL (New York)", "NY", "New York High School"),
    "miami": ("FHSAA (Florida)", "FL", "Florida High School"),
    "orlando": ("FHSAA (Florida)", "FL", "Florida High School"),
    "tampa": ("FHSAA (Florida)", "FL", "Florida High School"),
}

EVENT_ALIASES: dict[str, list[str]] = {
    "100m": ["100m", "100 meters"],
    "200m": ["200m", "200 meters"],
    "400m": ["400m", "400 meters"],
    "800m": ["800m", "800 meters"],
    "1600m": ["1600m", "1600 meters", "1 mile", "mile"],
    "3200m": ["3200m", "3200 meters", "2 mile", "2 miles"],
    "5000m (XC / Track)": ["5000m", "5,000m", "5k", "3 miles", "3 mile"],
}


def time_str_to_seconds(time_str: str) -> float | None:
    """Convert '4:32.15', '16:45.2', or '51.40' to total seconds."""
    cleaned = re.sub(r"[^\d:.]", "", time_str.strip())
    if not cleaned:
        return None
    parts = cleaned.split(":")
    try:
        if len(parts) == 1:
            return float(parts[0])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        return None
    return None


def seconds_to_time_str(seconds: float) -> str:
    """Format seconds back into MM:SS.xx or SS.xx."""
    if seconds < 60:
        return f"{seconds:.2f}"
    mins = int(seconds // 60)
    rem = seconds - (mins * 60)
    return f"{mins}:{rem:05.2f}"


def resolve_section_from_city(city_input: str) -> tuple[str, str]:
    """Return (Section Name, Athletic.net search query) from a user's city."""
    key = city_input.strip().lower()
    if key in CITY_TO_SECTION:
        sec_name, _, query_str = CITY_TO_SECTION[key]
        return sec_name, query_str
    clean_city = city_input.strip().title()
    return f"{clean_city} Area", f"{clean_city} High School"


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_section_team_ids(section_query: str) -> list[int]:
    """Look up public Athletic.net team IDs matching the user's section/city."""
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    try:
        resp = requests.get(
            "https://www.athletic.net/api/v1/AutoComplete/search",
            params={"q": section_query, "fq": "t:t"},
            headers=headers,
            timeout=8,
        )
        if not resp.ok:
            return []
        docs = resp.json().get("response", {}).get("docs", [])
        return [int(doc["id_l"]) for doc in docs if doc.get("type") == "Team" and doc.get("id_l")][:12]
    except Exception:
        return []


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_team_season_bests(team_id: int, season_year: int, sport: str) -> list[dict]:
    """Pull public season bests for one Athletic.net team ('tf' or 'xc')."""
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


def find_athletic_net_rival(
    user_city: str,
    event_label: str,
    user_pr_str: str,
    gender: str = "M",
    season_year: int = 2026,
    max_diff_seconds: float = 15.0,
) -> dict | None:
    """
    Search public Athletic.net season bests in the user's section across Track & Field
    and Cross Country, returning the real athlete whose mark is closest to user_pr_str.
    """
    user_secs = time_str_to_seconds(user_pr_str)
    if user_secs is None:
        return None

    section_name, section_query = resolve_section_from_city(user_city)
    team_ids = fetch_section_team_ids(section_query)

    # Also query the city directly if section query returned few teams
    city_team_ids = fetch_section_team_ids(f"{user_city.strip()} High School")
    combined_team_ids = list(dict.fromkeys(team_ids + city_team_ids))[:15]

    if not combined_team_ids:
        return None

    allowed_events = set(EVENT_ALIASES.get(event_label, [event_label.lower()]))
    sports_to_check = ["xc", "tf"] if "5000m" in event_label else ["tf", "xc"]
    candidates: list[dict] = []

    for team_id in combined_team_ids:
        for sport in sports_to_check:
            entries = fetch_team_season_bests(team_id, season_year, sport)
            for entry in entries:
                raw_event = str(entry.get("EventName", "")).strip().lower()
                if raw_event not in allowed_events:
                    continue
                if str(entry.get("Gender", "")).strip().upper() != gender.upper():
                    continue

                mark_str = str(entry.get("Result", "")).strip()
                mark_secs = time_str_to_seconds(mark_str)
                if mark_secs is None:
                    continue

                diff = abs(mark_secs - user_secs)
                if diff <= max_diff_seconds:
                    athlete_id = entry.get("AthleteID")
                    sport_slug = "cross-country" if sport == "xc" else "track-and-field"
                    full_name = f"{entry.get('FirstName', '')} {entry.get('LastName', '')}".strip()
                    if not full_name:
                        continue

                    candidates.append(
                        {
                            "name": full_name,
                            "school": entry.get("SchoolName", "Section High School"),
                            "section": section_name,
                            "event": entry.get("EventName", event_label),
                            "time": mark_str,
                            "seconds": mark_secs,
                            "diff": diff,
                            "athlete_id": athlete_id,
                            "profile_url": f"https://www.athletic.net/athlete/{athlete_id}/{sport_slug}/",
                        }
                    )

    if not candidates:
        return None

    non_self = [c for c in candidates if c["diff"] > 0.01] or candidates
    best_match = min(non_self, key=lambda c: c["diff"])
    return best_match


def render_rival_finder_section() -> None:
    """Render the local Athletic.net rival finder UI in Streamlit (no AI references)."""
    st.subheader("Find Your Local Rival")
    st.caption(
        "Enter your city and personal record to match with a real Athletic.net runner in your section with a close time."
    )

    col1, col2 = st.columns(2)
    with col1:
        user_city = st.text_input(
            "What city do you live in?",
            placeholder="e.g., Ramona, San Diego, Irvine, Austin",
            key="rival_user_city",
        )
        gender = st.selectbox(
            "Division",
            ["M", "F"],
            format_func=lambda g: "Boys / Men" if g == "M" else "Girls / Women",
            key="rival_gender",
        )
    with col2:
        event_label = st.selectbox(
            "Event",
            list(EVENT_ALIASES.keys()),
            index=4,  # Defaults to 1600m
            key="rival_event",
        )
        user_pr = st.text_input(
            "Your Personal Record (PR)",
            placeholder="e.g., 4:38.50 or 16:52.0",
            key="rival_user_pr",
        )

    if st.button("Find My Rival", type="primary", key="find_rival_btn"):
        if not user_city.strip() or not user_pr.strip():
            st.warning("Enter both your city and your PR to find a runner in your section.")
            return

        user_secs = time_str_to_seconds(user_pr)
        if user_secs is None:
            st.warning("Enter a valid race time (for example: 51.40, 2:02.5, or 4:38.50).")
            return

        section_name, _ = resolve_section_from_city(user_city)
        with st.spinner(f"Searching Athletic.net results in {section_name}..."):
            rival = find_athletic_net_rival(
                user_city=user_city,
                event_label=event_label,
                user_pr_str=user_pr,
                gender=gender,
            )

        if rival:
            gap = f"{rival['diff']:.2f}s"
            direction = "faster" if rival["seconds"] < user_secs else "behind"
            st.success(f"Matched in **{rival['section']}**")
            st.markdown(
                f"""
                **Rival:** [{rival['name']}]({rival['profile_url']}) ({rival['school']})  
                **{rival['event']} Season Best:** `{rival['time']}` ({gap} {direction} than your `{user_pr}`)  
                **Section:** {rival['section']}
                """
            )
            st.session_state["selected_rival"] = rival
        else:
            st.info(
                f"No close match found within 15 seconds in {section_name} for {event_label}. "
                "Check your city spelling or try another event."
            )
