"""Launch both the FastAPI backend (port 8000) and Vite frontend (port 5173) together."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def main() -> int:
    uvicorn_bin = ROOT_DIR / ".venv" / "bin" / "uvicorn"
    if not uvicorn_bin.exists():
        print(f"Missing virtualenv uvicorn at {uvicorn_bin}", file=sys.stderr)
        return 1

    backend_cmd = [str(uvicorn_bin), "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--reload"]
    frontend_cmd = ["npm", "--prefix", str(ROOT_DIR / "frontend"), "run", "dev"]

    backend_proc = subprocess.Popen(backend_cmd, cwd=ROOT_DIR)
    frontend_proc = subprocess.Popen(frontend_cmd, cwd=ROOT_DIR)
    procs = [backend_proc, frontend_proc]

    def shutdown(*_args: object) -> None:
        for proc in procs:
            if proc.poll() is None:
                proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    try:
        # Exit if either process stops unexpectedly
        while all(p.poll() is None for p in procs):
            os.waitpid(-1, 0)
    except (ChildProcessError, KeyboardInterrupt):
        pass
    finally:
        shutdown()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
