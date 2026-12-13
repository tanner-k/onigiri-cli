"""Run the synthetic exercise locally. No model calls or hosted project writes."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, uuid5

from records import EXAMPLES, REQUESTS, load_records

HERE = Path(__file__).resolve().parent
PROMPTFOO = HERE / "node_modules" / "promptfoo"
CONFIG = HERE / "promptfooconfig.yaml"
VERSIONS = ("before", "after")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def promptfoo(work, revision):
    for source in (CONFIG, EXAMPLES, HERE / "replay.cjs"):
        shutil.copyfile(source, work / source.name)
    output = work / f"{revision}.json"
    process = subprocess.run(
        [
            "node",
            "--require",
            str(HERE / "offline.cjs"),
            str(PROMPTFOO / "dist/src/entrypoint.js"),
            "eval",
            "--no-cache",
            "--no-write",
            "--no-progress-bar",
            "--no-table",
            "--max-concurrency",
            "1",
            "-c",
            CONFIG.name,
            "-o",
            output.name,
        ],
        cwd=work,
        check=False,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(work),
            "LAB_VERSION": revision,
            "PROMPTFOO_CONFIG_DIR": str(work / "config"),
            "PROMPTFOO_DISABLE_TELEMETRY": "1",
            "PROMPTFOO_DISABLE_UPDATE": "1",
            "PROMPTFOO_DISABLE_SHARING": "1",
            "PROMPTFOO_DISABLE_REMOTE_GENERATION": "1",
        },
        timeout=90,
    )
    # Promptfoo exits 100 when a required check is red. Validate every row before
    # allowing those intentional teaching failures to continue to the second tool.
    if process.returncode not in (0, 100):
        process.check_returncode()
    rows = load_records(output, revision)
    if (process.returncode == 0) != all(row["passed"] for row in rows):
        raise ValueError(f"Unexpected Promptfoo exit status for {revision}")
    return rows


def run(work):
    from bridge import replay_local

    if not (PROMPTFOO / "package.json").is_file():
        raise SystemExit("Install the locked lab dependencies with npm ci --ignore-scripts first.")
    installed = json.loads((PROMPTFOO / "package.json").read_text())["version"]
    fixture = digest(EXAMPLES)
    dataset_id = uuid5(NAMESPACE_URL, "onigiri-lab:" + fixture + json.dumps(REQUESTS))
    batches = {rev: promptfoo(work, rev) for rev in VERSIONS}
    rows = replay_local(batches, dataset_id)
    if len({r["run_id"] for r in rows}) != 12 or len({r["experiment"] for r in rows}) != 4:
        raise ValueError("Expected 12 distinct LangSmith runs in four experiments.")
    return {
        "schema_version": 1,
        "synthetic": True,
        "dataset_id": str(dataset_id),
        "fixtures_sha256": fixture,
        "rubric_sha256": digest(CONFIG),
        "promptfoo_version": installed,
        "langsmith_version": version("langsmith"),
        "model_calls": 0,
        "rows": rows,
    }


def no_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise RuntimeError("Network disabled in the offline replay")


def main():
    from report import render

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "results")
    args = parser.parse_args()
    os.umask(0o077)
    sys.addaudithook(no_network)
    results = args.out.resolve()
    results.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="oni-eval-") as folder:
        work = Path(folder)
        # Nothing from a logged-in development session belongs in a replay.
        path = os.environ["PATH"]
        os.environ.clear()
        os.environ.update(HOME=folder, PATH=path, LANGSMITH_TRACING="false")
        report = run(work)
    html = render(report)
    for name, content in (
        ("comparison.json", json.dumps(report, indent=2) + "\n"),
        ("comparison.html", html),
    ):
        staged = results / f".{name}.{os.getpid()}"
        staged.write_text(content, encoding="utf-8")
        staged.replace(results / name)
    print("\nSynthetic replay verified. Promptfoo and LangSmith agree on 12 results.")
    for revision in VERSIONS:
        rows = [r for r in report["rows"] if r["version"] == revision]
        print(f"{revision}: {sum(r['passed'] for r in rows)}/{len(rows)} passed")
    print(f"Local comparison: {results / 'comparison.html'}")


if __name__ == "__main__":
    main()
