#!/usr/bin/env python3
"""
test_collect_evidence.py

Unit tests for source_facts.py and collect_evidence.py: per-language parsing, reference resolution, git co-change,
name groups, kind folders, docs and the header audit.
"""

import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from collect_evidence import build_evidence, discover
from source_facts import feature_words, parse_java, parse_python, parse_swift, role_of


def write(root: Path, files: dict) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(content), encoding="utf-8")


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def init_repo(root: Path) -> None:
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    git(root, "config", "commit.gpgsign", "false")


def commit(root: Path, files: dict, message: str) -> None:
    write(root, files)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


SWIFT_APP = {
    "App/Views/CheckoutView.swift": """
        import SwiftUI

        /// Shows the cart total and the pay button.
        struct CheckoutView: View {
            @State var model = CheckoutViewModel()
            var body: some View { Text("Pay \\(model.total)") }
        }
    """,
    "App/ViewModels/CheckoutViewModel.swift": """
        import Foundation

        @Observable
        final class CheckoutViewModel {
            let service = CheckoutService()
            var total: Decimal { service.total }
        }
    """,
    "App/Services/CheckoutService.swift": """
        // Talks to the payment API. CheckoutView is mentioned here only in a comment.
        final class CheckoutService {
            let client = APIClient()
            var total: Decimal { 0 }
        }
    """,
    "App/Networking/APIClient.swift": """
        final class APIClient {
            let label = "ProfileView in a string"
        }
    """,
    "App/Views/ProfileView.swift": """
        import SwiftUI
        struct ProfileView: View {
            let client = APIClient()
            var body: some View { Text("Profile") }
        }
    """,
    "App/MyApp.swift": """
        import SwiftUI
        @main
        struct MyApp: App {
            var body: some Scene { WindowGroup { CheckoutView() } }
        }
    """,
    "AppTests/CheckoutServiceTests.swift": """
        import Testing
        @testable import App
        @Test func totalIsZero() { #expect(CheckoutService().total == 0) }
    """,
}


class TestNames(unittest.TestCase):
    def test_feature_words_drop_role_suffixes_and_prefixes(self):
        self.assertEqual(feature_words("CheckoutViewModel"), ["checkout"])
        self.assertEqual(feature_words("test_checkout_service"), ["checkout"])
        self.assertEqual(feature_words("PaymentMethodListView"), ["payment", "method"])
        self.assertEqual(feature_words("Cart+Formatting"), ["cart"])
        self.assertEqual(feature_words("AppView"), [])

    def test_role_of_uses_the_last_role_word(self):
        self.assertEqual(role_of("CheckoutViewModel"), "viewmodel")
        self.assertEqual(role_of("CheckoutView"), "view")
        self.assertEqual(role_of("APIClient"), "api")
        self.assertEqual(role_of("Cart+Formatting"), "util")
        self.assertEqual(role_of("Cart"), "other")


class TestSwiftFacts(unittest.TestCase):
    def test_references_ignore_comments_and_strings(self):
        facts = parse_swift("App/Services/CheckoutService.swift", SWIFT_APP["App/Services/CheckoutService.swift"])
        self.assertIn("APIClient", facts.references)
        self.assertNotIn("CheckoutView", facts.references)

    def test_doc_comment_above_attributes_counts_as_header(self):
        documented = parse_swift("a.swift", SWIFT_APP["App/Views/CheckoutView.swift"])
        undocumented = parse_swift("b.swift", SWIFT_APP["App/ViewModels/CheckoutViewModel.swift"])
        self.assertEqual(documented.undocumented, [])
        self.assertEqual(undocumented.undocumented, ["CheckoutViewModel"])

    def test_extension_links_to_the_extended_type(self):
        facts = parse_swift("Cart+Format.swift", "extension Cart {\n    func format() {}\n}\n")
        self.assertEqual(facts.declared, [])
        self.assertIn("Cart", facts.references)

    def test_main_app_is_an_entry_point(self):
        facts = parse_swift("App/MyApp.swift", SWIFT_APP["App/MyApp.swift"])
        self.assertIn("@main", facts.entry_points)
        self.assertIn("SwiftUI App", facts.entry_points)

    def test_private_types_are_not_audited(self):
        facts = parse_swift("a.swift", "private struct Helper {}\nstruct Public {}\n")
        self.assertEqual(facts.undocumented, ["Public"])


class TestPythonFacts(unittest.TestCase):
    def test_imports_routes_and_docstrings(self):
        src = '''
            """Checkout routes."""
            from fastapi import APIRouter
            from .service import CheckoutService
            from ..core import db

            router = APIRouter()

            class Cart:
                pass

            @router.post("/pay")
            def pay():
                pass
        '''
        facts = parse_python("shop/checkout/routes.py", textwrap.dedent(src))
        self.assertEqual(facts.package, "shop.checkout.routes")
        self.assertIn(("service", ("CheckoutService",), 1), facts.imports)
        self.assertIn(("core", ("db",), 2), facts.imports)
        self.assertIn("@router.post pay()", facts.entry_points)
        self.assertEqual(facts.undocumented, ["Cart"])

    def test_syntax_error_is_reported_not_raised(self):
        facts = parse_python("bad.py", "def broken(:\n")
        self.assertIsNotNone(facts.parse_error)


class TestJavaFacts(unittest.TestCase):
    def test_package_imports_types_and_masking(self):
        src = '''
            package com.shop.checkout;

            import com.shop.core.Money;
            import com.shop.api.*;

            /** Coordinates a checkout. */
            @Service
            public class CheckoutService {
                // PaymentGateway in a comment
                String s = "Refund in a string";
                Money total() { return Money.zero(); }
                private static class Helper {}
            }
        '''
        facts = parse_java("src/main/java/com/shop/checkout/CheckoutService.java", textwrap.dedent(src))
        self.assertEqual(facts.package, "com.shop.checkout")
        self.assertIn(("com.shop.core.Money", (), 0), facts.imports)
        self.assertIn(("com.shop.api", ("*",), 0), facts.imports)
        self.assertIn("Money", facts.references)
        self.assertNotIn("PaymentGateway", facts.references)
        self.assertNotIn("Refund", facts.references)
        self.assertEqual(facts.undocumented, [])

    def test_controller_is_an_entry_point(self):
        facts = parse_java("src/main/java/a/OrderController.java", "@RestController\nclass OrderController {}\n")
        self.assertIn("Spring controller", facts.entry_points)


class TestEvidence(unittest.TestCase):
    def test_swift_project_edges_tests_kind_folders_and_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, SWIFT_APP)
            ev = build_evidence(root, use_git=False)
            edges = {(s, d) for s, d, _ in ev["edges"]}
            self.assertIn(("App/Views/CheckoutView.swift", "App/ViewModels/CheckoutViewModel.swift"), edges)
            self.assertIn(("App/Services/CheckoutService.swift", "App/Networking/APIClient.swift"), edges)
            self.assertNotIn(("App/Services/CheckoutService.swift", "App/Views/CheckoutView.swift"), edges)
            self.assertIn(("AppTests/CheckoutServiceTests.swift", "App/Services/CheckoutService.swift"),
                          {(s, d) for s, d, _ in ev["test_edges"]})
            checkout = next(g for g in ev["name_groups"] if g["word"] == "checkout")
            self.assertEqual(len(checkout["files"]), 3)
            self.assertTrue(checkout["scattered"])
            self.assertIn("App/Views", [k["dir"] for k in ev["kind_folders"]])
            files = {f["path"]: f for f in ev["files"]}
            self.assertEqual(files["App/Networking/APIClient.swift"]["used_by"],
                             ["App/Services/CheckoutService.swift", "App/Views/ProfileView.swift"])

    def test_ambiguous_type_names_are_dropped_not_guessed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, {
                "A/Item.swift": "struct Item {}\n",
                "B/Item.swift": "struct Item {}\n",
                "C/User.swift": "struct User { let item: Item }\n",
            })
            ev = build_evidence(root, use_git=False)
            self.assertEqual(ev["edges"], [])
            self.assertEqual(ev["ambiguous"][0]["symbol"], "Item")

    def test_nested_and_private_types_do_not_capture_framework_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, {
                "A/List.swift": "struct LoginList {\n    struct Group {}\n}\nprivate struct Section {}\n",
                "B/Screen.swift": "struct Screen { var body: some View { Group { Section {} } } }\n",
                "src/a/Outer.java": "package a;\npublic class Outer {\n    public static class Node {}\n}\n",
                "src/b/User.java": "package b;\npublic class User { Node n; }\n",
            })
            ev = build_evidence(root, use_git=False)
            self.assertEqual(ev["edges"], [])
            files = {f["path"]: f for f in ev["files"]}
            self.assertEqual(files["A/List.swift"]["undocumented"], ["LoginList"])

    def test_same_folder_wins_an_ambiguous_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, {
                "A/Item.swift": "struct Item {}\n",
                "B/Item.swift": "struct Item {}\n",
                "B/User.swift": "struct User { let item: Item }\n",
            })
            ev = build_evidence(root, use_git=False)
            self.assertEqual([(s, d) for s, d, _ in ev["edges"]], [("B/User.swift", "B/Item.swift")])

    def test_python_absolute_relative_and_package_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, {
                "shop/__init__.py": "",
                "shop/core/__init__.py": "",
                "shop/core/db.py": "def connect(): pass\n",
                "shop/checkout/__init__.py": "",
                "shop/checkout/service.py": "from ..core import db\nfrom shop.core.db import connect\n",
                "shop/checkout/routes.py": "from .service import pay\nimport json\n",
                "tests/test_service.py": "from shop.checkout import service\n",
            })
            ev = build_evidence(root, use_git=False)
            edges = {(s, d) for s, d, _ in ev["edges"]}
            self.assertIn(("shop/checkout/service.py", "shop/core/db.py"), edges)
            self.assertIn(("shop/checkout/routes.py", "shop/checkout/service.py"), edges)
            self.assertIn(("tests/test_service.py", "shop/checkout/service.py"),
                          {(s, d) for s, d, _ in ev["test_edges"]})

    def test_java_resolution_through_package_import_and_wildcard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = "src/main/java/com/shop"
            write(root, {
                f"{base}/core/Money.java": "package com.shop.core;\npublic class Money {}\n",
                f"{base}/api/Gateway.java": "package com.shop.api;\npublic interface Gateway {}\n",
                f"{base}/checkout/Cart.java": "package com.shop.checkout;\npublic class Cart {}\n",
                f"{base}/checkout/CheckoutService.java": (
                    "package com.shop.checkout;\nimport com.shop.core.Money;\nimport com.shop.api.*;\n"
                    "public class CheckoutService { Cart c; Money m; Gateway g; String s; }\n"),
            })
            ev = build_evidence(root, use_git=False)
            targets = {d for s, d, _ in ev["edges"] if s.endswith("CheckoutService.java")}
            self.assertEqual(targets, {f"{base}/checkout/Cart.java", f"{base}/core/Money.java",
                                       f"{base}/api/Gateway.java"})

    def test_git_cochange_counts_pairs_and_skips_bulk_commits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            commit(root, {"a.py": "x = 1\n", "b.py": "y = 1\n", "c.py": "z = 1\n"}, "init")
            commit(root, {"a.py": "x = 2\n", "b.py": "y = 2\n"}, "ab")
            commit(root, {"a.py": "x = 3\n", "b.py": "y = 3\n"}, "ab again")
            ev = build_evidence(root, max_commit_files=2)
            self.assertEqual(ev["cochange"]["skipped_bulk"], 1)
            self.assertEqual(ev["cochange"]["pairs"], [["a.py", "b.py", 2, 1.0]])

    def test_discovery_skips_build_hidden_and_nested_repositories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, {
                "src/a.py": "",
                "build/b.py": "",
                ".claude/worktrees/x/c.py": "",
                "vendor_clone/d.py": "",
                "App.xcodeproj/e.swift": "",
                "docs/guide.md": "# Guide\n",
            })
            (root / "vendor_clone" / ".git").mkdir()
            sources, docs = discover(root, {"python", "swift"})
            self.assertEqual(sources, [("src/a.py", "python")])
            self.assertEqual(docs, ["docs/guide.md"])

    def test_docs_mentions_map_to_source_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, SWIFT_APP)
            write(root, {"docs/checkout.md": "CheckoutService calls APIClient. CheckoutService retries.\n"})
            ev = build_evidence(root, use_git=False)
            doc = next(d for d in ev["docs"] if d["path"] == "docs/checkout.md")
            self.assertEqual(doc["mentions"], {"App/Services/CheckoutService.swift": 2,
                                               "App/Networking/APIClient.swift": 1})

    def test_plain_word_file_names_count_only_with_extension_or_as_code(self):
        # The word "scan" in prose used to count as a mention of scan.py.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, {"tool/scan.py": "def scan_all():\n    pass\n", "tool/render.py": "def render():\n    pass\n"})
            write(root, {"docs/guide.md": "We scan and render things. Run scan.py, then `render` or render().\n"})
            ev = build_evidence(root, use_git=False)
            doc = next(d for d in ev["docs"] if d["path"] == "docs/guide.md")
            self.assertEqual(doc["mentions"], {"tool/render.py": 2, "tool/scan.py": 1})



class TestOutputFolder(unittest.TestCase):
    def run_main(self, root: Path, output: Path) -> None:
        import sys
        subprocess.run([sys.executable, str(Path(__file__).with_name("collect_evidence.py")), str(root),
                        "--no-git", "--output", str(output), "--format", "json"], check=True, capture_output=True)

    def test_new_output_folder_ignores_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, {"app.py": "def main():\n    pass\n"})
            out = root / ".code-analysis-structure" / "evidence.json"
            self.run_main(root, out)
            self.assertTrue(out.is_file())
            self.assertEqual((out.parent / ".gitignore").read_text(encoding="utf-8"), "*\n")

    def test_existing_folder_gets_no_gitignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, {"app.py": "def main():\n    pass\n"})
            self.run_main(root, root / "evidence.json")
            self.assertFalse((root / ".gitignore").exists())

if __name__ == "__main__":
    unittest.main()
