"""Record SHA-256 hashes of all game files read by the project.

Hashes and line counts only (no actual game code).

    .venv/bin/python manifest.py
"""

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "parse"))
from parse_all import DEFAULT_SCRIPTS  # noqa: E402

# Files read by hand to check any line numbers
READ_BY_HAND = [
    "RunData.lua", "TraitData.lua", "RequirementsLogic.lua", "RunLogic.lua",
    "UpgradeChoiceLogic.lua", "RequirementsData.lua", "TraitLogic.lua",
]


def main():
    oracle = json.loads(Path("evidence/oracle_results.json").read_text())
    parsed = json.loads(Path("evidence/parse_results_all.json").read_text())["results"]
    roles = {}
    for r in parsed:
        roles.setdefault(r["file"], set()).add("parsed")
    for name in oracle["loaded"]:
        roles.setdefault(name, set()).add("executed by oracle")
    eligibility = Path("evidence/eligibility_results.json")
    if eligibility.exists():
        for name in json.loads(eligibility.read_text())["loaded"]:
            roles.setdefault(name, set()).add("executed by eligibility oracle")
    for name in READ_BY_HAND:
        roles.setdefault(name, set()).add("read for line references")

    files = []
    for name in sorted(roles):
        data = (DEFAULT_SCRIPTS / name).read_bytes()
        files.append({
            "file": name,
            "sha256": hashlib.sha256(data).hexdigest(),
            "lines": data.count(b"\n"),
            "roles": sorted(roles[name]),
        })
    Path("evidence/manifest.json").write_text(json.dumps({
        "game": "Hades II", "steam_build": "24556151",
        "scripts_dir": "Content/Scripts", "files": files,
    }, indent=1))
    print(f"{len(files)} files hashed")


if __name__ == "__main__":
    main()
