# Novel Reader Studio

A lightweight, locally-hosted web reader and text-to-speech studio designed for reading, scraping, and listening to web novels. It features high-quality neural voice synthesis powered by Microsoft Edge TTS, background prefetching for zero-latency playback, chapter extraction pipelines, and persistent reading bookmarks.

---

## Features

* **Multi-Source Web Scraping:**
* Extracts chapters directly from NovelArrow and FanMTL URLs.


* Cleans boilerplate messages, patron plugs, navigation markers, and mojibake artifacts.


* Saves extracted chapters as plain text files organized by novel in `novel_folders/` and `fan_folders/`.




* **Flexible Library Options:**
* **Direct Local Folder:** Read any `.txt` chapter folder on your computer directly through the browser without uploading.


* **Saved Library:** Select and switch between novels previously downloaded to the server.


* **URL Auto-Extraction:** Paste a chapter URL to automatically download missing ranges and open reader view.




* **Edge-TTS Neural Audio & Lookahead Buffering:**
* Uses Microsoft Edge's neural voices (e.g., Jenny, Aria, Ana, Sonia, Libby).


* **Speed Range:** Adjust speech speed from `0.05x` to `2.00x` with a granular `0.05x` step size.


* **Pipelined Audio Cache:** Synthesizes the upcoming paragraphs in advance while the current line plays, eliminating pauses between paragraphs.


* Audio controls include Play/Pause, line skipping, and ±10s fast jumps.




* **Single Flag Tracking per Novel:**
* Place a reading marker on any specific line using **🚩 Flag Line**.


* Strictly maintains **one single flag per novel** across all chapters, automatically overwriting previous markers.


* Automatically stores progress in `reading_progress.json` and browser storage, jumping straight to your saved chapter and sentence upon opening.




* **Customizable Typography & Themes:**
* **5 Color Themes:** Pitch Black, Midnight Blue, Warm Amber, Emerald Dusk, and Amethyst Night.


* **10 Typefaces:** Merriweather, Lora, EB Garamond, Source Serif, Playfair, Cinzel, Roboto Slab, Inter, Nunito, and Open Sans.


* Dynamic font size controls (`A-` and `A+`).





---

## Project Structure

```text
├── novel_chapter_extractor.py   # Web scraping and HTML-cleaning logic
├── tts_server.py                # Flask API for TTS generation and progress storage
├── reader.html                  # Frontend web reader interface
├── reading_progress.json        # Auto-generated persistent novel bookmarks
├── novel_folders/               # Scraped chapters from NovelArrow
└── fan_folders/                 # Scraped chapters from FanMTL

```

---

## Installation & Setup

### 1. Requirements

* Python 3.8+
* A modern web browser (Google Chrome, Brave, Chromium, or Firefox)

Install the required Python dependencies:

```bash
pip install flask flask-cors requests edge-tts

```

### 2. Running the Backend Server

Start the Flask TTS and file server (defaults to port `5005`):

```bash
python tts_server.py

```

(Leave this terminal running in the background to handle text-to-speech synthesis and chapter lookups).

### 3. Launching the Web Reader

Serve `reader.html` via any static file server from the project directory:

```bash
python -m http.server 1234

```

Open your browser and navigate to:

```text
http://localhost:1234/reader.html

```

---

## How to Use

* **Read a Local Folder:**
* Click **📂 Local Folder** and choose a folder containing `.txt` chapter files from your disk.


* The chapters are sorted numerically and loaded instantly.




* **Read Downloaded Novels:**
* Click the **📚 Saved Novels...** dropdown to pick any novel already extracted into `novel_folders` or `fan_folders`.




* **Extract from URL:**
* Paste a NovelArrow or FanMTL chapter URL into the input field and click **🔍 Open**.


* If chapters are not yet downloaded, an extraction dialog appears to download your preferred chapter range.




* **Bookmark Your Position:**
* Click **🚩 Flag Line** in the top bar, then click any sentence in the chapter.


* Any previous flag for this novel in any chapter is overwritten. The application will remember this position on your next session.




* **Text-to-Speech:**
* Click **▶ Read Chapter** to begin playback from the selected or top line.


* Adjust voice models or slider speeds (`0.05x` - `2.00x`) anytime during playback.





---

## Backend API Endpoints

The Flask server (`tts_server.py`) provides the following endpoints on port `5005`:

| Method | Endpoint | Description |
| --- | --- | --- |
| `POST` | `/synthesize` | Generates MP3 audio streams via `edge-tts` with custom voice and playback rates. |
| `GET` | `/api/list_novels` | Returns an array of existing novel folders in `novel_folders/` and `fan_folders/`. |
| `POST` | `/api/check_chapter` | Verifies whether a folder or chapter file exists on the server. |
| `POST` | `/api/load_chapter` | Reads a target `.txt` file and returns its title and parsed lines. |
| `GET` / `POST` | `/api/progress` | Retrieves or saves the latest flagged chapter and line index to `reading_progress.json`. |
| `POST` | `/api/extract` | Runs scraper pipelines for requested novel IDs and chapter ranges. |