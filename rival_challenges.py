try:
    from pro_plan import get_max_rivals
except Exception:
    get_max_rivals = lambda conn, u: 5

"""Rival Challenge, Handicap & Notification System for Running Rivals."""
import streamlit as st
from datetime import datetime


def ensure_challenge_tables(conn):
    """Creates tables for rival challenges, results, notifications, and profile link."""
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS rival_challenges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            challenger_username TEXT NOT NULL,
            rival_username TEXT NOT NULL,
            event_name TEXT NOT NULL,
            upcoming_race TEXT NOT NULL,
            upcoming_race_date TEXT DEFAULT '',
            challenger_baseline_sec REAL NOT NULL,
            rival_baseline_sec REAL NOT NULL,
            handicap_sec REAL NOT NULL,
            handicap_beneficiary TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            created_at TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS challenge_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            challenge_id INTEGER NOT NULL,
            race_name TEXT NOT NULL,
            race_date TEXT DEFAULT '',
            challenger_time_sec REAL NOT NULL,
            rival_time_sec REAL NOT NULL,
            adjusted_challenger_sec REAL NOT NULL,
            adjusted_rival_sec REAL NOT NULL,
            winner_username TEXT NOT NULL,
            pct_margin REAL NOT NULL,
            points_awarded INTEGER NOT NULL,
            created_at TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS rival_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipient_username TEXT NOT NULL,
            sender_username TEXT NOT NULL,
            sender_display_name TEXT NOT NULL,
            message TEXT NOT NULL,
            handicap_summary TEXT NOT NULL,
            is_read INTEGER DEFAULT 0,
            created_at TEXT DEFAULT ''
        )
    """)
    for col_def in ["athletic_net_url TEXT DEFAULT ''"]:
        try:
            cur.execute(f"ALTER TABLE users ADD COLUMN {col_def}")
        except Exception:
            pass
    conn.commit()


def parse_time_to_sec(val: str) -> float | None:
    """Parses '4:32.15', '16:12', or '58.4' into seconds."""
    if not val:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        parts = s.split(":")
        if len(parts) == 1:
            return float(parts[0])
        elif len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        elif len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except Exception:
        return None
    return None


def fmt_sec(sec: float | None) -> str:
    """Formats seconds back into M:SS.xx or SS.xx."""
    if sec is None or sec <= 0:
        return "?"
    m = int(sec // 60)
    r = sec - m * 60
    if m > 0:
        return f"{m}:{r:05.2f}"
    return f"{r:.2f}s"



def extract_athletic_net_athlete(url: str) -> tuple[str | None, str | None]:
    """Extracts (athlete_id, display_name) from an Athletic.net URL."""
    import re
    import urllib.request

    if not url or "athletic.net" not in url.lower():
        return None, None

    m = re.search(r"/athlete/(\d+)", url)
    athlete_id = m.group(1) if m else None

    # Best-effort fetch of the athlete's name from the page <title>
    display_name = None
    try:
        req = urllib.request.Request(
            url.strip(),
            headers={"User-Agent": "Mozilla/5.0 (compatible; RunningRivals/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=6) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        tm = re.search(r"<title>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        if tm:
            raw_title = tm.group(1).strip()
            # Typically "First Last - Track & Field Profile - Athletic.net"
            display_name = raw_title.split(" - ")[0].split(" | ")[0].strip()
    except Exception:
        display_name = None

    return athlete_id, display_name


def get_runner_stats(conn, username: str, event_col: str = "pr_1600"):
    """Returns (display_name, pr_sec, avg_sec, recent_races)."""
    cur = conn.cursor()
    cur.execute(
        f"SELECT COALESCE(display_name, username), COALESCE({event_col}, '') FROM users WHERE username = ?",
        (username,),
    )
    row = cur.fetchone()
    if not row:
        return username, None, None, []
    dn, pr_str = row
    pr_sec = parse_time_to_sec(pr_str)

    # Pull past race times from logs/results if available, else fall back to PR as baseline
    recent = []
    try:
        cur.execute(
            "SELECT race_name, race_date, challenger_time_sec FROM challenge_results "
            "WHERE challenger_username = ? OR rival_username = ? ORDER BY id DESC LIMIT 5",
            (username, username),
        )
        recent = cur.fetchall() or []
    except Exception:
        recent = []

    times = [r[2] for r in recent if r[2] and r[2] > 0]
    avg_sec = sum(times) / len(times) if times else pr_sec
    return dn, pr_sec, avg_sec, recent


def compute_handicap(challenger_user: str, challenger_avg: float, rival_user: str, rival_avg: float):
    """Calculates fair handicap from average race baselines. Returns (handicap_sec, beneficiary_user, summary)."""
    diff = abs(challenger_avg - rival_avg)
    if diff < 0.01:
        return 0.0, "even", "Even match (0.00s handicap)"
    if challenger_avg > rival_avg:
        return diff, challenger_user, f"+{diff:.2f}s head start for challenger"
    return diff, rival_user, f"+{diff:.2f}s head start for rival"


def render_signup_athletic_link(conn, username: str):
    """Optional Athletic.net link step shown right after sign-up or in account setup."""
    ensure_challenge_tables(conn)
    with st.expander("🔗 Link Your Athlete Profile (Optional)", expanded=False):
        st.caption("Connect your official athlete page so Running Rivals can sync your baseline PRs automatically. Source links stay hidden on rival cards.")
        cur = conn.cursor()
        cur.execute("SELECT COALESCE(athletic_net_url, '') FROM users WHERE username = ?", (username,))
        row = cur.fetchone()
        curr_url = row[0] if row else ""
        with st.form("rr_link_anet_form"):
            url_in = st.text_input("Athlete Profile URL or ID", value=curr_url, placeholder="https://example.com/athlete/...")
            if st.form_submit_button("Save Profile Link"):
                cur.execute("UPDATE users SET athletic_net_url = ? WHERE username = ?", (url_in.strip(), username))
                conn.commit()
                st.success("Profile linked! Your stats are ready for Rival Challenges.")


def render_notifications(conn, username: str):
    """Displays incoming challenge notifications (view-only, no accept button yet)."""
    ensure_challenge_tables(conn)
    cur = conn.cursor()
    cur.execute(
        "SELECT id, sender_display_name, message, handicap_summary, created_at, is_read "
        "FROM rival_notifications WHERE recipient_username = ? ORDER BY id DESC LIMIT 10",
        (username,),
    )
    notifs = cur.fetchall()
    if not notifs:
        return
    unread = sum(1 for n in notifs if n[5] == 0)
    st.markdown(f"### 🔔 Notifications ({unread} new)")
    for nid, s_dn, msg, h_sum, ts, is_read in notifs:
        badge = "🔔 NEW" if is_read == 0 else "Read"
        st.info(f"**{badge}** • **{s_dn}** challenged you • {msg}\n\n**Handicap:** {h_sum} • *{ts}*")
    if unread > 0:
        if st.button("Mark Notifications Read", key="rr_mark_notifs_read"):
            cur.execute("UPDATE rival_notifications SET is_read = 1 WHERE recipient_username = ?", (username,))
            conn.commit()
            st.rerun()


def render_rival_challenges(conn, me: dict):
    """Main Rival Challenge hub: pick up to 5 rivals, set upcoming race, handicap, points & leaderboard."""
    ensure_challenge_tables(conn)
    my_user = me.get("username", "")
    my_dn = me.get("display_name") or my_user

    st.markdown("## ⚔️ Rival Challenges & Handicap Leaderboard")
    render_signup_athletic_link(conn, my_user)
    render_notifications(conn, my_user)

    cur = conn.cursor()
    # Count active challenges (max 5)
    cur.execute(
        "SELECT id, rival_username, event_name, upcoming_race, upcoming_race_date, "
        "challenger_baseline_sec, rival_baseline_sec, handicap_sec, handicap_beneficiary "
        "FROM rival_challenges WHERE challenger_username = ? AND status = 'active' ORDER BY id DESC",
        (my_user,),
    )
    active_list = cur.fetchall()

    _max_rivals = get_max_rivals(conn, my_user)
    st.markdown(f"### Active Rivals ({len(active_list)}/{_max_rivals})")

    # --- Add / Challenge New Rival ---
    if len(active_list) < _max_rivals:
        cur.execute(
            "SELECT username, COALESCE(display_name, username) FROM users WHERE username != ? ORDER BY display_name",
            (my_user,),
        )
        candidates = cur.fetchall()
        cand_map = {f"{dn}": un for un, dn in candidates}

        event_options = {
            "1600m": "pr_1600",
            "800m": "pr_800",
            "400m": "pr_400",
            "200m": "pr_200",
            "100m": "pr_100",
            "3200m": "pr_3200",
            "5K XC": "pr_5k",
        }

        with st.expander("➕ Challenge Any Rival", expanded=True):
            mode = st.radio(
                "Who do you want to challenge?",
                ["Existing Athlete", "Paste Profile URL", "Someone New (Type Name & PR)"],
                horizontal=True,
                key="rr_pick_mode",
            )
            c1, c2 = st.columns(2)
            rival_un = ""
            r_dn = ""
            r_pr = None
            r_avg = None

            with c1:
                event_label = st.selectbox("Event", list(event_options.keys()))
                event_col = event_options[event_label]

                rival_anet_url = ""
                if mode == "Existing Athlete" and cand_map:
                    pick_dn = st.selectbox("Choose Rival", list(cand_map.keys()))
                    rival_un = cand_map[pick_dn]
                    r_dn, r_pr, r_avg, _ = get_runner_stats(conn, rival_un, event_col)
                elif mode == "Paste Profile URL":
                    my_anet_url = st.text_input(
                        "Your Athletic.net URL",
                        value=me.get("athletic_url", ""),
                        placeholder="https://www.athletic.net/athlete/12345678/",
                        key="rr_in_my_url",
                    ).strip()
                    rival_anet_url = st.text_input(
                        "Rival's Athletic.net URL (optional — leave blank for our pick)",
                        placeholder="https://www.athletic.net/athlete/87654321/",
                        key="rr_in_rival_url",
                    ).strip()
                    if my_anet_url:
                        my_id, _ = extract_athletic_net_athlete(my_anet_url)
                        if not my_id:
                            st.warning("Paste a valid Athletic.net profile URL containing `/athlete/<id>`.")
                        elif rival_anet_url:
                            fetched_id, fetched_name = extract_athletic_net_athlete(rival_anet_url)
                            if not fetched_id:
                                st.warning("Paste a valid Athletic.net URL for your rival, or leave it blank for our auto-match.")
                            else:
                                r_dn = fetched_name or f"Athlete {fetched_id}"
                                rival_un = f"anet_{fetched_id}"
                                r_pr = 0.0
                                r_avg = 0.0
                        else:
                            import matcher
                            _ev = event_label if "event_label" in locals() else "1600m"
                            _pr = me.get(event_col, "") if "event_col" in locals() else "5:00.00"
                            with st.spinner("Finding a rival with our auto-match..."):
                                found = matcher.search_athletic_net_one_call(
                                    me.get("city", ""), _ev, _pr or "5:00.00", me.get("gender", "M"), limit=1
                                )
                            if found:
                                pick = found[0]
                                r_dn = pick.get("display_name") or "Auto-Matched Rival"
                                rival_un = pick.get("username") or f"ai_rival_{my_id}"
                                r_pr = parse_time_to_sec(pick.get("pr_display", ""))
                                r_avg = r_pr
                                st.info(f"Our pick: **{r_dn}** ({pick.get('event', _ev)}: {pick.get('pr_display', 'N/A')})")
                            else:
                                err = getattr(matcher, "LAST_ERROR", "") or "No rival found — paste a rival URL instead."
                                st.error(f"Auto-match failed: {err}")
                else:
                    if mode == "Existing Athlete" and not cand_map:
                        st.caption("No other accounts yet?type anyone's name below.")
                    custom_name = st.text_input("Rival's Name", placeholder="e.g., Alex Rivera")
                    custom_pr = st.text_input(f"Rival's {event_label} PR (or Avg Time)", placeholder="e.g., 4:38.00")
                    if custom_name.strip():
                        r_dn = custom_name.strip()
                        slug = "".join(ch.lower() for ch in r_dn if ch.isalnum() or ch == "_").strip("_") or "rival"
                        rival_un = f"rival_{slug}"
                        r_pr = parse_time_to_sec(custom_pr)
                        r_avg = r_pr

            with c2:
                upcoming_race = "Next Race"
                upcoming_date = ""

            _, my_pr, my_avg, _ = get_runner_stats(conn, my_user, event_col)

            st.caption(
                f"**Your Stats:** PR {fmt_sec(my_pr)} • Avg Baseline {fmt_sec(my_avg)}  |  "
                f"**{r_dn}:** PR {fmt_sec(r_pr)} • Avg Baseline {fmt_sec(r_avg)}"
            )

            # Live handicap preview
            h_sec, h_who, h_desc = 0.0, "even", "Enter baseline times for both runners to compute handicap."
            if my_avg and r_avg:
                h_sec, h_who, h_desc = compute_handicap(my_user, my_avg, rival_un, r_avg)
                who_label = my_dn if h_who == my_user else (r_dn if h_who == rival_un else "Neither (Even)")
                st.success(f"**Running Rivals Handicap:** {h_sec:.2f}s advantage to **{who_label}**")
            else:
                st.info(h_desc)

            if st.button("⚔️ Send Challenge", type="primary"):
                if not upcoming_race.strip():
                    st.error("Enter an upcoming race name first.")
                elif not (my_avg and r_avg):
                    st.error("Both athletes need a valid PR or average race time for this event first.")
                else:
                    # Auto-create athlete record if this is a custom/new rival
                    cur.execute("SELECT 1 FROM users WHERE username = ?", (rival_un,))
                    if not cur.fetchone():
                        try:
                            cur.execute(
                                f"INSERT INTO users (username, display_name, password_hash, {event_col}, athletic_net_url) VALUES (?, ?, '', ?, ?)",
                                (rival_un, r_dn, fmt_sec(r_pr), rival_anet_url if 'rival_anet_url' in locals() else ""),
                            )
                        except Exception:
                            pass
                    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
                    cur.execute(
                        """
                        INSERT INTO rival_challenges
                        (challenger_username, rival_username, event_name, upcoming_race, upcoming_race_date,
                         challenger_baseline_sec, rival_baseline_sec, handicap_sec, handicap_beneficiary, status, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
                        """,
                        (my_user, rival_un, event_label, upcoming_race.strip(), upcoming_date.strip(),
                         my_avg, r_avg, h_sec, h_who, now_str),
                    )
                    who_label = my_dn if h_who == my_user else (r_dn if h_who == rival_un else "Even match")
                    cur.execute(
                        """
                        INSERT INTO rival_notifications
                        (recipient_username, sender_username, sender_display_name, message, handicap_summary, is_read, created_at)
                        VALUES (?, ?, ?, ?, ?, 0, ?)
                        """,
                        (
                            rival_un, my_user, my_dn,
                            f"{event_label} at {upcoming_race.strip()}",
                            f"{h_sec:.2f}s head start to {who_label}",
                            now_str,
                        ),
                    )
                    conn.commit()
                    st.success(f"Challenge sent to **{r_dn}**! They received a notification with the handicap.")
                    st.rerun()

    else:
        st.warning(f"You have reached the maximum of **{_max_rivals} active challenges**. Remove a rival below (or upgrade to Pro for 10) to add a new one.")

# --- Active Rivals, Season Status, Leaderboard & Remove Button ---
    for cid, r_un, ev_name, up_race, up_date, my_base, r_base, h_sec, h_who in active_list:
        ev_col = {"1600m": "pr_1600", "800m": "pr_800", "400m": "pr_400", "200m": "pr_200", "100m": "pr_100", "3200m": "pr_3200", "5K XC": "pr_5k"}.get(ev_name, "pr_1600")
        r_dn, r_pr, r_avg, _ = get_runner_stats(conn, r_un, ev_col)
        _, my_pr, my_avg, _ = get_runner_stats(conn, my_user, ev_col)
        who_label = my_dn if h_who == my_user else (r_dn if h_who == r_un else "Even match")

        cur.execute(
            "SELECT race_name, race_date, challenger_time_sec, rival_time_sec, winner_username, pct_margin, points_awarded "
            "FROM challenge_results WHERE challenge_id = ? ORDER BY id DESC",
            (cid,),
        )
        past_results = cur.fetchall()
        my_pts = sum(r[6] for r in past_results if r[4] == my_user)
        r_pts = sum(r[6] for r in past_results if r[4] == r_un)

        with st.container(border=True):
            top1, top2 = st.columns([4, 1])
            with top1:
                st.markdown(f"#### {my_dn} vs. **{r_dn}** ({ev_name})")
                st.caption(
                    f"**Next Race:** {up_race} ({up_date or 'TBD'})  •  "
                    f"**Handicap:** {h_sec:.2f}s to **{who_label}**"
                )
            with top2:
                if st.button("Remove", key=f"rr_rm_{cid}"):
                    cur.execute("UPDATE rival_challenges SET status = 'removed' WHERE id = ?", (cid,))
                    conn.commit()
                    st.rerun()

            m1, m2, m3 = st.columns(3)
            m1.metric("Season Points", f"{my_pts} - {r_pts}", f"{my_dn} vs {r_dn}")
            m2.metric("Your PR / Avg", f"{fmt_sec(my_pr)}", f"Avg {fmt_sec(my_avg)}")
            m3.metric(f"{r_dn} PR / Avg", f"{fmt_sec(r_pr)}", f"Avg {fmt_sec(r_avg)}")

            # Log completed race result -> award 1 point per 1% beat after handicap
            with st.expander("🏁 Log Race Result & Award Points"):
                rc1, rc2 = st.columns(2)
                with rc1:
                    my_res = st.text_input(f"Your Time ({ev_name})", key=f"rr_myres_{cid}", placeholder="e.g. 4:30.50")
                with rc2:
                    r_res = st.text_input(f"{r_dn}'s Time ({ev_name})", key=f"rr_rres_{cid}", placeholder="e.g. 4:35.20")
                if st.button("Calculate Handicap Winner & Points", key=f"rr_calc_{cid}"):
                    t_me = parse_time_to_sec(my_res)
                    t_r = parse_time_to_sec(r_res)
                    if not (t_me and t_r):
                        st.error("Enter valid times for both runners.")
                    else:
                        adj_me = t_me - h_sec if h_who == my_user else t_me
                        adj_r = t_r - h_sec if h_who == r_un else t_r
                        if adj_me < adj_r:
                            winner = my_user
                            pct = ((adj_r - adj_me) / adj_r) * 100.0
                        elif adj_r < adj_me:
                            winner = r_un
                            pct = ((adj_me - adj_r) / adj_me) * 100.0
                        else:
                            winner = "tie"
                            pct = 0.0
                        pts = max(1, int(round(pct))) if winner != "tie" else 0
                        cur.execute(
                            """
                            INSERT INTO challenge_results
                            (challenge_id, race_name, race_date, challenger_time_sec, rival_time_sec,
                             adjusted_challenger_sec, adjusted_rival_sec, winner_username, pct_margin, points_awarded, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (cid, up_race, up_date, t_me, t_r, adj_me, adj_r, winner, pct, pts,
                             datetime.now().strftime("%Y-%m-%d %H:%M")),
                        )
                        conn.commit()
                        win_dn = my_dn if winner == my_user else (r_dn if winner == r_un else "Tie")
                        st.success(f"Winner: **{win_dn}** by **{pct:.1f}%** after handicap • **+{pts} pts**!")
                        st.rerun()

            if past_results:
                st.markdown("**Previous Races**")
                for rn, rd, tm, tr, wu, pm, pt in past_results:
                    w_label = my_dn if wu == my_user else (r_dn if wu == r_un else "Tie")
                    st.write(f"- **{rn}** ({rd or '?'}) • You: `{fmt_sec(tm)}` vs {r_dn}: `{fmt_sec(tr)}` • **{w_label}** (+{pt} pts, {pm:.1f}% margin)")

def render_prelogin_rival_picker():
    """Shows a 'Find Your Rival' card before login and saves choice in session_state."""
    st.markdown("## ⚔️ Race a Rival")

    pending = st.session_state.get("pending_rival")
    if pending:
        st.success(
            f"**Rival ready to save:** {pending['name']} • "
            f"{pending['event']} baseline: **{pending['pr']}** "
            f"(Race: {pending['race'] or 'TBD'})"
        )
        if st.button("Change Rival", key="rr_change_pending"):
            st.session_state.pop("pending_rival", None)
            st.rerun()
        return

    with st.container(border=True):
        c1, c2 = st.columns(2)
        with c1:
            my_anet_url = st.text_input(
                "Your Athletic.net URL",
                placeholder="https://www.athletic.net/athlete/12345678/",
                key="rr_pre_my_url",
            ).strip()
        with c2:
            anet_url = st.text_input(
                "Rival's Athletic.net URL (optional — leave blank for our pick)",
                placeholder="https://www.athletic.net/athlete/87654321/",
                key="rr_pre_url",
            ).strip()

        if st.button("Log In / Sign Up to Save This Rival", type="primary", key="rr_pre_save"):
            my_id, my_name = extract_athletic_net_athlete(my_anet_url) if my_anet_url else (None, None)
            if not my_id:
                st.error("Paste a valid Athletic.net profile URL for yourself.")
            elif anet_url:
                fetched_id, fetched_name = extract_athletic_net_athlete(anet_url)
                if not fetched_id:
                    st.error("Paste a valid Athletic.net URL for your rival, or leave it blank for our auto-match.")
                else:
                    r_name = fetched_name or f"Athlete {fetched_id}"
                    st.session_state["pending_rival"] = {
                        "username": f"anet_{fetched_id}",
                        "name": r_name,
                        "event": "1600m",
                        "pr": "",
                        "race": "Next Race",
                        "anet_url": anet_url,
                        "my_anet_url": my_anet_url,
                        "my_anet_id": my_id,
                        "my_name": my_name or f"Athlete {my_id}",
                    }
                    st.session_state["show_auth"] = True
                    st.rerun()
            else:
                import matcher
                with st.spinner("Finding a rival with our auto-match..."):
                    found = matcher.search_athletic_net_one_call("", "1600m", "5:00.00", "M", limit=1)
                if not found:
                    err = getattr(matcher, "LAST_ERROR", "") or "No rival found — paste a rival URL instead."
                    st.error(f"Auto-match failed: {err}")
                else:
                    pick = found[0]
                    st.session_state["pending_rival"] = {
                        "username": pick.get("username") or f"ai_rival_{my_id}",
                        "name": pick.get("display_name") or "Auto-Matched Rival",
                        "event": pick.get("event") or "1600m",
                        "pr": pick.get("pr_display") or "",
                        "race": "Next Race",
                        "anet_url": "",
                        "my_anet_url": my_anet_url,
                        "my_anet_id": my_id,
                        "my_name": my_name or f"Athlete {my_id}",
                    }
                    st.session_state["show_auth"] = True
                    st.rerun()


def save_pending_rival_if_any(conn, me: dict):
    """Automatically saves st.session_state['pending_rival'] once the user logs in or signs up."""
    pending = st.session_state.get("pending_rival")
    if not pending or not me:
        return
    ensure_challenge_tables(conn)
    cur = conn.cursor()
    my_user = me.get("username", "")
    my_dn = me.get("display_name") or my_user
    ev_label = pending["event"]
    ev_col = {
        "1600m": "pr_1600", "800m": "pr_800", "400m": "pr_400",
        "200m": "pr_200", "100m": "pr_100", "3200m": "pr_3200", "5K XC": "pr_5k",
    }.get(ev_label, "pr_1600")

    r_un = pending["username"]
    r_dn = pending["name"]
    r_sec = parse_time_to_sec(pending["pr"]) or 0.0
    r_url = pending.get("anet_url", "")

    # Auto-create lightweight rival record if not already in users
    cur.execute("SELECT 1 FROM users WHERE username = ?", (r_un,))
    if not cur.fetchone():
        try:
            cur.execute(
                f"INSERT INTO users (username, display_name, password_hash, {ev_col}, athletic_net_url) VALUES (?, ?, '', ?, ?)",
                (r_un, r_dn, fmt_sec(r_sec), r_url),
            )
        except Exception:
            pass

    _, _, my_avg, _ = get_runner_stats(conn, my_user, ev_col)
    base_me = my_avg or r_sec
    h_sec, h_who, _ = compute_handicap(my_user, base_me, r_un, r_sec)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    cur.execute(
        """
        INSERT INTO rival_challenges
        (challenger_username, rival_username, event_name, upcoming_race, upcoming_race_date,
         challenger_baseline_sec, rival_baseline_sec, handicap_sec, handicap_beneficiary, status, created_at)
        VALUES (?, ?, ?, ?, '', ?, ?, ?, ?, 'active', ?)
        """,
        (my_user, r_un, ev_label, pending["race"], base_me, r_sec, h_sec, h_who, now_str),
    )
    who_label = my_dn if h_who == my_user else (r_dn if h_who == r_un else "Even match")
    cur.execute(
        """
        INSERT INTO rival_notifications
        (recipient_username, sender_username, sender_display_name, message, handicap_summary, is_read, created_at)
        VALUES (?, ?, ?, ?, ?, 0, ?)
        """,
        (r_un, my_user, my_dn, f"{ev_label} at {pending['race']}", f"{h_sec:.2f}s head start to {who_label}", now_str),
    )
    conn.commit()
    st.session_state.pop("pending_rival", None)
    st.success(f"Saved **{r_dn}** as your rival!")
def compute_mileage_handicap(
    my_user: str,
    my_baseline_mi: float,
    rival_user: str,
    rival_baseline_mi: float,
    my_week_mi: float = 0.0,
    rival_week_mi: float = 0.0,
    cap_pct: float = 110.0,
):
    """Compare weekly mileage fairly using each runner's baseline (capped to prevent overtraining)."""
    if my_baseline_mi <= 0 or rival_baseline_mi <= 0:
        return {
            "handicap_mi": 0.0,
            "who": "even",
            "my_score": 0.0,
            "rival_score": 0.0,
            "summary": "Log at least 1 week of mileage for both runners to set a handicap.",
        }

    # Mileage head start for the lower-volume runner
    handicap_mi = round(abs(my_baseline_mi - rival_baseline_mi), 2)
    if my_baseline_mi < rival_baseline_mi:
        who = my_user
    elif rival_baseline_mi < my_baseline_mi:
        who = rival_user
    else:
        who = "even"

    # Fair % of baseline score (capped at 110% so extra spikes don't earn bonus points)
    my_score = round(min((my_week_mi / my_baseline_mi) * 100.0, cap_pct), 1)
    rival_score = round(min((rival_week_mi / rival_baseline_mi) * 100.0, cap_pct), 1)

    if who == "even":
        summary = f"Even baselines ({my_baseline_mi:.1f} mi/wk) • Score capped at {cap_pct:.0f}% of baseline."
    else:
        summary = (
            f"{handicap_mi:.1f} mi/wk handicap to **{who}** "
            f"(scored as % of baseline, capped at {cap_pct:.0f}% to reward healthy training)."
        )

    return {
        "handicap_mi": handicap_mi,
        "who": who,
        "my_score": my_score,
        "rival_score": rival_score,
        "summary": summary,
    }
