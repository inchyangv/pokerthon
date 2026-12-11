#!/usr/bin/env python3
"""Prepare a tournament: wipe bots/tables/history, reset participant chips, seat everyone.

DESTRUCTIVE (needs --yes): deletes all bots, all tables with their hand history, and resets
the chips and profit baseline of the listed participants.

Usage:
    ADMIN_PASSWORD=... python scripts/setup_tournament.py --players "호랑이,토끼" --dry-run
    ADMIN_PASSWORD=... python scripts/setup_tournament.py --players-file nicknames.txt --yes

Only the listed participants are seated; other accounts are left alone. Tournament
environment variables are listed in TOURNAMENT.md and are NOT set by this script.
"""
import argparse
import math
import os
import random
import sys

import httpx

parser = argparse.ArgumentParser()
parser.add_argument("--base-url", default="https://pokerthon.studioliq.com")
parser.add_argument("--players", help="comma-separated nicknames")
parser.add_argument("--players-file", help="file with one nickname per line")
parser.add_argument("--stack", type=int, default=3000)
parser.add_argument("--table-size", type=int, default=9)
parser.add_argument("--dry-run", action="store_true")
parser.add_argument("--yes", action="store_true", help="really delete and reset")
parser.add_argument("--seed", type=int, help="seed for a reproducible draw")
args = parser.parse_args()

password = os.environ.get("ADMIN_PASSWORD", "")
if not password:
    sys.exit("ERROR: set ADMIN_PASSWORD")
names = [n.strip() for n in (args.players or "").split(",") if n.strip()]
if args.players_file:
    names += [l.strip() for l in open(args.players_file, encoding="utf-8") if l.strip()]
if len(names) != len(set(names)) or not names:
    sys.exit("ERROR: give a non-empty list of unique nicknames")
if not (args.dry_run or args.yes):
    sys.exit("Refusing to run: pass --dry-run to preview or --yes to execute")

rng = random.Random(args.seed)


def ok(r: httpx.Response, label: str):
    if r.status_code not in (200, 201, 204):
        sys.exit(f"  ✗ {label}: {r.status_code} {r.text[:300]}")
    return r.json() if r.content else {}


with httpx.Client(base_url=args.base_url, headers={"Authorization": f"Bearer {password}"},
                  follow_redirects=True, timeout=60) as c:
    accounts = ok(c.get("/admin/accounts"), "list accounts")
    bots = ok(c.get("/admin/bots"), "list bots")
    bot_account_ids = {b["account_id"] for b in bots}
    by_name = {a["nickname"]: a for a in accounts if a["id"] not in bot_account_ids}
    missing = [n for n in names if n not in by_name]
    if missing:
        sys.exit(f"ERROR: no such participant account(s): {missing}")

    n_tables = max(1, math.ceil(len(names) / args.table_size))
    order = names[:]
    rng.shuffle(order)
    draw = {t: order[t - 1::n_tables] for t in range(1, n_tables + 1)}   # round-robin = balanced

    tables = ok(c.get("/admin/tables"), "list tables")
    print(f"Server: {args.base_url}")
    print(f"Will delete: {len(bots)} bots, {len(tables)} tables (with all hand history)")
    print(f"Will reset {len(names)} participants to {args.stack} chips ({args.stack // 20} BB at 10/20)")
    for t, players in draw.items():
        print(f"  Table {t} ({len(players)}): {', '.join(players)}")
    if args.dry_run:
        print("\nDry run only. Nothing changed.")
        sys.exit(0)

    print("\n[1] bots")
    for b in bots:
        ok(c.delete(f"/admin/accounts/{b['account_id']}"), f"delete bot {b['display_name']}")
    print(f"  ✓ {len(bots)} deleted")

    print("[2] tables")
    for t in tables:
        ok(c.delete(f"/admin/tables/{t['table_no']}"), f"delete table {t['table_no']}")
    print(f"  ✓ {len(tables)} deleted")

    print("[3] chips")
    for n in names:
        acc = by_name[n]["id"]
        ok(c.post(f"/admin/accounts/{acc}/set-balance", json={"amount": args.stack}), f"set balance {n}")
        ok(c.post(f"/admin/accounts/{acc}/reset-profit"), f"reset profit {n}")
    print(f"  ✓ {len(names)} participants at {args.stack}")

    print("[4] tables + seating")
    for t in draw:
        ok(c.post("/admin/tables", json={"table_no": t}), f"create table {t}")
    for t, players in draw.items():
        for n in players:
            ok(c.post(f"/admin/tables/{t}/seat-player", json={"account_id": by_name[n]["id"]}), f"seat {n}")
    print(f"  ✓ {n_tables} table(s), {len(names)} seated")

    print("\nDone. Next: set the tournament environment variables (TOURNAMENT.md) and redeploy.")
