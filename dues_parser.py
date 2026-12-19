"""Parse the UT RecSports dues CSV and update Discord roles.

For each new Sport Club Dues credit, add the Member role and remove the
Prospective Member role from the Discord user named in the Notes column.

Config (environment variables, or a .env file in the working directory):
    DISCORD_BOT_TOKEN, DISCORD_GUILD_ID, MEMBER_ROLE_ID, PROSPECTIVE_ROLE_ID
"""

import argparse
import csv
import json
import os
import re
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

import requests
from dotenv import load_dotenv

DISCORD_API = "https://discord.com/api/v10"

# "Sport Club Dues - <discord username> - LAST, First (eid)"
NOTES_RE = re.compile(
    r"^Sport Club Dues - (?P<username>.+) - (?P<name>[^()]+?) \((?P<eid>[^)]+)\)\s*$"
)


@dataclass
class Row:
    row_id: int
    date: str
    notes: str
    type: str
    amount: Decimal


@dataclass
class ParsedRow:
    row: Row
    username: str
    name: str
    eid: str


class RowError(Exception):
    """A dues row that could not be processed; message is the failure reason."""


# --------------------------------------------------------------------------
# CSV parsing
# --------------------------------------------------------------------------

def read_rows(csv_path: Path) -> list[Row]:
    """Read all rows, oldest first. The row id is the last (unnamed) column."""
    rows = []
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader)
        col = {name: i for i, name in enumerate(header) if name}
        for raw in reader:
            if not raw or not raw[-1].strip().isdigit():
                continue
            rows.append(Row(
                row_id=int(raw[-1]),
                date=raw[col["Date"]],
                notes=raw[col["Notes"]],
                type=raw[col["Type"]],
                amount=Decimal(raw[col["Amount"]].replace("$", "").replace(",", "")),
            ))
    rows.sort(key=lambda r: r.row_id)
    return rows


def parse_row(row: Row, expected_amount: Decimal | None) -> ParsedRow:
    """Validate a dues row. Raises RowError with the failure reason."""
    if expected_amount is not None and row.amount != expected_amount:
        raise RowError(f"unexpected amount {row.amount} (expected {expected_amount})")
    m = NOTES_RE.match(row.notes)
    if not m:
        raise RowError("could not parse Notes")
    return ParsedRow(row, m["username"].strip(), m["name"].strip(), m["eid"].strip())


# --------------------------------------------------------------------------
# Discord
# --------------------------------------------------------------------------

class Discord:
    def __init__(self, token: str, guild_id: str, member_role: str, prospective_role: str):
        self.token = token
        self.guild_id = guild_id
        self.member_role = member_role
        self.prospective_role = prospective_role
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bot {token}",
            "User-Agent": "DuesParser (club-script, 1.0)",
        })

    def _request(self, method: str, path: str, params: dict | None = None) -> object:
        try:
            resp = self.session.request(method, DISCORD_API + path, params=params, timeout=15)
            resp.raise_for_status()
        except requests.HTTPError as e:
            raise RowError(f"Discord API error {e.response.status_code}: {e.response.text}")
        except requests.RequestException as e:
            raise RowError(f"Discord request failed: {e}")
        return resp.json() if resp.content else None

    def find_user_id(self, username: str) -> str:
        """Find a guild member by exact (case-insensitive) username."""
        results = self._request(
            "GET",
            f"/guilds/{self.guild_id}/members/search",
            params={"query": username, "limit": 10},
        )
        matches = [
            m for m in results
            if m["user"]["username"].lower() == username.lower()
        ]
        if not matches:
            raise RowError(f"Discord user '{username}' not found")
        if len(matches) > 1:
            raise RowError(f"multiple Discord users match '{username}'")
        return matches[0]["user"]["id"]

    def promote(self, username: str) -> None:
        user_id = self.find_user_id(username)
        base = f"/guilds/{self.guild_id}/members/{user_id}/roles"
        self._request("PUT", f"{base}/{self.member_role}")
        self._request("DELETE", f"{base}/{self.prospective_role}")


def discord_from_env() -> Discord:
    load_dotenv()  # reads .env if present; real environment variables take precedence
    names = ["DISCORD_BOT_TOKEN", "DISCORD_GUILD_ID", "MEMBER_ROLE_ID", "PROSPECTIVE_ROLE_ID"]
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        sys.exit(f"Missing environment variables: {', '.join(missing)}")
    return Discord(*(os.environ[n] for n in names))


# --------------------------------------------------------------------------
# State and output files
# --------------------------------------------------------------------------

def load_last_id(state_path: Path) -> int:
    if not state_path.exists():
        return 0
    return int(json.loads(state_path.read_text())["last_row_id"])


def write_csv(path: Path, rows: list[list[str]], append: bool) -> None:
    if not rows and append:
        return
    with open(path, "a" if append else "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("csv", type=Path, help="UT RecSports CSV export")
    ap.add_argument("--amount", required=True,
                    help="expected dues amount (e.g. 95 or 80.00), or 'skip' to skip the check")
    ap.add_argument("--dry-run", action="store_true",
                    help="report what would happen without calling Discord or saving state")
    ap.add_argument("--state", type=Path, default=Path("state.json"))
    ap.add_argument("--success-file", type=Path, default=Path("success.csv"))
    ap.add_argument("--failure-file", type=Path, default=Path("failure.csv"))
    args = ap.parse_args()

    expected = None
    if args.amount != "skip":
        try:
            expected = Decimal(args.amount.replace("$", ""))
        except InvalidOperation:
            ap.error(f"--amount must be a number or 'skip', got '{args.amount}'")
    last_id = load_last_id(args.state)
    new_rows = [r for r in read_rows(args.csv) if r.row_id > last_id]
    if not new_rows:
        print(f"No rows after id {last_id}.")
        return

    discord = None if args.dry_run else discord_from_env()
    successes, failures = [], []

    for row in new_rows:
        if row.type != "Credit (Income)" or not row.notes.startswith("Sport Club Dues"):
            continue
        try:
            parsed = parse_row(row, expected)
            if discord:
                discord.promote(parsed.username)
            else:
                print(f"[dry-run] would promote '{parsed.username}' ({parsed.eid}) from row {row.row_id}")
            successes.append([parsed.eid, parsed.name, row.date, row.row_id])
        except RowError as e:
            m = NOTES_RE.match(row.notes)
            eid, name = (m["eid"], m["name"]) if m else ("", "")
            failures.append([eid, name, row.date, row.row_id, str(e)])

    print(f"{len(successes)} succeeded, {len(failures)} failed "
          f"(rows {new_rows[0].row_id}-{new_rows[-1].row_id}).")

    if args.dry_run:
        for f in failures:
            print(f"[dry-run] FAIL row {f[3]}: {f[4]}")
        return

    write_csv(args.success_file, successes, append=True)
    write_csv(args.failure_file, failures, append=False)
    args.state.write_text(json.dumps({"last_row_id": new_rows[-1].row_id}))


if __name__ == "__main__":
    main()
