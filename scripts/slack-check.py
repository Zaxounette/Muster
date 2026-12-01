"""Read-only Slack capability check for a live tenant.

Usage:
    set MUSTER_SLACK_TOKEN=xoxb-...
    python scripts/slack-check.py
    python scripts/slack-check.py --group sales-emea --email person@example.com

Reads ``auth.test``, ``users.list`` and ``usergroups.list``. It never writes to
Slack and never prints member email addresses, so the output is safe to paste
into a ticket. The token comes from the environment and is not stored.
"""

from __future__ import annotations

import argparse
import os
import sys

import httpx

from muster.connectors.base import ConnectorError
from muster.connectors.slack import SlackConnector, SlackCoverageGap


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only Slack tenant check")
    parser.add_argument("--group", help="user group handle to inspect, e.g. sales-emea")
    parser.add_argument("--email", help="work email to match against the seat list")
    args = parser.parse_args()

    token = os.environ.get("MUSTER_SLACK_TOKEN", "")
    if not token:
        print("MUSTER_SLACK_TOKEN is not set", file=sys.stderr)
        return 2

    response = httpx.get(
        "https://slack.com/api/auth.test",
        headers={"Authorization": f"Bearer {token}"},
        timeout=20,
    )
    try:
        body = response.json()
    except ValueError:
        print("auth.test returned a non-JSON body", file=sys.stderr)
        return 1
    if not body.get("ok"):
        print(f"auth.test failed: {body.get('error', 'unknown')}", file=sys.stderr)
        return 1

    print(f"workspace: {body.get('team')} ({body.get('team_id')})")
    print(f"bot: {body.get('user')} ({body.get('bot_id')})")
    print(f"scopes: {response.headers.get('x-oauth-scopes', '<none>')}")

    connector = SlackConnector(token)

    try:
        users = connector.users()
    except ConnectorError as exc:
        print(f"users.list failed: {exc}", file=sys.stderr)
        return 1

    humans = [
        user for user in users
        if not user.get("is_bot")
        and not user.get("deleted")
        and user.get("id") != "USLACKBOT"
    ]
    with_email = [
        user for user in humans
        if (user.get("profile") or {}).get("email")
    ]
    print(
        f"accounts: {len(users)} total, {len(humans)} active humans, "
        f"{len(with_email)} with email"
    )

    if args.email:
        found = connector.find_user(args.email)
        print(f"seat match for {args.email}: {'found' if found else 'not found'}")

    try:
        groups = connector.user_groups()
    except SlackCoverageGap as exc:
        print(f"user groups: unavailable ({exc})")
        return 0
    except ConnectorError as exc:
        print(f"usergroups.list failed: {exc}", file=sys.stderr)
        return 1

    print(f"user groups: {len(groups)}")
    for group in groups:
        handle = group.get("handle") or group.get("name")
        if group.get("auto_type"):
            kind = f"built-in ({group['auto_type']})"
        elif group.get("date_delete"):
            kind = "disabled"
        else:
            kind = "workspace"
        print(
            f"  @{handle} - {len(group.get('users') or [])} members - {kind}"
        )

    if args.group:
        handle = args.group.lstrip("@")
        members = connector.user_group_members(handle)
        if members is None:
            print(f"group @{handle}: not found")
        else:
            print(f"group @{handle}: {len(members)} members")
            if args.email:
                state = "member" if args.email.lower() in members else "not a member"
                print(f"  {args.email}: {state}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
