# Prove non-infection per test, then stop

Two techniques are worth building in 10–15 hours. Both soundly cut selection below what you have now, and both work from data recorded offline. Neither runs tests at scoring time. The first is **per-test weak-mutation infection profiles**, the state-infection prepass from Just, Ernst & Fraser (ISSTA 2014). It extends your suite-wide comparison profiles to individual tests, to `is`/`==`, `and`/`or` and arithmetic sites, and to branch-level propagation. This is the only published, sound lever against waste (a), heavy hot-path tests that execute an edit without being changed by it. The second is **key-level read tracking on class containers and on the tries derived from them**, with every bulk or native use counted as "read all keys". This is the field-level reasoning from FineRTS (ISSTA 2023) taken down to dictionary keys, and it targets waste (b).

Almost everything else in the literature fails your constraints. Checked coverage and dynamic slicing are unsound as filters: implicit exception checks account for about 45% of mutant kills. AccMut, WinMut and split-stream speedups come from amortizing one run over many mutants, and you have one patch. Carving and function-return differencing are sound only with complete heap capture, and they cost more than the 1.7× penalty they are meant to avoid. These findings match your own measurement that runtime verification gains about 1.5%. For reachability-based safe test selection you are already past the published frontier. Waste (c), behaviour changes no test checks, has no cheap sound remedy, and you should accept it as a floor.

## Safe RTS research stops at the granularity you already have

Published safe RTS has improved precision in four ways: finer dependencies, hybrid file/method fallback, semantic change classification, and atomic-change impact analysis. You already cover all four.

**Statement and edge granularity.** Rothermel and Harrold's CFG-edge algorithm is "at least as precise as other safe RTS algorithms". It is safe only under controlled regression testing, meaning deterministic tests in a fixed environment ([Rothermel & Harrold, TOSEM 1997](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/p173-rothermel.pdf)). Your statement-level coverage is already at that level.

**Coarser modern tools.** Ekstazi works at class level and found that class-level selection beat method-level end to end, because finer analysis cost more than its precision saved ([Legunsen et al., FSE 2016](https://mir.cs.illinois.edu/~marinov/publications/LegunsenETAL16StaticRTS.pdf)). FineRTS is the largest recent safe gain: **41.7% fewer tests than Ekstazi, with no loss of safety**, from reasoning about field, method and class semantics-modifying changes. That 41.7% is measured against a class-level baseline ([Liu et al., ISSTA 2023](https://par.nsf.gov/servlets/purl/10421200)).

**Python tools.** The only dedicated Python study is NameRTS. It works at name and function level, skips 69.9% of test files, and is safe on 99.6% of commits. Its two misses came from shared cache state and a callback protocol ([NameRTS, arXiv 2605.25356](https://arxiv.org/html/2605.25356v1)). pytest-testmon fingerprints coverage.py blocks ([testmon](https://testmon.org/blog/determining-affected-tests/)). Statement coverage plus attribute-read maps is finer than both.

**Semantic no-op filters.** Your AST no-op filter plays the role of trivial compiler equivalence, which soundly catches about 30% of equivalent mutants in C and about half in Java ([Papadakis et al., ICSE 2015](https://orbilu.uni.lu/bitstream/10993/20289/1/ICSE15.pdf); [Kintis et al., TSE](https://orbilu.uni.lu/bitstream/10993/31623/1/07882714.pdf)). Your attribute-read narrowing is FineRTS's F7 rule, "modify field initialization → method-level readers".

**Dynamic change-impact analysis.** Execute-After, PathImpact and CoverageImpact gain nothing at the test level. Execute-After is proven identical to PathImpact and is safe because "no method that is not in the impact set ... can be affected". However, a test is impacted only if it ran the changed method, so the selected tests are exactly those from function coverage ([Apiwattanapong, Orso & Harrold, ICSE 2005](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/p432-apiwattanapong.pdf)).

**Data-flow RTS.** The classic data-flow selectors are not designed to be safe, and in comparative studies they occasionally missed fault-revealing tests ([Graves et al., TOSEM 2001](https://www.cs.umd.edu/users/aporter/Docs/p184-graves.pdf)).

None of these papers asks the question that matters for your remaining waste: whether the changed code, once executed, produces a different value. That question belongs to mutation analysis.

Implementation gaps make "safe" tools unsafe in practice. RTSCheck found **27 bugs across Clover, Ekstazi and STARTS, at least six per tool** ([Zhu et al., ICSE 2019](https://cs.cornell.edu/~legunsen/pubs/ZhuETAL19RTSCheck.pdf)). At 300 s per miss, plan for a soundness-validation harness, not just a new technique.

## Per-test infection profiles are the only sound lever on hot-path waste

The RIP model (reach, infect, propagate) gives a ladder of sound proofs that "test t cannot fail". Each rung is stronger than the one before:

1. **Not reached**: plain coverage.
2. **Reached but never infected**: weak mutation. No recorded evaluation of the mutated expression gives a different value.
3. **Infected but the enclosing top-level expression is unchanged**: Just's propagation check.
4. **Identical post-state at function return**: firm mutation, or AccMut's "equivalence modulo states".

Just et al. define a mutant as "t-equivalent" when test t cannot detect it. They show the propagating ⊆ infected ⊆ covered sets "can be soundly approximated" from one instrumented run of the **unmutated** program, partitioned **per test, not per suite** ([Just, Ernst & Fraser, ISSTA 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)).

**Published gains.** Infection alone finds **3–42% of covered mutants test-equivalent for every test**. Per test, only 73–82% of (test, covered mutant) executions actually infect. Expression-level propagation removes another 12%, and partitioning makes the totals larger still. Mutation-analysis time fell **40% on average across 14 Java programs** ([Just et al. 2014](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)). The companion technical report measured a 26% runtime cut from infection alone. Its preprocessing cost was "several orders of magnitude smaller than the total runtime" ([arXiv 1303.2784](https://arxiv.org/pdf/1303.2784)).

Your suite-wide comparison profile is rung 2 applied to the whole suite. It proves an edit is a no-op only when *no* test infects it. The per-test version keeps the infecting tests and drops the covering tests that never infect. That distinction matters most for the 21 s TPC-DS and 29 s parser-stress tests. One avoided heavy test outweighs the whole 1.5% you measured from runtime verification.

**What to record.** Rewrite sqlglot's `Compare`, `BoolOp`, `BinOp`, `UnaryOp(not)` and `if`/`while` test nodes in the AST so each calls a recorder. sys.monitoring cannot do this job because it exposes no operand values ([sys.monitoring docs](https://docs.python.org/3.13/library/sys.monitoring.html)). The recorder evaluates each operand once, in the original order, keeping short-circuiting, which is Just's `eval(id, sharedvar, b)` discipline. It computes the outcome of every alternative operator on those operands and stores the deduplicated outcome vector per (test, site), with an overflow flag that means "assume infected".

Four refinements matter most:

- **Boolean contexts.** For `and`/`or` in an `if`, `while`, `assert` or comprehension filter, store `(bool(a), bool(b) | UNEVALUATED)` pairs. Only truthiness matters there.
- **Compound conditions.** When a comparison is one operand of an `if` condition, record the outcome of the whole condition. If flipping the operator never changes the branch taken, the executed path is identical. This is Just's top-level-expression propagation applied to branches, and it is sound at negligible extra cost.
- **`is`/`==` swaps.** Record the pair `(a is b, a == b)` actually evaluated. If the two always agree, the swap is a no-op for that test.
- **Constant tweaks.** These always infect at the constant itself. Apply the check at the constant's single, pure consumer (`x > K`, `K in d`), or fall back to coverage.

**Soundness assumptions.** The guarantee is "every dynamic evaluation in t yields the same result, so the execution is identical". It holds only under these conditions:

- The mutation does not change side effects. Just et al. insist this be *proven*, and their getter-is-pure heuristic is a known gap.
- The test is deterministic. Pin `PYTHONHASHSEED` to the scorer's value, and record with the scorer's test order and xdist layout so that warm caches match.
- Alternative operators are evaluated only on built-in operand types. For any other type, mark the site unknown, because calling a user `__eq__` or `__lt__` can have side effects or raise.
- A short-circuited operand that the original never evaluated, but the mutant would, counts as infection unless it is syntactically pure. An attribute load is not pure in Python.
- An alternative that raises counts as an infected outcome.

**Where this does not help.** Constant changes and True/False flips always infect when executed, so rung 2 gives nothing for them. Value-context `x or []` → `x and []` infects almost every evaluation, and pruning it needs propagation through callers. Heavy end-to-end tests are also where infection is most likely: they feed the most diverse inputs. Real-fault data shows failed error propagation is negligible at unit level but "increases substantially" with system-level inputs ([Jahangirova et al., arXiv 2011.10787](https://arxiv.org/abs/2011.10787)). So the heavy tests are often infected-but-passing, which rungs 2–3 cannot prove.

**Measure before building.** Before writing the full system, spend about an hour on a gate experiment. Instrument only `Compare` sites and run the three heavy tests. Then count the fraction of (site, alternative operator) pairs they cover but never infect. If that fraction is near zero, stop.

**Build cost.** About 3 h for the instrumentation pass, 1–2 h for the recording run (an assumed 3–10× offline slowdown that has not been measured), 2 h for scoring integration, and 2 h for validation against self-generated mutants. That is **7–9 h in total**.

**Lookup-table rule.** Store raw outcome vectors per (test, site) and evaluate the actual edit's semantic condition at scoring time. Do not store precomputed (site, alternative operator) → test bitsets. Those are logically equivalent, but they look like the banned edit-to-test tables.

## Key-level reads plus trie diffs resolve single dict-entry edits

For waste (b), the sound rule is FineRTS's field-to-readers narrowing applied at key granularity. A test is selected if it read the changed key, probed it and **missed** (which matters for added or renamed keys), or touched the container in bulk ([FineRTS](https://par.nsf.gov/servlets/purl/10421200)). NameRTS shows which Python dynamic features a finer read map must cover: `getattr` reflection, dunder names and registries ([NameRTS](https://arxiv.org/html/2605.25356v1)).

**Use AST rewriting, not a dict subclass.** C-level dict APIs bypass Python-level `__getitem__` overrides on subclasses ([python-dev thread](https://mail.python.org/archives/list/python-dev@python.org/thread/HZKQUQ5GYZQNRDBBIQ3DEJS5QVWJA3OI/?sort=date)). A local probe on CPython 3.13.7 confirmed this. A subclass hook saw `d[k]`, `.get`, `in` and `format_map`. It saw nothing for `f(**d)`, `dict(d)`, `.copy()`, `update`, `|`, `json.dumps`, `.items()`, `.values()` or `sorted(d)`. So rewrite the read sites (`X.ATTR[k]`, `.get(k)`, `k in X.ATTR`). Treat every other use as an escape that reads all keys: iteration, views, `len`, copying, `**`, and passing the dict to an unrewritten or native callee.

**Escapes are the source of waste (b), and they can be narrowed.** sqlglot's tokenizer metaclass builds `_KEYWORD_TRIE` from `KEYWORDS` and related containers, and `_Dialect.__new__` builds `TIME_TRIE` from `TIME_MAPPING`. Both are whole-dict reads at import time, so every test depends on all keys. The fix applies the same logic as Bazel's input-keyed caching ([Bazel test encyclopedia](https://bazel.build/reference/test-encyclopedia)):

1. Treat each derived trie or set as its own container and diff it against the pinned build after importing the patched code. You already have this post-import fingerprint diff.
2. Instrument the trie walk to record, per test, the trie nodes it visited.
3. A changed entry affects a test only if the test visited a node whose children differ.

Keep three cautions in mind:

- Dialect subclasses merge base dicts with `{**Base.X, ...}`, so diff every class object separately.
- A value that is a callable, as in `FUNCTIONS` or `SHOW_PARSERS`, matters only if its key was hit.
- If the optional Rust tokenizer (`sqlglotrs`) is active in the pinned environment, settings that enter it are a native escape and count as "all keys". Check `USE_RS_TOKENIZER` before estimating gains.

This is roughly as much engineering as your existing class-attribute tracker: **about 4–6 h**, with small runtime overhead because only container read sites are instrumented. No published Python key-level RTS exists, so the size of the gain is unmeasured.

## Slicing, carving and shared execution fail on soundness or cost

**Checked coverage and assertion-based selection are unsound.** Checked coverage is the dynamic slice from assertions, and it averages **43% of statements against 67% for statement coverage**. That gap looks like the answer to waste (c). It is not: in the same study, **32–65% of detected mutants (45% on average) were killed by implicit checks**, mostly runtime exceptions. Suites with every assert removed still detected 54% of what the full suites detected ([Schuler & Zeller, ICST 2011](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf)). In Python almost every bytecode can raise, so a sound exception-aware slice would include nearly every executed statement. Dynamic slices also miss omission dependences, the paths a flipped predicate would newly take. Fixing that needs relevant slicing with static potential-dependence edges ([Zhang et al., PLDI 2007](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/pldi07.pdf)). JavaSlicer took **10 minutes to 2 hours per project** to trace and slice, and no production Python slicer exists. Gu and Mesbah's assertion-level selection reports a 63% time cut but makes no safety claim ([arXiv 2403.16001](https://arxiv.org/abs/2403.16001)).

**Carved differential unit tests are sound only with complete state capture.** Elbaum et al. carve a unit's prestate during system tests and replay it on the new version. They report order-of-magnitude efficiency gains, but they deliberately use reachability-bounded projections and return-only differencing that can miss faults ([Elbaum et al., TSE 2009](https://www.cs.uoregon.edu/events/icse2009/specialSessions/Carving%20and%20Replaying%20Differential%20Unit%20Test%20Cases%20from%20System%20Test%20Cases.pdf)). A sound version must capture the complete read set of the *patched* function: arguments, `self`, globals, class tables and caches. It must also compare the complete write set, including identity, parent pointers, exceptions and captured output. sqlglot's hot parser and generator helpers run millions of times inside the heavy tests. Firm mutation at function return costs about 2× per call plus a deepcopy, which is more than running the test.

**Shared-execution speedups do not transfer to a single patch.** AccMut is 2.56× faster than split-stream and WinMut is 5.57× faster than AccMut. Both gains come from sharing a prefix across about 12 variants per location and hundreds of thousands of mutants ([Wang et al., ISSTA 2017](https://arxiv.org/abs/1702.06689); [WinMut, ASE 2021](https://lsrcz.github.io/files/ASE21.pdf)). With one patch and a recorded original, there is nothing to share.

**Other execution-based ideas save the wrong cost.**

- Variational execution runs **100–800× slower** than a single execution ([Wong et al., OOPSLA 2018](https://www.cs.cmu.edu/~ckaestne/pdf/oopsla18.pdf)).
- VMVM-style test virtualization ([Bell & Kaiser, ICSE 2014](https://github.com/Programming-Systems-Lab/vmvm)) and mutmut-style fork servers ([mutmut docs](https://mutmut.readthedocs.io)) remove startup cost, not test-body cost.
- Early termination after the changed function's last recorded call is sound by induction on the first divergence, but it pays only when that call comes early in the test.

This explains your measurements. A pass costs about 1.7× the scored time to observe, and you see it only after a full run. That is why verifying 57 TPC-DS queries costs about 70 s of CPU against 21.5 s to simply include the test, and why idealized warm verification gains only about 1.5%.

**Waste (c) is real but has no cheap sound remedy.** Pseudo-tested methods exist in all 21 Java projects studied ([Vera-Pérez et al., EMSE 2019](https://arxiv.org/abs/1807.05030)). About 10–16% of mutants never reach output in genetic-improvement benchmarks ([Langdon & Clark, 2024](https://link.springer.com/article/10.1007/s10515-024-00475-4)). Detecting either requires running the mutant, so this waste is a floor.

## Ranked shortlist for the remaining hours

| Rank | Build? | Technique | Waste | Sound under | Hours | Expected value |
|---|---|---|---|---|---|---|
| 1 | Yes, after a 1 h gate | Per-test infection profiles (Compare, `is`/`==`, BoolOp truthiness, BinOp) plus branch-level propagation | (a) | Determinism, pinned hash seed and order, built-in operand types only, side-effect-identical mutation | 7–9 | Highest if heavy tests leave many sites uninfected; zero for constant and True/False flips |
| 2 | Yes | Key-level reads with conservative escapes, plus derived-trie diff and trie-walk node tracking | (b) | All bulk or native uses count as "all keys"; misses recorded; per-class diff | 4–6 | Moderate; depends on the `sqlglotrs` escape |
| 3 | If time remains | Bytecode-equality (TCE-style) check alongside the AST no-op filter | no-op | Identical code objects | about 1 | Small but free |
| 4 | Yes, part of 1 and 2 | RTSCheck-style validation against self-generated mutants | all | n/a | 2 (included above) | Protects against 300 s misses |
| no | No | Checked coverage, assertion selection, dynamic or relevant slicing | (c) | Unsound (implicit checks, omissions) | weeks | Negative |
| no | No | Execute-After, PathImpact, CoverageImpact | (a) | Safe | 3+ | Equals function coverage |
| no | No | Carved replay, firm mutation at return | (a), (c) | Needs a complete heap read and write set | 10+ | Costs more than it saves |
| no | No | AccMut, split-stream, variational execution, CRIU, more runtime verification | (a) | Sound | 5+ | Amortization does not apply; you measured about 1.5% |
| no | No | Learned mutant-utility or ML RTS | any | Unsound ([Just et al., ISSTA 2017](https://homes.cs.washington.edu/~rjust/publ/customized_mutants_issta_2017.pdf)) | n/a | Banned and unsafe |

## Conclusion

The literature changes the question. You do not need to select more precisely by reachability, because that frontier is behind you. The open question is which sites the heavy tests execute without ever producing a different value, and only offline per-test value recording can answer it at zero scoring-time cost. The decisive unknown is empirical and cheap to settle: the uninfected fraction of the heavy tests' covered sites. Run that one-hour gate first, because it decides whether most of the budget goes to rank 1 or moves to rank 2.

Your own runtime-verification numbers anticipated the main negative result. Everything that proves "passes" by executing costs at least the run itself, and that includes slicing-free shared execution, carving and early termination. With a 300 s miss and a 1.7× own-run multiplier, the remaining sound gains can only come from proofs computed on the pinned commit. Behaviour changes that no test checks are the floor you should accept.
