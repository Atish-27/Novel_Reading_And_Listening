import io
import os
import sys
from typing import List, Optional
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

WORKER_DIR = os.path.dirname(os.path.abspath(__file__))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)

from audio_merger import merge_supabase_audios
from storage_client import list_generated_audios
from voice_synth import synthesize_chapter_range

app = FastAPI(title="Novel Audio Worker API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class GenerateRangeRequest(BaseModel):
    source: str = "novelarrow"
    novel_id: str
    start_chapter: str
    end_chapter: str
    provider_id: str = "groq_orpheus"
    voice: Optional[str] = None
    skip_existing: bool = True


class MergeRequest(BaseModel):
    source: str = "novelarrow"
    novel_id: str
    mp3_files: List[str]
    chapter_gap_sec: float = 1.2


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/audios/{source}/{novel_id}")
def get_audios(source: str, novel_id: str):
    return {"audios": list_generated_audios(source, novel_id)}


@app.post("/api/generate")
def generate_range(req: GenerateRangeRequest):
    try:
        results = synthesize_chapter_range(
            source=req.source,
            novel_id=req.novel_id,
            start_chapter=req.start_chapter,
            end_chapter=req.end_chapter,
            provider_id=req.provider_id,
            voice=req.voice,
            skip_existing=req.skip_existing,
        )
        return {"success": True, "results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/merge")
def merge_audios(req: MergeRequest):
    try:
        merged_bytes, filename = merge_supabase_audios(
            source=req.source,
            novel_id=req.novel_id,
            mp3_files=req.mp3_files,
            chapter_gap_sec=req.chapter_gap_sec,
        )
        return StreamingResponse(
            io.BytesIO(merged_bytes),
            media_type="audio/mpeg",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
