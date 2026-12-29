"""Account & Profile Manager for Running Rivals (Display Name first, persistent DB)."""
import hashlib
import os
import streamlit as st


def ensure_profile_columns(conn):
    """Safely adds optional profile columns without breaking existing tables."""
    cur = conn.cursor()
    for col_def in [
        "display_name TEXT",
        "team TEXT",
        "city TEXT",
        "bio TEXT",
        "grad_year TEXT",
        "event_group TEXT",
    ]:
        try:
            cur.execute(f"ALTER TABLE users ADD COLUMN {col_def}")
            conn.commit()
        except Exception:
            pass


def _hash_pw(pw: str) -> str:
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()


def check_cloud_persistence():
    """Shows a clear green/yellow banner verifying Turso Cloud is active."""
    has_url = bool(os.environ.get("TURSO_DATABASE_URL", "").strip())
    has_tok = bool(os.environ.get("TURSO_AUTH_TOKEN", "").strip())
    if has_url and has_tok:
        st.caption("🟢 **Cloud Login Persistence Active** — usernames & passwords survive every site update.")
    else:
        st.warning(
            "Local SQLite mode detected (`TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN` missing). "
            "Add both in Render → Environment so user accounts survive redeploys."
        )


def render_edit_profile(conn, me: dict):
    """Lets a signed-in user edit all personal info; shows display_name everywhere."""
    ensure_profile_columns(conn)
    check_cloud_persistence()

    username = me.get("username", "")
    cur = conn.cursor()
    cur.execute(
        "SELECT COALESCE(display_name, username), COALESCE(team, ''), COALESCE(city, ''), "
        "COALESCE(bio, ''), COALESCE(grad_year, ''), COALESCE(event_group, '') "
        "FROM users WHERE username = ?",
        (username,),
    )
    row = cur.fetchone() or (username, "", "", "", "", "")
    curr_dn, curr_team, curr_city, curr_bio, curr_grad, curr_ev = row

    st.markdown(f"### Edit Profile — **{curr_dn}**")
    st.caption("Your **Display Name** is shown across the feed, rankings, and rival cards. Your login username stays private for signing in.")

    with st.form("rr_edit_profile_form", clear_on_submit=False):
        c1, c2 = st.columns(2)
        with c1:
            new_dn = st.text_input("Display Name (shown publicly)", value=curr_dn)
            new_team = st.text_input("School / Team", value=curr_team)
            new_city = st.text_input("City / State", value=curr_city)
        with c2:
            new_grad = st.text_input("Grad Year (e.g. 2027)", value=curr_grad)
            new_ev = st.selectbox(
                "Event Group",
                ["Distance", "Mid-Distance", "Sprints", "Cross Country", "Hurdles", "Field"],
                index=0 if curr_ev not in ["Distance", "Mid-Distance", "Sprints", "Cross Country", "Hurdles", "Field"]
                else ["Distance", "Mid-Distance", "Sprints", "Cross Country", "Hurdles", "Field"].index(curr_ev),
            )
            new_bio = st.text_input("Short Bio", value=curr_bio)

        st.markdown("---")
        new_pw = st.text_input("New Password (optional — leave blank to keep current)", type="password")
        confirm_pw = st.text_input("Confirm New Password", type="password")

        saved = st.form_submit_button("Save Personal Info", type="primary")
        if saved:
            clean_dn = new_dn.strip() or username
            cur.execute(
                "UPDATE users SET display_name=?, team=?, city=?, bio=?, grad_year=?, event_group=? WHERE username=?",
                (clean_dn, new_team.strip(), new_city.strip(), new_bio.strip(), new_grad.strip(), new_ev, username),
            )
            # Update in-memory session user dict immediately so UI switches to new Display Name
            me["display_name"] = clean_dn
            me["team"] = new_team.strip()
            me["city"] = new_city.strip()
            me["bio"] = new_bio.strip()
            me["grad_year"] = new_grad.strip()
            me["event_group"] = new_ev

            if new_pw:
                if new_pw != confirm_pw:
                    st.error("Passwords do not match — profile info saved, password unchanged.")
                    conn.commit()
                    return
                # Try updating whichever password column name exists in your schema
                for col in ("password_hash", "password"):
                    try:
                        cur.execute(f"UPDATE users SET {col}=? WHERE username=?", (_hash_pw(new_pw), username))
                        break
                    except Exception:
                        continue
                st.success(f"Profile and password updated! You now appear as **{clean_dn}**.")
            else:
                st.success(f"Profile updated! You now appear as **{clean_dn}**.")
            conn.commit()
            st.rerun()
