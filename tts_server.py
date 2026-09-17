import asyncio
import io
import logging
import os
import re
import edge_tts
from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
from novel_chapter_extractor import scrape_novel_range, scrape_fanmtl_range

log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)

app = Flask(__name__)
CORS(app)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
NOVEL_FOLDERS_ROOT = os.path.join(BASE_DIR, "novel_folders")
FAN_FOLDERS_ROOT = os.path.join(BASE_DIR, "fan_folders")

os.makedirs(NOVEL_FOLDERS_ROOT, exist_ok=True)
os.makedirs(FAN_FOLDERS_ROOT, exist_ok=True)

def resolve_novel_path(novel_id: str, source: str = "") -> str:
    """Finds target folder matching source, or detects which folder exists."""
    if source == "fanmtl":
        return os.path.join(FAN_FOLDERS_ROOT, novel_id)
    if source == "novelarrow":
        return os.path.join(NOVEL_FOLDERS_ROOT, novel_id)

    fan_path = os.path.join(FAN_FOLDERS_ROOT, novel_id)
    if os.path.isdir(fan_path):
        return fan_path
    return os.path.join(NOVEL_FOLDERS_ROOT, novel_id)

async def generate_speech(text: str, voice: str) -> bytes:
    communicate = edge_tts.Communicate(text, voice)
    audio_data = bytearray()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio_data.extend(chunk["data"])
    return bytes(audio_data)

@app.route("/synthesize", methods=["POST"])
def synthesize():
    data = request.json or {}
    text = data.get("text", "").strip()
    voice = data.get("voice", "en-US-JennyNeural")
    if not text:
        return ("Empty text", 400)

    audio_bytes = asyncio.run(generate_speech(text, voice))
    return send_file(io.BytesIO(audio_bytes), mimetype="audio/mp3", as_attachment=False)

@app.route("/api/list_novels", methods=["GET"])
def list_novels():
    """Returns all downloaded novels stored in novel_folders and fan_folders."""
    novelarrow_folders = []
    if os.path.isdir(NOVEL_FOLDERS_ROOT):
        novelarrow_folders = [
            d for d in os.listdir(NOVEL_FOLDERS_ROOT)
            if os.path.isdir(os.path.join(NOVEL_FOLDERS_ROOT, d))
        ]

    fanmtl_folders = []
    if os.path.isdir(FAN_FOLDERS_ROOT):
        fanmtl_folders = [
            d for d in os.listdir(FAN_FOLDERS_ROOT)
            if os.path.isdir(os.path.join(FAN_FOLDERS_ROOT, d))
        ]

    return jsonify({
        "novelarrow": sorted(novelarrow_folders),
        "fanmtl": sorted(fanmtl_folders)
    })

@app.route("/api/check_chapter", methods=["POST"])
def check_chapter():
    data = request.json or {}
    novel_id = data.get("novel_id", "").strip()
    chapter_name = data.get("chapter_name", "").strip()
    source = data.get("source", "").strip()

    novel_dir = resolve_novel_path(novel_id, source)
    if not os.path.isdir(novel_dir):
        return jsonify({"folder_found": False, "chapter_found": False})

    files = [f for f in os.listdir(novel_dir) if f.endswith(".txt")]
    target_filename = f"{chapter_name}.txt"

    def get_sort_key(name):
        nums = re.findall(r"\d+", name)
        return int(nums[0]) if nums else 0

    sorted_files = sorted(files, key=get_sort_key)
    chapter_found = target_filename in files

    return jsonify({
        "folder_found": True,
        "chapter_found": chapter_found,
        "target_chapter": target_filename if chapter_found else None,
        "chapters": sorted_files
    })

@app.route("/api/load_chapter", methods=["POST"])
def load_chapter():
    data = request.json or {}
    novel_id = data.get("novel_id", "").strip()
    chapter_file = data.get("chapter_file", "").strip()
    source = data.get("source", "").strip()

    novel_dir = resolve_novel_path(novel_id, source)
    file_path = os.path.join(novel_dir, chapter_file)
    if not os.path.exists(file_path):
        return jsonify({"error": "File not found"}), 404

    with open(file_path, "r", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]

    title = lines[0] if lines else chapter_file.replace(".txt", "")
    content_lines = [l for l in lines[1:] if not l.startswith("===")]

    return jsonify({"title": title, "lines": content_lines})

@app.route("/api/extract", methods=["POST"])
def extract_chapters():
    data = request.json or {}
    source = data.get("source", "novelarrow").strip()
    novel_id = data.get("novel_id", "").strip()
    start_slug = data.get("start_slug", "").strip()
    start_num = int(data.get("start_num", 0))
    end_num = int(data.get("end_num", 0))

    if not novel_id or start_num <= 0 or end_num < start_num:
        return jsonify({"success": False, "error": "Invalid extraction parameters"}), 400

    if source == "fanmtl":
        result = scrape_fanmtl_range(novel_id, start_num, end_num)
    else:
        result = scrape_novel_range(novel_id, start_slug, start_num, end_num)

    return jsonify(result)

if __name__ == "__main__":
    print("[*] Server running on http://localhost:5005 (TTS & Novel API)...")
    app.run(port=5005)