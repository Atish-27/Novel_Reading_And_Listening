import asyncio
import io
from typing import Callable, Dict, List, Optional
import edge_tts
from pydub import AudioSegment

from storage_client import (
    download_chapter,
    load_character_profiles,
    upload_audio,
)
from character_analyzer import (
    DEFAULT_NARRATOR,
    analyze_characters_context,
    tag_chapter_speakers,
)


async def _tts_line_bytes(text: str, voice: str, rate: str = "+0%", pitch: str = "+0Hz") -> bytes:
    """Synthesizes a single line of text into MP3 bytes using edge-tts."""
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch=pitch)
    buf = bytearray()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            buf.extend(chunk["data"])
    return bytes(buf)


def synthesize_chapter_to_supabase(
    source: str,
    novel_id: str,
    chapter_file: str,
    pause_ms: int = 320,
    auto_analyze: bool = True,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> Dict:
    """
    Downloads a chapter from Supabase, tags speakers using Gemini + character_profiles.json,
    synthesizes multi-voice audio via edge-tts, stitches into one MP3, and uploads to Supabase.
    """
    def log(msg: str):
        print(msg)
        if progress_cb:
            progress_cb(msg)

    log(f"[1/4] Downloading {chapter_file} from Supabase...")
    chapter_text = download_chapter(source, novel_id, chapter_file)
    if not chapter_text:
        return {"success": False, "error": f"Chapter not found in Supabase: {chapter_file}"}

    profiles = load_character_profiles(source, novel_id)
    if auto_analyze or not profiles:
        log("[2/4] Updating character profiles (-10/+10 context window)...")
        profiles = analyze_characters_context(source, novel_id, chapter_file, window=10)
    else:
        log("[2/4] Using existing character_profiles.json...")

    if "Narrator" not in profiles:
        profiles["Narrator"] = DEFAULT_NARRATOR

    log("[3/4] Tagging dialogue speakers...")
    tagged_lines: List[Dict[str, str]] = tag_chapter_speakers(chapter_text, profiles)
    if not tagged_lines:
        return {"success": False, "error": "No lines returned by speaker tagger."}

    log(f"[4/4] Synthesizing {len(tagged_lines)} lines with multi-voice edge-tts...")
    combined = AudioSegment.silent(duration=250)
    pause = AudioSegment.silent(duration=pause_ms)

    async def _build_all():
        nonlocal combined
        for idx, item in enumerate(tagged_lines):
            text = (item.get("text") or "").strip()
            if not text or not any(c.isalnum() for c in text):
                continue

            speaker = item.get("speaker", "Narrator")
            prof = profiles.get(speaker, profiles["Narrator"])
            voice = prof.get("voice", DEFAULT_NARRATOR["voice"])
            rate = prof.get("rate", "+0%")
            pitch = prof.get("pitch", "+0Hz")

            try:
                mp3_bytes = await _tts_line_bytes(text, voice=voice, rate=rate, pitch=pitch)
                if mp3_bytes:
                    seg = AudioSegment.from_file(io.BytesIO(mp3_bytes), format="mp3")
                    combined += seg + pause
            except Exception as e:
                log(f"  [!] Line {idx+1} ({speaker}) failed: {e}")

            if (idx + 1) % 10 == 0 or (idx + 1) == len(tagged_lines):
                log(f"  -> Synthesized {idx+1}/{len(tagged_lines)} lines")

    asyncio.run(_build_all())

    out_buf = io.BytesIO()
    combined.export(out_buf, format="mp3", bitrate="128k")
    mp3_name = chapter_file.rsplit(".", 1)[0] + ".mp3"
    public_url = upload_audio(source, novel_id, mp3_name, out_buf.getvalue())
    log(f"Done! Uploaded -> {mp3_name}")

    return {
        "success": True,
        "chapter_file": chapter_file,
        "mp3_file": mp3_name,
        "public_url": public_url,
        "lines_count": len(tagged_lines),
        "speakers_used": sorted({item.get("speaker", "Narrator") for item in tagged_lines}),
    }
