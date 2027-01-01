import math
import pandas as pd
import streamlit as st

FATIGUE_FACTOR = 1.06

RACES = {
    "1 Mile": 1.60934,
    "5K": 5.0,
    "10K": 10.0,
    "Half Marathon": 21.0975,
    "Marathon": 42.195,
}

SPLIT_INTERVALS = {
    "400m Track Lap": 0.4,
    "1 Kilometer": 1.0,
    "1 Mile": 1.60934,
}

DAYS_OF_WEEK = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

CA_XC_COURSES = {
    "Woodbridge (SilverLakes, Norco - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.000, "region": "Southern Section"},
    "Mt. SAC (Walnut - 2.93 mi)": {"dist_mi": 2.93, "factor": 1.064, "region": "Southern Section"},
    "Woodward Park (Fresno / CIF State - 5K)": {"dist_mi": 3.10, "factor": 1.052, "region": "Central Section"},
    "Riverside City XC Course (3.0 mi)": {"dist_mi": 3.00, "factor": 1.022, "region": "Southern Section"},
    "Central Park (Huntington Beach - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.032, "region": "Southern Section"},
    "Irvine Regional Park (Orange - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.038, "region": "Southern Section"},
    "Oak Canyon Park (Silverado - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.045, "region": "Southern Section"},
    "Bonelli Park (San Dimas - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.056, "region": "Southern Section"},
    "Pierce College (Woodland Hills - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.062, "region": "LA City Section"},
    "Elysian Park (Los Angeles - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.078, "region": "LA City Section"},
    "Morley Field (Balboa Park, San Diego - 3.04 mi)": {"dist_mi": 3.04, "factor": 1.068, "region": "San Diego Section"},
    "Guajome Regional Park (Oceanside - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.055, "region": "San Diego Section"},
    "Kit Carson Park (Escondido - 2.95 mi)": {"dist_mi": 2.95, "factor": 1.048, "region": "San Diego Section"},
    "Lake Casitas (Ojai - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.082, "region": "Southern Section"},
    "Crystal Springs (Belmont - 2.95 mi)": {"dist_mi": 2.95, "factor": 1.066, "region": "Central Coast Section"},
    "Toro Park (Salinas - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.060, "region": "Central Coast Section"},
    "Stanford Golf Course (Palo Alto - 5K)": {"dist_mi": 3.10, "factor": 1.048, "region": "Central Coast Section"},
    "Golden Gate Park (San Francisco - 2.93 mi)": {"dist_mi": 2.93, "factor": 1.058, "region": "San Francisco Section"},
    "Spring Lake Park (Santa Rosa - 3.05 mi)": {"dist_mi": 3.05, "factor": 1.054, "region": "North Coast Section"},
    "Hayward High School (Hayward - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.042, "region": "North Coast Section"},
    "Hidden Valley Park (Martinez - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.074, "region": "North Coast Section"},
    "Shadow Cliffs (Pleasanton - 2.95 mi)": {"dist_mi": 2.95, "factor": 1.036, "region": "North Coast Section"},
    "Newhall Park (Concord - 3.02 mi)": {"dist_mi": 3.02, "factor": 1.046, "region": "North Coast Section"},
    "Willow Hill Reservoir (Folsom - 5K)": {"dist_mi": 3.10, "factor": 1.076, "region": "Sac-Joaquin Section"},
    "Granite Regional Park (Sacramento - 5K)": {"dist_mi": 3.10, "factor": 1.044, "region": "Sac-Joaquin Section"},
    "Frogtown (Angels Camp - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.072, "region": "Sac-Joaquin Section"},
    "West Valley High School (Cottonwood - 3.0 mi)": {"dist_mi": 3.00, "factor": 1.058, "region": "Northern Section"},
}

CA_SCHOOL_ROSTERS = {
    "Dana Hills (SS)": {"boys": ["13:41", "14:18", "14:29", "14:37", "14:44", "14:56", "15:09"], "girls": ["16:38", "16:57", "17:24", "17:41", "17:55", "18:14", "18:32"]},
    "San Clemente (SS)": {"boys": ["13:54", "14:13", "14:32", "14:40", "14:49", "15:02", "15:15"], "girls": ["17:18", "17:46", "18:04", "18:21", "18:37", "18:54", "19:11"]},
    "Trabuco Hills (SS)": {"boys": ["13:55", "14:16", "14:34", "14:46", "14:53", "15:05", "15:18"], "girls": ["17:02", "17:28", "17:43", "17:58", "18:12", "18:29", "18:45"]},
    "Redondo Union (SS)": {"boys": ["13:52", "14:20", "14:38", "14:49", "14:58", "15:12", "15:26"], "girls": ["17:05", "17:32", "17:51", "18:08", "18:22", "18:39", "18:57"]},
    "Great Oak (SS)": {"boys": ["14:16", "14:33", "14:44", "14:52", "15:01", "15:13", "15:25"], "girls": ["16:52", "17:19", "17:36", "17:50", "18:05", "18:21", "18:38"]},
    "Newbury Park (SS)": {"boys": ["14:22", "14:39", "14:51", "15:02", "15:11", "15:24", "15:38"], "girls": ["17:12", "17:44", "18:09", "18:28", "18:45", "19:04", "19:22"]},
    "JSerra Catholic (SS)": {"boys": ["14:19", "14:36", "14:48", "14:59", "15:09", "15:22", "15:35"], "girls": ["16:24", "17:12", "17:24", "17:27", "17:44", "18:17", "18:45"]},
    "Buchanan (CS)": {"boys": ["14:15", "14:31", "14:43", "14:54", "15:04", "15:16", "15:29"], "girls": ["16:42", "17:05", "17:18", "17:34", "17:49", "18:06", "18:23"]},
    "Campolindo (NCS)": {"boys": ["14:14", "14:18", "14:36", "14:48", "14:59", "15:12", "15:25"], "girls": ["16:55", "17:07", "17:38", "17:55", "18:12", "18:29", "18:47"]},
    "Classical Academy (SDS)": {"boys": ["15:04", "15:22", "15:38", "15:51", "16:05", "16:21", "16:38"], "girls": ["16:37", "17:34", "18:59", "19:00", "19:33", "20:42", "22:51"]},
    "Torrey Pines (SDS)": {"boys": ["14:21", "14:39", "14:52", "15:04", "15:15", "15:28", "15:41"], "girls": ["17:04", "17:29", "17:47", "18:04", "18:21", "18:35", "18:53"]},
    "Sage Creek (SDS)": {"boys": ["14:26", "14:43", "14:51", "15:05", "15:17", "15:30", "15:44"], "girls": ["16:44", "16:47", "17:01", "17:23", "18:01", "18:08", "18:34"]},
    "Jesuit (SJS)": {"boys": ["14:15", "14:31", "14:43", "14:54", "15:05", "15:17", "15:30"], "girls": ["17:38", "18:01", "18:19", "18:37", "18:54", "19:12", "19:30"]},
    "Davis (SJS)": {"boys": ["14:11", "14:33", "14:46", "14:58", "15:09", "15:22", "15:35"], "girls": ["17:06", "17:31", "17:49", "18:06", "18:23", "18:40", "18:58"]},
    "Custom Team (Manual Entry)": {"boys": ["15:00", "15:20", "15:35", "15:50", "16:05", "16:25", "16:45"], "girls": ["18:00", "18:25", "18:45", "19:05", "19:25", "19:45", "20:05"]},
}


def time_to_seconds(time_str: str) -> float:
    try:
        clean = str(time_str).strip()
        if not clean:
            return 0.0
        parts = [float(p) for p in clean.split(":")]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
    except ValueError:
        pass
    return 0.0


def seconds_to_time(seconds: float, include_tenths: bool = False) -> str:
    if include_tenths and seconds < 3600:
        minutes = int(seconds // 60)
        secs = seconds % 60
        return f"{minutes}:{secs:04.1f}" if minutes > 0 else f"{secs:.1f}s"
    total_sec = int(round(seconds))
    hours = total_sec // 3600
    minutes = (total_sec % 3600) // 60
    secs = total_sec % 60
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def calculate_weather_altitude_multiplier(temp_f: int, altitude_ft: int) -> float:
    heat_penalty = max(0.0, (temp_f - 60) * 0.0014)
    alt_penalty = max(0.0, ((altitude_ft - 2000) / 1000.0) * 0.0085)
    return 1.0 + heat_penalty + alt_penalty


def calculate_strategy_split_time(start_km: float, end_km: float, total_dist_km: float, total_time_sec: float, strategy: str, shift_pct: float) -> float:
    avg_pace = total_time_sec / total_dist_km
    split_dist = end_km - start_km
    midpoint_ratio = ((start_km + end_km) / 2.0) / total_dist_km
    if strategy == "Even Splits":
        multiplier = 1.0
    elif strategy == "Negative Splits (Faster 2nd Half)":
        multiplier = 1.0 + shift_pct * (1.0 - 2.0 * midpoint_ratio)
    else:
        multiplier = 1.0 - shift_pct * (1.0 - 2.0 * midpoint_ratio)
    return split_dist * avg_pace * multiplier


def calculate_training_paces(time_sec: float, dist_km: float, env_multiplier: float = 1.0) -> list[dict]:
    eq_5k_sec = time_sec * ((5.0 / dist_km) ** FATIGUE_FACTOR)
    pace_5k_mi = (eq_5k_sec / 3.10686) * env_multiplier
    zones = [
        ("Easy / Recovery", "Aerobic base & recovery runs", 1.24, 1.34),
        ("Tempo", "Sustained 20–40 min steady effort", 1.11, 1.14),
        ("Threshold (LT)", "Comfortably hard (~1-hr race effort)", 1.06, 1.08),
        ("VO2 Max Interval", "3–5 min track/hill repeats", 0.98, 1.00),
    ]
    rows = []
    for name, focus, lo, hi in zones:
        f_mi, s_mi = pace_5k_mi * lo, pace_5k_mi * hi
        f_400, s_400 = f_mi * (400.0 / 1609.344), s_mi * (400.0 / 1609.344)
        rows.append({
            "Zone": name,
            "Pace (/mi)": f"{seconds_to_time(f_mi)} – {seconds_to_time(s_mi)}",
            "400m Lap": f"{seconds_to_time(f_400, True)} – {seconds_to_time(s_400, True)}",
            "Focus": focus,
        })
    return rows


def generate_day_by_day_training_plan(current_wb_sec: float, goal_wb_sec: float, weeks: int, off_days: list[str], base_miles: int, goal_course_label: str, goal_time_str: str) -> tuple[list[dict], list[dict]]:
    is_hilly = any(k in goal_course_label for k in ["Mt. SAC", "Crystal Springs", "Morley Field", "Willow Hill", "Lake Casitas", "Elysian", "Hidden Valley"])
    hill_note = " + 6x20s hill sprints" if is_hilly else " + 6x100m strides"
    goal_short = goal_course_label.split(" (")[0].replace("Track / Road: ", "")
    weekly_grid_rows, daily_log_rows = [], []

    for w in range(1, weeks + 1):
        progress = (w - 1) / max(1, weeks - 1)
        if w == weeks:
            phase, vol_mult, fitness_sec = "Race Week Taper", 0.65, goal_wb_sec
        elif w >= weeks - 1 and weeks >= 6:
            phase, vol_mult, fitness_sec = "Peak / Sharpening", 0.88, current_wb_sec + (goal_wb_sec - current_wb_sec) * 0.95
        elif progress < 0.45:
            phase, vol_mult, fitness_sec = "Aerobic Base", 0.95 + 0.15 * (progress / 0.45), current_wb_sec + (goal_wb_sec - current_wb_sec) * (progress * 0.85)
        else:
            phase, vol_mult, fitness_sec = "Race-Specific", 1.12 - 0.10 * ((progress - 0.45) / 0.55), current_wb_sec + (goal_wb_sec - current_wb_sec) * progress

        week_miles = max(12, int(round(base_miles * vol_mult)))
        pace_3mi = fitness_sec / 3.0
        easy_pace = f"{seconds_to_time(pace_3mi * 1.26)}–{seconds_to_time(pace_3mi * 1.36)}/mi"
        tempo_pace = f"{seconds_to_time(pace_3mi * 1.12)}/mi"
        thresh_pace = f"{seconds_to_time(pace_3mi * 1.07)}/mi"
        vo2_400 = seconds_to_time((pace_3mi * 0.99) * (400.0 / 1609.344), include_tenths=True)
        race_400 = seconds_to_time((pace_3mi * 1.01) * (400.0 / 1609.344), include_tenths=True)

        active_days = [d for d in DAYS_OF_WEEK if d not in off_days] or ["Monday", "Tuesday", "Thursday", "Saturday"]
        long_mi = max(4, int(round(week_miles * 0.27)))
        std_mi = max(2, int(round(max(6, week_miles - long_mi) / max(1, len(active_days) - 1))))

        if phase == "Race Week Taper":
            w1_text = f"Track Sharpener: 4x800m @ {race_400}/400m (2:00 rest) + 2 mi easy"
            w2_text = f"Pre-Race Shakeout: 2.5 mi easy ({easy_pace}) + 4x100m strides"
            long_text = f"RACE DAY: {goal_short} (Target: {goal_time_str})"
        elif phase == "Peak / Sharpening":
            w1_text = f"VO2 Max Intervals: 5x1000m @ {vo2_400}/400m (2:30 jog) + 2 mi w/u & c/d"
            w2_text = f"Tempo + Speed: 2 mi tempo @ {tempo_pace} + 4x200m fast + 2 mi easy"
            long_text = f"Long Run: {long_mi} mi steady ({easy_pace})"
        elif phase == "Aerobic Base":
            reps = 3 if week_miles < 28 else 4
            w1_text = f"Threshold Repeats: {reps}x1 Mile @ {thresh_pace} (90s rest) + 2 mi w/u & c/d"
            w2_text = f"Progression Tempo: 20–25 min @ {tempo_pace}{hill_note}"
            long_text = f"Aerobic Long Run: {long_mi} mi ({easy_pace})"
        else:
            reps = 4 if week_miles < 30 else 5
            w1_text = f"Race-Pace Intervals: {reps}x1200m @ {vo2_400}/400m (2:00 rest) + 2 mi w/u & c/d"
            w2_text = f"Cruise Tempo: 25 min @ {thresh_pace}{hill_note}"
            long_text = f"Hilly Long Run: {long_mi} mi ({easy_pace})"

        n_act = len(active_days)
        session_map = {d: "OFF / Complete Rest & Mobility" for d in DAYS_OF_WEEK}
        if n_act == 1:
            session_map[active_days[0]] = long_text
        elif n_act == 2:
            session_map[active_days[0]], session_map[active_days[1]] = w1_text, long_text
        elif n_act == 3:
            session_map[active_days[0]], session_map[active_days[1]], session_map[active_days[2]] = w1_text, f"Easy Recovery: {std_mi} mi @ {easy_pace}", long_text
        else:
            long_idx = n_act - 1
            w1_idx = 1 if n_act >= 5 else 0
            w2_idx = min(long_idx - 1, w1_idx + 2)
            if w2_idx == w1_idx:
                w2_idx = min(long_idx - 1, w1_idx + 1)
            for idx, day_name in enumerate(active_days):
                if idx == long_idx:
                    session_map[day_name] = long_text
                elif idx == w1_idx:
                    session_map[day_name] = w1_text
                elif idx == w2_idx and w2_idx != long_idx:
                    session_map[day_name] = w2_text
                elif idx == long_idx - 1 and phase == "Race Week Taper":
                    session_map[day_name] = f"Pre-Race Shakeout: 2 mi easy ({easy_pace}) + 4x100m strides"
                else:
                    extra = hill_note if idx % 2 == 0 else ""
                    session_map[day_name] = f"Easy Run: {std_mi} mi @ {easy_pace}{extra}"

        grid_row = {"Week": f"Week {w} ({phase})", "Miles": f"{week_miles} mi"}
        for d in DAYS_OF_WEEK:
            grid_row[d] = session_map[d]
            daily_log_rows.append({"Week": f"Week {w}", "Phase": phase, "Day": d, "Workout / Daily Plan": session_map[d]})
        weekly_grid_rows.append(grid_row)

    return weekly_grid_rows, daily_log_rows


def render_pace_lab():
    with st.expander("⚡ Pace Zones, Course Converter, Splits, Plans & Team Scorer", expanded=False):
        t_xc, t_zones, t_plan, t_team = st.tabs(["CA Course Converter", "Paces & Splits", "Goal Training Plan", "XC Team Scorer"])

        with t_xc:
            course_names = list(CA_XC_COURSES.keys())
            xc1, xc2, xc3 = st.columns([2, 2, 1])
            src_c = xc1.selectbox("From Course", course_names, index=1, key="pl_src_c")
            dst_c = xc2.selectbox("To Course", course_names, index=0, key="pl_dst_c")
            src_t = xc3.text_input("Time (MM:SS)", value="17:30", key="pl_xc_time")
            t_sec = time_to_seconds(src_t)
            if t_sec > 0:
                f_src, f_dst = CA_XC_COURSES[src_c]["factor"], CA_XC_COURSES[dst_c]["factor"]
                eq_sec = t_sec * (f_dst / f_src)
                st.success(f"Equivalent time at **{dst_c.split(' (')[0]}**: **{seconds_to_time(eq_sec)}** ({seconds_to_time(eq_sec / CA_XC_COURSES[dst_c]['dist_mi'])} /mi)")
                wb_eq = t_sec / f_src
                rows = [{
                    "Course": k.split(" (")[0],
                    "Section": v["region"],
                    "Dist": f"{v['dist_mi']:.2f} mi",
                    "Equivalent Time": seconds_to_time(wb_eq * v["factor"]),
                    "Pace (/mi)": seconds_to_time((wb_eq * v["factor"]) / v["dist_mi"]),
                } for k, v in CA_XC_COURSES.items()]
                st.dataframe(rows, use_container_width=True, hide_index=True, height=320)

        with t_zones:
            c1, c2, c3, c4 = st.columns(4)
            r_name = c1.selectbox("Recent Race", list(RACES.keys()), index=1, key="pl_dist")
            time_in = c2.text_input("Time (MM:SS)", value="18:00", key="pl_time")
            temp_f = c3.number_input("Temp (°F)", min_value=30, max_value=110, value=65, step=5, key="pl_temp")
            alt_ft = c4.number_input("Altitude (ft)", min_value=0, max_value=10000, value=0, step=500, key="pl_alt")
            sec = time_to_seconds(time_in)
            if sec > 0:
                dist_km = RACES[r_name]
                env_mult = calculate_weather_altitude_multiplier(int(temp_f), int(alt_ft))
                st.dataframe(calculate_training_paces(sec, dist_km, env_mult), use_container_width=True, hide_index=True)
                s1, s2, s3 = st.columns(3)
                sp_choice = s1.selectbox("Split Interval", list(SPLIT_INTERVALS.keys()), index=0, key="pl_sp_int")
                strat = s2.selectbox("Strategy", ["Even Splits", "Negative Splits (Faster 2nd Half)", "Positive Splits (Faster 1st Half)"], key="pl_sp_strat")
                shift = s3.slider("Shift (%)", 1, 8, 3, key="pl_sp_shift")
                iv_km = SPLIT_INTERVALS[sp_choice]
                shift_pct = (shift / 100.0) if strat != "Even Splits" else 0.0
                splits, cum = [], 0.0
                for i in range(1, int(math.floor(dist_km / iv_km + 1e-9)) + 1):
                    sp_sec = calculate_strategy_split_time((i - 1) * iv_km, i * iv_km, dist_km, sec * env_mult, strat, shift_pct)
                    cum += sp_sec
                    lbl = f"{int(round(i * iv_km * 1000))}m" if sp_choice == "400m Track Lap" else (f"{i} km" if sp_choice == "1 Kilometer" else f"{i} mi")
                    splits.append({"Split": str(i), "Distance": lbl, "Split Time": seconds_to_time(sp_sec, iv_km < 1.0), "Cumulative": seconds_to_time(cum)})
                st.dataframe(splits, use_container_width=True, hide_index=True)

        with t_plan:
            opts = {k: {"dist_mi": v["dist_mi"], "factor": v["factor"]} for k, v in CA_XC_COURSES.items()}
            for k, km in RACES.items():
                opts[f"Track / Road: {k}"] = {"dist_mi": km * 0.621371, "factor": ((km * 0.621371) / 3.0) ** FATIGUE_FACTOR}
            labels = list(opts.keys())
            p1, p2 = st.columns(2)
            cur_c = p1.selectbox("Current Race", labels, index=0, key="pl_gp_cur")
            cur_t = p1.text_input("Current Time (MM:SS)", value="16:45", key="pl_gp_ct")
            goal_c = p2.selectbox("Goal Race", labels, index=2, key="pl_gp_goal")
            goal_t = p2.text_input("Goal Time (MM:SS)", value="16:30", key="pl_gp_gt")
            p3, p4, p5 = st.columns([2, 1, 1])
            off_days = p3.multiselect("Off Days", DAYS_OF_WEEK, default=["Sunday"], key="pl_gp_off")
            wks = p4.slider("Weeks", 4, 16, 8, key="pl_gp_wks")
            mpw = p5.number_input("Start mi/wk", 10, 85, 28, step=2, key="pl_gp_mpw")
            cs, gs = time_to_seconds(cur_t), time_to_seconds(goal_t)
            if cs > 0 and gs > 0 and len(off_days) < 6:
                grid, daily = generate_day_by_day_training_plan(cs / opts[cur_c]["factor"], gs / opts[goal_c]["factor"], wks, off_days, int(mpw), goal_c, seconds_to_time(gs))
                st.dataframe(pd.DataFrame(grid), use_container_width=True, hide_index=True, height=300)
                _csv_bytes = pd.DataFrame(daily).to_csv(index=False).encode("utf-8")
                st.download_button("Download Daily Plan (CSV)", data=_csv_bytes, file_name="training_plan.csv", mime="text/csv", key="pl_gp_dl", on_click="ignore")

        with t_team:
            tc1, tc2 = st.columns([2, 1])
            tgt = tc1.selectbox("Championship Course", list(CA_XC_COURSES.keys()), index=2, key="pl_ts_tgt")
            div = tc2.radio("Division", ["Boys", "Girls"], horizontal=True, key="pl_ts_div")
            dk = "boys" if div == "Boys" else "girls"
            names = sorted(CA_SCHOOL_ROSTERS.keys())
            ta, tb = st.columns(2)
            sa = ta.selectbox("Team A", names, index=0, key="pl_ts_a")
            sb = tb.selectbox("Team B", names, index=min(1, len(names) - 1), key="pl_ts_b")
            a_in = [ta.text_input(f"A #{i+1}", value=CA_SCHOOL_ROSTERS[sa][dk][i], key=f"pl_tsa_{i}") for i in range(7)]
            b_in = [tb.text_input(f"B #{i+1}", value=CA_SCHOOL_ROSTERS[sb][dk][i], key=f"pl_tsb_{i}") for i in range(7)]
            tf = CA_XC_COURSES[tgt]["factor"]
            all_r = [{"Team": sa, "Runner": f"{sa.split(' (')[0]} #{i+1}", "sec": time_to_seconds(t) * tf} for i, t in enumerate(a_in) if time_to_seconds(t) > 0]
            all_r += [{"Team": sb, "Runner": f"{sb.split(' (')[0]} #{i+1}", "sec": time_to_seconds(t) * tf} for i, t in enumerate(b_in) if time_to_seconds(t) > 0]
            all_r.sort(key=lambda r: r["sec"])
            pa, pb = [], []
            for pl, r in enumerate(all_r, 1):
                (pa if r["Team"] == sa else pb).append(pl)
            if len(pa) >= 5 and len(pb) >= 5:
                sa_pts, sb_pts = sum(pa[:5]), sum(pb[:5])
                winner = sa if sa_pts < sb_pts or (sa_pts == sb_pts and (pa[5] if len(pa) > 5 else 999) < (pb[5] if len(pb) > 5 else 999)) else sb
                st.success(f"**{winner.split(' (')[0]}** wins **{min(sa_pts, sb_pts)} – {max(sa_pts, sb_pts)}** at {tgt.split(' (')[0]}!")
                st.dataframe([{"Place": i, "Team": r["Team"].split(" (")[0], "Runner": r["Runner"], "Time": seconds_to_time(r["sec"], True)} for i, r in enumerate(all_r, 1)], use_container_width=True, hide_index=True)
