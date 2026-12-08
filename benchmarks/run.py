"""Measure the public Gridfinity Blender operators and write comparable JSON results."""

import argparse
import importlib.util
import json
import platform
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import contextmanager, nullcontext
from fnmatch import fnmatchcase
from functools import wraps
from pathlib import Path
from statistics import median
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cases import cases


def count_at_least(minimum):
    def parse(value):
        number = int(value)
        if number < minimum:
            raise argparse.ArgumentTypeError(f"expected an integer of at least {minimum}")
        return number

    return parse


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("smoke", "full"), default="smoke")
    parser.add_argument(
        "--match",
        action="append",
        default=[],
        metavar="GLOB",
        help="include matching case names; repeat for multiple patterns",
    )
    parser.add_argument("--repeat", type=count_at_least(1), default=3, help="timed trials per case")
    parser.add_argument("--warmup", type=count_at_least(0), default=1, help="discarded trials per case")
    parser.add_argument("--list", action="store_true", help="list case names without running Blender operators")
    parser.add_argument("--json", type=Path, help="write raw samples and summaries to this file")
    parser.add_argument("--strict", action="store_true", help="return a nonzero status if any case fails")
    options = parser.parse_args(argv)
    selected = [
        case
        for case in cases(options.suite)
        if not options.match or any(fnmatchcase(case.name, pattern) for pattern in options.match)
    ]
    if not selected:
        parser.error("no benchmark cases match")
    return options, selected


def load_addon():
    spec = importlib.util.spec_from_file_location(
        "_gridfinity_benchmark",
        ROOT / "__init__.py",
        submodule_search_locations=[str(ROOT)],
    )
    addon = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = addon
    spec.loader.exec_module(addon)
    addon.register()
    return addon


@contextmanager
def temporary_scene(bpy):
    window = bpy.context.window
    previous = window.scene
    scene = bpy.data.scenes.new("Gridfinity Benchmark")
    databases = (bpy.data.meshes, bpy.data.curves)
    existing = [set(database) for database in databases]
    window.scene = scene
    try:
        yield scene
    finally:
        window.scene = previous
        for obj in list(scene.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.scenes.remove(scene)
        for database, before in zip(databases, existing, strict=True):
            for datablock in set(database) - before:
                if datablock.users == 0:
                    database.remove(datablock)


class PhaseTimer:
    """Inclusive timers for selected geometry stages."""

    def __init__(self, addon):
        geometry, operators, bed, joints = (addon.geometry, addon.operators, addon.print_bed, addon.dovetails)
        # Modules that imported these functions by name keep their own reference, so patch each of them.
        users = (bed, addon.dovetail_cut, addon.dovetail_patch)
        boolean = self.wrap(bed.boolean_mesh, "boolean")
        validation = self.wrap(bed.validate_printable, "mesh_validation")
        for module in users:
            for attribute, wrapper in (("boolean_mesh", boolean), ("validate_printable", validation)):
                if hasattr(module, attribute):
                    setattr(module, attribute, wrapper)
        joints.validate_printable = validation
        for module, attribute, name in (
            (geometry, "create_bin_mesh", "hollow_geometry"),
            (geometry, "create_solid_bin_mesh", "solid_geometry"),
            (geometry, "_apply_finger_scoop", "finger_scoop"),
            (operators, "apply_tab_label", "label_boolean"),
            (bed, "tile_for_print_bed", "baseplate_tiling"),
            (bed, "split_mesh", "mesh_splitting"),
            (joints, "add_joints", "dovetail_generation"),
            (joints, "cut_joint", "dovetail_attempt"),
        ):
            setattr(module, attribute, self.wrap(getattr(module, attribute), name))
        self.reset()

    def reset(self):
        self.elapsed = Counter()
        self.calls = Counter()

    def wrap(self, fn, name):
        @wraps(fn)
        def timed(*args, **kwargs):
            key = f"boolean_{args[3].lower()}" if name == "boolean" else name
            start = perf_counter_ns()
            try:
                return fn(*args, **kwargs)
            finally:
                self.elapsed[key] += perf_counter_ns() - start
                self.calls[key] += 1

        return timed

    def snapshot(self):
        return {key: {"ms": value / 1e6, "calls": self.calls[key]} for key, value in self.elapsed.items()}


def invoke(bpy, operator):
    result = getattr(bpy.ops.gridfinity, operator)()
    if result != {"FINISHED"}:
        raise RuntimeError(f"{operator} returned {', '.join(sorted(result))}")


def run_trial(bpy, case, timer):
    export_dir = tempfile.TemporaryDirectory(prefix="gridfinity-bench-") if case.setup else nullcontext()
    with temporary_scene(bpy) as scene, export_dir as path:
        props = scene.gridfinity
        for name, value in case.settings.items():
            setattr(props, name, value)
        if case.setup:
            props.export_path = path
            try:
                invoke(bpy, case.setup)
                if case.hide_one:
                    next(obj for obj in scene.objects if obj.type == "MESH").hide_set(True)
            except (RuntimeError, ValueError, StopIteration) as error:
                return {"error": str(error).strip(), "stage": "setup"}
        timer.reset()
        start = perf_counter_ns()
        try:
            invoke(bpy, case.operator)
        except (RuntimeError, ValueError) as error:
            return {
                "error": str(error).strip(),
                "stage": "operator",
                "ms": (perf_counter_ns() - start) / 1e6,
                "phases": timer.snapshot(),
            }
        elapsed = (perf_counter_ns() - start) / 1e6
        meshes = [obj.data for obj in scene.objects if obj.type == "MESH"]
        stls = list(Path(path).glob("*.stl")) if path else []
        if not meshes or (case.setup and not stls):
            return {
                "error": "Operator finished without producing the expected output.",
                "stage": "output",
                "ms": elapsed,
                "phases": timer.snapshot(),
            }
        return {
            "ms": elapsed,
            "phases": timer.snapshot(),
            "mesh_objects": len(meshes),
            "vertices": sum(len(mesh.vertices) for mesh in meshes),
            "faces": sum(len(mesh.polygons) for mesh in meshes),
            "stl_files": len(stls),
            "stl_bytes": sum(file.stat().st_size for file in stls),
        }


def benchmark(bpy, case, timer, options):
    result = {
        "name": case.name,
        "operator": case.operator,
        "settings": case.settings,
        "setup": case.setup,
        "hide_one": case.hide_one,
        "status": "ok",
        "samples": [],
    }
    for trial in range(options.warmup + options.repeat):
        warmup = trial < options.warmup
        sample = run_trial(bpy, case, timer)
        if "error" in sample:
            result.update(status="error", failure={"warmup": warmup, **sample})
            print(f"ERROR {case.name} {sample['error']}", flush=True)
            return result
        if not warmup:
            result["samples"].append(sample)
    values = [sample["ms"] for sample in result["samples"]]
    result.update(median_ms=median(values), min_ms=min(values))
    print(f"OK {case.name} {result['median_ms']:.2f} ms (median of {len(values)})", flush=True)
    return result


def git_value(*args):
    try:
        return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main(argv):
    options, selected = arguments(argv)
    if options.list:
        for case in selected:
            print(case.name)
        print(f"{len(selected)} cases")
        return 0

    import bpy

    if not bpy.app.background:
        raise SystemExit("Run the benchmarks in background Blender with -b.")
    addon = load_addon()
    try:
        timer = PhaseTimer(addon)
        report = {
            "schema": 1,
            "suite": options.suite,
            "match": options.match,
            "repeat": options.repeat,
            "warmup": options.warmup,
            "environment": {
                "blender": bpy.app.version_string,
                "build": bpy.app.build_hash.decode(),
                "threads": bpy.context.scene.render.threads,
                "platform": platform.platform(),
                "git_commit": git_value("rev-parse", "HEAD"),
                "git_dirty": git_value("status", "--porcelain") not in ("", None),
            },
            "cases": [benchmark(bpy, case, timer, options) for case in selected],
        }
    finally:
        addon.unregister()
    errors = sum(result["status"] == "error" for result in report["cases"])
    report["summary"] = {"ok": len(selected) - errors, "error": errors}
    if options.json:
        options.json.parent.mkdir(parents=True, exist_ok=True)
        options.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{len(selected) - errors} passed, {errors} failed")
    return int(bool(errors and options.strict))


if __name__ == "__main__":
    if "--" in sys.argv:
        argv = sys.argv[sys.argv.index("--") + 1 :]
    else:
        argv = [] if "--python" in sys.argv else sys.argv[1:]
    sys.exit(main(argv))
