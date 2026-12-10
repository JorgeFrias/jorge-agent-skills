#!/usr/bin/env python3
"""
score_layout.py

Scores a proposed feature-folder layout against the current one, so a restructuring is measured rather than argued.

Input: the project root and a move map written by the agent:

    {
      "feature_roots": ["MyApp/Features"],      # every direct child folder is one feature
      "shared_roots":  ["MyApp/Core"],          # every direct child is one shared module (files directly in the
                                                #   root form a module named after the root)
      "moves": {
        "MyApp/Views/CheckoutView.swift": "MyApp/Features/Checkout/CheckoutView.swift",
        "MyApp/Networking/": "MyApp/Core/Networking/"          # a trailing "/" moves a whole folder
      }
    }

Files the map doesn't mention stay where they are. Exact file entries win over folder entries; the longest folder
prefix wins among folders.

Measured before and after (higher locality is better):
- Reference locality: share of reference weight whose two files sit in the same unit (a feature, a shared module,
  or, outside both, the same folder).
- Co-change locality: the same for git co-change pairs.
- Places per feature: how many units hold the feature's files. Views/ + Services/ + Models/ is 3; a feature folder is 1.

Flags (rules from the skill):
- [USED_BY_OTHER_FEATURES]  a feature file used by other features: move it to a shared module unless it is the
                            feature's public entry (a screen another feature navigates to).
- [SINGLE_CONSUMER]         a shared module used by one feature or none: move it into that feature.
- [HEAVY_COUPLING]          a feature whose cohesion is under 50%: its boundary is probably wrong.
- [FLAT_TOO_BIG]            more than --threshold files flat in a feature folder: split by role (Views/, Services/...).
- [PREMATURE_SUBFOLDERS]    role subfolders in a feature with --threshold files or fewer: keep it flat.
- [KIND_BUCKET_REMAINS]     a Views/-style folder still outside any feature or shared root.
- [UNASSIGNED]              production files outside every feature and shared root.
- Tests, docs and header comments: where tests and docs should live, and which types still lack headers.

Usage:
    python3 score_layout.py <project_dir> --map move_map.json [--evidence evidence.json] [--no-git]
                            [--threshold 8] [--format text|markdown|json]
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Set, Tuple

from collect_evidence import KIND_DIRS, build_evidence, parse_languages


# README, SKILL and index docs belong to the folder they sit in: never suggest moving them.
PINNED_DOCS = {"readme", "skill", "index", "agents", "claude"}


# ----------------------------------------------------------------------
# Move map
# ----------------------------------------------------------------------

def _norm(path: str) -> str:
    """`./App/Views/` -> `App/Views`; `.` or `./` -> `` (the project root)."""
    path = path.strip()
    while path.startswith("./"):
        path = path[2:]
    path = path.rstrip("/")
    return "" if path == "." else path


@dataclass
class Layout:
    feature_roots: List[str]
    shared_roots: List[str]
    file_moves: Dict[str, str] = field(default_factory=dict)
    dir_moves: List[Tuple[str, str]] = field(default_factory=list)  # longest prefix first

    @classmethod
    def from_dict(cls, data: dict) -> "Layout":
        layout = cls(
            feature_roots=[_norm(r) for r in data.get("feature_roots", [])],
            shared_roots=[_norm(r) for r in data.get("shared_roots", [])],
        )
        for src, dst in (data.get("moves") or {}).items():
            if src.endswith("/"):
                layout.dir_moves.append((_norm(src), _norm(dst)))
            else:
                layout.file_moves[_norm(src)] = _norm(dst)
        layout.dir_moves.sort(key=lambda m: -len(m[0]))
        return layout

    def new_path(self, path: str) -> str:
        if path in self.file_moves:
            return self.file_moves[path]
        for src, dst in self.dir_moves:
            if path.startswith(src + "/"):
                rest = path[len(src) + 1:]
                return f"{dst}/{rest}" if dst else rest
        return path

    def _match(self, path: str, roots: List[str]) -> Optional[Tuple[str, List[str]]]:
        for root in sorted(roots, key=len, reverse=True):
            if root == "" or path.startswith(root + "/"):
                rest = path[len(root) + 1:] if root else path
                return root, rest.split("/")
        return None

    def feature_of(self, path: str) -> Optional[str]:
        """'Checkout' for a feature, 'shared:Core/Networking' for a shared module, None outside both."""
        hit = self._match(path, self.feature_roots)
        if hit and len(hit[1]) > 1:
            return hit[1][0]
        hit = self._match(path, self.shared_roots)
        if hit:
            root, rest = hit
            module = f"{root}/{rest[0]}" if len(rest) > 1 else root
            return f"shared:{module.strip('/')}"
        return None

    def feature_dir(self, feature: str) -> Optional[str]:
        if feature.startswith("shared:"):
            return feature[len("shared:"):]
        return None

    def unit_of(self, path: str) -> str:
        feature = self.feature_of(path)
        if feature:
            return feature
        parent = PurePosixPath(path).parent.as_posix()
        return "dir:" + ("" if parent == "." else parent)


def feature_dirs(layout: Layout, new_paths: List[str]) -> Dict[str, str]:
    """Feature name -> its folder in the proposed layout."""
    dirs: Dict[str, str] = {}
    for p in new_paths:
        hit = layout._match(p, layout.feature_roots)
        if hit and len(hit[1]) > 1:
            root, rest = hit
            dirs.setdefault(rest[0], f"{root}/{rest[0]}".strip("/"))
    return dirs


# ----------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------

def _locality(pairs: List[Tuple[str, str, float]], unit) -> Optional[float]:
    total = sum(w for _, _, w in pairs)
    if not total:
        return None
    return round(sum(w for a, b, w in pairs if unit(a) == unit(b)) / total, 3)


def _test_suggestion(test_path: str, language: str, feature_dir: str) -> Optional[str]:
    name = PurePosixPath(test_path).name
    if language == "python":
        if test_path.startswith(feature_dir + "/"):
            return None
        return f"{feature_dir}/tests/{name}"
    parts = PurePosixPath(test_path).parts
    if language == "java":
        if "src/main/java/" not in feature_dir + "/" or "src/test/java/" not in test_path:
            return None
        rel = (feature_dir + "/").split("src/main/java/", 1)[1].rstrip("/")
        test_root = test_path.split("src/test/java/", 1)[0] + "src/test/java"
        return f"{test_root}/{rel}/{name}"
    # Swift: <TestTarget>/<feature path inside the app target>/<name>
    if len(parts) > 2 and parts[0] == "Tests":  # SwiftPM: Tests/<Target>Tests/...
        test_root_idx = 1
    else:
        test_root_idx = next((i for i, p in enumerate(parts[:-1]) if p.endswith("Tests")), None)
    if test_root_idx is None:
        return None
    test_root = "/".join(parts[: test_root_idx + 1])
    fparts = PurePosixPath(feature_dir).parts
    # Drop the folders the test target shares with the app (App/ in App/MyApp + App/MyAppTests), then the app
    # target folder itself (MyApp/, or Sources/<Target>/ for SwiftPM).
    common = 0
    for a, b in zip(fparts, parts[:test_root_idx]):
        if a != b:
            break
        common += 1
    strip = common + (2 if len(fparts) > common and fparts[common] == "Sources" else 1)
    rel = "/".join(fparts[strip:])
    suggestion = f"{test_root}/{rel}/{name}" if rel else f"{test_root}/{name}"
    return None if suggestion == test_path else suggestion


def _move_problems(files: Dict[str, dict], layout: Layout, new: Dict[str, str]) -> List[str]:
    """Map mistakes: two files landing on one path, and move sources that match no scanned file."""
    problems: List[str] = []
    seen: Dict[str, str] = {}
    for old, dst in new.items():
        if dst in seen and seen[dst] != old:
            problems.append(f"two files move to {dst}: {seen[dst]} and {old}")
        seen[dst] = old
    known = set(files)
    for src in layout.file_moves:
        if src not in known:
            problems.append(f"move source not found (or not a scanned source file): {src}")
    for src, _ in layout.dir_moves:
        if not any(p.startswith(src + "/") for p in known):
            problems.append(f"folder move matches no scanned file: {src}/")
    return problems


def _feature_stats(files: Dict[str, dict], prod: List[str], new: Dict[str, str], feat: Dict[str, Optional[str]],
                   before_unit: Dict[str, str], after_unit: Dict[str, str], layout: Layout) -> Dict[str, dict]:
    """Per feature: folder, file counts, subfolders, places before and after, and empty edge tallies."""
    features = sorted({f for f in feat.values() if f and not f.startswith("shared:")})
    fdirs = feature_dirs(layout, list(new.values()))
    per_feature: Dict[str, dict] = {}
    for name in features:
        members = [p for p in prod if feat[p] == name]
        fdir = fdirs.get(name, "")
        flat = [p for p in members if PurePosixPath(new[p]).parent.as_posix() == fdir]
        subfolders = sorted({PurePosixPath(new[p]).parent.as_posix()[len(fdir) + 1:].split("/")[0]
                             for p in members if p not in flat})
        per_feature[name] = {
            "dir": fdir,
            "files": len(members),
            "flat_files": len(flat),
            "subfolders": subfolders,
            "places_before": len({before_unit[p] for p in members}),
            "places_before_list": sorted({before_unit[p].replace("dir:", "") or "." for p in members}),
            "places_after": len({after_unit[p] for p in members}),
            "internal": 0.0, "cross_out": Counter(), "cross_in": Counter(), "shared_deps": Counter(),
            "undocumented": sum(len(files[p]["undocumented"]) for p in members),
            "entry_points": [p for p in members if files[p]["entry_points"]],
        }
    return per_feature


def _tally_edges(edges: List[Tuple[str, str, float]], feat: Dict[str, Optional[str]], per_feature: Dict[str, dict],
                 problems: List[str]):
    """Adds edge weights to per_feature and returns (shared module -> features using it, shared module -> files
    outside any feature using it, feature file -> other features using it). A shared module depending on a
    feature is appended to problems."""
    consumers: Dict[str, Set[str]] = defaultdict(set)
    outside_users: Dict[str, Set[str]] = defaultdict(set)
    foreign_users: Dict[str, Set[str]] = defaultdict(set)
    for s, d, w in edges:
        fs, fd = feat.get(s), feat.get(d)
        if fs and not fs.startswith("shared:"):
            if fd == fs:
                per_feature[fs]["internal"] += w
            elif fd and fd.startswith("shared:"):
                per_feature[fs]["shared_deps"][fd] += w
                consumers[fd].add(fs)
            elif fd:
                per_feature[fs]["cross_out"][fd] += w
                per_feature[fd]["cross_in"][fs] += w
                foreign_users[d].add(fs)
        elif fs and fs.startswith("shared:") and fd and not fd.startswith("shared:"):
            problems.append(f"shared module {fs[7:]} depends on feature {fd} ({s} -> {d})")
        elif not fs and fd and fd.startswith("shared:"):
            outside_users[fd].add(s)
    return consumers, outside_users, foreign_users


def _feature_flags(per_feature: Dict[str, dict], threshold: int) -> List[dict]:
    """Sets each feature's cohesion and flags coupling and folder-shape problems."""
    flags: List[dict] = []
    for name, info in per_feature.items():
        cross = sum(info["cross_out"].values()) + sum(info["cross_in"].values())
        total = info["internal"] + cross
        info["cohesion"] = round(info["internal"] / total, 3) if total else None
        if info["cohesion"] is not None and info["cohesion"] < 0.5 and cross >= 3:
            partners = (info["cross_out"] + info["cross_in"]).most_common(3)
            flags.append({"flag": "HEAVY_COUPLING", "target": name,
                          "detail": f"cohesion {info['cohesion']:.0%}; most coupled with "
                                    + ", ".join(f"{f} ({w:g})" for f, w in partners)})
        if info["flat_files"] > threshold:
            flags.append({"flag": "FLAT_TOO_BIG", "target": name,
                          "detail": f"{info['flat_files']} files flat in {info['dir']}/; split by role"})
        role_folders = [d for d in info["subfolders"] if d.lower() in KIND_DIRS]  # sub-features are fine
        if role_folders and info["files"] <= threshold:
            flags.append({"flag": "PREMATURE_SUBFOLDERS", "target": name,
                          "detail": f"{info['files']} files but role subfolders {', '.join(role_folders)}; keep flat"})
    return flags


def _foreign_user_flags(foreign_users: Dict[str, Set[str]], files: Dict[str, dict], feat: Dict[str, Optional[str]],
                        new: Dict[str, str]) -> List[dict]:
    flags: List[dict] = []
    for path, users in sorted(foreign_users.items()):
        owner = feat[path]
        is_entry = bool(files[path]["entry_points"])
        flags.append({"flag": "USED_BY_OTHER_FEATURES", "target": new[path],
                      "detail": f"owned by {owner}, also used by {', '.join(sorted(users))}"
                                + (" (entry point: fine to import directly)" if is_entry else
                                   "; move to a shared module unless it is the feature's public entry")})
    return flags


def _shared_modules(prod: List[str], feat: Dict[str, Optional[str]], consumers: Dict[str, Set[str]],
                    outside_users: Dict[str, Set[str]]) -> Tuple[Dict[str, dict], List[dict]]:
    """Per shared module: file count and the features using it; flags modules with one consumer or none."""
    shared = sorted({f for f in feat.values() if f and f.startswith("shared:")})
    shared_info, flags = {}, []
    for module in shared:
        members = [p for p in prod if feat[p] == module]
        users = sorted(consumers.get(module, set()))
        shared_info[module[7:]] = {"files": len(members), "used_by_features": users}
        outside = len(outside_users.get(module, set()))
        if len(users) <= 1:
            if users:
                detail = f"only {users[0]} uses it; move it into that feature"
            elif outside:
                detail = f"no feature uses it yet; {outside} files outside the features do (assign them first)"
            else:
                detail = "no feature uses it directly (used only by other shared code, or unused)"
            if users and outside:
                detail += f"; {outside} files outside the features also use it"
            flags.append({"flag": "SINGLE_CONSUMER", "target": module[7:], "detail": detail})
    return shared_info, flags


def _leftover_flags(prod: List[str], feat: Dict[str, Optional[str]], new: Dict[str, str], layout: Layout) -> List[dict]:
    """Files outside every feature and shared module: kind folders that remain, and the unassigned files."""
    flags: List[dict] = []
    kind_left = Counter()  # outermost kind folder -> files still inside it
    for p in prod:
        if feat[p]:
            continue
        parts = PurePosixPath(new[p]).parts[:-1]
        for i, part in enumerate(parts):
            if part.lower() in KIND_DIRS:
                kind_left["/".join(parts[: i + 1])] += 1
                break
    for d, n in sorted(kind_left.items()):
        flags.append({"flag": "KIND_BUCKET_REMAINS", "target": d + "/", "detail": f"{n} files still grouped by kind"})
    unassigned = sorted(new[p] for p in prod if not feat[p])
    if unassigned and (layout.feature_roots or layout.shared_roots):
        flags.append({"flag": "UNASSIGNED", "target": f"{len(unassigned)} files",
                      "detail": ", ".join(unassigned[:10]) + (" ..." if len(unassigned) > 10 else "")})
    return flags


def _test_moves(files: Dict[str, dict], feat: Dict[str, Optional[str]], new: Dict[str, str],
                per_feature: Dict[str, dict]) -> List[dict]:
    tests = []
    for p, f in files.items():
        if not f["is_test"] or not f["depends_on"]:
            continue
        by_feature = Counter()
        for dst, w in f["depends_on"].items():
            if dst in feat:
                by_feature[feat[dst] or "(unassigned)"] += w
        if not by_feature:
            continue
        target, weight = by_feature.most_common(1)[0]
        # Only place a test whose main subject is one feature; helpers spread across features stay put.
        if target not in per_feature or weight / sum(by_feature.values()) < 0.5:
            continue
        suggestion = _test_suggestion(new[p], f["language"], per_feature[target]["dir"])
        tests.append({"test": p, "feature": target, "suggested": suggestion})
    return tests


def _doc_moves(docs_ev: List[dict], feat: Dict[str, Optional[str]], per_feature: Dict[str, dict],
               layout: Layout, new: Dict[str, str], root: str) -> List[dict]:
    docs = []
    taken = set(new.values()) | {d["path"] for d in docs_ev}  # never suggest a path that is already in use
    for d in docs_ev:
        if PurePosixPath(d["path"]).stem.lower() in PINNED_DOCS:
            continue
        by_feature = Counter()
        for src, n in d["mentions"].items():
            if src in feat and feat[src]:
                by_feature[feat[src]] += n
        total = sum(by_feature.values())
        if total < 2:
            continue
        top, n = by_feature.most_common(1)[0]
        home = per_feature[top]["dir"] if top in per_feature else top[7:]
        suggested = f"{home}/{PurePosixPath(d['path']).name}"
        if n / total >= 0.6 and not layout.new_path(d["path"]).startswith(home + "/"):  # a folder move may carry it
            if suggested in taken or (Path(root) / suggested).exists():
                continue
            taken.add(suggested)
            docs.append({"doc": d["path"], "feature": top, "share": round(n / total, 2), "suggested": suggested})
        elif n / total < 0.6:
            docs.append({"doc": d["path"], "feature": None, "share": round(n / total, 2),
                         "suggested": None, "spread": dict(by_feature.most_common(4))})
    return docs


def _average(values: List[int]) -> Optional[float]:
    return round(sum(values) / len(values), 2) if values else None


def score(ev: dict, layout: Layout, threshold: int = 8) -> dict:
    files = {f["path"]: f for f in ev["files"]}
    prod = [p for p, f in files.items() if not f["is_test"]]
    new = {p: layout.new_path(p) for p in files}
    problems = _move_problems(files, layout, new)

    feat = {p: layout.feature_of(new[p]) for p in prod}
    before_unit = {p: layout.unit_of(p) for p in prod}
    after_unit = {p: layout.unit_of(new[p]) for p in prod}

    edges = [(s, d, float(w)) for s, d, w in ev["edges"]]
    co = [(a, b, float(n)) for a, b, n, _ in ev["cochange"]["pairs"]]
    metrics = {
        "reference_locality": {"before": _locality(edges, before_unit.get), "after": _locality(edges, after_unit.get)},
        "cochange_locality": {"before": _locality(co, before_unit.get), "after": _locality(co, after_unit.get)},
    }

    per_feature = _feature_stats(files, prod, new, feat, before_unit, after_unit, layout)
    consumers, outside_users, foreign_users = _tally_edges(edges, feat, per_feature, problems)
    flags = _feature_flags(per_feature, threshold) + _foreign_user_flags(foreign_users, files, feat, new)
    shared_info, shared_flags = _shared_modules(prod, feat, consumers, outside_users)
    flags += shared_flags + _leftover_flags(prod, feat, new, layout)

    metrics["places_per_feature"] = {
        "before": _average([i["places_before"] for i in per_feature.values()]),
        "after": _average([i["places_after"] for i in per_feature.values()]),
    }
    metrics["cross_feature_weight"] = sum(sum(i["cross_out"].values()) for i in per_feature.values())

    tests = _test_moves(files, feat, new, per_feature)
    docs = _doc_moves(ev["docs"], feat, per_feature, layout, new, ev["root"])
    for info in per_feature.values():
        for key in ("cross_out", "cross_in", "shared_deps"):
            info[key] = dict(info[key].most_common())
    return {
        "root": ev["root"],
        "problems": problems,
        "metrics": metrics,
        "features": per_feature,
        "shared": shared_info,
        "flags": flags,
        "tests": tests,
        "docs": docs,
        "proposed_paths": {p: new[p] for p in sorted(files) if new[p] != p},
    }


# ----------------------------------------------------------------------
# Output
# ----------------------------------------------------------------------

def _pct(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.0%}"


def render_tree(paths: List[str], max_depth: int = 4) -> List[str]:
    """Folders of the proposed layout with file counts."""
    counts: Counter = Counter()
    for p in paths:
        parts = PurePosixPath(p).parts[:-1]
        for depth in range(1, min(len(parts), max_depth) + 1):
            counts["/".join(parts[:depth])] += 1
    lines = []
    for d in sorted(counts):
        depth = d.count("/")
        lines.append(f"{'  ' * depth}{d.split('/')[-1]}/  ({counts[d]})")
    return lines


def render(result: dict, all_new_paths: List[str], markdown: bool) -> str:
    out: List[str] = []
    h = (lambda t: f"\n## {t}\n") if markdown else (lambda t: f"\n=== {t} ===")
    b = "- " if markdown else "  "
    m = result["metrics"]
    out.append(("# " if markdown else "") + f"Layout score: {result['root']}")
    if result["problems"]:
        out.append(h("Problems in the move map"))
        out.extend(f"{b}{p}" for p in result["problems"])

    out.append(h("Before -> after"))
    rows = [
        ("Reference locality", _pct(m["reference_locality"]["before"]), _pct(m["reference_locality"]["after"])),
        ("Co-change locality", _pct(m["cochange_locality"]["before"]), _pct(m["cochange_locality"]["after"])),
        ("Places per feature (avg)", str(m["places_per_feature"]["before"]), str(m["places_per_feature"]["after"])),
    ]
    if markdown:
        out.append("| Metric | Before | After |\n|---|---|---|")
        out.extend(f"| {r[0]} | {r[1]} | {r[2]} |" for r in rows)
    else:
        out.extend(f"{b}{r[0]:<26} {r[1]:>6} -> {r[2]}" for r in rows)
    out.append(f"{b}Cross-feature reference weight: {m['cross_feature_weight']:g}")

    out.append(h("Features"))
    if markdown:
        out.append("| Feature | Files | Places before -> after | Cohesion | Depends on features | Shared deps | "
                   "No header |\n|---|---|---|---|---|---|---|")
    for name, i in sorted(result["features"].items()):
        cross = ", ".join(f"{f}" for f in i["cross_out"]) or "-"
        shared = ", ".join(s[7:] for s in i["shared_deps"]) or "-"
        if markdown:
            out.append(f"| {name} | {i['files']} | {i['places_before']} -> {i['places_after']} | "
                       f"{_pct(i['cohesion'])} | {cross} | {shared} | {i['undocumented']} |")
        else:
            out.append(f"{b}{name}: {i['files']} files, places {i['places_before']} -> {i['places_after']} "
                       f"({', '.join(i['places_before_list'][:5])}), cohesion {_pct(i['cohesion'])}; "
                       f"uses features: {cross}; shared: {shared}; no header: {i['undocumented']}")

    if result["shared"]:
        out.append(h("Shared modules"))
        for name, s in sorted(result["shared"].items()):
            out.append(f"{b}{name}: {s['files']} files, used by {len(s['used_by_features'])} features "
                       f"({', '.join(s['used_by_features']) or '-'})")

    out.append(h("Flags"))
    if not result["flags"]:
        out.append(f"{b}none")
    for f in result["flags"]:
        out.append(f"{b}[{f['flag']}] {f['target']}: {f['detail']}")

    out.append(h("Tests"))
    moved = [t for t in result["tests"] if t["suggested"]]
    if not moved:
        out.append(f"{b}no test moves suggested")
    for t in moved:
        out.append(f"{b}{t['test']} -> {t['suggested']}  ({t['feature']})")

    out.append(h("Docs"))
    if not result["docs"]:
        out.append(f"{b}no doc moves suggested")
    for d in result["docs"]:
        if d["suggested"]:
            out.append(f"{b}{d['doc']} -> {d['suggested']}  ({d['share']:.0%} of mentions are {d['feature']})")
        else:
            spread = ", ".join(f"{k} {v}" for k, v in d["spread"].items())
            out.append(f"{b}{d['doc']}: cross-cutting, keep at a higher level ({spread})")

    out.append(h("Proposed tree"))
    tree = render_tree(all_new_paths)
    out.append("```" if markdown else "")
    out.extend(tree)
    out.append("```" if markdown else "")
    return "\n".join(out) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Score a proposed feature-folder layout against the current one.")
    parser.add_argument("root", type=Path)
    parser.add_argument("--map", type=Path, required=True, help="move map JSON")
    parser.add_argument("--evidence", type=Path, help="evidence JSON from collect_evidence.py --output")
    parser.add_argument("--lang", help="comma-separated: swift,python,java (default: all)")
    parser.add_argument("--no-git", action="store_true")
    parser.add_argument("--threshold", type=int, default=8,
                        help="files a feature may hold flat before role subfolders are expected")
    parser.add_argument("--format", choices=["text", "markdown", "json"], default="text")
    args = parser.parse_args(argv)

    layout = Layout.from_dict(json.loads(args.map.read_text(encoding="utf-8")))
    if args.evidence:
        ev = json.loads(args.evidence.read_text(encoding="utf-8"))
    else:
        ev = build_evidence(args.root, parse_languages(args.lang), use_git=not args.no_git)
    result = score(ev, layout, args.threshold)
    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        new_paths = [layout.new_path(f["path"]) for f in ev["files"] if not f["is_test"]]
        print(render(result, new_paths, markdown=args.format == "markdown"), end="")
    return 1 if result["problems"] and any("two files move" in p for p in result["problems"]) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
