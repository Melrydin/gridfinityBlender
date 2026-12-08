"""Run every tests/test_*.py in its own background Blender process."""

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
BLENDER_BASE_ARGUMENTS = ["-b", "--factory-startup"]


def discover_test_files() -> list[Path]:
    return sorted((REPOSITORY_ROOT / "tests").glob("test_*.py"))


def build_command(blender: str, script: Path, extra_arguments: list[str], script_arguments: list[str]) -> list[str]:
    command = [blender, *BLENDER_BASE_ARGUMENTS, *extra_arguments, "--python-exit-code", "1", "--python", str(script)]
    return command + (["--", *script_arguments] if script_arguments else [])


def run_command(name: str, command: list[str]) -> tuple[str, bool, float]:
    print(f"=== {name}", flush=True)
    started = time.monotonic()
    result = subprocess.run(command, cwd=REPOSITORY_ROOT)
    return name, result.returncode == 0, time.monotonic() - started


def print_summary(results: list[tuple[str, bool, float]]) -> None:
    print("\n=== Summary")
    for name, passed, seconds in results:
        print(f"{'PASS' if passed else 'FAIL'}  {name}  ({seconds:.1f}s)")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmarks", action="store_true", help="also run the benchmark smoke suite")
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    blender = os.environ.get("BLENDER", "blender")
    if shutil.which(blender) is None:
        print(f"Blender not found: {blender}. Set BLENDER to the Blender binary.", file=sys.stderr)
        return 1
    results = []
    for test_file in discover_test_files():
        command = build_command(blender, test_file, [], [])
        results.append(run_command(test_file.name, command))
    if arguments.benchmarks:
        command = build_command(blender, REPOSITORY_ROOT / "benchmarks" / "run.py", ["--threads", "2"], ["--strict"])
        results.append(run_command("benchmarks/run.py --strict", command))
    print_summary(results)
    return 0 if results and all(passed for _, passed, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
