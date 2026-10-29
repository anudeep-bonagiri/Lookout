"""Download the public evaluation datasets into eval/data/raw/.

Each file is downloaded into a fresh temporary directory, checked against a
pinned SHA-256, and only the data file itself is copied out. Nothing that ships
inside an archive is extracted to disk or executed (the Mendeley archive page
also offers helper Python code; we never fetch it).

Usage (from apps/api):
    .venv/bin/python -I eval/fetch_data.py          # skip files that already match
    .venv/bin/python -I eval/fetch_data.py --force  # re-download everything
"""

from __future__ import annotations

import argparse
import hashlib
import io
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

RAW = Path(__file__).resolve().parent / "data" / "raw"

SOURCES = [
    {
        "id": "mendeley_smishing",
        "url": "https://data.mendeley.com/public-files/datasets/f45bkkt8pr/files/edb361de-918d-469f-9106-e84823830665/file_downloaded",
        "sha256": "9bbf3188fdad81495d8e82825648b9b63b53fc86841a3d26c02629990b233cc3",
        "zip_member": "Dataset_5971.csv",
        "out": "Dataset_5971.csv",
    },
    {
        "id": "scam_dialogue",
        "url": "https://huggingface.co/datasets/BothBosu/scam-dialogue/resolve/main/scam-dialogue_all.csv",
        "sha256": "fe8a8fa0aa2b8afb0b0a672fb7f9739b323cb6dd12064f786a68c2a1f49a4e0b",
        "zip_member": None,
        "out": "scam-dialogue_all.csv",
    },
]


def sha256(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def fetch(source: dict, force: bool) -> Path:
    target_dir = RAW / source["id"]
    target = target_dir / source["out"]
    if target.exists() and not force:
        print(f"{source['id']}: present at {target}, skipping (use --force to refresh)")
        return target
    work = Path(tempfile.mkdtemp(prefix=f"lookout-eval-{source['id']}-"))
    try:
        request = urllib.request.Request(source["url"], headers={"User-Agent": "lookout-eval/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            blob = response.read()
        (work / "download.bin").write_bytes(blob)
        digest = sha256(blob)
        if digest != source["sha256"]:
            raise SystemExit(f"{source['id']}: sha256 mismatch, got {digest}, expected {source['sha256']}")
        if source["zip_member"]:
            with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                data = archive.read(source["zip_member"])
        else:
            data = blob
        target_dir.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        print(f"{source['id']}: wrote {target} ({len(data)} bytes, sha256 {sha256(data)})")
        return target
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="re-download even if the file exists")
    args = parser.parse_args()
    for source in SOURCES:
        fetch(source, args.force)


if __name__ == "__main__":
    main()
