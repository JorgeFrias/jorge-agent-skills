#!/usr/bin/env python3
"""
test_score_layout.py

Unit tests for score_layout.py (move map, before/after metrics, flags, tests/docs placement) and apply_moves.py
(feature selection, dry run, git mv, Xcode classic-group guard, follow-up notes).
"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import apply_moves
from collect_evidence import build_evidence
from score_layout import Layout, _test_suggestion, score
from test_collect_evidence import SWIFT_APP, commit, init_repo, write

FEATURE_MAP = {
    "feature_roots": ["App/Features"],
    "shared_roots": ["App/Core"],
    "moves": {
        "App/Views/CheckoutView.swift": "App/Features/Checkout/CheckoutView.swift",
        "App/ViewModels/CheckoutViewModel.swift": "App/Features/Checkout/CheckoutViewModel.swift",
        "App/Services/CheckoutService.swift": "App/Features/Checkout/CheckoutService.swift",
        "App/Views/ProfileView.swift": "App/Features/Profile/ProfileView.swift",
        "App/Networking/": "App/Core/Networking/",
    },
}


def flags(result, name):
    return [f for f in result["flags"] if f["flag"] == name]


class TestLayout(unittest.TestCase):
    def test_file_moves_win_over_folder_moves_and_longest_folder_wins(self):
        layout = Layout.from_dict({"moves": {
            "./App/": "Src/",
            "App/Views/": "Src/Features/",
            "App/Views/Special.swift": "Elsewhere/Special.swift",
        }})
        self.assertEqual(layout.new_path("App/Views/A.swift"), "Src/Features/A.swift")
        self.assertEqual(layout.new_path("App/Models/B.swift"), "Src/Models/B.swift")
        self.assertEqual(layout.new_path("App/Views/Special.swift"), "Elsewhere/Special.swift")
        self.assertEqual(layout.new_path("Other/C.swift"), "Other/C.swift")

    def test_feature_and_shared_membership(self):
        layout = Layout.from_dict(FEATURE_MAP)
        self.assertEqual(layout.feature_of("App/Features/Checkout/Views/A.swift"), "Checkout")
        self.assertEqual(layout.feature_of("App/Core/Networking/APIClient.swift"), "shared:App/Core/Networking")
        self.assertEqual(layout.feature_of("App/Core/Log.swift"), "shared:App/Core")
        self.assertIsNone(layout.feature_of("App/Features/Loose.swift"))
        self.assertIsNone(layout.feature_of("App/MyApp.swift"))

    def test_test_suggestions_follow_language_norms(self):
        self.assertEqual(_test_suggestion("AppTests/CheckoutTests.swift", "swift", "App/Features/Checkout"),
                         "AppTests/Features/Checkout/CheckoutTests.swift")
        self.assertEqual(_test_suggestion("Tests/LibTests/CartTests.swift", "swift", "Sources/Lib/Features/Cart"),
                         "Tests/LibTests/Features/Cart/CartTests.swift")
        self.assertEqual(_test_suggestion("App/AppTests/CheckoutTests.swift", "swift", "App/App/Features/Checkout"),
                         "App/AppTests/Features/Checkout/CheckoutTests.swift")
        self.assertEqual(_test_suggestion("tests/test_cart.py", "python", "shop/cart"), "shop/cart/tests/test_cart.py")
        self.assertIsNone(_test_suggestion("shop/cart/tests/test_cart.py", "python", "shop/cart"))
        self.assertEqual(
            _test_suggestion("src/test/java/com/shop/CartTest.java", "java", "src/main/java/com/shop/cart"),
            "src/test/java/com/shop/cart/CartTest.java")


class TestScore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        write(self.root, SWIFT_APP)
        write(self.root, {"docs/checkout.md": "CheckoutService and CheckoutViewModel and CheckoutView.\n"})
        self.ev = build_evidence(self.root, use_git=False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_feature_layout_improves_places_and_locality(self):
        result = score(self.ev, Layout.from_dict(FEATURE_MAP))
        checkout = result["features"]["Checkout"]
        self.assertEqual(checkout["places_before"], 3)
        self.assertEqual(checkout["places_after"], 1)
        self.assertEqual(checkout["cohesion"], 1.0)
        self.assertEqual(checkout["shared_deps"], {"shared:App/Core/Networking": 1.0})
        m = result["metrics"]["reference_locality"]
        self.assertGreater(m["after"], m["before"])
        self.assertEqual(result["shared"]["App/Core/Networking"]["used_by_features"], ["Checkout", "Profile"])
        self.assertEqual(result["problems"], [])

    def test_shared_module_with_one_consumer_is_flagged(self):
        data = json.loads(json.dumps(FEATURE_MAP))
        data["moves"]["App/Views/ProfileView.swift"] = "App/Features/Checkout/ProfileView.swift"
        result = score(self.ev, Layout.from_dict(data))
        single = flags(result, "SINGLE_CONSUMER")
        self.assertEqual(single[0]["target"], "App/Core/Networking")
        self.assertIn("only Checkout", single[0]["detail"])

    def test_feature_file_used_by_another_feature_is_flagged(self):
        data = json.loads(json.dumps(FEATURE_MAP))
        data["moves"]["App/Services/CheckoutService.swift"] = "App/Features/Payments/CheckoutService.swift"
        result = score(self.ev, Layout.from_dict(data))
        used = flags(result, "USED_BY_OTHER_FEATURES")
        self.assertEqual(used[0]["target"], "App/Features/Payments/CheckoutService.swift")
        self.assertIn("also used by Checkout", used[0]["detail"])

    def test_flat_and_premature_subfolder_thresholds(self):
        data = json.loads(json.dumps(FEATURE_MAP))
        data["moves"]["App/Views/CheckoutView.swift"] = "App/Features/Checkout/Views/CheckoutView.swift"
        result = score(self.ev, Layout.from_dict(data), threshold=8)
        self.assertEqual(flags(result, "PREMATURE_SUBFOLDERS")[0]["target"], "Checkout")
        result = score(self.ev, Layout.from_dict(FEATURE_MAP), threshold=2)
        self.assertEqual(flags(result, "FLAT_TOO_BIG")[0]["target"], "Checkout")

    def test_unassigned_and_kind_buckets_left_behind(self):
        result = score(self.ev, Layout.from_dict({"feature_roots": ["App/Features"], "moves": {
            "App/Views/CheckoutView.swift": "App/Features/Checkout/CheckoutView.swift"}}))
        self.assertIn("App/Services/", [f["target"] for f in flags(result, "KIND_BUCKET_REMAINS")])
        self.assertTrue(flags(result, "UNASSIGNED"))

    def test_nested_kind_folders_collapse_to_the_outermost(self):
        write(self.root, {"App/Views/Components/Buttons/PayButton.swift": "struct PayButton {}\n"})
        ev = build_evidence(self.root, use_git=False)
        result = score(ev, Layout.from_dict({"feature_roots": ["App/Features"]}))
        targets = [f["target"] for f in flags(result, "KIND_BUCKET_REMAINS")]
        self.assertIn("App/Views/", targets)
        self.assertNotIn("App/Views/Components/Buttons/", targets)

    def test_shared_module_used_only_outside_features_says_so(self):
        result = score(self.ev, Layout.from_dict({"feature_roots": ["App/Features"], "shared_roots": ["App/Core"],
                                                  "moves": {"App/Networking/": "App/Core/Networking/"}}))
        self.assertIn("2 files outside the features do", flags(result, "SINGLE_CONSUMER")[0]["detail"])

    def test_collisions_and_unknown_sources_are_problems(self):
        result = score(self.ev, Layout.from_dict({"moves": {
            "App/Views/CheckoutView.swift": "X/A.swift",
            "App/Views/ProfileView.swift": "X/A.swift",
            "App/Missing.swift": "X/B.swift",
        }}))
        self.assertTrue(any("two files move to X/A.swift" in p for p in result["problems"]))
        self.assertTrue(any("App/Missing.swift" in p for p in result["problems"]))

    def test_tests_and_docs_get_placements(self):
        result = score(self.ev, Layout.from_dict(FEATURE_MAP))
        self.assertEqual(result["tests"], [{
            "test": "AppTests/CheckoutServiceTests.swift", "feature": "Checkout",
            "suggested": "AppTests/Features/Checkout/CheckoutServiceTests.swift"}])
        self.assertEqual(result["docs"][0]["suggested"], "App/Features/Checkout/checkout.md")

    def test_doc_carried_by_a_folder_move_is_not_moved_again(self):
        write(self.root, {"App/Networking/README.md": "APIClient retries twice. APIClient logs.\n"})
        ev = build_evidence(self.root, use_git=False)
        result = score(ev, Layout.from_dict(FEATURE_MAP))
        self.assertNotIn("App/Networking/README.md", [d["doc"] for d in result["docs"]])

    def test_readme_skill_and_index_docs_are_never_moved(self):
        # SKILL.md and README.md belong to their folder even when they mention one feature's files.
        for name in ("README.md", "SKILL.md", "index.md"):
            write(self.root, {f"docs/{name}": "CheckoutService and CheckoutViewModel and CheckoutView.\n"})
        ev = build_evidence(self.root, use_git=False)
        result = score(ev, Layout.from_dict(FEATURE_MAP))
        self.assertEqual([d["doc"] for d in result["docs"]], ["docs/checkout.md"])

    def test_doc_is_never_suggested_onto_an_existing_path(self):
        # Two docs with the same name, or a file already at the target, must not be overwritten.
        write(self.root, {"App/Features/Checkout/checkout.md": "notes\n"})
        ev = build_evidence(self.root, use_git=False)
        result = score(ev, Layout.from_dict(FEATURE_MAP))
        self.assertNotIn("App/Features/Checkout/checkout.md", [d["suggested"] for d in result["docs"]])

    def test_sub_feature_folders_are_not_premature(self):
        # Only role folders (Views/, Services/) are premature in a small feature; a sub-feature folder is not.
        data = json.loads(json.dumps(FEATURE_MAP))
        data["moves"]["App/Views/CheckoutView.swift"] = "App/Features/Checkout/Payment/CheckoutView.swift"
        result = score(self.ev, Layout.from_dict(data), threshold=8)
        self.assertEqual(flags(result, "PREMATURE_SUBFOLDERS"), [])


class TestApplyMoves(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        init_repo(self.root)
        commit(self.root, SWIFT_APP, "init")
        self.map = self.root / "move_map.json"
        self.map.write_text(json.dumps(FEATURE_MAP), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = apply_moves.main([str(self.root), "--map", str(self.map), *args])
        return code, buf.getvalue()

    def test_dry_run_moves_nothing(self):
        code, out = self.run_tool("--feature", "Checkout")
        self.assertEqual(code, 0)
        self.assertIn("Dry run: 3 files for Checkout", out)
        self.assertTrue((self.root / "App/Views/CheckoutView.swift").exists())

    def test_execute_moves_only_the_selected_feature(self):
        code, out = self.run_tool("--feature", "Checkout", "--execute")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "App/Features/Checkout/CheckoutService.swift").exists())
        self.assertTrue((self.root / "App/Views/ProfileView.swift").exists())
        code, out = self.run_tool("--shared", "App/Core/Networking", "--execute")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "App/Core/Networking/APIClient.swift").exists())

    def test_classic_xcode_groups_block_execution(self):
        write(self.root, {"App.xcodeproj/project.pbxproj": "/* CheckoutView.swift */ PBXGroup\n"})
        code, out = self.run_tool("--feature", "Checkout", "--execute")
        self.assertEqual(code, 1)
        self.assertIn("classic groups", out)
        self.assertIn("Nothing moved.", out)
        self.assertTrue((self.root / "App/Views/CheckoutView.swift").exists())

    def test_synchronized_xcode_folders_allow_git_mv(self):
        write(self.root, {"App.xcodeproj/project.pbxproj": "PBXFileSystemSynchronizedRootGroup CheckoutView.swift\n"})
        code, out = self.run_tool("--feature", "Checkout", "--execute")
        self.assertEqual(code, 0, out)
        self.assertIn("synchronized folders", out)

    def tree(self, root=None):
        root = root or self.root
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if ".git" not in p.parts)

    def test_existing_destination_stops_execute_and_moves_nothing(self):
        write(self.root, {"App/Features/Checkout/CheckoutService.swift": "// already here\n"})
        before = self.tree()
        code, out = self.run_tool("--feature", "Checkout", "--execute")
        self.assertEqual(code, 1)
        self.assertIn("Stopped: destination already exists:\n  App/Features/Checkout/CheckoutService.swift", out)
        self.assertEqual(self.tree(), before)

    def test_execute_outside_git_stops_and_moves_nothing(self):
        with tempfile.TemporaryDirectory() as plain:
            plain = Path(plain)
            write(plain, SWIFT_APP)
            before = self.tree(plain)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = apply_moves.main([str(plain), "--map", str(self.map), "--feature", "Checkout", "--execute"])
            self.assertEqual(code, 1)
            self.assertIn("Stopped: not a git repository", buf.getvalue())
            self.assertEqual(self.tree(plain), before)

    def test_list_counts_moves_per_feature(self):
        code, out = self.run_tool("--list")
        self.assertIn("Checkout: 3 moves", out)
        self.assertIn("App/Core/Networking: 1 moves", out)

    def test_python_follow_ups_name_the_importers(self):
        write(self.root, {"shop/__init__.py": "", "shop/db.py": "x = 1\n", "shop/api.py": "from shop import db\n"})
        commit(self.root, {}, "python")
        self.map.write_text(json.dumps({"feature_roots": ["shop/features"], "moves": {
            "shop/db.py": "shop/features/orders/db.py"}}), encoding="utf-8")
        code, out = self.run_tool("--feature", "orders")
        self.assertIn("module shop.db is now shop.features.orders.db; update imports in shop/api.py", out)


if __name__ == "__main__":
    unittest.main()
