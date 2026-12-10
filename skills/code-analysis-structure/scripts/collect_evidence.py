#!/usr/bin/env python3
"""
collect_evidence.py

Collects the evidence an agent needs to regroup a project into feature folders. It decides nothing: it reports which
files belong together and why, and the agent draws the feature boundaries.

Evidence, for Python, Swift and Java (dependency-free):
1. References: which file uses which other file's types or modules, resolved project-wide.
   - Swift: type names used in code, resolved to the file that declares them (Swift has no per-file imports).
   - Java: type names, resolved through the file's package, its imports and wildcard imports.
   - Python: `import` / `from ... import`, resolved to project modules (relative imports included).
2. Git co-change: files that are committed together (merges and bulk commits skipped).
3. Name words: files whose names share a leading feature word (CheckoutView, CheckoutService, CheckoutAPI).
4. Entry points: app roots, screens, controllers, routes, CLI commands.
5. Folders that group by kind (Views/, Services/, Models/...), with the feature words found inside them.
6. Docs: which source files each markdown document mentions, so it can move beside them.
7. Header audit: public types (and Python modules) without a header comment or docstring.

Usage:
    python3 collect_evidence.py <project_dir> [--lang swift,python,java] [--format text|markdown|json]
                                [--output evidence.json] [--no-git] [--max-commits 500] [--top 25]

All paths in the output are relative to <project_dir>. score_layout.py and apply_moves.py take the same root.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Optional, Set, Tuple

from source_facts import LANGUAGES, FileFacts, feature_words, parse_file, role_of

EXCLUDED_DIRS = {
    ".git", ".claude", ".build", ".swiftpm", "build", "Build", "DerivedData", "Pods", "Carthage", "node_modules",
    "venv", ".venv", "env", "__pycache__", ".mypy_cache", ".pytest_cache", ".tox", "dist", "target", "out", ".gradle",
    ".idea", "vendor", "site-packages", "generated", "Generated",
}
EXCLUDED_DIR_SUFFIXES = (".xcodeproj", ".xcworkspace", ".xcassets", ".xcdatamodeld", ".egg-info", ".bundle",
                         ".lproj", ".playground")
DOC_SUFFIXES = {".md", ".markdown", ".rst"}

# Folder names that group files by kind rather than by feature.
KIND_DIRS = {
    "views", "view", "screens", "pages", "components", "cells", "viewmodels", "view_models", "viewcontrollers",
    "controllers", "services", "service", "managers", "models", "model", "entities", "dto", "dtos", "schemas",
    "api", "apis", "networking", "network", "clients", "repositories", "repository", "stores", "helpers",
    "utils", "utilities", "extensions", "protocols", "adapters", "handlers", "routes", "routers", "coordinators",
    "presenters", "interactors", "providers", "mappers", "factories", "dao", "daos", "fragments", "activities",
}


# ----------------------------------------------------------------------
# Discovery
# ----------------------------------------------------------------------

def discover(root: Path, languages: Set[str]) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Source files (path, language) and doc files under `root`, skipping build output, dependencies, hidden folders
    and nested repositories (agent worktrees, submodules), whose copies would double every count."""
    sources: List[Tuple[str, str]] = []
    docs: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in EXCLUDED_DIRS and not d.startswith(".") and not d.endswith(EXCLUDED_DIR_SUFFIXES)
            and not (current / d / ".git").exists()
        )
        for name in sorted(filenames):
            rel = (current / name).relative_to(root).as_posix()
            suffix = Path(name).suffix
            if suffix in LANGUAGES and LANGUAGES[suffix] in languages:
                sources.append((rel, LANGUAGES[suffix]))
            elif suffix.lower() in DOC_SUFFIXES:
                docs.append(rel)
    return sources, docs


def parent_dir(path: str) -> str:
    parent = PurePosixPath(path).parent.as_posix()
    return "" if parent == "." else parent


# ----------------------------------------------------------------------
# Reference resolution
# ----------------------------------------------------------------------

class Resolver:
    """Turns each file's raw references into edges to the project files that declare them."""

    def __init__(self, facts: Dict[str, FileFacts]):
        self.facts = facts
        self.type_index: Dict[Tuple[str, str], List[str]] = defaultdict(list)  # (language, simple name) -> files
        self.java_fq: Dict[str, str] = {}
        self.py_index: Dict[str, List[str]] = defaultdict(list)
        self.ambiguous: List[dict] = []
        for path, f in facts.items():
            if f.is_test:
                continue
            for decl in f.declared:
                if f.language in ("swift", "java") and not (decl.public and decl.top_level):
                    continue  # private and nested types can't be named from another file
                self.type_index[(f.language, decl.name)].append(path)
                if f.language == "java":
                    self.java_fq[f"{f.package}.{decl.name}" if f.package else decl.name] = path
            if f.language == "python":
                parts = f.package.split(".") if f.package else []
                for i in range(len(parts)):
                    self.py_index[".".join(parts[i:])].append(path)

    def resolve(self, f: FileFacts) -> Dict[str, Set[str]]:
        if f.language == "swift":
            edges = self._resolve_types(f, self._swift_candidates)
        elif f.language == "java":
            edges = self._resolve_types(f, self._java_candidates)
        else:
            edges = self._resolve_python(f)
        edges.pop(f.path, None)
        return edges

    # Swift and Java: names -> declaring files

    def _resolve_types(self, f: FileFacts, candidates_for) -> Dict[str, Set[str]]:
        edges: Dict[str, Set[str]] = defaultdict(set)
        for name in sorted(f.references):
            candidates = [c for c in candidates_for(f, name) if c != f.path]
            target = self._pick(f.path, candidates, name)
            if target:
                edges[target].add(name)
        return edges

    def _swift_candidates(self, f: FileFacts, name: str) -> List[str]:
        return self.type_index.get(("swift", name), [])

    def _java_candidates(self, f: FileFacts, name: str) -> List[str]:
        own = f"{f.package}.{name}" if f.package else name
        if own in self.java_fq:
            return [self.java_fq[own]]
        for module, names, _ in f.imports:
            if names == ("*",):
                hit = self.java_fq.get(f"{module}.{name}")
            else:  # `import a.b.Name;` or `import static a.b.Name.member;`
                hit = self.java_fq.get(module) if module.rsplit(".", 1)[-1] == name else None
            if hit:
                return [hit]
        return self.type_index.get(("java", name), [])

    # Python: imports -> modules

    def _resolve_python(self, f: FileFacts) -> Dict[str, Set[str]]:
        edges: Dict[str, Set[str]] = defaultdict(set)
        own_parts = f.package.split(".") if f.package else []
        is_package = PurePosixPath(f.path).name == "__init__.py"
        for module, names, level in f.imports:
            if level:
                base = own_parts if is_package else own_parts[:-1]
                base = base[: len(base) - (level - 1)] if level > 1 else base
                full = ".".join(base + (module.split(".") if module else []))
            else:
                full = module
            if not full and not names:
                continue
            if names:
                for name in names:
                    if name == "*":
                        target = self._python_module(f.path, full)
                    else:
                        sub = f"{full}.{name}" if full else name
                        target = self._python_module(f.path, sub, quiet=True) or self._python_module(f.path, full)
                    if target:
                        edges[target].add(name if name != "*" else full)
            else:
                target = self._python_module(f.path, full)
                if target:
                    edges[target].add(full.rsplit(".", 1)[-1])
        return edges

    def _python_module(self, importer: str, dotted: str, quiet: bool = False) -> Optional[str]:
        parts = dotted.split(".") if dotted else []
        # `import a.b.c` may name a module or `a.b` + attribute; try the longest module first.
        while parts:
            candidates = [c for c in self.py_index.get(".".join(parts), []) if c != importer]
            if candidates:
                return self._pick(importer, candidates, dotted, quiet=quiet)
            parts = parts[:-1]
            if quiet:
                return None
        return None

    def _pick(self, importer: str, candidates: List[str], name: str, quiet: bool = False) -> Optional[str]:
        """One candidate wins; otherwise the one sharing the most leading folders with the importer; a tie is
        recorded as ambiguous and dropped (a wrong edge is worse than a missing one)."""
        unique = sorted(set(candidates))
        if not unique:
            return None
        if len(unique) == 1:
            return unique[0]
        importer_parts = PurePosixPath(importer).parts[:-1]

        def shared(path: str) -> int:
            n = 0
            for a, b in zip(importer_parts, PurePosixPath(path).parts[:-1]):
                if a != b:
                    break
                n += 1
            return n

        scores = sorted(((shared(c), c) for c in unique), reverse=True)
        if scores[0][0] > scores[1][0]:
            return scores[0][1]
        if not quiet and len(self.ambiguous) < 200:
            self.ambiguous.append({"file": importer, "symbol": name, "candidates": unique[:6]})
        return None


# ----------------------------------------------------------------------
# Git co-change
# ----------------------------------------------------------------------

def git_cochange(root: Path, files: Set[str], max_commits: int, max_commit_files: int) -> dict:
    """Pairs of current source files committed together. Commits touching more than `max_commit_files` source files
    (renames, formatting, dependency bumps) say nothing about features and are skipped."""
    result = {"available": False, "commits": 0, "skipped_bulk": 0, "pairs": [], "changes": {}}
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", "--no-merges", "--relative", "--name-only", "--format=%x1e",
             "-n", str(max_commits), "--", "."],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=120,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return result
    result["available"] = True
    changes: Counter = Counter()
    pairs: Counter = Counter()
    for block in out.split("\x1e"):
        touched = sorted({line.strip() for line in block.splitlines() if line.strip() in files})
        if not touched:
            continue
        if len(touched) > max_commit_files:
            result["skipped_bulk"] += 1
            continue
        result["commits"] += 1
        changes.update(touched)
        for i, a in enumerate(touched):
            for b in touched[i + 1:]:
                pairs[(a, b)] += 1
    result["changes"] = dict(changes)
    result["pairs"] = sorted(
        ([a, b, n, round(n / min(changes[a], changes[b]), 2)] for (a, b), n in pairs.items() if n >= 2),
        key=lambda p: (-p[2], -p[3], p[0], p[1]),
    )
    return result


# ----------------------------------------------------------------------
# Name words, kind folders, directories, docs
# ----------------------------------------------------------------------

def name_groups(prod: Iterable[FileFacts]) -> List[dict]:
    groups: Dict[str, List[str]] = defaultdict(list)
    for f in prod:
        words = feature_words(f.stem)
        if words:
            groups[words[0]].append(f.path)
    result = []
    for word, paths in groups.items():
        if len(paths) < 2:
            continue
        dirs = sorted({parent_dir(p) for p in paths})
        result.append({"word": word, "files": sorted(paths), "dirs": dirs, "scattered": len(dirs) > 1})
    return sorted(result, key=lambda g: (-len(g["dirs"]), -len(g["files"]), g["word"]))


def kind_folders(prod: List[FileFacts]) -> List[dict]:
    result = []
    dirs = {parent_dir(f.path) for f in prod}
    candidates = set()
    for d in dirs:
        parts = PurePosixPath(d).parts
        for i, part in enumerate(parts):
            if part.lower() in KIND_DIRS:
                candidates.add("/".join(parts[: i + 1]))
    for d in sorted(candidates):
        inside = [f for f in prod if f.path.startswith(d + "/")]
        words = Counter(w[0] for w in (feature_words(f.stem) for f in inside) if w)
        result.append({
            "dir": d,
            "files": len(inside),
            "feature_words": dict(words.most_common()),
            "roles": dict(Counter(role_of(f.stem) for f in inside).most_common()),
        })
    return result


def directory_summary(prod: List[FileFacts], edges: Dict[Tuple[str, str], int]) -> List[dict]:
    stats: Dict[str, dict] = {}
    for f in prod:
        d = parent_dir(f.path)
        stats.setdefault(d, {"dir": d, "files": 0, "internal": 0, "outgoing": 0, "targets": Counter()})
        stats[d]["files"] += 1
    for (src, dst), w in edges.items():
        a, b = parent_dir(src), parent_dir(dst)
        if a == b:
            stats[a]["internal"] += w
        else:
            stats[a]["outgoing"] += w
            stats[a]["targets"][b] += w
    result = []
    for d in sorted(stats):
        s = stats[d]
        total = s["internal"] + s["outgoing"]
        result.append({"dir": d or ".", "files": s["files"], "internal": s["internal"], "outgoing": s["outgoing"],
                       "locality": round(s["internal"] / total, 2) if total else None,
                       "targets": dict(s["targets"].most_common(6))})
    return result


def _identifier_like(name: str) -> bool:
    """`CartView` and `collect_evidence` read as code; `scan` or `render` may just be English words."""
    return "_" in name or any(c.isupper() for c in name)


def _alternation(words: Iterable[str]) -> str:
    words = sorted(words, key=len, reverse=True)
    return "|".join(re.escape(w) for w in words) if words else "(?!)"


def doc_mentions(root: Path, docs: List[str], prod: List[FileFacts]) -> List[dict]:
    """For each doc, the source files whose type names or file names it mentions. A file counts by its name with
    extension (`scan.py`); a name that reads as a plain word (`scan`) counts only as code (`` `scan` ``, `scan(`)."""
    names: Dict[str, Set[str]] = defaultdict(set)
    extensions: Dict[str, Set[str]] = defaultdict(set)
    for f in prod:
        if len(f.stem) >= 4:
            names[f.stem].add(f.path)
            extensions[f.stem].add(PurePosixPath(f.path).suffix)
        for decl in f.declared:
            if decl.public and len(decl.name) >= 4:
                names[decl.name].add(f.path)
    unique = {n: next(iter(p)) for n, p in names.items() if len(p) == 1}
    result = []
    if not unique:
        return [{"path": d, "mentions": {}} for d in docs]
    file_names = {n + ext: n for n in unique for ext in extensions.get(n, ())}
    plain = _alternation(n for n in unique if not _identifier_like(n))
    pattern = re.compile(
        rf"\b(?P<file>{_alternation(file_names)})\b"
        rf"|\b(?P<ident>{_alternation(n for n in unique if _identifier_like(n))})\b"
        rf"|`(?P<code>{plain})`|\b(?P<call>{plain})\("
    )
    for doc in docs:
        try:
            text = (root / doc).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        counts = Counter(
            unique[file_names[m.group("file")] if m.group("file") else m.group("ident") or m.group("code") or m.group("call")]
            for m in pattern.finditer(text)
        )
        result.append({"path": doc, "mentions": dict(counts.most_common(15))})
    return result


# ----------------------------------------------------------------------
# Build
# ----------------------------------------------------------------------

def build_evidence(root: Path, languages: Optional[Set[str]] = None, use_git: bool = True,
                   max_commits: int = 500, max_commit_files: int = 40) -> dict:
    root = root.resolve()
    languages = languages or set(LANGUAGES.values())
    sources, docs = discover(root, languages)
    facts = {rel: parse_file(root, rel, lang) for rel, lang in sources}
    resolver = Resolver(facts)

    edges: Dict[Tuple[str, str], int] = {}
    test_edges: Dict[Tuple[str, str], int] = {}
    depends_on: Dict[str, Dict[str, object]] = defaultdict(dict)  # file -> {dst: symbols (prod) or weight (test)}
    used_by: Dict[str, Set[str]] = defaultdict(set)
    for path, f in facts.items():
        for dst, syms in resolver.resolve(f).items():
            if facts[dst].is_test:
                continue
            if f.is_test:
                test_edges[(path, dst)] = len(syms)
                depends_on[path][dst] = len(syms)
            else:
                edges[(path, dst)] = len(syms)
                depends_on[path][dst] = sorted(syms)
                used_by[dst].add(path)

    prod = [f for f in facts.values() if not f.is_test]
    tests = [f for f in facts.values() if f.is_test]
    prod_paths = {f.path for f in prod}
    cochange = git_cochange(root, prod_paths, max_commits, max_commit_files) if use_git else {
        "available": False, "commits": 0, "skipped_bulk": 0, "pairs": [], "changes": {}}

    files = []
    for f in sorted(facts.values(), key=lambda x: x.path):
        files.append({
            "path": f.path,
            "language": f.language,
            "is_test": f.is_test,
            "role": role_of(f.stem),
            "feature_words": feature_words(f.stem),
            "declared": [d.name for d in f.declared],
            "undocumented": f.undocumented,
            "entry_points": f.entry_points,
            "depends_on": dict(sorted(depends_on.get(f.path, {}).items())),
            "used_by": sorted(used_by.get(f.path, [])),
            "parse_error": f.parse_error,
        })

    return {
        "root": str(root),
        "summary": {
            "languages": dict(Counter(f.language for f in facts.values())),
            "production_files": len(prod),
            "test_files": len(tests),
            "reference_edges": len(edges),
            "test_edges": len(test_edges),
            "ambiguous_references": len(resolver.ambiguous),
            "doc_files": len(docs),
            "undocumented_types": sum(len(f.undocumented) for f in prod),
            "git_commits_used": cochange["commits"],
        },
        "files": files,
        "edges": [[s, d, w] for (s, d), w in sorted(edges.items())],
        "test_edges": [[s, d, w] for (s, d), w in sorted(test_edges.items())],
        "cochange": cochange,
        "name_groups": name_groups(prod),
        "kind_folders": kind_folders(prod),
        "directories": directory_summary(prod, edges),
        "docs": doc_mentions(root, docs, prod),
        "ambiguous": resolver.ambiguous,
    }


# ----------------------------------------------------------------------
# Output
# ----------------------------------------------------------------------

def _short(path: str) -> str:
    return PurePosixPath(path).name


def render_text(ev: dict, top: int, markdown: bool = False) -> str:
    h = (lambda t: f"\n## {t}\n") if markdown else (lambda t: f"\n=== {t} ===")
    bullet = "- " if markdown else "  "
    out: List[str] = []
    s = ev["summary"]
    out.append(("# " if markdown else "") + f"Structure evidence: {ev['root']}")
    out.append(f"{bullet}Files: {s['production_files']} production, {s['test_files']} test "
               f"({', '.join(f'{k} {v}' for k, v in sorted(s['languages'].items()))})")
    out.append(f"{bullet}Reference edges: {s['reference_edges']} (ambiguous names dropped: {s['ambiguous_references']})")
    git = ev["cochange"]
    out.append(f"{bullet}Git co-change: " + (f"{git['commits']} commits used, {git['skipped_bulk']} bulk commits skipped"
                                              if git["available"] else "not available"))
    out.append(f"{bullet}Docs: {s['doc_files']} files; public types without header comment: {s['undocumented_types']}")

    out.append(h("Kind folders (grouped by kind, not feature)"))
    if not ev["kind_folders"]:
        out.append(f"{bullet}none")
    for k in ev["kind_folders"]:
        words = ", ".join(f"{w} {n}" for w, n in list(k["feature_words"].items())[:10])
        out.append(f"{bullet}{k['dir']}/  {k['files']} files; feature words: {words or '-'}")

    out.append(h("Name groups spread over several folders"))
    scattered = [g for g in ev["name_groups"] if g["scattered"]][:top]
    if not scattered:
        out.append(f"{bullet}none")
    for g in scattered:
        out.append(f"{bullet}{g['word']}: {len(g['files'])} files in {len(g['dirs'])} folders -> "
                   + ", ".join(g["files"][:8]) + (" ..." if len(g["files"]) > 8 else ""))

    out.append(h("Entry points"))
    entries = [f for f in ev["files"] if f["entry_points"]]
    if not entries:
        out.append(f"{bullet}none found")
    for f in entries[: top * 2]:
        out.append(f"{bullet}{f['path']}: {'; '.join(f['entry_points'][:3])}")

    out.append(h("Strongest co-change pairs (count, strength)"))
    if not git["pairs"]:
        out.append(f"{bullet}none" if git["available"] else f"{bullet}git history not available")
    for a, b, n, strength in git["pairs"][:top]:
        out.append(f"{bullet}{a} <-> {b}  ({n}x, {strength})")

    out.append(h("Folders: reference locality (internal / all outgoing)"))
    for d in ev["directories"]:
        loc = "-" if d["locality"] is None else f"{d['locality']:.0%}"
        targets = ", ".join(f"{t or '.'} {w}" for t, w in list(d["targets"].items())[:4])
        out.append(f"{bullet}{d['dir']}/  {d['files']} files, locality {loc}" + (f"; uses {targets}" if targets else ""))

    out.append(h("Dependencies per file (production)"))
    for f in ev["files"]:
        if f["is_test"]:
            continue
        deps = sorted(f["depends_on"])
        users = f["used_by"]
        line = f"{bullet}{f['path']} [{f['role']}]"
        if deps:
            line += " -> " + ", ".join(_short(d) for d in deps[:10]) + (f" (+{len(deps) - 10})" if len(deps) > 10 else "")
        if users:
            line += f"  | used by {len(users)}"
        out.append(line)

    out.append(h("Tests and what they exercise"))
    tests = [f for f in ev["files"] if f["is_test"] and f["depends_on"]]
    for f in tests[: top * 2]:
        deps = sorted(f["depends_on"], key=lambda d: -f["depends_on"][d])
        out.append(f"{bullet}{f['path']} -> " + ", ".join(_short(d) for d in deps[:6]))

    out.append(h("Docs and the source files they mention"))
    for d in ev["docs"]:
        mentions = ", ".join(f"{_short(p)} {n}" for p, n in list(d["mentions"].items())[:6])
        out.append(f"{bullet}{d['path']}: {mentions or 'no source mentions'}")

    out.append(h("Header audit: public types without a header comment"))
    by_dir: Dict[str, int] = Counter()
    for f in ev["files"]:
        if not f["is_test"] and f["undocumented"]:
            by_dir[parent_dir(f["path"]) or "."] += len(f["undocumented"])
    if not by_dir:
        out.append(f"{bullet}none")
    for d, n in sorted(by_dir.items(), key=lambda x: -x[1])[:top]:
        out.append(f"{bullet}{d}/: {n}")

    if ev["ambiguous"]:
        out.append(h("Ambiguous names (same type declared in several files; edges dropped)"))
        for a in ev["ambiguous"][:top]:
            out.append(f"{bullet}{a['file']}: {a['symbol']} -> {', '.join(a['candidates'])}")
    return "\n".join(out) + "\n"


def parse_languages(value: Optional[str]) -> Optional[Set[str]]:
    if not value:
        return None
    langs = {v.strip().lower() for v in value.split(",") if v.strip()}
    unknown = langs - set(LANGUAGES.values())
    if unknown:
        raise SystemExit(f"Unknown language(s): {', '.join(sorted(unknown))}. Use swift, python, java.")
    return langs


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Collect feature-grouping evidence for a project.")
    parser.add_argument("root", type=Path)
    parser.add_argument("--lang", help="comma-separated: swift,python,java (default: all)")
    parser.add_argument("--format", choices=["text", "markdown", "json"], default="text")
    parser.add_argument("--output", type=Path, help="also write the full JSON evidence here")
    parser.add_argument("--no-git", action="store_true", help="skip git co-change")
    parser.add_argument("--max-commits", type=int, default=500)
    parser.add_argument("--max-commit-files", type=int, default=40,
                        help="skip commits touching more source files than this (bulk changes)")
    parser.add_argument("--top", type=int, default=25)
    args = parser.parse_args(argv)
    if not args.root.is_dir():
        print(f"Not a directory: {args.root}", file=sys.stderr)
        return 2
    ev = build_evidence(args.root, parse_languages(args.lang), not args.no_git, args.max_commits,
                        args.max_commit_files)
    if args.output:
        if not args.output.parent.exists():
            # a folder made only for this output ignores itself, so the repo's .gitignore stays untouched
            args.output.parent.mkdir(parents=True)
            (args.output.parent / ".gitignore").write_text("*\n", encoding="utf-8")
        args.output.write_text(json.dumps(ev, indent=2) + "\n", encoding="utf-8")
    if args.format == "json":
        print(json.dumps(ev, indent=2))
    else:
        print(render_text(ev, args.top, markdown=args.format == "markdown"), end="")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
