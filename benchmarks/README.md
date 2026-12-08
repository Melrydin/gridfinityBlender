# Gridfinity performance benchmarks

Run the 15-case smoke suite from the repository root with Blender 4.5 or newer.

```sh
blender -b --factory-startup --threads 2 --python-exit-code 1 \
  --python benchmarks/run.py -- --strict --json /tmp/gridfinity-smoke.json
```

The full suite has 1,749 cases, including all eight generation operators and batch STL export. Run it once per case for a broad baseline, then increase the sample count for the cases under investigation.

```sh
blender -b --factory-startup --threads 2 --python-exit-code 1 \
  --python benchmarks/run.py -- --suite full --warmup 0 --repeat 1 \
  --json /tmp/gridfinity-full.json
```

List the full matrix without Blender, or filter by a glob. Repeat `--match` to include multiple patterns.

```sh
python3 benchmarks/run.py --suite full --list
blender -b --factory-startup --threads 2 --python-exit-code 1 \
  --python benchmarks/run.py -- --suite full --match 'hollow/split-xy/*' \
  --match 'baseplate/8x8/magnets-joints' --warmup 1 --repeat 5 \
  --json /tmp/gridfinity-focused.json
```

## Coverage

| Group | Parameters covered |
| --- | --- |
| Hollow and combined hollow boxes | Fits, X split, Y split and both-axis split, four compartment layouts, stacking profile, scoop, blank tab, raised text, engraved text and individual compartment text |
| Solid and combined solid boxes | Same bed cases and both stacking-profile settings |
| Combined boxes | All combinations of the baseplate magnet and dovetail switches |
| Standard baseplates | Bed cases, magnets and dovetails |
| Lip arrays and fitted drawer grids | Bed cases and all combinations of magnets, infill, stackable underside and dovetails |
| Lids | Both stacking-profile settings and three sets of lid thickness, wall thickness and fit tolerance |
| Size and tolerance cases | Beds smaller than one cell, official and custom bin heights, three wall thicknesses and three dovetail clearances |
| Large cases | Oversized box with splitting disabled, 8×8 filled, stackable lip array with magnets, and 8×8 and 20×20 baseplates with all magnet and dovetail combinations, split with and without dovetails |
| STL export | Output from all eight generators, split and unsplit boxes, and a hidden part |

The full matrix crosses applicable switches and styles. Continuous settings use representative points. Infill and the stackable underside are exercised where the generator uses them.

## Reading the results

- Each trial starts in a fresh scene. Startup, scene cleanup and generation of meshes used to prepare an export are outside the timed interval. The in-process geometry cache remains available across trials. Use the same Blender build, thread count, case filters and warmup count when comparing two revisions.
- JSON includes the Git revision, Blender build, raw durations, median and minimum per case, mesh and STL counts, and per-stage durations and call counts. Phase timings are inclusive. For example, dovetail generation includes its Boolean calls and mesh validation.
- Failed cases are recorded with their stage, error and elapsed time where available. The runner continues to other cases. Add `--strict` to fail the command if any benchmark fails. The full suite includes the 8×8 magnet baseplate with dovetails on a 90×90 mm bed and the 20×20 magnet baseplate with dovetails on a 220×220 mm bed to check for regressions in these configurations. The 20×20 baseplate with magnets and dovetails takes about 3 s per trial.
- Use the existing tests for geometry assertions. Benchmark output counts help detect changes in the amount of work performed.

## Comparing two runs

`benchmarks/compare.py` compares two JSON files from `--json` without Blender. It matches cases by name and compares the median per case. It reports cases that exist in only one file, status changes such as ok to error, and changes in mesh, vertex, face and STL counts. It warns when the suite, match filters, Blender version or build, platform, thread count, warmup or repeat count differ.

```sh
python3 benchmarks/compare.py before.json after.json --threshold 10 --phases --fail-on-regression
```

- `--threshold` is the percent change above which a case counts as a regression or improvement (more than the threshold, default 10).
- `--min-ms` ignores cases where both medians are below this value (default 1.0).
- `--phases` also lists the per-phase medians of regressed and improved cases.
- `--fail-on-regression` exits with status 1 if any case regressed or newly fails (ok to error, or an error case only in the new file). Cases failing in both files are listed separately. Without common cases the script always exits with status 1.
