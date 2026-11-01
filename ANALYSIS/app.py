import streamlit as st
import psycopg2
import pandas as pd
import plotly.graph_objects as go
import urllib.parse
import re

# Page Configuration
st.set_page_config(page_title="Surfing Notational Analysis", layout="wide")


# -------------------------------------------------------------
# DATABASE CONNECTION & HELPERS (TRANSACTION-SAFE)
# -------------------------------------------------------------
@st.cache_resource
def init_connection():
    try:
        conn = psycopg2.connect(st.secrets["postgres"]["connection_string"])
        conn.autocommit = True  # Prevents InFailedSqlTransaction & table locks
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
        conn.rollback()  # Resets connection state instantly if a query fails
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
# TIME FORMATTING HELPERS
# -------------------------------------------------------------
def format_mmss(total_seconds):
    """Converts total seconds into MM:SS format (e.g. 20383 -> 339:43 or 03:23)."""
    if pd.isna(total_seconds):
        return "00:00"
    m = int(total_seconds // 60)
    s = int(total_seconds % 60)
    h = int(m // 60)
    if h > 0:
        m = m % 60
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


# -------------------------------------------------------------
# YOUTUBE EMBED HELPER (Paused by Default, 1s Before / 30s After)
# -------------------------------------------------------------
def extract_youtube_id(url):
    if not url:
        return None
    match = re.search(r"(?:v=|\/)([0-9A-Za-z_-]{11}).*", url)
    return match.group(1) if match else None


def render_youtube_window(url, current_target_sec):
    yt_id = extract_youtube_id(url)
    if not yt_id:
        st.warning("No valid YouTube URL found for this wave.")
        return

    # 1s before the selected scrubber/wave time, 30s after
    start_sec = max(0, int(current_target_sec - 1))
    end_sec = int(current_target_sec + 30)

    # autoplay=0 keeps it paused by default
    embed_url = f"https://www.youtube.com/embed/{yt_id}?start={start_sec}&end={end_sec}&autoplay=0&rel=0"
    st.components.v1.iframe(embed_url, height=420, scrolling=False)


# -------------------------------------------------------------
# SIDEBAR: CASCADING FILTERS & ID INSPECTION
# -------------------------------------------------------------
st.sidebar.title("🏄‍♂️ Wave Selector")

advanced_id_mode = st.sidebar.checkbox("🔍 Advanced: Filter by Exact IDs", value=False)

if advanced_id_mode:
    st.sidebar.subheader("Direct ID Lookup")
    sel_comp_id = st.sidebar.number_input("Competition ID", min_value=1, step=1, value=1)
    sel_round_id = st.sidebar.number_input("Round ID", min_value=1, step=1, value=1)
    sel_heat_id = st.sidebar.number_input("Heat ID", min_value=1, step=1, value=1)
    sel_heat_surfer_id = st.sidebar.number_input("Heat Surfer ID", min_value=1, step=1, value=1)
    selected_wave_id = st.sidebar.number_input("Wave ID", min_value=1, step=1, value=1)

    wave_check = run_query("""
        SELECT w.wave_id, w.wave_number, w.score, w.priority_status, w.front_back_side, w.video_url, w.wave_timestamp_sec
        FROM wave_table w
        WHERE w.wave_id = %s;
    """, (int(selected_wave_id),))

    if wave_check.empty:
        st.warning(f"Wave ID {selected_wave_id} not found in database.")
        current_wave = None
    else:
        current_wave = wave_check.iloc[0]

else:
    comp_df = run_query(
        "SELECT competition_id, competition_name FROM competition_table ORDER BY competition_start_date DESC, competition_id DESC;")

    if comp_df.empty:
        st.sidebar.warning("No competitions in DB yet.")
        selected_wave_id = None
    else:
        comp_df["label"] = comp_df["competition_name"] + " (ID: " + comp_df["competition_id"].astype(str) + ")"
        comp_map = dict(zip(comp_df["label"], comp_df["competition_id"]))
        sel_comp_label = st.sidebar.selectbox("1. Competition", list(comp_map.keys()))
        sel_comp_id = comp_map[sel_comp_label]

        round_df = run_query(
            "SELECT round_id, round_name, round_division FROM round_table WHERE competition_id = %s ORDER BY round_order, round_id;",
            (sel_comp_id,)
        )
        if round_df.empty:
            st.sidebar.info("No rounds found for this competition.")
            selected_wave_id = None
        else:
            round_df["label"] = (
                    round_df["round_name"]
                    + round_df["round_division"].fillna("").apply(lambda x: f" ({x})" if x else "")
                    + " [Round ID: " + round_df["round_id"].astype(str) + "]"
            )
            round_map = dict(zip(round_df["label"], round_df["round_id"]))
            sel_round_label = st.sidebar.selectbox("2. Round", list(round_map.keys()))
            sel_round_id = round_map[sel_round_label]

            heat_df = run_query(
                "SELECT heat_id, heat_number FROM heat_table WHERE round_id = %s ORDER BY heat_number;",
                (sel_round_id,)
            )
            if heat_df.empty:
                st.sidebar.info("No heats found for this round.")
                selected_wave_id = None
            else:
                heat_df["label"] = "Heat " + heat_df["heat_number"].astype(str) + " [Heat ID: " + heat_df[
                    "heat_id"].astype(str) + "]"
                heat_map = dict(zip(heat_df["label"], heat_df["heat_id"]))
                sel_heat_label = st.sidebar.selectbox("3. Heat", list(heat_map.keys()))
                sel_heat_id = heat_map[sel_heat_label]

                surfer_df = run_query("""
                    SELECT hs.heat_surfer_id, hs.surfer_id, s.first_name || ' ' || s.last_name AS surfer_name, hs.jersey_colour
                    FROM heat_surfer_table hs
                    JOIN surfer_table s ON hs.surfer_id = s.surfer_id
                    WHERE hs.heat_id = %s
                    ORDER BY hs.place_in_heat NULLS LAST, surfer_name;
                """, (sel_heat_id,))

                if surfer_df.empty:
                    st.sidebar.info("No surfers found in this heat.")
                    selected_wave_id = None
                else:
                    surfer_df["label"] = (
                            surfer_df["surfer_name"]
                            + surfer_df["jersey_colour"].fillna("").apply(lambda x: f" [{x}]" if x else "")
                            + f" [Surfer ID: {surfer_df['surfer_id']}, HS ID: {surfer_df['heat_surfer_id']}]"
                    )
                    surfer_map = dict(zip(surfer_df["label"], surfer_df["heat_surfer_id"]))
                    sel_surfer_label = st.sidebar.selectbox("4. Surfer", list(surfer_map.keys()))
                    sel_heat_surfer_id = surfer_map[sel_surfer_label]

                    wave_df = run_query("""
                        SELECT wave_id, wave_number, score, priority_status, front_back_side, video_url, wave_timestamp_sec
                        FROM wave_table
                        WHERE heat_surfer_id = %s
                        ORDER BY wave_number;
                    """, (sel_heat_surfer_id,))

                    if wave_df.empty:
                        st.sidebar.info("No waves found for this surfer.")
                        selected_wave_id = None
                    else:
                        wave_df["label"] = wave_df.apply(
                            lambda
                                r: f"Wave #{r['wave_number']} (Wave ID: {r['wave_id']}) — Score: {r['score'] if pd.notna(r['score']) else 'N/A'}",
                            axis=1
                        )
                        wave_map = dict(zip(wave_df["label"], wave_df["wave_id"]))
                        sel_wave_label = st.sidebar.selectbox("5. Wave (Score)", list(wave_map.keys()))
                        selected_wave_id = wave_map[sel_wave_label]
                        current_wave = wave_df[wave_df["wave_id"] == selected_wave_id].iloc[0]

st.sidebar.divider()
view_mode = st.sidebar.radio("App Mode", ["🎯 Notational Tagger", "📊 Audit Log & Export"])

# -------------------------------------------------------------
# MODE 1: NOTATIONAL TAGGER (CONNECTED SLIDER + VIDEO)
# -------------------------------------------------------------
if view_mode == "🎯 Notational Tagger":
    if not selected_wave_id:
        st.info("👈 Select a Competition, Round, Heat, Surfer, and Wave from the left sidebar.")
        st.stop()

    wave_ts = float(current_wave["wave_timestamp_sec"]) if pd.notna(current_wave["wave_timestamp_sec"]) else 60.0
    video_url = current_wave["video_url"] if pd.notna(current_wave["video_url"]) else ""

    # Initialize Session State for interactive video scrubbing time
    if "scrub_time" not in st.session_state or st.session_state.get("last_wave_id") != selected_wave_id:
        st.session_state["scrub_time"] = wave_ts
        st.session_state["last_wave_id"] = selected_wave_id

    # Header Metrics Bar
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Wave ID", f"#{selected_wave_id} (Wave {current_wave['wave_number']})")
    m2.metric("Wave Score", f"{current_wave['score']} pts")
    m3.metric("Wave Timestamp", format_mmss(wave_ts))
    m4.metric("Priority", "Yes" if current_wave["priority_status"] else "No")
    m5.metric("Current Scrub Time", format_mmss(st.session_state["scrub_time"]))

    # Fetch Active Tagged Manoeuvres & WSL Markers
    tags_df = run_query("""
        SELECT 
            manoeuvre_id, tag_id, tagged_at_sec, manoeuvre_type_id, 
            manoeuvre_name, manoeuvre_category, completion, location, 
            aerial_grab, aerial_landing, barrel_exit, saved_at
        FROM vw_active_wave_manoeuvres
        WHERE wave_id = %s
        ORDER BY tagged_at_sec ASC;
    """, (int(selected_wave_id),))

    wsl_markers_df = run_query("""
        SELECT ham.marker_timestamp_sec, ham.surfer_name, ham.marker_type, ham.score, ham.marker_css_class
        FROM heat_analyzer_marker_table ham
        JOIN wave_table w ON ham.youtube_id = w.video_url
        WHERE w.wave_id = %s;
    """, (int(selected_wave_id),))

    # Layout Split: Left = Video + Scrubbing Slider | Right = Tag Editor
    col_vid, col_editor = st.columns([1.35, 1.0], gap="large")

    with col_vid:
        st.subheader(f"📺 Video Playback (Viewing around {format_mmss(st.session_state['scrub_time'])})")

        # Renders YouTube window centered on the active scrub time (1s before, 30s after, paused by default)
        render_youtube_window(video_url, st.session_state["scrub_time"])

        with st.expander("⚙️ Edit Wave Video URL / Official Timestamp"):
            with st.form("update_wave_video"):
                new_url = st.text_input("YouTube URL", value=video_url)
                new_ts = st.number_input("Official Wave Timestamp (Seconds)", value=wave_ts, min_value=0.0, step=1.0)
                if st.form_submit_button("Update Video Clip"):
                    execute_commit(
                        "UPDATE wave_table SET video_url = %s, wave_timestamp_sec = %s WHERE wave_id = %s;",
                        (new_url, new_ts, int(selected_wave_id))
                    )
                    st.success("Updated! Refreshing...")
                    st.rerun()

        # ---------------------------------------------------------
        # INTERACTIVE TIMELINE & TAGGER SLIDER (1s Before, 30s After)
        # ---------------------------------------------------------
        st.subheader("⏱️ Video Timeline & Quick Jump Scrub")

        # Quick Jump Buttons for WSL Official Markers
        if not wsl_markers_df.empty:
            st.markdown("**Jump Video to Official WSL Markers:**")
            marker_cols = st.columns(min(len(wsl_markers_df), 4))
            for idx, (_, r) in enumerate(wsl_markers_df.iterrows()):
                col_target = marker_cols[idx % len(marker_cols)]
                with col_target:
                    btn_label = f"{r['marker_type']} ({format_mmss(r['marker_timestamp_sec'])})"
                    if st.button(btn_label, key=f"jump_wsl_{idx}_{r['marker_timestamp_sec']}"):
                        st.session_state["scrub_time"] = float(r["marker_timestamp_sec"])
                        st.rerun()

        # Clip Window: 1s before, 30s after
        clip_start = max(0.0, wave_ts - 1.0)
        clip_end = wave_ts + 30.0

        current_scrub = float(st.session_state["scrub_time"])
        current_scrub = max(clip_start, min(clip_end, current_scrub))

        st.markdown(f"**Scrub Video Window (Current Time: {format_mmss(current_scrub)} — Raw: {current_scrub:.1f}s)**")

        # Slider formatted cleanly (no raw 8439.00 integer confusion)
        selected_slider_sec = st.slider(
            "Drag slider to scrub through video frames and choose moment to tag:",
            min_value=float(clip_start),
            max_value=float(clip_end),
            value=current_scrub,
            step=0.5,
            format="%.1fs",
            key="timeline_slider"
        )

        if selected_slider_sec != st.session_state["scrub_time"]:
            st.session_state["scrub_time"] = selected_slider_sec
            st.rerun()

        # Plotly Visual Timeline
        fig = go.Figure()

        # Base timeline track
        fig.add_trace(go.Scatter(
            x=[clip_start, clip_end],
            y=[0, 0],
            mode="lines",
            line=dict(color="#B8DDE1", width=6),
            hoverinfo="skip",
            showlegend=False
        ))

        # Center marker for official Wave Timestamp
        fig.add_vline(
            x=wave_ts,
            line_dash="dash",
            line_color="#003789",
            annotation_text=f"Wave Start ({format_mmss(wave_ts)})",
            annotation_position="top left"
        )

        # Plot WSL Markers
        if not wsl_markers_df.empty:
            fig.add_trace(go.Scatter(
                x=wsl_markers_df["marker_timestamp_sec"],
                y=[0] * len(wsl_markers_df),
                mode="markers",
                marker=dict(size=12, color="#9b59b6", symbol="square", line=dict(width=1, color="#FFFFFF")),
                hovertext=[
                    f"WSL {r['marker_type']}: {r['surfer_name']} ({r['score']} pts) @ {format_mmss(r['marker_timestamp_sec'])}"
                    for _, r in wsl_markers_df.iterrows()
                ],
                hoverinfo="text",
                name="WSL Markers"
            ))

        # Plot User Tagged Manoeuvres
        if not tags_df.empty:
            colors = [
                "#2ECC71" if c == "complete" else ("#E74C3C" if c == "incomplete" else "#F39C12")
                for c in tags_df["completion"]
            ]
            labels = [
                f"{row['manoeuvre_name'] or 'Untyped Tag'} ({format_mmss(row['tagged_at_sec'])})"
                for _, row in tags_df.iterrows()
            ]
            fig.add_trace(go.Scatter(
                x=tags_df["tagged_at_sec"],
                y=[0] * len(tags_df),
                mode="markers+text",
                marker=dict(size=16, color=colors, symbol="diamond", line=dict(width=2, color="#FFFFFF")),
                text=[f"#{i + 1}" for i in range(len(tags_df))],
                textposition="top center",
                hovertext=labels,
                hoverinfo="text",
                name="User Tags"
            ))

        fig.update_layout(
            height=160,
            margin=dict(l=20, r=20, t=30, b=30),
            xaxis=dict(
                title="Video Time (Seconds)",
                range=[clip_start - 2, clip_end + 2],
                showgrid=True,
                tickformat=".0f"
            ),
            yaxis=dict(visible=False, range=[-1, 1.5]),
            plot_bgcolor="rgba(0,0,0,0)",
            showlegend=False
        )
        st.plotly_chart(fig, use_container_width=True)

        # Action Button: Tag Manoeuvre at current scrub time
        if st.button(f"➕ Tag