import json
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


def _chapter_sort_key(filename: str) -> int:
    nums = re.findall(r"\d+", filename)
    return int(nums[0]) if nums else 0


# ---------- Chapters (.txt) ----------

def upload_chapter(source: str, novel_id: str, filename: str, text_content: str) -> str:
    """Uploads a chapter .txt file to Supabase Storage (overwrites if exists)."""
    sb = get_supabase()
    path = f"chapters/{source}/{novel_id}/{filename}"
    data = text_content.encode("utf-8")
    sb.storage.from_(BUCKET_NAME).upload(
        path=path,
        file=data,
        file_options={"content-type": "text/plain; charset=utf-8", "upsert": "true"},
    )
    return path


def download_chapter(source: str, novel_id: str, filename: str) -> Optional[str]:
    sb = get_supabase()
    path = f"chapters/{source}/{novel_id}/{filename}"
    try:
        res = sb.storage.from_(BUCKET_NAME).download(path)
        return res.decode("utf-8")
    except Exception:
        return None


def list_chapters(source: str, novel_id: str) -> List[str]:
    sb = get_supabase()
    folder = f"chapters/{source}/{novel_id}"
    try:
        items = sb.storage.from_(BUCKET_NAME).list(folder)
        files = [i["name"] for i in items if i.get("name", "").endswith(".txt")]
        return sorted(files, key=_chapter_sort_key)
    except Exception:
        return []


def list_novels(source: str) -> List[str]:
    sb = get_supabase()
    folder = f"chapters/{source}"
    try:
        items = sb.storage.from_(BUCKET_NAME).list(folder)
        return sorted([i["name"] for i in items if i.get("name")])
    except Exception:
        return []


# ---------- Audio (.mp3) ----------

def upload_audio(source: str, novel_id: str, mp3_filename: str, audio_bytes: bytes) -> str:
    sb = get_supabase()
    path = f"audio/{source}/{novel_id}/{mp3_filename}"
    sb.storage.from_(BUCKET_NAME).upload(
        path=path,
        file=audio_bytes,
        file_options={"content-type": "audio/mpeg", "upsert": "true"},
    )
    return sb.storage.from_(BUCKET_NAME).get_public_url(path)


def get_audio_public_url(source: str, novel_id: str, mp3_filename: str) -> str:
    sb = get_supabase()
    path = f"audio/{source}/{novel_id}/{mp3_filename}"
    return sb.storage.from_(BUCKET_NAME).get_public_url(path)


# ---------- Character Profiles (JSON) ----------

def load_character_profiles(source: str, novel_id: str) -> Dict:
    sb = get_supabase()
    path = f"profiles/{source}/{novel_id}/character_profiles.json"
    try:
        raw = sb.storage.from_(BUCKET_NAME).download(path)
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


def save_character_profiles(source: str, novel_id: str, profiles: Dict) -> str:
    sb = get_supabase()
    path = f"profiles/{source}/{novel_id}/character_profiles.json"
    data = json.dumps(profiles, indent=2, ensure_ascii=False).encode("utf-8")
    sb.storage.from_(BUCKET_NAME).upload(
        path=path,
        file=data,
        file_options={"content-type": "application/json", "upsert": "true"},
    )
    return path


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
