"""Athletic.net 100-Feature Power Pack for Running Rivals (crisp white/black/#007B33)."""
from datetime import datetime
import json
import pandas as pd
import streamlit as st


def inject_anet_print_and_ux_css(dense: bool = False):
    pad = "3px 6px" if dense else "7px 10px"
    st.markdown(
        f"""
        <style>
          .anet-table td, .anet-table th {{ padding: {pad} !important; color: #000000 !important; }}
          .anet-crumb {{ font-size: 0.78rem; color: #000000 !important; margin-bottom: 8px; }}
          .anet-crumb a {{ color: #007B33 !important; text-decoration: none; font-weight: 700; }}
          .anet-card {{
            background: #FFFFFF;
            border: 1px solid #D1D5DB;
            border-left: 4px solid #007B33;
            border-radius: 6px;
            padding: 12px 14px;
            margin-bottom: 10px;
            color: #000000 !important;
          }}
          @media print {{
            [data-testid="stSidebar"], [data-testid="stHeader"], .stButton, footer {{
              display: none !important;
            }}
            .block-container {{ max-width: 100% !important; padding: 0 !important; }}
          }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def _fmt_sec(sec: float) -> str:
    sec = max(0.0, float(sec))
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m}:{s:05.2f}" if m > 0 else f"{s:.2f}"


def _parse_time_str(txt: str) -> float:
    txt = str(txt or "").strip()
    if not txt:
        return 0.0
    if ":" in txt:
        parts = txt.split(":")
        try:
            return float(parts[0]) * 60.0 + float(parts[1])
        except ValueError:
            return 0.0
    # Smart auto-format fallback (e.g. 4421 -> 4:42.1)
    digits = "".join(c for c in txt if c.isdigit())
    if len(digits) == 4:
        return int(digits[0]) * 60.0 + float(digits[1:3] + "." + digits[3])
    try:
        return float(txt)
    except ValueError:
        return 0.0


def render_anet_100_pack(conn, me: dict):
    """Renders all 6 suites of Athletic.net + Strava + Rivals tools in crisp white/black."""
    team = me.get("team") or "Unattached"
    name = me.get("display_name") or me.get("username") or "Athlete"

    top_l, top_r = st.columns([3, 1])
    with top_l:
        st.markdown(
            f'<div class="anet-crumb">Home &gt; California &gt; {team} &gt; <b>{name}</b></div>',
            unsafe_allow_html=True,
        )
    with top_r:
        dense = st.checkbox("Dense Table Mode", value=False, key="a100_dense")
    inject_anet_print_and_ux_css(dense=dense)

    st.markdown("## Athletic.net + Rivals Power Suite")

    t1, t2, t3, t4, t5, t6 = st.tabs([
        "1. Meet Day",
        "2. XC Tools",
        "3. Analytics",
        "4. Rivals Game",
        "5. Coach Hub",
        "6. UX & Backup",
    ])

    # ---------- TAB 1: LIVE MEET DAY SUITE ----------
    with t1:
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("#### Dual / Invite Team Score")
            mode = st.radio("Scoring", ["Dual (5-3-1)", "Invite (10-8-6-5-4-3-2-1)"], horizontal=True, key="m_mode")
            places_raw = st.text_input("Your team's finishing places (comma-sep)", "1, 3, 4, 2", key="m_pl")
            pts_map = {1: 5, 2: 3, 3: 1} if "Dual" in mode else {1: 10, 2: 8, 3: 6, 4: 5, 5: 4, 6: 3, 7: 2, 8: 1}
            places = [int(x.strip()) for x in places_raw.split(",") if x.strip().isdigit()]
            total_pts = sum(pts_map.get(p, 0) for p in places)
            st.metric("Team Points", f"{total_pts} pts")

            st.markdown("#### Hand-Time to FAT Converter")
            ht = st.number_input("Hand Time (sec)", min_value=5.0, max_value=120.0, value=11.40, step=0.01, key="m_ht")
            st.caption(f"Official FAT equivalent (`+0.24s`): **{ht + 0.24:.2f}a**")

        with c2:
            st.markdown("#### Seed vs. Actual Delta")
            s_in = st.text_input("Seed Time", "4:45.00", key="m_seed")
            a_in = st.text_input("Actual Finish", "4:41.80", key="m_act")
            ds = _parse_time_str(a_in) - _parse_time_str(s_in)
            if _parse_time_str(s_in) > 0 and _parse_time_str(a_in) > 0:
                if ds < 0:
                    st.success(f"Beat seed by **{abs(ds):.2f}s**!")
                else:
                    st.info(f"Delta vs seed: **+{ds:.2f}s**")

            st.markdown("#### Meet Day Packing Checklist")
            for item in ["Spikes & 1/4\" pyramids", "Singlet & shorts", "4 bib pins", "Water + electrolytes", "Warmup & extra socks"]:
                st.checkbox(item, key=f"pack_{item[:6]}")

        with st.expander("Relay Exchange Split Logger & Heat Lane Generator"):
            legs = st.text_input("Relay legs (comma-sep)", "56.2, 57.0, 55.8, 54.4", key="m_rel")
            lvals = [_parse_time_str(x) for x in legs.split(",") if x.strip()]
            if lvals:
                st.caption(f"Total Relay Time: **{_fmt_sec(sum(lvals))}**")
            seeds = st.text_input("8-Runner Lane Seeds (comma-sep)", "4:30, 4:32, 4:35, 4:38, 4:40, 4:42, 4:45, 4:48", key="m_lanes")
            slist = sorted([x.strip() for x in seeds.split(",") if x.strip()], key=_parse_time_str)
            lane_order = [4, 5, 3, 6, 2, 7, 1, 8]
            rows = [{"Lane": lane_order[i], "Seed": slist[i]} for i in range(min(len(slist), 8))]
            if rows:
                st.dataframe(pd.DataFrame(rows).sort_values("Lane"), use_container_width=True, hide_index=True)

    # ---------- TAB 2: XC CHAMPIONSHIP TOOLS ----------
    with t2:
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("#### XC 5-Scorer + 1–5 Spread")
            xc_places = st.text_input("Team Top 7 Places", "2, 5, 9, 14, 18, 22, 31", key="xc_pl")
            xp = [int(x.strip()) for x in xc_places.split(",") if x.strip().isdigit()]
            if len(xp) >= 5:
                score = sum(xp[:5])
                badge = " — PERFECT SWEEP!" if score == 15 else ""
                st.metric("XC Team Score (Low Wins)", f"{score} pts{badge}")
                if len(xp) >= 6:
                    st.caption(f"6th-runner displacer / tiebreaker: **#{xp[5]}**")

            xc_times = st.text_input("Top 5 Times (comma-sep)", "15:40, 15:52, 16:08, 16:15, 16:28", key="xc_tm")
            xt = [_parse_time_str(x) for x in xc_times.split(",") if _parse_time_str(x) > 0]
            if len(xt) >= 2:
                st.caption(f"1–5 Spread (Compression): **{_fmt_sec(max(xt) - min(xt))}**")

        with c2:
            st.markdown("#### 3-Mile ↔ 5K Converter")
            t3m = st.text_input("3-Mile Time", "15:30", key="xc_3m")
            sec3 = _parse_time_str(t3m)
            if sec3 > 0:
                st.caption(f"Est. 5K equivalent (×1.036): **{_fmt_sec(sec3 * 1.036)}**")

            st.markdown("#### Course Difficulty Adjuster")
            raw_5k = st.text_input("Hilly Course 5K", "17:10", key="xc_h5k")
            rating = st.slider("Course Difficulty Offset (sec faster on flat)", 0, 90, 25, key="xc_off")
            if _parse_time_str(raw_5k) > 0:
                st.caption(f"Flat-equivalent 5K: **{_fmt_sec(_parse_time_str(raw_5k) - rating)}**")

    # ---------- TAB 3: DEEP ANALYTICS & RANKINGS ----------
    with t3:
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("#### Event Equivalence Chart (Riegel)")
            ref_1600 = st.text_input("Your 1600m PR", "4:45.00", key="an_1600")
            s16 = _parse_time_str(ref_1600)
            if s16 > 0:
                eq = [
                    {"Event": "400m", "Est. Mark": _fmt_sec(s16 * (0.2485 / 0.994) ** 1.06)},
                    {"Event": "800m", "Est. Mark": _fmt_sec(s16 * (0.497 / 0.994) ** 1.06)},
                    {"Event": "1600m", "Est. Mark": _fmt_sec(s16)},
                    {"Event": "3200m", "Est. Mark": _fmt_sec(s16 * (1.988 / 0.994) ** 1.06)},
                    {"Event": "5K", "Est. Mark": _fmt_sec(s16 * (3.107 / 0.994) ** 1.06)},
                ]
                st.dataframe(pd.DataFrame(eq), use_container_width=True, hide_index=True)

        with c2:
            st.markdown("#### Indoor-to-Outdoor & Altitude Adjuster")
            in_t = st.text_input("Indoor 1600m / Mile", "4:42.00", key="an_ind")
            alt_ft = st.number_input("Altitude (ft)", min_value=0, max_value=10000, value=0, step=500, key="an_alt")
            if _parse_time_str(in_t) > 0:
                out_est = _parse_time_str(in_t) - 1.5 - (alt_ft / 1000.0) * 0.9
                st.caption(f"Sea-level Outdoor equivalent: **{_fmt_sec(out_est)}**")

            st.markdown("#### Milestone Badges")
            if s16 > 0:
                st.markdown(
                    f"{'✅' if s16 < 300 else '⬜'} Sub-5:00 Miler &nbsp;|&nbsp; "
                    f"{'✅' if s16 < 270 else '⬜'} Sub-4:30 Miler &nbsp;|&nbsp; "
                    f"{'✅' if s16 < 260 else '⬜'} Sub-4:20 Miler"
                )

    # ---------- TAB 4: RIVALS GAME ----------
    with t4:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*), COALESCE(SUM(distance_mi), 0) FROM runs WHERE username=?", (me.get("username", ""),))
        n_runs, tot_mi = cur.fetchone()
        tot_mi = float(tot_mi or 0)
        tier = "Champion" if tot_mi >= 500 else ("All-League" if tot_mi >= 250 else ("Gold" if tot_mi >= 100 else ("Silver" if tot_mi >= 40 else "Bronze")))
        st.markdown(
            f'<div class="anet-card"><b>Rival Tier Ladder:</b> {tier} Tier &nbsp;•&nbsp; '
            f'{tot_mi:.1f} lifetime mi across {int(n_runs or 0)} runs</div>',
            unsafe_allow_html=True,
        )
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("#### 2v2 Co-Op Weekly Duel")
            a1 = st.number_input("You (mi)", 0.0, 150.0, 22.0, 1.0, key="rv_a1")
            a2 = st.number_input("Teammate (mi)", 0.0, 150.0, 19.0, 1.0, key="rv_a2")
            b1 = st.number_input("Rival 1 (mi)", 0.0, 150.0, 20.0, 1.0, key="rv_b1")
            b2 = st.number_input("Rival 2 (mi)", 0.0, 150.0, 18.0, 1.0, key="rv_b2")
            st.caption(f"Team Score: **Your Duo {a1+a2:.1f} mi** vs **Rivals {b1+b2:.1f} mi**")
        with c2:
            st.markdown("#### Weekly Bounties & Streak Shield")
            st.checkbox("Bounty: Log 2+ negative-split runs", key="bnt_1")
            st.checkbox("Bounty: Complete 1 run before 7:30 AM", key="bnt_2")
            st.checkbox("Use Monthly Streak Shield (taper week)", key="bnt_sh")

    # ---------- TAB 5: COACH & TEAM HUB ----------
    with t5:
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("#### Mon–Sun Assigned Workout Plan")
            plan = pd.DataFrame([
                {"Day": "Mon", "Workout": "Easy 4–5 mi + strides"},
                {"Day": "Tue", "Workout": "Track: 6×400m @ 1600m pace"},
                {"Day": "Wed", "Workout": "Recovery 3–4 mi"},
                {"Day": "Thu", "Workout": "Tempo 20 min @ threshold"},
                {"Day": "Fri", "Workout": "Pre-meet shakeout 2–3 mi"},
                {"Day": "Sat", "Workout": "Meet / Long Run"},
                {"Day": "Sun", "Workout": "Rest / Easy cross-train"},
            ])
            st.dataframe(plan, use_container_width=True, hide_index=True)
        with c2:
            st.markdown("#### Bus Departure & Meet Itinerary")
            bus_t = st.text_input("Bus Leaves", "7:15 AM", key="co_bus")
            wu_t = st.text_input("Warmup Starts", "8:30 AM", key="co_wu")
            race_t = st.text_input("First Race", "9:30 AM", key="co_race")
            st.markdown(
                f'<div class="anet-card"><b>Meet Itinerary</b><br>'
                f'🚌 Bus: {bus_t} &nbsp;•&nbsp; 🔥 Warmup: {wu_t} &nbsp;•&nbsp; 🏁 Race: {race_t}</div>',
                unsafe_allow_html=True,
            )

            st.markdown("#### Mile-a-Thon Fundraiser")
            pledge = st.number_input("Pledge per mile ($)", 0.0, 20.0, 1.0, 0.25, key="co_pl")
            st.caption(f"Current raised (at {tot_mi:.1f} mi): **${tot_mi * pledge:.2f}**")

    # ---------- TAB 6: UX & FULL BACKUP ----------
    with t6:
        st.markdown("#### Smart PR Auto-Formatter")
        raw_pr = st.text_input("Type digits (e.g. 4421 -> 4:42.1)", "4421", key="ux_raw")
        st.caption(f"Formatted: **{_fmt_sec(_parse_time_str(raw_pr))}**")

        st.markdown("#### Full Data Backup (CSV / JSON)")
        cur.execute("SELECT run_date, distance_mi, duration_min, run_type, notes FROM runs WHERE username=? ORDER BY run_date DESC", (me.get("username", ""),))
        run_rows = cur.fetchall()
        df_exp = pd.DataFrame(run_rows, columns=["run_date", "distance_mi", "duration_min", "run_type", "notes"])
        bc1, bc2 = st.columns(2)
        bc1.download_button("Download Runs CSV", df_exp.to_csv(index=False).encode("utf-8"), "running_rivals_backup.csv", "text/csv")
        bc2.download_button("Download Runs JSON", json.dumps(df_exp.to_dict(orient="records"), indent=2).encode("utf-8"), "running_rivals_backup.json", "application/json")
        st.caption("Tip: Press `Ctrl+P` anywhere in this app to print a clean white Athletic.net-ready sheet.")
