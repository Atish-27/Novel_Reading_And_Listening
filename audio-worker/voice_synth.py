import io
import os
import subprocess
import tempfile
import time
from typing import Callable, Dict, List, Optional
from openai import OpenAI
from pydub import AudioSegment

from script_director import prepare_expressive_script
from storage_client import (
    download_chapter,
    list_chapters,
    list_generated_audios,
    upload_audio,
)

# Single-narrator female voice presets across serverless GPU providers
PROVIDERS = {
    "groq_orpheus": {
        "label": "Groq — Orpheus V1 English (Expressive Storytelling)",
        "base_url": "https://api.groq.com/openai/v1",
        "env_key": "GROQ_API_KEY",
        "model": "canopylabs/orpheus-v1-english",
        "voices": ["autumn", "diana", "hannah"],
        "default_voice": "autumn",
        "response_format": "wav",
        "use_vocal_directions": True,
        "max_chars": 185,  # Groq Orpheus hard limit is 200 chars/request
    },
    "deepinfra_orpheus": {
        "label": "DeepInfra — Orpheus 3B (Expressive Storytelling)",
        "base_url": "https://api.deepinfra.com/v1/openai",
        "env_key": "DEEPINFRA_API_KEY",
        "model": "canopylabs/orpheus-3b-0.1-ft",
        "voices": ["tara", "leah", "jess", "mia"],
        "default_voice": "tara",
        "response_format": "wav",
        "use_vocal_directions": True,
        "max_chars": 380,
    },
    "deepinfra_kokoro": {
        "label": "DeepInfra — Kokoro-82M (Ultra-Fast / Budget)",
        "base_url": "https://api.deepinfra.com/v1/openai",
        "env_key": "DEEPINFRA_API_KEY",
        "model": "hexgrad/Kokoro-82M",
        "voices": ["af_heart", "af_bella", "af_nova", "af_sarah"],
        "default_voice": "af_heart",
        "response_format": "mp3",
        "use_vocal_directions": False,
        "max_chars": 450,
    },
}


def _get_tts_client(provider_id: str) -> OpenAI:
    cfg = PROVIDERS[provider_id]
    api_key = os.getenv(cfg["env_key"], "").strip()
    if not api_key:
        raise ValueError(f"Missing {cfg['env_key']} in environment (.env or Streamlit Secrets).")
    return OpenAI(api_key=api_key, base_url=cfg["base_url"])


def _synthesize_chunk(
    client: OpenAI,
    cfg: Dict,
    text: str,
    voice: str,
    retries: int = 4,
) -> bytes:
    last_err = None
    for attempt in range(retries):
        try:
            resp = client.audio.speech.create(
                model=cfg["model"],
                voice=voice,
                input=text,
                response_format=cfg["response_format"],
            )
            return resp.read()
        except Exception as e:
            last_err = e
            msg = str(e)
            if any(k in msg for k in ("429", "503", "502", "timeout", "rate_limit")):
                wait = min(20, 2 ** (attempt + 1))
                time.sleep(wait)
            else:
                raise
    raise RuntimeError(f"TTS chunk failed after {retries} retries: {last_err}")


def _normalize_mp3_bytes(raw_wav_or_mp3: bytes, in_ext: str = "wav") -> bytes:
    """Loudness-normalizes the stitched audiobook chapter to -16 LUFS and encodes clean 128k MP3."""
    with tempfile.TemporaryDirectory() as tmp:
        in_path = os.path.join(tmp, f"in.{in_ext}")
        out_path = os.path.join(tmp, "out.mp3")
        with open(in_path, "wb") as f:
            f.write(raw_wav_or_mp3)

        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", in_path,
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-codec:a", "libmp3lame", "-b:a", "128k",
            out_path,
        ]
        subprocess.run(cmd, check=True)
        with open(out_path, "rb") as f:
            return f.read()


def synthesize_chapter_to_supabase(
    source: str,
    novel_id: str,
    chapter_file: str,
    provider_id: str = "groq_orpheus",
    voice: Optional[str] = None,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> Dict:
    def log(msg: str):
        print(msg)
        if progress_cb:
            progress_cb(msg)

    cfg = PROVIDERS[provider_id]
    chosen_voice = voice or cfg["default_voice"]

    log(f"[1/3] Downloading {chapter_file} from Supabase...")
    chapter_text = download_chapter(source, novel_id, chapter_file)
    if not chapter_text:
        return {"success": False, "error": f"Chapter not found in Supabase: {chapter_file}"}

    log("[2/3] Formatting expressive storytelling script with Gemini...")
    segments = prepare_expressive_script(
        chapter_text=chapter_text,
        use_vocal_directions=cfg["use_vocal_directions"],
        max_chars_per_chunk=cfg["max_chars"],
    )
    if not segments:
        return {"success": False, "error": "No speakable text found in chapter."}

    log(f"[3/3] Synthesizing {len(segments)} segments via {provider_id} (voice: {chosen_voice})...")
    client = _get_tts_client(provider_id)
    combined = AudioSegment.silent(duration=250)
    fmt = cfg["response_format"]
    failed = 0

    for idx, seg_info in enumerate(segments):
        text = seg_info["text"]
        pause_ms = seg_info.get("pause_ms", 300)
        try:
            audio_bytes = _synthesize_chunk(client, cfg, text, chosen_voice)
            if audio_bytes:
                clip = AudioSegment.from_file(io.BytesIO(audio_bytes), format=fmt)
                combined += clip + AudioSegment.silent(duration=pause_ms)
        except Exception as e:
            failed += 1
            log(f"  [!] Segment {idx + 1}/{len(segments)} failed: {e}")

        if (idx + 1) % 10 == 0 or (idx + 1) == len(segments):
            log(f"  -> Synthesized {idx + 1}/{len(segments)} segments")

    raw_buf = io.BytesIO()
    combined.export(raw_buf, format="wav")
    duration_sec = len(combined) / 1000.0

    log("Normalizing loudness & encoding MP3...")
    mp3_bytes = _normalize_mp3_bytes(raw_buf.getvalue(), in_ext="wav")

    mp3_name = chapter_file.rsplit(".", 1)[0] + ".mp3"
    public_url = upload_audio(
        source=source,
        novel_id=novel_id,
        chapter_file=chapter_file,
        mp3_filename=mp3_name,
        audio_bytes=mp3_bytes,
        provider=provider_id,
        voice=chosen_voice,
        duration_sec=duration_sec,
    )
    log(f"Done! Uploaded -> {mp3_name} ({duration_sec:.1f}s)")

    return {
        "success": True,
        "chapter_file": chapter_file,
        "mp3_file": mp3_name,
        "public_url": public_url,
        "provider": provider_id,
        "voice": chosen_voice,
        "segments_count": len(segments),
        "failed_segments": failed,
        "duration_sec": round(duration_sec, 2),
    }


def synthesize_chapter_range(
    source: str,
    novel_id: str,
    start_chapter: str,
    end_chapter: str,
    provider_id: str = "groq_orpheus",
    voice: Optional[str] = None,
    skip_existing: bool = True,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> List[Dict]:
    all_chaps = list_chapters(source, novel_id)
    if start_chapter not in all_chaps or end_chapter not in all_chaps:
        raise ValueError("Selected start or end chapter not found in Supabase.")

    i_start = all_chaps.index(start_chapter)
    i_end = all_chaps.index(end_chapter)
    if i_end < i_start:
        i_start, i_end = i_end, i_start

    target_chaps = all_chaps[i_start : i_end + 1]
    existing_mp3s = {a["mp3_file"] for a in list_generated_audios(source, novel_id)}

    results: List[Dict] = []
    for chap in target_chaps:
        mp3_name = chap.rsplit(".", 1)[0] + ".mp3"
        if skip_existing and mp3_name in existing_mp3s:
            msg = f"[Skip] Already in Supabase: {mp3_name}"
            if progress_cb:
                progress_cb(msg)
            results.append({"success": True, "skipped": True, "chapter_file": chap, "mp3_file": mp3_name})
            continue

        res = synthesize_chapter_to_supabase(
            source=source,
            novel_id=novel_id,
            chapter_file=chap,
            provider_id=provider_id,
            voice=voice,
            progress_cb=progress_cb,
        )
        results.append(res)
    return results
