"""CLI: ``python -m smsgrid {serve,seed,selftest}``.

    serve     --port 8099 [--db PATH] [--host 127.0.0.1] [--reload]
    seed      [--force] [--db PATH]
    selftest  [--db PATH]
    export    --out FILE [--db PATH]          (CSV)
    backup    --password PW [--db PATH]
    restore   --password PW --in FILE [--db PATH]

Every command prints a single-line summary to stdout so ``scripts/run.sh``,
selftest and CI all have something machine-readable to grep.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

from . import config, db, extract, rules, service, store

log = logging.getLogger("smsgrid")


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _resolve_db(args: argparse.Namespace) -> Path:
    if getattr(args, "db", None):
        os.environ["SMSGRID_DB"] = str(Path(args.db).expanduser())
    return db.ensure_db()


# --------------------------------------------------------------------------
# serve
# --------------------------------------------------------------------------


def cmd_serve(args: argparse.Namespace) -> int:
    path = _resolve_db(args)
    import uvicorn

    log.info("SMSGrid %s serving on http://%s:%s (db=%s)", config.VERSION, args.host, args.port, path)
    uvicorn.run(
        "smsgrid.api:app",
        host=args.host,
        port=args.port,
        log_level="debug" if args.verbose else "info",
        reload=args.reload,
        access_log=not args.quiet,
    )
    return 0


# --------------------------------------------------------------------------
# seed
# --------------------------------------------------------------------------


def cmd_seed(args: argparse.Namespace) -> int:
    _resolve_db(args)
    with db.session() as con:
        db.migrate(con)
        result = service.load_seed(con, force=args.force)
        counts = store.counts(con)
    payload = {**result, "counts": counts}
    print(json.dumps(payload))
    if result.get("skipped"):
        log.info("database already has %s messages — nothing to do (use --force to reload)",
                 counts["messages"])
    else:
        log.info("seeded %s messages (%s total)", result["seeded"], counts["messages"])
    return 0


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------


def cmd_selftest(args: argparse.Namespace) -> int:
    """End-to-end: seed → classify → extract → ledger → search → backup."""
    _setup_logging(args.verbose)
    tmpdir = Path(tempfile.mkdtemp(prefix="smsgrid-selftest-"))
    target = Path(args.db).expanduser() if args.db else tmpdir / "selftest.db"
    os.environ["SMSGRID_DB"] = str(target)

    passed = 0
    failed: list[str] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        nonlocal passed
        if condition:
            passed += 1
            print(f"PASS  {name}{(' — ' + detail) if detail else ''}")
        else:
            failed.append(name)
            print(f"FAIL  {name}{(' — ' + detail) if detail else ''}")

    print(f"selftest db: {target}")

    with db.session() as con:
        db.migrate(con)
        seeded = service.load_seed(con, force=True)
        seeded_counts = store.counts(con)
        check("seed loads", seeded["messages"] > 60, f"{seeded['messages']} messages")

        # ---- classification ------------------------------------------------
        bank = rules.classify("VM-HDFCBANK", "Rs 2,499 debited from A/c XX4321. Avl Bal 12,345.67")
        check("bank debit classifies as transaction", bank["category"] == "transaction",
              f"{bank['category']} @ {bank['confidence']}")
        check("sender match is high confidence", bank["confidence"] >= 0.9,
              f"confidence={bank['confidence']}")
        offer = rules.classify("AD-MYNTRA", "FLAT 50% OFF. Use code SAVE50. Limited period offer.")
        check("offer classifies as promotion", offer["category"] == "promotion", offer["category"])
        spam = rules.classify("+919812345678", "You have won Rs 25,00,000. Claim your prize now.")
        check("prize scam classifies as spam", spam["category"] == "spam", spam["category"])
        chat = rules.classify("+919845012345", "Are you free for dinner at 8? Call me.")
        check("personal chat classifies as personal", chat["category"] == "personal", chat["category"])
        empty = rules.classify("", "")
        check("empty input is personal @ 0.35", empty["category"] == "personal"
              and abs(empty["confidence"] - 0.35) < 1e-6, str(empty["confidence"]))

        # ---- extraction ----------------------------------------------------
        otp = extract.extract("123456 is your OTP for HDFC login. Valid for 10 minutes.", "transaction")
        check("OTP extracted", bool(otp["codes"]) and otp["codes"][0]["code"] == "123456",
              str(otp["codes"]))
        txn = extract.extract(
            "Rs 2,499.00 debited from A/c XX4321 to VPA amazon@okhdfc. Avl Bal INR 12,345.67.",
            "transaction",
        )["transaction"]
        check("transaction extracted", bool(txn) and txn["amount"] == 2499.0 and txn["balance"] == 12345.67,
              str(txn))
        dlv = extract.extract("Your Flipkart order shipped via Ekart. Tracking ID FMPC2041883210. "
                              "Expected delivery tomorrow.", "order")["delivery"]
        check("delivery extracted", bool(dlv) and dlv["tracking_id"] == "FMPC2041883210", str(dlv))

        # ---- persisted pipeline --------------------------------------------
        ingest = service.ingest(
            con,
            sender="VM-HDFCBANK",
            body="Rs 1499.00 debited from A/c XX4321 on 05-12-2026 to VPA swiggy@ybl. Avl Bal 21,400.00",
        )
        check("ingest classifies", ingest["classification"]["category"] == "transaction",
              ingest["classification"]["category"])
        check("ingest writes a transaction row", bool(ingest["extracted"]["transaction"]),
              str(ingest["extracted"]["transaction"]))
        txn_rows = con.execute(
            "SELECT COUNT(*) FROM transactions WHERE message_id = ?", (ingest["message"]["id"],)
        ).fetchone()[0]
        check("transaction row landed in SQLite", txn_rows == 1, f"{txn_rows} row(s)")

        dup = service.ingest(con, sender="VM-HDFCBANK",
                             body="Rs 1499.00 debited from A/c XX4321 on 05-12-2026 to VPA swiggy@ybl. Avl Bal 21,400.00")
        check("duplicate ingest is detected", dup["duplicate"] is True, str(dup["duplicate"]))

        # ---- ledger --------------------------------------------------------
        ledger = store.ledger(con)
        check("ledger has transactions", ledger["summary"]["count"] > 0,
              f"{ledger['summary']['count']} txns")
        check("ledger debit total is positive", (ledger["summary"]["debit"] or 0) > 0,
              f"debit={ledger['summary']['debit']}")
        check("ledger net = credit - debit",
              abs((ledger["summary"]["net"] or 0)
                  - ((ledger["summary"]["credit"] or 0) - (ledger["summary"]["debit"] or 0))) < 0.01,
              f"net={ledger['summary']['net']}")

        # ---- codes ---------------------------------------------------------
        codes = store.list_codes(con, active=True, limit=500)
        check("active codes exist", len(codes) > 0, f"{len(codes)} codes")
        if codes:
            store.mark_code_used(con, codes[0]["id"])
            after = store.list_codes(con, active=True, limit=500)
            check("marking a code used removes it from active", len(after) == len(codes) - 1,
                  f"{len(codes)} → {len(after)}")

        # ---- search --------------------------------------------------------
        hits, total, took = store.search(con, "otp")
        check("search finds OTP messages", total > 0, f"{total} hits in {took}ms")
        hits2, total2, _ = store.search(con, "debited")
        check("search finds debited messages", total2 > 0, f"{total2} hits")

        # ---- aggregates ----------------------------------------------------
        stats = store.stats(con)
        live_counts = store.counts(con)
        check("stats counts every message", sum(stats["by_category"].values()) == live_counts["messages"],
              f"{sum(stats['by_category'].values())} of {live_counts['messages']} — {stats['by_category']}")
        check("stats has a 14-day series", len(stats["daily"]) == 14, f"{len(stats['daily'])} days")
        reminders = store.list_reminders(con)
        check("reminders extracted from seed", len(reminders) > 0, f"{len(reminders)} reminders")
        orders = store.list_orders(con)
        check("deliveries extracted from seed", len(orders) > 0, f"{len(orders)} orders")

        # ---- backup round-trip ---------------------------------------------
        export = service.export_backup(con, "correct horse battery staple")
        check("backup exports bytes", export["bytes"] > 1000, f"{export['bytes']} bytes")
        blob = service.last_backup(con)
        check("backup is retrievable", blob is not None and len(blob) == export["bytes"],
              f"{export['bytes']} bytes")

        try:
            service.decrypt_backup(blob or b"", "wrong password")
            check("wrong password is rejected", False, "no error raised")
        except ValueError:
            check("wrong password is rejected", True, "ValueError raised")

        before_messages = store.counts(con)["messages"]
        db.reset_all(con)
        check("reset empties the inbox", store.counts(con)["messages"] == 0,
              str(store.counts(con)["messages"]))
        restored = service.import_backup(con, password="correct horse battery staple", content_b64=None)
        check("restore brings the messages back", store.counts(con)["messages"] == before_messages,
              f"{store.counts(con)['messages']} of {before_messages}")
        check("restore report is populated", restored["imported"].get("messages", 0) > 60,
              str(restored["imported"].get("messages")))

        # ---- csv -----------------------------------------------------------
        csv_out = service.csv_text(con)
        check("csv export has a header and rows", csv_out.count("\n") > 60,
              f"{csv_out.count(chr(10))} lines")

    total_checks = passed + len(failed)
    print()
    if failed:
        print(f"SELFTEST FAILED — {passed}/{total_checks} checks passed; failed: {', '.join(failed)}")
        return 1
    print(f"SELFTEST PASSED — {passed}/{total_checks} checks passed")
    return 0


# --------------------------------------------------------------------------
# misc commands
# --------------------------------------------------------------------------


def cmd_export(args: argparse.Namespace) -> int:
    _resolve_db(args)
    with db.session() as con:
        db.migrate(con)
        text = service.csv_text(con)
    Path(args.out).expanduser().write_text(text, encoding="utf-8")
    print(json.dumps({"file": args.out, "bytes": len(text.encode("utf-8"))}))
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    _resolve_db(args)
    with db.session() as con:
        db.migrate(con)
        result = service.export_backup(con, args.password)
        blob = service.last_backup(con)
    if args.out and blob:
        Path(args.out).expanduser().write_bytes(blob)
        result["path"] = args.out
    print(json.dumps(result))
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    _resolve_db(args)
    with db.session() as con:
        db.migrate(con)
        try:
            result = service.import_backup(con, password=args.password, path=args.input)
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}))
            return 2
    print(json.dumps({"ok": True, **result}))
    return 0


# --------------------------------------------------------------------------
# argument parsing
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="smsgrid", description="SMS organizer backend")
    parser.add_argument("--db", help="database path (defaults to $SMSGRID_DB)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the HTTP server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8099)
    serve.add_argument("--reload", action="store_true")
    serve.add_argument("--quiet", action="store_true", help="disable the access log")
    serve.set_defaults(func=cmd_serve)

    seed = sub.add_parser("seed", help="load data/seed.json")
    seed.add_argument("--force", action="store_true", help="wipe and reload")
    seed.set_defaults(func=cmd_seed)

    selftest = sub.add_parser("selftest", help="end-to-end pipeline check")
    selftest.set_defaults(func=cmd_selftest)

    export = sub.add_parser("export", help="write messages as CSV")
    export.add_argument("--out", required=True)
    export.set_defaults(func=cmd_export)

    backup = sub.add_parser("backup", help="export an encrypted backup")
    backup.add_argument("--password", required=True)
    backup.add_argument("--out")
    backup.set_defaults(func=cmd_backup)

    restore = sub.add_parser("restore", help="restore an encrypted backup")
    restore.add_argument("--password", required=True)
    restore.add_argument("--in", dest="input", required=True)
    restore.set_defaults(func=cmd_restore)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(getattr(args, "verbose", False))
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:  # pragma: no cover
        print("\ninterrupted", file=sys.stderr)
        return 130
    except Exception as exc:  # pragma: no cover - top-level guard
        log.error("smsgrid %s failed: %s", args.command, exc)
        if getattr(args, "verbose", False):
            raise
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
