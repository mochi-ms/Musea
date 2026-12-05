"""Entrypoint script for Lyra (both dev execution and PyInstaller bundle)."""

import sys
from lyra.app import run_app


if __name__ == "__main__":
    sys.exit(run_app())
