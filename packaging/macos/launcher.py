"""Finder entry point; --check verifies a frozen bundle without opening a store."""

import json
import sys


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        import sqlite3
        import platform
        import importlib.util

        from onigiri import __version__, db
        from onigiri.web.app import STATIC, TEMPLATES, create_app

        assert db.SCHEMA_PATH.is_file(), "schema.sql missing from bundle"
        assert (TEMPLATES / "base.html").is_file(), "templates missing from bundle"
        assert (STATIC / "app.js").is_file(), "static files missing from bundle"
        for name in ("workspace.js", "workspace.css", "sessions.js", "sessions.css", "vendor/xterm.js",
                     "vendor/xterm.css", "vendor/addon-fit.js"):
            assert (STATIC / name).is_file(), f"terminal asset missing from bundle: {name}"
        assert (TEMPLATES / "sessions.html").is_file(), "sessions page missing from bundle"
        assert (TEMPLATES / "workspace.html").is_file(), "workspace pane missing from bundle"
        assert importlib.util.find_spec("onigiri.agent_sessions"), "terminal runtime missing"
        assert importlib.util.find_spec("onigiri.desktop._cocoa"), "native adapter missing"
        db._check_sqlite_version()
        app = create_app()
        print(json.dumps({"version": __version__, "sqlite": sqlite3.sqlite_version,
                          "schema": db.SCHEMA_VERSION, "arch": platform.machine(),
                          "routes": len(app.routes), "resources": "ok"}))
    else:
        from onigiri.desktop import main

        sys.exit(main())
