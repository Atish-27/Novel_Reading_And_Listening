import html
import os
import re
import time
import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

BOILERPLATE_PATTERNS = [
    r"^\[?Get \+\d+ Extra Chapters.*?\]?$",
    r"^\[?Every \d+ Power Stones.*?\]?$",
    r"^\[?Thanks for Reading!?\]?$",
    r"^\[?Support on P@?tr[e3]on.*?\]?$",
    r"^\(End of Chapter\)$",
    r"^Read latest chapters at fanmtl\.com$",
    r"^Support the author at.*?$",
]

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
NOVEL_FOLDERS_ROOT = os.path.join(BASE_DIR, "novel_folders")
FAN_FOLDERS_ROOT = os.path.join(BASE_DIR, "fan_folders")

os.makedirs(NOVEL_FOLDERS_ROOT, exist_ok=True)
os.makedirs(FAN_FOLDERS_ROOT, exist_ok=True)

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
    for pattern in BOILERPLATE_PATTERNS:
        if re.search(pattern, line, flags=re.IGNORECASE):
            return True
    return False

def clean_paragraph(raw_text: str) -> str:
    text = raw_text.replace('\\"', '"').replace("\\'", "'").replace('\\/', '/')
    text = decode_unicode_escapes(text)
    text = html.unescape(text)
    text = re.sub(r"<script.*?>.*?</script>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<style.*?>.*?</style>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = fix_mojibake(text)
    return re.sub(r"[ \t]+", " ", text).strip()

# ==================== NovelArrow Logic ====================

def parse_novelarrow_page(html_text: str):
    novel_id_m = re.search(r'\\"initialNovelId\\":\s*\\"(.*?)\\"', html_text)
    chapter_id_m = re.search(r'\\"initialChapterId\\":\s*\\"(.*?)\\"', html_text)
    title_m = re.search(r'\\"chapter_name\\":\s*\\"(.*?)\\"', html_text)
    next_m = re.search(r'\\"nextChapter\\":\s*\{.*?\\"chapter_id\\":\s*\\"(.*?)\\"', html_text)

    novel_id = novel_id_m.group(1) if novel_id_m else None
    chapter_id = chapter_id_m.group(1) if chapter_id_m else None
    next_chapter_id = next_m.group(1) if next_m else None

    raw_title = title_m.group(1) if title_m else (chapter_id or "Unknown Chapter")
    chapter_title = clean_paragraph(raw_title)

    chapter_num = None
    if chapter_id:
        num_m = re.search(r'chapter-(\d+)', chapter_id)
        if num_m:
            chapter_num = int(num_m.group(1))

    paragraphs = re.findall(r'(?:\\u003cp\\u003e|<p>)(.*?)(?:\\u003c/p\\u003e|</p>)', html_text)
    clean_paras = [
        cleaned for p in paragraphs
        if (cleaned := clean_paragraph(p)) and not cleaned.startswith("©") and not is_boilerplate(cleaned)
    ]

    body_text = "\n\n".join(clean_paras)
    return novel_id, chapter_id, chapter_num, chapter_title, body_text, next_chapter_id

def scrape_novel_range(novel_id: str, start_slug: str, start_num: int, end_num: int) -> dict:
    out_dir = os.path.join(NOVEL_FOLDERS_ROOT, novel_id)
    os.makedirs(out_dir, exist_ok=True)

    current_slug = start_slug
    base_url = f"https://novelarrow.com/chapter/{novel_id}"
    saved_files = []

    print(f"[*] [NovelArrow] Novel : {novel_id}")
    print(f"[*] Range : Chapter {start_num} to {end_num}")
    print(f"[*] Output Dir : {out_dir}\n")

    while current_slug:
        url = f"{base_url}/{current_slug}"
        print(f"[>] Fetching: {current_slug} ...", end=" ")

        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            resp.encoding = "utf-8"
        except Exception as e:
            print(f"\n[!] Network error: {e}")
            return {"success": False, "error": str(e), "saved": saved_files}

        (n_id, chap_id, chap_num, title, body, next_slug) = parse_novelarrow_page(resp.text)
        actual_id = chap_id or current_slug

        if chap_num and chap_num > end_num:
            print(f"\nReached chapter {chap_num} > {end_num}. Done!")
            break

        file_name = f"{actual_id}.txt"
        file_path = os.path.join(out_dir, file_name)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(f"{title}\n")
            f.write(f"{'=' * len(title)}\n\n")
            f.write(body)

        saved_files.append(file_name)
        print(f"Saved -> {file_name}")

        if chap_num and chap_num >= end_num:
            print(f"\nSuccessfully reached target end chapter {end_num}!")
            break

        if not next_slug or next_slug == "null":
            print("\nNo further chapter available. Done!")
            break

        current_slug = next_slug
        time.sleep(0.8)

    return {"success": True, "saved": saved_files, "novel_id": novel_id}

# ==================== FanMTL Logic ====================

def parse_fanmtl_page(html_text: str, default_title: str):
    # Extract Title: check <h1>, fallback to <title>
    title = ""
    h1_m = re.search(r'<h1[^>]*>(.*?)</h1>', html_text, flags=re.IGNORECASE | re.DOTALL)
    if h1_m:
        title = clean_paragraph(h1_m.group(1))
    if not title:
        t_m = re.search(r'<title>(.*?)</title>', html_text, flags=re.IGNORECASE)
        if t_m:
            title = clean_paragraph(t_m.group(1).split("-")[0].strip())
    if not title:
        title = default_title

    # Target reader/content container
    content_match = re.search(
        r'<div[^>]+(?:class|id)=["\'][^"\']*(?:chapter-content|reading-content|entry-content|read-content|content-area)[^"\']*["\'][^>]*>(.*?)</div>\s*(?:<div class=["\'](?:next|chapter-nav|footer)|<nav|</body>)',
        html_text,
        flags=re.IGNORECASE | re.DOTALL
    )
    raw_body = content_match.group(1) if content_match else html_text

    paragraphs = re.findall(r'<p[^>]*>(.*?)</p>', raw_body, flags=re.IGNORECASE | re.DOTALL)
    clean_paras = []
    for p in paragraphs:
        cleaned = clean_paragraph(p)
        if not cleaned or is_boilerplate(cleaned):
            continue
        clean_paras.append(cleaned)

    body_text = "\n\n".join(clean_paras)
    return title, body_text

def scrape_fanmtl_range(novel_id: str, start_num: int, end_num: int) -> dict:
    out_dir = os.path.join(FAN_FOLDERS_ROOT, novel_id)
    os.makedirs(out_dir, exist_ok=True)

    saved_files = []
    print(f"[*] [FanMTL] Novel : {novel_id}")
    print(f"[*] Range : Chapter {start_num} to {end_num}")
    print(f"[*] Output Dir : {out_dir}\n")

    for chap_num in range(start_num, end_num + 1):
        url = f"https://www.fanmtl.com/novel/{novel_id}_{chap_num}.html"
        chapter_slug = f"chapter-{chap_num}-{novel_id}"
        file_name = f"{chapter_slug}.txt"
        print(f"[>] Fetching FanMTL: Chapter {chap_num} ({url}) ...", end=" ")

        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code == 404:
                print("404 Not Found. Ending run.")
                break
            resp.raise_for_status()
            resp.encoding = "utf-8"
        except Exception as e:
            print(f"\n[!] Network error: {e}")
            return {"success": False, "error": str(e), "saved": saved_files}

        default_title = f"Chapter {chap_num}"
        title, body = parse_fanmtl_page(resp.text, default_title)

        file_path = os.path.join(out_dir, file_name)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(f"{title}\n")
            f.write(f"{'=' * len(title)}\n\n")
            f.write(body)

        saved_files.append(file_name)
        print(f"Saved -> {file_name}")
        time.sleep(0.6)

    return {"success": True, "saved": saved_files, "novel_id": novel_id}