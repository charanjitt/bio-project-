"""Thin wrapper forwarding to root cleanup_job.py."""

from cleanup_job import main

if __name__ == "__main__":
    raise SystemExit(main())
