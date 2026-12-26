import json
import os
import re
import time
from typing import Dict, List
from google import genai
from google.genai import types

GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-2.5-flash")


def _get_gemini_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("Missing GEMINI_API_KEY in environment (.env or Secrets).")
    return genai.Client(api_key=api_key)


def _extract_json(text: str):
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


def _call_gemini_json(prompt: str) -> List[Dict]:
    client = _get_gemini_client()
    last_err = None
    for model in GEMINI_MODELS:
        for attempt in range(3):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.35,
                    ),
                )
                return _extract_json(resp.text)
            except Exception as e:
                last_err = e
                msg = str(e)
                if any(code in msg for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")):
                    wait = 2 ** (attempt + 1)
                    print(f"  [!] {model} busy (attempt {attempt + 1}/3), retrying in {wait}s...")
                    time.sleep(wait)
                else:
                    break
    raise RuntimeError(f"Gemini script formatting failed: {last_err}")


def _hard_split_chunk(text: str, max_chars: int) -> List[str]:
    """Guarantees no chunk exceeds max_chars while breaking cleanly at sentence/clause boundaries."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    # Split at sentence endings first
    sentences = re.split(r"(?<=[.!?…\"”])\s+", text)
    chunks: List[str] = []
    current = ""

    for sent in sentences:
        if len(sent) > max_chars:
            if current:
                chunks.append(current.strip())
                current = ""
            # Split long sentence by commas/semicolons/dashes, then words
            clauses = re.split(r"(?<=[,;—–])\s+", sent)
            sub = ""
            for cl in clauses:
                if len(cl) > max_chars:
                    if sub:
                        chunks.append(sub.strip())
                        sub = ""
                    words = cl.split(" ")
                    wbuf = ""
                    for w in words:
                        if len(wbuf) + len(w) + 1 <= max_chars:
                            wbuf = f"{wbuf} {w}".strip()
                        else:
                            if wbuf:
                                chunks.append(wbuf)
                            wbuf = w[:max_chars]
                    if wbuf:
                        chunks.append(wbuf)
                elif len(sub) + len(cl) + 1 <= max_chars:
                    sub = f"{sub} {cl}".strip()
                else:
                    if sub:
                        chunks.append(sub.strip())
                    sub = cl
            if sub:
                chunks.append(sub.strip())
        elif len(current) + len(sent) + 1 <= max_chars:
            current = f"{current} {sent}".strip()
        else:
            if current:
                chunks.append(current.strip())
            current = sent

    if current:
        chunks.append(current.strip())
    return chunks


def prepare_expressive_script(
    chapter_text: str,
    use_vocal_directions: bool = True,
    max_chars_per_chunk: int = 185,
) -> List[Dict]:
    """
    Uses Gemini strictly to clean raw web-novel text and format it for expressive
    single-narrator audiobook delivery.

    Returns a list of dicts: [{"text": "...", "pause_ms": 320}, ...]
    """
    raw_lines = [
        line.strip()
        for line in chapter_text.splitlines()
        if line.strip() and not line.strip().startswith("===")
    ]
    if not raw_lines:
        return []

    title = raw_lines[0]
    body_paragraphs = raw_lines[1:] if len(raw_lines) > 1 else []

    # Process in batches of ~35 paragraphs so Gemini never truncates long chapters
    batch_size = 35
    directed_segments: List[Dict] = [
        {"text": f"[warm] {title}." if use_vocal_directions else f"{title}.", "pause_ms": 750}
    ]

    direction_rules = (
        """- Add subtle, natural 1-to-2-word bracketed vocal directions ONLY where emotion or pacing shifts:
  e.g. [warm], [softly], [whisper], [dramatic], [tense], [amused], [sarcastic], [excited], [sigh], [chuckle], [gasp], [dropping tone].
- Do NOT put a tag on every line—keep 60-70% of lines untagged so the narration flows naturally and feels addictive, not overacted.
- NEVER invent new plot or delete story content. Preserve 100% of the meaning."""
        if use_vocal_directions
        else """- Do NOT include any bracketed tags like [whisper] or [sigh].
- Optimize punctuation (commas, ellipses, em-dashes) so a neural narrator pauses and breathes naturally.
- NEVER invent new plot or delete story content."""
    )

    for start in range(0, len(body_paragraphs), batch_size):
        batch = body_paragraphs[start : start + batch_size]
        prompt = f"""You are an audiobook script editor preparing a web-novel chapter for a single captivating female narrator.

Rules:
1. Clean web-novel artifacts (remove stray URLs, translator/editor plugs, broken ASCII symbols, excessive "...." -> "...").
2. Expand unreadable shorthand or symbols into spoken English where needed (e.g., "Lv. 99" -> "Level 99").
3. {direction_rules}
4. Return ONLY a valid JSON array of objects in exact reading order:
   [{{"text": "...", "pause_ms": 280}}]
   Use pause_ms: 220 for fast dialogue back-and-forth, 340 for standard narration, 550 for scene breaks or dramatic beats.

Paragraphs:
{json.dumps(batch, ensure_ascii=False)}
"""
        try:
            items = _call_gemini_json(prompt)
        except Exception as e:
            print(f"  [!] Gemini batch fallback to raw text: {e}")
            items = [{"text": p, "pause_ms": 340} for p in batch]

        for item in items:
            txt = (item.get("text") or "").strip()
            if not txt or not any(c.isalnum() for c in txt):
                continue
            pause_ms = int(item.get("pause_ms", 320))
            pause_ms = max(120, min(900, pause_ms))

            sub_chunks = _hard_split_chunk(txt, max_chars=max_chars_per_chunk)
            for idx, sub in enumerate(sub_chunks):
                directed_segments.append(
                    {
                        "text": sub,
                        "pause_ms": pause_ms if idx == len(sub_chunks) - 1 else 140,
                    }
                )

    return directed_segments
