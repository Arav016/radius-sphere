# Mutation-analysis theory for soundly proving "test t cannot fail under change c" (RIP/PIE, weak/firm/strong, infection vs propagation, equivalence modulo states)

Scope: which mutation-analysis results let a regression-test selector (sqlglot, ~1620 pytest tests, single-site generated mutations) drop a covering test *soundly*, and which only reduce cost heuristically. Primary sources read in full text: Just/Ernst/Fraser ISSTA 2014, Wang et al. (AccMut) ISSTA 2017, Gopinath & Görz arXiv 2024 (execution taints, Python prototype). Other sources: abstracts and index pages only. Every sqlglot-specific point is marked as an inference.

---

## Q1. Which techniques give a SOUND guarantee that a test's outcome is unchanged, and what exactly is guaranteed?

### Takeaway
The RIP/PIE chain (Reach, Infect, Propagate) gives a hierarchy of sound tests, each at least as strong as the previous one:
- not reached (coverage);
- reached but never infected at the mutated expression (weak mutation);
- infected but the enclosing expression or statement value is identical (Just 2014 "propagation");
- infected but the full program state is identical after a statement or function (AccMut "equivalence modulo states", execution-taint "merge-back");
- strong mutation (the test is actually run).

Each step is sound only if the mutant's side effects are provably identical. The guarantee is always "for every dynamic evaluation of the mutated site during test t, the observable post-state equals the original", which implies the execution and the outcome are identical. It holds only if the original execution is deterministic and the comparison checks everything the rest of the run can observe.

### Cited Findings
- **PIE model.** Voas, "PIE: a dynamic failure-based technique", IEEE TSE 18(8):717–727, 1992 (DOI 10.1109/32.153381). It statistically estimates three probabilities: that a code location executes, that it infects (corrupts) the data state, and that the corruption propagates to output. Execution analysis precedes infection and propagation analysis. PIE is a *statistical* estimate from random inputs, not a proof. — [ISC index record](https://search.isc.ac/inventory/49/1218224.htm); [DOI](https://doi.org/10.1109/32.153381)
- **The three conditions for killing a mutant.** Just et al. state them as:
  1. the mutated code is covered;
  2. "the mutated expression computes a different value than the unmutated expression" (infection);
  3. "other expressions that depend on the mutated one must also compute a different value, eventually including an expression that affects the test oracle" (propagation).

  They cite DeMillo/Offutt for this condition model. — [Just, Ernst, Fraser ISSTA 2014 PDF](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Test-equivalence.** "A mutant is test-equivalent for test t, or is t-equivalent, if test t cannot detect the mutant." Detecting equivalent mutants is undecidable, "but the set of test-equivalent mutants can be soundly approximated." The sets nest as P ⊆ I ⊆ C (propagating ⊆ infected ⊆ covered). Any mutant outside P is t-equivalent and need not be run. — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Infection (weak mutation) test.** In a prepass on the *unmutated* program, the tool determines "for each test and each mutation, whether the mutated expression would compute a different value when executed by the same test". Example: `a+b` → `a-b` infects iff some evaluation has `b≠0`. — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Side-effect soundness condition.**
  - Definition 1 holds with side effects only "if the same side effects occur in the original and mutated expression". Otherwise "our analysis conservatively assumes that every test may infect".
  - Optimizations are applied "only if it is statically provable that the mutation does not change side effects for any test".
  - Examples: `if (x > y)` → `if (x >= y)` has no side-effect change. `if (x > y++)` → `if (true)` changes side effects. `if (flag || foo())` → `if (flag)` *maybe* changes them.
  - Purity is a heuristic in Major: only hashCode, toString and getters are treated as pure. This is a soundness gap in their implementation.

  — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Propagation test (expression level only).**
  - An infected state propagates to a lexically enclosing expression iff that expression's value differs. Example: `a+b > c` with `a=1, b=2, c=3` gives 3 vs −1 at `a±b`, but `false` vs `false` at `>`, so the mutant is t1-equivalent.
  - Major "currently does not track propagation across statements". A test must be run on the mutant once infection reaches a top-level expression, i.e. one whose lexical parent is a statement.

  — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Equivalence modulo states (AccMut).**
  - Each statement s is split into `try(s,c)`, which returns an abstract "change" x without applying it, and `apply(x,s)`. Mutants at a location whose changes are equal are clustered, and one process runs per cluster.
  - The relation is conservative: "when two statements are equivalent in the computed equivalence relation, they are equivalent modulo the current state; when two statements are inequivalent ... they may still be equivalent".
  - Equal abstract change implies identical next state. That makes it lossless: results are identical to plain mutation analysis.

  — [Wang et al. ISSTA 2017, arXiv 1702.06689](https://arxiv.org/abs/1702.06689)
- **AccMut does not re-merge.** In AccMut's limitations: "two processes may first take two different states, and later their execution states become the same". This is left to "model checking or specialized interpreters" because of overhead. — [Wang et al. 2017](https://arxiv.org/abs/1702.06689)
- **Merge-back at function boundaries (execution taints).**
  - Gopinath & Görz propagate mutated values as value taints ({mutant id: value}) while control flow is identical.
  - Mutants that diverge in control flow inside a function are marked "wounded". At function return the wrapper re-executes the function for each wounded mutant and merges the mutant's return value and modified globals back into the mainline as taints.
  - They claim to be first to "merge back the mutation execution when a diverged mutation execution starts following the original program execution again". This is the closest published analogue of "firm mutation at function return".

  — [Gopinath & Görz, arXiv 2403.01146](https://arxiv.org/abs/2403.01146)
- **Split-stream execution.** One process runs the test; a fork happens when a mutated statement is reached. It removes only the redundant computation *before* the first mutated statement. — [Wang et al. 2017](https://arxiv.org/abs/1702.06689)
- **Weak vs strong mutation, empirically.** Offutt & Lee found weak mutation "can be applied in a manner that is almost as effective as mutation testing, and with significant computational savings". This is an effectiveness statement, not soundness: weakly-killed does not imply strongly-killed. — [Offutt & Lee, IEEE TSE 20(5) 1994](https://researchr.org/publication/OffuttL94/bibtex); [How Strong is Weak Mutation? TAV 1991](https://bibtex.github.io/TAV-1991-OffuttL.html)
- **TCE (sound, static, whole-mutant).**
  - Trivial Compiler Equivalence declares a mutant equivalent if the optimised compiled binary is identical to the original's.
  - It declares two mutants duplicate if their binaries are identical to each other.
  - It flagged about 7% of mutants as equivalent and 21% as duplicated on six large C programs.
  - It detects about 30% of all equivalent mutants. The TSE extension reports about 1/3 for C and about 1/2 for Java.

  — [Papadakis et al. ICSE 2015](https://orbilu.uni.lu/bitstream/10993/20289/1/ICSE15.pdf); [Zenodo summary](https://zenodo.org/record/268492); [Kintis et al. TSE](https://orbilu.uni.lu/bitstream/10993/31623/1/07882714.pdf)
- **Constraint-based detection (Offutt & Pan).**
  - Equivalent mutants are detected by showing the infection constraint is infeasible together with the path constraints.
  - Preliminary detection rates were 100% for TESTCOM, 28% for TESTLOOP and 38% for TESTHOIST.
  - The authors note that path constraints "cannot absolutely guarantee reachability".

  — [GMU TR ISSE-TR-92-02](https://cs.gmu.edu/media/techreports/ISSE-TR-92-02.pdf); [ISSE-TR-94-09](https://cs.gmu.edu/media/techreports/ISSE-TR-94-09.pdf)
- **"Inferring mutant utility from program context" is NOT sound.** Just, Kurtz & Ammann predict equivalence, triviality and dominance from AST context with a learned model (AUC > 0.8). It is a predictor, and it would also fall under the contest's ban on learned edit→test predictors. — [Just, Kurtz, Ammann ISSTA 2017 PDF](https://homes.cs.washington.edu/~rjust/publ/customized_mutants_issta_2017.pdf); [TR UM-CS-2017-004](https://web.cs.umass.edu/publication/docs/2017/UM-CS-2017-004.pdf)

### Inferences
- Soundness ladder for selection. Each rung is a sound "test t cannot fail" proof provided the mutant's side effects are identical to the original's (or provably irrelevant) and the run is deterministic:
  - (R) no coverage of the edited site;
  - (I) no infection at the site for t, in all recorded evaluations;
  - (P-expr) no change in the value of the nearest enclosing expression whose parent is a statement, especially an `if`/`while` test, where only the *truthiness* matters;
  - (P-state) identical post-state at function return, for every call during t.

  (P-state) needs a correct comparison of *all* state the rest of the run can observe: return value, mutated arguments/`self`, globals, caches, I/O, object identities. That is the hard part in Python.
- "Equivalence modulo states" is a *per-execution* lossless partition. It never proves anything about a test without executing that test up to the mutation point, and in AccMut's case to the end for the forked processes.
- A dynamic convergence check at scoring time is never cheaper than running the test. It cannot conclude "unchanged outcome" until the mutated site can no longer be reached, which in general means running to the end. Since the contest charges about 1.7× the scored duration for our own runs, a dynamic proof that a 21 s or 29 s test passes costs more than just selecting it.
- Therefore the only cost-effective sound proofs are those computable from data recorded offline on the pinned commit: per-test infection or propagation profiles. Execution-based checks pay off only for short bounded sub-computations, for example re-running one mutated function on recorded inputs (see Q3).

### Gaps
- Howden (1982, weak mutation) and Woodward & Halewood (1988, firm mutation) were not retrieved. No primary text was found, so the exact definitions of "firm" components (sub-computation boundaries, e.g. statement, loop body, procedure exit) are not cited here.
- Morell's fault-based testing theory was not retrieved.
- The mutant subsumption papers (Kurtz/Ammann, Papadakis) were not retrieved. Subsumption is about redundancy *between* mutants and does not directly prove "t cannot fail" for a single patch.

---

## Q2. Can per-test value profiles from the pinned commit prove non-infection for operator flips, constant tweaks and boolean flips? What must be recorded, and how big does it get?

### Takeaway
Yes, for local, side-effect-free single-site mutations, and this is exactly the Just 2014 prepass. Record per test, per site, per evaluation (deduplicated) enough to evaluate *every* candidate mutant operator on the actual operands. The biggest sound upgrade over a suite-wide profile is:
- doing it **per test**, so a heavy test can be dropped even if some other test infects;
- recording outcomes at the **enclosing boolean context** (branch decision or truthiness), not only the raw value.

Short-circuit operands that the original never evaluated are the main soundness hole for `and`/`or` flips.

### Cited Findings
- **The prepass is per test.**
  - Major's runtime "partitions per test, not per test suite".
  - For each test t and mutation j it checks whether the mutated value equals the original at every evaluation i. If they differ at some evaluation, t infects j.
  - It runs on an instrumented original program, so it needs one execution of the suite.

  — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Short-circuit handling.** "The semantics of short-circuiting conditional operators has" to be preserved: each sub-expression "must be evaluated at most once". Their instrumentation `eval(id, sharedvar, b)` evaluates operand sub-expressions lazily and once, to "soundly handle expressions with side effects". — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **How much coverage-without-infection exists.**
  - The infection optimization "identifies 3–42% of covered mutants as test-equivalent for every test in the test suite".
  - Ratio of test executions on infecting mutants to all covered mutants: overall 0.79 (manual suites), 0.73 (random), 0.82 (branch), 0.82 (weak-mutation suites).
  - So about 18–27% of (test, covered mutant) executions are skippable by infection alone.

  — [Just et al. 2014, Table 4](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **How much infection-without-(expression-)propagation exists.**
  - "12% of mutations are t-equivalent even though the test t infected its execution state" (Table 5; overall ratios 0.86, 0.85, 0.90, 0.91).
  - Outlier jaxen: "Only 35% of test executions with coverage actually lead to a propagation".
  - With partitioning, propagation removes 17–24% (Table 6 overall 0.76–0.83).

  — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Mutants remaining after the prepass, relative to covered mutants (Table 3).**

  | Configuration | Remaining ratio |
  |---|---|
  | Infect | 0.84–0.90 |
  | Infect+Prop | 0.80–0.88 |
  | Infect+Prop+Part | 0.66–0.74 |

  — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Partitioning (identical infected state ⇒ identical outcome).** Partitioning cut 5% of executions after infection and 15% after propagation. Once infections propagate into a relational or boolean expression, they collapse to true/false and become identical. — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- A related technical report by the same authors on state infection conditions exists. — [Using State Infection Conditions to Detect Equivalent Mutants and Speed up Mutation Analysis, arXiv 1303.2784](https://arxiv.org/pdf/1303.2784) (not opened; title and authorship from search index)

### Inferences
The sqlglot application below is my own design, derived from the cited semantics.

What to record per (test, site), deduplicated, with a cap:

- **Comparisons `a OP b` (==, !=, <, <=, >, >=, is, is not, in, not in).**
  - Do not store raw operands. Store the **vector of outcomes of every alternative operator** evaluated on the actual operands at record time, e.g. a 10-slot vector with each slot ∈ {True, False, raised-exception-type}.
  - Deduplicate the vectors into a set. For ordered types the set has at most about 13 distinct vectors, so a 2-byte bitmask per distinct vector is enough.
  - Infection for `OP→OP'` exists iff some recorded vector has `v[OP] != v[OP']`.
  - **Pitfalls:**
    - Evaluating alternatives at record time calls `__eq__`/`__lt__`, which may have side effects or raise. Catch the exception and record it as its own outcome: a mutant that raises *is* infected.
    - `is` vs `==` must be evaluated for real, never inferred. For example `True == 1` but `True is not 1`, and objects can overload `__eq__`. sqlglot's `Expression.__eq__` may be structural or hash-based; check the pinned source.
- **Boolean operators `a and b` / `a or b` in a truthiness context** (`if`/`while`/`assert`/`not`/comprehension `if`).
  - Only `bool(result)` matters, so record the set of `(bool(a), bool(b)|UNEVALUATED)` pairs.
  - `and→or` flips truthiness iff `bool(a) != bool(b)`.
  - When `a` short-circuits (`a and b` with falsy `a`, or `a or b` with truthy `a`), `b` was never evaluated in the original, but the mutant *will* evaluate it. Treat this as infected unless `b` is syntactically pure (literal, local Name, constant tuple). In that case evaluate it speculatively at record time.
  - Attribute loads are *not* pure in Python (properties, `__getattr__`).
- **Boolean operators in a value context** (e.g. `x = y or []`, `return a and b`). The result object matters, not just truthiness.
  - `y or []` → `y and []`:
    - truthy `y`: original `y`, mutant `[]` ⇒ infected;
    - falsy `y` that is not `[]` (None, `""`, 0): original `[]`, mutant `y` ⇒ infected;
    - `y == []`: equal by value but a *different object*, so aliasing differs if the result is later mutated. Sound only with identity-level comparison, or an argument that the result never escapes or gets mutated.
  - So value-context boolean flips on hot paths will be "infected" for nearly every covering test. Weak mutation cannot prune them; that needs propagation (Q3).
- **Constant tweaks (`c → c±1`, `""` ↔ `"x"`, `None → 0`).**
  - Infection is certain wherever the constant is evaluated, since the value always differs.
  - Useful profiles live at the *use* site: if the constant feeds a comparison, record the alternative-outcome vector for operands `c-1, c, c+1`.
  - If it is assigned to an attribute (e.g. `node._hash = None` → `0`), the propagation question is about the *readers* of that attribute. The existing "narrow class-level edits to readers" step is the right direction.
- **Boolean flips (`True ↔ False`)** always infect. Prune only via propagation, i.e. the reader's branch outcomes. Record, per (test, reader site), whether the value read was the default or otherwise.
- **Size estimate, unmeasured.**
  - Sites ≈ (#comparisons + #boolops + #constants-in-tests) in sqlglot. Per covering test, keep a set of ≤ K distinct outcome vectors (2 bytes each) plus an "overflow ⇒ assume infected" flag.
  - The number of (test, site) pairs equals the coverage map size at expression granularity. With K = 16 that is ≤ 32 bytes per pair, so likely tens to low hundreds of MB raw for 1620 tests × a few thousand covered sites. Store it as a bitmap per mutant-candidate: for each (site, alt-op), a bitset over tests that infect it. That is 1620 bits ≈ 203 B per (site, alt-op), which is more compact.
  - Precomputing "infecting-test bitsets" per (site, candidate-op) makes scoring O(1). This is not a lookup table from edit-kind to tests: it is a recorded value profile evaluated against the semantic condition of the actual edit.
- **Branch-level propagation is cheap and sound when the comparison or boolop is the full test of an `if`/`while`.** If the boolean outcome vector does not change, the infection does not propagate past the branch. The executed path is then identical, and there are no side-effect differences because the alternative-op evaluation was done on the recorded values. This is Just's top-level-expression propagation specialised to branch conditions.

### Gaps
- No published measurement of value-profile storage size for a Python codebase was found. The size figures above are rough estimates.
- No published Python tool implementing per-test infection prepasses was found. The execution-taints prototype is Python but implements taint propagation, not infection prepasses.

---

## Q3. Equivalence modulo states / state convergence: how is it implemented, what does it cost, and can it be done in CPython?

### Takeaway
- AccMut and WinMut are C/LLVM tools. They fork via POSIX at mutation points and compare per-statement "abstract changes".
- Execution taints is a Python prototype. It propagates mutant values as taints and merges diverged executions back at **function return**, using re-execution and memoization.
- In CPython the feasible sound variant is "firm mutation at the mutated function's return": for each call of the mutated function f during test t, compare (return value, mutated args/`self`, writes to globals) between original and mutant.

Proving "all calls converge" still requires executing t at least up to f's last call. It therefore helps only when (a) done offline, which is impossible for an unknown patch, or (b) f can be replayed in isolation on inputs recorded per call (test carving). Option (b) is expensive to record for sqlglot's AST-heavy functions.

### Cited Findings
- **AccMut algorithm.**
  - Main loop as in split-stream. At each mutated location, `try` every variant on the current state, cluster the resulting abstract changes, keep the cluster containing the original in the current process, and `fork` one child per other cluster with `filter_variants`.
  - Uses POSIX `fork` with copy-on-write. Mutants are compiled in as LLVM-IR mutant schemata.
  - Limits on parallel processes; one forked process runs at a time.

  — [Wang et al. 2017](https://arxiv.org/abs/1702.06689); [AccMut source](https://github.com/wangbo15/accmut)
- **AccMut limitations.**
  - It "cannot well handle all types of external resources, such as database connections, network commutations"; copy-on-write would have to be implemented for such resources.
  - Single-threaded only, because "POSIX fork does not support multi-threaded programs".
  - No re-merging of states that later re-converge.

  — [Wang et al. 2017](https://arxiv.org/abs/1702.06689)
- **AccMut scale.** 504,482 LOC, 20,736 tests, 337,122 mutants, average 12.2 mutants per location. — [Wang et al. 2017](https://arxiv.org/abs/1702.06689)
- **WinMut (ASE 2021).** Wang, Lu, Xiong & Liu group mutants "in a scope of mutated statements" and remove redundant computation inside interpreters, reducing both process count and per-process cost. Reported speedup over AccMut: 5.57× in the PDF vs 9.52× on the conference page (conflicting; unresolved). — [WinMut PDF](https://lsrcz.github.io/files/ASE21.pdf); [ASE 2021 page](https://conf.researchr.org/details/ase-2021/ase-2021-papers/55/Faster-Mutation-Analysis-with-Fewer-Processes-and-Smaller-Overheads)
- **Execution taints (Python).**
  - AST transformation builds a meta-mutant.
  - Primitive `int`/`float` are wrapped in proxy classes carrying a dict {mutation id: value}. Taint transfer is only implemented for these types, though the authors say "this approach can be extended to arbitrary data types in Python".
  - Every function is wrapped. Within the wrapper the mainline path M0 is followed and mutants that deviate are "wounded". At return, each wounded mutant's function is re-executed with untainted parameters taken from that mutant's taint values, and the return value and modified globals are merged back.
  - Function results are memoized while unmerged mutants exist.
  - Single-use external resources are handled by memoizing resource operations in the mainline.

  — [Gopinath & Görz 2024](https://arxiv.org/abs/2403.01146)
- **CPython hooks.** PEP 669 `sys.monitoring` (3.12+) is designed so tools can run "at full speed (or very close to it)". coverage.py's sysmon core is opt-in via `COVERAGE_CORE=sysmon`; its author expected under 5% overhead for line coverage (an expectation, not a benchmark). — [PEP 669](https://peps.python.org/pep-0669/); [Ned Batchelder, coverage.py with sys.monitoring](https://nedbatchelder.com/blog/202312/coveragepy_with_sysmonitoring)

### Inferences
- **A CPython implementation sketch ("firm mutation at return") — possible, but sound only in a narrow class.**
  1. AST-patch the mutated function `f` into a wrapper holding `f_orig` and `f_mut`.
  2. On each call, `copy.deepcopy` the args and `self`, run `f_orig`, snapshot (return value, args, self), restore from the copy, run `f_mut`, and compare.
  3. Continue with the original result. If every call during t compared equal, t's run is identical to the mutant's.
- **Requirements for soundness:**
  - `f` and its callees write only to args/`self`/return. Any global, class attribute, memo-cache or I/O write breaks this unless it is also snapshotted. sqlglot has caches (e.g. `_hash`, tries, dialect registries) that would need care.
  - The comparison must be identity-aware for aliasing (shared subtrees, `parent` back-pointers in sqlglot ASTs).
  - `deepcopy` must be faithful.
  - Hash- and `id()`-dependent behaviour must be identical.
- **Cost:** about 2× per call of f plus deepcopy and compare. That makes it *more* expensive than running the test once under the mutant. Its only value is to *decide* the outcome without an oracle, and the test oracle already decides it at lower cost.
- **Conclusion:** for selection, convergence checking only pays when the expensive tail of the test can be skipped. Cases:
  - Skipping is possible only if, after f's last call in the recorded original trace, the global state is known equal. The original's state would have to be recorded, which is infeasible for full heaps.
  - Example: `node._hash = None` → `0`. Infection is certain (None vs 0). Propagation goes through every `__hash__`/`__eq__` reader, so the change can affect hash-based containers and, through hash-dependent iteration order, `set` ordering. An identical hash for all nodes keeps dict/set *membership* semantics, but changes `set` iteration order and performance. If any output depends on set iteration order, the outcome can change. Proving "no test observes it" needs either a reader-level profile ("was `_hash` read while caching was intended, and did a hash-dependent order reach output?") or running the test.
  - Example: `x or []` → `x and []`. Infected for nearly every evaluation (see Q2). Whether it propagates depends on the callers, so weak or expression-level analysis cannot prune it soundly. Only state comparison at the containing function's return, or at the caller's use, can.
- **Practical "decide early" alternative (sound in one direction only).** Running a test early under the mutant and observing a *failure* is decisive. Observing a pass requires a full run. With costs of 1.7× (own run) vs 1× (CI), running a heavy test speculatively never beats selecting it, unless the run is shared (e.g. one run covering several candidate patches, which does not apply here).

### Gaps
- No Python implementation of fork-based split-stream or AccMut-style execution for real-size projects was found. The execution-taints prototype was evaluated only on 15–42 LOC programs.
- MuVM (Tokumoto et al., referenced by AccMut as the C split-stream implementation) was not retrieved. Details and numbers are uncited.
- No source was found on deep-state comparison cost in CPython (deepcopy / structural-equality cost on sqlglot ASTs). It would need measurement.

---

## Q4. How much execution is saved in practice, and how often does infection fail to propagate?

### Takeaway
- Infection-plus-expression-propagation prepasses remove about 25–35% of covered (test, mutant) executions and about 40% of mutation-analysis time (Java/Major).
- Fork- and state-equivalence approaches give 2.5× over split-stream and about 9× over mutant schemata (C).
- Python merge-back reduced executed statements by 16.7× on toy programs.
- Failed error propagation (infection that never reaches the oracle) is common: from about 10–16% in GI mutants up to "only 35% propagate" in some Java projects. It is lower at unit level, and real faults at unit level show negligible FEP.

### Cited Findings
- **Major (Java, 14 programs).**
  - Mutation-analysis time cut by 40% on average vs mutation coverage.
  - Restricting to state infection alone cut time by about 20%.
  - Propagation is "slightly more effective than partitioning".

  — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf); [abstract page](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014-abstract.html)
- **AccMut** is on average 2.56× faster than split-stream and 8.95× faster than mutant schemata. Split-stream is 3.49× faster than schemata, and schemata is 9.62× faster than plain mutation analysis on two subjects. Total time: 1h10m (AccMut) vs 2h59m (split-stream) vs 10h28m (schemata). — [Wang et al. 2017](https://arxiv.org/abs/1702.06689)
- **WinMut** reports 5.57× or 9.52× over AccMut; the sources conflict. — [WinMut PDF](https://lsrcz.github.io/files/ASE21.pdf); [conference page](https://conf.researchr.org/details/ase-2021/ase-2021-papers/55/Faster-Mutation-Analysis-with-Fewer-Processes-and-Smaller-Overheads)
- **Execution taints (Python)** averaged 16.7× fewer executed statements than traditional analysis (T × 0.06), vs 1.47× (T × 0.68) for the equivalence-modulo-state approach. This was measured in Python VM line executions, not wall-clock, because the prototype's taint library overhead is large. — [Gopinath & Görz 2024](https://arxiv.org/abs/2403.01146)
- **Ripples of a Mutation (Du, Palepu, Jones, ICSE 2024).** Over 1.1M mutated test runs from more than 43,000 mutations. "Propagation is frequently detected once infection occurs", but a propagated infection does not always cause a test failure, and many surviving mutants could have been killed by observing undetected propagated infections. — [spideruci publication page](https://spideruci.org/publication/du-ripple-2024/); [DOI 10.1145/3597503.3639179](https://doi.org/10.1145/3597503.3639179)
- **Failed disruption propagation in genetic improvement.** About 10% of mutants in one benchmark, and 12–16% in a later version, never reached output; this is attributed to information loss on long paths. — [Langdon & Clark, ASE journal 2024](https://link.springer.com/article/10.1007/s10515-024-00475-4)
- **Information-theoretic FEP.** Androutsopoulos, Clark, Dan, Hierons & Harman (ICSE 2014) found that squeeziness / conditional entropy correlates about 0.95 with FEP probability. A search snippet claimed "60% of tests that led to a corrupted state did not produce a failure", but its context is unverified (PDF returned 403). — [ICSE 2014 bibtex](https://bibtex.github.io/ICSE-2014-AndroutsopoulosCDHH.html); [UCL PDF](https://discovery-pp.ucl.ac.uk/id/eprint/1429464/1/icse_sq_rob.pdf)
- **Real faults (Defects4J, 386 bugs).** FEP is "negligible" at unit level and "increases substantially" with system-level inputs. — [Jahangirova, Clark, Harman, Tonella, arXiv 2011.10787](https://arxiv.org/abs/2011.10787)

### Inferences
- For sqlglot, heavy end-to-end tests (TPC-DS executor, parser stress) are "system-level". Per Jahangirova et al. and Langdon & Clark, these are where infected-but-not-failing (FEP) is most common, and exactly where weak mutation cannot prove anything.
- The 40% Major figure comes mostly from relational and arithmetic mutants with locally visible infection conditions. Value-context `or`/`and` and attribute-constant edits will see much smaller gains, because infection is nearly unconditional.
- Expected marginal value of per-test (vs suite-wide) infection profiles: Just's Table 4 shows 18–27% of covered (test, mutant) pairs are non-infecting per test. For heavy tests this proportion matters, because removing even one 29 s test from a selection can be worth more than the rest of the analysis.

### Gaps
- Exact Ripples breakdown (infection → propagation → failure rates per operator) was not retrieved; the full paper is needed.
- No study measuring infection or propagation rates on Python codebases was found.

---

## Q5. Implementability in Python within about 10–15 hours, and soundness pitfalls

### Takeaway
Implementable in the budget and sound:
- per-test alternative-operator outcome vectors at comparisons and boolean operators;
- truthiness pairs for `and`/`or` in boolean contexts, with speculative evaluation only of syntactically pure short-circuited operands;
- branch-level propagation.

All are recorded once on the pinned commit via AST instrumentation (more robust than `sys.monitoring` for expression values). Not realistic in the budget: AccMut-style forking or function-return state comparison with deep, identity-aware heap equality and side-effect tracking. Soundness pitfalls dominate: side effects and exceptions in alternative operators, aliasing vs equality, hash/`id`/set-order dependence, `PYTHONHASHSEED`, and caches.

### Cited Findings
- **Pitfall: side effects must be identical** or the analysis must assume infection. Purity must be proven, not guessed: Major's getter/hashCode heuristic is a known weakness. — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Pitfall: short-circuit operands** must be evaluated at most once, in original order. — [Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Pitfall: external resources and threads** break fork-based approaches. — [Wang et al. 2017](https://arxiv.org/abs/1702.06689); [Gopinath & Görz 2024](https://arxiv.org/abs/2403.01146)
- **Pitfall: conservative equivalence.** Use "equal ⇒ equivalent", never "different ⇒ different". — [Wang et al. 2017](https://arxiv.org/abs/1702.06689)
- **Feasibility of Python AST meta-mutants plus proxy-object taints** is demonstrated, but with high overhead and only `int`/`float` taints. — [Gopinath & Görz 2024](https://arxiv.org/abs/2403.01146)
- `sys.monitoring` is low-overhead for line and branch events but does not expose expression operand values. — [PEP 669](https://peps.python.org/pep-0669/)

### Inferences
Concrete plan within about 10–15 hours, all pinned-commit offline work:

1. **About 3 h: AST instrumentation pass.** For every `Compare`, `BoolOp`, and `if`/`while` test in sqlglot source, rewrite the node to call a recorder that:
   - evaluates operands once, in original order, preserving short-circuiting;
   - computes the alternative-operator outcome vector, catching exceptions per alternative;
   - records (current test id, site id, vector) into a per-process set;
   - returns the original value unchanged.

   Use a pytest fixture or plugin hook to set the current test id.
2. **About 2 h: record the full suite once.** Expect a 3–10× slowdown on instrumented runs; offline time is not scored, presumably. Store per (site, alt-op) a 1620-bit bitset of infecting tests. Store per site a "context" tag (boolean vs value) and an "overflow/unknown" flag.
3. **About 2 h: at scoring time,** map the patch's edited node to site id and alt-op. Select = covering tests ∩ (infecting-bitset ∪ unknown-bitset), falling back to plain coverage if the node cannot be mapped exactly. For BoolOps in value context, treat everything as infected unless the result is consumed only in a truthiness context.
4. **About 2 h: validation.** Generate the contest-style mutations yourself (not as a lookup table, only to test soundness). Run the full suite for each and check that no failing test is outside the selection. Any miss reveals a pitfall.

Soundness pitfalls specific to Python and sqlglot:

- **`is` vs `==` swaps:** record both actually-evaluated results. `x is None` vs `x == None` differ for objects overloading `__eq__`, and sqlglot builder methods or `Expression.__eq__` semantics must be checked.
- **`bool` vs `int`:** `True == 1`, `hash(True) == hash(1)`, `True is 1` is False. Use type-aware comparison of outcomes. Recording outcome *booleans* rather than values avoids this.
- **Exceptions:** `<` on None raises TypeError where `==` does not. An exception is an infected outcome.
- **Identity and aliasing:** `x or []` vs `x and []` with `x == []` gives equal values but different identity. Fresh-object constants (`[]`, `{}`, `set()`) may be mutated downstream, so compare by `is` for mutable results, or treat as infected.
- **Hash- and order-dependence:** edits to `__hash__`-related fields (e.g. `_hash`), or to anything feeding `set`/`frozenset` iteration, can change iteration order and thus output order without changing equality. With string hashing randomized per process (`PYTHONHASHSEED`), the recorded profile must be taken under the same hash seed the scorer uses, or such sites must be marked unknown.
- **Caches and memoization:** a mutant may differ only on a cache-miss path that the recording run never exercised because the cache was already warm. Test order and module-level caches can make per-test profiles order-dependent. Record with the same test order and process layout as scoring (xdist workers), or disable caches during recording.
- **Nondeterministic tests** (time, random, dict-order from external data): profiles from one run may not hold in another. Mark them unknown, or record across two or more runs and take the union.
- **Instrumentation-induced change:** evaluating `__lt__` etc. on user objects at record time may itself have side effects (lazy properties, logging). Restrict alternative evaluation to built-in operand types (`int`, `str`, `float`, `None`, `bool`, `tuple`), and mark the rest unknown unless the class's dunder is known pure from source.
- **Class-level dict and constant entries, and SQL fixture edits:** these are data, not operators. The analogous sound check is "was this key/entry ever read by test t" (dict `__getitem__` / `get` tracing on the specific key). For fixture files: "was this line or statement parsed by test t".

### Gaps
- No published measurement of AST-instrumentation slowdown for expression-value recording in CPython was found. The 3–10× figure is an estimate.
- No source on sqlglot-specific `__eq__`/`__hash__` semantics was consulted. Check the pinned source (`sqlglot/expressions.py`) for whether `__eq__` depends on `_hash`; if it does, `_hash` edits affect equality, not just performance.
- Firm-mutation definitions (Woodward & Halewood 1988) and Howden's original weak-mutation component definitions were not retrieved.
