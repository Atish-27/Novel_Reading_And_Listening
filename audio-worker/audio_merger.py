import os
import subprocess
import tempfile
from typing import Callable, List, Optional, Tuple

from storage_client import download_audio_bytes


def merge_supabase_audios(
    source: str,
    novel_id: str,
    mp3_files: List[str],
    chapter_gap_sec: float = 1.2,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[bytes, str]:
    """
    Downloads previously generated chapter MP3s from Supabase and merges them
    into a single continuous MP3 using ffmpeg (low RAM, fast).
    """
    if not mp3_files:
        raise ValueError("No MP3 files selected to merge.")

    def log(msg: str):
        print(msg)
        if progress_cb:
            progress_cb(msg)

    with tempfile.TemporaryDirectory() as tmp:
        # Generate a tiny silent gap MP3 matching 44.1kHz stereo 128k
        gap_path = os.path.join(tmp, "gap.mp3")
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                "-t", str(chapter_gap_sec),
                "-c:a", "libmp3lame", "-b:a", "128k",
                gap_path,
            ],
            check=True,
        )

        concat_entries: List[str] = []
        downloaded = 0

        for idx, mp3 in enumerate(mp3_files):
            log(f"Downloading ({idx + 1}/{len(mp3_files)}): {mp3}")
            data = download_audio_bytes(source, novel_id, mp3)
            if not data:
                log(f"  [!] Missing in Supabase, skipping: {mp3}")
                continue

            local_path = os.path.join(tmp, f"part_{idx:04d}.mp3")
            with open(local_path, "wb") as f:
                f.write(data)

            concat_entries.append(f"file '{local_path}'")
            downloaded += 1
            if idx < len(mp3_files) - 1:
                concat_entries.append(f"file '{gap_path}'")

        if downloaded == 0:
            raise RuntimeError("None of the selected MP3 files could be downloaded from Supabase.")

        list_file = os.path.join(tmp, "concat.txt")
        with open(list_file, "w", encoding="utf-8") as f:
            f.write("\n".join(concat_entries))

        out_path = os.path.join(tmp, "merged.mp3")
        log(f"Merging {downloaded} chapter audio files with ffmpeg...")
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", list_file,
                "-c:a", "libmp3lame", "-b:a", "128k",
                out_path,
            ],
            check=True,
        )

        with open(out_path, "rb") as f:
            merged_bytes = f.read()

    first_stem = mp3_files[0].rsplit(".", 1)[0][:32]
    last_stem = mp3_files[-1].rsplit(".", 1)[0][:32]
    out_filename = (
        f"{novel_id}_{first_stem}_to_{last_stem}_merged.mp3"
        if len(mp3_files) > 1
        else mp3_files[0]
    )
    return merged_bytes, out_filename
