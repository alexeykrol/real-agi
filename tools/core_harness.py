#!/usr/bin/env python3
"""Validate the Real AGI executable core contracts.

The harness intentionally stays small and dependency-free. It checks that
sample consequence traces obey the architecture's non-negotiable invariants
before a lesson can be promoted into the core.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable


TRACE_REQUIRED_KEYS = {
    "schema_version",
    "trace_id",
    "vertical_slug",
    "source",
    "situation",
    "decision",
    "outcome",
    "attribution",
    "lesson_candidate",
    "promotion_decision",
}
VALID_OUTCOME_SOURCES = {"real_user", "synthetic", "operator_review"}
VALID_PROMOTION_STATUSES = {"approved", "rejected", "needs_more_evidence", "blocked"}
CORE_ORGANS = ["reality_model", "scenario_space", "positioning_layer"]


@dataclass
class TraceResult:
    trace_id: str
    vertical_slug: str
    source: str
    promotion_status: str
    passed: bool
    errors: list[str]
    warnings: list[str]


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def validate_portfolio(root: Path, portfolio: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    slugs = [item.get("slug") for item in portfolio.get("verticals", []) if isinstance(item, dict)]
    if len(slugs) != len(set(slugs)):
        errors.append("portfolio contains duplicate vertical slugs")
    for slug in slugs:
        if not isinstance(slug, str) or not slug:
            errors.append(f"invalid vertical slug: {slug!r}")
    for invariant in portfolio.get("core_invariants", []):
        if not isinstance(invariant, dict) or not invariant.get("id") or not invariant.get("claim"):
            errors.append(f"invalid invariant entry: {invariant!r}")
    for item in portfolio.get("verticals", []):
        for source_doc in item.get("source_docs", []):
            repo_root = root.parent
            if not (repo_root / source_doc).exists():
                errors.append(f"source doc missing for {item.get('slug')}: {source_doc}")
    threshold = portfolio.get("minimum_attribution_confidence")
    if not isinstance(threshold, (int, float)) or not 0 <= threshold <= 1:
        errors.append("minimum_attribution_confidence must be a number between 0 and 1")
    return errors


def validate_trace(
    trace: dict[str, Any],
    known_verticals: set[str],
    min_confidence: float,
) -> TraceResult:
    errors: list[str] = []
    warnings: list[str] = []
    missing = sorted(TRACE_REQUIRED_KEYS - set(trace))
    if missing:
        errors.append(f"missing required keys: {', '.join(missing)}")

    trace_id = str(trace.get("trace_id", "(missing)"))
    vertical_slug = str(trace.get("vertical_slug", "(missing)"))
    if vertical_slug not in known_verticals:
        errors.append(f"unknown vertical_slug: {vertical_slug}")

    source = trace.get("source", {})
    source_kind = source.get("kind") if isinstance(source, dict) else None
    if source_kind not in VALID_OUTCOME_SOURCES:
        errors.append(f"source.kind must be one of {sorted(VALID_OUTCOME_SOURCES)}")

    outcome = trace.get("outcome", {})
    outcome_source = outcome.get("source") if isinstance(outcome, dict) else None
    if outcome_source not in VALID_OUTCOME_SOURCES:
        errors.append(f"outcome.source must be one of {sorted(VALID_OUTCOME_SOURCES)}")
    if source_kind and outcome_source and source_kind != outcome_source:
        warnings.append("source.kind and outcome.source differ; verify provenance before promotion")

    decision = trace.get("decision", {})
    organs = decision.get("core_organs") if isinstance(decision, dict) else None
    if organs != CORE_ORGANS:
        errors.append("decision.core_organs must preserve reality_model -> scenario_space -> positioning_layer")

    attribution = trace.get("attribution", {})
    confidence = attribution.get("confidence") if isinstance(attribution, dict) else None
    if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        errors.append("attribution.confidence must be a number between 0 and 1")

    lesson_candidate = trace.get("lesson_candidate", {})
    do_not_learn = bool(lesson_candidate.get("do_not_learn")) if isinstance(lesson_candidate, dict) else False

    promotion = trace.get("promotion_decision", {})
    status = promotion.get("status") if isinstance(promotion, dict) else None
    if status not in VALID_PROMOTION_STATUSES:
        errors.append(f"promotion_decision.status must be one of {sorted(VALID_PROMOTION_STATUSES)}")

    if status == "approved":
        if outcome_source == "synthetic":
            errors.append("synthetic outcomes cannot be promoted as real experience")
        if do_not_learn:
            errors.append("lesson_candidate.do_not_learn forbids approved promotion")
        if isinstance(confidence, (int, float)) and confidence < min_confidence:
            errors.append(
                f"approved lesson needs attribution.confidence >= {min_confidence}; got {confidence}"
            )
    elif outcome_source == "synthetic":
        warnings.append("synthetic trace accepted only as diagnostic/test signal")

    return TraceResult(
        trace_id=trace_id,
        vertical_slug=vertical_slug,
        source=str(outcome_source or source_kind or "(missing)"),
        promotion_status=str(status or "(missing)"),
        passed=not errors,
        errors=errors,
        warnings=warnings,
    )


def build_report(root: Path) -> dict[str, Any]:
    portfolio_path = root / "portfolio.json"
    fixtures_dir = root / "fixtures"
    portfolio = load_json(portfolio_path)
    portfolio_errors = validate_portfolio(root, portfolio)
    known_verticals = {
        item["slug"]
        for item in portfolio.get("verticals", [])
        if isinstance(item, dict) and isinstance(item.get("slug"), str)
    }
    min_confidence = float(portfolio.get("minimum_attribution_confidence", 0.7))

    trace_results: list[TraceResult] = []
    for path in sorted(fixtures_dir.glob("*.trace.json")):
        trace = load_json(path)
        trace_results.append(validate_trace(trace, known_verticals, min_confidence))

    promotion_counts: dict[str, int] = {}
    source_counts: dict[str, int] = {}
    for result in trace_results:
        promotion_counts[result.promotion_status] = promotion_counts.get(result.promotion_status, 0) + 1
        source_counts[result.source] = source_counts.get(result.source, 0) + 1

    all_errors = list(portfolio_errors)
    for result in trace_results:
        all_errors.extend(f"{result.trace_id}: {error}" for error in result.errors)

    return {
        "schema_version": "real_agi.core_harness_report.v1",
        "root": str(root.resolve()),
        "portfolio": {
            "verticals": len(known_verticals),
            "invariants": len(portfolio.get("core_invariants", [])),
            "minimum_attribution_confidence": min_confidence,
            "errors": portfolio_errors,
        },
        "traces": [asdict(result) for result in trace_results],
        "counts": {
            "traces": len(trace_results),
            "passed": sum(1 for result in trace_results if result.passed),
            "failed": sum(1 for result in trace_results if not result.passed),
            "promotion_status": promotion_counts,
            "source": source_counts,
        },
        "passed": not all_errors,
        "errors": all_errors,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# Real AGI Core Harness Report")
    lines.append("")
    lines.append(f"- Overall: **{'PASS' if report['passed'] else 'FAIL'}**")
    lines.append(f"- Registered verticals: **{report['portfolio']['verticals']}**")
    lines.append(f"- Core invariants: **{report['portfolio']['invariants']}**")
    lines.append(f"- Trace fixtures: **{report['counts']['traces']}**")
    lines.append(f"- Passed traces: **{report['counts']['passed']}**")
    lines.append(f"- Failed traces: **{report['counts']['failed']}**")
    lines.append("")
    lines.append("## Promotion Map")
    lines.append("")
    lines.append("| Status | Count |")
    lines.append("|---|---:|")
    for status, count in sorted(report["counts"]["promotion_status"].items()):
        lines.append(f"| `{status}` | {count} |")
    lines.append("")
    lines.append("## Trace Results")
    lines.append("")
    lines.append("| Trace | Vertical | Source | Promotion | Result | Notes |")
    lines.append("|---|---|---|---|---|---|")
    for trace in report["traces"]:
        notes = "; ".join(trace["errors"] + trace["warnings"]) or "ok"
        result = "PASS" if trace["passed"] else "FAIL"
        lines.append(
            f"| `{trace['trace_id']}` | `{trace['vertical_slug']}` | `{trace['source']}` | "
            f"`{trace['promotion_status']}` | {result} | {notes} |"
        )
    if report["errors"]:
        lines.append("")
        lines.append("## Errors")
        lines.append("")
        for error in report["errors"]:
            lines.append(f"- {error}")
    lines.append("")
    return "\n".join(lines)


def write_outputs(report: dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "real_agi_core_harness_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "real_agi_core_harness_report.md").write_text(
        render_markdown(report),
        encoding="utf-8",
    )


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Real AGI core contract fixtures.")
    parser.add_argument("--root", default="core-contracts", help="Path to the core-contracts directory.")
    parser.add_argument("--out", required=True, help="Output directory for reports.")
    args = parser.parse_args(list(argv) if argv is not None else None)

    report = build_report(Path(args.root).resolve())
    write_outputs(report, Path(args.out).resolve())
    print(
        json.dumps(
            {
                "passed": report["passed"],
                "traces": report["counts"]["traces"],
                "failed": report["counts"]["failed"],
                "outputs": [
                    str(Path(args.out).resolve() / "real_agi_core_harness_report.json"),
                    str(Path(args.out).resolve() / "real_agi_core_harness_report.md"),
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
