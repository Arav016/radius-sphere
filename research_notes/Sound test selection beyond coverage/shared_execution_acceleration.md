# Shared-execution acceleration: running tests on a changed program for less than a full re-run

Scope: fork-at-mutation-point and split-stream execution, equivalence modulo states, variational and shared execution, shadow execution, test virtualization and fork servers, hot-swapping code in CPython, and early termination. The application in mind is proving that heavy sqlglot tests (TPC-DS executor, about 21 s scored; parser stress test, about 29 s scored) still pass under one small generated mutation, at a CPU cost well below the test's scored duration.

## Q1. How is "run the original until the changed code first executes, then compare or fork" implemented? What overhead does it have, and what speedups are reported?

### Takeaway
The fork-based mutation-analysis line (split-stream, then MuVM, AccMut and WinMut) runs one process carrying every mutant. It forks with POSIX copy-on-write `fork()` only when a mutated location is reached and the mutants' effects differ there. Reported speedups are large: split-stream is 3.49x over mutant schemata, AccMut 2.56x over split-stream, and WinMut 5.57x (geometric mean) over AccMut. All of these gains come from **sharing one prefix across many mutants**: about 12 variants per location, and hundreds of thousands of mutants in total. With one patch and an original whose results are already recorded, there is nothing to share at scoring time. The prefix can be skipped only by restoring a snapshot taken at prep time.

### Cited Findings
**Split-stream execution (SSE) and mutant schemata (MS)**
- In SSE as implemented by the AccMut authors, all mutants start in one main process. A child process is forked per variant when the first mutated statement is reached. The authors could not obtain MuVM, the only public C implementation claiming SSE, so they reimplemented SSE in their own LLVM-IR tool. — [Wang et al., AccMut, ISSTA 2017 (ar5iv HTML)](https://ar5iv.labs.arxiv.org/html/1702.06689)
- In mutant schemata, all mutants are compiled into one program and the active mutant is selected at runtime. This saves compilation but not execution. — [AccMut paper](https://ar5iv.labs.arxiv.org/html/1702.06689)
- SSE removes redundant execution only *before* the first mutated statement. — [AccMut abstract, arXiv 1702.06689](https://arxiv.org/abs/1702.06689)
- MuVM (Tokumoto, Yoshida, Sakamoto, Honiden) appeared at **ICST 2016, not ICSE**. It is a "higher order mutation analysis virtual machine for C" that combines metamutation, mutation on a VM (compile once, invoke the process once), higher-order split-stream execution and online adaptation. — [ICST 2016 proceedings entry](https://computer.org/csdl/proceedings-article/icst/2016/1827a320/12OmNBOUxiL); [bibtex record](https://bibtex.github.io/ICST-2016-TokumotoYSH.html); [Tokumoto PhD thesis, U. Tokyo 2020](https://repository.dl.itc.u-tokyo.ac.jp/record/2008800/files/A38822.pdf)

**AccMut: equivalence modulo states (Wang, Xiong et al., ISSTA 2017)**
- At a mutated location with more than one variant, each variant is "try-run". The try-run returns an abstract change without modifying state:
  - For ordinary instructions, the change is (written memory location, new value).
  - For a call, the change is (procedure address, arguments).
  - Variants with equal changes form an equivalence class. The parent keeps one class and forks one child per other class, and each child filters its mutant-ID set.
  - The comparison is conservative: equal changes imply equal states, but some equivalences are missed (for example, `foo(a,b)` vs `foo(b,a)`).
  - Source: [AccMut paper](https://ar5iv.labs.arxiv.org/html/1702.06689)
- Overheads:
  - Fork is POSIX copy-on-write and described as "almost no delay". No fork timing is reported.
  - Only one forked process runs at a time.
  - AccMut executes about 79 extra instructions per original instruction on average, but its total work is still below SSE's.
  - Average variants per location is 12.2.
  - Source: [AccMut paper](https://ar5iv.labs.arxiv.org/html/1702.06689). WinMut's authors put AccMut's interpreter overhead at "78x more statements for a process approximately". — [WinMut, ASE 2021 PDF](https://lsrcz.github.io/files/ASE21.pdf)
- Results:
  - Setup: 11 C subjects (10 SIR plus vim 7.4), 504,482 LOC, 20,736 tests, 337,122 mutants.
  - Total time: AccMut 1h10m, SSE 2h59m, MS 10h28m.
  - AccMut vs SSE: 2.56x on average (range 1.88x to 3.30x).
  - AccMut vs MS: 8.95x on average (range 2.54x to 179.2x).
  - SSE vs MS: 3.49x.
  - Source: [AccMut paper](https://ar5iv.labs.arxiv.org/html/1702.06689)
- Soundness and limitations:
  - Losslessness is argued by Theorem 3.1: an induction on transitions shows that standard analysis, SSE and AccMut make the same `save(s,i)` calls.
  - Fork copy-on-write covers memory only. File I/O had to be replaced by a page-table copy-on-write layer. Databases, network and multithreaded programs are unsupported.
  - **States that diverge and later converge are NOT merged.** The authors say merging would need "heavier techniques like model checking or specialized interpreters".
  - Source: [AccMut paper](https://ar5iv.labs.arxiv.org/html/1702.06689)

**WinMut (Wang, Lu, Xiong, Liu, ASE 2021)**
- WinMut delays the partition-and-fork step to control-flow points (branches and calls) instead of every statement. It compares only the variables that are **live** at that point, so it can merge mutants from different statements. Example: `a=b+c` (M1: `(b+1)+c`) followed by `d=a+e` (M3: `(a+1)+e`). If only `d` is live afterwards, M1 and M3 may be equivalent. — [WinMut PDF](https://lsrcz.github.io/files/ASE21.pdf)
- It also cuts per-process cost: a child interprets only the forward slice of its mutants' locations and runs everything else as compiled original code. — [WinMut PDF](https://lsrcz.github.io/files/ASE21.pdf)
- Results: 10 C programs, more than 20 million mutants, 1,149 tests. Geometric-mean speedup is **5.57x over AccMut** (max 28.88x, on GMP). The conference page states 9.52x. That conflicts with the paper's 5.57x, which is the figure in the paper body. — [WinMut PDF](https://lsrcz.github.io/files/ASE21.pdf); contradicted by [ASE 2021 artifact page](https://www.se.cs.uni-saarland.de/conferences/ASE/ase2021/details/ase-2021/ase-2021-artifact-evaluation/5/Faster-Mutation-Analysis-with-Fewer-Processes-and-Smaller-Overheads.html)
- Newer work: Gopinath and Goerz (arXiv 2024) propose "execution taints", which repurpose dynamic taints plus memoization to remove redundancy *after* the mutation point. This is a preprint, and the abstract gives no numbers. — [arXiv 2403.01146](https://arxiv.org/abs/2403.01146)

**Variational, shared and shadow execution**
- Kim, Khurshid and Batory, "Shared Execution for Efficiently Testing Product Lines", ISSRE 2012 (pp. 221–230). Instructions run once for a set of programs "until a variable read yields multiple values", then execution splits and later merges at common points. It "can be faster than conventionally running each program from start to finish, despite its overhead". — [Imperial seminar abstract](https://srg.doc.ic.ac.uk/seminars/13-06-kim/); [UT TR-1949](https://www.cs.utexas.edu/ftp/techreports/TR-1949.pdf)
- VarexJ, a variational JVM interpreter, slows execution **100–800x** over a single execution. VarexC/VBC (Wong, Meinicke, Lazarek, Kästner, OOPSLA 2018) rewrites bytecode to run on a stock JVM and is 2–46x faster than VarexJ. — [arXiv 1809.04193](https://arxiv.org/pdf/1809.04193); [OOPSLA 2018 PDF](https://www.cs.cmu.edu/~ckaestne/pdf/oopsla18.pdf)
- Shadow symbolic execution (Palikareva, Kuchta, Cadar, ICSE 2016 "Shadow of a Doubt"; TOSEM 2018) runs the old and new versions in one symbolic execution instance, with the old version shadowing the new. When they diverge at a branch, it generates a divergence test. It is built on KLEE for C and evaluated on CoREBench Coreutils patches. Its purpose is to generate tests that reveal divergence, not to run existing tests faster. — [Shadow project page](https://srg.doc.ic.ac.uk/projects/shadow/index.html); [ICSE 2016 entry](https://srg.doc.ic.ac.uk/publications/16-shadow-icse.html); [JPF variant, arXiv 1802.01714](https://arxiv.org/pdf/1802.01714)

**Test virtualization, fork servers and Python mutation tools**
- VMVM (Bell and Kaiser, ICSE 2014, ACM SIGSOFT Distinguished Paper) avoids restarting the JVM per test by reinitializing only the static state a test touched. On 20 Java projects it cuts suite time by **62% on average, up to 97%**, with no false positives or negatives reported. — [VMVM GitHub](https://github.com/Programming-Systems-Lab/vmvm); [NSF PAR copy](https://par.nsf.gov/servlets/purl/10112148)
- mutmut 3 needs `fork` (POSIX only, WSL on Windows) and offers `fork` (default) or `forkserver` isolation. In forkserver mode a server imports pytest once and forks a worker per mutant, so every worker starts from the same state. — [mutmut docs](https://mutmut.readthedocs.io); [mutmut on PyPI](https://pypi.org/project/mutmut/)
- irradiate (Python) imports once in a worker and swaps mutants through a trampoline:
  - Each mutated function becomes a wrapper that reads a global `active_mutant` and dispatches.
  - The page *estimates* about 100 ns per call on the normal path, and says 250 ms of pytest startup is amortized. No benchmarks are given.
  - Module-level code, class bodies, constants, non-descriptor decorators (for example `@cache`), `nonlocal` functions and some dunder methods are **not switchable**.
  - Source: [irradiate trampoline internals](https://nwyin.github.io/irradiate/internals/trampoline/)
- pytest-forked runs each test in a forked subprocess for crash isolation, not for speed. It does not work on Windows and is in minimal-maintenance mode. — [pytest-forked on PyPI](https://pypi.org/project/pytest-forked/)

### Inferences
- **Why these speedups do not carry over to one patch.** Every reported speedup is amortization: one shared prefix replaces N per-mutant prefixes, with N around 12 per location and up to 10^5–10^7 mutants overall. In our setting there is one patched version, and the original's outcome is already known (recorded at the pinned commit). Split-stream with N=1 saves nothing at scoring time, because the prefix must still be executed once.
- **Getting prefix savings anyway.** The prefix work can be avoided only by **restoring a snapshot persisted at prep time**: a CRIU image, or a long-lived forked process. That snapshot must be taken before the divergence point, which is unknown at prep time. It is practical only at natural boundaries inside a test, such as per-query checkpoints in the 99-query TPC-DS loop.
- **Which ideas do transfer.**
  - AccMut's "try-run and compare the effect at the mutated location" is the transferable *proof* idea, not its speedup. If the mutated location's effect equals the original's at every dynamic execution, the run is identical.
  - WinMut's liveness-restricted comparison at control-flow points is the transferable early-convergence idea: compare only live state at a function return.
- **Variational execution does not pay here.** With 2 variants, a 100–800x interpreter slowdown (or even 2–46x better than that) cannot be recovered.
- **Test virtualization saves the wrong cost.** VMVM and fork servers remove *test-isolation and startup* overhead (import, collection, JVM start), not the heavy test body. For sqlglot, that saves the fixed per-run overhead of importing sqlglot and pytest plus collection, perhaps 1–2 s (our estimate, not measured here). It does not touch the 21–29 s bodies.

### Gaps
- No public timing of `fork()` cost in the AccMut or WinMut papers.
- No published measurements of split-stream or fork-server approaches *in CPython*; irradiate's numbers are estimates.
- MuVM's own speedup numbers were not retrieved (only its venue and approach).
- The VarexJ/VBC benchmark details behind the 2–46x figure were not retrieved.
- CRIU applied to pytest: no source found. Whether the scoring container allows CRIU (it needs CAP_CHECKPOINT_RESTORE or root) is unknown.

## Q2. Can a recorded per-test trace of (call site, args digest, return digest) for the changed function let us stop a patched run as soon as all calls match? What is the soundness argument?

### Takeaway
Yes, with an important limit. By first-divergence induction, a deterministic test is unaffected if **every** dynamic execution of the changed code has the same externally visible effect as in the recorded original run. Stopping early is therefore sound only **after the last recorded invocation** of the changed code. The prefix before the first invocation must be executed or restored from a snapshot, and the stretch from the first to the last invocation must be executed. Two stronger variants avoid running the test at all:
- **Weak-mutation / state-infection check.** At prep time, record facts like "did `a == b` ever hold at this `<` site?". A non-infecting mutant provably cannot change the outcome.
- **Carved differential unit tests.** Replay only the changed function on recorded inputs.

Both are sound only under explicit assumptions about determinism and captured state.

### Cited Findings
- State infection conditions (Just, Ernst, Fraser, arXiv 1303.2784, tech report DPA-13021) "determine for a test execution whether the same execution on a mutant would lead to a different state". "If a test does not achieve state infection on a mutant, then the test cannot kill it, and hence there is no need to execute the test for this mutant." For example, `a>b` and `a>=b` differ only if `a == b`. — [arXiv 1303.2784](https://arxiv.org/abs/1303.2784) (full text from the PDF)
- Infection is checked while running the *original* version only. In the Major tool on 9 Java projects, compared with plain mutation coverage, it cut the mutants needing analysis by **12%** and total runtime by **26%** on average (per-project runtime reductions 11%–43%). The preprocessing cost was "several orders of magnitude smaller than the total runtime". — [arXiv 1303.2784 PDF](https://arxiv.org/pdf/1303.2784)
- AccMut's losslessness proof is an induction on execution transitions: identical abstract changes at each mutated location imply identical subsequent states. Divergent-then-convergent states are not exploited. — [AccMut paper](https://ar5iv.labs.arxiv.org/html/1702.06689)
- WinMut compares only the **live** variables at a split point, chosen by "a sound analysis by picking out all variables that may affect the result". This lets it treat mutants with different dead state as equivalent. — [WinMut PDF](https://lsrcz.github.io/files/ASE21.pdf)
- Carving differential unit tests (Elbaum, Chin, Dwyer, Dokulil, FSE 2006; TSE 2009 extended version). While a system test runs, the state that affects a target unit is captured and then replayed so the unit runs "as it was during that system test". Carved tests were reported as about as effective at detecting faults as system tests, and much more efficient. — [researchr entry](https://researchr.org/publication/ElbaumCDD06); [DTIC tech report PDF](https://apps.dtic.mil/sti/pdfs/ADA459093.pdf); [TSE 2009 dblp](https://dblp1.uni-trier.de/rec/journals/tse/ElbaumCDJ09.html)
- `sys.monitoring` callbacks expose `PY_RETURN(code, offset, retval)` and `PY_UNWIND(code, offset, exception)`, so return values and exceptions of a specific code object can be captured. — [sys.monitoring docs (3.13)](https://docs.python.org/3.13/library/sys.monitoring.html)

### Inferences
**Soundness argument (first-divergence induction).** Let P be the original and P' the patch, differing only in the code of unit f. Let test t be deterministic, with the same PYTHONHASHSEED, inputs and environment. Let f_1..f_N be the dynamic invocations of f in P's run on t, recorded at prep time.
1. *Base case.* Before f is first entered, P' executes exactly the same code as P from the same initial state, so the two states are identical.
2. *Step.* Suppose the states are identical on entry to invocation i. If the *complete effect* of P''s i-th invocation equals the recorded effect E_i, the states are identical on exit.
3. *Conclusion.* After invocation N, no further code differs, so the remaining run is identical and t passes.
- Consequence: you **can stop the patched run right after the N-th invocation returns with a matching effect**. You cannot stop earlier, because a later invocation could still diverge. You also need N: if P' makes an (N+1)-th call, the control flow has already diverged, which a mismatch at an earlier point would have caught.

**What "complete effect" must include in CPython.** Comparing a return digest is not enough. Python-specific hazards:
- (a) In-place mutation of arguments, `self`, globals, class attributes and module caches (for example `functools.lru_cache`, or sqlglot's lazily built tries and dicts). You need a digest of every object f may write, which is unbounded without a write-barrier or snapshot.
- (b) Object **identity**. Returning an equal but fresh object instead of a cached one changes later `is` checks, id-keyed dicts and in-place aliasing.
- (c) Allocation side effects. Different temporaries change later `id()` values. Sets and dicts keyed by identity-hashed objects iterate in a different order. Weakref callbacks, `__del__` and gc timing shift. So "execution outside f is identical" holds only modulo addresses, and code that depends on object addresses breaks the induction.
- (d) Exceptions raised and caught inside f's callers must be compared as effects (`PY_UNWIND`).
- (e) Recursion and re-entrancy: nested invocations must be matched by an invocation-sequence index, not just a depth.
- (f) Nondeterminism such as time, randomness, hash seed or thread scheduling. sqlglot tests are probably deterministic once the hash seed is pinned, but that is an assumption.

**Cost reality for the two heavy tests.**
- The parser stress test likely calls parser primitives hundreds of thousands of times on a 1M-node tree. If the mutated function is a parser method, N is large and spread across the whole run, so there is no suffix to skip.
- Digesting a large returned AST, or `self`, at each call costs as much as producing it.
- Early termination pays only when the mutated code runs early and rarely, for example in one of the first few TPC-DS queries. The win is then the remaining queries.

**Stronger options that avoid running the test at scoring time.**
1. *Prep-time infection maps (Just et al. applied offline).* Hidden patches come from a known operator family: relational-operator flips, `is`/`==` swaps, constant tweaks, True/False flips. So at prep time, on the pinned commit, AST-instrument every candidate site in sqlglot and run the heavy tests once. For each site, record the infection predicates:
   - For `<` vs `<=`: whether `a == b` ever held.
   - For `is` vs `==`: whether `(a is b) != (a == b)` ever held. This must use a side-effect-free `__eq__`; sqlglot's `Expression.__eq__` is structural and should be checked.
   - For `+` vs `-`: whether `b != 0`.
   - For `and`/`or` flips: whether the operands' truth values differed in a way that matters.
   - For a site never executed: coverage already proves it unaffected.

   At scoring time, a lookup proves "never infected", hence "test outcome unchanged", at **near-zero CPU**. Constant tweaks and True/False flips always infect when executed, so these fall back to (2) or to including the test. This is sound under determinism. The weak-mutation argument needs the mutated expression to be side-effect free, and the comparison operands' `__eq__`/`__bool__` to have no side effects.
2. *Carved replay of f.* At prep time, record pickled or deep-copied inputs of f per invocation (args plus the state f reads). Feasible only for small, pure-ish functions; recording `self` of a Parser holding the token list is infeasible. At scoring time, run patched f on those inputs and compare outputs and writes. Sound only if the recorded inputs cover *everything* f reads, including globals and class-level tables. This is exactly where class-level dict-entry mutations break it.
3. *Class-level dict entry edits.* The infection condition is "was this key looked up (or iterated) during the test?". This needs a recording Mapping at prep time. Caveat: sqlglot metaclasses consume dicts like TOKENS and KEYWORDS at class-creation time to build tries. Infection then happens at import, so compare the derived structures (import the patched module and diff the derived class attributes) and then the lookups of the changed derived entries.

### Gaps
- No published system was found that does "record the original trace, then replay the patched version and stop at convergence" for a *single* patch with measured overheads. The closest are AccMut/WinMut (multi-mutant, C/LLVM) and test carving (Java).
- Elbaum et al.'s exact efficiency numbers were not retrieved.
- Just, Ernst and Fraser's ISSTA 2014 follow-up ("Efficient mutation analysis by propagating and partially evaluating dynamic mutants") is known from background but could not be verified in this session, as a search attempt failed. Treat it as unverified.
- Orso and Kennedy's selective capture/replay (WODA 2005) was not checked.
- No source quantifies how often `id()`-dependent iteration order occurs in sqlglot. This needs an empirical check, for example running each heavy test twice with different allocation patterns.

## Q3. Which of these can be built in CPython 3.13 in about 10–15 hours, and with what soundness caveats?

### Takeaway
Feasible in the time budget:
- (a) Prep-time **AST-instrumented infection recording** for the generated-mutation operator family, giving a near-zero-cost scoring-time proof for many operator flips and `is`/`==` swaps.
- (b) Per-test **invocation counts and positions** of every function, recorded with `sys.monitoring` (PEP 669), for "stop after the last invocation" early termination.
- (c) A Linux **fork server** that imports sqlglot and collects tests once.

Hot-swapping `__code__` (as jurigged does) is easy for function-body edits. It is unsound for class-level dicts, module constants, default arguments, closures and import-time derived structures, so a fresh import of the patched tree is safer. CRIU and variational execution are not realistic in the budget.

### Cited Findings
- PEP 669 / `sys.monitoring` (Python 3.12+):
  - Events include PY_START, PY_RETURN, PY_UNWIND, CALL, LINE, BRANCH, JUMP and others.
  - `set_local_events(tool_id, code, events)` enables events per code object.
  - Returning `DISABLE` turns an event off at one code location until `restart_events()`.
  - With no events active, overhead is negligible (1–2% *speedup* from dropping direct settrace support). Sparse active events are "orders of magnitude" cheaper than `sys.settrace`. Heavy LINE use is only somewhat faster than settrace.
  - Source: [PEP 669](https://peps.python.org/pep-0669/)
- Tool IDs 0–5 are available (0 debugger, 1 coverage, 2 profiler, 5 optimizer; 3 and 4 free). Returning `DISABLE` from a *global* event callback raises `ValueError`. — [sys.monitoring docs (3.13)](https://docs.python.org/3.13/library/sys.monitoring.html)
- `sys.monitoring` exposes no operand values for comparisons, only code locations, branch destinations and call/return values. Recording `a == b` at a `<` site therefore needs source/AST instrumentation. — [sys.monitoring docs (3.13)](https://docs.python.org/3.13/library/sys.monitoring.html) (inferred from the listed callback signatures)
- In CPython, `function.__code__`, `__defaults__` and `__kwdefaults__` are writable. `__globals__` and `__closure__` are read-only, and the closure holds cells for the code's `co_freevars`. — [Python 3.13 data model](https://docs.python.org/3.13/reference/datamodel.html)
- jurigged hot-patching:
  - It diffs definitions, runs the new code, and uses `gc.get_referrers()` to find functions using the old code, then swaps their `__code__`.
  - Closures "may or may not work".
  - Frames already running, and running generators or async functions, keep the old code.
  - Decorators that compile or rewrite code do not update without `__conform__`.
  - `__init__` is not re-run, so attribute changes can leave objects broken.
  - It is not thread safe.
  - Source: [jurigged README](https://github.com/breuleux/jurigged)
- Trampoline-style switching in Python cannot switch module-level code, class bodies or constants, or functions wrapped by non-descriptor decorators such as `@cache`. — [irradiate trampoline internals](https://nwyin.github.io/irradiate/internals/trampoline/)
- Python fork-based tooling is POSIX-only (mutmut needs WSL on Windows; pytest-forked does not support Windows). — [mutmut docs](https://mutmut.readthedocs.io); [pytest-forked](https://pypi.org/project/pytest-forked/)

### Inferences
Ranked by value per hour for this contest:
1. **Prep-time infection maps for operator-family mutations, about 4–6 h. Highest value.**
   - Rewrite sqlglot's AST so each `Compare`, `BinOp`, `BoolOp`, `UnaryOp not` and constant site calls a recorder with a site ID and the evaluated operands. Evaluate the original semantics once, then compute the alternative operator's result on the same operands. Never evaluate operand expressions twice.
   - Run the heavy tests once per prep build. Overhead may be 5–20x, which is fine offline.
   - Store per (test, site, alt-operator) a boolean "ever infected".
   - At scoring time, map the patch's AST diff to (site, alt-operator) and drop the heavy test if it was never infected. Cost: milliseconds.
   - Soundness requires a deterministic test (pin PYTHONHASHSEED to the same value as CI; check whether CI randomizes it), side-effect-free operand `__eq__`/`__lt__`/`__bool__`, and the site ID mapping the same AST node.
   - This directly extends the existing "prove comparison edits are no-ops" (static) work into a dynamic proof.
2. **Invocation-position trace for early termination, about 3–4 h. Moderate value.**
   - With `sys.monitoring` PY_START local events on all sqlglot code objects, record per test the global event index of the last invocation of each function, or per TPC-DS query iteration.
   - At scoring time, run the patched heavy test under a tracer that checks each invocation's effect (return digest plus a digest of mutated args or `self` where feasible). Raise a "converged" signal after the last recorded invocation.
   - It pays only if the changed function's last use is early in the test. For parser primitives in the stress test it saves nothing.
   - The effect digest is the unsound part (see hazards (a)–(c) in Q2). If you cannot prove writes are confined, treat a heavy test as provable only when f is pure by inspection.
3. **Fork server, about 2 h. Small, certain value.**
   - Import sqlglot (patched tree), import the test modules, and collect once. Then `os.fork()` per verification test (Linux only).
   - It removes repeated import and collection CPU, not the test body. Forking while threads exist is unsafe (CPython warns on this; not verified here), so do it before any threads start.
4. **Hot-swap `__code__` instead of re-importing.**
   - Cheap for pure function-body edits.
   - Unsound or incomplete for: class-level dict edits (already consumed by metaclasses at class creation), module constants, default-argument constants (they live in `__defaults__`, not `__code__`), closures with changed free variables, `functools` caches already populated, and fixtures.
   - Given that a fresh `import sqlglot` is a sub-second cost (estimate), re-import in a fresh fork-server child instead. Use hot-swap only if import becomes the bottleneck.
5. **Not worth it in 10–15 h:**
   - CRIU checkpointing: container capability unknown, and fragile.
   - Variational or shadow execution: no Python implementation, and 100x-class interpreter overheads.
   - Full AccMut-style multi-mutant execution: it amortizes over many mutants, but we face one patch.
- **Bottom line on the cost model.** Verifying a heavy test by running it costs about 1.7x its scored duration. So verification wins only when it *does not run the body*: infection-map lookup, carved replay of a small pure function, or coverage showing non-execution. Partial-run early termination wins only when the changed code's last invocation comes in the first ~half of the test, since the run costs 1.7x and must be below 1.0x the scored time.

### Gaps
- Overhead of AST instrumentation on sqlglot's heavy tests has not been measured. It must be benchmarked; the 5–20x is a guess.
- Whether the scoring CI pins or randomizes PYTHONHASHSEED was not checked, nor whether it uses pytest-randomly or similar. Either affects determinism assumptions.
- Python 3.12+ warning on `fork()` with active threads: known from background knowledge, not verified with a source in this session.
- Exact `sys.monitoring` behaviour when a function's `__code__` is replaced after local events were set (events are tied to code objects, so the new code object probably needs its own `set_local_events`). The docs do not say.
