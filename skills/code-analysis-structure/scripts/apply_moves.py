#!/usr/bin/env python3
"""
apply_moves.py

Carries out one phase of a move map: the moves of one feature (or one shared module) at a time, with `git mv` so
history follows the files. Dry run by default; `--execute` moves.

Selection: a move belongs to feature X when its destination is inside X's feature folder (or X's shared module), or
when a folder in its destination path is named X (mirrored test folders such as MyAppTests/Features/X/).

Xcode: before moving, every `project.pbxproj` under the root is checked.
- Synchronized folders (Xcode 16 `PBXFileSystemSynchronizedRootGroup`) or SwiftPM: the file system is the project,
  so `git mv` is enough.
- Classic groups: the project file lists every file by path. The script won't edit `project.pbxproj`; it refuses
  to execute and prints the moves to make in Xcode's navigator instead (or convert the groups to folders first).

After moving, it lists the follow-up edits a move implies and does not make them:
- Python: renamed modules and the files that import them.
- Java: files whose `package` declaration must change, and the files that import them.
- Swift: files that changed target folder (a different module).

Usage:
    python3 apply_moves.py <project_dir> --map move_map.json --feature Checkout [--execute]
    python3 apply_moves.py <project_dir> --map move_map.json --shared Core/Networking [--execute]
    python3 apply_moves.py <project_dir> --map move_map.json --list            # features and move counts
"""

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Tuple

from collect_evidence import EXCLUDED_DIRS, build_evidence
from score_layout import Layout


def tracked_files(root: Path) -> Tuple[List[str], bool]:
    """All files under root (git-tracked when root is in a repository)."""
    try:
        out = subprocess.run(["git", "-C", str(root), "ls-files", "--", "."], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", check=True).stdout
        return sorted(line for line in out.splitlines() if line), True
    except (OSError, subprocess.SubprocessError):
        files = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS and not d.startswith(".")]
            files.extend((Path(dirpath) / n).relative_to(root).as_posix() for n in filenames)
        return sorted(files), False


def xcode_projects(root: Path) -> List[Tuple[str, bool, str]]:
    """(project path, uses synchronized folders, pbxproj text) for every Xcode project under root."""
    result = []
    for dirpath, dirnames, _ in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS and not d.startswith(".")]
        for d in list(dirnames):
            if d.endswith(".xcodeproj"):
                pbx = Path(dirpath) / d / "project.pbxproj"
                if pbx.exists():
                    text = pbx.read_text(encoding="utf-8", errors="replace")
                    result.append((pbx.relative_to(root).as_posix(), "PBXFileSystemSynchronizedRootGroup" in text, text))
                dirnames.remove(d)
    return result


def all_moves(layout: Layout, files: List[str]) -> Dict[str, str]:
    return {p: layout.new_path(p) for p in files if layout.new_path(p) != p}


def selection_name(layout: Layout, dst: str) -> Optional[str]:
    feature = layout.feature_of(dst)
    if feature:
        return feature[7:] if feature.startswith("shared:") else feature
    return None


def select(layout: Layout, moves: Dict[str, str], name: str) -> Dict[str, str]:
    picked = {}
    for src, dst in moves.items():
        if selection_name(layout, dst) == name or name in PurePosixPath(dst).parts[:-1]:
            picked[src] = dst
    return picked


def classic_blockers(projects, moves: Dict[str, str]) -> List[Tuple[str, str]]:
    blockers = []
    for pbx, synchronized, text in projects:
        if synchronized:
            continue
        for src in moves:
            if PurePosixPath(src).name in text:
                blockers.append((pbx, src))
    return blockers


def python_module(path: str) -> str:
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def follow_ups(ev: dict, moves: Dict[str, str]) -> List[str]:
    files = {f["path"]: f for f in ev["files"]}
    notes = []
    for src, dst in sorted(moves.items()):
        f = files.get(src)
        if not f:
            continue
        users = [u for u in f["used_by"] if u not in moves] + [moves[u] for u in f["used_by"] if u in moves]
        if f["language"] == "python":
            notes.append(f"python: module {python_module(src)} is now {python_module(dst)}; update imports in "
                         + (", ".join(sorted(users)) or "no project files"))
        elif f["language"] == "java" and PurePosixPath(src).parent != PurePosixPath(dst).parent:
            notes.append(f"java: {dst}: update its `package` declaration; then imports in "
                         + (", ".join(sorted(users)) or "no project files"))
        elif f["language"] == "swift" and PurePosixPath(src).parts[0] != PurePosixPath(dst).parts[0]:
            notes.append(f"swift: {dst} moved to another top-level folder; check it is still in the same target "
                         "(otherwise add `import` / `public` where needed)")
    return notes


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Apply one feature's moves from a move map with git mv.")
    parser.add_argument("root", type=Path)
    parser.add_argument("--map", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--feature", help="feature folder name, e.g. Checkout")
    group.add_argument("--shared", help="shared module, e.g. Core/Networking")
    group.add_argument("--list", action="store_true", help="list features and their move counts")
    parser.add_argument("--execute", action="store_true", help="run git mv (default: dry run)")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    layout = Layout.from_dict(json.loads(args.map.read_text(encoding="utf-8")))
    files, in_git = tracked_files(root)
    moves = all_moves(layout, files)

    if args.list:
        counts = Counter(selection_name(layout, dst) or "(outside features)" for dst in moves.values())
        for name, n in sorted(counts.items()):
            print(f"{name}: {n} moves")
        return 0

    name = args.feature or args.shared.strip("/")
    picked = select(layout, moves, name)
    if not picked:
        print(f"No pending moves for {name}.")
        return 0

    clashes = [dst for dst in picked.values() if (root / dst).exists()]
    projects = xcode_projects(root)
    blockers = classic_blockers(projects, picked)

    print(f"{'Moving' if args.execute else 'Dry run'}: {len(picked)} files for {name}")
    for src, dst in sorted(picked.items()):
        print(f"  {src} -> {dst}")
    for pbx, synchronized, _ in projects:
        print(f"Xcode project {pbx}: {'synchronized folders (git mv is enough)' if synchronized else 'classic groups'}")

    if clashes:
        print("\nStopped: destination already exists:\n  " + "\n  ".join(clashes))
        return 1
    if blockers:
        print("\nThese files are listed in a classic-group Xcode project. Move them in Xcode's navigator (drag into "
              "the new group, with 'Create folder' on), or convert the groups to folders first "
              "(right-click a group > Convert to Folder):")
        for pbx, src in blockers:
            print(f"  {src} -> {picked[src]}   ({pbx})")
        if args.execute:
            print("Nothing moved.")
            return 1
    if args.execute and not in_git:
        print("\nStopped: not a git repository, so moves can't be made with git mv.")
        return 1

    ev = build_evidence(root, use_git=False)
    if args.execute:
        for src, dst in sorted(picked.items()):
            (root / dst).parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "-C", str(root), "mv", src, dst], check=True)
        print(f"\nMoved {len(picked)} files. Build and run the tests before the next feature.")

    notes = follow_ups(ev, picked)
    if notes:
        print("\nFollow-up edits:" if args.execute else "\nFollow-up edits this phase will need:")
        for note in notes:
            print(f"  {note}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
