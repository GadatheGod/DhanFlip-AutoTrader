import argparse, json
from .scanner import Scanner


def main():
    p = argparse.ArgumentParser(
        description="DhanFlip v2 — 3-minute read-only options monitoring"
    )
    p.add_argument(
        "command",
        nargs="?",
        default="gui",
        choices=[
            "gui",
            "mcp",
            "mcp-http",
            "scan-once",
            "monitor",
            "status",
            "backtest",
            "demo-report",
            "trade",
            "summary",
            "token",
        ],
    )
    p.add_argument("--port", type=int, default=8766)
    args = p.parse_args()
    if args.command == "gui":
        from .singleinstance import SingleScannerInstance
        from .gui import run_gui

        with SingleScannerInstance():
            return run_gui()
    if args.command in ("mcp", "mcp-http"):
        from .mcp_server import run_server

        return run_server(
            "http" if args.command == "mcp-http" else "stdio", port=args.port
        )
    from .singleinstance import SingleScannerInstance

    with SingleScannerInstance():
        return _scanner_command(args)


def _scanner_command(args):
    svc = Scanner()
    try:
        if args.command in ("scan-once", "demo-report"):
            status = svc.scan_once()
            print(
                json.dumps(
                    {
                        "status": status,
                        "active": svc.latest(),
                        "recent_history": svc.db.signals(5)
                        if args.command == "demo-report"
                        else [],
                    },
                    indent=2,
                )
            )
        elif args.command == "backtest":
            from .replay import backtest_all, export_csv

            svc.scan_once()
            report = backtest_all(svc)
            export_csv(report, "backtest_report.csv")
            print(
                json.dumps(
                    {
                        "summary": report["summary"],
                        "report": "backtest_report.csv",
                        "skipped": report["skipped"],
                    },
                    indent=2,
                )
            )
        elif args.command == "status":
            print(json.dumps(svc.db.get_state("scanner") or svc.status(), indent=2))
        elif args.command == "monitor":
            print("Read-only scanner. Stop Ctrl+C.", flush=True)
            svc.loop()
        elif args.command == "trade":
            from .config import secrets
            from .trader import DhanTrader
            from .executor import AutoExecutor

            if svc.mode != "live":
                raise SystemExit(
                    "trade requires mode: live in config/settings.yaml "
                    "(demo data is not executable)"
                )
            client, token = secrets()
            trader = DhanTrader(client, token, limiter=svc.broker.limiter)
            exe = AutoExecutor(svc, trader)
            exe.allow_restart = True  # dashboard "save credentials" restarts in place
            print("Auto-executor. Stop Ctrl+C.", flush=True)
            exe.loop()
        elif args.command == "summary":
            from .executor import daily_summary

            print(json.dumps(daily_summary(svc.db), indent=2))
        elif args.command == "token":
            import getpass

            from .config import ROOT, save_token_to_env, secrets
            from .dhan import DhanReadOnly

            client, _old = secrets()
            if not client:
                client = input("Dhan client ID: ").strip()
            token = getpass.getpass("Dhan access token (hidden input): ").strip()
            if not token:
                raise SystemExit("No token entered")
            try:
                prof = DhanReadOnly(client, token).profile()
                print(
                    f"Token OK — valid till {prof.get('tokenValidity')}, "
                    f"data plan: {prof.get('dataPlan')}"
                )
            except Exception as e:
                print(f"WARNING: validation failed ({str(e)[:140]}) — saving anyway")
            save_token_to_env(ROOT / ".env", token)
            print(f"Saved to {ROOT / '.env'} (mode 0600). Restart 'trade' to use it.")
    except KeyboardInterrupt:
        pass
    finally:
        try:
            svc.shutdown()
        except Exception as e:
            print(f"[dhanflip] shutdown bookkeeping failed: {e}", flush=True)


if __name__ == "__main__":
    main()
