# Gridfinity Generator for Blender

Blender addon (Python, Blender 4.5 or newer) that generates Gridfinity baseplates, bins, lids and
drawer grids, splits them to fit a print bed, joins the parts with dovetails and exports STL files.

## Running checks

Every test file and the benchmarks run inside background Blender from the repository root. One command
discovers every `tests/test_*.py`, runs each in its own Blender process (binary from `$BLENDER`, default
`blender`) and prints a pass/fail summary. `--benchmarks` adds the benchmark smoke suite, as CI does.

```sh
python3 tests/run_all.py
python3 tests/run_all.py --benchmarks
```

Lint and format with ruff (configured in `ruff.toml`, CI pins `ruff==0.17.6`):

```sh
ruff check .
ruff format .
```

Run `ruff check .`, `ruff format .` and `tests/run_all.py` before every commit that touches addon code.
For a `perf` change, compare benchmark JSON from before and after on the same Blender build and thread
count, and name the affected cases with their numbers in the report. `benchmarks/README.md` describes the suites.

## Conventions

- `snake_case` for variables, functions, modules and folders; `SCREAMING_SNAKE_CASE` for
  constants; `PascalCase` for classes. Blender-registered classes keep Blender's required
  pattern (`GRIDFINITY_OT_create_bin`, `VIEW3D_PT_gridfinity_panel`) and `bl_*` attributes.
- Descriptive names, no abbreviations: `wall_thickness`, not `wt`. Established Blender idioms
  stay: `bpy`, `bm` for a BMesh, `obj`, `context`.
- Units: geometry works in meters, the UI and properties in millimeters. A value in
  millimeters carries the `_mm` suffix and is converted once at the boundary.
- Functions start with a verb, contain at most 20 executable statements and hold one level of
  abstraction. Declarations, expressions and control statements each count once, including
  nested statements; continuation lines, comments and literal entries do not add to the count.
  Test files and benchmark case tables are exempt so setup and assertions stay together.
  Lines cap at 120 characters, files at 500. Ruff enforces the line length and the 20-statement
  limit (`PLR0915`); existing over-long functions carry `# noqa: PLR0915` until refactored. The
  file length is not checked yet; apply it to all new and changed code. `geometry.py` already
  exceeds 500 lines: when you change it, move the touched area into its own module instead of
  adding to it.
- Type hints on every new or changed function signature, and on module-level data where the
  type is not obvious.
- **Comments only where the code cannot show the *why*** — Blender pitfalls (Boolean solver
  quirks, coplanar faces, mesh ownership), deliberate ordering, surprising detours. No
  docstrings on self-explanatory functions, no restating the signature in prose. A one-line
  module or class docstring is fine when it gives context the name does not. In tests, a
  sentence on *why this test exists* is usually earned.
- Clean up every datablock you create. Meshes, objects and curves made during generation must
  be removed on both the success and the error path; leaked datablocks are a bug.
- Spelling counts in code, comments and Markdown. Prefer rewording an unknown word over
  inventing one: an invented word is usually a hint at a bad name.

## How the work goes

- **Trunk based.** Every commit goes straight to `main` in small focused steps. No feature
  branch, no pull request — not even "to be safe". The test suite run before each commit is the
  safety net. Should more contributors join, the branch and pull request workflow returns.
- **Commit only when asked.** Conventional commits (`feat`, `fix`, `refactor`, `perf`, `style`,
  `test`, `docs`, `build`, `ops`, `chore`, `release`, optional scope, imperative, lowercase, no
  trailing dot). Every commit ends with the Claude co-author trailer.
- **Never push.** Clemens pushes himself, always. Do not run `git push`, do not offer it, do not
  ask whether it should happen, and do not mention it as an open step when reporting on a commit.
- A code change and a documentation update are **separate commits** — the fix as `fix(...)`,
  the document as `docs(...)`.
