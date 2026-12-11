"""Checkpoint test: can luaparser parse the game's Lua files?

Each file is parsed in its own subprocess so a slow file can be killed at the
time limit without stalling the rest. Results go to a JSON file; nothing from
the game files is copied, only names, hashes, line counts and outcomes.

    .venv/bin/python parse/parse_all.py [--glob '*Logic*.lua'] [--timeout 60]
"""

import argparse
import concurrent.futures as cf
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_SCRIPTS = (
    Path.home()
    / "Library/Application Support/Steam/steamapps/common/Hades II/Hades II.app"
    / "Contents/Resources/Content/Scripts"
)

# Runs inside the child process. utf-8-sig drops the BOM some game files carry.
WORKER = (
    "import sys\n"
    "from luaparser import ast\n"
    "src = open(sys.argv[1], encoding='utf-8-sig').read()\n"
    "ast.parse(src)\n"
)


def parse_one(path, timeout):
    data = path.read_bytes()
    rec = {
        "file": path.name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "lines": data.count(b"\n"),
    }
    start = time.monotonic()
    try:
        proc = subprocess.run(
            [sys.executable, "-c", WORKER, str(path)],
            capture_output=True, text=True, timeout=timeout,
        )
        rec["seconds"] = round(time.monotonic() - start, 2)
        if proc.returncode == 0:
            rec["status"] = "ok"
        else:
            # The last non-empty stderr line is the exception message.
            lines = [line for line in proc.stderr.splitlines() if line.strip()]
            rec["status"] = "error"
            rec["error"] = lines[-1][:300] if lines else f"exit {proc.returncode}"
    except subprocess.TimeoutExpired:
        rec["seconds"] = timeout
        rec["status"] = "timeout"
    return rec


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--scripts", type=Path, default=DEFAULT_SCRIPTS)
    ap.add_argument("--glob", default="*Logic*.lua")
    ap.add_argument("--timeout", type=float, default=60)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", type=Path, default=Path("evidence/parse_results.json"))
    args = ap.parse_args(argv)

    files = sorted(args.scripts.glob(args.glob))
    if not files:
        sys.exit(f"no files match {args.glob} in {args.scripts}")

    with cf.ThreadPoolExecutor(args.workers) as pool:
        results = list(pool.map(lambda p: parse_one(p, args.timeout), files))

    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    summary = {
        "glob": args.glob,
        "timeout_seconds": args.timeout,
        "files": len(results),
        "lines": sum(r["lines"] for r in results),
        "counts": counts,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"summary": summary, "results": results}, indent=1))

    print(json.dumps(summary))
    for r in results:
        if r["status"] != "ok":
            print(f"{r['status']:8} {r['file']} ({r['lines']} lines, {r['seconds']}s) {r.get('error', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
