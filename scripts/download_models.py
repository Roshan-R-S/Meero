#!/usr/bin/env python3
"""Explicitly download and verify a local model asset.

Supported model targets
-----------------------
  vosk        Download and verify a Vosk STT model zip
  whisper     Download a faster-whisper model directory
  silero-vad  Download the Silero VAD ONNX model for browser-side VAD
              (placed in frontend/public/ so Vite serves it at /silero_vad.onnx)
  xtts        Download and initialize the Coqui XTTS v2 model

Usage examples:
  python scripts/download_models.py --model silero-vad
  python scripts/download_models.py --model xtts
  python scripts/download_models.py --url <url> --dest <path> --sha256 <hash>
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# ── Silero VAD ONNX ──────────────────────────────────────────────────────────
# Silero VAD v5 ONNX model — served at /silero_vad.onnx in the frontend.
# Source: https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx
SILERO_VAD_URL = (
    "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx"
)
SILERO_VAD_SHA256 = "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"
SILERO_VAD_DEST = PROJECT_ROOT / "frontend" / "public" / "silero_vad.onnx"
# ─────────────────────────────────────────────────────────────────────────────


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_extract(archive_path: Path, destination: Path) -> None:
    root = destination.resolve()
    with zipfile.ZipFile(archive_path) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > 12 * 1024**3:
            raise ValueError("Archive exceeds extraction limit")
        for member in archive.infolist():
            target = (destination / member.filename).resolve()
            if target != root and root not in target.parents:
                raise RuntimeError(f"Unsafe archive path: {member.filename}")
        archive.extractall(destination)


def download(url: str, destination: Path, expected_sha256: str, extract_zip: bool) -> None:
    destination = destination.resolve()
    with tempfile.TemporaryDirectory(prefix="meero-model-") as temp_name:
        temp_dir = Path(temp_name)
        downloaded = temp_dir / "download"
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or len(expected_sha256) != 64
        ):
            raise ValueError("An HTTPS origin and pinned SHA-256 digest are required")

        class VerifiedRedirects(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                next_url = urlsplit(newurl)
                allowed = {parsed.netloc}
                if parsed.hostname == "github.com":
                    allowed.update(
                        {"raw.githubusercontent.com", "release-assets.githubusercontent.com"}
                    )
                if next_url.scheme != "https" or next_url.netloc not in allowed:
                    raise ValueError("Unapproved download redirect")
                return super().redirect_request(req, fp, code, msg, headers, newurl)

        with (
            urllib.request.build_opener(VerifiedRedirects()).open(url, timeout=30) as response,
            downloaded.open("wb") as output,
        ):
            while chunk := response.read(1024 * 1024):
                if output.tell() + len(chunk) > 8 * 1024**3:
                    raise ValueError("Download exceeds model size limit")
                output.write(chunk)
        actual = sha256_file(downloaded)
        if actual.lower() != expected_sha256.lower():
            raise RuntimeError("Model checksum mismatch")

        staging = destination.with_name(f"{destination.name}.tmp")
        if staging.exists():
            shutil.rmtree(staging) if staging.is_dir() else staging.unlink()
        if extract_zip:
            staging.mkdir(parents=True)
            safe_extract(downloaded, staging)
        else:
            staging.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(downloaded, staging)
        if destination.exists():
            shutil.rmtree(destination) if destination.is_dir() else destination.unlink()
        staging.replace(destination)
    print(f"Installed verified local model at {destination}")


def download_silero_vad() -> None:
    """Download the Silero VAD ONNX model to frontend/public/silero_vad.onnx."""
    if SILERO_VAD_DEST.exists():
        print(f"Silero VAD model already present at {SILERO_VAD_DEST}")
        actual = sha256_file(SILERO_VAD_DEST)
        if actual != SILERO_VAD_SHA256:
            raise RuntimeError("Existing Silero model checksum mismatch")
        print(f"  SHA-256: {actual}")
        return
    download(SILERO_VAD_URL, SILERO_VAD_DEST, SILERO_VAD_SHA256, extract_zip=False)


def download_xtts() -> None:
    """Download and cache the official XTTS v2 model weights."""
    try:
        from TTS.api import TTS

        print("Downloading and initializing Coqui XTTS v2 model...")
        TTS("tts_models/multilingual/multi-dataset/xtts_v2", gpu=False)
        print("XTTS v2 model initialized and verified successfully.")
    except ImportError:
        print(
            "Coqui TTS is not installed in this environment. Run: pip install -r requirements-voice.txt",
            file=sys.stderr,
        )
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--model", choices=["silero-vad", "xtts"], help="Named model shortcut to download"
    )
    parser.add_argument("--url", help="Direct download URL (use with --dest and --sha256)")
    parser.add_argument("--dest", type=Path, help="Destination path for the downloaded file")
    parser.add_argument("--sha256", help="Expected SHA-256 checksum of the downloaded file")
    parser.add_argument(
        "--extract-zip", action="store_true", help="Extract a zip archive after download"
    )
    args = parser.parse_args(argv)

    try:
        if args.model == "silero-vad":
            download_silero_vad()
        elif args.model == "xtts":
            download_xtts()
        elif args.url and args.dest and args.sha256:
            download(args.url, args.dest, args.sha256, args.extract_zip)
        else:
            parser.print_help()
            print("\nAvailable named models:")
            print(
                "  silero-vad  Silero VAD ONNX model for browser-side auto end-of-speech detection"
            )
            print("  xtts        Coqui XTTS v2 multilingual voice cloning model")
            return 1
        return 0
    except Exception as exc:
        print(f"Model setup failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
