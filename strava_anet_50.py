"""50-Upgrade Strava + Athletic.net + Rivals Pack (High-Contrast White/Black)."""
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st


def inject_sa50_css():
    st.markdown(
        """
        <style>
          .sa50-card {
            background: #FFFFFF;
            border: 1px solid #D1D5DB;
            border-radius: 10px;
            padding: 12px 14px;
            margin-bottom: 10px;
            color: #000000;
          }
          .sa50-pill {
            display: inline-block;
            font-size: 0.72rem;
            font-weight: 800;
            padding: 3px 9px;
            border-radius: 999px;
            margin: 2px 4px 2px 0;
          }
          .sa50-pill-light { background: #F3F4F6; color: #000000 !important; border: 1px solid #D1D5DB; }
          .sa50-pill-dark { background: #111827; color: #FFFFFF !important; }
          .sa50-pill-green { background: #007B33; color: #FFFFFF !important; }
          .sa50-pill-orange { background: #FC4C02; color: #FFFFFF !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _fmt_sec(s: float) -> str:
    s = max(0.0, float(s))
    m = int(s // 60)
    r = s - m * 60
    return f"{m}:{r:05.2f}" if m > 0 else f"{r:.2f}"


def render_sa50_pack(conn, me: dict):
    inject_sa50_css()
    cur = conn.cursor()
    user = me.get("username", "")
    name = me.get("display_name") or user or "Athlete"

    st.markdown("## Strava × Athletic.net — 50-Upgrade Suite")

    t1, t2, t3, t4, t5, t6 = st.tabs([
        "Feed (1–10)",
        "PRs & Flags (11–20)",
        "Rivals (21–30)",
        "Team & Meets (31–40)",
        "Pace Lab (41–45)",
        "UX & Export (46–50)",
    ])

    # 1–10: Activity Feed Polish
    with t1:
        c1, c2 = st.columns(2)
        with c1:
            min_mi = st.slider("Hide runs shorter than (mi)", 0.0, 3.0, 0.0, 0.25, key="sa50_min")
            rtype = st.selectbox("Run Type Filter", ["All", "Easy", "Workout", "Tempo", "Long Run", "Race", "Recovery"], key="sa50_rt")
        with c2:
            weather = st.selectbox("Weather Tag", ["☀️ Clear", "☁️ Cloudy", "🌧️ Rain", "🌬️ Windy", "🥵 Hot"], key="sa50_wx")
            rpe = st.slider("Perceived Effort (RPE)", 1, 10, 5, key="sa50_rpe")
        cur.execute(
            "SELECT run_date, distance_mi, duration_min, COALESCE(run_type,'Easy') FROM runs WHERE username=? AND distance_mi>=? ORDER BY run_date DESC LIMIT 10",
            (user, min_mi),
        )
        rows = [r for r in cur.fetchall() if rtype == "All" or r[3].lower() == rtype.lower()]
        if rows:
            df = pd.DataFrame(rows, columns=["Date", "Miles", "Minutes", "Type"])
            st.dataframe(df, use_container_width=True, hide_index=True)
        else:
            st.info("No runs match that filter yet.")
        st.markdown(
            f"<span class='sa50-pill sa50-pill-light'>{weather}</span>"
            f"<span class='sa50-pill sa50-pill-orange'>RPE {rpe}/10</span>"
            f"<span class='sa50-pill sa50-pill-green'>Double-Run Ready</span>",
            unsafe_allow_html=True,
        )

    # 11–20: PRs & Season Bests
    with t2:
        st.markdown(
            "<span class='sa50-pill sa50-pill-green'>PR</span> "
            "<span class='sa50-pill sa50-pill-dark'>SR</span> "
            "<span class='sa50-pill sa50-pill-light'>a = Auto FAT</span> "
            "<span class='sa50-pill sa50-pill-light'>h = Hand</span> "
            "<span class='sa50-pill sa50-pill-light'>w = Wind</span>",
            unsafe_allow_html=True,
        )
        pr_df = pd.DataFrame([
            {"Event": "800m", "PR": "—", "SB": "—", "Status": "Ready"},
            {"Event": "1600m", "PR": "—", "SB": "—", "Status": "Ready"},
            {"Event": "3200m", "PR": "—", "SB": "—", "Status": "Ready"},
            {"Event": "5K XC", "PR": "—", "SB": "—", "Status": "Ready"},
        ])
        st.dataframe(pr_df, use_container_width=True, hide_index=True)

    # 21–30: Rivals & Duels
    with t3:
        c1, c2 = st.columns(2)
        with c1:
            my_wk = st.number_input("Your Weekly Miles", 0.0, 150.0, 20.0, 1.0, key="sa50_mw")
            rv_wk = st.number_input("Rival Weekly Miles", 0.0, 150.0, 18.0, 1.0, key="sa50_rw")
            gap = my_wk - rv_wk
            st.success(f"You lead by {gap:.1f} mi!" if gap > 0 else (f"You trail by {abs(gap):.1f} mi." if gap < 0 else "Dead even!"))
        with c2:
            st.markdown("**Quick Friendly Nudges**")
            st.markdown(
                "<span class='sa50-pill sa50-pill-light'>Nice run!</span> "
                "<span class='sa50-pill sa50-pill-light'>See you on the track</span> "
                "<span class='sa50-pill sa50-pill-orange'>Rematch?</span>",
                unsafe_allow_html=True,
            )

    # 31–40: Team & Meets
    with t4:
        since = (datetime.utcnow().date() - timedelta(days=6)).isoformat()
        cur.execute("SELECT COUNT(*), COALESCE(SUM(distance_mi),0) FROM runs WHERE run_date>=?", (since,))
        t_runs, t_mi = cur.fetchone()
        c1, c2, c3 = st.columns(3)
        c1.metric("Team Runs (7d)", int(t_runs or 0))
        c2.metric("Team Miles (7d)", f"{float(t_mi or 0):.1f} mi")
        c3.metric("Next Meet RSVP", "In / Maybe / Out")
        st.caption("Meet Countdown: Update your target meet in Meet Day Suite anytime.")

    # 41–45: Pace & Splits Lab
    with t5:
        c1, c2 = st.columns(2)
        with c1:
            p400 = st.number_input("Target 400m (sec)", 45.0, 180.0, 72.0, 1.0, key="sa50_400")
            st.dataframe(pd.DataFrame([
                {"Dist": "200m", "Split": f"{p400*0.5:.1f}s"},
                {"Dist": "400m", "Split": f"{p400:.1f}s"},
                {"Dist": "800m", "Split": _fmt_sec(p400*2)},
                {"Dist": "1600m", "Split": _fmt_sec(p400*4)},
            ]), use_container_width=True, hide_index=True)
        with c2:
            age = st.number_input("Age (for HR zones)", 12, 85, 17, 1, key="sa50_age")
            mhr = 208 - 0.7 * age
            st.dataframe(pd.DataFrame([
                {"Zone": "Z2 Easy", "BPM": f"{int(mhr*0.60)}–{int(mhr*0.70)}"},
                {"Zone": "Z3 Tempo", "BPM": f"{int(mhr*0.70)}–{int(mhr*0.80)}"},
                {"Zone": "Z4 Threshold", "BPM": f"{int(mhr*0.80)}–{int(mhr*0.90)}"},
                {"Zone": "Z5 VO2", "BPM": f"{int(mhr*0.90)}–{int(mhr)}"},
            ]), use_container_width=True, hide_index=True)

    # 46–50: UX & Export
    with t6:
        st.markdown(
            f"<div class='sa50-card'><b>High-Contrast Badge Preview:</b> "
            f"<span class='sa50-pill sa50-pill-light'>Light</span>"
            f"<span class='sa50-pill sa50-pill-dark'>Dark</span>"
            f"<span class='sa50-pill sa50-pill-green'>Green</span>"
            f"<span class='sa50-pill sa50-pill-orange'>Orange</span></div>",
            unsafe_allow_html=True,
        )
        cur.execute("SELECT run_date, distance_mi, duration_min, COALESCE(run_type,'Easy') FROM runs WHERE username=? ORDER BY run_date DESC", (user,))
        exp_df = pd.DataFrame(cur.fetchall(), columns=["run_date", "distance_mi", "duration_min", "run_type"])
        st.download_button("Download My Runs CSV", exp_df.to_csv(index=False).encode("utf-8"), f"{user or 'runs'}_export.csv", "text/csv")
        st.caption(f"Signed in as **{name}** • Press `Ctrl+P` to print clean white Athletic.net sheets.")
