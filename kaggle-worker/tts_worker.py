import io
import json
import multiprocessing as mp
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Dict, List, Tuple

# 1. Install lightweight runtime dependencies on Kaggle boot
subprocess.check_call([
    sys.executable, "-m", "pip", "install", "-q",
    "supabase", "google-genai", "snac", "pydub", "soundfile", "kokoro>=0.9.4",
])

import numpy as np
import soundfile as sf
import torch
from google import genai
from google.genai import types
from pydub import AudioSegment
from supabase import create_client

BUCKET = "novel-studio"
ORPHEUS_MODEL = "unsloth/orpheus-3b-0.1-ft"


# ---------- Secrets & Supabase ----------

def load_secrets() -> Dict[str, str]:
    candidates = [
        "/kaggle/input/novel-studio-secrets/secrets.json",
        "/kaggle/input/datasets/novel-studio-secrets/secrets.json",
    ]
    for root, _, files in os.walk("/kaggle/input"):
        if "secrets.json" in files:
            candidates.insert(0, os.path.join(root, "secrets.json"))

    for path in candidates:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)

    # Fallback to Kaggle UI Secrets if run interactively
    from kaggle_secrets import UserSecretsClient
    usc = UserSecretsClient()
    return {
        "SUPABASE_URL": usc.get_secret("SUPABASE_URL"),
        "SUPABASE_SERVICE_ROLE_KEY": usc.get_secret("SUPABASE_SERVICE_ROLE_KEY"),
        "GEMINI_API_KEY": usc.get_secret("GEMINI_API_KEY"),
    }


SECRETS = load_secrets()
os.environ.update(SECRETS)
SB = create_client(SECRETS["SUPABASE_URL"], SECRETS["SUPABASE_SERVICE_ROLE_KEY"])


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


def upload_mp3(source: str, novel_id: str, chapter_file: str, mp3_bytes: bytes, engine: str, voice: str, duration_sec: float):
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
                "provider": f"kaggle_{engine}",
                "voice": voice,
                "duration_sec": round(duration_sec, 2),
                "size_bytes": len(mp3_bytes),
            },
            on_conflict="source,novel_id,chapter_file",
        ).execute()
    except Exception as e:
        print(f"  [!] chapter_audio upsert skipped: {e}")


# ---------- Gemini Script Director ----------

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


def prepare_script(chapter_text: str, use_tags: bool, max_chars: int = 320) -> List[Dict]:
    raw_lines = [l.strip() for l in chapter_text.splitlines() if l.strip() and not l.strip().startswith("===")]
    if not raw_lines:
        return []
    title, body = raw_lines[0], raw_lines[1:]
    client = genai.Client(api_key=SECRETS["GEMINI_API_KEY"])

    tag_rule = (
        "Add subtle Orpheus inline cues (<sigh>, <chuckle>, <gasp>, <laugh>, <yawn>) ONLY at strong emotional beats (max 15% of lines)."
        if use_tags
        else "Do NOT add any bracketed or XML tags. Optimize punctuation for smooth audiobook pacing."
    )

    segments = [{"text": f"{title}.", "pause_ms": 700}]
    for i in range(0, len(body), 40):
        batch = body[i : i + 40]
        prompt = f"""Clean web-novel artifacts and prepare these paragraphs for a captivating single female audiobook narrator.
Rules: {tag_rule} Preserve 100% of the story.
Return ONLY a JSON array: [{{"text": "...", "pause_ms": 300}}]
Paragraphs: {json.dumps(batch, ensure_ascii=False)}"""
        items = None
        for model in ("gemini-3.5-flash-lite", "gemini-2.5-flash"):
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


# ---------- Dual-T4 GPU Worker Process ----------

def _snac_decode(snac_model, code_list: List[int], device: str) -> np.ndarray:
    num_frames = len(code_list) // 7
    if num_frames == 0:
        return np.zeros(0, dtype=np.float32)
    l0, l1, l2 = [], [], []
    for i in range(num_frames):
        base = 7 * i
        l0.append(code_list[base])
        l1.append(code_list[base + 1] - 4096)
        l2.append(code_list[base + 2] - 8192)
        l2.append(code_list[base + 3] - 12288)
        l1.append(code_list[base + 4] - 16384)
        l2.append(code_list[base + 5] - 20480)
        l2.append(code_list[base + 6] - 24576)

    codes = [
        torch.tensor(l0, dtype=torch.long, device=device).unsqueeze(0).clamp(0, 4095),
        torch.tensor(l1, dtype=torch.long, device=device).unsqueeze(0).clamp(0, 4095),
        torch.tensor(l2, dtype=torch.long, device=device).unsqueeze(0).clamp(0, 4095),
    ]
    with torch.inference_mode():
        audio = snac_model.decode(codes)
    return audio.squeeze().float().cpu().numpy()


def gpu_worker(gpu_id: int, engine: str, voice: str, indexed_segments: List[Tuple[int, str]], out_dir: str):
    device = f"cuda:{gpu_id}"
    torch.cuda.set_device(gpu_id)
    print(f"[GPU {gpu_id}] Loading {engine} on {torch.cuda.get_device_name(gpu_id)}...")

    if engine == "kokoro_82m":
        from kokoro import KPipeline
        pipe = KPipeline(lang_code="a", device=device)
        for idx, text in indexed_segments:
            wavs = [audio for _, _, audio in pipe(text, voice=voice, speed=1.0)]
            wav = np.concatenate(wavs) if wavs else np.zeros(2400, dtype=np.float32)
            sf.write(os.path.join(out_dir, f"seg_{idx:05d}.wav"), wav, 24000)
        return

    # Default: Orpheus 3B FP16 on Tesla T4
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from snac import SNAC

    tokenizer = AutoTokenizer.from_pretrained(ORPHEUS_MODEL)
    model = AutoModelForCausalLM.from_pretrained(
        ORPHEUS_MODEL,
        torch_dtype=torch.float16,
        attn_implementation="sdpa",
    ).to(device).eval()
    snac_model = SNAC.from_pretrained("hubertsiuzdak/snac_24khz").to(device).eval()

    start_tok = torch.tensor([[128259]], dtype=torch.long, device=device)
    end_toks = torch.tensor([[128009, 128260]], dtype=torch.long, device=device)

    for count, (idx, text) in enumerate(indexed_segments, 1):
        prompt = f"{voice}: {text}"
        ids = tokenizer(prompt, return_tensors="pt").input_ids.to(device)
        input_ids = torch.cat([start_tok, ids, end_toks], dim=1)

        with torch.inference_mode():
            gen = model.generate(
                input_ids=input_ids,
                max_new_tokens=1400,
                do_sample=True,
                temperature=0.6,
                top_p=0.95,
                repetition_penalty=1.1,
                eos_token_id=128258,
                use_cache=True,
            )

        new_tokens = gen[0, input_ids.shape[1] :].tolist()
        if 128257 in new_tokens:
            new_tokens = new_tokens[new_tokens.index(128257) + 1 :]
        if 128258 in new_tokens:
            new_tokens = new_tokens[: new_tokens.index(128258)]

        code_list = [t - 128266 for t in new_tokens if t >= 128266]
        wav = _snac_decode(snac_model, code_list, device)
        sf.write(os.path.join(out_dir, f"seg_{idx:05d}.wav"), wav, 24000)

        if count % 10 == 0 or count == len(indexed_segments):
            print(f"[GPU {gpu_id}] Synthesized {count}/{len(indexed_segments)} segments")


def synthesize_chapter_dual_gpu(source: str, novel_id: str, chapter_file: str, engine: str, voice: str):
    t0 = time.time()
    text = download_chapter(source, novel_id, chapter_file)
    segments = prepare_script(text, use_tags=(engine == "orpheus_3b"))
    num_gpus = max(1, torch.cuda.device_count())
    print(f"[*] {chapter_file}: {len(segments)} segments across {num_gpus} GPU(s)")

    with tempfile.TemporaryDirectory() as tmp:
        shards = [[] for _ in range(num_gpus)]
        for idx, seg in enumerate(segments):
            shards[idx % num_gpus].append((idx, seg["text"]))

        ctx = mp.get_context("spawn")
        procs = []
        for gpu_id in range(num_gpus):
            if shards[gpu_id]:
                p = ctx.Process(target=gpu_worker, args=(gpu_id, engine, voice, shards[gpu_id], tmp))
                p.start()
                procs.append(p)
        for p in procs:
            p.join()

        combined = AudioSegment.silent(duration=250)
        for idx, seg in enumerate(segments):
            wav_path = os.path.join(tmp, f"seg_{idx:05d}.wav")
            if os.path.exists(wav_path) and os.path.getsize(wav_path) > 100:
                combined += AudioSegment.from_wav(wav_path) + AudioSegment.silent(duration=seg["pause_ms"])

        raw_wav = os.path.join(tmp, "chapter.wav")
        out_mp3 = os.path.join(tmp, "chapter.mp3")
        combined.export(raw_wav, format="wav")
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", raw_wav,
                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                "-codec:a", "libmp3lame", "-b:a", "128k",
                out_mp3,
            ],
            check=True,
        )
        with open(out_mp3, "rb") as f:
            mp3_bytes = f.read()

    dur = len(combined) / 1000.0
    upload_mp3(source, novel_id, chapter_file, mp3_bytes, engine, voice, dur)
    print(f"[✓] Uploaded {chapter_file} ({dur:.1f}s audio) in {time.time() - t0:.1f}s wall-time")


# ---------- Drain Queue & Auto-Sleep ----------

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
        print("No pending jobs in audio_jobs. Exiting immediately to save GPU quota.")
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
                synthesize_chapter_dual_gpu(
                    job["source"], job["novel_id"], chap, job["engine"], job["voice"]
                )
                done += 1

            SB.table("audio_jobs").update(
                {"status": "completed", "log": f"Generated {done} chapter(s)."}
            ).eq("id", job_id).execute()
        except Exception as e:
            SB.table("audio_jobs").update({"status": "failed", "log": str(e)[:500]}).eq("id", job_id).execute()
            raise

    print("All queued jobs complete. Shutting down Kaggle GPU session.")


if __name__ == "__main__":
    main()
