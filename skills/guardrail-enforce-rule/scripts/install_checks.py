#!/usr/bin/env python3
"""Copy the rule checker into a repository, so its CI can run it without this skill.

    python3 install_checks.py <repo root>

Writes .agent-checks/check_rules.py and todo_list.py (replaced on every run, which is how you update them) and an empty
rules.json if there is none. Never touches an existing rules.json or baseline.json.
"""
import argparse
import shutil
from pathlib import Path

from todo_list import root_of, run

FILES = ("check_rules.py", "todo_list.py")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    target = root_of(ap.parse_args(argv)) / ".agent-checks"
    target.mkdir(exist_ok=True)
    for name in FILES:
        shutil.copyfile(Path(__file__).resolve().parent / name, target / name)
        print(f"wrote .agent-checks/{name}")
    rules = target / "rules.json"
    if rules.exists():
        print("kept  .agent-checks/rules.json")
    else:
        rules.write_text("[]\n", encoding="utf-8")
        print("wrote .agent-checks/rules.json (no rules yet)")
    return 0


if __name__ == "__main__":
    run(main)
