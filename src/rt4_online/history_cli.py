"""Terminal and JSON presentation for operator-owned archive history."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from textwrap import fill
from types import SimpleNamespace
from zipfile import BadZipFile

from . import archive_history as history
from .archive import ArchiveConfigError
from .molecule_write import normalize


class HistoryError(ValueError):
    """Fixed operator messages only. Do not echo configuration or internal paths."""


def instant(text):
    try:
        value = datetime.fromisoformat(text)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError("Use an ISO date or timestamp. Default zone is UTC.") from None


def main(prog, dispatch):
    parser = argparse.ArgumentParser(
        prog=(prog or Path(sys.argv[0]).name) + " history", allow_abbrev=False,
        description="Find private FITS versions, newest first. In a terminal, choose a number to preview. "
                    "Only verified MOLECULE corrections can be restored after explicit approval. "
                    "Without a terminal, history only lists or inspects.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--list", action="store_true", help="List transactions without prompting")
    action.add_argument("--show", metavar="TX", help="Inspect one exact transaction ID without prompting")
    parser.add_argument("--since", type=instant, help="Inclusive UTC date or ISO timestamp")
    parser.add_argument("--until", type=instant, help="Exclusive UTC date or ISO timestamp")
    parser.add_argument("--product", help="Limit review to matching relative paths or incoming names (substring)")
    parser.add_argument("--source", help="Limit review to one FITS OBJECT (case insensitive)")
    parser.add_argument("--json", action="store_true", help="Read-only JSON output without prompts")
    args = parser.parse_args(sys.argv[2:])
    if args.since and args.until and args.since >= args.until:
        parser.error("--until must be later than --since")
    if any(v is not None and not v.strip() for v in (args.product, args.source, args.show)):
        parser.error("Provide a nonempty filter or transaction ID.")
    try:
        return dispatch("history", args)
    except HistoryError as exc:
        message = str(exc)
    except BlockingIOError:
        message = "Archive busy. Wait for the writer to finish and review again."
    except ArchiveConfigError:
        message = "Check pending transactions, archive configuration and current generation before retrying."
    except KeyboardInterrupt:
        message = "Interrupted. Check history and pending transactions before retrying."
    except (*history.INVALID, BadZipFile, RuntimeError):
        message = ("History verification failed. Check private state, permissions and current versions. "
                   "Run molecule-report if the audit is stale, then review again.")
    if args.json:
        print(json.dumps({"error": message}))
    else:
        print(message, file=sys.stderr)
    raise SystemExit(1)


def show_list(rows):
    if not rows:
        print("No matching archive transactions.")
    for number, row in enumerate(rows, 1):
        print(f"{number:3}. {row['utc'] or 'unknown time'}  {row['operation']}  {row['outcome']}")
        print(f"     {row['transaction']}  {row['restoration']}")
        if row["matched"]:
            print(f"     {row['matched']} of {row['files']} FITS  {row['destinations'][0]}")
            print(fill("     OBJECT  " + ", ".join(row["sources"]), width=79, subsequent_indent="       "))


def show_preview(details):
    print(f"\n{details['operation']}  {details['utc'] or 'unknown time'}  {details['outcome']}")
    print(f"Transaction  {details['transaction']}")
    if details["restore"]:
        print(f"Restores  {details['restore']}")
    for item in details["products"]:
        print(f"\n{item['destination']}  OBJECT {item['source']}")
        flag = "flagged" if item["flagged_at_commit"] else "active"
        print(f"  {item['transition']}  {flag} at transaction time")
        if "spectral_match" in item:
            print("  Spectral digest  " + ("unchanged" if item["spectral_match"] else "changed"))
        if item["incoming"]:
            print(f"  Incoming  {item['incoming']}")
        print("  Previous  " + item["previous_sha256"])
        print("  Recorded  " + item["new_sha256"])
        print("  Live      " + (item["current_sha256"] or "unavailable"))
        print("  Backup    " + item["backup"] + (" verified" if item["backup_verified"] else " unverified"))
        for key, title in (("previous_labels", "Previous"), ("new_labels", "Recorded")):
            if item[key]:
                print(f"  {title} MOLECULE  " + ", ".join(f"HDU {hdu} {value!r}" for hdu, value in item[key]))
        if item["reasons"]:
            print("  Excluded  " + ", ".join(item["reasons"]))
    print(f"\n{details['files']} FITS in transaction, {details['matched']} matching, "
          f"{details['eligible']} eligible for CLI restoration.")
    for note in details["guidance"]:
        print(fill(note, width=79))
    if details["available"]:
        print("Restore the verified originals for the matching files only.\n"
              "Save current FITS as a new version and refresh the index. Flags stay unchanged.")


def choose(prompt):
    try:
        return input(prompt).strip().lower()
    except (KeyboardInterrupt, EOFError):
        return "q"


def run(root, state, args, values):
    index = state / "index.zip"
    interactive = not (args.show or args.list or args.json) and sys.stdin.isatty() and sys.stdout.isatty()
    while True:
        entries = history.discover(root, index)
        choices = []
        for entry in entries:
            if args.show and entry.transaction != args.show:
                continue
            if args.since and (not entry.utc or entry.utc < args.since):
                continue
            if args.until and (not entry.utc or entry.utc >= args.until):
                continue
            selected = history.matches(entry, args.product, args.source)
            if selected or not (args.product or args.source):
                choices.append((entry, selected))
        if args.show and not choices:
            raise HistoryError("No matching transaction. Check filters and use history --list.")
        if not args.show:
            rows = [entry.summary(selected) for entry, selected in choices]
            if args.json:
                print(json.dumps({"transactions": rows}))
                return
            show_list(rows)
            if not interactive or not choices:
                return
            answer = choose("Transaction number [Enter to quit]: ")
            if answer in ("", "q"):
                print("Cancelled. No changes.")
                return
            if not answer.isascii() or not answer.isdecimal() or len(answer) > 9 or not 1 <= int(answer) <= len(choices):
                print("Choose a listed number or press Enter to quit.")
                continue
            entry, selected = choices[int(answer) - 1]
        else:
            (entry, selected), = choices
        if any(os.path.lexists(state / name) for name in ("index.zip.flags-pending", "index.zip.import-pending")):
            raise HistoryError("Pending archive transaction. Preserve the journal and follow write-side recovery first.")
        review = history.preview(root, index, values, entry, selected)
        if args.json:
            print(json.dumps(review.details))
            return
        show_preview(review.details)
        if not interactive:
            return
        if review.details["available"]:
            answer = choose(f"Restore {review.details['eligible']} FITS? [y/N] (b for list): ")
        else:
            answer = choose("Return to list? [b, Enter to quit]: ")
        if answer == "b":
            continue
        if not review.details["available"] or answer not in ("y", "yes"):
            print("Cancelled. No changes.")
            return
        options = SimpleNamespace(restore=entry.transaction, apply=True, manifest=None, acknowledge_conflict=False,
                                  observation=[sha256(name.encode()).hexdigest() for name in review.observations],
                                  source=None, transition=None, band=None, status=None)
        return normalize(root, state, options, values, review=review)
