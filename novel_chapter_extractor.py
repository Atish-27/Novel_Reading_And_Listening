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
    # 1. Target the exact text container: <div id="chr-content" class="chr-c" ...>
    content_match = re.search(
        r'<div[^>]+id=["\']chr-content["\'][^>]*>(.*?)</div>\s*(?:<div|<nav|<footer|</body>)',
        html_text,
        re.DOTALL | re.IGNORECASE
    )
    raw_body = content_match.group(1) if content_match else ""

    # Remove ad slots and script/style tags inside the content
    raw_body = re.sub(r'<div[^>]+class=["\'][^"\']*js-ad-slot[^"\']*["\'][^>]*>.*?</div>', '', raw_body, flags=re.DOTALL | re.IGNORECASE)
    raw_body = re.sub(r'<script.*?>.*?</script>', '', raw_body, flags=re.DOTALL | re.IGNORECASE)

    # 2. Extract clean paragraphs
    paragraphs = re.findall(r'<p[^>]*>(.*?)</p>', raw_body, flags=re.DOTALL | re.IGNORECASE)
    clean_paras = []
    for p in paragraphs:
        cleaned = clean_paragraph(p)
        if not cleaned or is_boilerplate(cleaned) or cleaned.startswith("©"):
            continue
        clean_paras.append(cleaned)
    body_text = "\n\n".join(clean_paras)

    # 3. Chapter ID (from data-chapter-id or fallback regex)
    chap_id_m = re.search(r'data-chapter-id=["\']([^"\']+)["\']', html_text, re.IGNORECASE)
    if not chap_id_m:
        chap_id_m = re.search(r'\\"initialChapterId\\":\s*\\"(.*?)\\"', html_text)
    chapter_id = chap_id_m.group(1) if chap_id_m else None

    # Novel ID
    novel_id_m = re.search(r'\\"initialNovelId\\":\s*\\"(.*?)\\"', html_text)
    novel_id = novel_id_m.group(1) if novel_id_m else None

    # Chapter Number
    chapter_num = None
    if chapter_id:
        num_m = re.search(r'chapter-(\d+)', chapter_id)
        if num_m:
            chapter_num = int(num_m.group(1))

    # 4. Title Extraction: Check <h4> / <h2> above the chapter or page <title>
    title_m = re.search(r'<h[1-4][^>]*>(Chapter\s*\d+[^<]*)</h[1-4]>', html_text, re.IGNORECASE)
    if title_m:
        chapter_title = clean_paragraph(title_m.group(1))
    else:
        t_m = re.search(r'<title>(.*?)</title>', html_text, re.IGNORECASE)
        if t_m:
            chapter_title = clean_paragraph(t_m.group(1)).split(" - ")[0].strip()
        else:
            chapter_title = chapter_id or "Unknown Chapter"

    # 5. Next Chapter link detection: Target the Next Chapter anchor
    # Typical markup: <a href=".../chapter-261-..." ...>Next Chapter</a> or id="next_chap"
    next_m = re.search(
        r'<a[^>]+href=["\'](?:[^"\']*/)?(chapter-[^"\'?#]+)["\'][^>]*>(?:(?!</a>).)*?(?:Next|Next Chapter)',
        html_text,
        re.DOTALL | re.IGNORECASE
    )
    if not next_m:
        next_m = re.search(r'<a[^>]+id=["\']next_chap["\'][^>]+href=["\'](?:[^"\']*/)?(chapter-[^"\'?#]+)["\']', html_text, re.IGNORECASE)
    if not next_m:
        next_m = re.search(r'\\"nextChapter\\":\s*\{.*?\\"chapter_id\\":\s*\\"(.*?)\\"', html_text)

    next_chapter_id = next_m.group(1) if next_m else None

    return novel_id, chapter_id, chapter_num, chapter_title, body_text, next_chapter_id


def scrape_novel_range(novel_id: str, start_slug: str, start_num: int, end_num: int, base_url: str = None) -> dict:
    out_dir = os.path.join(NOVEL_FOLDERS_ROOT, novel_id)
    os.makedirs(out_dir, exist_ok=True)

    current_slug = start_slug
    root_domain = (base_url.rstrip("/") if base_url else "https://novelping.com")
    chapter_endpoint = f"{root_domain}/book/{novel_id}"
    saved_files = []

    print(f"[*] [Scraper] Target Origin: {root_domain}")
    print(f"[*] [Scraper] Novel        : {novel_id}")
    print(f"[*] Range : Chapter {start_num} to {end_num}")
    print(f"[*] Output Dir : {out_dir}\n")

    current_chap_expected = start_num

    while current_slug and current_chap_expected <= end_num:
        url = f"{chapter_endpoint}/{current_slug}"
        print(f"[>] Fetching: {current_slug} ...", end=" ")

        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code == 404:
                # Fallback to /chapter/ route if /book/ 404s
                fallback_url = f"{root_domain}/chapter/{novel_id}/{current_slug}"
                resp = requests.get(fallback_url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            resp.encoding = "utf-8"
        except Exception as e:
            print(f"\n[!] Network error: {e}")
            return {"success": False, "error": str(e), "saved": saved_files}

        (n_id, chap_id, chap_num, title, body, next_slug) = parse_novelarrow_page(resp.text)
        actual_id = chap_id or current_slug
        effective_num = chap_num or current_chap_expected

        if effective_num > end_num:
            print(f"\nReached chapter {effective_num} > {end_num}. Done!")
            break

        file_name = f"{actual_id}.txt"
        file_path = os.path.join(out_dir, file_name)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(f"{title}\n")
            f.write(f"{'=' * len(title)}\n\n")
            f.write(body)

        saved_files.append(file_name)
        print(f"Saved -> {file_name}")

        if effective_num >= end_num:
            print(f"\nSuccessfully reached target end chapter {end_num}!")
            break

        # Fallback to sequential numeric slug if next_slug could not be parsed
        if not next_slug or next_slug == "null":
            current_chap_expected = effective_num + 1
            current_slug = f"chapter-{current_chap_expected}"
        else:
            current_slug = next_slug
            current_chap_expected = effective_num + 1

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