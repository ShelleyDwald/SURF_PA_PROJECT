import html
import json
import os
import re
import tempfile
import pandas as pd
import plotly.graph_objects as go
import psycopg2
import streamlit as st
import streamlit.components.v1 as components

# Page Configuration (Must be first Streamlit call)
st.set_page_config(page_title="Surfing Notational Analysis", layout="wide")


# -------------------------------------------------------------
# PASSWORD & USER AUTHENTICATION GATE
# -------------------------------------------------------------
PRESET_USERS = [
    "James Forsyth",
    "Shelley Diewald",
    "Brendon Ferrier",
    "Other...",
]


def check_password_and_user():
    """Returns `True` once the user enters the correct password and selects/enters their name."""
    if (
        st.session_state.get("password_correct")
        and st.session_state.get("active_user")
    ):
        return True

    st.subheader("🔒 Restricted Access — Surfing Notational Analysis")

    selected_option = st.selectbox(
        "Select Analyst / Tagger:",
        options=PRESET_USERS,
        key="login_user_select",
    )

    custom_name = ""
    if selected_option == "Other...":
        custom_name = st.text_input(
            "Enter your full name:",
            placeholder="e.g., First Last",
            key="login_custom_user",
        )

    pwd_input = st.text_input(
        "Please enter the app password:",
        type="password",
        key="login_password_input",
    )

    if st.button("🔓 Sign In", type="primary"):
        final_user = (
            custom_name.strip()
            if selected_option == "Other..."
            else selected_option
        )
        if not final_user:
            st.error("⚠️ Please enter your name before signing in.")
            return False

        if pwd_input == st.secrets["app_password"]:
            st.session_state["password_correct"] = True
            st.session_state["active_user"] = final_user
            st.session_state.pop("login_password_input", None)
            st.rerun()
        else:
            st.session_state["password_correct"] = False
            st.error("😕 Password incorrect. Please try again.")
            return False

    return False


if not check_password_and_user():
    st.stop()

ACTIVE_USER = st.session_state["active_user"]


# -------------------------------------------------------------
# DATABASE CONNECTION & HELPERS (TRANSACTION-SAFE)
# -------------------------------------------------------------
@st.cache_resource
def init_connection():
    try:
        conn = psycopg2.connect(st.secrets["postgres"]["connection_string"])
        conn.autocommit = True
        return conn
    except Exception as e:
        st.error(f"Database Connection Error: {e}")
        st.stop()


def get_conn():
    conn = init_connection()
    if conn.closed != 0:
        st.cache_resource.clear()
        conn = init_connection()
    try:
        if not conn.autocommit:
            conn.rollback()
            conn.autocommit = True
    except Exception:
        st.cache_resource.clear()
        conn = init_connection()
    return conn


def run_query(query, params=None):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(query, params)
            if cur.description:
                data = cur.fetchall()
                cols = [desc[0] for desc in cur.description]
                return pd.DataFrame(data, columns=cols)
            return pd.DataFrame()
    except psycopg2.Error as e:
        conn.rollback()
        st.error(f"SQL Query Error: {e.pgerror or e}")
        return pd.DataFrame()


def execute_commit(query, params=None, fetch_one=False):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchone()[0] if fetch_one else None
    except psycopg2.Error as e:
        conn.rollback()
        st.error(f"SQL Write Error: {e.pgerror or e}")
        return None


# -------------------------------------------------------------
# JUDGE COUNTRY FLAG & SCORE PANEL HELPERS
# -------------------------------------------------------------
COUNTRY_TO_ISO2 = {
    # 3-letter WSL / IOC / ISO codes & full names
    "AUS": "AU", "AUSTRALIA": "AU",
    "USA": "US", "UNITED STATES": "US",
    "BRA": "BR", "BRAZIL": "BR", "BRASIL": "BR",
    "FRA": "FR", "FRANCE": "FR",
    "ZAF": "ZA", "RSA": "ZA", "SOUTH AFRICA": "ZA",
    "PRT": "PT", "POR": "PT", "PORTUGAL": "PT",
    "JPN": "JP", "JAPAN": "JP",
    "IDN": "ID", "INA": "ID", "INDONESIA": "ID",
    "ESP": "ES", "SPAIN": "ES",
    "ITA": "IT", "ITALY": "IT",
    "GBR": "GB", "UK": "GB", "ENG": "GB", "GREAT BRITAIN": "GB",
    "NZL": "NZ", "NEW ZEALAND": "NZ",
    "PER": "PE", "PERU": "PE",
    "CRI": "CR", "CRC": "CR", "COSTA RICA": "CR",
    "MEX": "MX", "MEXICO": "MX",
    "CAN": "CA", "CANADA": "CA",
    "DEU": "DE", "GER": "DE", "GERMANY": "DE",
    "ARG": "AR", "ARGENTINA": "AR",
    "CHL": "CL", "CHI": "CL", "CHILE": "CL",
    "MAR": "MA", "MOROCCO": "MA",
    "PYF": "PF", "TAH": "PF", "TAHITI": "PF", "FRENCH POLYNESIA": "PF",
    "NLD": "NL", "NED": "NL", "NETHERLANDS": "NL",
    "IRL": "IE", "IRELAND": "IE",
    "ISR": "IL", "ISRAEL": "IL",
    "CHN": "CN", "CHINA": "CN",
    "PHL": "PH", "PHI": "PH", "PHILIPPINES": "PH",
    "SLV": "SV", "ESA": "SV", "EL SALVADOR": "SV",
    "PAN": "PA", "PANAMA": "PA",
    "ECU": "EC", "ECUADOR": "EC",
    "URY": "UY", "URU": "UY", "URUGUAY": "UY",
    "VEN": "VE", "VENEZUELA": "VE",
    "PRI": "PR", "PUR": "PR", "PUERTO RICO": "PR",
    "BRB": "BB", "BAR": "BB", "BARBADOS": "BB",
    "JAM": "JM", "JAMAICA": "JM",
    "FJI": "FJ", "FIJ": "FJ", "FIJI": "FJ",
}


def country_to_flag_emoji(country_str):
    """Converts a 2-letter ISO code, 3-letter WSL/IOC code, or country name into a flag emoji."""
    if not country_str or pd.isna(country_str):
        return "🏳️"
    c = str(country_str).strip().upper()
    if not c:
        return "🏳️"
    # Special WSL surfing federations
    if c in ("HAW", "HAWAII"):
        return "🌺"
    iso2 = c if (len(c) == 2 and c.isalpha()) else COUNTRY_TO_ISO2.get(c)
    if iso2 and len(iso2) == 2 and iso2.isalpha():
        return chr(127397 + ord(iso2[0])) + chr(127397 + ord(iso2[1]))
    return "🏳️"


def deg_to_compass(deg):
    """Converts degrees (0-360) into a 16-point compass direction."""
    if pd.isna(deg):
        return ""
    dirs = [
        "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
    ]
    ix = int(round(float(deg) / 22.5)) % 16
    return dirs[ix]


def is_end_of_wave_name(name_val):
    """Checks if a manoeuvre name represents 'End Of Wave'."""
    if pd.isna(name_val) or not name_val:
        return False
    return str(name_val).strip().lower() == "end of wave"


def get_wave_judge_scores(
    wave_id, heat_surfer_id=None, heat_id=None, surfer_id=None, wave_number=None
):
    """
    Fetches the 5 individual judge scores & flags for a given wave.
    Uses wave_id primarily, with a fallback on (heat_surfer_id, wave_number) or (heat_id, surfer_id, wave_number)
    in case wave_id was not populated on some rows in wave_judge_score_table.
    """
    df = run_query(
        """
        SELECT DISTINCT ON (judge_order)
            judge_order,
            judge_country,
            judge_flag_url,
            judge_score,
            official_wave_score
        FROM public.wave_judge_score_table
        WHERE wave_id = %s
           OR (
               wave_id IS NULL
               AND wave_number = %s
               AND (
                   heat_surfer_id = %s
                   OR (heat_id = %s AND surfer_id = %s)
               )
           )
        ORDER BY judge_order ASC,
                 CASE WHEN wave_id = %s THEN 0 ELSE 1 END ASC,
                 judge_score_id DESC;
        """,
        (
            int(wave_id),
            int(wave_number) if pd.notna(wave_number) else -1,
            int(heat_surfer_id) if pd.notna(heat_surfer_id) else -1,
            int(heat_id) if pd.notna(heat_id) else -1,
            int(surfer_id) if pd.notna(surfer_id) else -1,
            int(wave_id),
        ),
    )
    return df


def render_judge_scores_panel(judge_df):
    """Renders the 5 individual judge scores with country flags and high/low drop styling."""
    if judge_df.empty:
        st.caption(
            "⚖️ *No individual judge scores recorded in `wave_judge_score_table` for this wave.*"
        )
        return

    # Identify dropped high and low scores when 5 judges are present (WSL rule: drop highest & lowest)
    dropped_orders = set()
    valid_scores = judge_df[judge_df["judge_score"].notna()].copy()
    if len(valid_scores) >= 5:
        sorted_by_score = valid_scores.sort_values(
            by=["judge_score", "judge_order"], ascending=[True, True]
        )
        low_order = int(sorted_by_score.iloc[0]["judge_order"])
        high_order = int(sorted_by_score.iloc[-1]["judge_order"])
        dropped_orders = {low_order, high_order}

    st.markdown("##### ⚖️ Individual Judge Scores (5-Judge Panel)")
    cols = st.columns(len(judge_df))

    for col, (_, jrow) in zip(cols, judge_df.iterrows()):
        j_order = int(jrow["judge_order"])
        j_country = (
            str(jrow["judge_country"]).strip().upper()
            if pd.notna(jrow.get("judge_country"))
            and str(jrow.get("judge_country")).strip()
            else "N/A"
        )
        j_flag_url = (
            str(jrow["judge_flag_url"]).strip()
            if pd.notna(jrow.get("judge_flag_url"))
            and str(jrow.get("judge_flag_url")).strip()
            else ""
        )
        j_score = (
            float(jrow["judge_score"])
            if pd.notna(jrow.get("judge_score"))
            else None
        )
        emoji_flag = country_to_flag_emoji(j_country)

        is_dropped = j_order in dropped_orders
        score_str = f"{j_score:.2f}" if j_score is not None else "N/A"

        border_color = "#3b4252" if is_dropped else "#2ECC71"
        bg_color = "#161922" if is_dropped else "#1a2421"
        score_color = "#8b949e" if is_dropped else "#ffffff"
        text_decor = "line-through" if is_dropped else "none"
        status_badge = (
            '<span style="font-size:10px; color:#8b949e; margin-left:4px;">(Dropped)</span>'
            if is_dropped
            else '<span style="font-size:10px; color:#2ECC71; margin-left:4px;">(Counted)</span>'
            if len(valid_scores) >= 5
            else ""
        )

        if j_flag_url:
            safe_url = html.escape(j_flag_url, quote=True)
            safe_country = html.escape(j_country)
            flag_html = (
                f'<img src="{safe_url}" alt="{safe_country}" '
                f'style="height:18px; width:auto; vertical-align:middle; border-radius:2px; margin-right:6px;" '
                f'onerror="this.style.display=\'none\'">'
                f'<span style="vertical-align:middle;">{emoji_flag} {safe_country}</span>'
            )
        else:
            safe_country = html.escape(j_country)
            flag_html = f'<span style="font-size:16px; vertical-align:middle;">{emoji_flag}</span> <span style="vertical-align:middle;">{safe_country}</span>'

        card_html = f"""
        <div style="
            background-color: {bg_color};
            border: 1px solid {border_color};
            border-radius: 8px;
            padding: 10px 12px;
            text-align: center;
            margin-bottom: 6px;
        ">
            <div style="font-size: 12px; color: #b8dde1; font-weight: 600; margin-bottom: 4px;">
                Judge {j_order} &nbsp;|&nbsp; {flag_html}
            </div>
            <div style="font-size: 22px; font-weight: 700; color: {score_color}; text-decoration: {text_decor};">
                {score_str}
            </div>
            <div>{status_badge}</div>
        </div>
        """
        with col:
            st.markdown(card_html, unsafe_allow_html=True)


def render_event_conditions_banner(wave_row):
    """Renders break details and ERA5 weather/wave conditions below the competition header."""
    parts = []

    # Break info
    break_name = wave_row.get("break_name")
    if pd.notna(break_name) and str(break_name).strip():
        b_meta = []
        if pd.notna(wave_row.get("break_type")) and str(wave_row.get("break_type")).strip():
            b_meta.append(str(wave_row["break_type"]).strip())
        if pd.notna(wave_row.get("break_handedness")) and str(wave_row.get("break_handedness")).strip():
            b_meta.append(str(wave_row["break_handedness"]).strip())
        meta_str = f" ({', '.join(b_meta)})" if b_meta else ""
        parts.append(f"📍 **Break:** `{str(break_name).strip()}{meta_str}`")
    elif pd.notna(wave_row.get("competition_location")) and str(wave_row.get("competition_location")).strip():
        parts.append(f"📍 **Location:** `{str(wave_row['competition_location']).strip()}`")

    # Wave Height
    if pd.notna(wave_row.get("wave_height_m")):
        wh_m = float(wave_row["wave_height_m"])
        wh_ft = wh_m * 3.28084
        parts.append(f"🌊 **Wave Height:** `{wh_m:.2f} m ({wh_ft:.1f} ft)`")

    # Wave Period
    if pd.notna(wave_row.get("wave_period_s")):
        wp_s = float(wave_row["wave_period_s"])
        parts.append(f"⏱️ **Period:** `{wp_s:.1f} s`")

    # Swell / Wave Direction
    if pd.notna(wave_row.get("wave_direction_deg")):
        w_deg = float(wave_row["wave_direction_deg"])
        w_comp = deg_to_compass(w_deg)
        parts.append(f"🧭 **Swell Dir:** `{w_deg:.0f}° ({w_comp})`")

    # Wind Speed & Direction
    if pd.notna(wave_row.get("wind_speed_kmh")):
        wnd_kmh = float(wave_row["wind_speed_kmh"])
        wnd_kts = wnd_kmh * 0.539957
        if pd.notna(wave_row.get("wind_direction_deg")):
            wnd_deg = float(wave_row["wind_direction_deg"])
            wnd_comp = deg_to_compass(wnd_deg)
            parts.append(
                f"💨 **Wind:** `{wnd_kmh:.1f} km/h ({wnd_kts:.1f} kts) @ {wnd_deg:.0f}° ({wnd_comp})`"
            )
        else:
            parts.append(f"💨 **Wind:** `{wnd_kmh:.1f} km/h ({wnd_kts:.1f} kts)`")

    # Surface Pressure
    if pd.notna(wave_row.get("surface_pressure_hpa")):
        pres = float(wave_row["surface_pressure_hpa"])
        parts.append(f"🌡️ **Pressure:** `{pres:.0f} hPa`")

    # Observation Hour
    if pd.notna(wave_row.get("observation_hour")):
        obs_str = str(wave_row["observation_hour"])[:16]
        parts.append(f"🕒 **Observed:** `{obs_str}`")

    if parts:
        st.markdown(" &nbsp;|&nbsp; ".join(parts))
    else:
        st.caption(
            "🌊 *Event Conditions: No ERA5 condition record linked to this heat (`condition_id` is NULL).*"
        )


# -------------------------------------------------------------
# RELIABILITY MODE SQL CTE BUILDERS
# -------------------------------------------------------------
def get_active_manoeuvres_cte(reliability_mode: bool):
    """
    Returns (cte_sql, params_tuple) for active manoeuvres.
- Standard Mode: pulls the most recent version of each tag_id across all users.
- Reliability Mode: pulls ONLY rows tagged by ACTIVE_USER, taking their most recent version.
    """
    if reliability_mode:
        cte = """
        active_manoeuvres AS (
            SELECT
                manoeuvre_id, wave_id, tag_id, tagged_at_sec, manoeuvre_type_id,
                manoeuvre_name, manoeuvre_category, completion, location,
                aerial_grab, aerial_landing, barrel_exit, tagged_by, saved_at
            FROM (
                SELECT DISTINCT ON (m.tag_id)
                    m.manoeuvre_id,
                    m.wave_id,
                    m.tag_id,
                    m.tagged_at_sec,
                    m.manoeuvre_type_id,
                    mt.name AS manoeuvre_name,
                    mt.category AS manoeuvre_category,
                    m.completion,
                    m.location,
                    m.aerial_grab,
                    m.aerial_landing,
                    m.barrel_exit,
                    m.tagged_by,
                    m.saved_at,
                    m.is_deleted
                FROM public.manoeuvre_table m
                LEFT JOIN public.manoeuvre_type_table mt ON m.manoeuvre_type_id = mt.manoeuvre_type_id
                WHERE m.tagged_by = %s
                ORDER BY m.tag_id, m.saved_at DESC, m.manoeuvre_id DESC
            ) sub
            WHERE is_deleted = FALSE
        )
        """
        return cte, (ACTIVE_USER,)
    else:
        cte = """
        active_manoeuvres AS (
            SELECT
                manoeuvre_id, wave_id, tag_id, tagged_at_sec, manoeuvre_type_id,
                manoeuvre_name, manoeuvre_category, completion, location,
                aerial_grab, aerial_landing, barrel_exit, tagged_by, saved_at
            FROM public.vw_active_wave_manoeuvres
        )
        """
        return cte, ()


def get_effective_wave_cte(reliability_mode: bool):
    """
    Returns (cte_sql, params_tuple) for effective wave metadata.
- Standard Mode: uses the latest edit across all users (from wave_table).
- Reliability Mode: uses ONLY edits made by ACTIVE_USER in wave_edit_log_table;
      if ACTIVE_USER has not edited a wave yet, falls back to the initial system baseline
      so another analyst's edits do not leak into Reliability Mode.
    """
    if reliability_mode:
        cte = """
        effective_wave_table AS (
            SELECT
                w.wave_id,
                w.heat_surfer_id,
                w.wave_number,
                w.score,
                w.is_counted,
                COALESCE(w.is_zeroed_by_interference, FALSE) AS is_zeroed_by_interference,
                w.hf_wave_id,
                CASE WHEN user_edit.wave_id IS NOT NULL THEN user_edit.priority_status ELSE init_edit.priority_status END AS priority_status,
                CASE WHEN user_edit.wave_id IS NOT NULL THEN user_edit.front_back_side ELSE init_edit.front_back_side END AS front_back_side,
                COALESCE(user_edit.video_url, init_edit.video_url, w.video_url) AS video_url,
                COALESCE(user_edit.wave_timestamp_sec, init_edit.wave_timestamp_sec, w.wave_timestamp_sec) AS wave_timestamp_sec,
                user_edit.updated_by AS updated_by,
                user_edit.updated_at AS updated_at
            FROM public.wave_table w
            LEFT JOIN LATERAL (
                SELECT wel.wave_id, wel.front_back_side, wel.priority_status, wel.video_url, wel.wave_timestamp_sec,
                       wel.updated_by, wel.updated_at
                FROM public.wave_edit_log_table wel
                WHERE wel.wave_id = w.wave_id
                  AND wel.updated_by = %s
                ORDER BY wel.updated_at DESC, wel.wave_edit_id DESC
                LIMIT 1
            ) user_edit ON TRUE
            LEFT JOIN LATERAL (
                SELECT wel0.front_back_side, wel0.priority_status, wel0.video_url, wel0.wave_timestamp_sec
                FROM public.wave_edit_log_table wel0
                WHERE wel0.wave_id = w.wave_id
                  AND wel0.updated_by = 'System Initial'
                ORDER BY wel0.wave_edit_id ASC
                LIMIT 1
            ) init_edit ON TRUE
        )
        """
        return cte, (ACTIVE_USER,)
    else:
        cte = """
        effective_wave_table AS (
            SELECT
                w.wave_id,
                w.heat_surfer_id,
                w.wave_number,
                w.score,
                w.is_counted,
                COALESCE(w.is_zeroed_by_interference, FALSE) AS is_zeroed_by_interference,
                w.hf_wave_id,
                w.priority_status,
                w.front_back_side,
                w.video_url,
                w.wave_timestamp_sec,
                w.updated_by,
                w.updated_at
            FROM public.wave_table w
        )
        """
        return cte, ()


# -------------------------------------------------------------
# TIME, BOOLEAN & NAVIGATION HELPERS
# -------------------------------------------------------------
def format_mmss(total_seconds):
    """Converts total seconds into MM:SS or HH:MM:SS format."""
    if pd.isna(total_seconds):
        return "00:00"
    total_seconds = float(total_seconds)
    m = int(total_seconds // 60)
    s = int(total_seconds % 60)
    h = int(m // 60)
    if h > 0:
        m = m % 60
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def parse_priority_bool(val):
    """Safely converts PostgreSQL/Pandas/NumPy boolean or None to Python True/False/None."""
    if val is None or pd.isna(val):
        return None
    if isinstance(val, str):
        v = val.strip().lower()
        if v in ("true", "t", "1", "yes"):
            return True
        if v in ("false", "f", "0", "no"):
            return False
        return None
    return bool(val)


def trigger_wave_jump(row_dict):
    """Stages a jump payload to be applied before sidebar widgets render on the next rerun."""
    st.session_state["_pending_wave_jump"] = {
        "competition_id": int(row_dict["competition_id"]),
        "round_id": int(row_dict["round_id"]),
        "heat_id": int(row_dict["heat_id"]),
        "heat_surfer_id": int(row_dict["heat_surfer_id"]),
        "wave_id": int(row_dict["wave_id"]),
    }
    st.rerun()


# Apply any pending wave jump BEFORE sidebar widgets are instantiated
if "_pending_wave_jump" in st.session_state:
    jmp = st.session_state.pop("_pending_wave_jump")
    st.session_state["filter_sel_comp_id"] = jmp["competition_id"]
    st.session_state["filter_sel_round_id"] = jmp["round_id"]
    st.session_state["filter_sel_heat_id"] = jmp["heat_id"]
    st.session_state["filter_sel_heat_surfer_id"] = jmp["heat_surfer_id"]
    st.session_state["filter_sel_wave_id"] = jmp["wave_id"]
    st.session_state["filter_selected_wave_id"] = jmp["wave_id"]
    st.session_state["filter_view_mode"] = "🎯 Notational Tagger"
    st.session_state.pop("scrub_time", None)


# -------------------------------------------------------------
# BIDIRECTIONAL YOUTUBE + PLOTLY COMPONENT (ONE-CLICK TAGGING)
# -------------------------------------------------------------
def extract_youtube_id(url):
    if not url:
        return None
    match = re.search(r"(?:v=|\/)([0-9A-Za-z_-]{11}).*", str(url))
    return match.group(1) if match else None


@st.cache_resource
def get_yt_tagger_component():
    """Creates a lightweight bidirectional Streamlit component for one-click video tagging."""
    comp_dir = os.path.join(tempfile.gettempdir(), "st_yt_surf_tagger_v4")
    os.makedirs(comp_dir, exist_ok=True)
    index_path = os.path.join(comp_dir, "index.html")

    html_code = """<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8" />
    <script src="https://cdn.plot.ly/plotly-2.27.0.min.js"></script>
    <style>
        body { font-family: sans-serif; margin: 0; background: #0e1117; color: white; text-align: center; overflow: hidden; }
        #player-container { position: relative; width: 100%; max-width: 780px; margin: 0 auto; }
        #controls { margin-top: 8px; display: flex; justify-content: center; gap: 8px; flex-wrap: wrap; }
        button {
            background-color: #262730; color: white; border: 1px solid #4f4f55; padding: 8px 13px;
            font-size: 13px; font-weight: bold; border-radius: 6px; cursor: pointer; transition: all 0.15s;
        }
        button:hover { background-color: #3f404a; border-color: #ff4b4b; }
        #play-btn { background-color: #003789; border-color: #004ac9; }
        #tag-now-btn {
            background-color: #ff4b4b; border-color: #ff2121; color: white;
            padding: 8px 18px; font-size: 14px; box-shadow: 0 2px 8px rgba(255, 75, 75, 0.35);
        }
        #tag-now-btn:hover { background-color: #ff2121; transform: translateY(-1px); }
        #time-display { font-size: 14px; font-weight: bold; margin-bottom: 6px; color: #b8dde1; }
        #timeline-plot { width: 100%; height: 155px; margin-top: 6px; cursor: pointer; }
    </style>
</head>
<body>
    <div id="player-container">
        <div id="time-display">▶ Loading Player...</div>
        <div id="youtube-player"></div>
        <div id="timeline-plot"></div>
        <div id="controls">
            <button id="play-btn" onclick="togglePlay()">▶ Play / Pause</button>
            <button onclick="seekBy(-1.0)">⏪ -1s</button>
            <button onclick="seekBy(-0.2)">◀ -0.2s</button>
            <button onclick="seekBy(0.2)">+0.2s ▶</button>
            <button onclick="seekBy(1.0)">+1s ⏩</button>
            <button id="tag-now-btn" onclick="tagManoeuvreNow()">➕ Tag Manoeuvre Here</button>
            <button onclick="jumpToWaveStart()" id="wave-start-btn">🎯 Wave Start</button>
        </div>
    </div>

    <script>
        function sendMessageToStreamlitClient(type, data) {
            var outData = Object.assign({ isStreamlitMessage: true, type: type }, data);
            window.parent.postMessage(outData, "*");
        }
        function setComponentReady() {
            sendMessageToStreamlitClient("streamlit:componentReady", { apiVersion: 1 });
        }
        function setFrameHeight(height) {
            sendMessageToStreamlitClient("streamlit:setFrameHeight", { height: height });
        }
        function setComponentValue(value) {
            sendMessageToStreamlitClient("streamlit:setComponentValue", { value: value });
        }

        var player = null;
        var currentVideoId = null;
        var currentWaveId = null;
        var targetSec = 0.0;
        var waveStartSec = 0.0;
        var wslMarkers = [];
        var userTags = [];
        var selectedTagId = "";
        var ytApiReady = false;
        var pendingRenderArgs = null;
        var timerInterval = null;
        var playheadTraceIdx = null;
        var currentClipStart = 0.0;
        var currentClipEnd = 30.0;

        var tag = document.createElement('script');
        tag.src = "https://www.youtube.com/iframe_api";
        var firstScriptTag = document.getElementsByTagName('script')[0];
        firstScriptTag.parentNode.insertBefore(tag, firstScriptTag);

        function onYouTubeIframeAPIReady() {
            ytApiReady = true;
            if (pendingRenderArgs) {
                initOrUpdatePlayer(pendingRenderArgs);
                pendingRenderArgs = null;
            }
        }

        window.addEventListener("message", function(event) {
            if (event.data.type !== "streamlit:render") return;
            var args = event.data.args;
            if (!ytApiReady) {
                pendingRenderArgs = args;
            } else {
                initOrUpdatePlayer(args);
            }
            setFrameHeight(620);
        });

        function initOrUpdatePlayer(args) {
            var newVid = args.yt_id;
            var newWaveId = String(args.wave_id || "");
            var newTargetSec = parseFloat(args.jump_target_sec || 0);
            waveStartSec = parseFloat(args.wave_start_sec || 0);
            wslMarkers = JSON.parse(args.wsl_json || "[]");
            userTags = JSON.parse(args.tag_json || "[]");
            selectedTagId = String(args.selected_tag_id || "");

            document.getElementById('wave-start-btn').innerText = "🎯 Wave Start (" + waveStartSec.toFixed(1) + "s)";

            if (!player) {
                currentVideoId = newVid;
                currentWaveId = newWaveId;
                targetSec = newTargetSec;
                player = new YT.Player('youtube-player', {
                    height: '340',
                    width: '100%',
                    videoId: currentVideoId,
                    playerVars: {
                        'start': Math.floor(targetSec),
                        'autoplay': 0,
                        'controls': 1,
                        'rel': 0
                    },
                    events: {
                        'onReady': onPlayerReady,
                        'onStateChange': onPlayerStateChange
                    }
                });
            } else {
                if (currentVideoId !== newVid) {
                    currentVideoId = newVid;
                    currentWaveId = newWaveId;
                    targetSec = newTargetSec;
                    player.cueVideoById({ videoId: currentVideoId, startSeconds: targetSec });
                } else if (currentWaveId !== newWaveId) {
                    currentWaveId = newWaveId;
                    targetSec = newTargetSec;
                    if (player.seekTo) {
                        player.seekTo(targetSec, true);
                    }
                } else if (Math.abs(targetSec - newTargetSec) > 0.05) {
                    targetSec = newTargetSec;
                    if (player.seekTo) {
                        player.seekTo(targetSec, true);
                    }
                }
                buildTimeline();
            }
        }

        function onPlayerReady(event) {
            if (timerInterval) clearInterval(timerInterval);
            timerInterval = setInterval(updateTimerDisplay, 100);
            buildTimeline();
            setFrameHeight(620);
        }

        function onPlayerStateChange(event) {
            var btn = document.getElementById('play-btn');
            if (event.data == YT.PlayerState.PLAYING) {
                btn.innerText = "⏸ Pause";
            } else {
                btn.innerText = "▶ Play";
            }
        }

        function getActivePlayTime() {
            if (player && typeof player.getCurrentTime === "function") {
                var t = player.getCurrentTime();
                if (!isNaN(t) && t > 0) return t;
            }
            return targetSec;
        }

        function buildTimeline() {
            // Fixed scale anchored strictly to waveStartSec and tagged manoeuvres
            var clipStart = Math.max(0, waveStartSec - 1.0);
            var clipEnd = waveStartSec + 30.0;

            if (userTags.length > 0) {
                var maxTag = Math.max.apply(null, userTags.map(function(t) { return t.time; }));
                if (maxTag + 3.0 > clipEnd) {
                    clipEnd = maxTag + 3.0;
                }
                var minTag = Math.min.apply(null, userTags.map(function(t) { return t.time; }));
                if (minTag - 1.0 < clipStart) {
                    clipStart = Math.max(0, minTag - 1.0);
                }
            }

            currentClipStart = clipStart;
            currentClipEnd = clipEnd;

            var nowSec = getActivePlayTime();

            var lineTrace = {
                x: [clipStart, clipEnd],
                y: [0, 0],
                mode: 'lines',
                line: { color: '#B8DDE1', width: 5 },
                hoverinfo: 'skip',
                showlegend: false
            };

            // Blue Wave Start Marker (Locked at waveStartSec)
            var waveStartTrace = {
                x: [waveStartSec],
                y: [0],
                mode: 'markers',
                marker: { size: 16, color: '#003789', symbol: 'line-ns-open', line: { width: 3.5, color: '#3b82f6' } },
                text: ["Wave Start (" + waveStartSec.toFixed(1) + "s)"],
                hoverinfo: 'text',
                showlegend: false
            };

            var wslTrace = {
                x: wslMarkers.map(function(m) { return m.time; }),
                y: wslMarkers.map(function() { return 0; }),
                mode: 'markers',
                marker: { size: 12, color: '#9b59b6', symbol: 'square' },
                text: wslMarkers.map(function(m) { return m.label; }),
                hoverinfo: 'text',
                name: 'WSL Markers'
            };

            var tagTrace = {
                x: userTags.map(function(t) { return t.time; }),
                y: userTags.map(function() { return 0; }),
                mode: 'markers+text',
                marker: {
                    size: userTags.map(function(t) {
                        var base = t.is_end_of_wave ? 15 : 14;
                        return String(t.tag_id) === selectedTagId ? base + 2 : base;
                    }),
                    color: userTags.map(function(t) { return t.color; }),
                    symbol: userTags.map(function(t) { return t.symbol || 'diamond'; }),
                    line: {
                        width: userTags.map(function(t) { return String(t.tag_id) === selectedTagId ? 2.5 : 1; }),
                        color: userTags.map(function(t) { return String(t.tag_id) === selectedTagId ? '#FFD700' : '#111111'; })
                    }
                },
                text: userTags.map(function(t, idx) {
                    return t.display_text ? t.display_text : ("#" + (idx + 1));
                }),
                textposition: 'top center',
                textfont: { color: 'white', size: 11 },
                customdata: userTags.map(function(t) { return String(t.tag_id); }),
                hovertext: userTags.map(function(t) { return t.label; }),
                hoverinfo: 'text',
                name: 'User Tags'
            };

            // Yellow circle highlight around the currently selected manoeuvre (NO "Editing" text)
            var selectedTagList = userTags.filter(function(t) { return String(t.tag_id) === selectedTagId; });
            var selectedCircleTrace = {
                x: selectedTagList.map(function(t) { return t.time; }),
                y: selectedTagList.map(function() { return 0; }),
                mode: 'markers',
                marker: {
                    size: 28,
                    color: 'rgba(255, 215, 0, 0.15)',
                    symbol: 'circle',
                    line: { width: 3.5, color: '#FFD700' }
                },
                hovertext: selectedTagList.map(function(t) { return '🟡 Active in Editor: ' + t.label; }),
                hoverinfo: 'text',
                showlegend: false
            };

            var specialTags = userTags.filter(function(t) {
                return !t.is_end_of_wave && (t.category === 'air' || t.category === 'tube' || t.category === 'barrel');
            });
            var specialTrace = {
                x: specialTags.map(function(t) { return t.time; }),
                y: specialTags.map(function() { return -0.58; }),
                mode: 'markers+text',
                marker: {
                    size: 13,
                    color: specialTags.map(function(t) { return t.category === 'air' ? '#00E5FF' : '#38BDF8'; }),
                    symbol: specialTags.map(function(t) { return t.category === 'air' ? 'triangle-up' : 'circle-open-dot'; }),
                    line: { width: 2, color: '#ffffff' }
                },
                text: specialTags.map(function(t) { return t.category === 'air' ? '✈️ AIR' : '🌊 BBL'; }),
                textposition: 'bottom center',
                textfont: { color: '#7dd3fc', size: 10 },
                hovertext: specialTags.map(function(t) { return (t.category === 'air' ? '✈️ Aerial: ' : '🌊 Barrel: ') + t.label; }),
                hoverinfo: 'text',
                name: 'Air / Barrel'
            };

            // Live Moving Video Playhead Bar
            var playheadTrace = {
                x: [nowSec, nowSec],
                y: [-0.98, 0.78],
                mode: 'lines+markers',
                line: { color: '#FF4B4B', width: 3, dash: 'solid' },
                marker: {
                    size: [0, 10],
                    color: '#FF4B4B',
                    symbol: ['circle', 'triangle-down']
                },
                hoverinfo: 'text',
                text: ['Playhead: ' + nowSec.toFixed(1) + 's', 'Playhead: ' + nowSec.toFixed(1) + 's'],
                showlegend: false,
                name: 'Playhead'
            };

            var data = [lineTrace, waveStartTrace];
            if (wslMarkers.length > 0) data.push(wslTrace);
            if (selectedTagList.length > 0) data.push(selectedCircleTrace);
            if (userTags.length > 0) data.push(tagTrace);
            if (specialTags.length > 0) data.push(specialTrace);

            playheadTraceIdx = data.length;
            data.push(playheadTrace);

            var layout = {
                height: 150,
                margin: { l: 20, r: 20, t: 14, b: 28 },
                xaxis: {
                    title: {
                        text: '🔴 Red Bar = Live Playhead  |  🔵 Blue Line = Wave Start  |  🟡 Gold Circle = Active Tag  |  ⚡ Click timeline to seek video',
                        font: { size: 11, color: '#b8dde1' }
                    },
                    range: [clipStart - 2, clipEnd + 2],
                    fixedrange: true,
                    showgrid: true,
                    gridcolor: '#262730'
                },
                yaxis: { visible: false, range: [-1.18, 1.05], fixedrange: true },
                plot_bgcolor: 'rgba(0,0,0,0)',
                paper_bgcolor: 'rgba(0,0,0,0)',
                showlegend: false
            };

            Plotly.react('timeline-plot', data, layout, {responsive: true, displayModeBar: false});

            var plotElem = document.getElementById('timeline-plot');
            if (plotElem.removeAllListeners) {
                plotElem.removeAllListeners('plotly_click');
            }
            plotElem.on('plotly_click', function(evt) {
                if (evt.points && evt.points.length > 0) {
                    var pt = evt.points[0];
                    var clickedTime = pt.x;
                    var targetSeek = Math.max(0, clickedTime - 0.5);
                    if (player && player.seekTo) {
                        player.seekTo(targetSeek, true);
                        player.playVideo();
                        updatePlayheadPosition(targetSeek);
                    }
                    // Client-side seek only: do NOT auto-switch the Streamlit dropdown to avoid rerun lag
                }
            });
        }

        function updatePlayheadPosition(currentTimeSec) {
            var plotElem = document.getElementById('timeline-plot');
            if (!plotElem || playheadTraceIdx === null) return;
            try {
                Plotly.restyle(
                    'timeline-plot',
                    {
                        x: [[currentTimeSec, currentTimeSec]],
                        text: [[
                            'Playhead: ' + currentTimeSec.toFixed(1) + 's',
                            'Playhead: ' + currentTimeSec.toFixed(1) + 's'
                        ]]
                    },
                    [playheadTraceIdx]
                );
            } catch (err) {
                // Ignore transient Plotly resize errors
            }
        }

        function jumpToWaveStart() {
            if (player && player.seekTo) {
                var seekTarget = Math.max(0, waveStartSec - 1.0);
                player.seekTo(seekTarget, true);
                player.pauseVideo();
                updatePlayheadPosition(seekTarget);
            }
        }

        function togglePlay() {
            if (player && player.getPlayerState) {
                var state = player.getPlayerState();
                if (state == YT.PlayerState.PLAYING) {
                    player.pauseVideo();
                } else {
                    player.playVideo();
                }
            }
        }

        function seekBy(seconds) {
            if (player && player.getCurrentTime) {
                var t = Math.max(0, player.getCurrentTime() + seconds);
                player.seekTo(t, true);
                updateTimerDisplay();
            }
        }

        function updateTimerDisplay() {
            if (player && player.getCurrentTime) {
                var t = player.getCurrentTime();
                var m = Math.floor(t / 60);
                var s = Math.floor(t % 60);
                var ms = Math.floor((t % 1) * 10);
                document.getElementById('time-display').innerText =
                    "Live Player Time: " + String(m).padStart(2, '0') + ":" + String(s).padStart(2, '0') + "." + ms + " (" + t.toFixed(1) + "s)";
                updatePlayheadPosition(t);
            }
        }

        function tagManoeuvreNow() {
            if (player && player.getCurrentTime) {
                player.pauseVideo();
                var t = parseFloat(player.getCurrentTime().toFixed(1));
                var btn = document.getElementById('tag-now-btn');
                btn.innerText = "✅ Tagged (" + t.toFixed(1) + "s)! Saving...";
                setTimeout(function() {
                    btn.innerText = "➕ Tag Manoeuvre Here";
                }, 1500);
                setComponentValue({
                    action: "tag_manoeuvre",
                    timestamp: t,
                    nonce: Date.now()
                });
            }
        }

        setComponentReady();
    </script>
</body>
</html>
"""
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(html_code)

    return components.declare_component("yt_surf_tagger_v4", path=comp_dir)


yt_surf_tagger = get_yt_tagger_component()


def render_interactive_youtube_player_with_timeline(
    url,
    wave_start_sec,
    jump_target_sec,
    tags_df,
    wsl_markers_df,
    wave_id,
    selected_tag_id=None,
):
    yt_id = extract_youtube_id(url)
    if not yt_id:
        st.warning("No valid YouTube URL found for this wave.")
        return None

    wsl_data = []
    if not wsl_markers_df.empty:
        for _, r in wsl_markers_df.iterrows():
            wsl_data.append(
                {
                    "time": float(r["marker_timestamp_sec"]),
                    "label": f"WSL {r['marker_type']} ({r['score']}p)"
                    if pd.notna(r["score"])
                    else f"WSL {r['marker_type']}",
                    "type": "wsl",
                }
            )

    tag_data = []
    if not tags_df.empty:
        for i, (_, r) in enumerate(tags_df.iterrows()):
            m_name = (
                str(r["manoeuvre_name"]).strip()
                if pd.notna(r.get("manoeuvre_name"))
                else ""
            )
            is_eow = is_end_of_wave_name(m_name)
            cat_str = (
                str(r["manoeuvre_category"]).strip().lower()
                if pd.notna(r.get("manoeuvre_category"))
                else ""
            )
            tagger_suffix = (
                f" — by {r['tagged_by']}"
                if pd.notna(r.get("tagged_by")) and str(r["tagged_by"]).strip()
                else ""
            )

            if is_eow:
                marker_color = "#9B59B6"  # Purple for End Of Wave
                marker_symbol = "x"
                display_txt = "❌"
                hover_lbl = f"❌ #{i + 1}: End Of Wave{tagger_suffix}"
            else:
                marker_color = (
                    "#2ECC71"
                    if r["completion"] == "complete"
                    else (
                        "#E74C3C"
                        if r["completion"] == "incomplete"
                        else "#F39C12"
                    )
                )
                marker_symbol = "diamond"
                display_txt = f"#{i + 1}"
                hover_lbl = f"#{i + 1}: {m_name or 'Unassigned'} ({r['completion'] or 'Pending'}){tagger_suffix}"

            tag_data.append(
                {
                    "tag_id": str(r["tag_id"]),
                    "time": float(r["tagged_at_sec"]),
                    "label": hover_lbl,
                    "color": marker_color,
                    "symbol": marker_symbol,
                    "display_text": display_txt,
                    "is_end_of_wave": is_eow,
                    "category": cat_str,
                    "type": "tag",
                }
            )

    component_event = yt_surf_tagger(
        yt_id=yt_id,
        wave_id=int(wave_id),
        jump_target_sec=float(jump_target_sec),
        wave_start_sec=float(wave_start_sec),
        wsl_json=json.dumps(wsl_data),
        tag_json=json.dumps(tag_data),
        selected_tag_id=str(selected_tag_id or ""),
        key=f"yt_player_wave_{wave_id}",
        default=None,
    )
    return component_event


# -------------------------------------------------------------
# SIDEBAR: USER BADGE, RELIABILITY MODE & CASCADING FILTERS
# -------------------------------------------------------------
st.sidebar.markdown(f"👤 **Active Analyst:** `{ACTIVE_USER}`")
if st.sidebar.button("🚪 Switch User / Sign Out", use_container_width=True):
    st.session_state["password_correct"] = False
    st.session_state.pop("active_user", None)
    st.rerun()

reliability_mode = st.sidebar.checkbox(
    "🔒 Reliability Mode (My Tags & Edits Only)",
    value=st.session_state.get("filter_reliability_mode", False),
    key="filter_reliability_mode",
    help=(
        f"When checked, only manoeuvres and wave edits saved by {ACTIVE_USER} "
        "are loaded to pre-populate the app. When unchecked, the most recent "
        "entries across all users are displayed."
    ),
)
if reliability_mode:
    st.sidebar.info(
        f"🔒 **Reliability Mode Active**\nShowing only tags & wave updates by **{ACTIVE_USER}**."
    )

st.sidebar.divider()
st.sidebar.title("🏄‍♂️ Wave Selector")

if st.sidebar.button("🔄 Reset Filters", use_container_width=True):
    for key in list(st.session_state.keys()):
        if key.startswith("filter_") and key != "filter_reliability_mode":
            del st.session_state[key]
    st.rerun()

advanced_id_mode = st.sidebar.checkbox(
    "🔍 Advanced: Filter by Exact IDs",
    value=st.session_state.get("filter_advanced_id_mode", False),
    key="filter_advanced_id_mode",
)

st.sidebar.markdown("##### 🎯 Wave Filter Criteria")
only_counted = st.sidebar.checkbox(
    "✅ Only Counted Waves (is_counted = TRUE)",
    value=st.session_state.get("filter_only_counted", False),
    key="filter_only_counted",
)
only_with_ha_video = st.sidebar.checkbox(
    "🎥 Only Waves with Heat Analyzer Video",
    value=st.session_state.get("filter_only_with_ha_video", False),
    key="filter_only_with_ha_video",
)

wave_filter_clauses = []
if only_counted:
    wave_filter_clauses.append("w.is_counted IS TRUE")
if only_with_ha_video:
    wave_filter_clauses.append("""
        (
            (w.video_url IS NOT NULL AND TRIM(w.video_url) <> '')
            OR EXISTS (
                SELECT 1 FROM public.heat_analyzer_marker_table ham
                WHERE ham.heat_id = hs.heat_id
                  AND ham.surfer_id = hs.surfer_id
                  AND ham.video_url IS NOT NULL
                  AND TRIM(ham.video_url) <> ''
                  AND (
                      ham.score IS NULL
                      OR w.score IS NULL
                      OR ROUND(ham.score::numeric, 2) = ROUND(w.score::numeric, 2)
                  )
            )
        )
    """)

wave_filter_sql = ""
if wave_filter_clauses:
    wave_filter_sql = " AND " + " AND ".join(wave_filter_clauses)

eff_wave_cte, eff_wave_params = get_effective_wave_cte(reliability_mode)

current_wave = None
selected_wave_id = None

if advanced_id_mode:
    st.sidebar.subheader("Direct ID Lookup")
    sel_comp_id = st.sidebar.number_input(
        "Competition ID",
        min_value=1,
        step=1,
        value=st.session_state.get("filter_sel_comp_id", 1),
        key="filter_sel_comp_id",
    )
    sel_round_id = st.sidebar.number_input(
        "Round ID",
        min_value=1,
        step=1,
        value=st.session_state.get("filter_sel_round_id", 1),
        key="filter_sel_round_id",
    )
    sel_heat_id = st.sidebar.number_input(
        "Heat ID",
        min_value=1,
        step=1,
        value=st.session_state.get("filter_sel_heat_id", 1),
        key="filter_sel_heat_id",
    )
    sel_heat_surfer_id = st.sidebar.number_input(
        "Heat Surfer ID",
        min_value=1,
        step=1,
        value=st.session_state.get("filter_sel_heat_surfer_id", 1),
        key="filter_sel_heat_surfer_id",
    )
    selected_wave_id = st.sidebar.number_input(
        "Wave ID",
        min_value=1,
        step=1,
        value=st.session_state.get("filter_selected_wave_id", 1),
        key="filter_selected_wave_id",
    )

    wave_check = run_query(
        f"""
        WITH {eff_wave_cte}
        SELECT
            w.wave_id, w.wave_number, w.score, w.priority_status,
            w.front_back_side, w.is_counted, w.is_zeroed_by_interference,
            w.updated_by, w.updated_at,
            COALESCE(NULLIF(TRIM(w.video_url), ''), ham_meta.video_url) AS video_url,
            COALESCE(w.wave_timestamp_sec, ham_meta.marker_timestamp_sec, 120.0) AS wave_timestamp_sec,
            c.competition_id, c.competition_name, c.competition_location, c.event_year, c.tour,
            r.round_id,
            COALESCE(
                NULLIF(TRIM(wjs_r.wsl_round_name), ''),
                NULLIF(TRIM(ham_meta.bracket_name), ''),
                r.round_name
            ) AS round_name,
            r.round_division,
            h.heat_id, h.heat_number, h.heat_date, h.condition_id,
            hs.heat_surfer_id, hs.surfer_id, hs.jersey_colour,
            hs.total_heat_score, hs.place_in_heat,
            s.first_name || ' ' || s.last_name AS surfer_name,
            ham_meta.bracket_name, ham_meta.heat_label,
            ec.observation_hour, ec.wave_height_m, ec.wave_period_s, ec.wave_direction_deg,
            ec.wind_speed_kmh, ec.wind_direction_deg, ec.surface_pressure_hpa,
            b.name AS break_name, b.break_type, b.break_handedness
        FROM effective_wave_table w
        JOIN public.heat_surfer_table hs ON w.heat_surfer_id = hs.heat_surfer_id
        JOIN public.surfer_table s ON hs.surfer_id = s.surfer_id
        JOIN public.heat_table h ON hs.heat_id = h.heat_id
        JOIN public.round_table r ON h.round_id = r.round_id
        JOIN public.competition_table c ON r.competition_id = c.competition_id
        LEFT JOIN public.era5_conditions_table ec ON h.condition_id = ec.condition_id
        LEFT JOIN public.break_table b ON COALESCE(c.break_id, ec.break_id) = b.break_id
        LEFT JOIN LATERAL (
            SELECT wjs.round_name AS wsl_round_name
            FROM public.wave_judge_score_table wjs
            WHERE wjs.round_id = r.round_id
              AND wjs.round_name IS NOT NULL
              AND TRIM(wjs.round_name) <> ''
            LIMIT 1
        ) wjs_r ON TRUE
        LEFT JOIN LATERAL (
            SELECT ham.bracket_name, ham.heat_label, ham.video_url, ham.marker_timestamp_sec
            FROM public.heat_analyzer_marker_table ham
            WHERE ham.heat_id = h.heat_id
              AND (ham.surfer_id = s.surfer_id OR ham.surfer_id IS NULL)
            ORDER BY
                CASE WHEN ham.surfer_id = s.surfer_id AND ROUND(ham.score::numeric, 2) = ROUND(w.score::numeric, 2) THEN 0
                     WHEN ham.surfer_id = s.surfer_id THEN 1
                     ELSE 2
                END,
                ham.marker_id ASC
            LIMIT 1
        ) ham_meta ON TRUE
        WHERE w.wave_id = %s {wave_filter_sql};
    """,
        eff_wave_params + (int(selected_wave_id),),
    )

    if wave_check.empty:
        st.warning(
            f"Wave ID {selected_wave_id} not found (or excluded by active filters)."
        )
        current_wave = None
        selected_wave_id = None
    else:
        current_wave = wave_check.iloc[0]

else:
    comp_df = run_query(
        f"""
        WITH {eff_wave_cte}
        SELECT c.competition_id, c.competition_name, c.event_year, c.tour
        FROM public.competition_table c
        WHERE EXISTS (
            SELECT 1
            FROM public.round_table r
            JOIN public.heat_table h ON h.round_id = r.round_id
            JOIN public.heat_surfer_table hs ON hs.heat_id = h.heat_id
            JOIN effective_wave_table w ON w.heat_surfer_id = hs.heat_surfer_id
            WHERE r.competition_id = c.competition_id {wave_filter_sql}
        )
        ORDER BY c.competition_start_date DESC NULLS LAST, c.event_year DESC NULLS LAST, c.competition_id DESC;
    """,
        eff_wave_params,
    )

    if comp_df.empty:
        st.sidebar.warning("No competitions match the selected filters.")
        selected_wave_id = None
    else:
        comp_df["label"] = (
            comp_df["competition_name"]
            + " (ID: "
            + comp_df["competition_id"].astype(str)
            + ")"
        )
        comp_id_list = [int(x) for x in comp_df["competition_id"].tolist()]
        comp_id_to_label = dict(zip(comp_id_list, comp_df["label"].tolist()))

        curr_comp_id = st.session_state.get(
            "filter_sel_comp_id", comp_id_list[0]
        )
        if curr_comp_id not in comp_id_list:
            curr_comp_id = comp_id_list[0]
            st.session_state["filter_sel_comp_id"] = curr_comp_id

        sel_comp_id = st.sidebar.selectbox(
            "1. Competition",
            options=comp_id_list,
            format_func=lambda cid: comp_id_to_label.get(cid, str(cid)),
            index=comp_id_list.index(curr_comp_id),
            key="filter_sel_comp_id",
        )

        round_df = run_query(
            f"""
            WITH {eff_wave_cte}
            SELECT
                r.round_id,
                r.round_name,
                r.round_division,
                COALESCE(
                    NULLIF(TRIM(wjs_r.wsl_round_name), ''),
                    NULLIF(TRIM(ham_r.bracket_name), ''),
                    r.round_name
                ) AS display_round_name
            FROM public.round_table r
            LEFT JOIN LATERAL (
                SELECT wjs.round_name AS wsl_round_name
                FROM public.wave_judge_score_table wjs
                WHERE wjs.round_id = r.round_id
                  AND wjs.round_name IS NOT NULL
                  AND TRIM(wjs.round_name) <> ''
                LIMIT 1
            ) wjs_r ON TRUE
            LEFT JOIN LATERAL (
                SELECT ham.bracket_name
                FROM public.heat_table h_sub
                JOIN public.heat_analyzer_marker_table ham ON ham.heat_id = h_sub.heat_id
                WHERE h_sub.round_id = r.round_id
                  AND ham.bracket_name IS NOT NULL
                  AND TRIM(ham.bracket_name) <> ''
                LIMIT 1
            ) ham_r ON TRUE
            WHERE r.competition_id = %s
              AND EXISTS (
                  SELECT 1
                  FROM public.heat_table h
                  JOIN public.heat_surfer_table hs ON hs.heat_id = h.heat_id
                  JOIN effective_wave_table w ON w.heat_surfer_id = hs.heat_surfer_id
                  WHERE h.round_id = r.round_id {wave_filter_sql}
              )
            ORDER BY r.round_order, r.round_id;
        """,
            eff_wave_params + (int(sel_comp_id),),
        )

        if round_df.empty:
            st.sidebar.info(
                "No rounds match the selected filters for this competition."
            )
            selected_wave_id = None
        else:
            def _build_round_label(row):
                disp_name = str(row["display_round_name"]).strip()
                raw_name = str(row["round_name"]).strip()
                div_str = (
                    f" ({row['round_division']})"
                    if pd.notna(row["round_division"])
                    and str(row["round_division"]).strip()
                    else ""
                )
                raw_suffix = (
                    f" [{raw_name}, ID: {row['round_id']}]"
                    if disp_name.lower() != raw_name.lower()
                    else f" [Round ID: {row['round_id']}]"
                )
                return f"{disp_name}{div_str}{raw_suffix}"

            round_df["label"] = round_df.apply(_build_round_label, axis=1)
            round_id_list = [int(x) for x in round_df["round_id"].tolist()]
            round_id_to_label = dict(
                zip(round_id_list, round_df["label"].tolist())
            )

            curr_round_id = st.session_state.get(
                "filter_sel_round_id", round_id_list[0]
            )
            if curr_round_id not in round_id_list:
                curr_round_id = round_id_list[0]
                st.session_state["filter_sel_round_id"] = curr_round_id

            sel_round_id = st.sidebar.selectbox(
                "2. Round",
                options=round_id_list,
                format_func=lambda rid: round_id_to_label.get(rid, str(rid)),
                index=round_id_list.index(curr_round_id),
                key="filter_sel_round_id",
            )

            heat_df = run_query(
                f"""
                WITH {eff_wave_cte}
                SELECT
                    h.heat_id,
                    h.heat_number,
                    ham_h.bracket_name,
                    ham_h.heat_label
                FROM public.heat_table h
                LEFT JOIN LATERAL (
                    SELECT ham.bracket_name, ham.heat_label
                    FROM public.heat_analyzer_marker_table ham
                    WHERE ham.heat_id = h.heat_id
                    LIMIT 1
                ) ham_h ON TRUE
                WHERE h.round_id = %s
                  AND EXISTS (
                      SELECT 1
                      FROM public.heat_surfer_table hs
                      JOIN effective_wave_table w ON w.heat_surfer_id = hs.heat_surfer_id
                      WHERE hs.heat_id = h.heat_id {wave_filter_sql}
                  )
                ORDER BY h.heat_number;
            """,
                eff_wave_params + (int(sel_round_id),),
            )

            if heat_df.empty:
                st.sidebar.info(
                    "No heats match the selected filters for this round."
                )
                selected_wave_id = None
            else:
                heat_df["label"] = heat_df.apply(
                    lambda r: (
                        f"Heat {r['heat_number']}"
                        + (
                            f" ({r['heat_label']})"
                            if pd.notna(r["heat_label"])
                            and str(r["heat_label"]).strip()
                            else ""
                        )
                        + f" [Heat ID: {r['heat_id']}]"
                    ),
                    axis=1,
                )
                heat_id_list = [int(x) for x in heat_df["heat_id"].tolist()]
                heat_id_to_label = dict(
                    zip(heat_id_list, heat_df["label"].tolist())
                )

                curr_heat_id = st.session_state.get(
                    "filter_sel_heat_id", heat_id_list[0]
                )
                if curr_heat_id not in heat_id_list:
                    curr_heat_id = heat_id_list[0]
                    st.session_state["filter_sel_heat_id"] = curr_heat_id

                sel_heat_id = st.sidebar.selectbox(
                    "3. Heat",
                    options=heat_id_list,
                    format_func=lambda hid: heat_id_to_label.get(hid, str(hid)),
                    index=heat_id_list.index(curr_heat_id),
                    key="filter_sel_heat_id",
                )

                surfer_df = run_query(
                    f"""
                    WITH {eff_wave_cte}
                    SELECT
                        hs.heat_surfer_id,
                        hs.surfer_id,
                        s.first_name || ' ' || s.last_name AS surfer_name,
                        hs.jersey_colour
                    FROM public.heat_surfer_table hs
                    JOIN public.surfer_table s ON hs.surfer_id = s.surfer_id
                    WHERE hs.heat_id = %s
                      AND EXISTS (
                          SELECT 1
                          FROM effective_wave_table w
                          WHERE w.heat_surfer_id = hs.heat_surfer_id {wave_filter_sql}
                      )
                    ORDER BY hs.place_in_heat NULLS LAST, surfer_name;
                """,
                    eff_wave_params + (int(sel_heat_id),),
                )

                if surfer_df.empty:
                    st.sidebar.info(
                        "No surfers match the selected filters in this heat."
                    )
                    selected_wave_id = None
                else:
                    surfer_df["label"] = (
                        surfer_df["surfer_name"]
                        + surfer_df["jersey_colour"]
                        .fillna("")
                        .apply(lambda x: f" [{x}]" if x else "")
                        + " [Surfer ID: "
                        + surfer_df["surfer_id"].astype(str)
                        + ", HS ID: "
                        + surfer_df["heat_surfer_id"].astype(str)
                        + "]"
                    )
                    hs_id_list = [
                        int(x) for x in surfer_df["heat_surfer_id"].tolist()
                    ]
                    hs_id_to_label = dict(
                        zip(hs_id_list, surfer_df["label"].tolist())
                    )

                    curr_hs_id = st.session_state.get(
                        "filter_sel_heat_surfer_id", hs_id_list[0]
                    )
                    if curr_hs_id not in hs_id_list:
                        curr_hs_id = hs_id_list[0]
                        st.session_state["filter_sel_heat_surfer_id"] = (
                            curr_hs_id
                        )

                    sel_heat_surfer_id = st.sidebar.selectbox(
                        "4. Surfer",
                        options=hs_id_list,
                        format_func=lambda hsid: hs_id_to_label.get(
                            hsid, str(hsid)
                        ),
                        index=hs_id_list.index(curr_hs_id),
                        key="filter_sel_heat_surfer_id",
                    )

                    wave_df = run_query(
                        f"""
                        WITH {eff_wave_cte}
                        SELECT
                            w.wave_id, w.wave_number, w.score, w.priority_status,
                            w.front_back_side, w.is_counted, w.is_zeroed_by_interference,
                            w.updated_by, w.updated_at,
                            COALESCE(NULLIF(TRIM(w.video_url), ''), ham_meta.video_url) AS video_url,
                            COALESCE(w.wave_timestamp_sec, ham_meta.marker_timestamp_sec, 120.0) AS wave_timestamp_sec,
                            c.competition_id, c.competition_name, c.competition_location, c.event_year, c.tour,
                            r.round_id,
                            COALESCE(
                                NULLIF(TRIM(wjs_r.wsl_round_name), ''),
                                NULLIF(TRIM(ham_meta.bracket_name), ''),
                                r.round_name
                            ) AS round_name,
                            r.round_division,
                            h.heat_id, h.heat_number, h.heat_date, h.condition_id,
                            hs.heat_surfer_id, hs.surfer_id, hs.jersey_colour,
                            hs.total_heat_score, hs.place_in_heat,
                            s.first_name || ' ' || s.last_name AS surfer_name,
                            ham_meta.bracket_name, ham_meta.heat_label,
                            ec.observation_hour, ec.wave_height_m, ec.wave_period_s, ec.wave_direction_deg,
                            ec.wind_speed_kmh, ec.wind_direction_deg, ec.surface_pressure_hpa,
                            b.name AS break_name, b.break_type, b.break_handedness
                        FROM effective_wave_table w
                        JOIN public.heat_surfer_table hs ON w.heat_surfer_id = hs.heat_surfer_id
                        JOIN public.surfer_table s ON hs.surfer_id = s.surfer_id
                        JOIN public.heat_table h ON hs.heat_id = h.heat_id
                        JOIN public.round_table r ON h.round_id = r.round_id
                        JOIN public.competition_table c ON r.competition_id = c.competition_id
                        LEFT JOIN public.era5_conditions_table ec ON h.condition_id = ec.condition_id
                        LEFT JOIN public.break_table b ON COALESCE(c.break_id, ec.break_id) = b.break_id
                        LEFT JOIN LATERAL (
                            SELECT wjs.round_name AS wsl_round_name
                            FROM public.wave_judge_score_table wjs
                            WHERE wjs.round_id = r.round_id
                              AND wjs.round_name IS NOT NULL
                              AND TRIM(wjs.round_name) <> ''
                            LIMIT 1
                        ) wjs_r ON TRUE
                        LEFT JOIN LATERAL (
                            SELECT ham.bracket_name, ham.heat_label, ham.video_url, ham.marker_timestamp_sec
                            FROM public.heat_analyzer_marker_table ham
                            WHERE ham.heat_id = h.heat_id
                              AND (ham.surfer_id = s.surfer_id OR ham.surfer_id IS NULL)
                            ORDER BY
                                CASE WHEN ham.surfer_id = s.surfer_id AND ROUND(ham.score::numeric, 2) = ROUND(w.score::numeric, 2) THEN 0
                                     WHEN ham.surfer_id = s.surfer_id THEN 1
                                     ELSE 2
                                END,
                                ham.marker_id ASC
                            LIMIT 1
                        ) ham_meta ON TRUE
                        WHERE w.heat_surfer_id = %s {wave_filter_sql}
                        ORDER BY w.wave_number;
                    """,
                        eff_wave_params + (int(sel_heat_surfer_id),),
                    )

                    if wave_df.empty:
                        st.sidebar.info(
                            "No waves match the selected filters for this surfer."
                        )
                        selected_wave_id = None
                    else:
                        wave_df["label"] = wave_df.apply(
                            lambda r: (
                                f"Wave #{r['wave_number']} (ID: {r['wave_id']}) — "
                                f"Score: {r['score'] if pd.notna(r['score']) else 'N/A'}"
                                + (" ⭐" if r.get("is_counted") else "")
                                + (" 🚨" if r.get("is_zeroed_by_interference") else "")
                                + (
                                    f" [{r['front_back_side']}]"
                                    if pd.notna(r.get("front_back_side"))
                                    and str(r.get("front_back_side")).strip()
                                    else ""
                                )
                            ),
                            axis=1,
                        )
                        wave_id_list = [
                            int(x) for x in wave_df["wave_id"].tolist()
                        ]
                        wave_id_to_label = dict(
                            zip(wave_id_list, wave_df["label"].tolist())
                        )

                        curr_wave_id = st.session_state.get(
                            "filter_sel_wave_id", wave_id_list[0]
                        )
                        if curr_wave_id not in wave_id_list:
                            curr_wave_id = wave_id_list[0]
                            st.session_state["filter_sel_wave_id"] = (
                                curr_wave_id
                            )

                        selected_wave_id = st.sidebar.selectbox(
                            "5. Wave (Score)",
                            options=wave_id_list,
                            format_func=lambda wid: wave_id_to_label.get(
                                wid, str(wid)
                            ),
                            index=wave_id_list.index(curr_wave_id),
                            key="filter_sel_wave_id",
                        )
                        current_wave = wave_df[
                            wave_df["wave_id"] == selected_wave_id
                        ].iloc[0]

st.sidebar.divider()
view_mode = st.sidebar.radio(
    "App Mode",
    [
        "🎯 Notational Tagger",
        "📈 Notation Coverage & Wave Tracker",
        "📊 Audit Log & Export",
    ],
    key="filter_view_mode",
)

# -------------------------------------------------------------
# MODE 1: NOTATIONAL TAGGER
# -------------------------------------------------------------
if view_mode == "🎯 Notational Tagger":
    if not selected_wave_id or current_wave is None:
        st.info(
            "👈 Select a Competition, Round, Heat, Surfer, and Wave from the left sidebar."
        )
        st.stop()

    # Re-fetch fresh wave details respecting Reliability Mode
    fresh_wave_df = run_query(
        f"""
        WITH {eff_wave_cte}
        SELECT w.wave_id, w.wave_number, w.score, w.priority_status,
               w.front_back_side, w.is_counted, w.is_zeroed_by_interference,
               w.video_url AS raw_video_url,
               w.wave_timestamp_sec AS raw_wave_ts, w.updated_by, w.updated_at
        FROM effective_wave_table w
        WHERE w.wave_id = %s;
        """,
        eff_wave_params + (int(selected_wave_id),),
    )
    if not fresh_wave_df.empty:
        fw = fresh_wave_df.iloc[0]
        current_wave["priority_status"] = fw["priority_status"]
        current_wave["front_back_side"] = fw["front_back_side"]
        current_wave["is_counted"] = fw["is_counted"]
        current_wave["is_zeroed_by_interference"] = fw["is_zeroed_by_interference"]
        current_wave["updated_by"] = fw["updated_by"]
        current_wave["updated_at"] = fw["updated_at"]
        if pd.notna(fw["raw_video_url"]) and str(fw["raw_video_url"]).strip():
            current_wave["video_url"] = fw["raw_video_url"]
        if pd.notna(fw["raw_wave_ts"]):
            current_wave["wave_timestamp_sec"] = fw["raw_wave_ts"]

    wave_ts = (
        float(current_wave["wave_timestamp_sec"])
        if pd.notna(current_wave["wave_timestamp_sec"])
        else 60.0
    )
    video_url = (
        current_wave["video_url"] if pd.notna(current_wave["video_url"]) else ""
    )

    if (
        "scrub_time" not in st.session_state
        or st.session_state.get("last_wave_id") != selected_wave_id
    ):
        st.session_state["scrub_time"] = max(0.0, wave_ts - 1.0)
        st.session_state["last_wave_id"] = selected_wave_id

    # Top Description Display
    bracket_disp = (
        str(current_wave["bracket_name"]).strip()
        if pd.notna(current_wave.get("bracket_name"))
        and str(current_wave.get("bracket_name")).strip()
        else str(current_wave.get("round_name", "N/A"))
    )
    heat_lbl_disp = (
        str(current_wave["heat_label"]).strip()
        if pd.notna(current_wave.get("heat_label"))
        and str(current_wave.get("heat_label")).strip()
        else f"Heat {current_wave.get('heat_number', 'N/A')}"
    )
    jersey_disp = (
        f" ({current_wave['jersey_colour']})"
        if pd.notna(current_wave.get("jersey_colour"))
        and str(current_wave.get("jersey_colour")).strip()
        else ""
    )

    mode_badge = (
        f"🔒 **Reliability Mode ({ACTIVE_USER} Only)**"
        if reliability_mode
        else f"🌐 **Standard Mode (Latest Global Data — Logged in as {ACTIVE_USER})**"
    )

    st.markdown(
        f"### 🏄 **{current_wave.get('competition_name', 'Competition')}**  \n"
        f"**Round / Bracket:** `{current_wave.get('round_name', bracket_disp)}` &nbsp;|&nbsp; "
        f"**Heat Label:** `{heat_lbl_disp}` *(Heat #{current_wave.get('heat_number')})* &nbsp;|&nbsp; "
        f"**Surfer:** `{current_wave.get('surfer_name', 'N/A')}{jersey_disp}` &nbsp;|&nbsp; {mode_badge}"
    )

    # Event & Break Conditions Row (from era5_conditions_table & break_table)
    render_event_conditions_banner(current_wave)

    # Header Metrics Bar
    fb_side = (
        str(current_wave["front_back_side"]).strip()
        if pd.notna(current_wave.get("front_back_side"))
        and str(current_wave.get("front_back_side")).strip()
        else "N/A"
    )
    is_cnt_str = (
        "Yes ⭐"
        if pd.notna(current_wave.get("is_counted"))
        and bool(current_wave.get("is_counted"))
        else "No"
    )

    is_interf = (
        pd.notna(current_wave.get("is_zeroed_by_interference"))
        and bool(current_wave.get("is_zeroed_by_interference"))
    )
    interf_str = "Yes 🚨" if is_interf else "No"

    heat_score_val = current_wave.get("total_heat_score")
    heat_score_str = (
        f"{float(heat_score_val):.2f} pts"
        if pd.notna(heat_score_val)
        else "N/A"
    )

    prio_bool = parse_priority_bool(current_wave.get("priority_status"))
    prio_disp = (
        "Yes" if prio_bool is True else ("No" if prio_bool is False else "None")
    )

    m1, m2, m3, m4, m5, m6, m7, m8, m9 = st.columns(9)
    m1.metric("Wave ID", f"#{selected_wave_id} (W{current_wave['wave_number']})")
    m2.metric(
        "Wave Score",
        f"{current_wave['score']} pts"
        if pd.notna(current_wave["score"])
        else "N/A",
    )
    m3.metric("Heat Score", heat_score_str)
    m4.metric("Direction", fb_side)
    m5.metric("Counted", is_cnt_str)
    m6.metric(
        "Interference",
        interf_str,
        help=(
            "Flagged via `is_zeroed_by_interference` (Tier 1: 2nd-best wave halved; "
            "Tier 2: best wave halved; Tier 3: best wave zeroed)."
        ),
    )
    m7.metric("Priority", prio_disp)
    m8.metric("Wave Timestamp", format_mmss(wave_ts))
    m9.metric("Active Scrub Time", format_mmss(st.session_state["scrub_time"]))

    # 5-Judge Panel Scores & Country Flags
    judge_scores_df = get_wave_judge_scores(
        wave_id=selected_wave_id,
        heat_surfer_id=current_wave.get("heat_surfer_id"),
        heat_id=current_wave.get("heat_id"),
        surfer_id=current_wave.get("surfer_id"),
        wave_number=current_wave.get("wave_number"),
    )
    render_judge_scores_panel(judge_scores_df)

    if pd.notna(current_wave.get("updated_by")) and str(
        current_wave.get("updated_by")
    ).strip():
        upd_ts_str = (
            current_wave["updated_at"].strftime("%Y-%m-%d %H:%M:%S")
            if pd.notna(current_wave.get("updated_at"))
            else "N/A"
        )
        st.caption(
            f"📝 **Wave Metadata Last Updated By:** `{current_wave['updated_by']}` at `{upd_ts_str}`"
        )

    st.divider()

    man_cte, man_params = get_active_manoeuvres_cte(reliability_mode)
    tags_df = run_query(
        f"""
        WITH {man_cte}
        SELECT 
            manoeuvre_id, tag_id, tagged_at_sec, manoeuvre_type_id, 
            manoeuvre_name, manoeuvre_category, completion, location, 
            aerial_grab, aerial_landing, barrel_exit, tagged_by, saved_at
        FROM active_manoeuvres
        WHERE wave_id = %s
        ORDER BY tagged_at_sec ASC;
    """,
        man_params + (int(selected_wave_id),),
    )

    # Pre-resolve the active selected_tag_id so the timeline circle highlight and right-hand dropdown stay in sync
    if not tags_df.empty:
        valid_tag_ids = list(tags_df["tag_id"].astype(str))
        if (
            "selected_tag_id" not in st.session_state
            or st.session_state["selected_tag_id"] not in valid_tag_ids
        ):
            st.session_state["selected_tag_id"] = valid_tag_ids[0]
    else:
        st.session_state["selected_tag_id"] = None

    wsl_markers_df = run_query(
        """
        SELECT
            ham.marker_id,
            ham.marker_timestamp_sec,
            ham.surfer_name,
            ham.marker_type,
            ham.score,
            ham.marker_css_class,
            ham.bracket_name,
            ham.heat_label,
            ham.jersey_colour
        FROM public.heat_analyzer_marker_table ham
        WHERE (
            (ham.heat_id = %s AND (ham.surfer_id = %s OR ham.surfer_id IS NULL))
            OR (ham.heat_id IS NULL AND ham.video_url = %s)
        )
        ORDER BY ham.marker_timestamp_sec ASC;
    """,
        (
            int(current_wave["heat_id"]),
            int(current_wave["surfer_id"]),
            str(video_url),
        ),
    )

    wave_specific_markers_df = pd.DataFrame()
    if not wsl_markers_df.empty:
        score_match_mask = (
            wsl_markers_df["score"].notna()
            & pd.notna(current_wave["score"])
            & (
                wsl_markers_df["score"].astype(float).round(2)
                == round(float(current_wave["score"]), 2)
            )
            & ((wsl_markers_df["marker_timestamp_sec"] - wave_ts).abs() <= 45)
        )
        window_mask = (
            wsl_markers_df["marker_timestamp_sec"] >= wave_ts - 5
        ) & (wsl_markers_df["marker_timestamp_sec"] <= wave_ts + 35)
        wave_specific_markers_df = wsl_markers_df[
            score_match_mask | window_mask
        ].copy()
        if wave_specific_markers_df.empty:
            if pd.notna(current_wave["score"]):
                wave_specific_markers_df = wsl_markers_df[
                    wsl_markers_df["score"].notna()
                    & (
                        wsl_markers_df["score"].astype(float).round(2)
                        == round(float(current_wave["score"]), 2)
                    )
                ].copy()

    clip_start = max(0.0, wave_ts - 1.0)
    clip_end = wave_ts + 30.0
    if not tags_df.empty:
        max_tag_sec = float(tags_df["tagged_at_sec"].max())
        clip_end = max(clip_end, max_tag_sec + 3.0)

    col_vid, col_editor = st.columns([1.35, 1.0], gap="large")

    with col_vid:
        st.subheader("📺 Interactive Video Player & Timeline")
        st.caption(
            f"💡 Click **➕ Tag Manoeuvre Here** directly under the video to log the live timestamp as **{ACTIVE_USER}**."
        )

        # Pass wave_ts as fixed wave_start_sec, and scrub_time as jump_target_sec
        player_event = render_interactive_youtube_player_with_timeline(
            url=video_url,
            wave_start_sec=wave_ts,
            jump_target_sec=st.session_state["scrub_time"],
            tags_df=tags_df,
            wsl_markers_df=wave_specific_markers_df,
            wave_id=selected_wave_id,
            selected_tag_id=st.session_state.get("selected_tag_id"),
        )

        if isinstance(player_event, dict):
            event_nonce = player_event.get("nonce")
            if (
                event_nonce
                and st.session_state.get("last_processed_tag_nonce")
                != event_nonce
            ):
                st.session_state["last_processed_tag_nonce"] = event_nonce
                action = player_event.get("action")

                if action == "tag_manoeuvre":
                    clicked_ts = float(player_event.get("timestamp", wave_ts))
                    st.session_state["scrub_time"] = clicked_ts
                    new_tag_id = execute_commit(
                        """
                        INSERT INTO public.manoeuvre_table (wave_id, tagged_at_sec, tagged_by, saved_at, is_deleted)
                        VALUES (%s, %s, %s, NOW(), FALSE)
                        RETURNING tag_id;
                    """,
                        (int(selected_wave_id), clicked_ts, ACTIVE_USER),
                        fetch_one=True,
                    )
                    st.session_state["selected_tag_id"] = str(new_tag_id)
                    st.toast(
                        f"✅ Tagged new manoeuvre at {format_mmss(clicked_ts)} ({clicked_ts:.1f}s) by {ACTIVE_USER}!"
                    )
                    st.rerun()

        with st.expander("⏱️ Manual Timestamp Tagging / Fine Scrubbing"):
            c_input, c_btn = st.columns([1.3, 1.7])
            with c_input:
                manual_time_input = st.number_input(
                    "Scrub Time (sec)",
                    value=float(st.session_state["scrub_time"]),
                    min_value=0.0,
                    step=0.5,
                    format="%.1f",
                )
                if manual_time_input != st.session_state["scrub_time"]:
                    st.session_state["scrub_time"] = manual_time_input

            with c_btn:
                st.markdown("<br>", unsafe_allow_html=True)
                if st.button(
                    f"➕ Tag at Manual Time {format_mmss(st.session_state['scrub_time'])} ({st.session_state['scrub_time']:.1f}s)",
                    use_container_width=True,
                ):
                    new_tag_id = execute_commit(
                        """
                        INSERT INTO public.manoeuvre_table (wave_id, tagged_at_sec, tagged_by, saved_at, is_deleted)
                        VALUES (%s, %s, %s, NOW(), FALSE)
                        RETURNING tag_id;
                    """,
                        (
                            int(selected_wave_id),
                            float(st.session_state["scrub_time"]),
                            ACTIVE_USER,
                        ),
                        fetch_one=True,
                    )
                    st.session_state["selected_tag_id"] = str(new_tag_id)
                    st.success(
                        f"Tagged new manoeuvre at {format_mmss(st.session_state['scrub_time'])} by {ACTIVE_USER}!"
                    )
                    st.rerun()

        with st.expander(
            "⚙️ Edit Wave Details (Direction, Priority, URL, Timestamp)"
        ):
            with st.form(f"update_wave_details_{selected_wave_id}"):
                fb_options = ["", "frontside", "backside"]
                current_fb = (
                    str(current_wave.get("front_back_side") or "")
                    .strip()
                    .lower()
                )
                current_fb_idx = (
                    fb_options.index(current_fb)
                    if current_fb in fb_options
                    else 0
                )

                new_fb = st.selectbox(
                    "Direction (Frontside / Backside)",
                    options=fb_options,
                    index=current_fb_idx,
                )

                prio_options = [
                    "Unassigned (NULL)",
                    "Yes (True)",
                    "No (False)",
                ]
                curr_prio_bool = parse_priority_bool(
                    current_wave.get("priority_status")
                )
                curr_prio_idx = (
                    1
                    if curr_prio_bool is True
                    else (2 if curr_prio_bool is False else 0)
                )
                new_prio_sel = st.selectbox(
                    "Priority Status",
                    options=prio_options,
                    index=curr_prio_idx,
                )

                new_url = st.text_input("YouTube URL", value=video_url)
                new_ts = st.number_input(
                    "Official Wave Timestamp (Seconds)",
                    value=wave_ts,
                    min_value=0.0,
                    step=1.0,
                )

                if st.form_submit_button("Update Wave Details", type="primary"):
                    db_prio = (
                        True
                        if new_prio_sel == "Yes (True)"
                        else (False if new_prio_sel == "No (False)" else None)
                    )
                    clean_fb = new_fb.strip() if new_fb else None

                    # 1. Update wave_table with latest values + user & timestamp
                    execute_commit(
                        """
                        UPDATE public.wave_table
                        SET front_back_side = %s,
                            priority_status = %s,
                            video_url = %s,
                            wave_timestamp_sec = %s,
                            updated_by = %s,
                            updated_at = NOW()
                        WHERE wave_id = %s;
                        """,
                        (
                            clean_fb,
                            db_prio,
                            new_url,
                            new_ts,
                            ACTIVE_USER,
                            int(selected_wave_id),
                        ),
                    )
                    # 2. Append to wave_edit_log_table for full audit trail & Reliability Mode isolation
                    execute_commit(
                        """
                        INSERT INTO public.wave_edit_log_table (
                            wave_id, front_back_side, priority_status,
                            video_url, wave_timestamp_sec, updated_by, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, NOW());
                        """,
                        (
                            int(selected_wave_id),
                            clean_fb,
                            db_prio,
                            new_url,
                            new_ts,
                            ACTIVE_USER,
                        ),
                    )
                    st.session_state["scrub_time"] = max(0.0, float(new_ts) - 1.0)
                    st.toast(f"✅ Wave details updated by {ACTIVE_USER}!")
                    st.rerun()

        # Ordered Wave Marker & Manoeuvre Sequence Table
        st.subheader("📋 Wave Marker & Ordered Manoeuvre Sequence")

        sequence_rows = []

        if not wave_specific_markers_df.empty:
            for _, mr in wave_specific_markers_df.iterrows():
                m_ts = float(mr["marker_timestamp_sec"])
                sequence_rows.append(
                    {
                        "Order": "🌊 WSL Marker",
                        "Timestamp": format_mmss(m_ts),
                        "Time (s)": round(m_ts, 1),
                        "Rel. to Wave (s)": f"{m_ts - wave_ts:+.1f}s",
                        "Event / Manoeuvre": f"WSL {mr['marker_type']}",
                        "Category": "Official Marker",
                        "Direction": fb_side,
                        "Score / Completion": f"{mr['score']} pts"
                        if pd.notna(mr["score"])
                        else "—",
                        "Location": mr["heat_label"] or "—",
                        "Specifics (Air / Barrel)": f"Bracket: {mr['bracket_name']}"
                        if pd.notna(mr.get("bracket_name"))
                        else "—",
                        "Tagged By": "WSL Official",
                    }
                )
        else:
            sequence_rows.append(
                {
                    "Order": "🌊 Wave Start",
                    "Timestamp": format_mmss(wave_ts),
                    "Time (s)": round(wave_ts, 1),
                    "Rel. to Wave (s)": "+0.0s",
                    "Event / Manoeuvre": f"Wave #{current_wave['wave_number']} Start",
                    "Category": "Official Wave",
                    "Direction": fb_side,
                    "Score / Completion": f"{current_wave['score']} pts"
                    if pd.notna(current_wave["score"])
                    else "—",
                    "Location": heat_lbl_disp,
                    "Specifics (Air / Barrel)": f"Bracket: {bracket_disp}",
                    "Tagged By": current_wave.get("updated_by") or "System",
                }
            )

        if not tags_df.empty:
            for idx, (_, tr) in enumerate(tags_df.iterrows(), start=1):
                t_sec = (
                    float(tr["tagged_at_sec"])
                    if pd.notna(tr["tagged_at_sec"])
                    else wave_ts
                )
                spec_parts = []
                if (
                    pd.notna(tr.get("aerial_grab"))
                    and str(tr["aerial_grab"]).strip()
                ):
                    spec_parts.append(f"Grab: {tr['aerial_grab']}")
                if (
                    pd.notna(tr.get("aerial_landing"))
                    and str(tr["aerial_landing"]).strip()
                ):
                    spec_parts.append(f"Land: {tr['aerial_landing']}")
                if (
                    pd.notna(tr.get("barrel_exit"))
                    and str(tr["barrel_exit"]).strip()
                ):
                    spec_parts.append(f"Exit: {tr['barrel_exit']}")

                is_sel = str(tr["tag_id"]) == st.session_state.get("selected_tag_id")
                is_eow = is_end_of_wave_name(tr.get("manoeuvre_name"))
                prefix_icon = "🟡 " if is_sel else ""
                order_lbl = (
                    f"{prefix_icon}❌ End Of Wave #{idx}"
                    if is_eow
                    else f"{prefix_icon}Manoeuvre #{idx}"
                )

                sequence_rows.append(
                    {
                        "Order": order_lbl,
                        "Timestamp": format_mmss(t_sec),
                        "Time (s)": round(t_sec, 1),
                        "Rel. to Wave (s)": f"{t_sec - wave_ts:+.1f}s",
                        "Event / Manoeuvre": (
                            f"❌ {tr['manoeuvre_name']}"
                            if is_eow
                            else (
                                tr["manoeuvre_name"]
                                if pd.notna(tr["manoeuvre_name"])
                                else "⚠️ Unassigned"
                            )
                        ),
                        "Category": tr["manoeuvre_category"]
                        if pd.notna(tr["manoeuvre_category"])
                        else "—",
                        "Direction": fb_side,
                        "Score / Completion": tr["completion"]
                        if pd.notna(tr["completion"])
                        else ("—" if is_eow else "Pending"),
                        "Location": tr["location"]
                        if pd.notna(tr["location"])
                        else "—",
                        "Specifics (Air / Barrel)": " | ".join(spec_parts)
                        if spec_parts
                        else "—",
                        "Tagged By": tr["tagged_by"]
                        if pd.notna(tr.get("tagged_by"))
                        else "—",
                    }
                )

        seq_df = (
            pd.DataFrame(sequence_rows)
            .sort_values(by="Time (s)", ascending=True)
            .reset_index(drop=True)
        )
        st.dataframe(seq_df, use_container_width=True, hide_index=True)

    # ---------------------------------------------------------
    # RIGHT COLUMN: TAG LIST & ATTRIBUTE EDITOR
    # ---------------------------------------------------------
    with col_editor:
        st.subheader("🏷️ Tagged Manoeuvres on This Wave")

        if tags_df.empty:
            if reliability_mode:
                st.info(
                    f"No manoeuvres tagged by **{ACTIVE_USER}** on this wave yet. Click '➕ Tag Manoeuvre Here' under the video player!"
                )
            else:
                st.info(
                    "No manoeuvres tagged yet. Click '➕ Tag Manoeuvre Here' directly under the video player!"
                )
        else:
            tags_df["display_label"] = [
                (
                    f"❌ Tag #{i + 1} | {format_mmss(row['tagged_at_sec'])} ({float(row['tagged_at_sec'] if pd.notna(row['tagged_at_sec']) else 0.0) - float(wave_ts if pd.notna(wave_ts) else 0.0):+.1f}s) | "
                    f"{row['manoeuvre_name']} — {row.get('tagged_by') or 'Unknown'}"
                    if is_end_of_wave_name(row.get("manoeuvre_name"))
                    else f"Tag #{i + 1} | {format_mmss(row['tagged_at_sec'])} ({float(row['tagged_at_sec'] if pd.notna(row['tagged_at_sec']) else 0.0) - float(wave_ts if pd.notna(wave_ts) else 0.0):+.1f}s) | "
                    f"{row['manoeuvre_name'] or '⚠️ Unassigned'} [{row['completion'] or 'Pending'}] — {row.get('tagged_by') or 'Unknown'}"
                )
                for i, (_, row) in enumerate(tags_df.iterrows())
            ]

            tag_options = list(tags_df["tag_id"].astype(str))
            tag_labels = dict(zip(tag_options, tags_df["display_label"]))

            default_idx = 0
            if (
                "selected_tag_id" in st.session_state
                and st.session_state["selected_tag_id"] in tag_options
            ):
                default_idx = tag_options.index(
                    st.session_state["selected_tag_id"]
                )

            active_tag_id = st.selectbox(
                "Select a Tagged Moment to Edit:",
                options=tag_options,
                format_func=lambda x: tag_labels[x],
                index=default_idx,
            )
            if active_tag_id != st.session_state.get("selected_tag_id"):
                st.session_state["selected_tag_id"] = active_tag_id
                st.rerun()

            active_row = tags_df[
                tags_df["tag_id"].astype(str) == active_tag_id
            ].iloc[0]

            if st.button(
                f"▶️ Jump Player to Tag Time ({format_mmss(active_row['tagged_at_sec'])})"
            ):
                st.session_state["scrub_time"] = float(
                    active_row["tagged_at_sec"]
                )
                st.rerun()

            saved_at_str = (
                active_row["saved_at"].strftime("%Y-%m-%d %H:%M:%S")
                if pd.notna(active_row.get("saved_at"))
                else "N/A"
            )
            st.caption(
                f"🟡 **Highlighted in Yellow Circle on Timeline** &nbsp;|&nbsp; **Tag UUID:** `{active_tag_id}` &nbsp;|&nbsp; **Last Saved By:** `{active_row.get('tagged_by') or 'Unknown'}` at `{saved_at_str}`"
            )

            m_types_df = run_query(
                "SELECT manoeuvre_type_id, name, category FROM public.manoeuvre_type_table ORDER BY category, name;"
            )
            m_types_df["label"] = (
                m_types_df["name"] + " (" + m_types_df["category"] + ")"
            )
            type_options = ["➕ Add New Manoeuvre Type..."] + list(
                m_types_df["label"]
            )

            current_type_idx = 0
            if pd.notna(active_row["manoeuvre_type_id"]):
                matched = m_types_df[
                    m_types_df["manoeuvre_type_id"]
                    == active_row["manoeuvre_type_id"]
                ]
                if not matched.empty:
                    lbl = matched.iloc[0]["label"]
                    if lbl in type_options:
                        current_type_idx = type_options.index(lbl)
            elif len(type_options) > 1:
                current_type_idx = 1

            st.markdown("#### Manoeuvre Classification & Details")
            selected_type_label = st.selectbox(
                "Manoeuvre Type", options=type_options, index=current_type_idx
            )

            (
                new_type_name,
                new_type_category,
                selected_category,
                selected_m_type_id,
            ) = (
                None,
                None,
                None,
                None,
            )

            if selected_type_label == "➕ Add New Manoeuvre Type...":
                st.info("Define the new manoeuvre type below:")
                nt_col1, nt_col2 = st.columns(2)
                with nt_col1:
                    new_type_name = st.text_input("New Manoeuvre Name")
                with nt_col2:
                    new_type_category = st.selectbox(
                        "Category",
                        ["air", "turn", "tube", "floater", "other"],
                    )
                selected_category = new_type_category
            else:
                matched_row = m_types_df[
                    m_types_df["label"] == selected_type_label
                ].iloc[0]
                selected_m_type_id = int(matched_row["manoeuvre_type_id"])
                selected_category = matched_row["category"].lower()

            with st.form("manoeuvre_annotation_form"):
                raw_tag_sec = float(active_row["tagged_at_sec"])
                min_allowed = min(float(clip_start), raw_tag_sec)
                max_allowed = max(float(clip_end), raw_tag_sec + 10.0)

                edited_time_sec = st.number_input(
                    "Tagged Video Timestamp (sec)",
                    min_value=min_allowed,
                    max_value=max_allowed,
                    value=raw_tag_sec,
                    step=0.1,
                )
                st.caption(
                    f"Equivalent Time: **{format_mmss(edited_time_sec)}**"
                )

                c1, c2 = st.columns(2)
                comp_opts = ["", "complete", "incomplete"]
                loc_opts = ["", "pocket", "lip", "shoulder", "close-out"]

                with c1:
                    completion = st.selectbox(
                        "Completion",
                        options=comp_opts,
                        index=comp_opts.index(active_row["completion"])
                        if active_row["completion"] in comp_opts
                        else 0,
                    )
                with c2:
                    location = st.selectbox(
                        "Wave Location",
                        options=loc_opts,
                        index=loc_opts.index(active_row["location"])
                        if active_row["location"] in loc_opts
                        else 0,
                    )

                grab_opts = [
                    "",
                    "no grab",
                    "frontside/indy",
                    "slob",
                    "lien",
                    "mute",
                    "stale",
                    "double-grab",
                ]
                land_opts = ["", "lip", "whitewash", "mid-face", "flats"]
                barrel_opts = ["", "clean", "chandelier", "through the lip"]

                aerial_grab, aerial_landing, barrel_exit = None, None, None

                if selected_category == "air":
                    st.markdown("##### ✈️ Aerial Specifics")
                    ac1, ac2 = st.columns(2)
                    with ac1:
                        aerial_grab = st.selectbox(
                            "Aerial Grab",
                            options=grab_opts,
                            index=grab_opts.index(active_row["aerial_grab"])
                            if active_row["aerial_grab"] in grab_opts
                            else 0,
                        )
                    with ac2:
                        aerial_landing = st.selectbox(
                            "Aerial Landing",
                            options=land_opts,
                            index=land_opts.index(active_row["aerial_landing"])
                            if active_row["aerial_landing"] in land_opts
                            else 0,
                        )
                elif selected_category in ["tube", "barrel"]:
                    st.markdown("##### 🌊 Barrel Specifics")
                    barrel_exit = st.selectbox(
                        "Barrel Exit",
                        options=barrel_opts,
                        index=barrel_opts.index(active_row["barrel_exit"])
                        if active_row["barrel_exit"] in barrel_opts
                        else 0,
                    )

                btn_save, btn_delete = st.columns([2, 1])
                with btn_save:
                    save_clicked = st.form_submit_button(
                        "💾 Save Manoeuvre Version",
                        type="primary",
                        use_container_width=True,
                    )
                with btn_delete:
                    delete_clicked = st.form_submit_button(
                        "🗑️ Delete Tag", use_container_width=True
                    )

                if save_clicked:
                    if selected_type_label == "➕ Add New Manoeuvre Type...":
                        if not new_type_name or not new_type_name.strip():
                            st.error(
                                "Please enter a name for the new manoeuvre type."
                            )
                            st.stop()
                        selected_m_type_id = execute_commit(
                            "INSERT INTO public.manoeuvre_type_table (name, category) VALUES (%s, %s) RETURNING manoeuvre_type_id;",
                            (new_type_name.strip(), new_type_category),
                            fetch_one=True,
                        )

                    execute_commit(
                        """
                        INSERT INTO public.manoeuvre_table (
                            wave_id, tag_id, tagged_at_sec, manoeuvre_type_id, 
                            completion, location, aerial_grab, aerial_landing, barrel_exit, 
                            tagged_by, saved_at, is_deleted
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), FALSE);
                    """,
                        (
                            int(selected_wave_id),
                            active_tag_id,
                            float(edited_time_sec),
                            selected_m_type_id,
                            completion or None,
                            location or None,
                            aerial_grab or None,
                            aerial_landing or None,
                            barrel_exit or None,
                            ACTIVE_USER,
                        ),
                    )
                    st.success(
                        f"Saved new timestamped row to manoeuvre_table as {ACTIVE_USER}!"
                    )
                    st.rerun()

                if delete_clicked:
                    execute_commit(
                        """
                        INSERT INTO public.manoeuvre_table (
                            wave_id, tag_id, tagged_at_sec, manoeuvre_type_id, 
                            completion, location, aerial_grab, aerial_landing, barrel_exit, 
                            tagged_by, saved_at, is_deleted
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), TRUE);
                    """,
                        (
                            int(selected_wave_id),
                            active_tag_id,
                            float(active_row["tagged_at_sec"]),
                            int(active_row["manoeuvre_type_id"])
                            if pd.notna(active_row["manoeuvre_type_id"])
                            else None,
                            active_row["completion"],
                            active_row["location"],
                            active_row["aerial_grab"],
                            active_row["aerial_landing"],
                            active_row["barrel_exit"],
                            ACTIVE_USER,
                        ),
                    )
                    st.warning("Tag removed from active wave timeline.")
                    st.rerun()

# -------------------------------------------------------------
# MODE 2: NOTATION COVERAGE & WAVE TRACKER
# -------------------------------------------------------------
elif view_mode == "📈 Notation Coverage & Wave Tracker":
    st.subheader("📈 Competition, Round, Heat & Wave Notation Tracker")
    if reliability_mode:
        st.caption(
            f"🔒 **Reliability Mode Active:** Showing wave notation coverage and edits made specifically by **{ACTIVE_USER}**."
        )
    else:
        st.caption(
            "Filter across competitions, rounds, heats, surfers, and wave attributes to track notation progress, or click any row in the table to jump straight into the **Notational Tagger**."
        )

    man_cte, man_params = get_active_manoeuvres_cte(reliability_mode)
    tracker_df = run_query(
        f"""
        WITH {eff_wave_cte},
        {man_cte},
        judge_pivoted AS (
            SELECT
                wave_id,
                MAX(CASE WHEN judge_order = 1 THEN COALESCE(judge_country, '') || ': ' || ROUND(judge_score::numeric, 2)::text END) AS j1_disp,
                MAX(CASE WHEN judge_order = 2 THEN COALESCE(judge_country, '') || ': ' || ROUND(judge_score::numeric, 2)::text END) AS j2_disp,
                MAX(CASE WHEN judge_order = 3 THEN COALESCE(judge_country, '') || ': ' || ROUND(judge_score::numeric, 2)::text END) AS j3_disp,
                MAX(CASE WHEN judge_order = 4 THEN COALESCE(judge_country, '') || ': ' || ROUND(judge_score::numeric, 2)::text END) AS j4_disp,
                MAX(CASE WHEN judge_order = 5 THEN COALESCE(judge_country, '') || ': ' || ROUND(judge_score::numeric, 2)::text END) AS j5_disp
            FROM public.wave_judge_score_table
            WHERE wave_id IS NOT NULL
            GROUP BY wave_id
        ),
        round_names_lookup AS (
            SELECT
                r_sub.round_id,
                COALESCE(
                    (
                        SELECT NULLIF(TRIM(wjs.round_name), '')
                        FROM public.wave_judge_score_table wjs
                        WHERE wjs.round_id = r_sub.round_id
                          AND NULLIF(TRIM(wjs.round_name), '') IS NOT NULL
                        LIMIT 1
                    ),
                    (
                        SELECT NULLIF(TRIM(ham.bracket_name), '')
                        FROM public.heat_table h_sub
                        JOIN public.heat_analyzer_marker_table ham ON ham.heat_id = h_sub.heat_id
                        WHERE h_sub.round_id = r_sub.round_id
                          AND NULLIF(TRIM(ham.bracket_name), '') IS NOT NULL
                        LIMIT 1
                    ),
                    r_sub.round_name
                ) AS resolved_round_name
            FROM public.round_table r_sub
        )
        SELECT
            c.competition_id,
            c.competition_name,
            c.event_year,
            c.tour,
            r.round_id,
            rnl.resolved_round_name AS round_name,
            r.round_order,
            h.heat_id,
            h.heat_number,
            hs.heat_surfer_id,
            s.surfer_id,
            s.first_name || ' ' || s.last_name AS surfer_name,
            hs.jersey_colour,
            hs.total_heat_score,
            w.wave_id,
            w.wave_number,
            w.score AS wave_score,
            jp.j1_disp,
            jp.j2_disp,
            jp.j3_disp,
            jp.j4_disp,
            jp.j5_disp,
            w.is_counted,
            w.is_zeroed_by_interference,
            w.front_back_side,
            w.priority_status,
            w.updated_by AS wave_updated_by,
            w.updated_at AS wave_updated_at,
            COUNT(v.tag_id) AS total_manoeuvres,
            COUNT(v.tag_id) FILTER (WHERE LOWER(v.manoeuvre_category) = 'air') AS air_count,
            COUNT(v.tag_id) FILTER (WHERE LOWER(v.manoeuvre_category) IN ('tube', 'barrel')) AS barrel_count,
            COUNT(v.tag_id) FILTER (WHERE LOWER(v.manoeuvre_category) = 'turn') AS turn_count,
            COUNT(v.tag_id) FILTER (WHERE v.completion = 'complete') AS completed_manoeuvres,
            COUNT(v.tag_id) FILTER (WHERE v.completion = 'incomplete') AS incomplete_manoeuvres,
            STRING_AGG(COALESCE(v.manoeuvre_name, 'Unassigned'), ' → ' ORDER BY v.tagged_at_sec) AS manoeuvre_sequence
        FROM effective_wave_table w
        JOIN public.heat_surfer_table hs ON w.heat_surfer_id = hs.heat_surfer_id
        JOIN public.surfer_table s ON hs.surfer_id = s.surfer_id
        JOIN public.heat_table h ON hs.heat_id = h.heat_id
        JOIN public.round_table r ON h.round_id = r.round_id
        JOIN round_names_lookup rnl ON rnl.round_id = r.round_id
        JOIN public.competition_table c ON r.competition_id = c.competition_id
        LEFT JOIN active_manoeuvres v ON v.wave_id = w.wave_id
        LEFT JOIN judge_pivoted jp ON jp.wave_id = w.wave_id
        WHERE 1=1 {wave_filter_sql}
        GROUP BY
            c.competition_id, c.competition_name, c.event_year, c.tour,
            r.round_id, rnl.resolved_round_name, r.round_order,
            h.heat_id, h.heat_number, hs.heat_surfer_id,
            s.surfer_id, s.first_name, s.last_name, hs.jersey_colour,
            hs.total_heat_score,
            w.wave_id, w.wave_number, w.score,
            jp.j1_disp, jp.j2_disp, jp.j3_disp, jp.j4_disp, jp.j5_disp,
            w.is_counted, w.is_zeroed_by_interference, w.front_back_side,
            w.priority_status, w.updated_by, w.updated_at
        ORDER BY
            c.event_year DESC NULLS LAST, c.competition_id DESC,
            r.round_order ASC NULLS LAST, h.heat_number ASC, surfer_name ASC, w.wave_number ASC;
        """,
        eff_wave_params + man_params,
    )

    if tracker_df.empty:
        st.warning("No waves found matching the current sidebar filter criteria.")
        st.stop()

    # Format Judge columns with flag emojis in the Tracker table
    for j_idx in range(1, 6):
        col_name = f"j{j_idx}_disp"
        if col_name in tracker_df.columns:
            def _fmt_j(val):
                if pd.isna(val) or not str(val).strip():
                    return "—"
                parts = str(val).split(":", 1)
                if len(parts) == 2:
                    c_code = parts[0].strip()
                    sc_val = parts[1].strip()
                    return f"{country_to_flag_emoji(c_code)} {c_code} {sc_val}"
                return str(val)
            tracker_df[col_name] = tracker_df[col_name].apply(_fmt_j)

    tracker_df["is_notated"] = tracker_df["total_manoeuvres"] > 0
    tracker_df["notated_status"] = tracker_df["is_notated"].map(
        {True: "✅ Notated (≥1 Manoeuvre)", False: "⏳ Unnotated (0 Manoeuvres)"}
    )
    tracker_df["interference_display"] = (
        tracker_df["is_zeroed_by_interference"]
        .fillna(False)
        .astype(bool)
        .map({True: "Yes 🚨", False: "No"})
    )
    tracker_df["heat_display"] = "Heat " + tracker_df["heat_number"].astype(str)
    tracker_df["direction_display"] = (
        tracker_df["front_back_side"]
        .fillna("Unassigned")
        .replace("", "Unassigned")
    )

    # Filter Bar
    with st.expander(
        "🔍 Filter Competitions, Rounds, Heats, Surfers & Notation Status",
        expanded=True,
    ):
        f1, f2, f3 = st.columns(3)
        with f1:
            comp_opts = sorted(
                tracker_df["competition_name"].dropna().unique()
            )
            sel_comps = st.multiselect("Competitions", comp_opts, default=[])
        with f2:
            df_r = (
                tracker_df[tracker_df["competition_name"].isin(sel_comps)]
                if sel_comps
                else tracker_df
            )
            round_opts = list(df_r["round_name"].dropna().unique())
            sel_rounds = st.multiselect("Rounds", round_opts, default=[])
        with f3:
            df_h = (
                df_r[df_r["round_name"].isin(sel_rounds)]
                if sel_rounds
                else df_r
            )
            heat_opts = list(df_h["heat_display"].dropna().unique())
            sel_heats = st.multiselect("Heats", heat_opts, default=[])

        f4, f5, f6 = st.columns(3)
        with f4:
            df_s = (
                df_h[df_h["heat_display"].isin(sel_heats)]
                if sel_heats
                else df_h
            )
            surfer_opts = sorted(df_s["surfer_name"].dropna().unique())
            sel_surfers = st.multiselect("Surfers", surfer_opts, default=[])
        with f5:
            status_opts = [
                "✅ Notated (≥1 Manoeuvre)",
                "⏳ Unnotated (0 Manoeuvres)",
            ]
            sel_status = st.multiselect(
                "Notation Status", status_opts, default=[]
            )
        with f6:
            dir_opts = sorted(tracker_df["direction_display"].unique())
            sel_dirs = st.multiselect("Wave Direction", dir_opts, default=[])

    filtered_df = tracker_df.copy()
    if sel_comps:
        filtered_df = filtered_df[
            filtered_df["competition_name"].isin(sel_comps)
        ]
    if sel_rounds:
        filtered_df = filtered_df[filtered_df["round_name"].isin(sel_rounds)]
    if sel_heats:
        filtered_df = filtered_df[filtered_df["heat_display"].isin(sel_heats)]
    if sel_surfers:
        filtered_df = filtered_df[filtered_df["surfer_name"].isin(sel_surfers)]
    if sel_status:
        filtered_df = filtered_df[
            filtered_df["notated_status"].isin(sel_status)
        ]
    if sel_dirs:
        filtered_df = filtered_df[
            filtered_df["direction_display"].isin(sel_dirs)
        ]

    filtered_df = filtered_df.reset_index(drop=True)

    # Top KPI Summary Metrics
    total_waves_cnt = len(filtered_df)
    notated_waves_cnt = int(filtered_df["is_notated"].sum())
    pct_notated = (
        (notated_waves_cnt / total_waves_cnt * 100.0)
        if total_waves_cnt > 0
        else 0.0
    )
    total_man_cnt = int(filtered_df["total_manoeuvres"].sum())
    avg_man_per_notated = (
        filtered_df.loc[filtered_df["is_notated"], "total_manoeuvres"].mean()
        if notated_waves_cnt > 0
        else 0.0
    )
    total_airs = int(filtered_df["air_count"].sum())
    total_barrels = int(filtered_df["barrel_count"].sum())

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("Total Waves (Filtered)", f"{total_waves_cnt:,}")
    k2.metric("Notated Waves", f"{notated_waves_cnt:,} ({pct_notated:.1f}%)")
    k3.metric("Unnotated Waves", f"{total_waves_cnt - notated_waves_cnt:,}")
    k4.metric("Total Manoeuvres", f"{total_man_cnt:,}")
    k5.metric("Avg Manoeuvres / Notated Wave", f"{avg_man_per_notated:.2f}")
    k6.metric("✈️ Airs / 🌊 Barrels", f"{total_airs} / {total_barrels}")

    st.divider()

    sub_tab_waves, sub_tab_comp_summary = st.tabs(
        [
            "🌊 Wave-Level Manoeuvre Counts (Click Row to Jump)",
            "🏆 Competition & Round Coverage Summary",
        ]
    )

    with sub_tab_waves:
        if filtered_df.empty:
            st.info("No waves match the current multi-select filters.")
        else:
            unnotated_subset = filtered_df[~filtered_df["is_notated"]]

            selection_state = st.session_state.get("wave_tracker_table", {})
            selected_rows = (
                selection_state.get("selection", {}).get("rows", [])
                if isinstance(selection_state, dict)
                else []
            )

            jb1, jb2 = st.columns([1.4, 1.0])
            with jb1:
                if selected_rows:
                    sel_idx = selected_rows[0]
                    if 0 <= sel_idx < len(filtered_df):
                        target_row = filtered_df.iloc[sel_idx]
                        btn_label = (
                            f"🎯 Open Selected Wave #{target_row['wave_number']} "
                            f"(ID: {target_row['wave_id']} — {target_row['surfer_name']}, "
                            f"{target_row['round_name']} H{target_row['heat_number']}) in Notational Tagger"
                        )
                        if st.button(
                            btn_label,
                            type="primary",
                            use_container_width=True,
                        ):
                            trigger_wave_jump(target_row)
                else:
                    st.info(
                        "👆 **Tip:** Click the checkbox on the left of any row below to load a one-click jump button for that wave."
                    )

            with jb2:
                if not unnotated_subset.empty:
                    next_unnotated = unnotated_subset.iloc[0]
                    if st.button(
                        f"⏭️ Jump to Next Unnotated Wave (ID #{next_unnotated['wave_id']} — {next_unnotated['surfer_name']})",
                        use_container_width=True,
                    ):
                        trigger_wave_jump(next_unnotated)
                else:
                    st.success("🎉 All waves in this filter view are notated!")

            display_cols = [
                "competition_name",
                "round_name",
                "heat_number",
                "surfer_name",
                "wave_id",
                "wave_number",
                "wave_score",
                "total_heat_score",
                "j1_disp",
                "j2_disp",
                "j3_disp",
                "j4_disp",
                "j5_disp",
                "is_counted",
                "interference_display",
                "direction_display",
                "notated_status",
                "total_manoeuvres",
                "turn_count",
                "air_count",
                "barrel_count",
                "completed_manoeuvres",
                "incomplete_manoeuvres",
                "manoeuvre_sequence",
                "wave_updated_by",
                "wave_updated_at",
            ]
            wave_table_disp = filtered_df[display_cols].rename(
                columns={
                    "competition_name": "Competition",
                    "round_name": "Round",
                    "heat_number": "Heat #",
                    "surfer_name": "Surfer",
                    "wave_id": "Wave ID",
                    "wave_number": "Wave #",
                    "wave_score": "Score",
                    "total_heat_score": "Heat Score",
                    "j1_disp": "Judge 1",
                    "j2_disp": "Judge 2",
                    "j3_disp": "Judge 3",
                    "j4_disp": "Judge 4",
                    "j5_disp": "Judge 5",
                    "is_counted": "Counted",
                    "interference_display": "Interference",
                    "direction_display": "Direction",
                    "notated_status": "Status",
                    "total_manoeuvres": "Total Manoeuvres",
                    "turn_count": "Turns",
                    "air_count": "✈️ Airs",
                    "barrel_count": "🌊 Barrels",
                    "completed_manoeuvres": "Complete",
                    "incomplete_manoeuvres": "Incomplete",
                    "manoeuvre_sequence": "Manoeuvre Sequence",
                    "wave_updated_by": "Wave Updated By",
                    "wave_updated_at": "Wave Updated At",
                }
            )

            st.dataframe(
                wave_table_disp,
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
                key="wave_tracker_table",
            )

            csv_bytes = wave_table_disp.to_csv(index=False).encode("utf-8")
            st.download_button(
                "📥 Download Filtered Wave Manoeuvre Counts (CSV)",
                data=csv_bytes,
                file_name="wave_manoeuvre_counts.csv",
                mime="text/csv",
            )

    with sub_tab_comp_summary:
        if not filtered_df.empty:
            rollup_df = (
                filtered_df.groupby(
                    ["competition_name", "round_name"], as_index=False
                )
                .agg(
                    total_heats=("heat_id", "nunique"),
                    total_surfers=("surfer_id", "nunique"),
                    total_waves=("wave_id", "count"),
                    notated_waves=("is_notated", "sum"),
                    total_manoeuvres=("total_manoeuvres", "sum"),
                    total_airs=("air_count", "sum"),
                    total_barrels=("barrel_count", "sum"),
                )
            )
            rollup_df["unnotated_waves"] = (
                rollup_df["total_waves"] - rollup_df["notated_waves"]
            )
            rollup_df["coverage_pct"] = (
                (rollup_df["notated_waves"] / rollup_df["total_waves"] * 100.0)
                .round(1)
                .astype(str)
                + "%"
            )
            rollup_df = rollup_df.rename(
                columns={
                    "competition_name": "Competition",
                    "round_name": "Round",
                    "total_heats": "Heats",
                    "total_surfers": "Surfers",
                    "total_waves": "Total Waves",
                    "notated_waves": "Notated Waves",
                    "unnotated_waves": "Unnotated Waves",
                    "coverage_pct": "Coverage %",
                    "total_manoeuvres": "Total Manoeuvres",
                    "total_airs": "✈️ Airs",
                    "total_barrels": "🌊 Barrels",
                }
            )
            st.dataframe(rollup_df, use_container_width=True, hide_index=True)

# -------------------------------------------------------------
# MODE 3: AUDIT LOG & ANALYTICS VIEW
# -------------------------------------------------------------
elif view_mode == "📊 Audit Log & Export":
    st.subheader("Active Manoeuvres, Wave Metadata Edits & Full Save History")
    tab1, tab2, tab3 = st.tabs(
        [
            "✅ Active Manoeuvres",
            "📜 Manoeuvre Save History",
            "🌊 Wave Metadata Audit Log",
        ]
    )

    man_cte, man_params = get_active_manoeuvres_cte(reliability_mode)
    round_lookup_cte = """
        round_names_lookup AS (
            SELECT
                r_sub.round_id,
                COALESCE(
                    (
                        SELECT NULLIF(TRIM(wjs.round_name), '')
                        FROM public.wave_judge_score_table wjs
                        WHERE wjs.round_id = r_sub.round_id
                          AND NULLIF(TRIM(wjs.round_name), '') IS NOT NULL
                        LIMIT 1
                    ),
                    (
                        SELECT NULLIF(TRIM(ham.bracket_name), '')
                        FROM public.heat_table h_sub
                        JOIN public.heat_analyzer_marker_table ham ON ham.heat_id = h_sub.heat_id
                        WHERE h_sub.round_id = r_sub.round_id
                          AND NULLIF(TRIM(ham.bracket_name), '') IS NOT NULL
                        LIMIT 1
                    ),
                    r_sub.round_name
                ) AS resolved_round_name
            FROM public.round_table r_sub
        )
    """

    with tab1:
        active_all_df = run_query(
            f"""
            WITH {eff_wave_cte},
            {man_cte},
            {round_lookup_cte}
            SELECT c.competition_name,
                   rnl.resolved_round_name AS round_name,
                   h.heat_number,
                   s.first_name || ' ' || s.last_name AS surfer,
                   w.wave_id, w.wave_number, w.score AS wave_score,
                   hs.total_heat_score,
                   w.front_back_side, w.is_counted, w.is_zeroed_by_interference, w.priority_status,
                   w.updated_by AS wave_updated_by, w.updated_at AS wave_updated_at,
                   v.tag_id, v.tagged_at_sec, v.manoeuvre_name, v.manoeuvre_category,
                   v.completion, v.location, v.aerial_grab, v.aerial_landing,
                   v.barrel_exit, v.tagged_by, v.saved_at
            FROM active_manoeuvres v
            JOIN effective_wave_table w ON v.wave_id = w.wave_id
            JOIN public.heat_surfer_table hs ON w.heat_surfer_id = hs.heat_surfer_id
            JOIN public.surfer_table s ON hs.surfer_id = s.surfer_id
            JOIN public.heat_table h ON hs.heat_id = h.heat_id
            JOIN public.round_table r ON h.round_id = r.round_id
            JOIN round_names_lookup rnl ON rnl.round_id = r.round_id
            JOIN public.competition_table c ON r.competition_id = c.competition_id
            ORDER BY v.saved_at DESC;
        """,
            eff_wave_params + man_params,
        )
        st.dataframe(active_all_df, use_container_width=True)

    with tab2:
        history_df = run_query(
            """
            SELECT m.manoeuvre_id, m.wave_id, m.tag_id, m.tagged_at_sec,
                   mt.name AS manoeuvre_name, mt.category,
                   m.completion, m.location, m.aerial_grab, m.aerial_landing, m.barrel_exit,
                   m.tagged_by, m.is_deleted, m.saved_at
            FROM public.manoeuvre_table m
            LEFT JOIN public.manoeuvre_type_table mt ON m.manoeuvre_type_id = mt.manoeuvre_type_id
            ORDER BY m.saved_at DESC;
        """
        )
        st.dataframe(history_df, use_container_width=True)

    with tab3:
        wave_audit_df = run_query(
            f"""
            WITH {round_lookup_cte}
            SELECT wel.wave_edit_id, wel.wave_id,
                   c.competition_name,
                   rnl.resolved_round_name AS round_name,
                   h.heat_number,
                   s.first_name || ' ' || s.last_name AS surfer,
                   w.wave_number, w.score AS wave_score,
                   wel.front_back_side, wel.priority_status,
                   wel.video_url, wel.wave_timestamp_sec,
                   wel.updated_by, wel.updated_at
            FROM public.wave_edit_log_table wel
            JOIN public.wave_table w ON wel.wave_id = w.wave_id
            JOIN public.heat_surfer_table hs ON w.heat_surfer_id = hs.heat_surfer_id
            JOIN public.surfer_table s ON hs.surfer_id = s.surfer_id
            JOIN public.heat_table h ON hs.heat_id = h.heat_id
            JOIN public.round_table r ON h.round_id = r.round_id
            JOIN round_names_lookup rnl ON rnl.round_id = r.round_id
            JOIN public.competition_table c ON r.competition_id = c.competition_id
            ORDER BY wel.updated_at DESC, wel.wave_edit_id DESC;
        """
        )
        st.dataframe(wave_audit_df, use_container_width=True)