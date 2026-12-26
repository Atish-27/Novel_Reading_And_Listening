import json
import os
import re
import subprocess
import tempfile
import time
import urllib.request
from typing import Dict, List, Tuple

import numpy as np
import onnxruntime as ort
import soundfile as sf
from google import genai
from google.genai import types
from kokoro_onnx import Kokoro
from pydub import AudioSegment
from supabase import create_client

BUCKET = "novel-studio"
KOKORO_DIR = os.environ.get("KOKORO_CACHE_DIR", os.path.expanduser("~/.cache/kokoro_models"))
KOKORO_MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx"
KOKORO_VOICES_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/voices-v1.0.bin"

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

SB = create_client(SUPABASE_URL, SUPABASE_KEY)
_KOKORO_INSTANCE = None


def get_kokoro() -> Kokoro:
    global _KOKORO_INSTANCE
    if _KOKORO_INSTANCE is not None:
        return _KOKORO_INSTANCE

    os.makedirs(KOKORO_DIR, exist_ok=True)
    model_path = os.path.join(KOKORO_DIR, "kokoro-v1.0.onnx")
    voices_path = os.path.join(KOKORO_DIR, "voices-v1.0.bin")

    if not os.path.exists(model_path):
        print("[*] Downloading kokoro-v1.0.onnx...")
        urllib.request.urlretrieve(KOKORO_MODEL_URL, model_path)
    if not os.path.exists(voices_path):
        print("[*] Downloading voices-v1.0.bin...")
        urllib.request.urlretrieve(KOKORO_VOICES_URL, voices_path)

    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = os.cpu_count() or 4
    session = ort.InferenceSession(model_path, sess_options=sess_opts, providers=["CPUExecutionProvider"])
    _KOKORO_INSTANCE = Kokoro.from_session(session, voices_path)
    print(f"[*] Kokoro-82M ready on {sess_opts.intra_op_num_threads} CPU threads")
    return _KOKORO_INSTANCE


def chapter_sort_key(filename: str) -> int:
    nums = re.findall(r"\d+", filename)
    return int(nums[0]) if nums else 0


def list_chapters(source: str, novel_id: str) -> List[str]:
    items = SB.storage.from_(BUCKET).list(f"chapters/{source}/{novel_id}", {"limit": 1000})
    return sorted([i["name"] for i in items if i.get("name", "").endswith(".txt")], key=chapter_sort_key)


def list_existing_mp3s(source: str, novel_id: str) -> set:
    try:
        items = SB.storage.from_(BUCKET).list(f"audio/{source}/{novel_id}", {"limit": 1000})
        return {i["name"] for i in items if i.get("name", "").endswith(".mp3")}
    except Exception:
        return set()


def download_chapter(source: str, novel_id: str, filename: str) -> str:
    return SB.storage.from_(BUCKET).download(f"chapters/{source}/{novel_id}/{filename}").decode("utf-8")


def upload_mp3(source: str, novel_id: str, chapter_file: str, mp3_bytes: bytes, voice: str, duration_sec: float):
    mp3_name = chapter_file.rsplit(".", 1)[0] + ".mp3"
    path = f"audio/{source}/{novel_id}/{mp3_name}"
    SB.storage.from_(BUCKET).upload(
        path=path,
        file=mp3_bytes,
        file_options={"content-type": "audio/mpeg", "upsert": "true"},
    )
    public_url = SB.storage.from_(BUCKET).get_public_url(path)
    try:
        SB.table("chapter_audio").upsert(
            {
                "source": source,
                "novel_id": novel_id,
                "chapter_file": chapter_file,
                "mp3_file": mp3_name,
                "public_url": public_url,
                "provider": "github_kokoro_82m",
                "voice": voice,
                "duration_sec": round(duration_sec, 2),
                "size_bytes": len(mp3_bytes),
            },
            on_conflict="source,novel_id,chapter_file",
        ).execute()
    except Exception as e:
        print(f"  [!] chapter_audio upsert skipped: {e}")


def _hard_split(text: str, max_chars: int) -> List[str]:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_chars:
        return [text] if text else []
    sents = re.split(r"(?<=[.!?…\"”])\s+", text)
    out, buf = [], ""
    for s in sents:
        if len(buf) + len(s) + 1 <= max_chars:
            buf = f"{buf} {s}".strip()
        else:
            if buf:
                out.append(buf)
            buf = s[:max_chars]
    if buf:
        out.append(buf)
    return out


def prepare_script(chapter_text: str, max_chars: int = 320) -> List[Dict]:
    raw_lines = [l.strip() for l in chapter_text.splitlines() if l.strip() and not l.strip().startswith("===")]
    if not raw_lines:
        return []
    title, body = raw_lines[0], raw_lines[1:]
    client = genai.Client(api_key=GEMINI_API_KEY)

    segments = [{"text": f"{title}.", "pause_ms": 700}]
    for i in range(0, len(body), 40):
        batch = body[i : i + 40]
        prompt = f"""Clean web-novel artifacts and prepare these paragraphs for a captivating single female audiobook narrator.
Rules: Do NOT add any bracketed or XML tags. Optimize punctuation for smooth audiobook pacing. Preserve 100% of the story.
Return ONLY a JSON array: [{{"text": "...", "pause_ms": 300}}]
Paragraphs: {json.dumps(batch, ensure_ascii=False)}"""
        items = None
        for model in ("gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-2.5-flash"):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.3),
                )
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", resp.text.strip())
                items = json.loads(cleaned)
                break
            except Exception:
                time.sleep(2)
        if not items:
            items = [{"text": p, "pause_ms": 320} for p in batch]

        for it in items:
            txt = (it.get("text") or "").strip()
            if not txt or not any(c.isalnum() for c in txt):
                continue
            pause_ms = max(120, min(850, int(it.get("pause_ms", 320))))
            subs = _hard_split(txt, max_chars)
            for idx, sub in enumerate(subs):
                segments.append({"text": sub, "pause_ms": pause_ms if idx == len(subs) - 1 else 140})
    return segments


def synthesize_chapter(source: str, novel_id: str, chapter_file: str, voice: str):
    t0 = time.time()
    kokoro = get_kokoro()
    text = download_chapter(source, novel_id, chapter_file)
    segments = prepare_script(text)
    print(f"[*] {chapter_file}: {len(segments)} segments [voice={voice}]")

    # Kokoro uses af_heart / af_bella / etc.; fallback if a non-Kokoro voice name was queued
    if not voice.startswith(("af_", "am_", "bf_", "bm_")):
        voice = "af_heart"

    with tempfile.TemporaryDirectory() as tmp:
        combined = AudioSegment.silent(duration=250)
        loaded_segs = 0

        for idx, seg in enumerate(segments, 1):
            wav, sr = kokoro.create(seg["text"], voice=voice, speed=1.0, lang="en-us")
            wav = np.nan_to_num(wav, nan=0.0, posinf=0.0, neginf=0.0)
            wav = np.clip(wav, -1.0, 1.0).astype(np.float32)
            seg_path = os.path.join(tmp, f"seg_{idx:05d}.wav")
            sf.write(seg_path, wav, sr, subtype="PCM_16")
            if os.path.getsize(seg_path) > 100:
                combined += AudioSegment.from_wav(seg_path) + AudioSegment.silent(duration=seg["pause_ms"])
                loaded_segs += 1
            if idx % 20 == 0 or idx == len(segments):
                print(f"  -> {idx}/{len(segments)} segments synthesized")

        if loaded_segs == 0:
            raise RuntimeError(f"No audio segments generated for {chapter_file}")

        raw_wav = os.path.join(tmp, "chapter.wav")
        out_mp3 = os.path.join(tmp, "chapter.mp3")
        combined.export(raw_wav, format="wav")
        try:
            subprocess.check_call([
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", raw_wav,
                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                "-ac", "1", "-ar", "24000",
                "-codec:a", "libmp3lame", "-b:a", "128k",
                out_mp3,
            ])
        except subprocess.CalledProcessError:
            print("  [!] loudnorm failed, retrying plain MP3 encode...")
            subprocess.check_call([
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", raw_wav,
                "-ac", "1", "-ar", "24000",
                "-codec:a", "libmp3lame", "-b:a", "128k",
                out_mp3,
            ])
        with open(out_mp3, "rb") as f:
            mp3_bytes = f.read()

    dur = len(combined) / 1000.0
    upload_mp3(source, novel_id, chapter_file, mp3_bytes, voice, dur)
    print(f"[✓] Uploaded {chapter_file} ({dur:.1f}s audio) in {time.time() - t0:.1f}s wall-time")


def main():
    jobs = (
        SB.table("audio_jobs")
        .select("*")
        .eq("status", "pending")
        .order("id")
        .execute()
        .data
        or []
    )
    if not jobs:
        print("No pending jobs in audio_jobs. Exiting.")
        return

    for job in jobs:
        job_id = job["id"]
        SB.table("audio_jobs").update({"status": "running"}).eq("id", job_id).execute()
        try:
            all_chaps = list_chapters(job["source"], job["novel_id"])
            i0 = all_chaps.index(job["start_chapter"])
            i1 = all_chaps.index(job["end_chapter"])
            if i1 < i0:
                i0, i1 = i1, i0
            targets = all_chaps[i0 : i1 + 1]
            existing = list_existing_mp3s(job["source"], job["novel_id"])

            done = 0
            for chap in targets:
                mp3_name = chap.rsplit(".", 1)[0] + ".mp3"
                if job.get("skip_existing") and mp3_name in existing:
                    print(f"[Skip] {mp3_name}")
                    continue
                synthesize_chapter(job["source"], job["novel_id"], chap, job.get("voice") or "af_heart")
                done += 1

            SB.table("audio_jobs").update(
                {"status": "completed", "log": f"Generated {done} chapter(s) via GitHub Actions Kokoro."}
            ).eq("id", job_id).execute()
        except Exception as e:
            SB.table("audio_jobs").update({"status": "failed", "log": str(e)[:500]}).eq("id", job_id).execute()
            raise

    print("All queued jobs complete.")


if __name__ == "__main__":
    main()
