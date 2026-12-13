"""Keep harness tests off the real Onigiri store, including when `oni test` runs them under pytest."""

import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
os.environ["ONIGIRI_HOME"] = tempfile.mkdtemp(prefix="oni-eval-tests-")
HERE = Path(__file__).resolve().parent


def pytest_configure(config):
    """Lift the repo's coverage gate only when nothing outside this folder is under test.

    The gate measures the onigiri package, which these harness tests never import. Test IDs stay
    relative to the repo root, so `oni test docs/eval/paired/test_x.py` can match them.
    """
    cov = config.pluginmanager.getplugin("_cov")
    targets = [Path(arg.split("::")[0]).resolve() for arg in config.args]
    if cov is not None and targets and all(t.is_relative_to(HERE) for t in targets):
        cov.options.cov_fail_under = None
