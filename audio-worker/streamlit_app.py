import os
import re
import sys

import pandas as pd
import requests
import streamlit as st

WORKER_DIR = os.path.dirname(os.path.abspath(__file__))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

for key in (
    "SUPABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "DEEPINFRA_API_KEY",
    "KAGGLE_USERNAME",
    "KAGGLE_KEY",
    "KAGGLE_USERNAME_2",
    "KAGGLE_KEY_2",
    "GITHUB_TOKEN",
    "GITHUB_BRANCH",
):
    try:
        if key in st.secrets and not os.getenv(key):
            os.environ[key] = str(st.secrets[key])
    except Exception:
        pass

from audio_merger import merge_supabase_audios
from kaggle_launcher import queue_and_wake_kaggle
from storage_client import (
    download_audio_bytes,
    get_supabase,
    list_chapters,
    list_generated_audios,
    list_novels,
)
from voice_synth import PROVIDERS, synthesize_chapter_range

from novel_chapter_extractor import scrape_novel_range

GITHUB_REPO = "Atish-27/Novel_Reading_And_Listening"
GITHUB_WORKFLOW = "kokoro-audio-worker.yml"

KOKORO_VOICES = [
    "af_heart",
    "af_bella",
    "af_nova",
    "af_sarah",
    "af_nicole",
    "af_sky",
    "bf_emma",
]

KAGGLE_ENGINES = {
    "orpheus_3b": {
        "label": "Orpheus 3B (Expressive Storytelling — Dual T4)",
        "voices": ["tara", "leah", "jess", "mia"],
    },
    "kokoro_82m": {
        "label": "Kokoro-82M (Turbo ~10s/ch — Dual T4)",
        "voices": ["af_heart", "af_bella", "af_nova", "af_sarah"],
    },
}


def trigger_github_kokoro_worker() -> tuple[bool, str]:
    token = os.getenv("GITHUB_TOKEN", "")
    branch = os.getenv("GITHUB_BRANCH", "main")
    if not token:
        try:
            token = str(st.secrets.get("GITHUB_TOKEN", ""))
            branch = str(st.secrets.get("GITHUB_BRANCH", branch))
        except Exception:
            pass
    if not token:
        return False, "Missing GITHUB_TOKEN in Streamlit Secrets."

    url = f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/{GITHUB_WORKFLOW}/dispatches"
    resp = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        json={"ref": branch},
        timeout=15,
    )
    if resp.status_code == 204:
        return (
            True,
            f"https://github.com/{GITHUB_REPO}/actions/workflows/{GITHUB_WORKFLOW}",
        )
    return False, f"GitHub API {resp.status_code}: {resp.text}"


def render_audio_jobs_table(title: str = "Live Audio Job Queue"):
    st.divider()
    h1, h2 = st.columns([4, 1])
    with h1:
        st.markdown(f"#### {title}")
    with h2:
        if st.button("🔄 Refresh Jobs"):
            st.rerun()

    try:
        rows = (
            get_supabase()
            .table("audio_jobs")
            .select(
                "id, novel_id, start_chapter, end_chapter, engine, voice, status, log, created_at"
            )
            .order("id", desc=True)
            .limit(15)
            .execute()
            .data
            or []
        )
        if rows:
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        else:
            st.caption("No audio jobs queued yet.")
    except Exception as e:
        st.warning(f"Could not read audio_jobs table: {e}")


st.set_page_config(page_title="Novel Audio Studio", page_icon="🎧", layout="wide")
st.title("🎧 Novel Audio Studio")
st.caption(
    "Expressive single-narrator AI audiobooks powered by Headless GitHub Actions, Kaggle Dual-T4 GPUs & Supabase."
)

with st.sidebar:
    st.header("Library")
    source = st.selectbox("Source", ["novelarrow", "fanmtl"], index=0)
    try:
        novels = list_novels(source)
    except Exception as e:
        st.error(f"Could not connect to Supabase: {e}")
        st.stop()

    if novels:
        selected_novel = st.selectbox("Saved Novels", novels)
    else:
        selected_novel = st.text_input(
            "Novel ID (slug)", value="dd-harem-of-douluo-beauties"
        )

    st.divider()
    st.header("Compute Backend")
    backend_mode = st.radio(
        "Audio Engine",
        [
            "GitHub Actions (Free Headless Kokoro)",
            "Kaggle Dual-T4 GPU (Free 60h/wk)",
            "Cloud API (Groq / DeepInfra)",
        ],
        index=0,
    )

    if backend_mode.startswith("GitHub"):
        voice_choice = st.selectbox(
            "Female Narrator Voice",
            options=KOKORO_VOICES,
            index=0,
        )
    elif backend_mode.startswith("Kaggle"):
        kaggle_engine = st.selectbox(
            "Open-Weight Voice Model",
            options=list(KAGGLE_ENGINES.keys()),
            format_func=lambda k: KAGGLE_ENGINES[k]["label"],
            index=0,
        )
        voice_choice = st.selectbox(
            "Female Narrator Voice",
            options=KAGGLE_ENGINES[kaggle_engine]["voices"],
            index=0,
        )
        u1 = os.getenv("KAGGLE_USERNAME", "Account 1")
        u2 = os.getenv("KAGGLE_USERNAME_2", "Account 2")
        account_slot = st.radio(
            "Kaggle GPU Pool (30h each)",
            options=[1, 2],
            format_func=lambda s: f"Pool {s}: {u1 if s == 1 else u2}",
            index=0,
        )
    else:
        provider_id = st.selectbox(
            "TTS Provider & Model",
            options=list(PROVIDERS.keys()),
            format_func=lambda k: PROVIDERS[k]["label"],
            index=0,
        )
        voice_choice = st.selectbox(
            "Female Narrator Voice",
            options=PROVIDERS[provider_id]["voices"],
            index=0,
        )

    if st.button("🔄 Refresh Supabase"):
        st.rerun()

tab_scrape, tab_generate, tab_library = st.tabs(
    [
        "1. Scrape Chapters",
        "2. Generate Audio (Start → End)",
        "3. Download & Merge Audios",
    ]
)

# ---------- TAB 1: SCRAPE ----------
with tab_scrape:
    st.subheader("Scrape Chapters into Supabase")
    raw_url = st.text_input(
        "Paste any chapter URL (NovelPing / NovelArrow)",
        placeholder="https://novelping.com/book/dd-harem-of-douluo-beauties/chapter-260-...",
    )

    parsed_base, parsed_novel, parsed_slug, parsed_start = (
        "https://novelping.com",
        selected_novel or "",
        "",
        1,
    )
    if raw_url.strip():
        m = re.match(
            r"^(https?://[^/]+)/(?:chapter|book)/([^/]+)/(chapter-[^?#]+)$",
            raw_url.strip(),
            re.IGNORECASE,
        )
        if m:
            parsed_base, parsed_novel, parsed_slug = m.group(1), m.group(2), m.group(3)
            num_m = re.search(r"chapter-(\d+)", parsed_slug)
            if num_m:
                parsed_start = int(num_m.group(1))
        else:
            st.warning(
                "URL did not match expected format: https://<domain>/(book|chapter)/<novel_id>/chapter-<slug>"
            )

    c1, c2, c3 = st.columns(3)
    with c1:
        ext_novel = st.text_input("Novel ID", value=parsed_novel)
    with c2:
        ext_start = st.number_input(
            "Start Chapter #", min_value=1, value=parsed_start, step=1
        )
    with c3:
        ext_end = st.number_input(
            "End Chapter #", min_value=1, value=parsed_start + 5, step=1
        )

    ext_slug = st.text_input("Starting Chapter Slug", value=parsed_slug)
    ext_base = st.text_input("Base Domain URL", value=parsed_base)

    if st.button("📥 Scrape & Upload to Supabase", type="primary"):
        if not ext_novel or not ext_slug:
            st.error("Provide both Novel ID and Starting Chapter Slug.")
        elif ext_end < ext_start:
            st.error("End chapter must be >= Start chapter.")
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

# ---------- TAB 2: GENERATE START -> END ----------
with tab_generate:
    st.subheader(f"Expressive Batch Audio Generator — `{selected_novel}`")
    chapters = list_chapters(source, selected_novel) if selected_novel else []

    if not chapters:
        st.info(
            "No chapters found in Supabase for this novel. Scrape some in Tab 1 first."
        )
    else:
        col1, col2 = st.columns(2)
        with col1:
            start_chap = st.selectbox("Starting Chapter", chapters, index=0)
        with col2:
            start_idx = chapters.index(start_chap)
            end_chap = st.selectbox("Ending Chapter", chapters[start_idx:], index=0)

        skip_existing = st.checkbox(
            "Skip chapters that already have audio in Supabase", value=True
        )
        count = chapters.index(end_chap) - start_idx + 1

        if backend_mode.startswith("GitHub"):
            st.caption(
                f"Queued: **{count} chapter(s)** | Engine: `kokoro_82m` (GitHub Actions Headless CPU) | "
                f"Voice: `{voice_choice}` (safe to close browser tab after triggering)"
            )
            if st.button("🚀 Queue & Trigger GitHub Actions Worker", type="primary"):
                with st.spinner(
                    "Queuing job in Supabase and dispatching GitHub Actions..."
                ):
                    try:
                        inserted = (
                            get_supabase()
                            .table("audio_jobs")
                            .insert(
                                {
                                    "source": source,
                                    "novel_id": selected_novel,
                                    "start_chapter": start_chap,
                                    "end_chapter": end_chap,
                                    "engine": "kokoro_82m",
                                    "voice": voice_choice,
                                    "skip_existing": skip_existing,
                                    "status": "pending",
                                }
                            )
                            .execute()
                            .data
                        )
                        job_id = inserted[0]["id"] if inserted else "?"
                        ok, msg = trigger_github_kokoro_worker()
                        if ok:
                            st.success(
                                f"Job #{job_id} queued & GitHub Actions triggered! You can close this tab."
                            )
                            st.markdown(f"Watch live workflow logs: [{msg}]({msg})")
                        else:
                            st.error(
                                f"Job #{job_id} saved to Supabase, but GitHub trigger failed: {msg}"
                            )
                    except Exception as e:
                        st.error(f"Failed to queue GitHub Actions job: {e}")

            render_audio_jobs_table("Live Headless Audio Job Queue")

        elif backend_mode.startswith("Kaggle"):
            st.caption(
                f"Queued: **{count} chapter(s)** | Engine: `{kaggle_engine}` | "
                f"Voice: `{voice_choice}` | Kaggle Pool: **#{account_slot}** (auto-sleeps when done)"
            )
            if st.button("🚀 Queue & Wake Kaggle Dual-T4", type="primary"):
                with st.spinner("Queuing job in Supabase and waking Kaggle Dual-T4..."):
                    try:
                        out = queue_and_wake_kaggle(
                            source=source,
                            novel_id=selected_novel,
                            start_chapter=start_chap,
                            end_chapter=end_chap,
                            engine=kaggle_engine,
                            voice=voice_choice,
                            skip_existing=skip_existing,
                            account_slot=account_slot,
                        )
                        st.success(
                            f"Job #{out['job_id']} queued & Kaggle Dual-T4 woken up!"
                        )
                        st.markdown(
                            f"Watch live GPU logs: [{out['kaggle_url']}]({out['kaggle_url']})"
                        )
                    except Exception as e:
                        st.error(f"Failed to launch Kaggle worker: {e}")

            render_audio_jobs_table("Live Kaggle Audio Job Queue")

        else:
            st.caption(
                f"Queued: **{count} chapter(s)** | Model: `{PROVIDERS[provider_id]['model']}` | Voice: `{voice_choice}`"
            )
            if st.button("🎙️ Generate via Cloud API & Save to Supabase", type="primary"):
                log_box = st.empty()
                logs = []

                def _cb(msg: str):
                    logs.append(msg)
                    log_box.code("\n".join(logs[-20:]))

                with st.spinner(f"Generating {count} chapter(s)..."):
                    try:
                        results = synthesize_chapter_range(
                            source=source,
                            novel_id=selected_novel,
                            start_chapter=start_chap,
                            end_chapter=end_chap,
                            provider_id=provider_id,
                            voice=voice_choice,
                            skip_existing=skip_existing,
                            progress_cb=_cb,
                        )
                        for r in results:
                            if r.get("skipped"):
                                st.info(f"Skipped existing: `{r['mp3_file']}`")
                            elif r.get("success"):
                                st.success(
                                    f"Saved `{r['mp3_file']}` ({r.get('duration_sec', 0)}s)"
                                )
                                st.audio(r["public_url"], format="audio/mp3")
                            else:
                                st.error(
                                    f"Failed `{r.get('chapter_file')}`: {r.get('error')}"
                                )
                    except Exception as e:
                        st.error(f"Generation error: {e}")

# ---------- TAB 3: DOWNLOAD CHAPTER-WISE OR MERGE EXISTING ----------
with tab_library:
    st.subheader(f"Generated Audio Library — `{selected_novel}`")
    audios = list_generated_audios(source, selected_novel) if selected_novel else []

    if not audios:
        st.info("No generated audio files in Supabase yet for this novel.")
    else:
        mp3_names = [a["mp3_file"] for a in audios]
        st.markdown("#### Option A: Preview & Download Individual Chapter Audio")
        picked = st.selectbox("Select generated chapter MP3", mp3_names)
        picked_info = next(a for a in audios if a["mp3_file"] == picked)

        st.audio(picked_info["public_url"], format="audio/mp3")
        if st.button("⬇️ Prepare Chapter Download"):
            with st.spinner("Fetching MP3 from Supabase..."):
                ch_bytes = download_audio_bytes(source, selected_novel, picked)
            if ch_bytes:
                st.download_button(
                    label=f"Save {picked}",
                    data=ch_bytes,
                    file_name=picked,
                    mime="audio/mpeg",
                    type="primary",
                )
            else:
                st.error("Could not fetch MP3 from Supabase.")

        st.divider()
        st.markdown("#### Option B: Merge Previously Generated Audios & Download")
        m1, m2 = st.columns(2)
        with m1:
            merge_start = st.selectbox(
                "Merge From Chapter", mp3_names, index=0, key="m_start"
            )
        with m2:
            m_start_idx = mp3_names.index(merge_start)
            merge_end = st.selectbox(
                "Merge To Chapter",
                mp3_names[m_start_idx:],
                index=len(mp3_names[m_start_idx:]) - 1,
                key="m_end",
            )

        selected_for_merge = mp3_names[m_start_idx : mp3_names.index(merge_end) + 1]
        gap_sec = st.slider("Pause between chapters (seconds)", 0.5, 3.0, 1.2, 0.1)
        st.caption(
            f"Will merge **{len(selected_for_merge)} existing MP3 file(s)** directly from Supabase without regenerating."
        )

        if st.button("🔗 Merge Selected Chapters", type="primary"):
            log_box = st.empty()
            logs = []

            def _mcb(msg: str):
                logs.append(msg)
                log_box.code("\n".join(logs[-15:]))

            with st.spinner("Merging chapters from Supabase..."):
                try:
                    merged_bytes, merged_name = merge_supabase_audios(
                        source=source,
                        novel_id=selected_novel,
                        mp3_files=selected_for_merge,
                        chapter_gap_sec=gap_sec,
                        progress_cb=_mcb,
                    )
                    st.session_state["merged_audio"] = (merged_bytes, merged_name)
                    st.success(
                        f"Merged {len(selected_for_merge)} chapters -> `{merged_name}`"
                    )
                except Exception as e:
                    st.error(f"Merge failed: {e}")

        if "merged_audio" in st.session_state:
            m_bytes, m_name = st.session_state["merged_audio"]
            st.download_button(
                label=f"⬇️ Download Merged Audiobook ({m_name})",
                data=m_bytes,
                file_name=m_name,
                mime="audio/mpeg",
                type="primary",
            )
