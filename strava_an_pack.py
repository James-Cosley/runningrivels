"""Modular Strava + Athletic.net + Rivals UI & analytics pack for Running Rivals."""
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st


def inject_strava_an_polish():
    force_black_text()
    """Adds tabular numerals, pill badges, VS banner, tug-of-war bar, and crisp footer CSS."""
    st.markdown(
        """
        <style>
          .rr-tabular { font-variant-numeric: tabular-nums; }
          .rr-feed-card {
            background: #FFFFFF;
            border: 1px solid #E5E7EB;
            border-radius: 12px;
            padding: 16px 18px;
            margin-bottom: 12px;
            box-shadow: 0 1px 3px rgba(17, 24, 39, 0.05);
          }
          .rr-pill {
            display: inline-block;
            border-radius: 999px;
            padding: 2px 10px;
            font-size: 0.75rem;
            font-weight: 700;
            border: 1px solid #E5E7EB;
            background: #F3F4F6;
            color: #111827;
            margin-right: 4px;
          }
          .rr-pill-orange {
            background: #FFF7ED;
            border-color: #FDBA74;
            color: #C2410C;
          }
          .rr-pill-green {
            background: #F0FDF4;
            border-color: #86EFAC;
            color: #166534;
          }
          .rr-stat-grid {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 8px;
            margin: 10px 0 8px 0;
            padding: 8px 0;
            border-top: 1px solid #F3F4F6;
            border-bottom: 1px solid #F3F4F6;
          }
          .rr-stat-label { font-size: 0.72rem; color: #6B7280; font-weight: 600; text-transform: uppercase; }
          .rr-stat-val { font-size: 1.15rem; font-weight: 800; color: #111827; font-variant-numeric: tabular-nums; }
          .rr-vs-banner {
            display: flex;
            align-items: center;
            justify-content: space-between;
            background: #FFFFFF;
            border: 1px solid #E5E7EB;
            border-radius: 12px;
            padding: 14px 18px;
            margin-bottom: 10px;
          }
          .rr-vs-badge {
            background: #FC4C02;
            color: #FFFFFF;
            font-weight: 800;
            font-size: 0.85rem;
            padding: 4px 12px;
            border-radius: 999px;
          }
          .rr-footer {
            margin-top: 2.5rem;
            padding: 1rem 0;
            border-top: 1px solid #E5E7EB;
            text-align: center;
            color: #6B7280;
            font-size: 0.8rem;
          }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_tug_of_war(my_name: str, my_mi: float, rival_name: str, rv_mi: float):
    """Dual-colored horizontal tug-of-war bar for head-to-head weekly mileage."""
    total = max(0.01, float(my_mi) + float(rv_mi))
    my_pct = round((float(my_mi) / total) * 100, 1)
    rv_pct = round(100.0 - my_pct, 1)
    gap = abs(float(my_mi) - float(rv_mi))
    leader = my_name if my_mi >= rv_mi else rival_name

    st.markdown(
        f"""
        <div class="rr-vs-banner">
          <div><div class="rr-stat-label">You</div><div class="rr-stat-val">{my_mi:.1f} mi</div></div>
          <div class="rr-vs-badge">VS</div>
          <div style="text-align:right;"><div class="rr-stat-label">{rival_name}</div><div class="rr-stat-val">{rv_mi:.1f} mi</div></div>
        </div>
        <div style="width:100%;height:12px;border-radius:999px;overflow:hidden;display:flex;background:#E5E7EB;margin-bottom:6px;">
          <div style="width:{my_pct}%;background:#FC4C02;"></div>
          <div style="width:{rv_pct}%;background:#111827;"></div>
        </div>
        <div style="font-size:0.8rem;color:#4B5563;margin-bottom:10px;">
          <b>{leader}</b> leads by <b>{gap:.1f} mi</b> • Tiebreaker: fastest average workout pace
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_analytics_hub(conn, username: str):
    """8-week mileage bar chart, training load ratio, race predictor, and track lane converter."""
    st.subheader("📈 Training Analytics & Tools")
    cur = conn.cursor()

    # 8-week mileage bar chart + training load ratio
    today = datetime.utcnow().date()
    wk_rows = []
    for w in range(7, -1, -1):
        start = today - timedelta(days=today.weekday() + 7 * w)
        end = start + timedelta(days=6)
        cur.execute(
            "SELECT COALESCE(SUM(distance_mi), 0) FROM runs WHERE username=? AND run_date BETWEEN ? AND ?",
            (username, start.isoformat(), end.isoformat()),
        )
        miles = float(cur.fetchone()[0] or 0)
        wk_rows.append({"Week": start.strftime("%b %d"), "Miles": round(miles, 1)})

    df_wk = pd.DataFrame(wk_rows).set_index("Week")
    st.caption("Weekly Mileage (Last 8 Weeks)")
    st.bar_chart(df_wk)

    curr_wk = wk_rows[-1]["Miles"]
    prev4_avg = sum(r["Miles"] for r in wk_rows[-5:-1]) / 4.0
    if prev4_avg > 0:
        ratio = curr_wk / prev4_avg
        badge = "🟢 Sweet Spot" if 0.8 <= ratio <= 1.15 else ("🟡 Building Fast" if ratio <= 1.35 else "🔴 High Fatigue Risk")
        st.info(f"**Training Load Ratio:** `{ratio:.2f}×` ({curr_wk:.1f} mi vs {prev4_avg:.1f} mi 4-wk avg) — {badge}")

    c1, c2 = st.columns(2)
    with c1:
        with st.expander("🎯 Race Time Predictor (Riegel)"):
            ref_dist = st.selectbox("Known Event", ["800m (0.50 mi)", "1600m (1.00 mi)", "3200m (2.00 mi)", "5K (3.11 mi)"], index=1, key="pred_ev")
            ref_min = st.number_input("Time (minutes)", min_value=1.0, max_value=60.0, value=5.0, step=0.05, key="pred_min")
            dist_map = {"800m (0.50 mi)": 0.497, "1600m (1.00 mi)": 0.994, "3200m (2.00 mi)": 1.988, "5K (3.11 mi)": 3.107}
            d1 = dist_map[ref_dist]
            preds = []
            for label, d2 in dist_map.items():
                t2 = ref_min * ((d2 / d1) ** 1.06)
                mm = int(t2)
                ss = (t2 - mm) * 60
                preds.append({"Event": label.split(" ")[0], "Projected Time": f"{mm}:{ss:05.2f}"})
            st.dataframe(pd.DataFrame(preds), use_container_width=True, hide_index=True)

    with c2:
        with st.expander("🏟️ Track Split Converter"):
            lap_s = st.number_input("Target 400m Pace (sec)", min_value=45.0, max_value=180.0, value=75.0, step=1.0, key="trk_lap")
            splits = [
                {"Distance": "200m", "Split": f"{lap_s * 0.5:.1f}s"},
                {"Distance": "400m", "Split": f"{lap_s:.1f}s"},
                {"Distance": "800m", "Split": f"{int((lap_s * 2) // 60)}:{(lap_s * 2) % 60:04.1f}"},
                {"Distance": "1200m", "Split": f"{int((lap_s * 3) // 60)}:{(lap_s * 3) % 60:04.1f}"},
                {"Distance": "1600m", "Split": f"{int((lap_s * 4) // 60)}:{(lap_s * 4) % 60:04.1f}"},
            ]
            st.dataframe(pd.DataFrame(splits), use_container_width=True, hide_index=True)


def render_footer():
    st.markdown(
        """
        <div class="rr-footer">
          <b>Running Rivals</b> &nbsp;•&nbsp; Strava-style feed &nbsp;•&nbsp; Athletic.net PRs &nbsp;•&nbsp; Head-to-head Rivals<br>
          Copyright © 2026 Running Rivals &nbsp;•&nbsp; About &nbsp;•&nbsp; Help &amp; Watch Sync &nbsp;•&nbsp; Privacy &nbsp;•&nbsp; Terms
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_yearly_goal_ring(conn, username: str, goal_mi: float = 1000.0):
    """Strava-style yearly mileage progress ring."""
    year_str = datetime.utcnow().strftime("%Y")
    cur = conn.cursor()
    cur.execute(
        "SELECT COALESCE(SUM(distance_mi), 0) FROM runs WHERE username=? AND run_date LIKE ?",
        (username, f"{year_str}%"),
    )
    done = float(cur.fetchone()[0] or 0.0)
    pct = min(100.0, (done / goal_mi) * 100.0) if goal_mi > 0 else 0.0
    deg = round(pct * 3.6, 1)

    st.markdown(
        f"""
        <div class="rr-feed-card" style="display:flex;align-items:center;gap:18px;">
          <div style="width:76px;height:76px;border-radius:50%;background:conic-gradient(#FC4C02 {deg}deg, #E5E7EB 0deg);display:flex;align-items:center;justify-content:center;flex-shrink:0;">
            <div style="width:58px;height:58px;border-radius:50%;background:#FFFFFF;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:0.9rem;color:#111827;">
              {pct:.0f}%
            </div>
          </div>
          <div>
            <div class="rr-stat-label">{year_str} Yearly Goal</div>
            <div class="rr-stat-val">{done:.1f} / {goal_mi:.0f} mi</div>
            <div style="font-size:0.8rem;color:#6B7280;">{max(0.0, goal_mi - done):.1f} miles remaining</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_monthly_calendar_grid(conn, username: str):
    """Color-coded monthly training calendar grid."""
    import calendar
    now = datetime.utcnow()
    yr, mo = now.year, now.month
    prefix = now.strftime("%Y-%m")
    cur = conn.cursor()
    cur.execute(
        "SELECT run_date, SUM(distance_mi), GROUP_CONCAT(run_type, ',') FROM runs WHERE username=? AND run_date LIKE ? GROUP BY run_date",
        (username, f"{prefix}%"),
    )
    by_day = {}
    for d_str, mi, rtypes in cur.fetchall():
        day_num = int(str(d_str)[-2:])
        by_day[day_num] = (float(mi or 0), str(rtypes or ""))

    color_map = {"Easy": "#3B82F6", "Workout": "#FC4C02", "Long Run": "#111827", "Tempo": "#F59E0B", "Race": "#EF4444", "Recovery": "#10B981"}
    cal = calendar.monthcalendar(yr, mo)
    rows_html = ""
    for wk in cal:
        cells = ""
        for d in wk:
            if d == 0:
                cells += "<td style='padding:6px;'></td>"
            elif d in by_day:
                mi, rts = by_day[d]
                first_rt = rts.split(",")[0].strip()
                dot = color_map.get(first_rt, "#FC4C02")
                cells += (
                    f"<td style='padding:6px;text-align:center;border:1px solid #F3F4F6;background:#FFF7ED;border-radius:6px;'>"
                    f"<div style='font-size:0.72rem;font-weight:700;color:#111827;'>{d}</div>"
                    f"<div style='font-size:0.68rem;color:{dot};font-weight:800;'>{mi:.1f}</div></td>"
                )
            else:
                cells += f"<td style='padding:6px;text-align:center;border:1px solid #F3F4F6;color:#9CA3AF;font-size:0.72rem;'>{d}</td>"
        rows_html += f"<tr>{cells}</tr>"

    st.markdown(
        f"""
        <div class="rr-feed-card">
          <div class="rr-stat-label" style="margin-bottom:8px;">{now.strftime('%B %Y')} Training Log</div>
          <table style="width:100%;border-collapse:separate;border-spacing:4px;">
            <thead><tr style="font-size:0.68rem;color:#6B7280;">
              <th>M</th><th>T</th><th>W</th><th>T</th><th>F</th><th>S</th><th>S</th>
            </tr></thead>
            <tbody>{rows_html}</tbody>
          </table>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_h2h_pr_table(my_prs: dict, rival_name: str, rival_prs: dict, parse_fn):
    """Athletic.net-style side-by-side PR comparison table with green/red deltas."""
    rows = []
    for ev in ["800m", "1600m", "3200m", "5K"]:
        m_str = str(my_prs.get(ev, "") or "")
        r_str = str(rival_prs.get(ev, "") or "")
        m_s = parse_fn(m_str) if m_str else 0
        r_s = parse_fn(r_str) if r_str else 0
        if m_s > 0 and r_s > 0:
            diff = m_s - r_s
            delta = f"You -{abs(diff):.2f}s" if diff < 0 else (f"You +{abs(diff):.2f}s" if diff > 0 else "Tied")
        else:
            delta = "?"
        rows.append({"Event": ev, "You": m_str or "?", rival_name: r_str or "?", "Gap": delta})
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


def render_coach_resume(me: dict, pr_rows: list):
    """Clean white print-ready Athletic.net-style athlete resume."""
    chips = " ".join(
        f"<span class='rr-pill rr-pill-orange'>{ev}: <b>{mark}</b></span>"
        for ev, mark in pr_rows if mark
    ) or "<span style='color:#6B7280;font-size:0.85rem;'>No PRs saved yet.</span>"
    st.markdown(
        f"""
        <div class="rr-feed-card">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;">
            <div>
              <div style="font-size:1.25rem;font-weight:800;color:#111827;">{me.get('display_name') or me.get('username')}</div>
              <div style="font-size:0.85rem;color:#4B5563;">{me.get('team') or 'Unattached'} ? {me.get('city') or ''}</div>
            </div>
            <span class="rr-pill rr-pill-green">Coach Resume</span>
          </div>
          <div style="margin-top:12px;">{chips}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

def force_black_text():
    st.markdown(
        '''
        <style>
          /* Pure black text on white/light surfaces */
          html, body, [data-testid="stAppViewContainer"], [data-testid="stSidebar"],
          [data-testid="stMarkdownContainer"] p,
          [data-testid="stMarkdownContainer"] li,
          [data-testid="stMarkdownContainer"] h1,
          [data-testid="stMarkdownContainer"] h2,
          [data-testid="stMarkdownContainer"] h3,
          [data-testid="stMarkdownContainer"] h4,
          [data-testid="stCaptionContainer"],
          [data-testid="stMetricValue"],
          [data-testid="stMetricLabel"],
          .rr-stat-label, .rr-stat-val, .rr-footer,
          .anet-table th, .anet-table td,
          .sap-table th, .sap-table td {
            color: #000000 !important;
          }

          /* WHITE text inside ALL dark, green, orange, blue, or black bubbles/badges/buttons */
          .stButton > button[kind="primary"],
          .stButton > button[kind="primary"] *,
          .rr-vs-badge, .rr-vs-badge *,
          .anet-pr, .anet-pr *,
          .anet-sr, .anet-sr *,
          .sap-badge-g, .sap-badge-g *,
          .sap-badge-o, .sap-badge-o *,
          .sap-avatar, .sap-avatar *,
          .sa50-pill-dark, .sa50-pill-dark *,
          .sa50-pill-green, .sa50-pill-green *,
          .sa50-pill-orange, .sa50-pill-orange *,
          [data-baseweb="tooltip"], [data-baseweb="tooltip"] *,
          [data-testid="stToast"], [data-testid="stToast"] * {
            color: #FFFFFF !important;
          }

          /* Light gray/white pills ALWAYS keep black text */
          .rr-pill, .anet-flag, .sap-badge, .sa50-pill-light {
            background-color: #F3F4F6 !important;
            color: #000000 !important;
            border: 1px solid #D1D5DB !important;
          }

          /* Fix Streamlit dark bubbles / code / secondary buttons */
          .stButton > button[kind="secondary"] {
            background-color: #FFFFFF !important;
            color: #000000 !important;
            border: 1px solid #D1D5DB !important;
          }
          .stButton > button[kind="secondary"] * {
            color: #000000 !important;
          }
          code, pre {
            background-color: #F3F4F6 !important;
            color: #000000 !important;
            border: 1px solid #E5E7EB !important;
          }

          /* Tabs: black inactive, Athletic.net green active */
          button[data-baseweb="tab"] { color: #000000 !important; }
          button[data-baseweb="tab"][aria-selected="true"] {
            color: #007B33 !important;
            border-bottom: 3px solid #007B33 !important;
          }
        </style>
        ''',
        unsafe_allow_html=True,
    )

def render_ten_more_pack(conn, username: str):
    """10 additional Strava + Athletic.net + Rivals tools in crisp white/black theme."""
    st.subheader("?? Extra Training & Race Tools")
    cur = conn.cursor()

    # 1. Longest Run & Best Week Milestones
    cur.execute("SELECT COUNT(*), COALESCE(MAX(distance_mi), 0), COALESCE(SUM(distance_mi), 0) FROM runs WHERE username=?", (username,))
    tot_runs, max_run, tot_mi = cur.fetchone()
    cur.execute(
        """SELECT strftime('%Y-%W', run_date) AS yw, SUM(distance_mi) AS wk_mi
           FROM runs WHERE username=? GROUP BY yw ORDER BY wk_mi DESC LIMIT 1""",
        (username,),
    )
    _bw = cur.fetchone()
    best_wk = float(_bw[1]) if _bw and _bw[1] else 0.0

    c1, c2, c3 = st.columns(3)
    c1.metric("Longest Run", f"{float(max_run or 0):.1f} mi")
    c2.metric("Best Week", f"{best_wk:.1f} mi")
    c3.metric("Lifetime Runs", f"{int(tot_runs or 0)} ({float(tot_mi or 0):.0f} mi)")

    # 2. Meet Countdown Card
    with st.expander("?? Meet Countdown Card"):
        meet_name = st.text_input("Next Big Meet", value="League Finals", key="mc_name")
        meet_date = st.date_input("Meet Date", key="mc_date")
        days_left = (meet_date - datetime.utcnow().date()).days
        st.markdown(
            f"<div class='rr-feed-card' style='border-left:4px solid #FC4C02;'>"
            f"<div class='rr-stat-label'>Race Countdown</div>"
            f"<div class='rr-stat-val'>{max(0, days_left)} days until {meet_name}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    col_a, col_b = st.columns(2)
    with col_a:
        # 3. Elevation vs Flat-Equivalent Pace Adjuster
        with st.expander("?? Flat-Equivalent Pace Adjuster"):
            d_mi = st.number_input("Distance (mi)", min_value=0.5, max_value=50.0, value=5.0, step=0.5, key="elev_d")
            t_min = st.number_input("Time (min)", min_value=3.0, max_value=600.0, value=38.0, step=0.5, key="elev_t")
            elev_ft = st.number_input("Elevation Gain (ft)", min_value=0, max_value=15000, value=300, step=50, key="elev_g")
            adj_min = max(1.0, t_min - (elev_ft / 100.0) * 0.16)
            pace_s = (adj_min * 60.0) / max(0.1, d_mi)
            st.caption(f"Est. flat-equivalent pace: **{int(pace_s // 60)}:{int(pace_s % 60):02d} /mi**")

        # 4. Negative Split Checker
        with st.expander("? Negative Split Checker"):
            h1 = st.number_input("First Half (min)", min_value=1.0, max_value=300.0, value=10.5, step=0.05, key="ns_h1")
            h2 = st.number_input("Second Half (min)", min_value=1.0, max_value=300.0, value=10.2, step=0.05, key="ns_h2")
            diff_s = (h2 - h1) * 60.0
            if diff_s < 0:
                st.success(f"NEGATIVE SPLIT by **{abs(diff_s):.1f}s** ? strong close!")
            elif diff_s > 0:
                st.info(f"Positive split by **{diff_s:.1f}s**.")
            else:
                st.info("Even split ? right on pace!")

        # 5. Quick Recovery Check-In
        with st.expander("?? Recovery Check-In"):
            r_score = st.slider("How do your legs feel today? (1 = Beat, 5 = Fresh)", 1, 5, 4, key="rec_sl")
            msg = "Ready for a workout or hard effort." if r_score >= 4 else ("Keep today easy & relaxed." if r_score == 3 else "Prioritize recovery, sleep, and easy miles.")
            st.caption(f"**Readiness {r_score}/5:** {msg}")

    with col_b:
        # 6. 5-Zone Heart Rate Estimator
        with st.expander("?? 5-Zone Heart Rate Estimator"):
            age = st.number_input("Age", min_value=12, max_value=90, value=17, step=1, key="hr_age")
            max_hr = 208 - (0.7 * age)
            zones = [
                ("Z1 Recovery", f"{int(max_hr*0.50)}?{int(max_hr*0.60)} bpm"),
                ("Z2 Easy Aerobic", f"{int(max_hr*0.60)}?{int(max_hr*0.70)} bpm"),
                ("Z3 Tempo", f"{int(max_hr*0.70)}?{int(max_hr*0.80)} bpm"),
                ("Z4 Threshold", f"{int(max_hr*0.80)}?{int(max_hr*0.90)} bpm"),
                ("Z5 VO2 Max", f"{int(max_hr*0.90)}?{int(max_hr)} bpm"),
            ]
            st.dataframe(pd.DataFrame(zones, columns=["Zone", "HR Range"]), use_container_width=True, hide_index=True)

        # 7. Side-Quest Mini Duels
        with st.expander("?? Weekly Side-Quest Duels"):
            st.markdown(
                "<span class='rr-pill rr-pill-orange'>?? Most Elevation</span> "
                "<span class='rr-pill rr-pill-orange'>?? Early Bird (&lt;7:30 AM)</span> "
                "<span class='rr-pill rr-pill-orange'>?? 5+ Run Streak</span>",
                unsafe_allow_html=True,
            )

        # 8. Warmup/Cooldown Filter Info
        with st.expander("?? Short Run Filter"):
            min_mi = st.slider("Hide runs shorter than (mi)", 0.0, 3.0, 1.0, 0.25, key="short_filt")
            cur.execute("SELECT COUNT(*) FROM runs WHERE username=? AND distance_mi >= ?", (username, min_mi))
            st.caption(f"**{cur.fetchone()[0]}** logged runs meet the `{min_mi:.2f}+ mi` filter.")

    # 9. Shoe Retirement Progress Check
    with st.expander("?? Shoe Retirement Alert"):
        sh_name = st.text_input("Shoe Model", value="Daily Trainer", key="sh_n")
        sh_mi = st.number_input("Current Miles", min_value=0.0, max_value=1000.0, value=280.0, step=10.0, key="sh_m")
        sh_max = st.number_input("Retire At (mi)", min_value=100.0, max_value=800.0, value=400.0, step=50.0, key="sh_mx")
        pct = min(1.0, sh_mi / sh_max)
        st.progress(pct)
        if sh_mi >= sh_max * 0.9:
            st.warning(f"**{sh_name}** is at {sh_mi:.0f}/{sh_max:.0f} mi ? consider rotating a fresh pair soon.")
        else:
            st.caption(f"**{sh_name}:** {max(0.0, sh_max - sh_mi):.0f} miles left.")

    # 10. Coach Announcement Banner Preview
    with st.expander("?? Coach's Announcement Banner"):
        ann = st.text_input("Pinned Message", value="Saturday long run meets at 7:30 AM at the track gate.", key="ann_txt")
        st.markdown(
            f"<div class='rr-feed-card' style='border-left:4px solid #FC4C02;'>"
            f"<b>?? Team Notice:</b> {ann}</div>",
            unsafe_allow_html=True,
        )


def inject_athleticnet_theme():
    """Applies crisp Athletic.net-inspired white/black styling with #007B33 accents."""
    st.markdown(
        """
        <style>
          /* Athletic.net crisp white + pure black text base */
          html, body, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
            background-color: #FFFFFF !important;
            color: #000000 !important;
          }
          .anet-topbar {
            border-top: 4px solid #007B33;
            border-bottom: 1px solid #D1D5DB;
            padding: 10px 0 8px 0;
            margin-bottom: 14px;
            display: flex;
            justify-content: space-between;
            align-items: center;
          }
          .anet-wordmark {
            font-size: 1.35rem;
            font-weight: 900;
            letter-spacing: -0.02em;
            color: #000000 !important;
          }
          .anet-wordmark span { color: #007B33 !important; }
          .anet-section {
            font-size: 0.92rem;
            font-weight: 800;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: #000000 !important;
            border-bottom: 2px solid #007B33;
            padding-bottom: 4px;
            margin: 16px 0 10px 0;
          }
          .anet-table {
            width: 100%;
            border-collapse: collapse;
            font-size: 0.86rem;
            font-variant-numeric: tabular-nums;
            margin-bottom: 12px;
          }
          .anet-table th {
            background: #F3F4F6;
            color: #000000 !important;
            font-weight: 700;
            text-align: left;
            padding: 7px 10px;
            border: 1px solid #D1D5DB;
          }
          .anet-table td {
            color: #000000 !important;
            padding: 6px 10px;
            border: 1px solid #E5E7EB;
          }
          .anet-table tr:nth-child(even) td { background: #FAFAFA; }
          .anet-badge {
            display: inline-block;
            font-size: 0.68rem;
            font-weight: 800;
            padding: 1px 6px;
            border-radius: 3px;
            margin-left: 4px;
            vertical-align: middle;
          }
          .anet-pr { background: #007B33; color: #FFFFFF !important; }
          .anet-sr { background: #1D4ED8; color: #FFFFFF !important; }
          .anet-flag { background: #E5E7EB; color: #000000 !important; }
          button[data-baseweb="tab"][aria-selected="true"] {
            color: #007B33 !important;
            border-bottom: 3px solid #007B33 !important;
          }
          .stButton > button[kind="primary"] {
            background-color: #007B33 !important;
            color: #FFFFFF !important;
            border: none !important;
            border-radius: 4px !important;
          }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_athleticnet_20_pack(conn, me: dict, pr_rows: list):
    """Renders the Athletic.net-style athlete profile, PR tables, meet log, and 20 tools."""
    inject_athleticnet_theme()

    name = me.get("display_name") or me.get("username") or "Athlete"
    team = me.get("team") or "Unattached"
    city = me.get("city") or "CA"

    # 1. Athletic.net Top Bar & 2. Division/Grad Pill
    st.markdown(
        f"""
        <div class="anet-topbar">
          <div class="anet-wordmark">RUNNING<span>RIVALS</span> <small style="font-weight:600;font-size:0.75rem;">? Athletic Profile</small></div>
          <div><span class="anet-badge anet-pr">VARSITY</span> <span class="anet-badge anet-flag">Class of 2027</span></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 3. Bio & Season Summary Grid + 20. Print-Ready Resume Header
    st.markdown(
        f"""
        <table class="anet-table">
          <tr><th colspan="4">{name} ? Official Athlete Resume</th></tr>
          <tr>
            <td><b>School / Club:</b> {team}</td>
            <td><b>Location:</b> {city}</td>
            <td><b>Event Group:</b> Distance / Mid-D</td>
            <td><b>Status:</b> <span style="color:#007B33;font-weight:700;">Active</span></td>
          </tr>
        </table>
        """,
        unsafe_allow_html=True,
    )

    # 4. Compact PR Table (Outdoor / Indoor / XC tabs) + 5. PR/SR Badges + 6. Flags + 7. Verified Check
    st.markdown('<div class="anet-section">Personal Records (PR) &amp; Season Bests</div>', unsafe_allow_html=True)
    t_out, t_in, t_xc = st.tabs(["Outdoor Track", "Indoor Track", "Cross Country"])
    with t_out:
        ev_filter = st.selectbox("13. Event Filter", ["All", "800m", "1600m", "3200m", "400m"], key="anet_ev_filt")
        rows_html = ""
        for ev, mark in pr_rows:
            if ev_filter != "All" and ev_filter.lower() not in str(ev).lower():
                continue
            m_disp = mark if mark else "?"
            badges = "<span class='anet-badge anet-pr'>PR</span><span class='anet-badge anet-flag'>a</span> ?" if mark else ""
            rows_html += f"<tr><td><b>{ev}</b></td><td>{m_disp} {badges}</td><td>{m_disp}</td><td>2026 Season</td></tr>"
        if not rows_html:
            rows_html = "<tr><td colspan='4'>No marks entered for this filter yet.</td></tr>"
        st.markdown(
            f"<table class='anet-table'><thead><tr><th>Event</th><th>PR (All-Time)</th><th>SB (Season)</th><th>Season</th></tr></thead><tbody>{rows_html}</tbody></table>",
            unsafe_allow_html=True,
        )
    with t_in:
        st.caption("Add indoor marks in your Profile to populate this table.")
    with t_xc:
        st.caption("5K / 3-Mile XC course marks and mile splits appear here.")

    # 8. Meet Results Log + 14. Upcoming Meet Schedule
    st.markdown('<div class="anet-section">Meet Results &amp; Schedule</div>', unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown(
            """
            <table class="anet-table">
              <thead><tr><th>Date</th><th>Meet</th><th>Event</th><th>Mark</th><th>Pl</th></tr></thead>
              <tbody>
                <tr><td>Apr 18</td><td>League Dual #3</td><td>1600m</td><td><b>?</b> <span class="anet-badge anet-sr">SR</span></td><td>?</td></tr>
                <tr><td>May 02</td><td>Invitational</td><td>3200m</td><td><b>?</b> <span class="anet-badge anet-pr">PR</span></td><td>?</td></tr>
              </tbody>
            </table>
            """,
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            """
            <table class="anet-table">
              <thead><tr><th>Date</th><th>Upcoming Meet</th><th>Host</th><th>RSVP</th></tr></thead>
              <tbody>
                <tr><td>Feb 20</td><td>Season Opener</td><td>Home Track</td><td>In</td></tr>
                <tr><td>Mar 14</td><td>Spring Invite</td><td>TBD</td><td>Maybe</td></tr>
              </tbody>
            </table>
            """,
            unsafe_allow_html=True,
        )

    # 9. Year-by-Year Progression + 10. Team Record Board + 11. Rank Badges
    with st.expander("?? 9?12. Progression, Team Records, Ranks & Relay Splits"):
        st.markdown(
            "<span class='anet-badge anet-pr'>League Top 10</span> "
            "<span class='anet-badge anet-sr'>Section Qualifier Watch</span>",
            unsafe_allow_html=True,
        )
        prog_df = pd.DataFrame([
            {"Event": "800m", "Fr": "?", "So": "?", "Jr": "?", "Sr": "?", "School Record": "1:54.2a"},
            {"Event": "1600m", "Fr": "?", "So": "?", "Jr": "?", "Sr": "?", "School Record": "4:16.8a"},
            {"Event": "3200m", "Fr": "?", "So": "?", "Jr": "?", "Sr": "?", "School Record": "9:18.4a"},
        ])
        st.dataframe(prog_df, use_container_width=True, hide_index=True)

        st.caption("Relay Split Tracker (4x400m / 4x800m / DMR)")
        st.dataframe(
            pd.DataFrame([
                {"Relay": "4x400m", "Leg 1": "?", "Leg 2": "?", "Leg 3": "?", "Anchor": "?", "Total": "?"},
                {"Relay": "4x800m", "Leg 1": "?", "Leg 2": "?", "Leg 3": "?", "Anchor": "?", "Total": "?"},
            ]),
            use_container_width=True,
            hide_index=True,
        )

    # 15. Athlete Search + 17. XC Course Splits + 18. Roster + 19. Qualifying Standards
    with st.expander("?? 15?19. Roster Search, XC Splits & Qualifying Standards"):
        q = st.text_input("Search athlete / event / school", key="anet_q")
        cur = conn.cursor()
        cur.execute("SELECT username, COALESCE(display_name, username), COALESCE(team, 'Unattached') FROM users LIMIT 25")
        roster = [
            {"Athlete": dn, "Handle": f"@{un}", "School/Team": tm}
            for un, dn, tm in cur.fetchall()
            if not q or q.lower() in dn.lower() or q.lower() in tm.lower()
        ]
        st.dataframe(pd.DataFrame(roster) if roster else pd.DataFrame(columns=["Athlete", "Handle", "School/Team"]), use_container_width=True, hide_index=True)

        st.caption("XC 5K Split Breakdown")
        st.dataframe(pd.DataFrame([{"Course": "Home 5K", "Mile 1": "?", "Mile 2": "?", "Mile 3.1": "?", "Finish": "?"}]), use_container_width=True, hide_index=True)

        st.caption("Qualifying Time Standards (Boys / Girls Examples)")
        st.dataframe(
            pd.DataFrame([
                {"Event": "1600m", "Varsity": "4:45 / 5:45", "All-League": "4:30 / 5:25", "Section": "4:22 / 5:12"},
                {"Event": "3200m", "Varsity": "10:20 / 12:30", "All-League": "9:50 / 11:50", "Section": "9:30 / 11:20"},
            ]),
            use_container_width=True,
            hide_index=True,
        )

    st.caption("Legend: `a` = Auto-timed (FAT) ? `h` = Hand-timed ? `w` = Wind-aided ? `PR` = Personal Record ? `SR` = Season Record")
