import html
import os
import re
import time
import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

def parse_chapter_page(html_text: str):
    """Extracts novel_id, chapter_id, title, content, next_chapter_id, and current chapter number."""
    # 1. Extract IDs and Navigation
    novel_id_m = re.search(r'\\"initialNovelId\\":\s*\\"(.*?)\\"', html_text)
    chapter_id_m = re.search(r'\\"initialChapterId\\":\s*\\"(.*?)\\"', html_text)
    title_m = re.search(r'\\"chapter_name\\":\s*\\"(.*?)\\"', html_text)
    next_m = re.search(r'\\"nextChapter\\":\s*\{.*?\\"chapter_id\\":\s*\\"(.*?)\\"', html_text)

    novel_id = novel_id_m.group(1) if novel_id_m else None
    chapter_id = chapter_id_m.group(1) if chapter_id_m else None
    next_chapter_id = next_m.group(1) if next_m else None

    # Clean chapter title
    raw_title = title_m.group(1) if title_m else (chapter_id or "Unknown Chapter")
    try:
        raw_title = raw_title.encode("utf-8").decode("unicode_escape")
    except Exception:
        pass
    chapter_title = html.unescape(raw_title).strip()

    # Determine chapter integer number (e.g., from 'chapter-239-...' -> 239)
    chapter_num = None
    if chapter_id:
        num_m = re.search(r'chapter-(\d+)', chapter_id)
        if num_m:
            chapter_num = int(num_m.group(1))

    # 2. Extract and clean novel body text
    paragraphs = re.findall(r'(?:\\u003cp\\u003e|<p>)(.*?)(?:\\u003c/p\\u003e|</p>)', html_text)
    clean_paras = []
    for p in paragraphs:
        try:
            txt = p.encode("utf-8").decode("unicode_escape")
        except Exception:
            txt = p
        txt = html.unescape(txt).strip()
        if txt and not txt.startswith("©"):
            clean_paras.append(txt)

    body_text = "\n\n".join(clean_paras)
    return novel_id, chapter_id, chapter_num, chapter_title, body_text, next_chapter_id


def scrape_novel_range(novel_id: str, start_slug: str, start_num: int, end_num: int):
    """
    Downloads chapters sequentially from start_num to end_num using the nextChapter chain.
    Saves each file as <initialChapterId>.txt in a folder named <initialNovelId>.
    """
    out_dir = novel_id
    os.makedirs(out_dir, exist_ok=True)

    current_slug = start_slug
    base_url = f"https://novelarrow.com/chapter/{novel_id}"

    print(f"[*] Target Novel : {novel_id}")
    print(f"[*] Target Range : Chapter {start_num} to {end_num}")
    print(f"[*] Output Dir   : ./{out_dir}/\n")

    while current_slug:
        url = f"{base_url}/{current_slug}"
        print(f"[>] Fetching: {current_slug} ...", end=" ")

        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
        except Exception as e:
            print(f"\n[!] Network error: {e}")
            break

        (n_id, chap_id, chap_num, title, body, next_slug) = parse_chapter_page(resp.text)
        actual_id = chap_id or current_slug

        # Stop conditions based on chapter numbers
        if chap_num and chap_num > end_num:
            print(f"\nReached chapter {chap_num}, surpassing end limit {end_num}. Done!")
            break

        # Save to: <novel_id>/<initialChapterId>.txt
        file_path = os.path.join(out_dir, f"{actual_id}.txt")
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(f"{title}\n")
            f.write(f"{'=' * len(title)}\n\n")
            f.write(body)

        print(f"Saved -> {file_path}")

        if chap_num and chap_num == end_num:
            print(f"\nSuccessfully reached target end chapter {end_num}!")
            break

        if not next_slug or next_slug == "null":
            print("\nNo further chapter available (nextChapter is null). Done!")
            break

        current_slug = next_slug
        time.sleep(0.8)  # Polite crawl delay


if __name__ == "__main__":
    # --- Configuration ---
    NOVEL_ID = "dd-harem-of-douluo-beauties"
    START_CHAPTER_SLUG = "chapter-239-239-jiang-nannans-person-to-wait-for"

    START_NUM = 239
    END_NUM = 259

    scrape_novel_range(NOVEL_ID, START_CHAPTER_SLUG, START_NUM, END_NUM)