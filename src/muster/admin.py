"""Operator CLI for accounts.

Examples:
    python -m muster.admin create-user --email ops@example.com \
        --role tenant_admin --name "Ops Lead"
    python -m muster.admin set-role --email ops@example.com --role auditor
    python -m muster.admin list-users
    python -m muster.admin bootstrap --email ops@example.com

Pass --password to stay non-interactive (CI/first boot); otherwise the CLI
prompts twice and never echoes the value.
"""
from __future__ import annotations

import argparse
import getpass
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import record
from .auth import create_local_user, ensure_bootstrap_admin, find_user_by_email
from .config import settings
from .db import get_session_factory, init_db
from .models import User
from .security import ROLES as BUILTIN_ROLE_NAMES
from .security import hash_password, normalize_role, role_catalog


def _password(value: str | None) -> str:
    if value:
        return value
    first = getpass.getpass("Password: ")
    second = getpass.getpass("Repeat password: ")
    if first != second:
        raise SystemExit("passwords do not match")
    return first


def _find_user(session: Session, email: str) -> User:
    user = find_user_by_email(session, email)
    if user is None:
        raise SystemExit(f"no user with email {email} in tenant {settings.tenant}")
    return user


def cmd_create_user(args: argparse.Namespace, session: Session) -> int:
    user = create_local_user(
        session,
        email=args.email,
        password=_password(args.password),
        role=args.role,
        name=args.name or "",
    )
    record(
        session,
        "admin.user_create",
        actor_email="cli",
        target_type="user",
        target_id=user.id,
        detail={"role": user.role, "email": user.email},
    )
    session.commit()
    print(f"created {user.email} ({user.role}) id={user.id}")
    return 0


def cmd_set_password(args: argparse.Namespace, session: Session) -> int:
    user = _find_user(session, args.email)
    user.password_hash = hash_password(_password(args.password))
    user.source = "local"
    record(
        session,
        "admin.password_reset",
        actor_email="cli",
        target_type="user",
        target_id=user.id,
        detail={"email": user.email},
    )
    session.commit()
    print(f"password updated for {user.email}")
    return 0


def cmd_set_role(args: argparse.Namespace, session: Session) -> int:
    user = _find_user(session, args.email)
    previous = user.role
    catalog = role_catalog(session)
    if args.role.strip().lower() not in catalog:
        print(f"unknown role: {args.role} (roles: {', '.join(catalog)})", file=sys.stderr)
        return 2
    user.role = normalize_role(args.role, catalog=catalog)
    user.role_source = "admin"
    record(
        session,
        "user.role_change",
        actor_email="cli",
        target_type="user",
        target_id=user.id,
        detail={"from": previous, "to": user.role, "via": "cli"},
    )
    session.commit()
    print(f"{user.email}: {previous} -> {user.role}")
    return 0


def cmd_disable(args: argparse.Namespace, session: Session) -> int:
    user = _find_user(session, args.email)
    user.disabled = not args.enable
    record(
        session,
        "admin.user_disable" if args.enable is False else "admin.user_enable",
        actor_email="cli",
        target_type="user",
        target_id=user.id,
        detail={"email": user.email},
    )
    session.commit()
    print(f"{user.email}: disabled={user.disabled}")
    return 0


def cmd_list_users(args: argparse.Namespace, session: Session) -> int:
    users = session.scalars(
        select(User).where(User.tenant == settings.tenant).order_by(User.email)
    ).all()
    if not users:
        print("no users")
        return 0
    for user in users:
        state = "disabled" if user.disabled else "active"
        last = user.last_login_at.isoformat(timespec="minutes") if user.last_login_at else "never"
        print(f"{user.email:40} {user.role:16} {user.source:6} {state:8} last={last}")
    return 0


def cmd_bootstrap(args: argparse.Namespace, session: Session) -> int:
    if args.email:
        settings.bootstrap_admin_email = args.email
    if args.password:
        settings.bootstrap_admin_password = args.password
    user = ensure_bootstrap_admin(session)
    if user is None:
        print("bootstrap skipped: users already exist or credentials are missing/short")
        return 1
    print(f"created bootstrap admin {user.email} ({user.role})")
    return 0


def cmd_rotate_secrets(_args: argparse.Namespace, session: Session) -> int:
    """#37: re-encrypt stored connector secrets with the first MUSTER_SECRET_KEY key."""
    from .connector_store import SecretError, rotate_secrets

    try:
        count = rotate_secrets(session)
    except SecretError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"re-encrypted {count} stored secret(s) with the first key; you can now remove the old keys")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="muster.admin",
        description="Manage Muster local accounts and roles.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create-user", help="create a local account")
    create.add_argument("--email", required=True)
    create.add_argument("--name", default="")
    create.add_argument("--role", default="viewer", choices=BUILTIN_ROLE_NAMES)
    create.add_argument("--password", help="non-interactive password")
    create.set_defaults(func=cmd_create_user)

    password = sub.add_parser("set-password", help="reset a local password")
    password.add_argument("--email", required=True)
    password.add_argument("--password", help="non-interactive password")
    password.set_defaults(func=cmd_set_password)

    role = sub.add_parser("set-role", help="change a user's role")
    role.add_argument("--email", required=True)
    role.add_argument("--role", required=True, help="a built-in or custom role")
    role.set_defaults(func=cmd_set_role)

    disable = sub.add_parser("disable", help="disable or re-enable a user")
    disable.add_argument("--email", required=True)
    disable.add_argument(
        "--enable", action="store_true", help="re-enable instead of disabling"
    )
    disable.set_defaults(func=cmd_disable)

    listing = sub.add_parser("list-users", help="list accounts in this tenant")
    listing.set_defaults(func=cmd_list_users)

    bootstrap = sub.add_parser(
        "bootstrap", help="create the first admin from MUSTER_BOOTSTRAP_ADMIN_*"
    )
    bootstrap.add_argument("--email")
    bootstrap.add_argument("--password", help="non-interactive password")
    bootstrap.set_defaults(func=cmd_bootstrap)

    rotate = sub.add_parser(
        "rotate-secrets", help="re-encrypt stored secrets with the first MUSTER_SECRET_KEY key"
    )
    rotate.set_defaults(func=cmd_rotate_secrets)

    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    init_db()
    session = get_session_factory()()
    try:
        return int(args.func(args, session))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
