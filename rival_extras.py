"""
Running Rivals — Part 2: Deep Rivalry Analytics, Achievements & Game Mechanics
Adds Win Probability, All-Time H2H Records, Rivalry Badges/XP,
Rematch Alerts, Quick Trash-Talk Packs, and Weekly Nemesis Spotlight.
"""

import datetime as dt
import math
import streamlit as st


# =====================================================================
# 1. WIN PROBABILITY & PROJECTIONS
# =====================================================================

def compute_win_probability(my_wk: float, op_wk: float, days_elapsed: int) -> int:
    """
    Estimate % chance (5-95) of winning the weekly mileage battle.
    Factors in current gap and how many days remain in the week.
    """
    days_elapsed = max(1, min(7, int(days_elapsed)))
    days_left = 7 - days_elapsed
    diff = float(my_wk) - float(op_wk)

    # As the week progresses, the same lead becomes harder to erase
    uncertainty = max(1.5, 4.0 + days_left * 1.8)
    z = diff / uncertainty
    prob = 1.0 / (1.0 + math.exp(-1.15 * z))
    return int(max(5, min(95, round(prob * 100))))


# =====================================================================
# 2. ALL-TIME HEAD-TO-HEAD RECORDS (LAST 12 WEEKS)
# =====================================================================

def compute_h2h_record(conn, user_a: str, user_b: str, weeks: int = 12) -> dict:
    """Return {'wins': W, 'losses': L, 'ties': T, 'total_a': mi, 'total_b': mi}."""
    cur = conn.cursor()
    today = dt.date.today()
    wins = losses = ties = 0
    total_a = total_b = 0.0

    for w in range(1, weeks + 1):  # completed weeks only
        mon = today - dt.timedelta(days=today.weekday()) - dt.timedelta(weeks=w)
        sun = mon + dt.timedelta(days=6)
        try:
            cur.execute(
                """SELECT username, COALESCE(SUM(distance_mi), 0)
                   FROM runs
                   WHERE username IN (?, ?) AND run_date BETWEEN ? AND ?
                   GROUP BY username""",
                (user_a, user_b, mon.isoformat(), sun.isoformat()),
            )
            rows = cur.fetchall() or []
        except Exception:
            rows = []

        totals = {str(r[0]): float(r[1] or 0) for r in rows}
        a_mi = totals.get(user_a, 0.0)
        b_mi = totals.get(user_b, 0.0)
        if a_mi == 0 and b_mi == 0:
            continue
        total_a += a_mi
        total_b += b_mi
        if a_mi > b_mi + 0.05:
            wins += 1
        elif b_mi > a_mi + 0.05:
            losses += 1
        else:
            ties += 1

    return {
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "total_a": round(total_a, 1),
        "total_b": round(total_b, 1),
    }


# =====================================================================
# 3. RIVALRY XP, RANKS & ACHIEVEMENTS
# =====================================================================

def compute_rivalry_badges(me_p: dict, op_p: dict, h2h: dict) -> list:
    """Return earned badge strings for this specific matchup."""
    badges = []
    diff = me_p["wk_miles"] - op_p["wk_miles"]
    if abs(diff) <= 1.0 and (me_p["wk_miles"] > 0 or op_p["wk_miles"] > 0):
        badges.append("⚔️ Neck & Neck")
    if diff >= 10.0:
        badges.append("🚀 Blowout Lead")
    if me_p["streak"] >= 7 and op_p["streak"] >= 7:
        badges.append("🔥 Dual Hot Streak")
    if h2h["wins"] >= 3:
        badges.append(f"👑 {h2h['wins']}-Win Rival")
    if h2h["losses"] >= 2 and diff > 0:
        badges.append("💪 Revenge Week")
    if me_p["wk_longest"] > op_p["wk_longest"] and me_p["wk_longest"] >= 6:
        badges.append("🏔️ Long Run King")
    if me_p["wk_consistency"] >= 5:
        badges.append("📅 Workhorse")
    return badges


def compute_rivalry_xp(active_count: int, winning_count: int, my_streak: int) -> tuple:
    """Return (xp_int, rank_title)."""
    xp = (active_count * 50) + (winning_count * 120) + (my_streak * 15)
    if xp >= 1000:
        rank = "🏆 Apex Predator"
    elif xp >= 600:
        rank = "🥇 Track Nemesis"
    elif xp >= 300:
        rank = "🥈 Road Contender"
    elif xp >= 120:
        rank = "🥉 Rising Challenger"
    else:
        rank = "🏃 Rookie Rival"
    return xp, rank


# =====================================================================
# 4. TRASH-TALK / ENCOURAGEMENT PACKS
# =====================================================================

NUDGE_PACKS = {
    "Friendly": [
        "Great week so far! Keep pushing 💪",
        "Let's both hit our mileage goals this week!",
        "Strong streak—don't let up now 🔥",
    ],
    "Competitive": [
        "Coming for that #1 spot this week 🏃💨",
        "Check the leaderboard—I'm closing the gap!",
        "Better lace up, I'm logging extra miles today ⚡",
    ],
    "Funny": [
        "My legs are tired, please take a rest day 😅",
        "Are you running or secretly driving a scooter? 👀",
        "If you pass me, I'm challenging you to a 400m rematch!",
    ],
}


# =====================================================================
# 5. UI RENDERERS
# =====================================================================

def render_rival_xp_banner(active_list: list, me_p: dict, profiles: dict):
    """Show user's Rivalry Rank, XP bar, and Weekly Nemesis spotlight."""
    winning = sum(1 for u in active_list if me_p["wk_miles"] > profiles[u]["wk_miles"])
    xp, rank = compute_rivalry_xp(len(active_list), winning, me_p["streak"])

    with st.container(border=True):
        c1, c2 = st.columns([2, 3])
        with c1:
            st.markdown(f"**Rivalry Rank:** {rank}")
            st.caption(f"Total Rivalry XP: `{xp} XP`")
        with c2:
            if active_list:
                # Closest rival is the Weekly Nemesis
                nemesis_u = min(active_list, key=lambda u: abs(me_p["wk_miles"] - profiles[u]["wk_miles"]))
                nem_p = profiles[nemesis_u]
                gap = abs(me_p["wk_miles"] - nem_p["wk_miles"])
                st.markdown(f"**🎯 Weekly Nemesis:** {nem_p['display_name']} (`{gap:.1f} mi` apart)")
                st.caption("Your closest active matchup this week.")
            else:
                st.markdown("**🎯 Weekly Nemesis:** None yet")
                st.caption("Add a close match below to unlock your weekly spotlight.")


def render_rival_deep_panel(conn, my_user: str, opp_u: str, me_p: dict, op_p: dict, send_nudge_fn):
    """Expandable deep-analytics panel inside each active rival card."""
    days_elapsed = max(1, dt.date.today().weekday() + 1)
    win_prob = compute_win_probability(me_p["wk_miles"], op_p["wk_miles"], days_elapsed)
    h2h = compute_h2h_record(conn, my_user, opp_u, weeks=12)
    badges = compute_rivalry_badges(me_p, op_p, h2h)

    with st.expander(f"🧠 Deep Stats, Win Odds & Nudges vs {op_p['display_name']}", expanded=False):
        s1, s2, s3 = st.columns(3)
        s1.metric("Win Probability", f"{win_prob}%")
        s2.metric("12-Wk H2H Record", f"{h2h['wins']}W - {h2h['losses']}L - {h2h['ties']}T")
        s3.metric("12-Wk Total Miles", f"{h2h['total_a']} vs {h2h['total_b']}")

        if badges:
            st.markdown("**Matchup Badges:** " + " · ".join(f"`{b}`" for b in badges))

        st.markdown("**Send a Quick Nudge**")
        pack_name = st.radio(
            "Tone:",
            list(NUDGE_PACKS.keys()),
            horizontal=True,
            key=f"nudge_tone_{opp_u}",
        )
        msg_choice = st.selectbox(
            "Pick a message:",
            NUDGE_PACKS[pack_name],
            key=f"nudge_msg_{opp_u}",
        )
        if st.button("Send Message 📣", key=f"send_pack_{opp_u}"):
            send_nudge_fn(conn, my_user, opp_u, msg_choice)
            st.toast(f"Sent to {op_p['display_name']}!")
