"""CLI helper to create initial verification_admin and system_admin accounts."""

from __future__ import annotations

import argparse
import getpass

from src.auth.service import bootstrap_admin
from src.db.init_db import init_database


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap an admin account.")
    parser.add_argument("--email", required=True, help="Admin login email.")
    parser.add_argument("--name", required=True, help="Full name of the administrator.")
    parser.add_argument(
        "--subrole",
        required=True,
        choices=["verification_admin", "system_admin"],
        help="Admin sub-role.",
    )
    parser.add_argument("--password", default=None, help="Optional password (prompts if omitted).")
    args = parser.parse_args()

    init_database()
    password = args.password or getpass.getpass("Admin password (min 8 chars, upper+lower+digit): ")
    admin_id = bootstrap_admin(
        email=args.email,
        full_name=args.name,
        password=password,
        admin_subrole=args.subrole,
    )
    print(f"Created {args.subrole} account (user_id={admin_id}) for {args.email}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
