"""Download the models chosen for this machine (resumable, skips what exists).

Usage:  .venv\\Scripts\\python setup\\download_models.py [--skip-images] [--skip-ollama]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.downloads import run  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(run(skip_images="--skip-images" in sys.argv, skip_ollama="--skip-ollama" in sys.argv))
