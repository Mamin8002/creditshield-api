from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
from pathlib import Path

URL = "https://huggingface.co/ggml-org/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf"
SHA256 = "d2387ca2dbfee2ffabce7120d3770dadca0b293052bc2f0e138fdc940d9bc7b5"
DEST = Path(__file__).resolve().parent / "models" / "Qwen3-1.7B-Q4_K_M.gguf"


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    DEST.parent.mkdir(parents=True, exist_ok=True)
    if DEST.exists() and digest(DEST) == SHA256:
        print(f"Qwen3 model already present and verified: {DEST}")
        return
    partial = DEST.with_suffix(DEST.suffix + ".part")
    partial.unlink(missing_ok=True)
    print("Downloading Qwen3-1.7B-Q4_K_M (GGUF, approx. 1.28 GB)...", flush=True)
    request = urllib.request.Request(URL, headers={"User-Agent": "CreditShield-MVP/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as out:
        total = int(response.headers.get("Content-Length", 0))
        received = 0
        while True:
            chunk = response.read(8 * 1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
            received += len(chunk)
            if total:
                print(f"\rDownloaded {received / total:.1%}", end="", flush=True)
    actual = digest(partial)
    if actual != SHA256:
        partial.unlink(missing_ok=True)
        raise SystemExit(f"SHA-256 mismatch: expected {SHA256}, got {actual}")
    os.replace(partial, DEST)
    print(f"\nQwen3 downloaded and SHA-256 verified: {DEST}")


if __name__ == "__main__":
    main()
