"""Small CLI for managing tenants and users in the local SQLite auth store.

Examples:
    python scripts/manage_auth.py list-users t1
    python scripts/manage_auth.py create-tenant acme
    python scripts/manage_auth.py create-user acme alice --password "strong-pass-123" --role agent
    python scripts/manage_auth.py set-password t1 admin --password "new-admin-pass"
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentapp.auth import AuthService, AuthValidationError, DuplicateUserError  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage tenants/users for wechat-ai-agent")
    parser.add_argument("--data-dir", default=os.environ.get("AICS_DATA_DIR", str(ROOT / "data")))
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("list-users")
    p.add_argument("tenant")

    p = sub.add_parser("create-tenant")
    p.add_argument("tenant")
    p.add_argument("--name", default=None)

    p = sub.add_parser("create-user")
    p.add_argument("tenant")
    p.add_argument("username")
    p.add_argument("--password", required=True)
    p.add_argument("--role", choices=("admin", "agent"), default="agent")

    p = sub.add_parser("set-password")
    p.add_argument("tenant")
    p.add_argument("username")
    p.add_argument("--password", required=True)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    db_path = Path(args.data_dir) / "state.db"
    auth = AuthService(db_path, seed_demo=True)
    try:
        if args.command == "list-users":
            users = auth.list_users(args.tenant)
            if not users:
                print(f"no users in tenant {args.tenant}")
            for user in users:
                print(f"{user['id']}\t{user['tenant_id']}\t{user['username']}\t{user['role']}\tactive={user['active']}")
        elif args.command == "create-tenant":
            print(auth.create_tenant(args.tenant, args.name))
        elif args.command == "create-user":
            print(auth.create_user(args.tenant, args.username, args.password, args.role))
        elif args.command == "set-password":
            if not auth.set_password(args.tenant, args.username, args.password):
                print("user not found", file=sys.stderr)
                return 1
            print("password updated; existing sessions for this user were revoked")
    except (DuplicateUserError, AuthValidationError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
