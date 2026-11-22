# State-of-the-art SAFE regression test selection (RTS): precision ideas and transfer to Python/sqlglot

Scope note: our selector already does statement-level dynamic coverage RTS, function-level maps, call/import/file-open maps, per-query coverage for looped tests, AST-level no-op filtering, comparison-operator equivalence via value profiles, and class-attribute read tracking. These notes ask what the literature adds beyond that. "Safe" in RTS means selecting every test whose outcome *can* change. The precondition behind it goes back to Rothermel and Harrold: the test is deterministic and the environment is controlled. "Precise" means selecting only tests whose behaviour actually changes.

## Q1. What precision improvements over plain coverage-based selection have been shown while staying safe, and how?

### Takeaway
Published safe-RTS gains come from four levers:
1. **Finer or hybrid dependency granularity.** Examples are HyRTS, Orso's two-phase approach and NameRTS.
2. **Semantics-aware change classification.** Some changes are provably irrelevant, or relevant only to a narrower dependency such as one field. Examples are Reks, FineRTS and trivial compiler equivalence.
3. **Statement-level CFG safety.** This is DejaVu-style edge selection, which is about where we already are.
4. **Change-impact decomposition into atomic changes.** Examples are Chianti and FaultTracer.

The largest recent safe gain is FineRTS (ISSTA'23 Distinguished Paper): 41.7% fewer tests than Ekstazi on average, with no loss of safety. It gets there by reasoning about field-, method- and class-level semantics-modifying changes. Almost all of this literature is Java and class/method granularity, and it is coarser than what we already have.

### Cited Findings
**Classic safe RTS (CFG and statement level)**
- Rothermel and Harrold's safe algorithm builds control-flow graphs for the old and new procedure or program and selects tests that traverse "dangerous" changed edges. It is "at least as precise as other safe RTS algorithms" and handles all language constructs and modification kinds. Safety holds "under certain assumptions" (controlled regression testing: same environment, deterministic tests) — [Rothermel & Harrold, TOSEM 1997, PDF](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/p173-rothermel.pdf); [scilit record](https://www.scilit.net/publications/95c6d83a341f7c99848606ab1896fad8)
- Ball (ISSTA'98) reformulated Rothermel and Harrold's control-flow RTS using an intersection graph of the two CFGs — [Ball ISSTA'98 PDF](https://www.cs.purdue.edu/homes/xyzhang/spring07/Papers/ball-issta98.pdf)
- Orso, Shi and Harrold (FSE 2004) made safe statement-level RTS scale in two phases: a cheap class-level partitioning analysis, then statement-level (edge-level) analysis only on the partition affected by the change. On subjects of 70 to over 500 KLOC (Jaba, Daikon, JBoss) the reported time savings were about 19%, 36% and 63% — [Orso et al. FSE'04 PDF](https://sites.cc.gatech.edu/fac/Alex.Orso/papers/orso.shi.harrold.FSE04.pdf); [slides](https://sites.cc.gatech.edu/fac/Alex.Orso/papers/orso.shi.harrold.FSE04.presentation.pdf); [abstract](https://plse.cs.washington.edu/daikon/pubs/OrsoSH2004-abstract.html)

**Change-impact analysis via atomic changes**
- Chianti (Ren, Shah, Tip, Ryder, Chesley, OOPSLA 2004) decomposes a diff into atomic changes (add/delete/change method, field, lookup-change and so on). It uses call graphs to report affected tests and, for each affected test, the subset of changes responsible. On Daikon about 51–52% of unit tests were affected, and each affected test was touched by only about 3.9% of the atomic changes. The two pages give slightly different numbers — [Daikon pubs abstract](https://plse.cs.washington.edu/daikon/pubs/RenSTRC2004-abstract.html); [OOPSLA'04 page](https://www.oopsla.org.splashcon.hosting.acm.org/2004/ShowEventd61c.html); [paper PDF](https://www.cs.purdue.edu/homes/xyzhang/fall07/Papers/chianti.pdf)
- FaultTracer (Lingming Zhang et al.) extends this line with an extended call graph. It is covered in Zhang's dissertation — [Zhang dissertation 2014](https://repositories.lib.utexas.edu/bitstream/2152/25055/1/ZHANG-DISSERTATION-2014.pdf). I did not extract FaultTracer's numbers.

**Modern dynamic and static RTS (Java)**
- Ekstazi (Gligoric, Eloussi, Marinov, ISSTA 2015, Distinguished Paper) is dynamic, class/file-level RTS. It cut end-to-end testing time by 32% on average, and by 54% for longer-running suites, versus RetestAll. Its evaluation found class-level selection gave better *end-to-end* results than method-level selection, because the analysis and collection overhead of finer granularity outweighed the extra precision — [Legunsen et al. FSE'16 PDF (summarising Ekstazi)](https://mir.cs.illinois.edu/~marinov/publications/LegunsenETAL16StaticRTS.pdf); [Gligoric PhD thesis](https://users.ece.utexas.edu/~gligoric/papers/Gligoric15PhD.pdf)
- STARTS / static RTS (Legunsen et al., FSE 2016) covered 985 revisions of 22 projects. Class-level static RTS performed comparably to Ekstazi but was sometimes unsafe, mainly because it is reflection-unaware — [Legunsen et al. FSE'16](https://mir.cs.illinois.edu/~marinov/publications/LegunsenETAL16StaticRTS.pdf)
- HyRTS (Lingming Zhang, ICSE 2018) is dynamic hybrid RTS that tracks dependencies at method level and falls back to file level for some change kinds. On 2,707 revisions of 32 projects it beat file-level RTS (FRTS) in selected-test ratio and offline time. The best variant turns instance-method additions and deletions into file-level changes, since those can change dynamic dispatch — [Illinois Experts record](https://experts.illinois.edu/en/publications/hybrid-regression-test-selection/); [literature summary](https://renangreca.github.io/literature-repository/primaries/zhang_hybrid_2018.html)
- A 2024 ASE paper, "Hybrid Regression Test Selection by Integrating File and Method Dependences", continues the hybrid line — [ASE'24 page](https://conf.researchr.org/details/ase-2024/ase-2024-research/125/Hybrid-Regression-Test-Selection-by-Integrating-File-and-Method-Dependences); [PDF](https://zbchen.github.io/files/ase2024.pdf)

**Semantics-aware precision (the most relevant line)**
- Reks (Wang, Zhu, Çelik, Kim, Batory, Gligoric, ICSE 2018, "Towards refactoring-aware RTS") skips tests affected only by behaviour-preserving refactorings. It applies rules that update test dependencies without running the tests. Over 27 refactoring types and 74,160 refactoring tasks on 10 projects, it avoided on average 16% of tests (up to 97%). There is no tool called "ReRTS"; Reks is the paper you are thinking of — [abstract](https://users.ece.utexas.edu/~gligoric/papers/abstracts/WangETAL18Reks.txt); [NSF PAR](https://par.nsf.gov/biblio/10090765-towards-refactoring-aware-regression-test-selection)
- An earlier study (Kim's group, ICSM 2012, RefRT) found refactorings were only 8% of atomic changes but were involved in 38% of affected tests — [RefRT PDF](https://web.cs.ucla.edu/~miryung/Publications/icsm2012-RefRT.pdf)
- FineRTS (Liu, Zhang, Nie, Gligoric, Legunsen, ISSTA 2023, Distinguished Paper; FineEkstazi and FineSTARTS):
  - Through manual analysis it identified 29 change kinds grouped into 13 findings, 11 of them semantics-modifying, where analysis-based RTS selects too many tests.
  - It selects 41.7% and 31.8% fewer tests and is 33.7% and 28.7% faster than Ekstazi and STARTS, respectively, on 1,150 versions of 23 projects, "with no loss in safety".
  - Without method-level reasoning (mRTS), the reduction is 17.8% and 16.0% on average.
  - Code and data are on [GitHub](https://github.com/EngineeringSoftware/FineRTS) — [NSF PAR full text](https://par.nsf.gov/servlets/purl/10421200); [ISSTA page](https://2023.issta.org/details/issta-2023-technical-papers/46/More-Precise-Regression-Test-Selection-via-Reasoning-about-Semantics-Modifying-Change)
- Specific FineRTS findings that bear on our edit kinds, from Table 2 of the [paper](https://par.nsf.gov/servlets/purl/10421200):
  - F2: add or remove an instance or static method. Tests affected only by this change can be skipped if no method with the same signature is invoked on instances of the class.
  - F3: sorting or reordering members is a refactoring, so no rerun is needed.
  - F4: add or remove a field, or add a static initializer. Tests that never create instances of the class are unaffected.
  - F7: "Modify field initialization" falls back to method-level reasoning, meaning only tests whose executed methods use that field.
  - F8/F9: throws-clause and access-modifier changes need no rerun if no dependency uses reflection.
  - F13: "compiler modifies bytecode structure" (constant propagation, synthetic methods) needs no rerun.
  - 155 of the 250 analysed revisions only changed bytecode metadata or formatting.
- FineRTS checked safety with RTSCheck-style rules on generated evolving programs. Its safety-rule violations had the same causes as the baseline tools', for example missing non-Java file changes and missing static suite dependencies. The same paper argues that ML-based RTS is unsafe and a poor fit for these projects — [FineRTS PDF](https://par.nsf.gov/servlets/purl/10421200)
- Trivial Compiler Equivalence (Papadakis, Jia, Harman, Le Traon, ICSE 2015) declares mutants equivalent when the compiled binaries are identical. That catches about 30% of equivalent mutants in C, and roughly half in Java in the journal extension. On large programs it discards more than 7% of all mutants as equivalent and 21% as duplicates. This is a sound "same code, so same behaviour" filter — [ICSE'15 PDF](https://orbilu.uni.lu/bitstream/10993/20289/1/ICSE15.pdf); [journal extension](https://orbilu.uni.lu/bitstream/10993/31623/1/07882714.pdf)

**Oracle- or assertion-aware selection (a precision lever with soundness caveats)**
- Checked coverage (Schuler and Zeller, ICST 2011) is the dynamic slice of executed statements that actually influence an oracle or assertion. It is possible to have 100% coverage with nothing checked. The STVR 2013 extension adds handling for tests that implicitly check for exceptions — [ICST'11 PDF](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf); [STVR'13](https://www.st.cs.uni-saarland.de/publications/files/schuler-stvr-2013.pdf)
- Gu and Mesbah's "Fine-Grained Assertion-Based Test Selection" (arXiv 2403.16001, v2 April 2025) selects at statement level and treats each assertion as the unit of selection. It reports a 63% reduction in overall test time and is 7–38% faster than two state-of-the-art techniques on 11 subjects. Its abstract makes no safety claim — [arXiv](https://arxiv.org/abs/2403.16001)

**Safety checking of RTS tools**
- RTSCheck (Zhu, Legunsen, Shi, Gligoric, ICSE 2019) feeds evolving programs (auto-generated, from bug databases, and from real histories) into RTS tools and checks rules for safety, precision and generality. It found 27 bugs in Clover, Ekstazi and STARTS, at least six per tool, and 10 of the 23 new bugs were confirmed. This shows that "safe" tools are routinely unsafe in practice because of implementation gaps — [RTSCheck PDF](https://cs.cornell.edu/~legunsen/pubs/ZhuETAL19RTSCheck.pdf)
- Mutants are the standard proxy for faults in RTS evaluations. One example is Shi et al., "Comparing and combining test-suite reduction and regression test selection" (FSE 2015), which measures the fault-detection quality of RTS selections with mutants — [FSE'15 PDF](https://mir.cs.illinois.edu/gyori/pubs/fse15.pdf). Zhang et al. trained ML-based RTS on failures simulated by mutation analysis — [MLRTS PDF](https://jiyangzhang.github.io/assets/pdf/papers/MLRTS.pdf)

**Python RTS**
- NameRTS ("Names Are All You Need: Effective and Safe RTS for Python", arXiv 2605.25356; ACM DOI 10.1145/3832218):
  - **Dependency model.** A bipartite graph of names and code elements (Module, Class, Function, SharedVariable). Checksums use normalized bytecode, so comments and metadata are ignored. A test is selected if a modified element is reachable from the names it uses.
  - **Dynamic features.** Dunder or operator-overloading names go under a shared key that applies to all tests. It monkey-patches `getattr` and similar reflection, intercepts `importlib.import_module`, and handles decorators, registries and pytest fixtures. `eval`/`exec` are not handled.
  - **Pruning.** It adds runtime instrumentation of the 500 "critical" high-fan-out names to prune them using per-test invocation evidence.
  - **Results.** On 500 commits of 10 projects (sympy, sklearn, matplotlib, dask, xarray, sphinx, pylint, seaborn, pvlib, loguru) it skipped 69.9% of test files, reduced time by 45.6%, had 66.65% precision, and was safe on 99.6% of commits. The two misses were shared pylint cache state and a sphinx/docutils callback protocol. The ground truth of affected test files is 80.69% reduction.
  - **Baselines.** BabelRTS (Maurina et al. 2025, regex/file-level) reduced 28.4% and was safe on only 76.6% of commits. EkstaP, a file-level Ekstazi-like baseline, reduced 7.4% and was 100% safe. pytest-rts (Kauhanen et al. 2021, coverage-based, test-function level) was excluded. The paper does not mention pytest-testmon — [arXiv HTML](https://arxiv.org/html/2605.25356v1); [ACM](https://dl.acm.org/doi/10.1145/3832218)
- pytest-testmon keeps coverage.py-based block-level fingerprints. It stores checksums of the code blocks each test executed, with unexecuted parts replaced by placeholders. It assumes unexecuted lines cannot affect a test and that coverage.py is accurate. Any change to an executed block reruns the dependent tests — [testmon blog: determining affected tests](https://testmon.org/blog/determining-affected-tests/)

### Inferences
- **We are already at or past the published granularity for safe RTS.** Statement-level dynamic coverage plus function/attribute maps is finer than every Java tool surveyed (class and method level). It is also finer than every Python tool: NameRTS works at function/name level, testmon at block level, pytest-rts at test-function coverage. The published "granularity" lever is mostly used up for us. The literature even reports finer granularity losing end-to-end because of overhead (Ekstazi vs method-level, HyRTS sometimes slower than RetestAll).
- **The remaining published lever is semantic change classification, and we use much of it already.** We have no-op/comment filtering (≈ TCE / normalized-bytecode checksums) and attribute-read narrowing (≈ FineRTS F4/F7 field-level reasoning). One FineRTS idea transfers: when a single field (in our case a dict entry) changes, narrow the dependency to readers of *that field*, not of the whole class.
- **No published safe RTS technique decides "the changed statement executes but produces the same values".** That is outside reachability-based RTS. The literature for it is mutation analysis (state infection, weak/firm mutation) and differential testing or regression verification; see Q2 and Q3. Our comparison-operator value-profile trick is in effect a weak-mutation infection check, which is a stronger precision tool than anything in the RTS papers.
- Reported numbers (FineRTS −41.7% vs Ekstazi, NameRTS 69.9% skip vs 80.7% ground truth) are relative to coarse baselines. They do not predict gains over a statement-level baseline.

### Gaps
- Ekstazi's "smart checksum" (as I recall, checksums that ignore class-file debug info such as line numbers) could not be confirmed from a fetched source.
- STARTS's exact unsafety rate attributable to reflection was not extracted.
- I could not confirm that "DejaVu" is the tool name for the Rothermel and Harrold implementation; the fetched sources do not use the name.
- FaultTracer's numbers were not extracted.
- pytest-picked (which, as I understand it, selects only test files changed in git and so is not safe for source changes) was not checked against its docs.
- A ResearchGate snippet claiming testmon recall 0.868 / precision 0.415 had unreliable metadata and was not verified, so it is excluded.
- I found no dedicated "empirical study of RTS for Python" other than NameRTS.

## Q2. Which ideas could still reduce our selection, given statement-level coverage plus semantic no-op filtering? Does the literature top out near where we are?

### Takeaway
For selection by static reachability, yes: the literature tops out near where we are. The productive ideas left come from mutation-analysis theory: reach → infect → propagate. Weak-mutation "infection" checks and the state-infection optimizations of Just et al. are the sound way to drop tests that execute a mutation without changing state. Beyond that, the only sound way to drop tests whose state is infected but whose checked outputs do not change is (partial) execution. Our scoring rules allow that, at a 1.7x CPU charge.

### Cited Findings
- Just, Ernst and Fraser (ISSTA 2014, Distinguished Paper) introduced three optimizations:
  1. State-infection conditions decide, from a single run of the *unmutated* program, which mutants would change program state at all.
  2. A check of whether the infected state propagates to the output.
  3. Partitioning of mutants by identical infected state, so only one per partition runs.

  Together they cut mutation analysis time by 40% on average over 14 programs (Major framework). Step 1 is exactly "is the mutated expression's value different on the values this test actually produced?" — [abstract](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014-abstract.html); [PDF](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- Trivial compiler equivalence soundly removes mutants whose compiled code is identical: about 30% of equivalent mutants in C, about 50% in Java — [Papadakis et al. ICSE'15](https://orbilu.uni.lu/bitstream/10993/20289/1/ICSE15.pdf); [extension](https://orbilu.uni.lu/bitstream/10993/31623/1/07882714.pdf)
- FineRTS's F7 handles a changed field initializer by narrowing to method-level readers. F4 narrows field add/remove to tests that instantiate the class — [FineRTS](https://par.nsf.gov/servlets/purl/10421200)
- NameRTS records reflection (`getattr`) accesses per test and treats dunder/operator names as global dependencies for safety. These are the Python-specific hazards any finer "which attribute or key did this test read" map must cover — [NameRTS](https://arxiv.org/html/2605.25356v1)
- Checked coverage shows that executed statements often do not influence any oracle — [Schuler & Zeller](https://www.st.cs.uni-saarland.de/publications/files/schuler-icst-2011.pdf). Assertion-level selection exploits this but makes no safety claim — [Gu & Mesbah](https://arxiv.org/abs/2403.16001)
- Cost-cognizant prioritization uses APFDc, a cost-weighted APFD that accounts for test execution time and is now the standard metric. A 2024 Illinois study evaluated 59 techniques on APFDc and includes a "quickest-first" baseline using previous run times — [Cheng et al. 2024 (Marinov group) PDF](https://mir.cs.illinois.edu/marinov/publications/ChengETAL24LongRTP.pdf); [PLOS ONE review of cost-cognizant TCP](https://pmc.ncbi.nlm.nih.gov/articles/PMC9113597)
- Bazel caches passing test results keyed on all declared inputs and reruns only when inputs change. It requires hermetic tests (tests access only declared dependencies); non-hermetic tests are tagged `external` and not cached — [Bazel test encyclopedia](https://bazel.build/reference/test-encyclopedia); [VirtusLab Bazel book: test caching](https://bazel.virtuslab.com/book/1~2~1/). Ekstazi# (Vasic et al. 2017) is the .NET Ekstazi variant — cited in [NameRTS related work](https://arxiv.org/html/2605.25356v1)

### Inferences
These inferences are mine and map onto our waste buckets.
1. **Generalize the value-profile infection check (weak mutation) beyond comparisons.** This is sound if the expression is side-effect free and its operands are fully recorded. Per test, record operand values at the mutable expression sites the tests reach: BoolOp / BinOp / Compare / `is` / constant uses. At scoring time, evaluate the original and mutated expression on every recorded operand tuple. If the results are equal for all of a test's records, the test cannot be infected, so it cannot fail. Recording must cover every dynamic evaluation of that site in the test, and operands must be compared by the same semantics the expression uses.
   - **`is`↔`==` swaps:** record, per evaluation, the pair `(a is b, a == b)`. If the two agree on every evaluation, the swap is a no-op for that test. This is cheap and directly targets one of our edit kinds. It fails for objects with a custom `__eq__` that has side effects or raises; record exceptions too.
   - **Constant tweaks:** the value flows onward, so infection is near-certain at the constant itself. Apply the check at the *first consuming operation* instead (e.g. `x > K`, `s[:K]`, `K in d`), with recorded operands of that consumer. That is safe only if the constant has a single consumer and the consumer is pure.
   - **True/False flips on defaults or flags:** infection is certain. The useful check is at the branch: record whether the flag's readers ever took both arms. That is still a propagation question, so it needs execution (see 3).
2. **Single dict-entry edits: entry-level (key-level) read tracking.** This is the FineRTS F7 analogue at key granularity.
   - **Recording.** On the pinned commit, wrap class-level dicts (e.g. Tokenizer `KEYWORDS`, dialect `TIME_MAPPING`, parser `FUNCTIONS`) with a recording proxy, per test. Keyed reads (`__getitem__`, `get`, `__contains__`, `setdefault`, `pop`) record the key. Whole-dict operations (iteration, `keys/items/values`, `len`, `copy`, `{**d}`, `dict(d)`, `|`, equality) mark the test as depending on "all keys".
   - **Selection.** An edit of key k selects tests that read k, plus all "all keys" tests.
   - **Main hazard in sqlglot: import-time derived structures.** The `_Tokenizer` metaclass builds `_KEYWORD_TRIE` from `KEYWORDS`, `_COMMENTS`, `_QUOTES` and `_FORMAT_STRINGS` when the class is created (`sqlglot/tokens.py` ~line 116). `_Dialect.__new__` builds `TIME_TRIE` and `INVERSE_TIME_TRIE` from `TIME_MAPPING` and friends (`sqlglot/dialects/dialect.py` ~lines 306–325). So "iterates the whole dict" happens at import for every test.
   - **Fix for the hazard.** Treat derived structures as their own fingerprinted objects. At scoring time, rebuild them on the patched code (cheap: import the module) and diff them against the pinned build. Then track per-test reads of the *derived* structure: trie paths walked, keys looked up in the derived dict. If the derived structure is identical, the edit only matters to direct readers. This "recompute the derived artifact and diff" step follows the same logic as Bazel's input-keyed caching and TCE.
3. **Hot-path edits selecting 21 s / 29 s tests that do not fail.**
   - **Partial execution.** Static/coverage RTS cannot help here, because the code is reached and usually infected. If the heavy tests are loops over independent queries (we have per-query coverage), run *only the reaching queries* of that test at scoring time on the patched code. Drop the test if they all pass. That costs about 1.7x of the subset rather than the whole test.
   - **When partial execution is sound.** Iterations must be independent: no state carried between them, no order-dependent caches, and the loop body's assertions are the only oracle. Otherwise run from the start up to the last reaching iteration.
   - **Order of checks.** Order sub-runs by cost-to-first-failure (cheapest, most-likely-infected first, in the APFDc spirit). If any fails, stop and select the test.
   - **Function-level differential replay (Q3).** This is an alternative that avoids running the test at all.
4. **Behaviour changes no test checks (infected but not propagated).** Checked-coverage or assertion slicing is the published idea, but it is not sound in Python without full dynamic slicing. Hazards include exceptions, side effects, output captured by pytest, and asserts on derived strings. The sound version is execution: either run the reaching sub-cases (item 3) or replay at a function boundary (Q3). Treat assertion slicing as a *prioritization* signal, not a filter.
5. **Honest ceiling.** For reachability-based safe RTS, our current design (statement-level coverage + AST no-op detection + attribute-level reads) matches or exceeds what is published. Further sound savings need value-level infection checks (1, 2) or execution-based verification (3, Q3). Neither is standard RTS. Both have strong backing in the mutation-analysis literature (Just et al. 2014; TCE).

### Gaps
- I found no published *RTS* paper that applies weak-mutation infection checks to test selection. The concept is from mutation analysis (Howden's weak mutation, 1982; Offutt and Lee; Woodward and Halewood's "firm mutation"), but I did not fetch those originals, so they are uncited here.
- I found no published Python key-level dict dependency tracking for RTS.
- I found no source for time-to-first-failure prioritization with early termination specifically. APFDc is the closest documented metric.

## Q3. Function-level memoization / differential replay: is it published, and what are the soundness conditions?

### Takeaway
Yes. "Carve once on the old version, replay the unit on the new version, and diff the poststates" was published as **carving and replaying differential unit tests (DUTs)** (Elbaum, Chin, Dwyer, Jorde, TSE 2009; FSE 2006 conference version). Related work is test factoring with capture/replay mocks (Saff et al., ASE 2005) and BERT behavioural regression testing (Jin, Orso, Xie, ICST/FSE 2010). Regression verification (Godlin and Strichman) is the proof-based counterpart.

The published systems are **not sound as RTS filters by default**. They use *projections* of state, such as reachable-heap bounds or return-only differencing, that trade sensitivity for robustness. Soundness requires capturing the **complete read set** and comparing the **complete write set** (return value, exceptions, mutations, globals, I/O, identity) of every call, under determinism.

### Cited Findings
- **The DUT idea.** Elbaum et al. carve, during system-test execution, the prestate a target method needs. They replay the method on the new version and compare poststates through *differencing functions*. Carved tests "can be as effective as system test cases in terms of fault detection, but much more efficient in the presence of localized changes". The paper reports "efficiency gains of orders of magnitude" while retaining most of the effectiveness — [TSE 2009 PDF](https://www.cs.uoregon.edu/events/icse2009/specialSessions/Carving%20and%20Replaying%20Differential%20Unit%20Test%20Cases%20from%20System%20Test%20Cases.pdf); [dblp](https://dblp1.uni-trier.de/rec/journals/tse/ElbaumCDJ09.html); FSE'06 version: [researchr](https://researchr.org/publication/ElbaumCDD06)
- **Projections.** Complete prestates are prohibitively expensive, so the paper defines reachability-based projections: heap objects reachable from the calling context (receiver, parameters, statics), interface k-bounded reachability, and may-reference or "touched" projections. Aggressive projections can cause replay failures or lower fault detection. Java serialization (XStream) does not by default capture static fields, so they added a custom extension for statics. Non-serializable resources such as file handles and streams are a stated limitation — [Elbaum TSE'09](https://www.cs.uoregon.edu/events/icse2009/specialSessions/Carving%20and%20Replaying%20Differential%20Unit%20Test%20Cases%20from%20System%20Test%20Cases.pdf)
- **Sensitivity.** Comparing complete poststates is "highly sensitive", detecting both faults and implementation changes. Return-value-only differencing is "insensitive to implementation changes while preserving some fault sensitivity" but gives an "incomplete view". Multiple differencing functions (return plus instance fields) can be combined — [Elbaum TSE'09](https://www.cs.uoregon.edu/events/icse2009/specialSessions/Carving%20and%20Replaying%20Differential%20Unit%20Test%20Cases%20from%20System%20Test%20Cases.pdf)
- **Replay anomalies.** Signature or data-structure changes can make a DUT unexecutable. The recommended response is to fall back to rerunning the system test, which also re-carves — [Elbaum TSE'09](https://www.cs.uoregon.edu/events/icse2009/specialSessions/Carving%20and%20Replaying%20Differential%20Unit%20Test%20Cases%20from%20System%20Test%20Cases.pdf)
- **Effectiveness.** Most carved suites, even with aggressive projections, detected as many faults as retest-all of the system tests. At the level of individual tests, some DUTs lost or gained fault detection, measured as PP/FF percentages. Replay times were under a minute on average versus much longer system suites — [Elbaum TSE'09](https://www.cs.uoregon.edu/events/icse2009/specialSessions/Carving%20and%20Replaying%20Differential%20Unit%20Test%20Cases%20from%20System%20Test%20Cases.pdf)
- **Test factoring** (Saff, Artzi, Perkins, Ernst, ASE 2005) captures the interactions between code under test and its environment in a transcript, then replays them as mock objects. It reduced system-suite running time by up to an order of magnitude — [abstract](https://homes.cs.washington.edu/~mernst/pubs/test-factoring-ase2005-abstract.html); [PASTE'04 mock factoring](https://homes.cs.washington.edu/~mernst/pubs/mock-factoring-paste2004.pdf)
- **BERT** (Jin, Orso, Xie, ICST 2010 / FSE 2010 demo) generates tests targeting the changed code, runs them on both versions, and reports behavioural differences without needing an oracle — [Illinois record](https://experts.illinois.edu/en/publications/automated-behavioral-regression-testing/); [FSE'10 bib](https://bibtex.github.io/FSE-2010-JinOX.html). Differential unit testing by Xie and colleagues (AST 2007), and Taneja and Xie's driver comparing two versions' return values (DiffGen), are in the same family — summarized via the [BERT search results / academia copy](https://www.academia.edu/166837696/Automated_Behavioral_Regression_Testing)
- **Regression verification** (Godlin and Strichman) proves *partial equivalence* of two versions of recursive functions. It replaces recursive or already-proven callees with uninterpreted functions and checks the bodies, for example with bounded model checking. It decomposes bottom-up along the call graph (RVT tool). Equivalence checking is undecidable in general — [MSR talk page](https://www.microsoft.com/en-us/research/?p=181920); [Sayedoff & Strichman 2022, arXiv](https://arxiv.org/abs/2207.14364)
- **Just et al.'s propagation check** (does the infected state reach the output?) is the mutation-analysis analogue of function-boundary differencing — [ISSTA'14](https://homes.cs.washington.edu/~mernst/pubs/state-infection-issta2014.pdf)
- **Bazel's hermeticity requirement** is the build-system statement of the same soundness condition: cached results are valid only if the test reads nothing beyond its declared inputs — [Bazel test encyclopedia](https://bazel.build/reference/test-encyclopedia)

### Inferences
These are my soundness argument for "unit-level differential replay" as an RTS filter for a single-function mutation in sqlglot.

**The claim.** Suppose the patch changes only function f to f′. Suppose that for test T, every dynamic call of f during T on the pinned commit, re-executed with f′ on its recorded complete prestate, yields an identical complete poststate. Then T's execution on the patched program is identical to the original, so T's outcome is unchanged.

**Proof sketch.** By induction on the sequence of f-calls in T: state is identical up to the first call; that call's prestate equals recorded prestate #1, so its poststate is equal by the check; and so on. Calls nested inside f′ that differ from the original need no separate record, because only the *outer* call's observable effect matters. This is the same structure as Godlin–Strichman's uninterpreted-callee argument. Recursive f is fine as long as replay of the outermost frame runs the real code below it.

**Required conditions** (each one breaks soundness if violated):
1. **Determinism and controlled environment:** no time, randomness, hash-seed-dependent ordering, threads or network. Note that `set` iteration order over str depends on PYTHONHASHSEED, so pin it.
2. **Complete read set captured.** That means:
   - deep copies of all arguments and the receiver;
   - every global, module attribute, class attribute, closure cell and default argument that f′ *could* read. f′ may read something f did not, so the capture must cover f′'s read set, not just f's;
   - caches such as `functools.lru_cache` on callees, and sqlglot's memoized tries/dicts.

   Practical rule: freeze or snapshot the module state at call time, or prove f′'s free names are a subset of what was captured (AST free-variable analysis of f′).
3. **Complete write set compared:**
   - the return value, by deep structural equality *and* by aliasing/identity structure;
   - the raised exception (type, args and, if a test asserts on it, the message);
   - mutations of arguments, receiver and globals;
   - stdout/stderr and logging, which pytest `caplog`/`capsys` can assert on;
   - warnings.

   sqlglot Expression `__eq__` is structural, and tests compare SQL strings, but identity matters for `is` checks, parent pointers (`node.parent`, `arg_key`) and copy-vs-share semantics. A structural compare must include parent links, or compare on the serialized tree *plus* an alias graph.
4. **Callees unchanged.** True for single-mutation patches. Callees must run against the same captured state.
5. **Calls not recorded.** f′ may be called where f was never called, which is impossible if the patch changes only f's body. A patch that changes a class-level constant read by many functions is not a single-function change, so use attribute-read maps for it.
6. **Cost.** sqlglot hot functions (generator/parser helpers) run millions of times in heavy tests. Mitigations:
   - dedupe prestates by hash, since many calls share identical subtrees;
   - store only the tests where cheap filters (Q2-1) fail;
   - cap per-test records and fall back to selecting the test.

   Elbaum et al. reported carving cost and storage as the main overhead, and Python deep-copy plus hashing of expression trees will be costly. Measure on the 21 s and 29 s tests before committing.
7. **Replay failures fall back to selecting the test,** for example pickling failures or captured objects that cannot be reconstructed. That matches Elbaum's anomaly handler, which reruns the system test.

**A cheaper, still-sound variant: expression-level replay.** This is weak mutation per site, described in Q2-1. It needs only operand values at the mutated AST node, not whole prestates. Function-level replay ("firm mutation") is only needed when infection is certain at the expression but may be masked before the function returns. For example, a constant tweak that is clamped, or a flipped flag whose branch produces the same tree.

**What is not sound.** Return-only differencing, k-bounded projections, or sampling a subset of calls. The DUT literature uses these deliberately, accepting missed faults. Under a 300 s miss penalty, only complete-state differencing qualifies.

### Gaps
- I found no published work that uses carved differential replay specifically as a *safe RTS filter*, i.e. to prove a system test unaffected, as opposed to running DUTs in place of system tests.
- I found no Python implementation of carving/DUTs.
- I did not fetch Orso and Kennedy's "Selective capture and replay of program executions" (WODA 2005).
- I did not fetch the DiSE (directed incremental symbolic execution) or differential symbolic execution papers; they are symbolic counterparts.
- I have no measured overhead numbers for capturing sqlglot prestates; this must be measured locally.
