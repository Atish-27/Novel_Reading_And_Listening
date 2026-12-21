import os
import re
import sys
import pandas as pd
import streamlit as st

# Ensure sibling modules resolve cleanly on Streamlit Cloud
WORKER_DIR = os.path.dirname(os.path.abspath(__file__))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

# Load Streamlit Cloud secrets into os.environ before importing storage_client
for key in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "GEMINI_API_KEY"):
    try:
        if key in st.secrets and not os.getenv(key):
            os.environ[key] = str(st.secrets[key])
    except Exception:
        pass

from storage_client import (
    get_audio_public_url,
    list_chapters,
    list_novels,
    load_character_profiles,
    save_character_profiles,
)
from novel_chapter_extractor import scrape_novel_range
from character_analyzer import analyze_characters_context
from voice_synth import synthesize_chapter_to_supabase

VOICE_OPTIONS = [
    "en-US-JennyNeural",
    "en-US-AriaNeural",
    "en-US-AnaNeural",
    "en-US-MichelleNeural",
    "en-US-AvaNeural",
    "en-US-EmmaNeural",
    "en-GB-SoniaNeural",
    "en-GB-LibbyNeural",
    "en-GB-MaisieNeural",
    "en-AU-NatashaNeural",
    "en-US-ChristopherNeural",
    "en-US-GuyNeural",
    "en-US-EricNeural",
    "en-US-AndrewNeural",
    "en-GB-RyanNeural",
    "en-GB-ThomasNeural",
    "en-AU-WilliamNeural",
]

st.set_page_config(page_title="Novel Audio Studio", page_icon="🎧", layout="wide")
st.title("🎧 Novel Audio Studio — Worker Dashboard")
st.caption("Scrape chapters to Supabase, customize character voices, and batch-generate multi-voice MP3 audiobooks.")

with st.sidebar:
    st.header("Novel Selection")
    source = st.selectbox("Source", ["novelarrow", "fanmtl"], index=0)
    try:
        novels = list_novels(source)
    except Exception as e:
        st.error(f"Could not connect to Supabase: {e}")
        st.stop()

    if novels:
        selected_novel = st.selectbox("Saved Novels in Supabase", novels)
    else:
        selected_novel = st.text_input("Novel ID (slug)", value="dd-harem-of-douluo-beauties")

    if st.button("🔄 Refresh from Supabase"):
        st.rerun()

tab_scrape, tab_voices, tab_generate = st.tabs([
    "1. Scrape Chapters",
    "2. Character Voice Overrides",
    "3. Generate Multi-Voice MP3s",
])

# ---------- TAB 1: SCRAPE ----------
with tab_scrape:
    st.subheader("Scrape New Chapters into Supabase Storage")
    raw_url = st.text_input(
        "Paste any chapter URL (NovelPing / NovelArrow / any /book/ or /chapter/ domain)",
        placeholder="https://novelping.com/book/dd-harem-of-douluo-beauties/chapter-260-260-learned-something-today",
    )

    parsed_base, parsed_novel, parsed_slug, parsed_start = "https://novelping.com", selected_novel or "", "", 1
    if raw_url.strip():
        m = re.match(r"^(https?://[^/]+)/(?:chapter|book)/([^/]+)/(chapter-[^?#]+)$", raw_url.strip(), re.I)
        if m:
            parsed_base, parsed_novel, parsed_slug = m.group(1), m.group(2), m.group(3)
            num_m = re.search(r"chapter-(\d+)", parsed_slug)
            if num_m:
                parsed_start = int(num_m.group(1))
        else:
            st.warning("URL did not match expected format: https://<domain>/(book|chapter)/<novel_id>/chapter-<slug>")

    col1, col2, col3 = st.columns(3)
    with col1:
        ext_novel = st.text_input("Novel ID", value=parsed_novel)
    with col2:
        ext_start = st.number_input("Start Chapter #", min_value=1, value=parsed_start, step=1)
    with col3:
        ext_end = st.number_input("End Chapter #", min_value=1, value=parsed_start + 5, step=1)

    ext_slug = st.text_input("Starting Chapter Slug", value=parsed_slug)
    ext_base = st.text_input("Base Domain URL", value=parsed_base)

    if st.button("📥 Scrape & Upload to Supabase", type="primary"):
        if not ext_novel or not ext_slug:
            st.error("Please provide both Novel ID and Starting Chapter Slug.")
        elif ext_end < ext_start:
            st.error("End chapter must be greater than or equal to Start chapter.")
        else:
            log_box = st.empty()
            logs = []

            def _cb(msg: str):
                logs.append(msg)
                log_box.code("\n".join(logs[-15:]))

            with st.spinner("Scraping chapters..."):
                res = scrape_novel_range(
                    novel_id=ext_novel.strip(),
                    start_slug=ext_slug.strip(),
                    start_num=int(ext_start),
                    end_num=int(ext_end),
                    base_url=ext_base.strip(),
                    source=source,
                    progress_cb=_cb,
                )
            if res.get("success"):
                st.success(f"Uploaded {len(res['saved'])} chapter(s) to Supabase!")
            else:
                st.error(f"Stopped with error: {res.get('error')}")

# ---------- TAB 2: CHARACTER VOICES ----------
with tab_voices:
    st.subheader(f"Character Voice Profiles — `{selected_novel}`")
    chapters = list_chapters(source, selected_novel) if selected_novel else []

    c1, c2 = st.columns([2, 1])
    with c1:
        target_chap = st.selectbox("Reference chapter for AI discovery (-10/+10 window)", chapters) if chapters else None
    with c2:
        st.write("")
        st.write("")
        if st.button("🧠 Scan & Update Characters with Gemini", disabled=not target_chap):
            with st.spinner("Analyzing surrounding chapters..."):
                analyze_characters_context(source, selected_novel, target_chap, window=10)
            st.success("Updated character_profiles.json in Supabase!")
            st.rerun()

    profiles = load_character_profiles(source, selected_novel) if selected_novel else {}
    if not profiles:
        st.info("No character profiles yet. Click **Scan & Update Characters with Gemini** above.")
    else:
        rows = []
        for name, info in profiles.items():
            rows.append({
                "Character": name,
                "Archetype": info.get("archetype", "narrator"),
                "Voice": info.get("voice", "en-US-JennyNeural"),
                "Rate": info.get("rate", "+0%"),
                "Pitch": info.get("pitch", "+0Hz"),
                "Locked": bool(info.get("locked", False)),
                "Description": info.get("description", ""),
            })
        df = pd.DataFrame(rows)
        edited = st.data_editor(
            df,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Voice": st.column_config.SelectboxColumn("Voice", options=VOICE_OPTIONS, required=True),
                "Locked": st.column_config.CheckboxColumn("Lock (protect from AI overwrites)"),
            },
            disabled=["Character"],
        )

        if st.button("💾 Save Voice Overrides to Supabase", type="primary"):
            updated = {}
            for _, row in edited.iterrows():
                updated[row["Character"]] = {
                    "archetype": row["Archetype"],
                    "voice": row["Voice"],
                    "rate": str(row["Rate"]).strip() or "+0%",
                    "pitch": str(row["Pitch"]).strip() or "+0Hz",
                    "locked": bool(row["Locked"]),
                    "description": row["Description"],
                }
            save_character_profiles(source, selected_novel, updated)
            st.success("Saved voice overrides to Supabase!")

# ---------- TAB 3: GENERATE MP3 ----------
with tab_generate:
    st.subheader(f"Batch Multi-Voice MP3 Generator — `{selected_novel}`")
    chapters = list_chapters(source, selected_novel) if selected_novel else []

    if not chapters:
        st.info("No chapters found for this novel in Supabase. Scrape some in Tab 1 first.")
    else:
        selected_chaps = st.multiselect(
            "Select chapter(s) to synthesize",
            options=chapters,
            default=[chapters[0]],
        )
        col_a, col_b = st.columns(2)
        with col_a:
            auto_analyze = st.checkbox("Auto-refresh character profiles (-10/+10 window) before each chapter", value=False)
        with col_b:
            pause_ms = st.slider("Pause between lines (ms)", min_value=150, max_value=800, value=320, step=20)

        if st.button("🎙️ Generate Multi-Voice MP3(s)", type="primary", disabled=not selected_chaps):
            overall = st.progress(0.0)
            log_box = st.empty()
            for i, chap in enumerate(selected_chaps):
                st.write(f"### Processing `{chap}`")
                logs = []

                def _cb(msg: str):
                    logs.append(msg)
                    log_box.code("\n".join(logs[-18:]))

                res = synthesize_chapter_to_supabase(
                    source=source,
                    novel_id=selected_novel,
                    chapter_file=chap,
                    pause_ms=pause_ms,
                    auto_analyze=auto_analyze,
                    progress_cb=_cb,
                )
                if res.get("success"):
                    st.success(f"Uploaded `{res['mp3_file']}` ({res['lines_count']} lines, {len(res['speakers_used'])} speakers)")
                    st.audio(res["public_url"], format="audio/mp3")
                else:
                    st.error(f"Failed on `{chap}`: {res.get('error')}")
                overall.progress((i + 1) / len(selected_chaps))

        st.divider()
        st.caption("Preview an already-generated MP3 URL from Supabase:")
        preview_chap = st.selectbox("Chapter", chapters, key="preview_chap")
        preview_mp3 = preview_chap.rsplit(".", 1)[0] + ".mp3"
        preview_url = get_audio_public_url(source, selected_novel, preview_mp3)
        st.code(preview_url)
        st.audio(preview_url, format="audio/mp3")
