import base64
import io
from datetime import datetime, timedelta
from PIL import Image, ImageDraw, ImageFont


def compress_image_to_b64(uploaded_file, max_width: int = 800, quality: int = 72) -> str:
    img = Image.open(uploaded_file).convert("RGB")
    if img.width > max_width:
        ratio = max_width / float(img.width)
        new_h = int(float(img.height) * ratio)
        img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def generate_story_card_png(
    me_name: str,
    rival_name: str,
    me_mi: float,
    rival_mi: float,
    team_name: str = "Running Rivals",
) -> bytes:
    w, h = 1080, 1920
    img = Image.new("RGB", (w, h), (17, 24, 39))
    draw = ImageDraw.Draw(img)

    draw.rectangle([0, 0, w, 24], fill=(252, 76, 2))
    draw.rectangle([0, h - 24, w, h], fill=(252, 76, 2))

    try:
        f_title = ImageFont.truetype("DejaVuSans-Bold.ttf", 76)
        f_sub = ImageFont.truetype("DejaVuSans.ttf", 40)
        f_big = ImageFont.truetype("DejaVuSans-Bold.ttf", 110)
        f_lbl = ImageFont.truetype("DejaVuSans-Bold.ttf", 48)
    except Exception:
        f_title = ImageFont.load_default()
        f_sub = f_title
        f_big = f_title
        f_lbl = f_title

    draw.text((80, 120), "RUNNING RIVALS", fill=(252, 76, 2), font=f_title)
    draw.text((80, 220), f"WEEKLY SHOWDOWN  •  {team_name.upper()}", fill=(156, 163, 175), font=f_sub)

    draw.rounded_rectangle([80, 420, 1000, 820], radius=36, fill=(31, 41, 55), outline=(252, 76, 2), width=4)
    draw.text((140, 480), me_name[:20], fill=(255, 255, 255), font=f_lbl)
    draw.text((140, 580), f"{me_mi:.1f} mi", fill=(252, 76, 2), font=f_big)

    draw.ellipse([460, 860, 620, 1020], fill=(252, 76, 2))
    draw.text((505, 910), "VS", fill=(255, 255, 255), font=f_lbl)

    draw.rounded_rectangle([80, 1060, 1000, 1460], radius=36, fill=(31, 41, 55), outline=(75, 85, 99), width=4)
    draw.text((140, 1120), rival_name[:20], fill=(255, 255, 255), font=f_lbl)
    draw.text((140, 1220), f"{rival_mi:.1f} mi", fill=(229, 231, 235), font=f_big)

    gap = me_mi - rival_mi
    if gap > 0:
        status = f"{me_name} leads by {gap:.1f} mi"
    elif gap < 0:
        status = f"{rival_name} leads by {abs(gap):.1f} mi"
    else:
        status = "DEAD EVEN!"
    draw.text((80, 1580), status, fill=(245, 158, 11), font=f_lbl)
    draw.text((80, 1740), "runningrivels.com", fill=(156, 163, 175), font=f_sub)

    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def simulate_track_race(my_name: str, my_sec: float, rival_name: str, rival_sec: float, distance_m: int = 1600):
    laps = max(1, distance_m // 400)
    rows = []
    for lap in range(1, laps + 1):
        frac = lap / laps
        t_me = round(my_sec * frac, 2)
        t_rv = round(rival_sec * frac, 2)
        rows.append({
            "Lap": f"Lap {lap} ({lap * 400}m)",
            my_name: t_me,
            rival_name: t_rv,
            "Gap (s)": round(t_me - t_rv, 2),
        })
    return rows


def calc_streak(run_dates: list[str]) -> int:
    """Counts consecutive days with at least one logged run ending today or yesterday."""
    if not run_dates:
        return 0
    date_set = set(run_dates)
    today = datetime.utcnow().date()
    check = today if today.isoformat() in date_set else (today - timedelta(days=1))
    streak = 0
    while check.isoformat() in date_set:
        streak += 1
        check -= timedelta(days=1)
    return streak


def earn_badges(total_mi: float, total_runs: int, streak: int, total_meets: int) -> list[str]:
    badges = []
    if total_runs >= 1:
        badges.append("🏁 First Run")
    if streak >= 3:
        badges.append("🔥 3-Day Streak")
    if streak >= 7:
        badges.append("⚡ 7-Day Streak")
    if total_mi >= 50:
        badges.append("👟 50-Mile Club")
    if total_mi >= 100:
        badges.append("💯 100-Mile Club")
    if total_meets >= 1:
        badges.append("🏟️ Race Ready")
    return badges


def training_pace_zones(mile_sec: float) -> dict:
    """Estimates training pace zones per mile from a 1600m/mile PR (in seconds)."""
    def fmt(s: float) -> str:
        m = int(s // 60)
        rem = int(round(s % 60))
        if rem == 60:
            m += 1
            rem = 0
        return f"{m}:{rem:02d}/mi"

    return {
        "Easy / Recovery": f"{fmt(mile_sec * 1.28)} – {fmt(mile_sec * 1.40)}",
        "Tempo / Steady": f"{fmt(mile_sec * 1.12)} – {fmt(mile_sec * 1.18)}",
        "Threshold": f"{fmt(mile_sec * 1.07)} – {fmt(mile_sec * 1.11)}",
        "VO2 Max / Interval": f"{fmt(mile_sec * 0.98)} – {fmt(mile_sec * 1.03)}",
    }
