import streamlit as st
import psycopg2
import pandas as pd
import plotly.graph_objects as go
import streamlit.components.v1 as components
import re


# -------------------------------------------------------------
# PASSWORD PROTECTION GATE
# -------------------------------------------------------------
def check_password():
    """Returns `True` if the user entered the correct password."""
    def password_entered():
        if st.session_state["password"] == st.secrets["app_password"]:
            st.session_state["password_correct"] = True
            del st.session_state["password"]  # Clear password from session state
        else:
            st.session_state["password_correct"] = False

    if "password_correct" not in st.session_state:
        # First run: Show input for password
        st.subheader("🔒 Restricted Access")
        st.text_input("Please enter the app password:", type="password", on_change=password_entered, key="password")
        return False
    elif not st.session_state["password_correct"]:
        # Incorrect password entered
        st.subheader("🔒 Restricted Access")
        st.text_input("Please enter the app password:", type="password", on_change=password_entered, key="password")
        st.error("😕 Password incorrect. Please try again.")
        return False
    else:
        # Correct password
        return True

# Stop execution here if not authenticated
if not check_password():
    st.stop()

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
    """Converts total seconds into MM:SS or HH:MM:SS format (e.g. 20383 -> 05:39:43)."""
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


# -------------------------------------------------------------
# YOUTUBE EMBED HELPER WITH CLIPBOARD COPY
# -------------------------------------------------------------
def extract_youtube_id(url):
    if not url:
        return None
    match = re.search(r"(?:v=|\/)([0-9A-Za-z_-]{11}).*", url)
    return match.group(1) if match else None


def render_interactive_youtube_player(url, start_sec):
    yt_id = extract_youtube_id(url)
    if not yt_id:
        st.warning("No valid YouTube URL found for this wave.")
        return

    # 1 second before the target timestamp (clamped at 0)
    jump_target_sec = max(0.0, float(start_sec) - 1.0)

    youtube_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <style>
            body {{ font-family: sans-serif; margin: 0; background: #0e1117; color: white; text-align: center; }}
            #player-container {{ position: relative; width: 100%; max-width: 750px; margin: 0 auto; }}
            #controls {{ margin-top: 10px; display: flex; justify-content: center; gap: 10px; flex-wrap: wrap; }}
            button {{
                background-color: #262730; color: white; border: 1px solid #4f4f55; padding: 10px 16px;
                font-size: 14px; font-weight: bold; border-radius: 6px; cursor: pointer; transition: background 0.2s;
            }}
            button:hover {{ background-color: #3f404a; border-color: #ff4b4b; }}
            #play-btn {{ background-color: #003789; border-color: #004ac9; }}
            #capture-btn {{ background-color: #ff4b4b; border-color: #ff2121; }}
            #time-display {{ font-size: 16px; font-weight: bold; margin-bottom: 6px; color: #b8dde1; }}
        </style>
    </head>
    <body>
        <div id="player-container">
            <div id="time-display">▶ Player Ready</div>
            <div id="youtube-player"></div>
            <div id="controls">
                <button id="play-btn" onclick="togglePlay()">▶ Play / Pause</button>
                <button onclick="seekBy(-1.0)">⏪ -1s</button>
                <button onclick="seekBy(1.0)">+1s ⏩</button>
                <button id="capture-btn" onclick="captureTimeToClipboard()">📍 Copy Current Time</button>
                <button onclick="jumpToTarget()">🎯 Jump to {float(jump_target_sec):.1f}s</button>
            </div>
        </div>

        <script>
            var player;
            var targetSec = {float(jump_target_sec)};
            var isPlaying = false;

            var tag = document.createElement('script');
            tag.src = "https://www.youtube.com/iframe_api";
            var firstScriptTag = document.getElementsByTagName('script')[0];
            firstScriptTag.parentNode.insertBefore(tag, firstScriptTag);

            function onYouTubeIframeAPIReady() {{
                player = new YT.Player('youtube-player', {{
                    height: '360',
                    width: '100%',
                    videoId: '{yt_id}',
                    playerVars: {{
                        'start': Math.floor(targetSec),
                        'autoplay': 0,
                        'controls': 1,
                        'rel': 0
                    }},
                    events: {{
                        'onReady': onPlayerReady,
                        'onStateChange': onPlayerStateChange
                    }}
                }});
            }}

            function onPlayerReady(event) {{
                setInterval(updateTimerDisplay, 300);
            }}

            function jumpToTarget() {{
                if (player && player.seekTo) {{
                    player.seekTo(targetSec, true);
                    player.pauseVideo();
                }}
            }}

            function onPlayerStateChange(event) {{
                if (event.data == YT.PlayerState.PLAYING) {{
                    isPlaying = true;
                    document.getElementById('play-btn').innerText = "⏸ Pause";
                }} else {{
                    isPlaying = false;
                    document.getElementById('play-btn').innerText = "▶ Play";
                }}
            }}

            function togglePlay() {{
                if (player && player.getPlayerState) {{
                    var state = player.getPlayerState();
                    if (state == YT.PlayerState.PLAYING) {{
                        player.pauseVideo();
                    }} else {{
                        player.playVideo();
                    }}
                }}
            }}

            function seekBy(seconds) {{
                if (player && player.getCurrentTime) {{
                    var t = player.getCurrentTime() + seconds;
                    player.seekTo(t, true);
                }}
            }}

            function updateTimerDisplay() {{
                if (player && player.getCurrentTime) {{
                    var t = player.getCurrentTime();
                    var m = Math.floor(t / 60);
                    var s = Math.floor(t % 60);
                    var ms = Math.floor((t % 1) * 10);
                    document.getElementById('time-display').innerText = 
                        "Live Player Time: " + String(m).padStart(2, '0') + ":" + String(s).padStart(2, '0') + "." + ms + " (" + t.toFixed(1) + "s)";
                }}
            }}

            function captureTimeToClipboard() {{
                if (player && player.getCurrentTime) {{
                    var t = player.getCurrentTime().toFixed(1);
                    navigator.clipboard.writeText(t).then(function() {{
                        var btn = document.getElementById('capture-btn');
                        btn.innerText = "✅ Copied (" + t + "s)!";
                        setTimeout(function() {{
                            btn.innerText = "📍 Copy Current Time";
                        }}, 2000);
                    }}).catch(function(err) {{
                        alert("Clipboard error: " + err);
                    }});
                }}
            }}
        </script>
    </body>
    </html>
    """
    components.html(youtube_html, height=450, scrolling=False)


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
# MODE 1: NOTATIONAL TAGGER
# -------------------------------------------------------------
if view_mode == "🎯 Notational Tagger":
    if not selected_wave_id:
        st.info("👈 Select a Competition, Round, Heat, Surfer, and Wave from the left sidebar.")
        st.stop()

    wave_ts = float(current_wave["wave_timestamp_sec"]) if pd.notna(current_wave["wave_timestamp_sec"]) else 60.0
    video_url = current_wave["video_url"] if pd.notna(current_wave["video_url"]) else ""

    # Initialize Session State
    if "scrub_time" not in st.session_state or st.session_state.get("last_wave_id") != selected_wave_id:
        st.session_state["scrub_time"] = wave_ts
        st.session_state["last_wave_id"] = selected_wave_id

    # Header Metrics Bar
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Wave ID", f"#{selected_wave_id} (Wave {current_wave['wave_number']})")
    m2.metric("Wave Score", f"{current_wave['score']} pts")
    m3.metric("Wave Timestamp", format_mmss(wave_ts))
    m4.metric("Priority", "Yes" if current_wave["priority_status"] else "No")
    m5.metric("Active Scrub Time", format_mmss(st.session_state["scrub_time"]))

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

    col_vid, col_editor = st.columns([1.35, 1.0], gap="large")

    with col_vid:
        st.subheader("📺 Interactive Video Player (Starts Paused)")

        # Render player
        render_interactive_youtube_player(video_url, st.session_state["scrub_time"])

        # Quick Tagging Panel with Paste-ready Input
        st.markdown("### ⚡ Quick Tagging Panel *(Click 'Copy Current Time' above, then Paste here)*")

        c_input, c_btn = st.columns([1.3, 1.7])
        with c_input:
            manual_time_input = st.number_input(
                "Scrub Time (sec) — Paste timestamp here",
                value=float(st.session_state["scrub_time"]),
                min_value=0.0,
                step=0.5,
                format="%.1f"
            )
            if manual_time_input != st.session_state["scrub_time"]:
                st.session_state["scrub_time"] = manual_time_input

        with c_btn:
            st.markdown("<br>", unsafe_allow_html=True)
            if st.button(f"➕ Tag Manoeuvre at {format_mmss(st.session_state['scrub_time'])} ({st.session_state['scrub_time']:.1f}s)", use_container_width=True, type="primary"):
                new_tag_id = execute_commit("""
                    INSERT INTO manoeuvre_table (wave_id, tagged_at_sec, saved_at, is_deleted)
                    VALUES (%s, %s, NOW(), FALSE)
                    RETURNING tag_id;
                """, (int(selected_wave_id), float(st.session_state["scrub_time"])), fetch_one=True)
                st.session_state["selected_tag_id"] = str(new_tag_id)
                st.success(f"Tagged new manoeuvre at {format_mmss(st.session_state['scrub_time'])}!")
                st.rerun()

        # Step Adjustment Buttons
        j1, j2, j3, j4, j5, j6 = st.columns(6)
        with j1:
            if st.button("⏪ -5s", use_container_width=True):
                st.session_state["scrub_time"] = max(0.0, st.session_state["scrub_time"] - 5.0)
                st.rerun()
        with j2:
            if st.button("◀ -1s", use_container_width=True):
                st.session_state["scrub_time"] = max(0.0, st.session_state["scrub_time"] - 1.0)
                st.rerun()
        with j3:
            if st.button("◀ -0.5s", use_container_width=True):
                st.session_state["scrub_time"] = max(0.0, st.session_state["scrub_time"] - 0.5)
                st.rerun()
        with j4:
            if st.button("+0.5s ▶", use_container_width=True):
                st.session_state["scrub_time"] = st.session_state["scrub_time"] + 0.5
                st.rerun()
        with j5:
            if st.button("+1s ▶", use_container_width=True):
                st.session_state["scrub_time"] = st.session_state["scrub_time"] + 1.0
                st.rerun()
        with j6:
            if st.button("+5s ⏩", use_container_width=True):
                st.session_state["scrub_time"] = st.session_state["scrub_time"] + 5.0
                st.rerun()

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

        # Timeline Visualizer
        st.subheader("⏱️ Wave Timeline & WSL Markers")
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

        clip_start = max(0.0, wave_ts - 1.0)
        clip_end = wave_ts + 30.0

        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=[clip_start, clip_end], y=[0, 0], mode="lines",
            line=dict(color="#B8DDE1", width=6), hoverinfo="skip", showlegend=False
        ))
        fig.add_vline(
            x=wave_ts, line_dash="dash", line_color="#003789",
            annotation_text=f"Wave Start ({format_mmss(wave_ts)})", annotation_position="top left"
        )
        if not wsl_markers_df.empty:
            fig.add_trace(go.Scatter(
                x=wsl_markers_df["marker_timestamp_sec"], y=[0] * len(wsl_markers_df),
                mode="markers", marker=dict(size=12, color="#9b59b6", symbol="square"),
                hovertext=[f"WSL {r['marker_type']}: {r['surfer_name']} ({r['score']} pts)" for _, r in
                           wsl_markers_df.iterrows()],
                hoverinfo="text", name="WSL Markers"
            ))
        if not tags_df.empty:
            colors = ["#2ECC71" if c == "complete" else ("#E74C3C" if c == "incomplete" else "#F39C12") for c in
                      tags_df["completion"]]
            fig.add_trace(go.Scatter(
                x=tags_df["tagged_at_sec"], y=[0] * len(tags_df),
                mode="markers+text", marker=dict(size=16, color=colors, symbol="diamond"),
                text=[f"#{i + 1}" for i in range(len(tags_df))], textposition="top center",
                hoverinfo="text", name="User Tags"
            ))
        fig.update_layout(
            height=130, margin=dict(l=20, r=20, t=30, b=30),
            xaxis=dict(title="Video Time (Seconds)", range=[clip_start - 2, clip_end + 2], showgrid=True),
            yaxis=dict(visible=False, range=[-1, 1.5]), plot_bgcolor="rgba(0,0,0,0)", showlegend=False
        )
        st.plotly_chart(fig, use_container_width=True)

    # ---------------------------------------------------------
    # RIGHT COLUMN: TAG LIST & ATTRIBUTE EDITOR
    # ---------------------------------------------------------
    with col_editor:
        st.subheader("🏷️ Tagged Manoeuvres on This Wave")

        if tags_df.empty:
            st.info("No manoeuvres tagged yet. Pause the video, copy the time, and click tag.")
        else:
            tags_df["display_label"] = [
                f"Tag #{i + 1} | {format_mmss(row['tagged_at_sec'])} ({float(row['tagged_at_sec'] if pd.notna(row['tagged_at_sec']) else 0.0) - float(wave_ts if pd.notna(wave_ts) else 0.0):+.1f}s) | "
                f"{row['manoeuvre_name'] or '⚠️ Unassigned'} [{row['completion'] or 'Pending'}]"
                for i, (_, row) in enumerate(tags_df.iterrows())
            ]

            tag_options = list(tags_df["tag_id"].astype(str))
            tag_labels = dict(zip(tag_options, tags_df["display_label"]))

            default_idx = 0
            if "selected_tag_id" in st.session_state and st.session_state["selected_tag_id"] in tag_options:
                default_idx = tag_options.index(st.session_state["selected_tag_id"])

            active_tag_id = st.selectbox(
                "Select a Tagged Moment to Edit:",
                options=tag_options,
                format_func=lambda x: tag_labels[x],
                index=default_idx
            )
            st.session_state["selected_tag_id"] = active_tag_id

            active_row = tags_df[tags_df["tag_id"].astype(str) == active_tag_id].iloc[0]

            if st.button(f"▶️ Jump Player to Tag Time ({format_mmss(active_row['tagged_at_sec'])})"):
                st.session_state["scrub_time"] = float(active_row["tagged_at_sec"])
                st.rerun()

            st.caption(
                f"**Tag UUID:** `{active_tag_id}`  |  **Saved At:** `{active_row['saved_at'].strftime('%H:%M:%S')}`")

            m_types_df = run_query(
                "SELECT manoeuvre_type_id, name, category FROM manoeuvre_type_table ORDER BY category, name;")
            m_types_df["label"] = m_types_df["name"] + " (" + m_types_df["category"] + ")"
            type_options = ["➕ Add New Manoeuvre Type..."] + list(m_types_df["label"])

            current_type_idx = 0
            if pd.notna(active_row["manoeuvre_type_id"]):
                matched = m_types_df[m_types_df["manoeuvre_type_id"] == active_row["manoeuvre_type_id"]]
                if not matched.empty:
                    lbl = matched.iloc[0]["label"]
                    if lbl in type_options:
                        current_type_idx = type_options.index(lbl)
            elif len(type_options) > 1:
                current_type_idx = 1

            st.markdown("#### Manoeuvre Classification & Details")
            selected_type_label = st.selectbox("Manoeuvre Type", options=type_options, index=current_type_idx)

            new_type_name, new_type_category, selected_category, selected_m_type_id = None, None, None, None

            if selected_type_label == "➕ Add New Manoeuvre Type...":
                st.info("Define the new manoeuvre type below:")
                nt_col1, nt_col2 = st.columns(2)
                with nt_col1:
                    new_type_name = st.text_input("New Manoeuvre Name")
                with nt_col2:
                    new_type_category = st.selectbox("Category", ["air", "turn", "tube", "fin-throw", "other"])
                selected_category = new_type_category
            else:
                matched_row = m_types_df[m_types_df["label"] == selected_type_label].iloc[0]
                selected_m_type_id = int(matched_row["manoeuvre_type_id"])
                selected_category = matched_row["category"].lower()

            with st.form("manoeuvre_annotation_form"):
                edited_time_sec = st.number_input(
                    "Tagged Video Timestamp (sec)",
                    min_value=float(clip_start), max_value=float(clip_end),
                    value=float(active_row["tagged_at_sec"]), step=0.1
                )
                st.caption(f"Equivalent Time: **{format_mmss(edited_time_sec)}**")

                c1, c2 = st.columns(2)
                comp_opts = ["", "complete", "incomplete"]
                loc_opts = ["", "pocket", "lip", "shoulder", "close-out"]

                with c1:
                    completion = st.selectbox("Completion", options=comp_opts,
                                              index=comp_opts.index(active_row["completion"]) if active_row[
                                                                                                     "completion"] in comp_opts else 0)
                with c2:
                    location = st.selectbox("Wave Location", options=loc_opts,
                                            index=loc_opts.index(active_row["location"]) if active_row[
                                                                                                "location"] in loc_opts else 0)

                grab_opts = ["", "no grab", "frontside/indy", "slob", "lien", "mute", "stale"]
                land_opts = ["", "lip", "whitewash", "mid-face", "flats"]
                barrel_opts = ["", "clean", "chandelier", "through the lip"]

                aerial_grab, aerial_landing, barrel_exit = None, None, None

                if selected_category == "air":
                    st.markdown("##### ✈️ Aerial Specifics")
                    ac1, ac2 = st.columns(2)
                    with ac1:
                        aerial_grab = st.selectbox("Aerial Grab", options=grab_opts,
                                                   index=grab_opts.index(active_row["aerial_grab"]) if active_row[
                                                                                                           "aerial_grab"] in grab_opts else 0)
                    with ac2:
                        aerial_landing = st.selectbox("Aerial Landing", options=land_opts, index=0)
                elif selected_category in ["tube", "barrel"]:
                    st.markdown("##### 🌊 Barrel Specifics")
                    barrel_exit = st.selectbox("Barrel Exit", options=barrel_opts,
                                               index=barrel_opts.index(active_row["barrel_exit"]) if active_row[
                                                                                                         "barrel_exit"] in barrel_opts else 0)

                btn_save, btn_delete = st.columns([2, 1])
                with btn_save:
                    save_clicked = st.form_submit_button("💾 Save Manoeuvre Version", type="primary",
                                                         use_container_width=True)
                with btn_delete:
                    delete_clicked = st.form_submit_button("🗑️ Delete Tag", use_container_width=True)

                if save_clicked:
                    if selected_type_label == "➕ Add New Manoeuvre Type...":
                        if not new_type_name or not new_type_name.strip():
                            st.error("Please enter a name for the new manoeuvre type.")
                            st.stop()
                        selected_m_type_id = execute_commit(
                            "INSERT INTO manoeuvre_type_table (name, category) VALUES (%s, %s) RETURNING manoeuvre_type_id;",
                            (new_type_name.strip(), new_type_category), fetch_one=True
                        )

                    execute_commit("""
                        INSERT INTO manoeuvre_table (
                            wave_id, tag_id, tagged_at_sec, manoeuvre_type_id, 
                            completion, location, aerial_grab, aerial_landing, barrel_exit, 
                            saved_at, is_deleted
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), FALSE);
                    """, (
                        int(selected_wave_id), active_tag_id, float(edited_time_sec), selected_m_type_id,
                        completion or None, location or None, aerial_grab or None, aerial_landing or None,
                        barrel_exit or None
                    ))
                    st.success("Saved new timestamped row to manoeuvre_table!")
                    st.rerun()

                if delete_clicked:
                    execute_commit("""
                        INSERT INTO manoeuvre_table (
                            wave_id, tag_id, tagged_at_sec, manoeuvre_type_id, 
                            completion, location, aerial_grab, aerial_landing, barrel_exit, 
                            saved_at, is_deleted
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), TRUE);
                    """, (
                        int(selected_wave_id), active_tag_id, float(active_row["tagged_at_sec"]),
                        int(active_row["manoeuvre_type_id"]) if pd.notna(active_row["manoeuvre_type_id"]) else None,
                        active_row["completion"], active_row["location"], active_row["aerial_grab"],
                        active_row["aerial_landing"], active_row["barrel_exit"]
                    ))
                    st.warning("Tag removed from active wave timeline.")
                    st.rerun()

# -------------------------------------------------------------
# MODE 2: AUDIT LOG & ANALYTICS VIEW
# -------------------------------------------------------------
elif view_mode == "📊 Audit Log & Export":
    st.subheader("Active Manoeuvres vs. Full Save History")
    tab1, tab2 = st.tabs(["✅ Active Manoeuvres", "📜 Full Audit Log"])
    with tab1:
        active_all_df = run_query("""
            SELECT c.competition_name, r.round_name, h.heat_number,
                   s.first_name || ' ' || s.last_name AS surfer,
                   w.wave_id, w.wave_number, w.score AS wave_score,
                   v.tag_id, v.tagged_at_sec, v.manoeuvre_name, v.manoeuvre_category,
                   v.completion, v.location, v.saved_at
            FROM vw_active_wave_manoeuvres v
            JOIN wave_table w ON v.wave_id = w.wave_id
            JOIN heat_surfer_table hs ON w.heat_surfer_id = hs.heat_surfer_id
            JOIN surfer_table s ON hs.surfer_id = s.surfer_id
            JOIN heat_table h ON hs.heat_id = h.heat_id
            JOIN round_table r ON h.round_id = r.round_id
            JOIN competition_table c ON r.competition_id = c.competition_id
            ORDER BY v.saved_at DESC;
        """)
        st.dataframe(active_all_df, use_container_width=True)
    with tab2:
        history_df = run_query("""
            SELECT m.manoeuvre_id, m.wave_id, m.tag_id, m.tagged_at_sec,
                   mt.name AS manoeuvre_name, mt.category, m.is_deleted, m.saved_at
            FROM manoeuvre_table m
            LEFT JOIN manoeuvre_type_table mt ON m.manoeuvre_type_id = mt.manoeuvre_type_id
            ORDER BY m.saved_at DESC;
        """)
        st.dataframe(history_df, use_container_width=True)