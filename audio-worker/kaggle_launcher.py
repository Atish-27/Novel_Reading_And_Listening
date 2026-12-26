import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Dict

from storage_client import get_supabase

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKER_SCRIPT = os.path.join(REPO_ROOT, "kaggle-worker", "tts_worker.py")


def _find_kaggle_bin() -> str:
    venv_bin = os.path.join(os.path.dirname(sys.executable), "kaggle")
    if os.path.exists(venv_bin):
        return venv_bin
    return shutil.which("kaggle") or "kaggle"


def queue_and_wake_kaggle(
    source: str,
    novel_id: str,
    start_chapter: str,
    end_chapter: str,
    engine: str = "orpheus_3b",
    voice: str = "tara",
    skip_existing: bool = True,
    account_slot: int = 1,
) -> Dict:
    suffix = "" if account_slot == 1 else "_2"
    username = os.getenv(f"KAGGLE_USERNAME{suffix}", "").strip()
    key = os.getenv(f"KAGGLE_KEY{suffix}", "").strip()
    if not username or not key:
        raise ValueError(f"Missing KAGGLE_USERNAME{suffix} or KAGGLE_KEY{suffix} in Secrets/.env")

    sb = get_supabase()
    row = (
        sb.table("audio_jobs")
        .insert(
            {
                "source": source,
                "novel_id": novel_id,
                "start_chapter": start_chapter,
                "end_chapter": end_chapter,
                "engine": engine,
                "voice": voice,
                "skip_existing": skip_existing,
                "status": "pending",
            }
        )
        .execute()
        .data[0]
    )

    with tempfile.TemporaryDirectory() as push_dir, tempfile.TemporaryDirectory() as fake_home:
        cfg_dir = os.path.join(fake_home, ".kaggle")
        os.makedirs(cfg_dir, exist_ok=True)

        env = os.environ.copy()
        for k in ("KAGGLE_API_TOKEN", "KAGGLE_ACCESS_TOKEN", "KAGGLE_USERNAME", "KAGGLE_KEY"):
            env.pop(k, None)
        env["HOME"] = fake_home
        env["KAGGLE_CONFIG_DIR"] = cfg_dir

        if key.startswith("KGAT_"):
            tok_path = os.path.join(cfg_dir, "access_token")
            with open(tok_path, "w", encoding="utf-8") as f:
                f.write(key)
            os.chmod(tok_path, 0o600)
            env["KAGGLE_API_TOKEN"] = key
        else:
            kaggle_json = os.path.join(cfg_dir, "kaggle.json")
            with open(kaggle_json, "w", encoding="utf-8") as f:
                json.dump({"username": username, "key": key}, f)
            os.chmod(kaggle_json, 0o600)

        shutil.copy(WORKER_SCRIPT, os.path.join(push_dir, "tts_worker.py"))
        meta = {
            "id": f"{username}/novel-studio-dual-t4-worker",
            "title": "Novel Studio Dual T4 Worker",
            "code_file": "tts_worker.py",
            "language": "python",
            "kernel_type": "script",
            "is_private": True,
            "enable_gpu": True,
            "machine_shape": "NvidiaTeslaT4",
            "enable_internet": True,
            "dataset_sources": [f"{username}/novel-studio-secrets"],
            "competition_sources": [],
            "kernel_sources": [],
        }
        with open(os.path.join(push_dir, "kernel-metadata.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)

        res = subprocess.run(
            [_find_kaggle_bin(), "kernels", "push", "-p", push_dir],
            env=env,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Kaggle push failed: {res.stderr or res.stdout}")

    return {
        "job_id": row["id"],
        "kaggle_url": f"https://www.kaggle.com/code/{username}/novel-studio-dual-t4-worker",
        "output": res.stdout.strip(),
    }
