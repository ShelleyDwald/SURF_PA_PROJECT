import json
import re
import pandas as pd
import plotly.graph_objects as go
import psycopg2
import streamlit as st
import streamlit.components.v1 as components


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
        st.subheader("🔒 Restricted Access")
        st.text_input(
            "Please enter the app password:",
            type="password",
            on_change=password_entered,
            key="password",
        )
        return False
    elif not st.session_state["password_correct"]:
        st.subheader("🔒 Restricted Access")
        st.text_input(
            "Please enter the app password:",
            type="password",
            on_change=password_entered,
            key="password",
        )
        st.error("😕 Password incorrect. Please try again.")
        return False
    else:
        return True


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
# YOUTUBE EMBED HELPER WITH EMBEDDED PLOTLY TIMELINE
# -------------------------------------------------------------
def extract_youtube_id(url):
    if not url:
        return None
    match = re.search(r"(?:v=|\/)([0-9A-Za-z_-]{11}).*", str(url))
    return match.group(1) if match else None


def render_interactive_youtube_player_with_timeline(
        url, start_sec, tags_df, wsl_markers_df, wave_score
):
    yt_id = extract_youtube_id(url)
    if not yt_id:
        st.warning("No valid YouTube URL found for this wave.")
        return

    jump_target_sec = max(0.0, float(start_sec) - 1.0)

    # Prepare data for JavaScript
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
            tag_data.append(
                {
                    "time": float(r["tagged_at_sec"]),
                    "label": f"#{i + 1}: {r['manoeuvre_name'] or 'Unassigned'} ({r['completion'] or 'Pending'})",
                    "color": (
                        "#2ECC71"
                        if r["completion"] == "complete"
                        else (
                            "#E74C3C"
                            if r["completion"] == "incomplete"
                            else "#F39C12"
                        )
                    ),
                    "type": "tag",
                }
            )

    wsl_json = json.dumps(wsl_data)
    tag_json = json.dumps(tag_data)

    youtube_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <script src="https://cdn.plot.ly/plotly-2.27.0.min.js"></script>
        <style>
            body {{ font-family: sans-serif; margin: 0; background: #0e1117; color: white; text-align: center; }}
            #player-container {{ position: relative; width: 100%; max-width: 750px; margin: 0 auto; }}
            #controls {{ margin-top: 10px; display: flex; justify-content: center; gap: 10px; flex-wrap: wrap; }}
            button {{
                background-color: #262730; color: white; border: 1px solid #4f4f55; padding: 8px 14px;
                font-size: 13px; font-weight: bold; border-radius: 6px; cursor: pointer; transition: background 0.2s;
            }}
            button:hover {{ background-color: #3f404a; border-color: #ff4b4b; }}
            #play-btn {{ background-color: #003789; border-color: #004ac9; }}
            #capture-btn {{ background-color: #ff4b4b; border-color: #ff2121; }}
            #time-display {{ font-size: 15px; font-weight: bold; margin-bottom: 6px; color: #b8dde1; }}
            #timeline-plot {{ width: 100%; height: 120px; margin-top: 10px; cursor: pointer; }}
        </style>
    </head>
    <body>
        <div id="player-container">
            <div id="time-display">▶ Player Ready</div>
            <div id="youtube-player"></div>

            <div id="timeline-plot"></div>

            <div id="controls">
                <button id="play-btn" onclick="togglePlay()">▶ Play / Pause</button>
                <button onclick="seekBy(-1.0)">⏪ -1s</button>
                <button onclick="seekBy(1.0)">+1s ⏩</button>
                <button id="capture-btn" onclick="captureTimeToClipboard()">📍 Copy Current Time</button>
                <button onclick="jumpToTarget()">🎯 Wave Start ({float(jump_target_sec):.1f}s)</button>
            </div>
        </div>

        <script>
            var player;
            var targetSec = {float(jump_target_sec)};
            var waveStartSec = {float(start_sec)};
            var wslMarkers = {wsl_json};
            var userTags = {tag_json};
            var isPlaying = false;

            var tag = document.createElement('script');
            tag.src = "https://www.youtube.com/iframe_api";
            var firstScriptTag = document.getElementsByTagName('script')[0];
            firstScriptTag.parentNode.insertBefore(tag, firstScriptTag);

            function onYouTubeIframeAPIReady() {{
                player = new YT.Player('youtube-player', {{
                    height: '340',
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
                buildTimeline();
            }}

            function buildTimeline() {{
                var clipStart = Math.max(0, waveStartSec - 1.0);
                var clipEnd = waveStartSec + 30.0;

                if (userTags.length > 0) {{
                    var maxTag = Math.max(...userTags.map(t => t.time));
                    if (maxTag > clipEnd) clipEnd = maxTag + 3.0;
                }}

                var lineTrace = {{
                    x: [clipStart, clipEnd],
                    y: [0, 0],
                    mode: 'lines',
                    line: {{ color: '#B8DDE1', width: 5 }},
                    hoverinfo: 'skip',
                    showlegend: false
                }};

                var waveStartTrace = {{
                    x: [waveStartSec],
                    y: [0],
                    mode: 'markers',
                    marker: {{ size: 14, color: '#003789', symbol: 'line-ns-open' }},
                    text: ["Wave Start"],
                    hoverinfo: 'text',
                    showlegend: false
                }};

                var wslTrace = {{
                    x: wslMarkers.map(m => m.time),
                    y: wslMarkers.map(() => 0),
                    mode: 'markers',
                    marker: {{ size: 12, color: '#9b59b6', symbol: 'square' }},
                    text: wslMarkers.map(m => m.label),
                    hoverinfo: 'text',
                    name: 'WSL Markers'
                }};

                var tagTrace = {{
                    x: userTags.map(t => t.time),
                    y: userTags.map(() => 0),
                    mode: 'markers+text',
                    marker: {{ size: 15, color: userTags.map(t => t.color), symbol: 'diamond' }},
                    text: userTags.map((t, idx) => "#" + (idx + 1)),
                    textposition: 'top center',
                    textfont: {{ color: 'white', size: 11 }},
                    hovertext: userTags.map(t => t.label),
                    hoverinfo: 'text',
                    name: 'User Tags'
                }};

                var data = [lineTrace, waveStartTrace];
                if (wslMarkers.length > 0) data.push(wslTrace);
                if (userTags.length > 0) data.push(tagTrace);

                var layout = {{
                    height: 110,
                    margin: {{ l: 20, r: 20, t: 10, b: 25 }},
                    xaxis: {{
                        title: {{ text: '⚡ Click marker to jump 0.5s before timestamp', font: {{ size: 11, color: '#b8dde1' }} }},
                        range: [clipStart - 2, clipEnd + 2],
                        showgrid: true,
                        gridcolor: '#262730'
                    }},
                    yaxis: {{ visible: false, range: [-1, 1.5] }},
                    plot_bgcolor: 'rgba(0,0,0,0)',
                    paper_bgcolor: 'rgba(0,0,0,0)',
                    showlegend: false
                }};

                Plotly.newPlot('timeline-plot', data, layout, {{responsive: true, displayModeBar: false}});

                // Click event listener: jumps to 0.5s before the clicked marker time
                document.getElementById('timeline-plot').on('plotly_click', function(data){{
                    if(data.points && data.points.length > 0){{
                        var clickedTime = data.points[0].x;
                        var targetSeek = Math.max(0, clickedTime - 0.5);
                        if(player && player.seekTo) {{
                            player.seekTo(targetSeek, true);
                            player.playVideo();
                        }}
                    }}
                }});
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
    components.html(youtube_html, height=480, scrolling=False)


# -------------------------------------------------------------
# SIDEBAR: CASCADING FILTERS & ID INSPECTION
# -------------------------------------------------------------
st.sidebar.title("🏄‍♂️ Wave Selector")

if st.sidebar.button("🔄 Reset Filters", use_container_width=True):
    for key in list(st.session_state.keys()):
        if key.startswith("filter_"):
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
        SELECT
            w.wave_id, w.wave_number, w.score, w.priority_status,
            w.front_back_side, w.is_counted,
            COALESCE(NULLIF(TRIM(w.video_url), ''), ham_meta.video_url) AS video_url,
            COALESCE(w.wave_timestamp_sec, ham_meta.marker_timestamp_sec, 120.0) AS wave_timestamp_sec,
            c.competition_id, c.competition_name, c.event_year, c.tour,
            r.round_id, r.round_name, r.round_division,
            h.heat_id, h.heat_number,
            hs.heat_surfer_id, hs.surfer_id, hs.jersey_colour,
            s.first_name || ' ' || s.last_name AS surfer_name,
            ham_meta.bracket_name, ham_meta.heat_label
        FROM public.wave_table w
        JOIN public.heat_surfer_table hs ON w.heat_surfer_id = hs.heat_surfer_id
        JOIN public.surfer_table s ON hs.surfer_id = s.surfer_id
        JOIN public.heat_table h ON hs.heat_id = h.heat_id
        JOIN public.round_table r ON h.round_id = r.round_id
        JOIN public.competition_table c ON r.competition_id = c.competition_id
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
        (int(selected_wave_id),),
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
    comp_df = run_query(f"""
        SELECT c.competition_id, c.competition_name, c.event_year, c.tour
        FROM public.competition_table c
        WHERE EXISTS (
            SELECT 1
            FROM public.round_table r
            JOIN public.heat_table h ON h.round_id = r.round_id
            JOIN public.heat_surfer_table hs ON hs.heat_id = h.heat_id
            JOIN public.wave_table w ON w.heat_surfer_id = hs.heat_surfer_id
            WHERE r.competition_id = c.competition_id {wave_filter_sql}
        )
        ORDER BY c.competition_start_date DESC NULLS LAST, c.event_year DESC NULLS LAST, c.competition_id DESC;
    """)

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
        comp_map = dict(zip(comp_df["label"], comp_df["competition_id"]))
        comp_labels = list(comp_map.keys())

        curr_comp_label = st.session_state.get(
            "filter_sel_comp_label", comp_labels[0]
        )
        if curr_comp_label not in comp_labels:
            curr_comp_label = comp_labels[0]

        sel_comp_label = st.sidebar.selectbox(
            "1. Competition",
            comp_labels,
            index=comp_labels.index(curr_comp_label),
            key="filter_sel_comp_label",
        )
        sel_comp_id = comp_map[sel_comp_label]

        round_df = run_query(
            f"""
            SELECT r.round_id, r.round_name, r.round_division
            FROM public.round_table r
            WHERE r.competition_id = %s
              AND EXISTS (
                  SELECT 1
                  FROM public.heat_table h
                  JOIN public.heat_surfer_table hs ON hs.heat_id = h.heat_id
                  JOIN public.wave_table w ON w.heat_surfer_id = hs.heat_surfer_id
                  WHERE h.round_id = r.round_id {wave_filter_sql}
              )
            ORDER BY r.round_order, r.round_id;
        """,
            (sel_comp_id,),
        )

        if round_df.empty:
            st.sidebar.info(
                "No rounds match the selected filters for this competition."
            )
            selected_wave_id = None
        else:
            round_df["label"] = (
                    round_df["round_name"]
                    + round_df["round_division"]
                    .fillna("")
                    .apply(lambda x: f" ({x})" if x else "")
                    + " [Round ID: "
                    + round_df["round_id"].astype(str)
                    + "]"
            )
            round_map = dict(zip(round_df["label"], round_df["round_id"]))
            round_labels = list(round_map.keys())

            curr_round_label = st.session_state.get(
                "filter_sel_round_label", round_labels[0]
            )
            if curr_round_label not in round_labels:
                curr_round_label = round_labels[0]

            sel_round_label = st.sidebar.selectbox(
                "2. Round",
                round_labels,
                index=round_labels.index(curr_round_label),
                key="filter_sel_round_label",
            )
            sel_round_id = round_map[sel_round_label]

            heat_df = run_query(
                f"""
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
                      JOIN public.wave_table w ON w.heat_surfer_id = hs.heat_surfer_id
                      WHERE hs.heat_id = h.heat_id {wave_filter_sql}
                  )
                ORDER BY h.heat_number;
            """,
                (sel_round_id,),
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
                heat_map = dict(zip(heat_df["label"], heat_df["heat_id"]))
                heat_labels = list(heat_map.keys())

                curr_heat_label = st.session_state.get(
                    "filter_sel_heat_label", heat_labels[0]
                )
                if curr_heat_label not in heat_labels:
                    curr_heat_label = heat_labels[0]

                sel_heat_label = st.sidebar.selectbox(
                    "3. Heat",
                    heat_labels,
                    index=heat_labels.index(curr_heat_label),
                    key="filter_sel_heat_label",
                )
                sel_heat_id = heat_map[sel_heat_label]

                surfer_df = run_query(
                    f"""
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
                          FROM public.wave_table w
                          WHERE w.heat_surfer_id = hs.heat_surfer_id {wave_filter_sql}
                      )
                    ORDER BY hs.place_in_heat NULLS LAST, surfer_name;
                """,
                    (sel_heat_id,),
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
                            + f" [Surfer ID: {surfer_df['surfer_id']}, HS ID: {surfer_df['heat_surfer_id']}]"
                    )
                    surfer_map = dict(
                        zip(surfer_df["label"], surfer_df["heat_surfer_id"])
                    )
                    surfer_labels = list(surfer_map.keys())

                    curr_surfer_label = st.session_state.get(
                        "filter_sel_surfer_label", surfer_labels[0]
                    )
                    if curr_surfer_label not in surfer_labels:
                        curr_surfer_label = surfer_labels[0]

                    sel_surfer_label = st.sidebar.selectbox(
                        "4. Surfer",
                        surfer_labels,
                        index=surfer_labels.index(curr_surfer_label),
                        key="filter_sel_surfer_label",
                    )
                    sel_heat_surfer_id = surfer_map[sel_surfer_label]

                    wave_df = run_query(
                        f"""
                        SELECT
                            w.wave_id, w.wave_number, w.score, w.priority_status,
                            w.front_back_side, w.is_counted,
                            COALESCE(NULLIF(TRIM(w.video_url), ''), ham_meta.video_url) AS video_url,
                            COALESCE(w.wave_timestamp_sec, ham_meta.marker_timestamp_sec, 120.0) AS wave_timestamp_sec,
                            c.competition_id, c.competition_name, c.event_year, c.tour,
                            r.round_id, r.round_name, r.round_division,
                            h.heat_id, h.heat_number,
                            hs.heat_surfer_id, hs.surfer_id, hs.jersey_colour,
                            s.first_name || ' ' || s.last_name AS surfer_name,
                            ham_meta.bracket_name, ham_meta.heat_label
                        FROM public.wave_table w
                        JOIN public.heat_surfer_table hs ON w.heat_surfer_id = hs.heat_surfer_id
                        JOIN public.surfer_table s ON hs.surfer_id = s.surfer_id
                        JOIN public.heat_table h ON hs.heat_id = h.heat_id
                        JOIN public.round_table r ON h.round_id = r.round_id
                        JOIN public.competition_table c ON r.competition_id = c.competition_id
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
                        (sel_heat_surfer_id,),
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
                                    + (
                                        f" [{r['front_back_side']}]"
                                        if pd.notna(r.get("front_back_side"))
                                           and str(r.get("front_back_side")).strip()
                                        else ""
                                    )
                            ),
                            axis=1,
                        )
                        wave_map = dict(zip(wave_df["label"], wave_df["wave_id"]))
                        wave_labels = list(wave_map.keys())

                        curr_wave_label = st.session_state.get(
                            "filter_sel_wave_label", wave_labels[0]
                        )
                        if curr_wave_label not in wave_labels:
                            curr_wave_label = wave_labels[0]

                        sel_wave_label = st.sidebar.selectbox(
                            "5. Wave (Score)",
                            wave_labels,
                            index=wave_labels.index(curr_wave_label),
                            key="filter_sel_wave_label",
                        )
                        selected_wave_id = wave_map[sel_wave_label]
                        current_wave = wave_df[
                            wave_df["wave_id"] == selected_wave_id
                            ].iloc[0]

st.sidebar.divider()
view_mode = st.sidebar.radio(
    "App Mode",
    ["🎯 Notational Tagger", "📊 Audit Log & Export"],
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
        st.session_state["scrub_time"] = wave_ts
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

    st.markdown(
        f"### 🏄 **{current_wave.get('competition_name', 'Competition')}**  \n"
        f"**Bracket:** `{bracket_disp}` &nbsp;|&nbsp; "
        f"**Heat Label:** `{heat_lbl_disp}` *(Round: {current_wave.get('round_name')}, Heat #{current_wave.get('heat_number')})* &nbsp;|&nbsp; "
        f"**Surfer:** `{current_wave.get('surfer_name', 'N/A')}{jersey_disp}`"
    )

    # Header Metrics Bar
    fb_side = (
        str(current_wave["front_back_side"]).strip()
        if pd.notna(current_wave.get("front_back_side"))
           and str(current_wave.get("front_back_side")).strip()
        else "N/A"
    )
    is_cnt_str = "Yes ⭐" if bool(current_wave.get("is_counted")) else "No"

    prio_status_val = current_wave.get("priority_status")
    prio_disp = (
        "Yes"
        if prio_status_val is True
        else ("No" if prio_status_val is False else "None")
    )

    m1, m2, m3, m4, m5, m6, m7 = st.columns(7)
    m1.metric("Wave ID", f"#{selected_wave_id} (W{current_wave['wave_number']})")
    m2.metric(
        "Wave Score",
        f"{current_wave['score']} pts"
        if pd.notna(current_wave["score"])
        else "N/A",
    )
    m3.metric("Direction", fb_side)
    m4.metric("Counted", is_cnt_str)
    m5.metric("Priority", prio_disp)
    m6.metric("Wave Timestamp", format_mmss(wave_ts))
    m7.metric("Active Scrub Time", format_mmss(st.session_state["scrub_time"]))

    st.divider()

    tags_df = run_query(
        """
        SELECT 
            manoeuvre_id, tag_id, tagged_at_sec, manoeuvre_type_id, 
            manoeuvre_name, manoeuvre_category, completion, location, 
            aerial_grab, aerial_landing, barrel_exit, saved_at
        FROM vw_active_wave_manoeuvres
        WHERE wave_id = %s
        ORDER BY tagged_at_sec ASC;
    """,
        (int(selected_wave_id),),
    )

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
        (int(current_wave["heat_id"]), int(current_wave["surfer_id"]), str(video_url)),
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

    # Pre-calculate clip bounds for forms/editors
    clip_start = max(0.0, wave_ts - 1.0)
    clip_end = wave_ts + 30.0
    if not tags_df.empty:
        max_tag_sec = float(tags_df["tagged_at_sec"].max())
        clip_end = max(clip_end, max_tag_sec + 3.0)

    col_vid, col_editor = st.columns([1.35, 1.0], gap="large")

    with col_vid:
        st.subheader("📺 Interactive Video Player & Timeline")

        # Renders the YouTube player and interactive timeline together in HTML
        render_interactive_youtube_player_with_timeline(
            video_url,
            st.session_state["scrub_time"],
            tags_df,
            wsl_markers_df,
            current_wave["score"],
        )

        st.markdown(
            "### ⚡ Quick Tagging Panel *(Click 'Copy Current Time' above, then Paste here)*"
        )

        c_input, c_btn = st.columns([1.3, 1.7])
        with c_input:
            manual_time_input = st.number_input(
                "Scrub Time (sec) — Paste timestamp here",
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
                    f"➕ Tag Manoeuvre at {format_mmss(st.session_state['scrub_time'])} ({st.session_state['scrub_time']:.1f}s)",
                    use_container_width=True,
                    type="primary",
            ):
                new_tag_id = execute_commit(
                    """
                    INSERT INTO manoeuvre_table (wave_id, tagged_at_sec, saved_at, is_deleted)
                    VALUES (%s, %s, NOW(), FALSE)
                    RETURNING tag_id;
                """,
                    (int(selected_wave_id), float(st.session_state["scrub_time"])),
                    fetch_one=True,
                )
                st.session_state["selected_tag_id"] = str(new_tag_id)
                st.success(
                    f"Tagged new manoeuvre at {format_mmss(st.session_state['scrub_time'])}!"
                )
                st.rerun()

        # Step Adjustment Buttons
        j1, j2, j3, j4, j5, j6 = st.columns(6)
        with j1:
            if st.button("⏪ -5s", use_container_width=True):
                st.session_state["scrub_time"] = max(
                    0.0, st.session_state["scrub_time"] - 5.0
                )
                st.rerun()
        with j2:
            if st.button("◀ -1s", use_container_width=True):
                st.session_state["scrub_time"] = max(
                    0.0, st.session_state["scrub_time"] - 1.0
                )
                st.rerun()
        with j3:
            if st.button("◀ -0.5s", use_container_width=True):
                st.session_state["scrub_time"] = max(
                    0.0, st.session_state["scrub_time"] - 0.5
                )
                st.rerun()
        with j4:
            if st.button("+0.5s ▶", use_container_width=True):
                st.session_state["scrub_time"] = (
                        st.session_state["scrub_time"] + 0.5
                )
                st.rerun()
        with j5:
            if st.button("+1s ▶", use_container_width=True):
                st.session_state["scrub_time"] = (
                        st.session_state["scrub_time"] + 1.0
                )
                st.rerun()
        with j6:
            if st.button("+5s ⏩", use_container_width=True):
                st.session_state["scrub_time"] = (
                        st.session_state["scrub_time"] + 5.0
                )
                st.rerun()

        with st.expander(
                "⚙️ Edit Wave Details (Direction, Priority, URL, Timestamp)"
        ):
            with st.form("update_wave_details"):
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
                curr_prio = current_wave.get("priority_status")
                curr_prio_idx = (
                    1
                    if curr_prio is True
                    else (2 if curr_prio is False else 0)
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
                        else (
                            False
                            if new_prio_sel == "No (False)"
                            else None
                        )
                    )
                    execute_commit(
                        "UPDATE wave_table SET front_back_side = %s, priority_status = %s, video_url = %s, wave_timestamp_sec = %s WHERE wave_id = %s;",
                        (
                            new_fb.strip() if new_fb else None,
                            db_prio,
                            new_url,
                            new_ts,
                            int(selected_wave_id),
                        ),
                    )
                    st.cache_resource.clear()
                    st.success("Wave details updated! Refreshing...")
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

                sequence_rows.append(
                    {
                        "Order": f"Manoeuvre #{idx}",
                        "Timestamp": format_mmss(t_sec),
                        "Time (s)": round(t_sec, 1),
                        "Rel. to Wave (s)": f"{t_sec - wave_ts:+.1f}s",
                        "Event / Manoeuvre": tr["manoeuvre_name"]
                        if pd.notna(tr["manoeuvre_name"])
                        else "⚠️ Unassigned",
                        "Category": tr["manoeuvre_category"]
                        if pd.notna(tr["manoeuvre_category"])
                        else "—",
                        "Direction": fb_side,
                        "Score / Completion": tr["completion"]
                        if pd.notna(tr["completion"])
                        else "Pending",
                        "Location": tr["location"]
                        if pd.notna(tr["location"])
                        else "—",
                        "Specifics (Air / Barrel)": " | ".join(spec_parts)
                        if spec_parts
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
            st.info(
                "No manoeuvres tagged yet. Pause the video, copy the time, and click tag."
            )
        else:
            tags_df["display_label"] = [
                f"Tag #{i + 1} | {format_mmss(row['tagged_at_sec'])} ({float(row['tagged_at_sec'] if pd.notna(row['tagged_at_sec']) else 0.0) - float(wave_ts if pd.notna(wave_ts) else 0.0):+.1f}s) | "
                f"{row['manoeuvre_name'] or '⚠️ Unassigned'} [{row['completion'] or 'Pending'}]"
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
            st.session_state["selected_tag_id"] = active_tag_id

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

            st.caption(
                f"**Tag UUID:** `{active_tag_id}`  |  **Saved At:** `{active_row['saved_at'].strftime('%H:%M:%S')}`"
            )

            m_types_df = run_query(
                "SELECT manoeuvre_type_id, name, category FROM manoeuvre_type_table ORDER BY category, name;"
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

            new_type_name, new_type_category, selected_category, selected_m_type_id = (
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
                        ["air", "turn", "tube", "fin-throw", "other"],
                    )
                selected_category = new_type_category
            else:
                matched_row = m_types_df[
                    m_types_df["label"] == selected_type_label
                    ].iloc[0]
                selected_m_type_id = int(matched_row["manoeuvre_type_id"])
                selected_category = matched_row["category"].lower()

            with st.form("manoeuvre_annotation_form"):
                edited_time_sec = st.number_input(
                    "Tagged Video Timestamp (sec)",
                    min_value=float(clip_start),
                    max_value=float(clip_end),
                    value=float(active_row["tagged_at_sec"]),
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
                            "INSERT INTO manoeuvre_type_table (name, category) VALUES (%s, %s) RETURNING manoeuvre_type_id;",
                            (new_type_name.strip(), new_type_category),
                            fetch_one=True,
                        )

                    execute_commit(
                        """
                        INSERT INTO manoeuvre_table (
                            wave_id, tag_id, tagged_at_sec, manoeuvre_type_id, 
                            completion, location, aerial_grab, aerial_landing, barrel_exit, 
                            saved_at, is_deleted
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), FALSE);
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
                        ),
                    )
                    st.success(
                        "Saved new timestamped row to manoeuvre_table!"
                    )
                    st.rerun()

                if delete_clicked:
                    execute_commit(
                        """
                        INSERT INTO manoeuvre_table (
                            wave_id, tag_id, tagged_at_sec, manoeuvre_type_id, 
                            completion, location, aerial_grab, aerial_landing, barrel_exit, 
                            saved_at, is_deleted
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), TRUE);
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
                        ),
                    )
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
                   w.front_back_side, w.is_counted, w.priority_status,
                   v.tag_id, v.tagged_at_sec, v.manoeuvre_name, v.manoeuvre_category,
                   v.completion, v.location, v.aerial_grab, v.aerial_landing, v.barrel_exit, v.saved_at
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