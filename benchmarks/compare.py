#!/usr/bin/env python3
"""Compare two benchmark JSON files written by benchmarks/run.py --json."""

import argparse
import json
import sys
from pathlib import Path
from statistics import median

COUNT_KEYS = ("mesh_objects", "vertices", "faces", "stl_files")
LIST_LIMIT = 10
ENVIRONMENT_KEYS = ("blender", "build", "threads", "platform")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="benchmark JSON of the reference revision")
    parser.add_argument("new", type=Path, help="benchmark JSON of the revision under test")
    parser.add_argument("--threshold", type=float, default=10.0, help="percent change that counts (default 10)")
    parser.add_argument("--min-ms", type=float, default=1.0, help="ignore cases where both medians are below")
    parser.add_argument("--phases", action="store_true", help="compare per-phase ms for flagged cases")
    parser.add_argument("--fail-on-regression", action="store_true", help="exit 1 if any case regressed")
    return parser.parse_args()


def load_report(path: Path) -> dict:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        sys.exit(f"{path}: cannot read benchmark JSON: {error}")
    if not isinstance(report, dict) or not isinstance(report.get("cases"), list):
        sys.exit(f"{path}: not a benchmark report (expected an object with a cases list)")
    if report.get("schema") != 1:
        sys.exit(f"{path}: unsupported schema {report.get('schema')!r}")
    return report


def delta_percent(base: float, new: float) -> float:
    if base == 0:
        return 0.0 if new == 0 else float("inf")
    return round((new - base) / base * 100.0, 6)


def describe_environment(report: dict) -> str:
    environment = report.get("environment", {})
    commit = str(environment.get("git_commit", "?"))[:10]
    dirty = "+dirty" if environment.get("git_dirty") else ""
    return (
        f"{commit}{dirty} blender {environment.get('blender')} ({environment.get('build')}) "
        f"threads {environment.get('threads')} suite {report.get('suite')} "
        f"warmup {report.get('warmup')} repeat {report.get('repeat')}"
    )


def find_mismatches(base: dict, new: dict) -> list[str]:
    warnings = []
    for key in ENVIRONMENT_KEYS:
        base_value = base.get("environment", {}).get(key)
        new_value = new.get("environment", {}).get(key)
        if base_value != new_value:
            warnings.append(f"environment {key} differs: {base_value} vs {new_value}")
    for key in ("suite", "match", "warmup", "repeat"):
        if base.get(key) != new.get(key):
            warnings.append(f"{key} differs: {base.get(key)} vs {new.get(key)}")
    return warnings


def sample_counts(case: dict) -> dict:
    samples = case.get("samples") or []
    return {key: samples[0].get(key) for key in COUNT_KEYS} if samples else {}


def find_count_changes(base_case: dict, new_case: dict) -> list[str]:
    base_counts, new_counts = sample_counts(base_case), sample_counts(new_case)
    return [
        f"{key} {base_counts.get(key)}->{new_counts.get(key)}"
        for key in COUNT_KEYS
        if base_counts.get(key) != new_counts.get(key)
    ]


def phase_medians(case: dict) -> dict[str, float]:
    values: dict[str, list[float]] = {}
    for sample in case.get("samples") or []:
        for name, phase in (sample.get("phases") or {}).items():
            values.setdefault(name, []).append(phase["ms"])
    return {name: median(items) for name, items in values.items()}


def classify(base_ms: float, new_ms: float, options: argparse.Namespace) -> str:
    if max(base_ms, new_ms) < options.min_ms:
        return "noise"
    change = delta_percent(base_ms, new_ms)
    if change > options.threshold:
        return "REGRESSION"
    return "improved" if change < -options.threshold else "same"


def compare_case(name: str, base_case: dict, new_case: dict, options: argparse.Namespace) -> dict:
    row = {
        "name": name,
        "base": base_case.get("median_ms"),
        "new": new_case.get("median_ms"),
        "delta": None,
        "verdict": "same",
        "notes": [],
        "base_case": base_case,
        "new_case": new_case,
    }
    if base_case["status"] != new_case["status"]:
        row["verdict"] = "STATUS"
        row["notes"].append(f"status {base_case['status']}->{new_case['status']}")
    elif base_case["status"] != "ok":
        row["verdict"] = "FAILING"
    elif base_case["status"] == "ok":
        row["delta"] = delta_percent(row["base"], row["new"])
        row["verdict"] = classify(row["base"], row["new"], options)
        row["notes"] += [f"counts: {change}" for change in find_count_changes(base_case, new_case)]
    return row


def format_ms(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def format_delta(value: float | None) -> str:
    return "-" if value is None else f"{value:+.1f}%"


def print_table(rows: list[dict]) -> None:
    width = max([len(row["name"]) for row in rows] + [4])
    print(f"{'case':<{width}}  {'base ms':>10}  {'new ms':>10}  {'delta':>8}  verdict")
    for row in rows:
        notes = "  " + "; ".join(row["notes"]) if row["notes"] else ""
        print(
            f"{row['name']:<{width}}  {format_ms(row['base']):>10}  {format_ms(row['new']):>10}  "
            f"{format_delta(row['delta']):>8}  {row['verdict']}{notes}"
        )


def print_phases(row: dict, options: argparse.Namespace) -> None:
    base_phases, new_phases = phase_medians(row["base_case"]), phase_medians(row["new_case"])
    print(f"  phases of {row['name']}")
    for phase in sorted(set(base_phases) | set(new_phases)):
        base_ms, new_ms = base_phases.get(phase), new_phases.get(phase)
        change = delta_percent(base_ms, new_ms) if base_ms is not None and new_ms is not None else None
        marker = ""
        if change is not None and max(base_ms, new_ms) >= options.min_ms and abs(change) > options.threshold:
            marker = "  <-" if change > 0 else "  ->"
        print(f"    {phase:<32} {format_ms(base_ms):>10} {format_ms(new_ms):>10} {format_delta(change):>8}{marker}")


def sort_key(row: dict) -> tuple:
    order = {"STATUS": 0, "FAILING": 1, "REGRESSION": 2, "improved": 3, "same": 4, "noise": 5}
    return order[row["verdict"]], -abs(row["delta"] or 0.0), row["name"]


def print_unmatched(base_cases: dict, new_cases: dict) -> None:
    for label, names in (
        ("only in base", sorted(base_cases.keys() - new_cases.keys())),
        ("only in new", sorted(new_cases.keys() - base_cases.keys())),
    ):
        if names:
            shown = ", ".join(names[:LIST_LIMIT]) + (", ..." if len(names) > LIST_LIMIT else "")
            print(f"\n{label} ({len(names)}): {shown}")


def print_all_phases(rows: list[dict], options: argparse.Namespace) -> None:
    print()
    for row in rows:
        if row["verdict"] in ("REGRESSION", "improved"):
            print_phases(row, options)


def is_new_failure(row: dict) -> bool:
    return row["verdict"] == "STATUS" and row["new_case"]["status"] != "ok"


def main() -> int:
    options = parse_arguments()
    base, new = load_report(options.base), load_report(options.new)
    print(f"base: {describe_environment(base)}\nnew:  {describe_environment(new)}")
    for warning in find_mismatches(base, new):
        print(f"WARNING: {warning}; compare like with like")
    base_cases = {case["name"]: case for case in base["cases"]}
    new_cases = {case["name"]: case for case in new["cases"]}
    rows = [
        compare_case(name, base_cases[name], new_cases[name], options) for name in base_cases.keys() & new_cases.keys()
    ]
    rows.sort(key=sort_key)
    if rows:
        print()
        print_table(rows)
    print_unmatched(base_cases, new_cases)
    if options.phases:
        print_all_phases(rows, options)
    new_errors = sum(1 for name in new_cases.keys() - base_cases.keys() if new_cases[name]["status"] != "ok")
    only_base, only_new = base_cases.keys() - new_cases.keys(), new_cases.keys() - base_cases.keys()
    return summarize(rows, only_base, only_new, new_errors, options)


def summarize(rows: list[dict], only_base: set, only_new: set, new_errors: int, options: argparse.Namespace) -> int:
    counts = {
        verdict: sum(row["verdict"] == verdict for row in rows)
        for verdict in ("REGRESSION", "improved", "same", "noise", "STATUS", "FAILING")
    }
    count_changes = sum(any(note.startswith("counts") for note in row["notes"]) for row in rows)
    failures = sum(is_new_failure(row) for row in rows) + new_errors
    print(
        f"\n{len(rows)} compared: {counts['REGRESSION']} regressed, {counts['improved']} improved, "
        f"{counts['same']} unchanged, {counts['noise']} below {options.min_ms} ms, "
        f"{counts['STATUS']} status changes ({failures} new failures), {counts['FAILING']} failing in both, "
        f"{count_changes} count changes, {len(only_base)} only in base, {len(only_new)} only in new "
        f"(threshold {options.threshold:g}%)"
    )
    if not rows:
        print("ERROR: no cases in common, nothing was compared", file=sys.stderr)
        return 1
    return 1 if options.fail_on_regression and (counts["REGRESSION"] or failures) else 0


if __name__ == "__main__":
    sys.exit(main())
