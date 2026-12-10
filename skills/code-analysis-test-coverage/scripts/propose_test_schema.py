#!/usr/bin/env python3
"""
propose_test_schema.py

Targeted Testing Schema Generator.
Analyzes a Python or Swift module, type, or function to architect a comprehensive 4-tier testing schema:
- Tier 1: Core Functional & Happy Path Specifications
- Tier 2: Error & Exception Handling Contracts
- Tier 3: Edge Cases & Boundary Values (Null, Empty, Extreme Bounds)
- Tier 4: Parameterized Test Matrix (@pytest.mark.parametrize, or Swift Testing @Test(arguments:))

Swift files (.swift) produce Swift Testing code by default, or XCTest with --swift-style xctest. Generated Swift uses
Xcode editor placeholders (<#...#>) for values the scanner can't know, so Xcode highlights what to fill in.

Strict Guidelines Enforced:
- Descriptive test naming: test_<unit_or_action>_<scenario_or_input>_<expected_outcome>
- Short as possible single-line comments explaining why the test case exists

Usage:
    python propose_test_schema.py --file <path_to_file.py> [options]

Examples:
    python propose_test_schema.py --file api/string_utils.py --format code
    python propose_test_schema.py --file api/services/user_service.py --function get_user --format markdown
    python propose_test_schema.py --file MyApp/Models/Cart.swift --function Cart.discounted --format code
    python propose_test_schema.py --file MyApp/Models/Cart.swift --swift-style xctest --module MyApp
"""

import ast
import argparse
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swift_coverage  # noqa: E402


@dataclass
class ParamInfo:
    name: str
    annotation: Optional[str] = None
    default_value: Optional[str] = None
    label: Optional[str] = None  # Swift argument label (None means unlabelled `_`)


@dataclass
class TestCaseBlueprint:
    test_name: str
    rationale_comment: str  # Short "Why" comment
    tier: str  # Tier 1, Tier 2, Tier 3, Tier 4
    input_description: str
    expected_outcome: str
    is_parametrized: bool = False
    parametrize_params: List[Dict[str, Any]] = field(default_factory=list)
    state: Optional[str] = None  # Swift, no-argument units: the state the test arranges ("with empty state")


@dataclass
class FunctionInspection:
    file_path: str
    function_name: str
    parent_class: Optional[str]
    start_line: int
    end_line: int
    params: List[ParamInfo]
    returns_annotation: Optional[str]
    docstring: Optional[str]
    has_null_guards: bool
    has_boundary_guards: bool
    raised_exceptions: List[str]
    external_calls: List[str]
    blueprints: List[TestCaseBlueprint] = field(default_factory=list)
    language: str = "python"
    kind: str = "func"  # Swift: func | init | subscript | property
    throws: bool = False
    is_async: bool = False
    is_static: bool = False
    is_mutating: bool = False

    @property
    def display_name(self) -> str:
        if self.parent_class:
            return f"{self.parent_class}.{self.function_name}"
        return self.function_name


class TargetFunctionVisitor(ast.NodeVisitor):
    """Visits a target function to extract signatures, guards, raises, and calls."""

    def __init__(self, target_function: Optional[str] = None):
        self.target_function = target_function
        self.inspections: List[FunctionInspection] = []
        self._current_class: Optional[str] = None

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        prev_class = self._current_class
        self._current_class = node.name
        self.generic_visit(node)
        self._current_class = prev_class

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._inspect_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._inspect_func(node)

    def _inspect_func(self, node: Any) -> None:
        if self.target_function:
            if node.name != self.target_function and f"{self._current_class}.{node.name}" != self.target_function:
                return

        params = self._extract_params(node)
        returns = ast.unparse(node.returns) if getattr(node, "returns", None) else None
        docstring = ast.get_docstring(node)

        # Inspect internal body
        has_null_guards = False
        has_boundary_guards = False
        raised_exceptions = []
        external_calls = set()

        for child in ast.walk(node):
            if isinstance(child, ast.Compare):
                for op in child.ops:
                    if isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                        has_boundary_guards = True
                    elif isinstance(op, (ast.Is, ast.IsNot, ast.Eq, ast.NotEq)):
                        has_null_guards = True
            elif isinstance(child, ast.UnaryOp) and isinstance(child.op, ast.Not):
                has_null_guards = True
            elif isinstance(child, ast.Raise):
                exc_name = "Exception"
                if child.exc:
                    if isinstance(child.exc, ast.Name):
                        exc_name = child.exc.id
                    elif isinstance(child.exc, ast.Call):
                        if isinstance(child.exc.func, ast.Name):
                            exc_name = child.exc.func.id
                        elif isinstance(child.exc.func, ast.Attribute):
                            exc_name = child.exc.func.attr
                raised_exceptions.append(exc_name)
            elif isinstance(child, ast.Call):
                if isinstance(child.func, ast.Attribute):
                    external_calls.add(child.func.attr)
                elif isinstance(child.func, ast.Name):
                    external_calls.add(child.func.id)

        inspection = FunctionInspection(
            file_path="",
            function_name=node.name,
            parent_class=self._current_class,
            start_line=node.lineno,
            end_line=getattr(node, "end_lineno", node.lineno),
            params=params,
            returns_annotation=returns,
            docstring=docstring,
            has_null_guards=has_null_guards,
            has_boundary_guards=has_boundary_guards,
            raised_exceptions=raised_exceptions,
            external_calls=sorted(list(external_calls)),
        )

        # Generate test blueprints
        synthesize_blueprints(inspection)
        self.inspections.append(inspection)

    def _extract_params(self, node: Any) -> List[ParamInfo]:
        params = []
        args = node.args
        defaults_offset = len(args.args) - len(args.defaults)

        for i, arg in enumerate(args.args):
            if self._current_class and i == 0 and arg.arg in ("self", "cls"):
                continue
            annotation = ast.unparse(arg.annotation) if arg.annotation else None
            default_val = None
            if i >= defaults_offset:
                default_idx = i - defaults_offset
                default_val = ast.unparse(args.defaults[default_idx])

            params.append(ParamInfo(name=arg.arg, annotation=annotation, default_value=default_val))

        for arg in args.kwonlyargs:
            annotation = ast.unparse(arg.annotation) if arg.annotation else None
            params.append(ParamInfo(name=arg.arg, annotation=annotation, default_value=None))

        return params


def synthesize_blueprints(insp: FunctionInspection) -> None:
    """Builds the 4-tier blueprints. Swift gets its own tier 2/3 wording, then camelCase names."""
    if insp.language == "swift":
        _synthesize_swift_blueprints(insp)
        return
    _synthesize_python_blueprints(insp)


def _synthesize_python_blueprints(insp: FunctionInspection) -> None:
    fn_clean = insp.function_name.lstrip("_")
    prefix = f"test_{fn_clean}"

    # Tier 1: Core Functional & Happy Path
    insp.blueprints.append(
        TestCaseBlueprint(
            test_name=f"{prefix}_returns_expected_result_with_valid_inputs",
            rationale_comment="Verifies nominal specification and return structure under canonical valid inputs.",
            tier="Tier 1: Happy Path",
            input_description="Standard valid inputs matching primary type annotations.",
            expected_outcome="Successful output matching contract.",
        )
    )

    # Tier 2: Error & Exception Handling Contracts
    if insp.raised_exceptions:
        for exc in set(insp.raised_exceptions):
            exc_clean = exc.lower().replace("exception", "").replace("error", "") or "error"
            insp.blueprints.append(
                TestCaseBlueprint(
                    test_name=f"{prefix}_raises_{exc.lower()}_when_input_violates_precondition",
                    rationale_comment=f"Guarantees explicit {exc} contract is enforced when caller provides invalid state.",
                    tier="Tier 2: Error Contract",
                    input_description=f"Input that triggers invalid state for {exc}.",
                    expected_outcome=f"pytest.raises({exc})",
                )
            )
    else:
        insp.blueprints.append(
            TestCaseBlueprint(
                test_name=f"{prefix}_raises_value_error_on_malformed_payload",
                rationale_comment="Guarantees defense-in-depth failure contract when inputs are unparseable.",
                tier="Tier 2: Error Contract",
                input_description="Malformed or mismatched structure.",
                expected_outcome="pytest.raises(ValueError) or graceful error response.",
            )
        )

    # Tier 3: Edge Cases & Boundary Values
    if insp.has_null_guards or any("str" in (p.annotation or "") or "dict" in (p.annotation or "") for p in insp.params):
        insp.blueprints.append(
            TestCaseBlueprint(
                test_name=f"{prefix}_handles_none_and_empty_inputs_safely",
                rationale_comment="Boundary: ensures None, empty string, or empty collection does not trigger unhandled exception.",
                tier="Tier 3: Edge Cases",
                input_description="None, empty string '', empty list [], or empty dict {}.",
                expected_outcome="Safe default return, None, or expected validation rejection.",
            )
        )

    if insp.has_boundary_guards or any("int" in (p.annotation or "") or "float" in (p.annotation or "") for p in insp.params):
        insp.blueprints.append(
            TestCaseBlueprint(
                test_name=f"{prefix}_handles_boundary_numerical_and_length_limits",
                rationale_comment="Boundary: verifies off-by-one, zero, and boundary extremes behave according to specification.",
                tier="Tier 3: Edge Cases",
                input_description="Zero (0), negative (-1), boundary limits (e.g. max page size).",
                expected_outcome="Exact clamping, validation rejection, or boundary evaluation.",
            )
        )

    # Tier 4: Parameterized Matrix
    param_cases = [
        {"id": "canonical_valid", "desc": "Standard valid input", "expected": "valid"},
        {"id": "empty_string_or_whitespace", "desc": "Empty or whitespace-only input", "expected": "normalized_or_none"},
        {"id": "special_symbols_or_unicode", "desc": "UTF-8 emojis, symbols, and punctuation", "expected": "escaped_or_preserved"},
        {"id": "none_input", "desc": "Explicit None value", "expected": "none_or_default"},
    ]
    insp.blueprints.append(
        TestCaseBlueprint(
            test_name=f"{prefix}_parameterized_equivalence_matrix",
            rationale_comment="Matrix: data-driven validation across boundary partitions and character equivalence classes.",
            tier="Tier 4: Parameterized Matrix",
            input_description="Table-driven inputs covering valid, boundary, and special states.",
            expected_outcome="Matrix of deterministic expectations.",
            is_parametrized=True,
            parametrize_params=param_cases,
        )
    )


def generate_python_code(inspection: FunctionInspection, module_import_path: str) -> str:
    """Generate ready-to-paste Python test file with descriptive names and concise why comments."""
    lines = []
    lines.append('"""')
    lines.append(f"Unit tests for {inspection.display_name}")
    lines.append('Generated by test-coverage-analyzer.')
    lines.append('"""')
    lines.append("import pytest")
    if inspection.parent_class:
        lines.append(f"from {module_import_path} import {inspection.parent_class}")
    else:
        lines.append(f"from {module_import_path} import {inspection.function_name}")
    lines.append("")
    lines.append("")

    target_call = inspection.function_name
    if inspection.parent_class:
        target_call = f"{inspection.parent_class}.{inspection.function_name}"

    for bp in inspection.blueprints:
        if bp.is_parametrized:
            lines.append("@pytest.mark.parametrize(")
            lines.append('    "test_input, expected_result",')
            lines.append("    [")
            for c in bp.parametrize_params:
                lines.append(f'        # Why: {c["desc"]}')
                lines.append(f'        pytest.param("sample_{c["id"]}", "expected_{c["id"]}", id="{c["id"]}"),')
            lines.append("    ],")
            lines.append(")")
            lines.append(f"def {bp.test_name}(test_input, expected_result):")
            lines.append(f"    # Why: {bp.rationale_comment}")
            lines.append(f"    result = {target_call}(test_input)")
            lines.append("    assert result is not None, 'Result should satisfy contract'")
            lines.append("")
            lines.append("")
        else:
            lines.append(f"def {bp.test_name}():")
            lines.append(f"    # Why: {bp.rationale_comment}")
            if "raises" in bp.test_name:
                exc_target = inspection.raised_exceptions[0] if inspection.raised_exceptions else "ValueError"
                lines.append(f"    with pytest.raises({exc_target}):")
                lines.append(f"        {target_call}(None)  # Pass invalid trigger")
            else:
                lines.append(f"    # Setup inputs for: {bp.input_description}")
                lines.append(f"    result = {target_call}()")
                lines.append("    assert result is not None, 'Must satisfy contract'")
            lines.append("")
            lines.append("")

    return "\n".join(lines)


def generate_markdown(inspections: List[FunctionInspection], file_path: str) -> str:
    """Generate Markdown testing schema documentation."""
    md = []
    md.append(f"# 📋 Testing Schema Blueprint: `{file_path}`\n")
    md.append("Generated by `/test-coverage-analyzer` to structure comprehensive test coverage.\n")

    for insp in inspections:
        md.append(f"## Function: `{insp.display_name}`\n")
        md.append(f"- **Lines**: `{insp.start_line} - {insp.end_line}`")
        params_str = ", ".join(f"`{p.name}: {p.annotation or 'Any'}`" for p in insp.params) or "`None`"
        md.append(f"- **Parameters**: {params_str}")
        no_return = "Void" if insp.language == "swift" else "Any"
        md.append(f"- **Returns**: `{insp.returns_annotation or no_return}`")
        if insp.raised_exceptions:
            md.append(f"- **Raised Exceptions**: {', '.join(f'`{e}`' for e in set(insp.raised_exceptions))}")
        md.append("\n### Proposed Testing Schema Matrix\n")
        md.append("| Tier | Descriptive Test Name | Rationale (Why) | Input Specification | Expected Outcome |")
        md.append("|---|---|---|---|---|")

        for bp in insp.blueprints:
            md.append(
                f"| **{bp.tier}** | `{bp.test_name}` | *{bp.rationale_comment}* | {bp.input_description} | `{bp.expected_outcome}` |"
            )
        md.append("\n---\n")

    return "\n".join(md)


# ----------------------------------------------------------------------
# Swift
# ----------------------------------------------------------------------

SWIFT_EMPTY_TYPES = re.compile(r"\?|^\[|String|Array|Dictionary|Set<|Data")
SWIFT_NUMERIC_TYPES = re.compile(r"\b(Int\d*|UInt\d*|Double|Float|CGFloat|Decimal|TimeInterval|Date)\b")


def _camel_case(snake_name: str) -> str:
    """`test_discounted_raises_carterror` -> `testDiscountedRaisesCarterror`; inner case of segments is kept."""
    head, *rest = [part for part in snake_name.split("_") if part]
    return head + "".join(part[0].upper() + part[1:] for part in rest)


def _synthesize_stateful_swift_blueprints(insp: FunctionInspection, prefix: str, error_types: List[str]) -> None:
    """No arguments (e.g. `returnAllCards()`, a computed property): the input is the state the unit reads, so the
    plan varies that state (populated, empty, holding an unreadable entry) instead of arguments."""
    returns = bool(insp.returns_annotation) or insp.kind == "property"
    insp.blueprints.append(TestCaseBlueprint(
        test_name=f"{prefix}_{'returns_expected_result' if returns else 'updates_state'}_when_state_is_populated",
        rationale_comment="Core contract: typical stored state produces the documented result.",
        tier="Tier 1: Happy Path",
        input_description="State holding a few valid entries.",
        expected_outcome="#expect(result == expected)" if returns else "#expect(observable state after the call)",
        state="with populated state",
    ))
    if error_types:
        for exc in error_types:
            insp.blueprints.append(TestCaseBlueprint(
                test_name=f"{prefix}_throws_{exc}_when_stored_state_is_invalid",
                rationale_comment=f"Error contract: an unreadable or inconsistent entry must throw {exc}.",
                tier="Tier 2: Error Contract",
                input_description="State holding one unreadable or inconsistent entry.",
                expected_outcome=f"#expect(throws: {exc}.self)",
                state="with an unreadable entry",
            ))
    else:
        insp.blueprints.append(TestCaseBlueprint(
            test_name=f"{prefix}_skips_or_reports_unreadable_entries",
            rationale_comment="Defensive contract: one bad entry must not crash or silently corrupt the result.",
            tier="Tier 2: Error Contract",
            input_description="State holding one unreadable entry among valid ones.",
            expected_outcome="Bad entry skipped or reported; valid entries intact.",
            state="with an unreadable entry",
        ))
    insp.blueprints.append(TestCaseBlueprint(
        test_name=f"{prefix}_{'returns_empty_result' if returns else 'is_a_no_op'}_when_state_is_empty",
        rationale_comment="Boundary: empty state is the first thing a new user hits.",
        tier="Tier 3: Edge Cases",
        input_description="Freshly created, empty state.",
        expected_outcome="Empty result or default value, no error.",
        state="with empty state",
    ))
    if insp.parent_class and not insp.is_static:
        insp.blueprints.append(TestCaseBlueprint(
            test_name=f"{prefix}_parameterized_state_matrix",
            rationale_comment="Matrix: one row per state partition, so a new case is one line.",
            tier="Tier 4: Parameterized Matrix",
            input_description="Table of (instance in a given state, expected) rows.",
            expected_outcome="@Test(arguments:) rows all pass.",
            is_parametrized=True,
            parametrize_params=[
                {"id": "empty", "desc": "Empty state", "expected": "empty_result"},
                {"id": "single_entry", "desc": "Exactly one entry", "expected": "one"},
                {"id": "many_entries", "desc": "Several entries, including ordering", "expected": "many"},
            ] + ([] if error_types else [  # a throwing unit covers this row in its tier-2 test
                {"id": "unreadable_entry", "desc": "One unreadable entry among valid ones", "expected": "error_or_skip"},
            ]),
        ))
    for bp in insp.blueprints:
        bp.test_name = _camel_case(bp.test_name)


def _synthesize_swift_blueprints(insp: FunctionInspection) -> None:
    fn = insp.function_name if insp.kind != "init" else "init"
    prefix = f"test_{fn}"
    if insp.kind != "init" and not any(p.default_value is None for p in insp.params):
        stateful_errors = sorted(set(e for e in insp.raised_exceptions if e[:1].isupper())) or (
            ["Error"] if insp.throws else []
        )
        _synthesize_stateful_swift_blueprints(insp, prefix, stateful_errors)
        return
    error_types = sorted(set(e for e in insp.raised_exceptions if e[:1].isupper())) or (["Error"] if insp.throws else [])
    types = " ".join(p.annotation or "" for p in insp.params)

    if insp.kind == "init":
        happy = "creates_instance_with_valid_inputs"
    elif insp.returns_annotation:
        happy = "returns_expected_result_with_valid_inputs"
    else:
        happy = "updates_state_with_valid_inputs"
    insp.blueprints.append(TestCaseBlueprint(
        test_name=f"{prefix}_{happy}",
        rationale_comment="Core contract: canonical valid inputs produce the documented result.",
        tier="Tier 1: Happy Path",
        input_description="Standard valid arguments for each parameter type.",
        expected_outcome="#expect(result == expected)" if insp.returns_annotation else "#expect(observable state after the call)",
    ))

    if error_types:
        for exc in error_types:
            insp.blueprints.append(TestCaseBlueprint(
                test_name=f"{prefix}_throws_{exc}_when_input_violates_precondition",
                rationale_comment=f"Error contract: invalid input must throw {exc}, not return a value.",
                tier="Tier 2: Error Contract",
                input_description=f"Input that reaches the `throw` of {exc}.",
                expected_outcome=f"#expect(throws: {exc}.self)",
            ))
    else:
        optional_return = (insp.returns_annotation or "").endswith("?")
        insp.blueprints.append(TestCaseBlueprint(
            test_name=f"{prefix}_rejects_invalid_input_without_side_effects",
            rationale_comment="Defensive contract: a non-throwing API must signal bad input by its result, not crash.",
            tier="Tier 2: Error Contract",
            input_description="Out-of-domain or malformed arguments.",
            expected_outcome="#expect(result == nil)" if optional_return else "Fallback result and unchanged state.",
        ))

    if insp.has_null_guards or SWIFT_EMPTY_TYPES.search(types):
        insp.blueprints.append(TestCaseBlueprint(
            test_name=f"{prefix}_handles_nil_and_empty_inputs_safely",
            rationale_comment="Boundary: nil, empty string and empty collection take the guarded path.",
            tier="Tier 3: Edge Cases",
            input_description='nil, "", [] or [:].',
            expected_outcome="Guarded early return, default value or thrown error.",
        ))
    if insp.has_boundary_guards or SWIFT_NUMERIC_TYPES.search(types):
        insp.blueprints.append(TestCaseBlueprint(
            test_name=f"{prefix}_handles_boundary_numerical_and_length_limits",
            rationale_comment="Boundary: values on, just below and just above each comparison limit.",
            tier="Tier 3: Edge Cases",
            input_description="0, -1, the limit, limit + 1, .max.",
            expected_outcome="Exact behaviour on each side of the limit.",
        ))

    has_input = any(p.default_value is None for p in insp.params) or (
        insp.parent_class and not insp.is_static and insp.kind != "init"
    )
    if not has_input:  # e.g. a top-level `func now() -> Date`: nothing to vary
        for bp in insp.blueprints:
            bp.test_name = _camel_case(bp.test_name)
        return
    insp.blueprints.append(TestCaseBlueprint(
        test_name=f"{prefix}_parameterized_equivalence_matrix",
        rationale_comment="Matrix: one row per equivalence partition, so a new case is one line.",
        tier="Tier 4: Parameterized Matrix",
        input_description="Table of (input, expected) rows.",
        expected_outcome="@Test(arguments:) rows all pass.",
        is_parametrized=True,
        parametrize_params=[
            {"id": "canonical_valid", "desc": "Standard valid input", "expected": "valid"},
            {"id": "lower_boundary", "desc": "Smallest accepted value", "expected": "boundary"},
            {"id": "empty", "desc": "Empty value or collection", "expected": "empty_result"},
            {"id": "out_of_range", "desc": "Just outside the accepted range", "expected": "rejected"},
        ],
    ))
    for bp in insp.blueprints:
        bp.test_name = _camel_case(bp.test_name)


def inspect_swift_file(content: str, file_path: str, target_function: Optional[str] = None) -> List[FunctionInspection]:
    analyzer = swift_coverage.SwiftFileAnalyzer(content).analyze()
    metrics = {id(m.function): m for m in swift_coverage.production_metrics(analyzer)}
    inspections = []
    for fn in analyzer.functions:
        m = metrics.get(id(fn))
        if m is None:
            continue
        owner = fn.parent.split(".")[-1] if fn.parent else None
        if target_function and target_function not in (fn.name, f"{owner}.{fn.name}", f"{fn.parent}.{fn.name}"):
            continue
        if m.is_private:
            # `@testable import` reaches internal symbols, not private ones: test these through their callers.
            if target_function:
                print(f"note: {fn.parent + '.' if fn.parent else ''}{fn.name} is private; @testable import can't reach "
                      f"it, so test it through the functions that call it", file=sys.stderr)
            continue
        sig = swift_coverage.parse_signature(analyzer, fn)
        body_tokens = analyzer.tokens[fn.body_start + 1 : fn.body_end]
        calls = {
            t.text for t, nxt in zip(body_tokens, body_tokens[1:]) if nxt.text == "(" and t.text[:1].isalpha()
        } - set(swift_coverage.BRANCH_KEYWORDS) - {"switch", "return", "try", "await"}
        insp = FunctionInspection(
            file_path=file_path,
            function_name=fn.name,
            parent_class=fn.parent,
            start_line=fn.start_line,
            end_line=fn.end_line,
            params=[ParamInfo(name=p.name, annotation=p.type, default_value=p.default, label=p.label) for p in sig.params],
            returns_annotation=sig.return_type,
            docstring=None,
            has_null_guards=m.guard_null_count > 0,
            has_boundary_guards=m.guard_boundary_count > 0,
            raised_exceptions=m.raised_exceptions,
            external_calls=sorted(calls),
            language="swift",
            kind=fn.kind,
            throws=sig.throws,
            is_async=sig.is_async,
            is_static=sig.is_static,
            is_mutating=sig.is_mutating,
        )
        synthesize_blueprints(insp)
        inspections.append(insp)
    return inspections


def _swift_call(insp: FunctionInspection, first_arg: Optional[str] = None) -> str:
    """The expression under test, with placeholders for required arguments (defaulted ones are left out)."""
    args = []
    for i, p in enumerate(q for q in insp.params if q.default_value is None):
        value = first_arg if (i == 0 and first_arg) else f"<#{p.annotation or 'Any'}#>"
        args.append(f"{p.label}: {value}" if p.label else value)
    arg_text = ", ".join(args)
    owner = insp.parent_class
    receiver = owner if (insp.is_static or not owner) else "sut"
    if insp.kind == "init":
        call = f"{owner}({arg_text})"
    elif insp.kind == "subscript":
        call = f"{receiver}[{arg_text}]"
    elif insp.kind == "property":
        call = f"{receiver}.{insp.function_name}" if owner else insp.function_name
    else:
        call = f"{receiver}.{insp.function_name}({arg_text})" if owner else f"{insp.function_name}({arg_text})"
    prefix = ("try " if insp.throws else "") + ("await " if insp.is_async else "")
    return prefix + call


def _swift_sut_line(insp: FunctionInspection, state: Optional[str] = None) -> Optional[str]:
    """`let sut: Cart = <#Cart instance#>` (`var` for mutating methods), or `<#Cart with empty state#>` when the test
    arranges a state. Static and top-level units with a state get a bare `<#arrange ...#>` statement instead."""
    if not insp.parent_class or insp.is_static or insp.kind == "init":
        return f"<#arrange the shared state the call reads: {state.removeprefix('with ')}#>" if state else None
    keyword = "var" if insp.is_mutating else "let"
    return f"{keyword} sut: {insp.parent_class} = <#{insp.parent_class} {state or 'instance'}#>"


def _swift_returns_value(insp: FunctionInspection) -> bool:
    return bool(insp.returns_annotation) or insp.kind in ("init", "property")


def _swift_effects(insp: FunctionInspection) -> str:
    return (" async" if insp.is_async else "") + (" throws" if insp.throws else "")


def _swift_suite_name(insp: FunctionInspection) -> str:
    name = insp.function_name if insp.kind != "init" else "Init"
    owner = (insp.parent_class or "").replace(".", "")
    return f"{owner}{name[:1].upper()}{name[1:]}Tests"


def _swift_test_body(insp: FunctionInspection, bp: TestCaseBlueprint, xctest: bool) -> List[str]:
    lines = [f"// Why: {bp.rationale_comment}"]
    sut_line = _swift_sut_line(insp, bp.state)
    if sut_line:
        lines.append(sut_line)
    call = _swift_call(insp)
    if bp.tier.startswith("Tier 2") and "throws" in bp.test_name.lower():
        exc = next((e for e in sorted(set(insp.raised_exceptions)) if e[:1].isupper()), "Error")
        bare = call.replace("try ", "").replace("await ", "")
        if xctest:
            lines.append(f"XCTAssertThrowsError(try {bare}) {{ error in")
            lines.append(f"    XCTAssertTrue(error is {exc})")
            lines.append("}")
        else:
            lines.append(f"#expect(throws: {exc}.self) {{ try {bare} }}")
        return lines
    if _swift_returns_value(insp):
        lines.append(f"let result = {call}")
        lines.append("XCTAssertEqual(result, <#expected#>)" if xctest else "#expect(result == <#expected#>)")
    else:
        lines.append(call)
        lines.append("XCTAssertTrue(<#observable state#>)" if xctest else "#expect(<#observable state#>)")
    return lines


def generate_swift_code(inspection: FunctionInspection, module: str, xctest: bool = False) -> str:
    """Ready-to-fill Swift Testing (default) or XCTest suite for one function."""
    insp = inspection
    effects = _swift_effects(insp)
    first_param = next((p for p in insp.params if p.default_value is None), None)
    input_type = first_param.annotation if first_param else "<#Input#>"
    expected_type = insp.parent_class if insp.kind == "init" else (insp.returns_annotation or "<#Expected#>")
    lines = [f"// Unit tests for {insp.display_name}", "// Generated by code-analysis-test-coverage.",
             "import XCTest" if xctest else "import Testing", f"@testable import {module}", ""]
    lines.append(f"final class {_swift_suite_name(insp)}: XCTestCase {{" if xctest else f"struct {_swift_suite_name(insp)} {{")

    for bp in insp.blueprints:
        name = bp.test_name if xctest else bp.test_name[len("test"):][:1].lower() + bp.test_name[len("test") + 1:]
        if bp.is_parametrized:
            call = _swift_call(insp, first_arg="input")
            sut_line = _swift_sut_line(insp)
            input_name, described = "input", "String(describing: input)"
            if first_param is None and sut_line:
                # No arguments: the state is what varies. Each row builds its own instance through a closure, which
                # keeps rows independent and satisfies Swift Testing's Sendable requirement for class types.
                opener = "{ " if xctest else "{ @Sendable in "
                rows = [(opener + f"<#{insp.parent_class} {c['id'].replace('_', ' ')}#>" + " }", f"<#{c['id']} expected#>",
                         c["desc"]) for c in bp.parametrize_params]
                input_name, described = "makeSUT", "String(describing: expected)"
                input_type = f"() -> {insp.parent_class}" if xctest else f"@Sendable () -> {insp.parent_class}"
                sut_line = f"{'var' if insp.is_mutating else 'let'} sut = makeSUT()"
            else:
                rows = [(f"<#{c['id']} input#>", f"<#{c['id']} expected#>", c["desc"]) for c in bp.parametrize_params]
            message = f"\"expected: \\({described})\"" if input_name == "makeSUT" else f"\"input: \\({described})\""
            returns = _swift_returns_value(insp)
            if returns:
                check = f"XCTAssertEqual({call}, expected, {message})" if xctest else f"#expect({call} == expected)"
                act = []
            else:  # void: call, then compare the state the call changed
                act = [call]
                check = (f"XCTAssertEqual(<#observable state#>, expected, {message})" if xctest
                         else "#expect(<#observable state#> == expected)")
            if xctest:
                lines.append(f"    func {name}(){effects} {{")
                lines.append(f"        // Why: {bp.rationale_comment}")
                lines.append(f"        let cases: [({input_name}: {input_type}, expected: {expected_type})] = [")
                for inp, exp, desc in rows:
                    lines.append(f"            // Why: {desc}")
                    lines.append(f"            ({inp}, {exp}),")
                lines.append("        ]")
                lines.append(f"        for ({input_name}, expected) in cases {{")
                lines.extend(f"            {line}" for line in ([sut_line] if sut_line else []) + act + [check])
                lines.append("        }")
            else:
                lines.append("    @Test(arguments: [")
                for inp, exp, desc in rows:
                    lines.append(f"        // Why: {desc}")
                    lines.append(f"        ({inp}, {exp}),")
                lines.append("    ])")
                lines.append(f"    func {name}({input_name}: {input_type}, expected: {expected_type}){effects} {{")
                lines.append(f"        // Why: {bp.rationale_comment}")
                lines.extend(f"        {line}" for line in ([sut_line] if sut_line else []) + act + [check])
            lines.append("    }")
            lines.append("")
            continue
        throws_in_test = insp.throws and not ("throws" in bp.test_name.lower() and bp.tier.startswith("Tier 2"))
        test_effects = (" async" if insp.is_async else "") + (" throws" if throws_in_test else "")
        lines.append(f"    func {name}(){test_effects} {{" if xctest else f"    @Test func {name}(){test_effects} {{")
        lines.extend(f"        {line}" for line in _swift_test_body(insp, bp, xctest))
        lines.append("    }")
        lines.append("")
    if lines[-1] == "":
        lines.pop()
    lines.append("}")
    return "\n".join(lines) + "\n"


def _guess_swift_module(path: Path) -> str:
    """Module for `@testable import`, from the project layout:
    - SwiftPM `Sources/Kit/...` -> `Kit`;
    - Xcode: the source folder next to `<Name>.xcodeproj` (`App/PasswordManager.xcodeproj` +
      `App/PasswordManager/Database.swift` -> `PasswordManager`), else the folder that sits beside any `.xcodeproj`;
    - otherwise the first folder of the path, or an Xcode placeholder."""
    parts = path.parts[:-1]
    if "Sources" in parts and parts.index("Sources") + 1 < len(parts):
        return parts[parts.index("Sources") + 1]
    ancestors = list(path.resolve().parents)
    for directory in ancestors:
        if (directory.parent / f"{directory.name}.xcodeproj").exists():
            return directory.name
    for directory in ancestors:
        if directory.parent != directory and any(directory.parent.glob("*.xcodeproj")):
            return directory.name
    named = [p for p in parts if p not in (".", "..")]
    return named[0] if named else "<#Module#>"


def main():
    parser = argparse.ArgumentParser(
        description="Targeted Testing Schema Generator for Python and Swift modules and functions."
    )
    parser.add_argument(
        "--file",
        required=True,
        help="Path to the Python or Swift file to analyze",
    )
    parser.add_argument(
        "--function",
        default=None,
        help="Optional function or method to inspect (`name` or `Type.name`)",
    )
    parser.add_argument(
        "--format",
        choices=["text", "markdown", "code"],
        default="code",
        help="Output format (default: code)",
    )
    parser.add_argument(
        "--swift-style",
        choices=["testing", "xctest"],
        default="testing",
        help="Swift code output: Swift Testing (@Test, #expect) or XCTest (default: testing)",
    )
    parser.add_argument(
        "--module",
        default=None,
        help="Swift module for `@testable import` (default: guessed from the path)",
    )

    args = parser.parse_args()
    target_path = Path(args.file)

    if not target_path.exists():
        print(f"Error: file not found: {args.file}", file=sys.stderr)
        sys.exit(1)

    is_swift = target_path.suffix == ".swift"
    try:
        with open(target_path, "r", encoding="utf-8") as f:
            content = f.read()
        if is_swift:
            inspections = inspect_swift_file(content, str(target_path), args.function)
        else:
            tree = ast.parse(content, filename=str(target_path))
            visitor = TargetFunctionVisitor(target_function=args.function)
            visitor.visit(tree)
            inspections = visitor.inspections
    except Exception as e:
        print(f"Error parsing file: {e}", file=sys.stderr)
        sys.exit(1)

    for insp in inspections:
        insp.file_path = str(target_path)

    if not inspections:
        print(f"No matching functions found in {args.file}", file=sys.stderr)
        sys.exit(1)

    module_name = target_path.stem
    if args.format == "markdown":
        print(generate_markdown(inspections, str(target_path)))
    elif args.format == "code":
        # Print code for first or all matching functions
        for insp in inspections:
            if is_swift:
                module = args.module or _guess_swift_module(target_path)
                print(generate_swift_code(insp, module, xctest=args.swift_style == "xctest"))
            else:
                print(generate_python_code(insp, module_name))
    else:
        for insp in inspections:
            print(f"=== {insp.display_name} ===")
            for bp in insp.blueprints:
                print(f"[{bp.tier}] {bp.test_name}")
                print(f"    Why: {bp.rationale_comment}")
                print(f"    Inputs: {bp.input_description} -> {bp.expected_outcome}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    main()
