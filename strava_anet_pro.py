"""Strava + Athletic.net Pro Upgrade Pack (Pure White #FFFFFF / Black #000000)."""
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st


def inject_pro_css():
    st.markdown(
        """
        <style>
          /* Pure white + pure black base */
          .sap-shell {
            background: #FFFFFF;
            border: 1px solid #D1D5DB;
            border-radius: 10px;
            padding: 16px 18px;
            margin-bottom: 14px;
            color: #000000 !important;
          }
          .sap-hero {
            border-top: 4px solid #007B33;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 10px;
          }
          .sap-brand {
            font-size: 1.4rem;
            font-weight: 900;
            letter-spacing: -0.02em;
            color: #000000 !important;
          }
          .sap-brand .g { color: #007B33 !important; }
          .sap-brand .o { color: #FC4C02 !important; }
          .sap-badge {
            display: inline-block;
            font-size: 0.72rem;
            font-weight: 800;
            padding: 3px 9px;
            border-radius: 999px;
            margin-left: 4px;
            border: 1px solid #D1D5DB;
            background: #F3F4F6;
            color: #000000 !important;
          }
          .sap-badge-g { background: #007B33; color: #FFFFFF !important; border-color: #007B33; }
          .sap-badge-o { background: #FC4C02; color: #FFFFFF !important; border-color: #FC4C02; }

          /* Strava-style activity card */
          .sap-act {
            background: #FFFFFF;
            border: 1px solid #E5E7EB;
            border-radius: 12px;
            padding: 14px 16px;
            margin-bottom: 10px;
            box-shadow: 0 1px 2px rgba(0,0,0,0.04);
            color: #000000 !important;
          }
          .sap-act-head {
            display: flex;
            align-items: center;
            gap: 10px;
            margin-bottom: 8px;
          }
          .sap-avatar {
            width: 36px;
            height: 36px;
            border-radius: 50%;
            background: #007B33;
            color: #FFFFFF !important;
            display: flex;
            align-items: center;
            justify-content: center;
            font-weight: 800;
            font-size: 0.85rem;
            flex-shrink: 0;
          }
          .sap-act-title {
            font-size: 1.05rem;
            font-weight: 800;
            color: #000000 !important;
            margin: 2px 0 8px 0;
          }
          .sap-stats {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 8px;
            padding: 8px 0;
            border-top: 1px solid #F3F4F6;
            border-bottom: 1px solid #F3F4F6;
            font-variant-numeric: tabular-nums;
          }
          .sap-lbl { font-size: 0.68rem; text-transform: uppercase; font-weight: 700; color: #000000 !important; opacity: 0.65; }
          .sap-val { font-size: 1.1rem; font-weight: 900; color: #000000 !important; }
          .sap-meta { font-size: 0.78rem; color: #000000 !important; opacity: 0.75; margin-top: 6px; }

          /* Athletic.net compact table */
          .sap-table {
            width: 100%;
            border-collapse: collapse;
            font-size: 0.85rem;
            font-variant-numeric: tabular-nums;
            margin-top: 6px;
          }
          .sap-table th {
            background: #F3F4F6;
            color: #000000 !important;
            font-weight: 800;
            text-align: left;
            padding: 7px 10px;
            border: 1px solid #D1D5DB;
          }
          .sap-table td {
            color: #000000 !important;
            padding: 6px 10px;
            border: 1px solid #E5E7EB;
          }
          .sap-table tr:nth-child(even) td { background: #FAFAFA; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _fmt_pace(dist_mi: float, dur_min: float) -> str:
    if dist_mi <= 0 or dur_min <= 0:
        return "—"
    sec_per_mi = (dur_min * 60.0) / dist_mi
    return f"{int(sec_per_mi // 60)}:{int(sec_per_mi % 60):02d} /mi"


def _fmt_dur(dur_min: float) -> str:
    if dur_min <= 0:
        return "—"
    total_s = int(round(dur_min * 60))
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m}:{s:02d}"


def render_strava_anet_pro(conn, me: dict):
    inject_pro_css()
    cur = conn.cursor()
    my_user = me.get("username", "")
    my_name = me.get("display_name") or my_user or "Athlete"
    my_team = me.get("team") or "Unattached"

    # Hero Strava + Athletic.net Hybrid Header
    st.markdown(
        f"""
        <div class="sap-shell sap-hero">
          <div>
            <div class="sap-brand">RUNNING<span class="g">RIVALS</span> <span class="o">PRO</span></div>
            <div style="font-size:0.84rem;color:#000000;"><b>{my_name}</b> &nbsp;•&nbsp; {my_team} &nbsp;•&nbsp; Strava Feed × Athletic.net Stats</div>
          </div>
          <div>
            <span class="sap-badge sap-badge-g">ATHLETIC.NET</span>
            <span class="sap-badge sap-badge-o">STRAVA</span>
            <span class="sap-badge">RIVALS</span>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    tab_feed, tab_ranks, tab_trends = st.tabs([
        "🏃 Strava-Style Feed",
        "🏆 Athletic.net Rankings",
        "📊 4-Week Effort & Trends",
    ])

    # ---- TAB 1: STRAVA-STYLE ACTIVITY FEED ----
    with tab_feed:
        c1, c2 = st.columns([2, 1])
        with c1:
            q = st.text_input("Search runs or athletes", placeholder="e.g. tempo, long run, name...", key="sap_q")
        with c2:
            scope = st.selectbox("Filter", ["All Athletes", "My Runs Only"], key="sap_scope")

        if scope == "My Runs Only":
            cur.execute(
                """SELECT r.username, COALESCE(u.display_name, r.username), COALESCE(u.team, 'Unattached'),
                          r.run_date, r.distance_mi, r.duration_min, COALESCE(r.run_type, 'Easy'), COALESCE(r.notes, '')
                   FROM runs r LEFT JOIN users u ON r.username = u.username
                   WHERE r.username = ?
                   ORDER BY r.run_date DESC LIMIT 20""",
                (my_user,),
            )
        else:
            cur.execute(
                """SELECT r.username, COALESCE(u.display_name, r.username), COALESCE(u.team, 'Unattached'),
                          r.run_date, r.distance_mi, r.duration_min, COALESCE(r.run_type, 'Easy'), COALESCE(r.notes, '')
                   FROM runs r LEFT JOIN users u ON r.username = u.username
                   ORDER BY r.run_date DESC LIMIT 25"""
            )
        rows = cur.fetchall()
        shown = 0
        for un, dn, tm, rdate, dmi, dmin, rtype, notes in rows:
            blob = f"{dn} {tm} {rtype} {notes}".lower()
            if q and q.lower() not in blob:
                continue
            dmi_f = float(dmi or 0)
            dmin_f = float(dmin or 0)
            initials = "".join(p[0] for p in str(dn).split()[:2]).upper() or "R"
            badge_cls = "sap-badge-o" if rtype.lower() in ("workout", "tempo", "race") else "sap-badge-g"
            title = f"{rtype} Run" if not notes else (notes[:42] + ("…" if len(notes) > 42 else ""))
            st.markdown(
                f"""
                <div class="sap-act">
                  <div class="sap-act-head">
                    <div class="sap-avatar">{initials}</div>
                    <div>
                      <div style="font-weight:800;font-size:0.9rem;color:#000000;">{dn} <span class="sap-badge {badge_cls}">{rtype}</span></div>
                      <div style="font-size:0.75rem;color:#000000;opacity:0.7;">{tm} &nbsp;•&nbsp; {rdate}</div>
                    </div>
                  </div>
                  <div class="sap-act-title">{title}</div>
                  <div class="sap-stats">
                    <div><div class="sap-lbl">Distance</div><div class="sap-val">{dmi_f:.2f} mi</div></div>
                    <div><div class="sap-lbl">Pace</div><div class="sap-val">{_fmt_pace(dmi_f, dmin_f)}</div></div>
                    <div><div class="sap-lbl">Time</div><div class="sap-val">{_fmt_dur(dmin_f)}</div></div>
                  </div>
                  <div class="sap-meta">@{un} &nbsp;•&nbsp; Logged on Running Rivals</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            shown += 1
        if shown == 0:
            st.info("No matching runs found. Log a run above or clear your search!")

    # ---- TAB 2: ATHLETIC.NET RANKINGS ----
    with tab_ranks:
        rng = st.radio("Window", ["Last 7 Days", "All-Time"], horizontal=True, key="sap_rng")
        if rng == "Last 7 Days":
            since = (datetime.utcnow().date() - timedelta(days=6)).isoformat()
            cur.execute(
                """SELECT COALESCE(u.display_name, r.username), COALESCE(u.team, 'Unattached'),
                          COUNT(*), SUM(r.distance_mi), SUM(r.duration_min)
                   FROM runs r LEFT JOIN users u ON r.username = u.username
                   WHERE r.run_date >= ?
                   GROUP BY r.username ORDER BY SUM(r.distance_mi) DESC LIMIT 25""",
                (since,),
            )
        else:
            cur.execute(
                """SELECT COALESCE(u.display_name, r.username), COALESCE(u.team, 'Unattached'),
                          COUNT(*), SUM(r.distance_mi), SUM(r.duration_min)
                   FROM runs r LEFT JOIN users u ON r.username = u.username
                   GROUP BY r.username ORDER BY SUM(r.distance_mi) DESC LIMIT 25"""
            )
        rk_rows = cur.fetchall()
        if rk_rows:
            body_html = ""
            for idx, (dn, tm, cnt, smi, smin) in enumerate(rk_rows, start=1):
                smi_f = float(smi or 0)
                smin_f = float(smin or 0)
                rank_badge = f"<span class='sap-badge sap-badge-o'>#{idx}</span>" if idx <= 3 else f"#{idx}"
                body_html += (
                    f"<tr><td>{rank_badge}</td><td><b>{dn}</b></td><td>{tm}</td>"
                    f"<td>{int(cnt)}</td><td><b>{smi_f:.1f} mi</b></td><td>{_fmt_pace(smi_f, smin_f)}</td></tr>"
                )
            st.markdown(
                f"""
                <table class="sap-table">
                  <thead><tr><th>Rank</th><th>Athlete</th><th>Team</th><th>Runs</th><th>Miles</th><th>Avg Pace</th></tr></thead>
                  <tbody>{body_html}</tbody>
                </table>
                """,
                unsafe_allow_html=True,
            )
        else:
            st.caption("No leaderboard runs yet for this window.")

    # ---- TAB 3: 4-WEEK EFFORT & TRENDS ----
    with tab_trends:
        today = datetime.utcnow().date()
        wk_data = []
        for w in range(3, -1, -1):
            start = today - timedelta(days=today.weekday() + 7 * w)
            end = start + timedelta(days=6)
            cur.execute(
                "SELECT COUNT(*), COALESCE(SUM(distance_mi), 0) FROM runs WHERE username=? AND run_date BETWEEN ? AND ?",
                (my_user, start.isoformat(), end.isoformat()),
            )
            cnt, mi = cur.fetchone()
            wk_data.append({"Week": start.strftime("%b %d"), "Miles": round(float(mi or 0), 1), "Runs": int(cnt or 0)})

        df_tr = pd.DataFrame(wk_data)
        c1, c2, c3 = st.columns(3)
        c1.metric("This Week", f"{wk_data[-1]['Miles']:.1f} mi")
        c2.metric("4-Week Total", f"{sum(x['Miles'] for x in wk_data):.1f} mi")
        c3.metric("Avg / Week", f"{sum(x['Miles'] for x in wk_data)/4.0:.1f} mi")
        st.bar_chart(df_tr.set_index("Week")["Miles"])
