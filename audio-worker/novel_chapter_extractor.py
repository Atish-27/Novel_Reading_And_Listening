import html
import re
import time
from typing import Callable, Optional
import requests

from storage_client import upload_chapter

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

BOILERPLATE_PATTERNS = [
    r"^\[?Get \+\d+ Extra Chapters.*?\]?$",
    r"^\[?Every \d+ Power Stones.*?\]?$",
    r"^\[?Thanks for Reading!?\]?$",
    r"^\[?Support on P@?tr[e3]on.*?\]?$",
    r"^\(End of Chapter\)$",
]


def fix_mojibake(text: str) -> str:
    try:
        return text.encode("latin1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        replacements = {
            "â€”": "—", "â€“": "–", "â€¦": "…", "â€™": "'",
            "â€˜": "'", 'â€œ': '"', 'â€': '"', "Ã©": "é", "Ã¡": "á",
        }
        for bad, good in replacements.items():
            text = text.replace(bad, good)
        return text


def decode_unicode_escapes(raw_str: str) -> str:
    return re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), raw_str)


def is_boilerplate(line: str) -> bool:
    return any(re.search(p, line, flags=re.IGNORECASE) for p in BOILERPLATE_PATTERNS)


def clean_paragraph(raw_text: str) -> str:
    text = raw_text.replace('\\"', '"').replace("\\'", "'").replace('\\/', '/')
    text = decode_unicode_escapes(text)
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", "", text)
    text = fix_mojibake(text)
    return re.sub(r"[ \t]+", " ", text).strip()


def parse_novel_page(html_text: str):
    """Parses NovelPing/NovelArrow pages using #chr-content DOM first, with JSON fallback."""
    content_match = re.search(
        r'<div[^>]+id=["\']chr-content["\'][^>]*>(.*?)</div>\s*(?:<div|<nav|<footer|</body>)',
        html_text,
        re.DOTALL | re.IGNORECASE,
    )
    raw_body = content_match.group(1) if content_match else ""
    raw_body = re.sub(
        r'<div[^>]+class=["\'][^"\']*js-ad-slot[^"\']*["\'][^>]*>.*?</div>',
        "", raw_body, flags=re.DOTALL | re.IGNORECASE,
    )
    raw_body = re.sub(r"<script.*?>.*?</script>", "", raw_body, flags=re.DOTALL | re.IGNORECASE)

    paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", raw_body, flags=re.DOTALL | re.IGNORECASE)
    if not paragraphs:
        paragraphs = re.findall(
            r"(?:\\u003cp\\u003e|<p[^>]*>)(.*?)(?:\\u003c/p\\u003e|</p>)",
            html_text, flags=re.DOTALL | re.IGNORECASE,
        )

    clean_paras = [
        cleaned for p in paragraphs
        if (cleaned := clean_paragraph(p)) and not is_boilerplate(cleaned) and not cleaned.startswith("©")
    ]
    body_text = "\n\n".join(clean_paras)

    chap_id_m = re.search(r'data-chapter-id=["\']([^"\']+)["\']', html_text, re.IGNORECASE)
    if not chap_id_m:
        chap_id_m = re.search(r'\\"initialChapterId\\":\s*\\"(.*?)\\"', html_text)
    chapter_id = chap_id_m.group(1) if chap_id_m else None

    novel_id_m = re.search(r'\\"initialNovelId\\":\s*\\"(.*?)\\"', html_text)
    novel_id = novel_id_m.group(1) if novel_id_m else None

    chapter_num = None
    if chapter_id:
        num_m = re.search(r"chapter-(\d+)", chapter_id)
        if num_m:
            chapter_num = int(num_m.group(1))

    title_m = re.search(r"<h[1-4][^>]*>(Chapter\s*\d+[^<]*)</h[1-4]>", html_text, re.IGNORECASE)
    if title_m:
        chapter_title = clean_paragraph(title_m.group(1))
    else:
        t_m = re.search(r"<title>(.*?)</title>", html_text, re.IGNORECASE)
        chapter_title = (
            clean_paragraph(t_m.group(1)).split(" - ")[0].strip()
            if t_m else (chapter_id or "Unknown Chapter")
        )

    next_m = re.search(
        r'<a[^>]+href=["\'](?:[^"\']*/)?(chapter-[^"\'?#]+)["\'][^>]*>(?:(?!</a>).)*?(?:Next|Next Chapter)',
        html_text, re.DOTALL | re.IGNORECASE,
    )
    if not next_m:
        next_m = re.search(
            r'<a[^>]+id=["\']next_chap["\'][^>]+href=["\'](?:[^"\']*/)?(chapter-[^"\'?#]+)["\']',
            html_text, re.IGNORECASE,
        )
    if not next_m:
        next_m = re.search(r'\\"nextChapter\\":\s*\{.*?\\"chapter_id\\":\s*\\"(.*?)\\"', html_text)

    next_chapter_id = next_m.group(1) if next_m else None
    return novel_id, chapter_id, chapter_num, chapter_title, body_text, next_chapter_id


def scrape_novel_range(
    novel_id: str,
    start_slug: str,
    start_num: int,
    end_num: int,
    base_url: Optional[str] = None,
    source: str = "novelarrow",
    progress_cb: Optional[Callable[[str], None]] = None,
) -> dict:
    root_domain = (base_url.rstrip("/") if base_url else "https://novelping.com")
    current_slug = start_slug
    saved_files = []

    def log(msg: str):
        print(msg)
        if progress_cb:
            progress_cb(msg)

    while current_slug:
        url = f"{root_domain}/book/{novel_id}/{current_slug}"
        log(f"[>] Fetching: {current_slug}")

        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code == 404:
                fallback_url = f"{root_domain}/chapter/{novel_id}/{current_slug}"
                resp = requests.get(fallback_url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            resp.encoding = "utf-8"
        except Exception as e:
            return {"success": False, "error": str(e), "saved": saved_files}

        (_, chap_id, chap_num, title, body, next_slug) = parse_novel_page(resp.text)
        actual_id = current_slug

        if chap_num and chap_num > end_num:
            log(f"Reached chapter {chap_num} > {end_num}. Done!")
            break

        if not body.strip():
            return {"success": False, "error": f"Empty body for {actual_id}", "saved": saved_files}

        file_name = f"{actual_id}.txt"
        full_text = f"{title}\n{'=' * len(title)}\n\n{body}"
        upload_chapter(source, novel_id, file_name, full_text)
        saved_files.append(file_name)
        log(f"Uploaded -> chapters/{source}/{novel_id}/{file_name}")

        if chap_num and chap_num >= end_num:
            break
        if not next_slug or next_slug == "null":
            log("No further chapter link found. Stopping.")
            break

        current_slug = next_slug
        time.sleep(0.8)

    return {"success": True, "saved": saved_files, "novel_id": novel_id}
