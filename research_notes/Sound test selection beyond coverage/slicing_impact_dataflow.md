# Sound test selection beyond coverage: dynamic slicing, change-impact analysis, oracle-aware coverage, fine-grained data dependencies

Scope: whether slicing, oracle-aware coverage, dynamic change-impact analysis and fine-grained (field/key/value-level) dependency tracking can select fewer regression tests than statement coverage *without missing a failing test*, applied to sqlglot (about 1620 pytest tests, small generated mutations, +300 s per missed failing test).

## Q1. Which of these techniques guarantee "test outcome unchanged", and under what assumptions?

### Takeaway
None of them, run only on the *old* program, guarantees "outcome unchanged" for an arbitrary edit. A plain dynamic slice from assertions is unsound for two reasons. First, tests also fail through implicit checks (exceptions, timeouts). Second, mutations flip branches, and a slice recorded on the old run never contains the dependences of the path that did not execute ("omission" dependences). To make it sound you need three things: (1) the slicing criterion is *every* outcome-determining event (assertions plus every operation that could raise, plus loop and termination conditions); (2) relevant-slicing "potential dependences" for branches not taken; (3) deterministic, reflection-free execution with no dependence flow through untraced C code. Execute-After and PathImpact are safe, but at the *method-impact* level. For test selection they cannot beat "the test executed the changed method", which is function coverage.

### Cited Findings
**Dynamic slicing and relevant slicing**
- A dynamic slice is computed from a trace for input I. It is the transitive closure of the data and control dependences of the variables used at the o-th occurrence of statement s. It excludes code not exercised by the run (in their example the `else` branch is not executed, so it is not in the slice) — [Schuler & Zeller, ICST 2011 (PDF)](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf)
- Schuler & Zeller name the soundness hole that matters for test selection. Take a flag `inSaneState` that triggers an exception when it is false. "Only computations that lead to the variable being set to false can be on a dynamic slice, and computations that lead to the variable being set to true will never be on a dynamic slice. Such problems are inherent to dynamic slicing, and would best be addressed by computing static dependencies to branches not taken." — [Schuler & Zeller ICST 2011](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf)
- Dynamic slices miss faults caused by *execution omission*, where a statement that should have run did not. Relevant slicing (Gyimóthy, Beszédes & Forgács 1999) handles this by adding static *potential dependence* edges to the dynamic dependence graph. Potential dependence is conservative, so relevant slices can be larger than needed. Zhang, Tallam, Gupta & Gupta (PLDI 2007) propose a purely dynamic alternative: implicit dependences detected by predicate switching — [Zhang et al., PLDI 2007 (PDF)](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/pldi07.pdf); [Gyimóthy et al. 1999 abstract](https://rgai.inf.u-szeged.hu/node/311); [citation record, DOI 10.1145/318774.319248](https://www.sed.inf.u-szeged.hu/node/641)
- Slice containment hierarchy: Static ⊇ Relevant ⊇ Full dynamic ⊇ Data-only dynamic — [Zhang, Gupta et al., ESE 2006 (PDF)](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/ESE06.pdf)
- Zhang, Gupta & Zhang (ICSE 2003) give three precise dynamic slicing algorithms: FP (full preprocessing), NP (no preprocessing) and LP (limited preprocessing). LP is the practical one. Precise slices can be orders of magnitude smaller than imprecise dynamic slices — [ICSE 2003 (PDF)](https://www.cs.purdue.edu/homes/xyzhang/Comp/icse03.pdf); [bibtex](https://bibtex.github.io/ICSE-2003-ZhangGZ.html)
- An overview describes slicing-based data-flow test selection as "considered as a precise regression test selection technique but less safe". A separate paper notes that forward dynamic slicing can have low recall for dependencies in the analysed executions — [search summary of RTS overviews; e.g. ResearchGate "An Overview of Regression Testing"](https://www.researchgate.net/publication/321243328_An_Overview_of_Regression_Testing) (secondary source)

**Checked coverage and oracle-aware coverage**
- Checked coverage is "the dynamic slice of covered statements that actually influence an oracle". The checks (all JUnit `assert*` calls) are the slicing criteria, the slices are unioned, and the score is |slice| / |coverable statements|. The tool is JavaSlicer: bytecode instrumentation logs every definition and use plus every control jump, objects get unique IDs, and traces are SEQUITUR-compressed. The slicing algorithm is adapted from Wang & Roychoudhury — [Schuler & Zeller ICST 2011](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf); journal version [STVR 2013](https://www.st.cs.uni-saarland.de/publications/files/schuler-stvr-2013.pdf)
- **Direct evidence that assertion-only slicing is unsound for "test fails or not":** in the original test suites, 32–65% of detected mutants (45% on average) were detected by *implicit* checks (runtime exceptions, mostly NullPointerExceptions), not assertions. Test suites with *all asserts removed* still detected 54% of the mutants that the full suites detected, about 80% of them through implicit checks — [Schuler & Zeller ICST 2011, Table III](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf)
- Further holes they report:
  - Statements that cause an *expected* exception (`try: f(); fail()` / `except Expected: pass`) are not on any slice.
  - JNI/native code (`System.arraycopy`, reflection, `sun.misc.Unsafe`) drops dependences.
  - `String` was not instrumented.

  Each of these lowers checked coverage, which is unsafe if checked coverage is used as a filter — [ICST 2011 §IV](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf)
- Later work notes that checked coverage depends on expensive dynamic analysis, and proposes static approximations and MC/DC-masking extensions — [arXiv 2212.06118 survey of oracle-based adequacy metrics](https://arxiv.org/pdf/2212.06118); [arXiv 2510.03071 (state field coverage)](https://arxiv.org/pdf/2510.03071v1)

**Dynamic change-impact analysis (PathImpact, CoverageImpact, Execute-After)**
- **PathImpact** (Law & Rothermel) walks the whole method entry/return trace. The forward walk collects every method entered after the changed method X. The backward walk adds as many methods as there were unmatched returns, i.e. the methods that X returns into — [Apiwattanapong, Orso & Harrold ICSE 2005 (PDF)](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/p432-apiwattanapong.pdf)
- **CoverageImpact** (Orso, Apiwattanapong & Harrold, FSE 2003) keeps one bit per method per execution. It marks the methods covered by executions that traverse a changed method, then computes a *static forward slice* from the change restricted to the marked methods. It is less precise than PathImpact but orders of magnitude cheaper — [ICSE 2005](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/p432-apiwattanapong.pdf)
- **Execute-After / CollectEA**: X executes after Y if, in some run, any event of X follows the first event of Y. Only the first and last timestamps per method are kept (arrays F and L, O(n) space). The impact set is {X | L[X] ≥ F[Y] for a modified Y}. It is proven identical to PathImpact. Its safety argument is that "all entities that are executed after a changed entity are potentially affected", so the sets are safe: "no method that is not in the impact set for a change can be affected by that change". Multithreaded runs are handled conservatively — [ICSE 2005, Lemma 2 and §2.2](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/p432-apiwattanapong.pdf); [ICSE 2005 slides (EAT tool)](https://sites.cc.gatech.edu/fac/Alex.Orso/papers/term.orso.harrold.ICSE05.presentation.pdf)
- Static slicing–based impact analysis often marked more than 90% of the program as impacted — [ICSE 2005 intro](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/p432-apiwattanapong.pdf)
- The dissertation with the full EA treatment (statement-level extension and the EAT tool) is Apiwattanapong 2007, "Identifying Testing Requirements for Modified Software" (Georgia Tech) — [core.ac.uk PDF](https://core.ac.uk/download/4692684.pdf). A later variant adds a tunable cut-off to EA — [Beszédes et al. (PDF)](https://www.inf.u-szeged.hu/~gertom/Kutatas/BGF07.pdf)

**Data-flow regression test selection**
- Data-flow techniques (Harrold & Soffa 1988; Ostrand & Weyuker 1988; Taha et al. 1989) select tests that exercise def-use pairs affected by the change. "Most regression test selection techniques—minimization and dataflow techniques among them—are not designed to be safe." Safe techniques such as DejaVu (Rothermel & Harrold) must satisfy explicit safety conditions — [Graves et al., TOSEM 2001 (PDF)](https://www.cs.umd.edu/users/aporter/Docs/p184-graves.pdf)

**Differential carving (record a unit's inputs, replay against the new code)**
- Differential unit tests are built by capturing, during a system test run, the components that influence a target unit, then replaying the unit in that context on a new version. Carved tests "can be as effective as system test cases in terms of fault detection, but much more efficient" — [Elbaum et al. FSE 2006](https://researchr.org/publication/ElbaumCDD06); [TSE 2009 version](https://dblp1.uni-trier.de/rec/journals/tse/ElbaumCDJ09.html); [ICSE 2009 slides](https://www.cs.uoregon.edu/events/icse2009/specialSessions/Carving%20and%20Replaying%20Differential%20Unit%20Test%20Cases%20from%20System%20Test%20Cases.pdf)

### Inferences
- **What "outcome" means for a pytest test.** A test passes or fails depending on far more than the asserted values:
  - (i) the truth value of every `assert` / `assertEqual` and its operands;
  - (ii) whether *any* exception escapes, including from code whose result is never asserted;
  - (iii) expected-exception contexts: `pytest.raises` / `assertRaises` fail when the exception *stops* happening, an omission dependence;
  - (iv) termination: a mutated loop bound or recursion guard causes a hang or RecursionError;
  - (v) warnings-as-errors, `xfail(strict)`, skip conditions;
  - (vi) collection and parametrisation (a fixture file edit can change test IDs);
  - (vii) logging or output captured and compared (e.g. `assertLogs`).

  An oracle-aware filter is sound only if its slicing criterion covers all of these.
- **In Python, nearly every bytecode can raise.** Attribute load, subscript, call, arithmetic, `iter()` and comparison can all raise. Every executed operation is therefore an implicit check on the *type, shape and key-presence* of its operands. A strict, sound "exception slice" would include nearly every executed statement that touches a value, which erases most of checked coverage's advantage. Soundness is only recoverable for values whose every use is *exception-safe*, for example: the value flows only into string concatenation, into a dict as a value, or into a returned object that no assertion or predicate reads.
- **The omission problem is what bites under this patch model.** Operator flips, True/False flips and `is`/`==` swaps change predicate outcomes, so the new run takes paths the old run never did. Old-run dynamic slices cannot bound that. Two options:
  - Relevant slicing plus a static over-approximation of the untaken branch. For a not-taken branch, conservatively assume it can raise or alter anything the test later observes.
  - Treat every executed predicate whose value could be flipped by the edit as reaching the outcome. This collapses back to "the test executed the changed predicate", i.e. coverage.

  So slicing only helps for edits that do not reach any predicate, exception site or asserted output through data or control flow. Examples: values used only in error messages that are never raised in that test, `__repr__`, logging, comments, docstrings, dead stores, unused cache entries.
- **EA/PathImpact give no test-selection gain.** A test is impacted only if it executed the changed method, so its selection equals function-level coverage. These techniques shrink the *impacted-method set*, not the *test set*. Their value here is the cheap F/L timestamp trick, and the observation that "executed after" is the safe over-approximation that *data-dependence-based* impact analysis tries to beat.
- **Assumptions every sound refinement here needs:**
  - deterministic tests (no time, random, hash-seed or ordering effects; note `PYTHONHASHSEED` affects set iteration order);
  - no reflection or `eval` whose targets are not traced (e.g. `getattr(self, f"_parse_{name}")`, which sqlglot uses heavily);
  - no dependence flow through untraced C code (dict/str/re built-ins), or conservative summaries for it;
  - the same test-collection set;
  - no dependences on file I/O beyond the recorded files.
- **Differential carving is the only family here that checks "same behaviour" *on the new code*.** Done at scoring time it could soundly *deselect* a test when (1) the changed function is re-executed on every recorded call context of that test, (2) each call produces identical return values, side-effects and exceptions, and (3) the captured context is complete: arguments, `self` state, globals and class attributes read. Precondition (3) is hard in Python; in practice it means deep-copy snapshots or pickling. CPU cost is charged at scoring time.

### Gaps
- I could not retrieve the full texts of Agrawal, Horgan, Krishnaswamy et al., "Incremental regression testing" (ICSM 1993), which defines dynamic, relevant and approximate slice-based test selection, or of Law & Rothermel's PathImpact (ICSE 2003). Their claims above come from secondary descriptions in the ICSE 2005 EA paper.
- I found no paper that formally proves "a statement not in the relevant slice of any outcome event implies the test outcome is unchanged" for an arbitrary edit. Every safety proof I found (EA, DejaVu) is at method or edge granularity under "executed-after" or "edge-traversed" semantics.
- I found no source on "DiffTaint" or a named dynamic-taint-based change-impact tool. That search was not completed.

## Q2. Runtime and storage cost of recording the needed per-test information on about 1620 CPython tests. Is it feasible in 10–15 hours?

### Takeaway
Coverage-grade recording is cheap (sys.monitoring with DISABLE costs on the order of a microsecond per first hit). Full dynamic dependence tracing is one to several orders of magnitude more expensive: JavaSlicer needed between 10 minutes and 2 hours per project for trace plus slice. Python has no off-the-shelf production dynamic slicer. Building sound value-level dependence tracking in 10–15 hours is *not* realistic. *Targeted* key-level tracking of a handful of class-level dicts and tries at their Python read sites *is* feasible, provided every C-level escape of a dict is treated conservatively as "read all keys".

### Cited Findings
**Cost of tracing and slicing**
- JavaSlicer runtimes in the checked-coverage study (trace / slice / total):

  | Project | Trace | Slice | Total |
  |---|---|---|---|
  | ASPECTJ | 0:08:51 | 0:35:26 | 0:43:17 |
  | BARBECUE | 0:06:10 | 0:15:30 | 0:21:40 |
  | COMMONS | 0:32:07 | 3:40:37 | 1:12:44 (as printed; inconsistent with trace + slice) |
  | JAXEN | 0:24:21 | 0:37:18 | 1:01:39 |
  | JODA-TIME | 0:23:53 | 1:38:10 | 2:02:03 |
  | JTOPAS | 0:04:04 | 0:05:32 | 0:09:36 |
  | XSTREAM | 0:40:13 | 0:16:35 | 0:56:48 |

  Slicing usually took longer than tracing. Test classes were traced separately because slicing many small traces was faster than slicing one large trace. Mutation testing with Javalanche took between 0:06 and 20:18 h on the same subjects — [Schuler & Zeller ICST 2011, Table IV](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf)
- CollectEA (method first/last timestamps) overhead averaged about 13% on Jaba and about 110% on Siena. Its extra cost over CoverageImpact (one bit per method) was 3–7% on average. PathImpact traces are very large even compressed, while CollectEA needs two integers per method per execution — [ICSE 2005 §3](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/p432-apiwattanapong.pdf)

**CPython sys.monitoring (PEP 669)**
- A callback that returns `DISABLE` is not called again for that (code, offset) until `restart_events()`; the feature exists for coverage tools. Coverage.py disables line events after the first hit. Ned Batchelder measured an immediately-DISABLE-returning callback at about a microsecond. Branch coverage and per-test "contexts" prevent disabling after the first fire, which makes them more expensive — [PEP 669](https://peps.python.org/pep-0669/); [discuss.python.org PEP 669 thread](https://discuss.python.org/t/pep-669-low-impact-monitoring-for-cpython/13018/35); [branch-events thread](https://discuss.python.org/t/updating-sys-monitoring-how-branch-events-are-disabled/59527)
- Newer CPython docs list separate `BRANCH_LEFT` / `BRANCH_RIGHT` local events. One newer docs snapshot describes DISABLE semantics per code object (3.15-era change), so the semantics are version dependent — [CPython sys.monitoring docs snapshot](https://chromium.googlesource.com/external/github.com/python/cpython/+/fdec4df45ab69fc25019565992d95b26b4e37523/Doc/library/sys.monitoring.rst)

**Python dynamic-analysis frameworks**
- DynaPyt (Eghbali & Pradel, FSE 2022) is a general-purpose heavy-weight dynamic analysis framework for Python. It works by source instrumentation and has hooks for reads, writes, operators and branches — [GitHub](https://github.com/sola-st/DynaPyt); [FSE 2022 page](https://2022.esec-fse.org/details/fse-2022-research-papers/48/DynaPyt-A-Dynamic-Analysis-Framework-for-Python)
- A 2025 runtime-verification study reports DynaPyt's time overhead as much higher than PyMOP's, and much worse when instrumenting third-party libraries — [arXiv 2509.06324](https://arxiv.org/pdf/2509.06324)
- I found no authoritative overhead figure for DynaPyt itself. A related thesis reports "at most 7x" for its own dynamic linter — [Burk MSc thesis, Stuttgart](https://elib.uni-stuttgart.de/bitstream/11682/13282/1/MasterThesisFelixBurk.pdf)

**Taint tracking in Python**
- The Fuzzing Book's taint tracking uses `str` subclasses (`tstr` for a taint label, `ostr` for per-character origins) that wrap each str method. Stated limitations:
  - implicit (control) flows defeat it;
  - only strings and characters are tracked, so number conversions drop the taint;
  - "calls to internal C libraries do not propagate taints" (`''.join(...)` loses origins);
  - some string operations cannot be overridden, so every method must be wrapped by hand.

  The chapter does not discuss runtime overhead — [Fuzzing Book, "Tracking Information Flow"](https://www.fuzzingbook.org/html/InformationFlow.html)

**C fast paths bypass dict-subclass overrides**
- C-level dict APIs (`PyDict_GetItem` etc.) operate directly on dict storage and skip Python-level `__getitem__` overrides on subclasses. This is documented behaviour; CPython developers advise using the concrete API only for exact dicts, and bpo-10977 records it. Examples: `__builtins__` dict subclasses are ignored by import lookup ([issue44643](https://www.python.org/pipermail/new-bugs-announce/2021-July/043409.html)), and a dict subclass used as `__dict__` breaks lookups ([bpo msg60907](https://bugs.python.org/msg60907)) — [python-dev thread](https://mail.python.org/archives/list/python-dev@python.org/thread/HZKQUQ5GYZQNRDBBIQ3DEJS5QVWJA3OI/?sort=date); [bpo-10977 mention](https://mail.python.org/pipermail/python-dev/2011-November/114346.html)
- Dict subclasses are also slower, because slot wrappers look `__getitem__` up through the MRO — [issue44921](https://bugs.python.org/issue44921)

### Inferences
- **Local probe (CPython 3.13.7, this machine; script at `C:\Users\hp\AppData\Local\Temp\claude\359d582dcc2c9078\f6d85f54-b441-4a77-a0e5-9bd0bdebf8e9\scratchpad\dictprobe.py`).** The probe used a `dict` subclass overriding `__getitem__`, `get` and `__contains__`.
  - *Hooks seen:* `d[k]`, `d.get(k)`, `k in d` and `'{a}'.format_map(d)`.
  - *Hooks NOT seen (silent reads of keys):* `f(**d)`, `dict(d)`, `d.copy()`, `{}.update(d)`, `{} | d`, `json.dumps(d)`, `list(d.items())`, `list(d.values())`, `sorted(d)`.

  A proxy or subclass key tracker is therefore **unsound** unless every bulk operation (iteration, copy, `**` unpack, `update`, `|`, passing into C) counts as "read all keys". Results also become plain `dict`s, so key-level tracking ends there. Not tested: whether overriding `__iter__` / `keys` forces `PyDict_Merge` to fall back to the slow path.
- **Practical sound design for waste category (b), single-dict-entry edits.**
  1. At scoring time, import the patched module and diff every class-level container *and every derived structure built from it at class creation*. In sqlglot, metaclasses build tries and sets from the dicts (keyword tries, `SHOW_TRIE`, etc.); this should be checked in the pinned source. The diff yields a set of changed *keys* (added, removed, value changed) per container.
  2. At precompute time, record per test the keys it *looked up*, including **misses** (absent keys). A key that is newly added or renamed is relevant to tests that probed it and got a miss.
  3. Record lookups by AST-rewriting the Python read sites (`X.ATTR[k]`, `X.ATTR.get(k)`, `k in X.ATTR`, and trie walks like `in_trie(trie, key)`), not by subclassing the dict. Every other use of the container is an "escape" that marks all keys as read: iteration, `len`, passing it to a function not rewritten, `**`, copying, building a derived structure.
  4. A test is selected if it read a changed key or hit an escape for that container.

  This is the access-path / field-level refinement of Ekstazi-style dependencies, and it is sound under the assumptions above. It fails silently if the data flows into native code, which leads to the next point.
- **Possible native-code hole in sqlglot.** sqlglot's optional Rust tokenizer (`sqlglotrs`) receives tokenizer settings copied from the class dicts. If it is enabled at the pinned commit, Python-level read tracking cannot see per-key reads inside it, so escape-to-native must count as "all keys". This is inferred from general knowledge of sqlglot; verify `USE_RS_TOKENIZER` / sqlglotrs presence in the pinned environment.
- **Feasibility estimate (not measured).**
  - Key-level read tracking on a few dozen class containers with AST rewriting is about the same engineering as the existing class-attribute read tracker. Its runtime overhead is small, because only container read sites are instrumented.
  - Full per-test dynamic dependence graphs over sqlglot need instruction-level events. sys.monitoring `INSTRUCTION` events are not disabled after the first hit, so the cost would be similar to `sys.settrace` with opcode tracing; slowdowns of 10–100x+ are typical for pure-Python opcode tracers (folklore, not sourced). On top of that come per-test graphs with millions of nodes.
  - Even if the recording run fits, writing a correct Python slicer that models attributes, closures, generators, exceptions, `getattr`-dispatch and C built-ins is a multi-week effort, not 10–15 hours. A mistake in it costs 300 s per missed failing test.

### Gaps
- No published overhead numbers for a CPython dynamic slicer or taint tracker run over a whole test suite were found. Candidate tools named in the brief, such as "taint-python" and "pyt" (pyt is a *static* taint analyser for web apps), were not investigated.
- The Zhang & Gupta TOPLAS 2005 cost figures (trace sizes in GB, slicing times) were not retrieved.

## Q3. Empirical numbers: how much smaller are slice-based or data-flow-based selections than coverage-based ones?

### Takeaway
The evidence is thin and old. Checked coverage marks on average 43% of statements versus 67% for statement coverage, so roughly one third of covered statements are not on any assertion slice, but that figure ignores implicit checks and is unsound as a filter. Data-flow test selection gave suite sizes similar to the safe edge-based DejaVu on the Siemens programs and occasionally missed faults. EA is as precise as PathImpact and more precise than CoverageImpact for impacted *methods*, with no test-level gain. No study I found reports a *safe* slice-based selector that selects substantially fewer tests than coverage-based selection on real suites.

### Cited Findings
- **Checked vs statement coverage, per project:**

  | Project | Checked coverage | Statement coverage | Mutation score |
  |---|---|---|---|
  | ASPECTJ | 13% | 38% | 63% |
  | BARBECUE | 19% | 32% | 66% |
  | COMMONS | 62% | 88% | 86% |
  | JAXEN | 55% | 78% | 68% |
  | JODA-TIME | 47% | 71% | 83% |
  | JTOPAS | 65% | 83% | 73% |
  | XSTREAM | 40% | 77% | 87% |
  | **Average** | **43%** | **67%** | **75%** |

  The average gap is 24 points; XSTREAM's 37-point gap is partly a tracer artefact (`Unsafe`, so lost dependences). Adding one non-null assertion to a parse-only JAXEN test raised its checked coverage from 0% to 65%, while its statement coverage was 83% — [Schuler & Zeller ICST 2011, Table II](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf)
- **Graves et al. (Siemens programs, `space`, `player`):**
  - The safe technique (DejaVu) "always had 100% effectiveness, but its reduced test suite sizes vary widely (from 0% to 100%). Dataflow shows very similar performance, but, since it is not safe, it can fail to select some fault detecting test cases."
  - Minimization chose exactly one test in 84% of cases and found a median 16% of the faults that retest-all found.
  - Random-25% had a median effectiveness of 88%.

  — [Graves et al., TOSEM 2001](https://www.cs.umd.edu/users/aporter/Docs/p184-graves.pdf)
- DejaVu discarded on average 45% of tests on 100–500-line programs and 95% on a 50 KLOC system. TestTube (Rosenblum & Weyuker) needed 100% of tests for 80% of KornShell versions — [Graves et al. §2](https://www.cs.umd.edu/users/aporter/Docs/p184-graves.pdf)
- CollectEA impact sets were identical to PathImpact's and always at least as small as CoverageImpact's, with considerable differences on some versions (Siena-v6, Jaba-v4, Jaba-v5) — [ICSE 2005 Fig. 4](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/p432-apiwattanapong.pdf)
- A systematic review of 28 RTS techniques found "rather weak empirical evidence", and noted that some RTS techniques can cost more time than retest-all — [Engström, Runeson & Skoglund systematic review (PDF)](https://lup.lub.lu.se/search/files/4288476/3738217.pdf)
- **Pseudo-tested methods** are covered methods where removing the body makes no test fail. They exist in all 21 Java projects studied (28K+ methods); the tool was Descartes, a PITest extension using "extreme mutation". A 2024 statement-level follow-up found 722 pseudo-tested statements, 48% of them *outside* pseudo-tested methods — [Vera-Pérez et al., EMSE 2019, arXiv 1807.05030](https://arxiv.org/abs/1807.05030); [Maton, Kapfhammer & McMinn 2024 (PDF)](https://eprints.whiterose.ac.uk/id/eprint/216881/1/paper.pdf)

### Inferences
- **For sqlglot, the oracle-aware headroom is probably smaller than in Java.** Most sqlglot tests do `validate_identity` / `validate_all`, i.e. `assertEqual(generated_sql, expected)` and AST-equality checks. Nearly every tokenizer, parser and generator decision flows into the asserted string, so checked coverage should be close to statement coverage on the hot path (waste category a). The real headroom is in error-message text, unused branches of `__repr__`/`dump`, warnings and logging, and metadata never compared.
- **Category (c), behaviour changes no test checks.** The pseudo-tested literature shows these exist in every project, but detecting them requires *running the mutant*. The only sound way to exploit that here is to run candidate tests at scoring time, where the CPU is charged. Possible approaches:
  - Run the changed function against carved contexts (differential unit tests).
  - Run the cheapest tests first and stop early. This does not reduce *selection* soundly, because passing tests prove nothing about unselected ones.

### Gaps
- No empirical numbers comparing a *safe*, data-dependence-based Python RTS to line or function coverage selection were found.
- I did not retrieve Mansour et al. (JSS 2001), which compares slicing, dataflow, firewall, reduction and simulated-annealing RTS algorithms.
- The Ekstazi file-vs-method granularity results (Gligoric et al., ISSTA 2015) were not fetched in this session, so no numbers are cited.

## Q4. Mapping to this contest's waste categories: which ideas are sound and worth building

### Takeaway
Do the following, in order of value per hour:

1. **Key-level dependency tracking with conservative escapes** for class-level dicts, sets, tries and `arg_types`. Sound if escapes and misses are handled; targets waste (b).
2. **Exception-aware, conservative "dead-value" filters** for a narrow set of edits whose changed value provably cannot reach a predicate, raise site or compared output. Examples: string constants used only in error messages on paths not executed, `__repr__`. Sound only with static def-use reasoning plus the dynamic fact that the use sites were not reached.
3. **Avoid** assertion-only checked coverage and full dynamic slicing as a filter. It is unsound (implicit checks are about 45% of mutant kills in the Java data, and omission dependences are invisible) and too expensive to build correctly in the time available.

### Cited Findings
- Implicit checks account for 32–65% of detected mutants, and assert-free suites still catch more than 50% of what the full suites catch — [Schuler & Zeller ICST 2011](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf)
- Dynamic slicing cannot see dependences of branches not taken; static potential dependences (relevant slicing) are required — [Schuler & Zeller ICST 2011 §IV](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf); [Zhang et al. PLDI 2007](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/pldi07.pdf)
- C-level dict operations bypass subclass hooks — [python-dev thread](https://mail.python.org/archives/list/python-dev@python.org/thread/HZKQUQ5GYZQNRDBBIQ3DEJS5QVWJA3OI/?sort=date)
- Taint is lost across C built-ins and through implicit flows — [Fuzzing Book](https://www.fuzzingbook.org/html/InformationFlow.html)

### Inferences
- **Soundness rules for key-level tracking:**
  - (1) record hits *and* misses per key;
  - (2) treat `keys()`, `values()`, `items()`, `iter`, `len`, `in` over views, copies, `**`, `|`, `update` and any passing to a non-rewritten callee as "all keys";
  - (3) treat derived structures (tries or sets computed in `__init_subclass__` or metaclass `__new__`) as their own containers, diffed after import, with per-node or per-prefix reads recorded inside the trie walk;
  - (4) dialect subclass inheritance: a key change in a base class's dict affects every subclass whose dict is `{**Base.X, ...}`-merged at class creation. The post-import diff of *every* subclass's container catches this automatically if done per class object;
  - (5) treat values that are functions or lambdas, as in `SHOW_PARSERS` / `FUNCTIONS`, as code: a changed value matters only if the key was hit and the value was called.
- **`Expression.arg_types`.** It is read by `__init__`, `args` validation, `__eq__`/hash (via `arg_types` iteration?) and the generator. Check whether it is iterated per instance, which would be an escape making every test that builds any expression of that class a reader. If so, key-level granularity gains little for `arg_types`, apart from the per-class narrowing you already have.
- **Hot-path code edits (waste a).** Sound reduction beyond coverage would need value-level evidence that the mutated expression produces the same value in that test. A cheap sound trick worth considering is *value profiling at the mutation site*. Record, per test, the distinct operand values (or their equivalence-relevant summaries) at each comparison, constant or boolean site on the hot path. At scoring time, evaluate the mutated expression on the recorded operands; if it yields the same result for every recorded tuple, the change is a no-op for that test. This is a restricted form of differential carving at expression granularity.

  It is sound when:
  - the expression is side-effect free;
  - its operands are fully recorded;
  - the expression has no inputs beyond the recorded operands (no global reads).

  Example: flipping `<` to `<=` matters only if some recorded `(a, b)` pair had `a == b`. Storage is bounded by recording distinct tuples per site per test with a cap, falling back to "selected" on overflow. This builds on "Prove comparison edits are no-ops" in commit 32a29d4. It is the most promising sound, beyond-coverage technique for operator and constant mutations, but it is my own inference and no paper above evaluates it.
- **Exceptions and timeouts.** Any filter must also treat the following as "selected":
  - a changed value that can reach an operation that raises;
  - a changed loop or recursion bound;
  - an edit inside a `try` whose handler alters control flow.

  pytest-timeout, or the harness's timeout, makes non-termination a failure.

### Gaps
- I have not verified exactly how sqlglot's metaclasses derive tries and sets from `KEYWORDS`, `SHOW_PARSERS`, `NUMERIC_ESCAPES` etc. at the pinned commit, or whether `Expression.arg_types` is iterated on every instance construction. Both determine whether key-level tracking pays off and need a local code check.
- No literature found that evaluates expression-level value profiling for safe RTS.
