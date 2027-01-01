import os
import json
import datetime as dt
import urllib.request
import urllib.error
import streamlit as st

GEMINI_MODEL = "gemini-3.5-flash-lite"


def ensure_pro_schema(conn):
    """Ensure is_pro column and ai_training_plans table exist in Turso/SQLite."""
    cur = conn.cursor()
    try:
        cur.execute("ALTER TABLE users ADD COLUMN is_pro INTEGER DEFAULT 0")
        conn.commit()
    except Exception:
        pass  # Column already exists
    for col_sql in (
        "ALTER TABLE users ADD COLUMN pro_expires_at TEXT",
        "ALTER TABLE users ADD COLUMN streak_reward_claimed INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN streak50_reward_claimed INTEGER DEFAULT 0",
    ):
        try:
            cur.execute(col_sql)
            conn.commit()
        except Exception:
            pass

    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS ai_training_plans (
                username TEXT PRIMARY KEY,
                event_name TEXT,
                current_time TEXT,
                goal_time TEXT,
                weeks_out INTEGER,
                last_week_miles REAL,
                off_days TEXT,
                start_date TEXT,
                plan_json TEXT,
                created_at TEXT
            )
        """)
        conn.commit()
    except Exception:
        pass


    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS completed_plan_days (
                username TEXT,
                plan_date TEXT,
                completed_at TEXT,
                PRIMARY KEY (username, plan_date)
            )
        """)
        conn.commit()
    except Exception:
        pass

    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS payment_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT,
                method TEXT,
                plan TEXT,
                reference_note TEXT,
                status TEXT DEFAULT 'pending',
                created_at TEXT
            )
        """)
        conn.commit()
    except Exception:
        pass

    try:
        cur.execute("""
CREATE TABLE IF NOT EXISTS team_rewards (
                reward_key TEXT PRIMARY KEY,
                team_name TEXT,
                total_miles REAL,
                awarded_at TEXT
            )
        """)
        conn.commit()
    except Exception:
        pass


def is_user_pro(conn, username: str) -> bool:
    """Return True if user has active Pro access (respecting pro_expires_at if set)."""
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT COALESCE(is_pro, 0), pro_expires_at FROM users WHERE username = ?",
            (username,),
        )
        row = cur.fetchone()
        if not row or int(row[0]) != 1:
            return False
        exp = row[1]
        if exp:
            try:
                exp_date = dt.date.fromisoformat(str(exp)[:10])
                if dt.date.today() > exp_date:
                    return False
            except Exception:
                pass
        return True
    except Exception:
        return False


def get_streak_reward_spots_left(conn, limit: int = 5) -> int:
    """Return how many of the first-N 14-day streak reward spots remain."""
    ensure_pro_schema(conn)
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM users WHERE COALESCE(streak_reward_claimed, 0) = 1")
        claimed = int(cur.fetchone()[0] or 0)
        return max(0, limit - claimed)
    except Exception:
        return 0


def claim_14_day_streak_reward(conn, username: str, current_streak: int, limit: int = 5) -> tuple:
    """
    Grant 1 year of Pro to the first `limit` users who reach a 14-day streak.
    Returns (awarded_bool, spots_left_after).
    """
    ensure_pro_schema(conn)
    if current_streak < 14 or not username:
        return (False, get_streak_reward_spots_left(conn, limit))

    cur = conn.cursor()
    cur.execute(
        "SELECT COALESCE(streak_reward_claimed, 0) FROM users WHERE username = ?",
        (username,),
    )
    row = cur.fetchone()
    if row and int(row[0]) == 1:
        return (False, get_streak_reward_spots_left(conn, limit))

    cur.execute("SELECT COUNT(*) FROM users WHERE COALESCE(streak_reward_claimed, 0) = 1")
    claimed = int(cur.fetchone()[0] or 0)
    if claimed >= limit:
        return (False, 0)

    exp_date = (dt.date.today() + dt.timedelta(days=365)).isoformat()
    cur.execute(
        "UPDATE users SET is_pro = 1, streak_reward_claimed = 1, pro_expires_at = ? WHERE username = ?",
        (exp_date, username),
    )
    conn.commit()
    return (True, max(0, limit - (claimed + 1)))


def get_max_rivals(conn, username: str) -> int:
    return 10 if is_user_pro(conn, username) else 5


def _call_gemini_plan(payload: dict, api_key: str) -> list:
    """Call Gemini API with structured JSON output for a day-by-day plan."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={api_key}"

    prompt = (
        f"You are an experienced California high school XC & track coach. "
        f"Create a safe, progressive {payload['weeks_out']}-week day-by-day training plan "
        f"for the {payload['event_name']}.\n"
        f"- Current PR / time: {payload['current_time']}\n"
        f"- Goal time: {payload['goal_time']}\n"
        f"- Last week's mileage: {payload['last_week_miles']} miles\n"
        f"- Off / Rest days every week: {', '.join(payload['off_days']) or 'None specified'}\n"
        f"- Start date: {payload['start_date']}\n\n"
        f"Rules:\n"
        f"- Never increase weekly mileage by more than ~10% per week.\n"
        f"- Put 'Rest' on the user's chosen off days.\n"
        f"- Include a taper during the final 7-10 days before race day.\n"
        f"- Keep workouts realistic for a student-athlete.\n"
        f"- Return ONLY a JSON array where each object has: "
        f"day_num (int), date (YYYY-MM-DD), day_of_week (str), workout_type (str: Easy/Workout/Long Run/Rest/Race/Shakeout), "
        f"miles (number), title (str), details (str), target_pace (str)."
    )

    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.4,
            "responseMimeType": "application/json",
        },
    }

    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        raw = json.loads(resp.read().decode("utf-8"))

    text = raw["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


def get_streak50_reward_spots_left(conn, limit: int = 10) -> int:
    """Return how many of the first-N 50-day streak reward spots remain."""
    ensure_pro_schema(conn)
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM users WHERE COALESCE(streak50_reward_claimed, 0) = 1")
        claimed = int(cur.fetchone()[0] or 0)
        return max(0, limit - claimed)
    except Exception:
        return 0


def claim_50_day_streak_reward(conn, username: str, current_streak: int, limit: int = 10) -> tuple:
    """
    Grant 1 year of Pro to the first `limit` users who reach a 50-day streak.
    If the user already has a future pro_expires_at, extend it by 365 days.
    Returns (awarded_bool, spots_left_after).
    """
    ensure_pro_schema(conn)
    if current_streak < 50 or not username:
        return (False, get_streak50_reward_spots_left(conn, limit))

    cur = conn.cursor()
    cur.execute(
        "SELECT COALESCE(streak50_reward_claimed, 0), pro_expires_at FROM users WHERE username = ?",
        (username,),
    )
    row = cur.fetchone()
    if row and int(row[0]) == 1:
        return (False, get_streak50_reward_spots_left(conn, limit))

    cur.execute("SELECT COUNT(*) FROM users WHERE COALESCE(streak50_reward_claimed, 0) = 1")
    claimed = int(cur.fetchone()[0] or 0)
    if claimed >= limit:
        return (False, 0)

    base_date = dt.date.today()
    if row and row[1]:
        try:
            existing_exp = dt.date.fromisoformat(str(row[1])[:10])
            if existing_exp > base_date:
                base_date = existing_exp
        except Exception:
            pass

    exp_date = (base_date + dt.timedelta(days=365)).isoformat()
    cur.execute(
        "UPDATE users SET is_pro = 1, streak50_reward_claimed = 1, pro_expires_at = ? WHERE username = ?",
        (exp_date, username),
    )
    conn.commit()
    return (True, max(0, limit - (claimed + 1)))


def get_team_500_winner(conn) -> tuple:
    """Return (team_name, total_miles, awarded_at) if a team already claimed the 500-mile reward, else None."""
    ensure_pro_schema(conn)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT team_name, total_miles, awarded_at FROM team_rewards WHERE reward_key = 'first_500_miles'"
        )
        return cur.fetchone()
    except Exception:
        return None


def claim_team_500_mile_reward(conn, team_name: str, team_miles: float, target: float = 500.0) -> tuple:
    """
    Grant 1 year of Pro to every member of the FIRST team to reach `target` total miles.
    Returns (awarded_bool, winner_team_name_or_none).
    """
    ensure_pro_schema(conn)
    if not team_name or str(team_name).strip() == "":
        return (False, None)

    winner = get_team_500_winner(conn)
    if winner:
        return (False, winner[0])

    if float(team_miles or 0) < float(target):
        return (False, None)

    cur = conn.cursor()
    # Record winning team
    cur.execute(
        "INSERT OR IGNORE INTO team_rewards (reward_key, team_name, total_miles, awarded_at) VALUES (?, ?, ?, ?)",
        ("first_500_miles", team_name, float(team_miles), dt.date.today().isoformat()),
    )
    conn.commit()

    # Check every member on the winning team and grant/extend Pro by 365 days
    cur.execute(
        "SELECT username, pro_expires_at FROM users WHERE team = ?",
        (team_name, team_name),
    )
    members = cur.fetchall() or []
    for u_name, existing_exp in members:
        base_date = dt.date.today()
        if existing_exp:
            try:
                exp_d = dt.date.fromisoformat(str(existing_exp)[:10])
                if exp_d > base_date:
                    base_date = exp_d
            except Exception:
                pass
        new_exp = (base_date + dt.timedelta(days=365)).isoformat()
        cur.execute(
            "UPDATE users SET is_pro = 1, pro_expires_at = ? WHERE username = ?",
            (new_exp, u_name),
        )
    conn.commit()
    return (True, team_name)


def get_completed_dates(conn, username: str) -> set:
    ensure_pro_schema(conn)
    try:
        cur = conn.cursor()
        cur.execute("SELECT plan_date FROM completed_plan_days WHERE username = ?", (username,))
        return {str(r[0]) for r in (cur.fetchall() or [])}
    except Exception:
        return set()


def toggle_plan_day(conn, username: str, plan_date: str, done: bool):
    ensure_pro_schema(conn)
    cur = conn.cursor()
    if done:
        cur.execute(
            "INSERT OR IGNORE INTO completed_plan_days (username, plan_date, completed_at) VALUES (?, ?, ?)",
            (username, plan_date, dt.datetime.utcnow().isoformat()),
        )
    else:
        cur.execute(
            "DELETE FROM completed_plan_days WHERE username = ? AND plan_date = ?",
            (username, plan_date),
        )
    conn.commit()


def _parse_time_to_seconds(t_str: str):
    parts = [p.strip() for p in t_str.strip().split(":")]
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except Exception:
        return None
    return None


def _fmt_sec(sec: float) -> str:
    sec = max(0, int(round(sec)))
    m, s = divmod(sec, 60)
    return f"{m}:{s:02d}"


def render_pacing_card():
    with st.expander("⏱️ Race-Day Pacing Card", expanded=False):
        c1, c2, c3 = st.columns(3)
        with c1:
            p_event = st.selectbox("Race Distance", ["1600m", "3200m", "800m", "5K (3.1 mi)", "3 Mile XC"], key="pace_ev")
        with c2:
            p_goal = st.text_input("Goal Time (MM:SS)", value="5:00", key="pace_goal")
        with c3:
            p_temp = st.number_input("Race Temp (°F)", min_value=35, max_value=110, value=68, key="pace_temp")

        total_sec = _parse_time_to_seconds(p_goal)
        if not total_sec:
            st.caption("Enter a valid time like `5:00` or `16:45`.")
            return

        dist_m = {
            "800m": 800,
            "1600m": 1600,
            "3200m": 3200,
            "5K (3.1 mi)": 5000,
            "3 Mile XC": 4828,
        }[p_event]

        per_400 = total_sec / (dist_m / 400.0)
        per_800 = per_400 * 2
        per_mile = total_sec / (dist_m / 1609.34)

        m1, m2, m3 = st.columns(3)
        m1.metric("400m Split", _fmt_sec(per_400))
        m2.metric("800m Split", _fmt_sec(per_800))
        m3.metric("Mile Pace", _fmt_sec(per_mile))

        # Simple heat adjustment above 65F (~0.5% per 5F)
        if p_temp > 65:
            adj_factor = 1.0 + ((p_temp - 65) / 5.0) * 0.005
            adj_sec = total_sec * adj_factor
            st.caption(f"🌡️ Heat-adjusted target at **{p_temp}°F**: ~**{_fmt_sec(adj_sec)}** ({_fmt_sec(adj_sec / (dist_m / 1609.34))}/mi)")



def _grant_pro_days(conn, username: str, days: int):
    """Set is_pro = 1 and extend pro_expires_at by `days`."""
    from datetime import datetime, timedelta
    cur = conn.cursor()
    cur.execute("SELECT pro_expires_at FROM users WHERE username = ?", (username,))
    row = cur.fetchone()
    base = datetime.utcnow()
    if row and row[0]:
        try:
            existing = datetime.strptime(str(row[0])[:10], "%Y-%m-%d")
            if existing > base:
                base = existing
        except Exception:
            pass
    new_exp = (base + timedelta(days=days)).strftime("%Y-%m-%d")
    cur.execute(
        "UPDATE users SET is_pro = 1, pro_expires_at = ? WHERE username = ?",
        (new_exp, username),
    )
    conn.commit()
    return new_exp



def _notify_admin_payment(username: str, method: str, plan: str, note: str, created_at: str):
    """Send a Discord webhook and/or SMTP email alert on new payment requests."""
    msg = (
        f"New Running Rivals Pro Payment Request\n"
        f"- Runner: {username}\n"
        f"- Method: {method}\n"
        f"- Plan: {plan}\n"
        f"- Note: {note or '(none)'}\n"
        f"- Time (UTC): {created_at}"
    )

    # 1. Discord Webhook (recommended — instant phone push)
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if webhook_url:
        try:
            import json
            import urllib.request
            req = urllib.request.Request(
                webhook_url,
                data=json.dumps({"content": msg}).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "RunningRivals/1.0"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=5)
        except Exception:
            pass

    # 2. Optional Email Alert (SMTP, e.g., Gmail App Password)
    smtp_user = os.environ.get("ALERT_SMTP_USER", "").strip()
    smtp_pass = os.environ.get("ALERT_SMTP_PASS", "").strip()
    alert_to = os.environ.get("ALERT_EMAIL_TO", smtp_user).strip()
    if smtp_user and smtp_pass and alert_to:
        try:
            import smtplib
            from email.message import EmailMessage
            em = EmailMessage()
            em["Subject"] = f"[Running Rivals] New {method} payment from {username}"
            em["From"] = smtp_user
            em["To"] = alert_to
            em.set_content(msg)
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=8) as s:
                s.login(smtp_user, smtp_pass)
                s.send_message(em)
        except Exception:
            pass


def render_payment_section(conn, username: str):
    """Render Zelle & PayPal manual upgrade instructions, request form, and admin queue."""
    from datetime import datetime
    zelle_info = os.environ.get("ZELLE_INFO", "").strip()
    paypal_url = os.environ.get("PAYPAL_ME_URL", "").strip()
    admin_user = os.environ.get("ADMIN_USERNAME", "James").strip().lower()

    st.markdown("#### Upgrade with Zelle or PayPal")
    st.markdown("**Pricing:** `$5 / month` or `$50 / year` *(save $10 — 2 months free!)*")
    p_plan = st.radio(
        "Choose your plan",
        ["Monthly — $5 (30 days)", "Annual — $50 (365 days)"],
        horizontal=True,
        key="pro_plan_choice",
    )
    is_annual = "Annual" in p_plan
    amount = 50 if is_annual else 5
    paypal_link = f"{paypal_url.rstrip('/')}/{amount}" if paypal_url else ""

    if zelle_info or paypal_url:
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Zelle**")
            if zelle_info:
                st.info(f"Send **${amount}** to: **{zelle_info}**\n\nPut your username **`{username}`** in the memo.")
            else:
                st.caption("Set `ZELLE_INFO` in Render env vars.")
        with c2:
            st.markdown("**PayPal**")
            if paypal_link:
                st.link_button(f"Pay ${amount} with PayPal", paypal_link, type="primary")
                st.caption(f"Include **`{username}`** in the PayPal note.")
            else:
                st.caption("Set `PAYPAL_ME_URL` in Render env vars.")
    else:
        st.caption("Set `ZELLE_INFO` and/or `PAYPAL_ME_URL` in Render env vars to display payment instructions.")

    with st.form("manual_payment_form", clear_on_submit=True):
        st.markdown("**Already sent payment?** Submit it below for quick activation:")
        p_method = st.selectbox("Payment Method", ["Zelle", "PayPal"])
        p_note = st.text_input("Sender Name / Confirmation Note")
        submitted = st.form_submit_button("I Sent Payment")
        if submitted:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO payment_requests (username, method, plan, reference_note, status, created_at) VALUES (?,?,?,?,?,?)",
                (username, p_method, p_plan, p_note.strip(), "pending", datetime.utcnow().strftime("%Y-%m-%d %H:%M")),
            )
            conn.commit()
            _notify_admin_payment(
                username,
                p_method,
                p_plan,
                p_note.strip(),
                datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
            )
            st.success("Request submitted! Pro will be activated as soon as payment is confirmed.")

    if str(username).strip().lower() == admin_user:
        st.divider()
        st.markdown("#### Admin: Pending Payment Requests")
        cur = conn.cursor()
        cur.execute(
            "SELECT id, username, method, plan, reference_note, created_at FROM payment_requests WHERE status = 'pending' ORDER BY id DESC"
        )
        rows = cur.fetchall() or []
        if not rows:
            st.caption("No pending requests.")
        for req_id, req_user, req_method, req_plan, req_note, req_at in rows:
            days = 365 if "Annual" in str(req_plan) else 30
            col_a, col_b, col_c = st.columns([4, 1, 1])
            col_a.write(f"**{req_user}** — {req_method} | {req_plan} | Note: `{req_note}` ({req_at})")
            if col_b.button("Approve", key=f"approve_pay_{req_id}"):
                exp = _grant_pro_days(conn, req_user, days)
                cur.execute("UPDATE payment_requests SET status = 'approved' WHERE id = ?", (req_id,))
                conn.commit()
                st.success(f"Approved {req_user} until {exp}!")
                st.rerun()
            if col_c.button("Reject", key=f"reject_pay_{req_id}"):
                cur.execute("UPDATE payment_requests SET status = 'rejected' WHERE id = ?", (req_id,))
                conn.commit()
                st.warning(f"Rejected request #{req_id}.")
                st.rerun()

        with st.expander("Payment History (Approved & Rejected)"):
            cur.execute("SELECT plan FROM payment_requests WHERE status = 'approved'")
            approved_plans = [str(r[0]) for r in (cur.fetchall() or [])]
            annual_count = sum(1 for pl in approved_plans if "Annual" in pl)
            monthly_count = len(approved_plans) - annual_count
            total_rev = (annual_count * 50) + (monthly_count * 5)

            m1, m2, m3 = st.columns(3)
            m1.metric("Total Approved Revenue", f"${total_rev:,}")
            m2.metric("Monthly ($5)", monthly_count)
            m3.metric("Annual ($50)", annual_count)

            cur.execute(
                "SELECT id, username, method, plan, reference_note, status, created_at "
                "FROM payment_requests WHERE status IN ('approved', 'rejected') "
                "ORDER BY id DESC LIMIT 50"
            )
            hist_rows = cur.fetchall() or []
            if not hist_rows:
                st.caption("No past approved or rejected requests yet.")
            else:
                st.dataframe(
                    [
                        {
                            "ID": r[0],
                            "Runner": r[1],
                            "Method": r[2],
                            "Plan": r[3],
                            "Note": r[4],
                            "Status": r[5],
                            "Date (UTC)": r[6],
                        }
                        for r in hist_rows
                    ],
                    use_container_width=True,
                    hide_index=True,
                )



def render_admin_payment_banner(conn, username: str):
    """Show an in-app banner alert to the admin when pending payments exist."""
    admin_user = os.environ.get("ADMIN_USERNAME", "James").strip().lower()
    if str(username).strip().lower() != admin_user:
        return
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM payment_requests WHERE status = 'pending'")
        row = cur.fetchone()
        count = int(row[0]) if row and row[0] else 0
        if count > 0:
            label = "payment request" if count == 1 else "payment requests"
            st.warning(
                f"🔔 **{count} pending Pro {label}** waiting for your approval! "
                "Scroll down to **Admin: Pending Payment Requests** to review."
            )
    except Exception:
        pass


def render_pro_tab(conn, username: str):
    render_admin_payment_banner(conn, username)
    """Render the Running Rivals Pro dashboard & AI Training Plan builder."""
    ensure_pro_schema(conn)
    pro = is_user_pro(conn, username)

    st.markdown("## ⚡ Running Rivals Pro")

    if not pro:
        st.info(
            "**Unlock the full edge for your season:**\n"
            "- **10 Active Rivals** (double the free limit)\n"
            "- **No Ads** across the entire site\n"
            "- **AI Custom Training Plan** — day-by-day workouts built around your PR, goal time, weeks left, off days & last week's mileage\n"
            "- **2 Streak Freeze Off-Days/Week** (instead of 1)\n"
            "- **⚡ PRO Badge** on the Feed & Leaderboard"
        )
        render_payment_section(conn, username)
        st.divider()
        st.caption("Preview of what Pro unlocks:")
        with st.container(border=True):
            st.markdown("#### Sample AI Plan Builder (Pro Only)")
            st.write("Input your **Event**, **Current Time**, **Goal Time**, **Weeks Until Race**, **Last Week's Miles**, and **Off Days** → get a complete day-by-day plan saved to your profile.")
        return

    st.success("⚡ **Running Rivals Pro Active** — 10 Rival Slots • Ad-Free • AI Plan Builder Unlocked")

    cur = conn.cursor()
    cur.execute(
        "SELECT event_name, current_time, goal_time, weeks_out, last_week_miles, off_days, start_date, plan_json "
        "FROM ai_training_plans WHERE username = ?",
        (username,),
    )
    saved = cur.fetchone()

    with st.expander("🤖 Generate / Rebuild My AI Training Plan", expanded=(saved is None)):
        with st.form("pro_ai_plan_form"):
            c1, c2, c3 = st.columns(3)
            with c1:
                ev = st.selectbox("Target Event", ["1600m", "3200m", "800m", "5K XC", "3 Mile XC"])
            with c2:
                curr_t = st.text_input("Current Time (e.g. 5:15)", value=(saved[1] if saved else ""))
            with c3:
                goal_t = st.text_input("Goal Time (e.g. 4:58)", value=(saved[2] if saved else ""))

            c4, c5 = st.columns(2)
            with c4:
                weeks_out = st.slider("Weeks Until Goal Race", min_value=1, max_value=16, value=int(saved[3]) if saved else 6)
            with c5:
                last_mi = st.number_input("Miles Logged Last Week", min_value=0.0, max_value=120.0, value=float(saved[4]) if saved else 20.0, step=1.0)

            off_days = st.multiselect(
                "Weekly Off / Rest Days",
                ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
                default=(saved[5].split(",") if saved and saved[5] else ["Sunday"]),
            )
            start_d = st.date_input("Plan Start Date", value=dt.date.today())
            submit = st.form_submit_button("Generate My Day-by-Day Plan", type="primary")

        if submit:
            api_key = os.environ.get("GEMINI_API_KEY", "").strip()
            if not api_key:
                st.error("Missing `GEMINI_API_KEY` in environment variables.")
            elif not curr_t.strip() or not goal_t.strip():
                st.warning("Enter both your current time and goal time.")
            else:
                with st.spinner("Building your custom training plan with Gemini..."):
                    try:
                        payload = {
                            "event_name": ev,
                            "current_time": curr_t.strip(),
                            "goal_time": goal_t.strip(),
                            "weeks_out": int(weeks_out),
                            "last_week_miles": float(last_mi),
                            "off_days": off_days,
                            "start_date": start_d.isoformat(),
                        }
                        days = _call_gemini_plan(payload, api_key)
                        cur.execute(
                            """
                            INSERT OR REPLACE INTO ai_training_plans
                            (username, event_name, current_time, goal_time, weeks_out, last_week_miles, off_days, start_date, plan_json, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                username, ev, curr_t.strip(), goal_t.strip(), int(weeks_out),
                                float(last_mi), ",".join(off_days), start_d.isoformat(),
                                json.dumps(days), dt.datetime.utcnow().isoformat(),
                            ),
                        )
                        conn.commit()
                        st.success("Your AI training plan is saved!")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Could not generate plan: {e}")

    # Display saved plan grouped by week
    if saved and saved[7]:
        try:
            plan = json.loads(saved[7])
        except Exception:
            plan = []
        if plan:
            st.markdown(f"### 📅 Your Plan: **{saved[0]}** ({saved[1]} → **{saved[2]}**)")
            today_str = dt.date.today().isoformat()
            total_weeks = max(1, (len(plan) + 6) // 7)
            for w in range(total_weeks):
                wk_days = plan[w * 7 : (w + 1) * 7]
                wk_miles = sum(float(d.get("miles") or 0) for d in wk_days)
                with st.expander(f"Week {w + 1} — ~{wk_miles:.1f} mi total", expanded=(w == 0)):
                    for d in wk_days:
                        is_today = d.get("date") == today_str
                        badge = "👉 **TODAY** · " if is_today else ""
                        d_date = str(d.get("date", ""))
                        done_set = get_completed_dates(conn, username)
                        is_done = d_date in done_set
                        chk = st.checkbox(
                            f"{badge}{d.get('day_of_week', '')} ({d_date}) — {d.get('title', d.get('workout_type', ''))}",
                            value=is_done,
                            key=f"plan_chk_{username}_{d_date}_{d.get('day_num', '')}",
                        )
                        if chk != is_done and d_date:
                            toggle_plan_day(conn, username, d_date, chk)
                            st.rerun()
                        st.markdown(
                            f"`{d.get('workout_type', '')}` • `{d.get('miles', 0)} mi` • Target Pace: `{d.get('target_pace', 'Easy')}`  \n"
                            f"{d.get('details', '')}"
                        )
                        st.divider()
