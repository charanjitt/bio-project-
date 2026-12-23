"""Initialize the database, private directories, and initial admin accounts."""

from __future__ import annotations

import argparse
import getpass
import os

from src.auth.service import bootstrap_admin
from src.db.connection import get_db
from src.db.init_db import init_database


def _admin_exists(subrole: str, database_url: str | None = None) -> bool:
    with get_db(database_url) as db:
        row = db.fetchone(
            "SELECT id FROM users WHERE role = 'admin' AND admin_subrole = ? LIMIT 1",
            (subrole,),
        )
    return row is not None


def setup_database_and_admins(
    *,
    verif_email: str | None = None,
    verif_name: str = "Verification Officer",
    verif_password: str | None = None,
    sys_email: str | None = None,
    sys_name: str = "System Officer",
    sys_password: str | None = None,
    database_url: str | None = None,
) -> dict[str, int | None]:
    """Create schema + private storage folders and seed initial admins if provided."""
    init_database(database_url)
    created: dict[str, int | None] = {"verification_admin_id": None, "system_admin_id": None}

    if verif_email and verif_password and not _admin_exists("verification_admin", database_url):
        created["verification_admin_id"] = bootstrap_admin(
            email=verif_email,
            full_name=verif_name,
            password=verif_password,
            admin_subrole="verification_admin",
            database_url=database_url,
        )

    if sys_email and sys_password and not _admin_exists("system_admin", database_url):
        created["system_admin_id"] = bootstrap_admin(
            email=sys_email,
            full_name=sys_name,
            password=sys_password,
            admin_subrole="system_admin",
            database_url=database_url,
        )

    return created


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create database schema, private folders, and initial admin accounts."
    )
    parser.add_argument("--verif-email", default=os.getenv("BOOTSTRAP_VERIF_ADMIN_EMAIL"))
    parser.add_argument("--verif-name", default="Verification Officer")
    parser.add_argument("--verif-password", default=os.getenv("BOOTSTRAP_VERIF_ADMIN_PASSWORD"))
    parser.add_argument("--sys-email", default=os.getenv("BOOTSTRAP_SYS_ADMIN_EMAIL"))
    parser.add_argument("--sys-name", default="System Officer")
    parser.add_argument("--sys-password", default=os.getenv("BOOTSTRAP_SYS_ADMIN_PASSWORD"))
    parser.add_argument(
        "--skip-admin",
        action="store_true",
        help="Initialize schema and folders only without prompting for admin credentials.",
    )
    args = parser.parse_args()

    init_database()
    print("Database schema and private storage directories initialized.")

    if args.skip_admin:
        return 0

    verif_email = args.verif_email
    verif_pw = args.verif_password
    if not _admin_exists("verification_admin") and not verif_email:
        verif_email = input("Enter email for first verification_admin (leave blank to skip): ").strip() or None
    if verif_email and not verif_pw and not _admin_exists("verification_admin"):
        verif_pw = getpass.getpass(f"Password for {verif_email} (min 8 chars, upper+lower+number): ")

    sys_email = args.sys_email
    sys_pw = args.sys_password
    if not _admin_exists("system_admin") and not sys_email:
        sys_email = input("Enter email for first system_admin (leave blank to skip): ").strip() or None
    if sys_email and not sys_pw and not _admin_exists("system_admin"):
        sys_pw = getpass.getpass(f"Password for {sys_email} (min 8 chars, upper+lower+number): ")

    res = setup_database_and_admins(
        verif_email=verif_email,
        verif_name=args.verif_name,
        verif_password=verif_pw,
        sys_email=sys_email,
        sys_name=args.sys_name,
        sys_password=sys_pw,
    )
    if res["verification_admin_id"]:
        print(f"Created verification_admin (user_id={res['verification_admin_id']}).")
    if res["system_admin_id"]:
        print(f"Created system_admin (user_id={res['system_admin_id']}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
