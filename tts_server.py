import asyncio
import io
import logging
import edge_tts
from flask import Flask, request, send_file
from flask_cors import CORS

# Silence Flask / Werkzeug HTTP access logs
log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)

app = Flask(__name__)
CORS(app)

# Expressive storytelling voice options:
# Voice ID,Tone & Character,Best For
# en-US-JennyNeural,"Rich dynamic range, clear emotional cadence","Protagonist perspective, high-drama narration"
# en-US-AriaNeural,"Versatile, expressive, natural pauses",Conversational dialogue & emotional scenes
# en-US-AnaNeural,"Youthful, bright, slightly higher pitch",Younger female characters / light novel heroines
# en-GB-SoniaNeural,"Polished, calm British cadence","Refined, aristocratic, or formal narration"
# en-GB-LibbyNeural,"Warm, storytelling-oriented tone",Classic fantasy and fairy tale narrative styles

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
    return send_file(
        io.BytesIO(audio_bytes),
        mimetype="audio/mp3",
        as_attachment=False
    )

if __name__ == "__main__":
    print("[*] TTS Server running quietly on http://localhost:5005 ...")
    app.run(port=5005)