import os
import re
from typing import Dict, List, Optional
from dotenv import load_dotenv
from supabase import create_client, Client

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

BUCKET_NAME = "novel-studio"


def get_supabase() -> Client:
    url = os.getenv("SUPABASE_URL", "").strip()
    key = (
        os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        or os.getenv("SUPABASE_ANON_KEY")
        or ""
    ).strip()
    if not url or not key:
        raise ValueError("Missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY in environment.")
    return create_client(url, key)


def chapter_sort_key(filename: str) -> int:
    nums = re.findall(r"\d+", filename)
    return int(nums[0]) if nums else 0


# ---------- Chapters (.txt) ----------

def upload_chapter(source: str, novel_id: str, filename: str, text_content: str) -> str:
    sb = get_supabase()
    path = f"chapters/{source}/{novel_id}/{filename}"
    sb.storage.from_(BUCKET_NAME).upload(
        path=path,
        file=text_content.encode("utf-8"),
        file_options={"content-type": "text/plain; charset=utf-8", "upsert": "true"},
    )
    return path


def download_chapter(source: str, novel_id: str, filename: str) -> Optional[str]:
    sb = get_supabase()
    path = f"chapters/{source}/{novel_id}/{filename}"
    try:
        return sb.storage.from_(BUCKET_NAME).download(path).decode("utf-8")
    except Exception:
        return None


def list_chapters(source: str, novel_id: str) -> List[str]:
    sb = get_supabase()
    folder = f"chapters/{source}/{novel_id}"
    try:
        items = sb.storage.from_(BUCKET_NAME).list(folder, {"limit": 1000})
        files = [i["name"] for i in items if i.get("name", "").endswith(".txt")]
        return sorted(files, key=chapter_sort_key)
    except Exception:
        return []


def list_novels(source: str) -> List[str]:
    sb = get_supabase()
    folder = f"chapters/{source}"
    try:
        items = sb.storage.from_(BUCKET_NAME).list(folder, {"limit": 500})
        return sorted([i["name"] for i in items if i.get("name")])
    except Exception:
        return []


# ---------- Audio (.mp3) & chapter_audio Table ----------

def upload_audio(
    source: str,
    novel_id: str,
    chapter_file: str,
    mp3_filename: str,
    audio_bytes: bytes,
    provider: str = "groq_orpheus",
    voice: str = "autumn",
    duration_sec: Optional[float] = None,
) -> str:
    sb = get_supabase()
    path = f"audio/{source}/{novel_id}/{mp3_filename}"
    sb.storage.from_(BUCKET_NAME).upload(
        path=path,
        file=audio_bytes,
        file_options={"content-type": "audio/mpeg", "upsert": "true"},
    )
    public_url = sb.storage.from_(BUCKET_NAME).get_public_url(path)

    # Record metadata in Postgres (safe fallback if table not yet created)
    try:
        sb.table("chapter_audio").upsert(
            {
                "source": source,
                "novel_id": novel_id,
                "chapter_file": chapter_file,
                "mp3_file": mp3_filename,
                "public_url": public_url,
                "provider": provider,
                "voice": voice,
                "duration_sec": round(duration_sec, 2) if duration_sec else None,
                "size_bytes": len(audio_bytes),
            },
            on_conflict="source,novel_id,chapter_file",
        ).execute()
    except Exception:
        pass

    return public_url


def download_audio_bytes(source: str, novel_id: str, mp3_filename: str) -> Optional[bytes]:
    sb = get_supabase()
    path = f"audio/{source}/{novel_id}/{mp3_filename}"
    try:
        return sb.storage.from_(BUCKET_NAME).download(path)
    except Exception:
        return None


def list_generated_audios(source: str, novel_id: str) -> List[Dict]:
    """
    Returns sorted list of generated MP3s for a novel from Supabase Storage,
    enriched with metadata from chapter_audio when available.
    """
    sb = get_supabase()
    folder = f"audio/{source}/{novel_id}"
    try:
        items = sb.storage.from_(BUCKET_NAME).list(folder, {"limit": 1000})
        mp3_files = sorted(
            [i["name"] for i in items if i.get("name", "").endswith(".mp3")],
            key=chapter_sort_key,
        )
    except Exception:
        mp3_files = []

    meta_by_mp3: Dict[str, Dict] = {}
    try:
        res = (
            sb.table("chapter_audio")
            .select("*")
            .eq("source", source)
            .eq("novel_id", novel_id)
            .execute()
        )
        for row in res.data or []:
            meta_by_mp3[row["mp3_file"]] = row
    except Exception:
        pass

    results = []
    for mp3 in mp3_files:
        row = meta_by_mp3.get(mp3, {})
        results.append(
            {
                "mp3_file": mp3,
                "chapter_file": row.get("chapter_file") or mp3.rsplit(".", 1)[0] + ".txt",
                "public_url": row.get("public_url") or get_audio_public_url(source, novel_id, mp3),
                "provider": row.get("provider", "unknown"),
                "voice": row.get("voice", "autumn"),
                "duration_sec": row.get("duration_sec"),
                "size_bytes": row.get("size_bytes"),
            }
        )
    return results


def get_audio_public_url(source: str, novel_id: str, mp3_filename: str) -> str:
    sb = get_supabase()
    path = f"audio/{source}/{novel_id}/{mp3_filename}"
    return sb.storage.from_(BUCKET_NAME).get_public_url(path)


# ---------- Reading Progress (Single Flag per Novel) ----------

def get_reading_progress(novel_id: str) -> Optional[Dict]:
    sb = get_supabase()
    res = sb.table("reading_progress").select("*").eq("novel_id", novel_id).execute()
    return res.data[0] if res.data else None


def save_reading_progress(novel_id: str, source: str, chapter_file: str, line_idx: int = 0) -> None:
    sb = get_supabase()
    sb.table("reading_progress").upsert(
        {
            "novel_id": novel_id,
            "source": source,
            "chapter_file": chapter_file,
            "line_idx": line_idx,
        }
    ).execute()
