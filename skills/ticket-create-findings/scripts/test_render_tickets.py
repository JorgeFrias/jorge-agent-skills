#!/usr/bin/env python3
"""Unit tests for render_tickets.py: filtering, ordering, body contents and contract checks."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import render_tickets


def finding(fp, severity="high", **extra):
    f = {"fingerprint": fp, "severity": severity, "title": "SQL injection", "location": "app.py:3",
         "description": "d", "fix": "use params", "tool": "semgrep", "rule_id": "r1"}
    f.update(extra)
    return f


def run_main(findings=None, raw=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "findings.json")
        path.write_text(raw if raw is not None else json.dumps({"findings": findings}))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = render_tickets.main([str(path), "--min-severity", "medium"])
    return code, out.getvalue(), err.getvalue()


class TestRender(unittest.TestCase):
    def test_orders_by_severity_and_drops_false_positives_and_lower(self):
        fs = [finding("fp1", "medium"), finding("fp2", "critical"), finding("fp3", "low"),
              finding("fp4", "high", triage="false_positive")]
        self.assertEqual([t["fingerprint"] for t in render_tickets.render(fs, "medium")], ["fp2", "fp1"])

    def test_body_carries_fingerprint_and_optional_fields(self):
        f = finding("fp1", other_locations=["app.py:9"], severity_reason="reachable", references=["https://x"])
        body = render_tickets.render([f], "low")[0]["body"]
        self.assertTrue(body.endswith("Fingerprint: fp1"))
        for text in ("`app.py:3` (also `app.py:9`)", "**Why this severity:** reachable", "- https://x"):
            self.assertIn(text, body)

    def test_title_is_capped(self):
        t = render_tickets.render([finding("fp1", title="x" * 400)], "low")[0]["title"]
        self.assertEqual(len(t), 250)


class TestContract(unittest.TestCase):
    def test_valid_file_renders(self):
        code, out, _ = run_main([finding("fp1")])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)[0]["fingerprint"], "fp1")

    def test_missing_field_and_bad_severity_are_reported_not_crashed(self):
        broken = finding("fp1")
        del broken["fix"]
        code, out, err = run_main([broken, finding("fp2", severity="urgent")])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("finding 0: missing fix", err)
        self.assertIn("finding 1: severity 'urgent'", err)

    def test_wrong_shapes_are_reported_not_crashed(self):
        for raw in ('[{"a": 1}]', '{"findings": null}', '{}'):
            code, out, err = run_main(raw=raw)
            self.assertEqual((code, out), (1, ""), raw)
            self.assertIn('top level must be {"findings": [...]}', err)
        code, _, err = run_main(["x", finding(["not", "a", "string"]), finding([]), finding({})])
        self.assertEqual(code, 1)
        self.assertIn("finding 0: not an object", err)
        for i in (1, 2, 3):
            self.assertIn(f"finding {i}: fingerprint must be a string", err)

    def test_invalid_json_is_reported_not_crashed(self):
        code, out, err = run_main(raw="{not json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("findings.json is not valid JSON", err)

    def test_duplicate_fingerprint_and_both_errors_on_one_finding(self):
        broken = finding("fp1", severity="urgent")
        del broken["fix"]
        code, _, err = run_main([finding("fp1"), broken])
        self.assertEqual(code, 1)
        for text in ("finding 1: missing fix", "finding 1: severity 'urgent'", "finding 1: duplicate fingerprint 'fp1'"):
            self.assertIn(text, err)


class TestSecurityScanContract(unittest.TestCase):
    """A findings.json in the shape code-analysis-security's scan.py writes (extra top-level keys and fields)."""

    def test_scan_output_passes_contract_and_renders(self):
        fixture = Path(__file__).resolve().parent / "fixtures" / "security_findings.json"
        data = json.loads(fixture.read_text(encoding="utf-8"))
        self.assertEqual(render_tickets.problems(data), [])
        tickets = render_tickets.render(data["findings"], "high")
        self.assertEqual([t["fingerprint"] for t in tickets], ["vulnfp2", "vulnfp1"])
        self.assertTrue(tickets[0]["title"].startswith("[Security][Critical] "))
        self.assertTrue(tickets[0]["body"].endswith("Fingerprint: vulnfp2"))


if __name__ == "__main__":
    unittest.main()
