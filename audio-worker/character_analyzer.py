import json
import os
import re
from typing import Dict, List, Optional
from google import genai
from google.genai import types

from storage_client import (
    download_chapter,
    list_chapters,
    load_character_profiles,
    save_character_profiles,
)

# Curated edge-tts voice presets for distinct character archetypes
VOICE_PRESETS = {
    "narrator":        {"voice": "en-US-JennyNeural",       "rate": "+0%",  "pitch": "+0Hz"},
    "female_young":    {"voice": "en-US-AnaNeural",         "rate": "+4%",  "pitch": "+4Hz"},
    "female_mature":   {"voice": "en-GB-SoniaNeural",       "rate": "-2%",  "pitch": "-2Hz"},
    "female_heroine":  {"voice": "en-US-AriaNeural",        "rate": "+2%",  "pitch": "+2Hz"},
    "male_young":      {"voice": "en-US-ChristopherNeural", "rate": "+3%",  "pitch": "+2Hz"},
    "male_middle":     {"voice": "en-US-GuyNeural",         "rate": "-2%",  "pitch": "-4Hz"},
    "male_elder":      {"voice": "en-GB-RyanNeural",        "rate": "-6%",  "pitch": "-8Hz"},
}

DEFAULT_NARRATOR = {
    "archetype": "narrator",
    "description": "Default neutral storytelling narrator.",
    **VOICE_PRESETS["narrator"],
}


import time

def _generate_json_with_retry(
    client,
    prompt: str,
    models=(
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.6-flash",
        "gemini-3.7-flash",
        "gemini-3.8-flash",
        "gemini-2.5-flash-lite",
    ),
    retries_per_model: int = 2,
):
    last_err = None
    for model in models:
        for attempt in range(retries_per_model):
            try:
                return client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(response_mime_type="application/json"),
                )
            except Exception as e:
                last_err = e
                msg = str(e)
                if "404" in msg or "NOT_FOUND" in msg:
                    print(f"  [!] {model} unavailable (404), trying next model...")
                    break
                if any(k in msg for k in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")):
                    wait = 2 * (attempt + 1)
                    print(f"  [!] {model} busy (attempt {attempt+1}/{retries_per_model}), retrying in {wait}s...")
                    time.sleep(wait)
                else:
                    raise
    raise last_err

def _get_gemini_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("Missing GEMINI_API_KEY in environment (.env or Streamlit secrets).")
    return genai.Client(api_key=api_key)


def _extract_json(text: str):
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


def analyze_characters_context(
    source: str,
    novel_id: str,
    target_chapter_file: str,
    window: int = 10,
    max_chars_per_chapter: int = 2500,
) -> Dict:
    """
    Reads [target - window, target + window] chapters from Supabase,
    identifies speaking characters & voice archetypes via Gemini,
    and merges them into character_profiles.json (preserving any user overrides).
    """
    all_chapters = list_chapters(source, novel_id)
    if not all_chapters:
        return {"Narrator": DEFAULT_NARRATOR}

    if target_chapter_file in all_chapters:
        center_idx = all_chapters.index(target_chapter_file)
    else:
        center_idx = 0

    start_idx = max(0, center_idx - window)
    end_idx = min(len(all_chapters), center_idx + window + 1)
    selected = all_chapters[start_idx:end_idx]

    snippets: List[str] = []
    for fname in selected:
        txt = download_chapter(source, novel_id, fname)
        if txt:
            snippets.append(f"=== {fname} ===\n{txt[:max_chars_per_chapter]}")

    existing = load_character_profiles(source, novel_id)
    if "Narrator" not in existing:
        existing["Narrator"] = DEFAULT_NARRATOR

    preset_names = ", ".join(VOICE_PRESETS.keys())
    prompt = f"""You are a casting director for an audiobook.
Below are excerpts from chapters surrounding {target_chapter_file} of a web novel.
Already known characters (do NOT change their names unless adding new ones): {list(existing.keys())}

Return ONLY a valid JSON object mapping each speaking character's name to:
- "archetype": one of [{preset_names}]
- "description": 1 short sentence describing age, gender, and personality/tone.

Excerpts:
{chr(10).join(snippets)}
"""

    client = _get_gemini_client()
    response = _generate_json_with_retry(client, prompt)

    discovered = _extract_json(response.text)
    for name, info in discovered.items():
        if name in existing and existing[name].get("locked"):
            continue
        arch = info.get("archetype", "narrator")
        preset = VOICE_PRESETS.get(arch, VOICE_PRESETS["narrator"])
        existing[name] = {
            "archetype": arch,
            "description": info.get("description", ""),
            "voice": preset["voice"],
            "rate": preset["rate"],
            "pitch": preset["pitch"],
            "locked": existing.get(name, {}).get("locked", False),
        }

    save_character_profiles(source, novel_id, existing)
    return existing


def tag_chapter_speakers(
    chapter_text: str,
    character_profiles: Dict,
) -> List[Dict[str, str]]:
    """
    Tags every line/paragraph of a chapter with a speaker name from character_profiles.json.
    Returns: [{"speaker": "Narrator", "text": "..."}, ...]
    """
    known_names = list(character_profiles.keys())
    lines = [
        line.strip() for line in chapter_text.splitlines()
        if line.strip() and not line.strip().startswith("===")
    ]
    if not lines:
        return []

    prompt = f"""Tag every line below with who is speaking it.
Use ONLY names from this list whenever possible: {known_names}
Use "Narrator" for narration, descriptions, or inner thoughts without an explicit speaker.
Keep the exact original text of every line.

Return ONLY a valid JSON array of objects in this exact format:
[{{"speaker": "Narrator", "text": "..."}}]

Lines:
{json.dumps(lines, ensure_ascii=False)}
"""

    client = _get_gemini_client()
    response = _generate_json_with_retry(client, prompt)
    return _extract_json(response.text)
