import asyncio
import io
import json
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
PROGRESS_FILE = os.path.join(BASE_DIR, "reading_progress.json")
BGM_FOLDERS_ROOT = os.path.join(BASE_DIR, "bgm_folder")

os.makedirs(BGM_FOLDERS_ROOT, exist_ok=True)
os.makedirs(NOVEL_FOLDERS_ROOT, exist_ok=True)
os.makedirs(FAN_FOLDERS_ROOT, exist_ok=True)

def load_progress_data() -> dict:
    if os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_progress_data(data: dict):
    try:
        with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[!] Error saving progress: {e}")

def resolve_novel_path(novel_id: str, source: str = "") -> str:
    if source == "fanmtl":
        return os.path.join(FAN_FOLDERS_ROOT, novel_id)
    if source == "novelarrow":
        return os.path.join(NOVEL_FOLDERS_ROOT, novel_id)

    fan_path = os.path.join(FAN_FOLDERS_ROOT, novel_id)
    if os.path.isdir(fan_path):
        return fan_path
    return os.path.join(NOVEL_FOLDERS_ROOT, novel_id)

def convert_speed_to_edge_rate(speed: float) -> str:
    """Converts multiplier speed (0.05x to 2.00x) to Edge-TTS rate string (-95% to +100%)."""
    clamped_speed = max(0.05, min(2.00, float(speed)))
    pct = int(round((clamped_speed - 1.0) * 100))
    return f"{'+' if pct >= 0 else ''}{pct}%"

async def generate_speech(text: str, voice: str, rate: str = "+0%") -> bytes:
    communicate = edge_tts.Communicate(text, voice, rate=rate)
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
    speed = data.get("speed", 1.00)

    if not text:
        return ("Empty text", 400)

    rate_str = convert_speed_to_edge_rate(speed)
    audio_bytes = asyncio.run(generate_speech(text, voice, rate=rate_str))
    return send_file(io.BytesIO(audio_bytes), mimetype="audio/mp3", as_attachment=False)

@app.route("/api/list_novels", methods=["GET"])
def list_novels():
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
        return int(nums[-1]) if nums else 0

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

@app.route("/api/progress", methods=["GET", "POST"])
def handle_progress():
    progress_records = load_progress_data()

    if request.method == "POST":
        data = request.json or {}
        novel_id = data.get("novel_id", "").strip()
        source = data.get("source", "").strip()
        chapter_file = data.get("chapter_file", "").strip()
        line_idx = data.get("line_idx", 0)

        if not novel_id:
            return jsonify({"success": False, "error": "Missing novel_id"}), 400

        key = f"{source}:{novel_id}" if source else novel_id
        progress_records[key] = {
            "chapter_file": chapter_file,
            "line_idx": int(line_idx)
        }
        save_progress_data(progress_records)
        return jsonify({"success": True, "saved": progress_records[key]})

    novel_id = request.args.get("novel_id", "").strip()
    source = request.args.get("source", "").strip()
    key = f"{source}:{novel_id}" if source else novel_id

    entry = progress_records.get(key) or progress_records.get(novel_id)
    return jsonify({"found": bool(entry), "progress": entry})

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

@app.route("/api/list_bgms", methods=["GET"])
def list_bgms():
    """Scans bgm_folder for categories and audio files."""
    catalog = {}
    if os.path.isdir(BGM_FOLDERS_ROOT):
        for entry in sorted(os.listdir(BGM_FOLDERS_ROOT)):
            subfolder_path = os.path.join(BGM_FOLDERS_ROOT, entry)
            if os.path.isdir(subfolder_path):
                audio_files = [
                    f for f in sorted(os.listdir(subfolder_path))
                    if f.lower().endswith((".mp3", ".wav", ".ogg", ".m4a"))
                ]
                if audio_files:
                    catalog[entry] = audio_files
    return jsonify(catalog)

@app.route("/api/bgm_track", methods=["GET"])
def get_bgm_track():
    """Streams the requested BGM file with auto-detected MIME type."""
    category = request.args.get("category", "").strip()
    filename = request.args.get("filename", "").strip()

    target_path = os.path.abspath(os.path.join(BGM_FOLDERS_ROOT, category, filename))
    if not target_path.startswith(os.path.abspath(BGM_FOLDERS_ROOT)) or not os.path.isfile(target_path):
        return ("BGM track not found", 404)

    # Omitting explicit mimetype lets Flask deduce the correct type (.mp3, .ogg, .wav, etc.)
    return send_file(target_path)

if __name__ == "__main__":
    print("[*] Server running on http://localhost:5005 (TTS & Novel API)...")
    app.run(port=5005)