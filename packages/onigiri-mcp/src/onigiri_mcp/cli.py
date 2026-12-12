"""Private configuration first; FastMCP is imported only after validation."""
import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys

from .settings import ConfigurationError, Settings, load_settings, prepare_runtime, private_file
from .store import StoreUnavailable, resolve_store


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "oni-mcp: invalid command-line options; --env-file is required.\n")


class PrivateRotatingFileHandler(RotatingFileHandler):
    def _open(self):
        return os.fdopen(private_file(Path(self.baseFilename), create=True), "a", encoding=self.encoding, errors=self.errors)

    def handleError(self, record):
        print("oni-mcp: outcome log unavailable.", file=sys.stderr)


def configure_logging(log_file: Path | None) -> None:
    handler: logging.Handler = logging.NullHandler()
    if log_file is not None:
        handler = PrivateRotatingFileHandler(log_file, maxBytes=1024 * 1024, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    # Framework/upstream diagnostics may contain callback URLs or provider bodies.
    logging.getLogger().handlers = [logging.NullHandler()]
    logging.getLogger().setLevel(logging.CRITICAL + 1)
    for name in list(logging.root.manager.loggerDict) + ["fastmcp", "httpx", "httpx2", "uvicorn"]:
        logger = logging.getLogger(name)
        for existing in logger.handlers:
            if isinstance(existing, PrivateRotatingFileHandler):
                existing.close()
        logger.handlers = []
        logger.setLevel(logging.CRITICAL + 1)
    logger = logging.getLogger("onigiri_mcp.server")
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logging.captureWarnings(True)


def build_server(settings: Settings, *, allow_writes: bool):
    from .auth import create_provider
    from .server import create_server

    return create_server(settings.store_path, settings.owner_id, create_provider(settings), allow_writes=allow_writes)


def main(argv: list[str] | None = None) -> int:
    parser = Parser(description="Serve the existing Onigiri store through owner-authenticated MCP.")
    parser.add_argument("--env-file", type=Path, required=True, help="Absolute path to a private literal KEY=value file")
    parser.add_argument("--allow-writes", action="store_true", help="Enable the three write tools (default: read-only)")
    parser.add_argument("--check-config", action="store_true", help="Validate configuration and store without launching")
    parser.add_argument("--log-file", type=Path, help="Optional private rotating outcome log")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.env_file)
        resolve_store(settings.store_path)
        prepare_runtime(settings)
        if args.log_file is not None and args.log_file.resolve() in {args.env_file.resolve(), settings.store_path.resolve()}:
            raise ConfigurationError("The outcome log must be separate from configuration and the store.")
        if args.check_config:
            if args.log_file is not None:
                os.close(private_file(args.log_file, create=True))
            print("Configuration valid; server not started.")
            return 0
        configure_logging(args.log_file)
        from starlette.middleware import Middleware

        from .guard import OAuthEndpointGuard

        server = build_server(settings, allow_writes=args.allow_writes)
        server.run(
            transport="http", host="127.0.0.1", port=8767, path="/mcp",
            host_origin_protection=True, allowed_hosts=[settings.public_host], allowed_origins=[],
            show_banner=False, log_level="critical",
            middleware=[Middleware(OAuthEndpointGuard, auth_home=settings.auth_home)],
            uvicorn_config={"access_log": False, "log_config": None, "proxy_headers": True,
                            "forwarded_allow_ips": "127.0.0.1"},
        )
        return 0
    except (ConfigurationError, StoreUnavailable) as exc:
        print(f"oni-mcp: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception:
        print("oni-mcp: startup failed; check protected configuration and service files.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
