"""Keep harness tests off the real Onigiri store, including when `oni test` runs them under pytest."""

import os
import sys
import tempfile

sys.dont_write_bytecode = True
os.environ["ONIGIRI_HOME"] = tempfile.mkdtemp(prefix="oni-eval-tests-")
