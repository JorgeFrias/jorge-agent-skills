#!/usr/bin/env python3
"""
propose_test_schema.py

Targeted Testing Schema Generator.
Analyzes a Python module, class, or function to architect a comprehensive 4-tier testing schema:
- Tier 1: Core Functional & Happy Path Specifications
- Tier 2: Error & Exception Handling Contracts
- Tier 3: Edge Cases & Boundary Values (Null, Empty, Extreme Bounds)
- Tier 4: Parameterized Test Matrix (@pytest.mark.parametrize)

Strict Guidelines Enforced:
- Descriptive test naming: test_<unit_or_action>_<scenario_or_input>_<expected_outcome>
- Short as possible single-line comments explaining why the test case exists

Usage:
    python propose_test_schema.py --file <path_to_file.py> [options]

Examples:
    python propose_test_schema.py --file api/string_utils.py --format code
    python propose_test_schema.py --file api/services/user_service.py --function get_user --format markdown
"""

import ast
import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class ParamInfo:
    name: str
    annotation: Optional[str] = None
    default_value: Optional[str] = None


@dataclass
class TestCaseBlueprint:
    test_name: str
    rationale_comment: str  # Short "Why" comment
    tier: str  # Tier 1, Tier 2, Tier 3, Tier 4
    input_description: str
    expected_outcome: str
    is_parametrized: bool = False
    parametrize_params: List[Dict[str, Any]] = field(default_factory=list)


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
        self._synthesize_blueprints(inspection)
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

    def _synthesize_blueprints(self, insp: FunctionInspection) -> None:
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
        md.append(f"- **Returns**: `{insp.returns_annotation or 'Any'}`")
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


def main():
    parser = argparse.ArgumentParser(
        description="Targeted Testing Schema Generator for Python modules and functions."
    )
    parser.add_argument(
        "--file",
        required=True,
        help="Path to Python file to analyze",
    )
    parser.add_argument(
        "--function",
        default=None,
        help="Optional specific function or method name to inspect",
    )
    parser.add_argument(
        "--format",
        choices=["text", "markdown", "code"],
        default="code",
        help="Output format (default: code)",
    )

    args = parser.parse_args()
    target_path = Path(args.file)

    if not target_path.exists():
        print(f"Error: file not found: {args.file}", file=sys.stderr)
        sys.exit(1)

    try:
        with open(target_path, "r", encoding="utf-8") as f:
            content = f.read()
            tree = ast.parse(content, filename=str(target_path))
    except Exception as e:
        print(f"Error parsing file: {e}", file=sys.stderr)
        sys.exit(1)

    visitor = TargetFunctionVisitor(target_function=args.function)
    visitor.visit(tree)

    for insp in visitor.inspections:
        insp.file_path = str(target_path)

    if not visitor.inspections:
        print(f"No matching functions found in {args.file}", file=sys.stderr)
        sys.exit(1)

    module_name = target_path.stem
    if args.format == "markdown":
        print(generate_markdown(visitor.inspections, str(target_path)))
    elif args.format == "code":
        # Print code for first or all matching functions
        for insp in visitor.inspections:
            print(generate_python_code(insp, module_name))
    else:
        for insp in visitor.inspections:
            print(f"=== {insp.display_name} ===")
            for bp in insp.blueprints:
                print(f"[{bp.tier}] {bp.test_name}")
                print(f"    Why: {bp.rationale_comment}")
                print(f"    Inputs: {bp.input_description} -> {bp.expected_outcome}")


if __name__ == "__main__":
    main()
