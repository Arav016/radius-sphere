# radius-sphere: a Blast Radius test selector for sqlglot

For each patch against sqlglot `eb11aec`, this entry prints which tests to run and how to split them across up to 8 workers.

## How it decides

There are two phases. Everything slow happens offline, against the pinned commit only.

### Offline: maps built from the pinned commit

Every test in `tests.json` was run **in its own fresh Python process**, in the organizers' image and lock file, under a recording plugin ([dev/probe_plugin.py](dev/probe_plugin.py)). Fresh processes matter because code that runs once and is then cached (`setUpClass`, lazily built tries, cached dialects) would otherwise only be attributed to whichever test happened to run first.

For each test the plugin records:

- the source lines it executed, separately for collection and for the test itself (coverage.py);
- the functions and lambdas it called (`sys.monitoring` function-start events);
- the files it opened as data (fixtures, source read as text), the modules it imported and the directories it listed (audit hooks);
- the sqlglot classes it instantiated, during import and during the test.

[dev/compile_map.py](dev/compile_map.py) compresses all of this into [map/blast_map.json.gz](map/blast_map.json.gz). The map also holds the class hierarchy and an index of references to module-level names. These are coverage, import and fixture maps of the pinned commit. The map is never keyed by patch or by kind of edit.

### At scoring time: per commit

1. **Parse and apply the patch** with a strict, dependency-free applier ([selector/patchset.py](selector/patchset.py)). It is checked byte for byte against `git apply`. A patch it cannot handle makes that commit run every test.
2. **Locate every change in the syntax tree** ([selector/analyze.py](selector/analyze.py)). Removed lines are located in the old tree and added lines in the new tree. Each change falls into one of these cases:
   - **Change inside a function body:** only tests that executed that statement *and* called that function can behave differently.
   - **Insertion into a function:** tests that called the function.
   - **Change at class or module level** (constants, dict entries, decorators, new or removed methods): tests that instantiated the class, a subclass or a nested class; tests that called code in that scope; and tests that ran code referencing a changed module-level name, followed through re-exports.
   - **Only comments or formatting changed:** nothing beyond tests that read the file as text.
   - **Compile-level effects** (a name becomes local, a function becomes a generator): the whole function.
   - **File no longer compiles:** every importer fails.
   - **Fixtures and other data files:** the tests that opened them.
   - **pytest configuration, conftest, or anything unanalysable:** every test.
3. **Run the cheap candidates on the patched tree** ([selector/verify.py](selector/verify.py)) when the simulated time this can save outweighs the CPU it costs ([selector/policy.py](selector/policy.py)). Only real failures are kept. A failure, error, timeout or failed subtest counts as failing, and an incomplete run counts as everything failing. Class- and module-level changes also get a real import check: if the patched module no longer imports, every test that imports it fails.
   - The patched tree is a symlink farm in `/tmp` that reuses the pristine precompiled bytecode.
   - sqlglot's spawn-based process pools run in-process, still pickling arguments and results.
   - DuckDB is capped to one thread. CPU is charged, and results don't depend on either setting.
4. **Include the heavy candidates** without running them. These are tests of a second or more, where running them here costs as much as including them.
5. **Split the tests across workers** to minimize the busiest worker plus 2 s per worker ([selector/pack.py](selector/pack.py)).

Every failure mode degrades toward running *more* tests:

- On a crash for one commit, that commit runs every test.
- On a crash of the whole program, every commit runs every test.
- If time runs short, the remaining candidates are included without being run.

Logs go to stderr. stdout is redirected to stderr until the answers are written in one go at the end.

## Development tools (`dev/`)

| Script | Purpose |
| --- | --- |
| `dev.Dockerfile` | The labeling environment: same base digest, lock file, `SKIP_INTEGRATION=0` |
| `build_map.py`, `probe_plugin.py`, `class_tree.py`, `compile_map.py` | Build the map |
| `label.py`, `outcomes_plugin.py` | Ground truth for a set of patches, from running the **full** suite on the patched tree |
| `gen_corpus.py` | Synthetic commits (operator, constant and class-level edits, comments, fixtures, deleted or duplicated statements, new methods, defaults, docstrings, syntax errors, infinite loops, test-file edits, new or deleted files, docs), used only to measure misses and cost locally. The corpus is not part of the image. |
| `eval.py` | Planner against labels, in seconds, on the host |
| `run_sample.py` | Windows-friendly `make sample` |
| `test_patchset.py`, `check_apply.py` | Patch applier against `git apply` |

## Libraries

- At scoring time: the Python standard library, plus pytest and the packages from the organizers' `requirements.lock`, which are needed to run sqlglot's own tests.
- Offline only: coverage.py.

## License

MIT
