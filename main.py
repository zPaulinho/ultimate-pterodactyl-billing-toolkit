"""Ultimate Pterodactyl & Billing Toolkit CLI entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from branding import PROG_NAME, DESCRIPTION
from core.application import HostingDeployerApp
from core.configuration_manager import TargetConnectionConfig
from core.exceptions import HostingDeployerError


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser supporting interactive and non-interactive modes."""
    parser = argparse.ArgumentParser(
        prog=PROG_NAME,
        description=DESCRIPTION,
    )
    parser.add_argument("--lang", choices=["en", "es"], help="Override interface language.")
    parser.add_argument("--dry-run", action="store_true", help="Simulate mutating operations without altering targets.")
    parser.add_argument("--diagnostics", action="store_true", help="Run system diagnostics and exit.")
    parser.add_argument("--non-interactive", action="store_true", help="Disable interactive prompts.")
    parser.add_argument("--target", choices=["local", "ssh"], help="Target mode for diagnostics/commands.")
    parser.add_argument("--host", help="SSH target hostname or IP.")
    parser.add_argument("--port", type=int, default=22, help="SSH port (default: 22).")
    parser.add_argument("--user", default="root", help="SSH username (default: root).")
    parser.add_argument("--key-path", help="Path to private SSH key.")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Application entry point."""
    args = build_parser().parse_args(argv)
    app = HostingDeployerApp(base_dir=Path(__file__).resolve().parent)

    if args.lang:
        app.settings.language = args.lang
        app.i18n.set_language(args.lang)
    if args.dry_run:
        app.settings.dry_run = True

    if args.diagnostics:
        target_cfg = None
        if args.target == "local":
            target_cfg = TargetConnectionConfig(mode="local")
        elif args.target == "ssh":
            if not args.host:
                app.ui.show_error("--host is required when --target ssh is specified.")
                return 2
            target_cfg = TargetConnectionConfig(
                mode="ssh",
                host=args.host,
                port=args.port,
                username=args.user,
                auth_method="key" if args.key_path else "agent",
                key_path=args.key_path,
            )
        try:
            app.run_diagnostics(target_cfg, non_interactive=args.non_interactive)
            return 0
        except HostingDeployerError as exc:
            app.ui.show_error(exc.format_for_user())
            return 1

    return app.run_interactive()


if __name__ == "__main__":
    sys.exit(main())
