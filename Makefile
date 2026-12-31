# Everything this Makefile *tests* lives in tools/suite.py: the buckets, the
# per-test drivers, the memory ceilings, the dependency order, and the single
# pass/fail tally. What is left here is (a) one-line targets so the old names
# still work, (b) the real build rules, and (c) the A/B sweep, whose
# parallelism genuinely is GNU Make's job server.
#
# `python3 tools/suite.py --list` prints the whole registry: which bucket each
# test is in, which driver runs it, which memory ceiling applies, and what it
# depends on. `python3 tools/suite.py --dry-run <bucket>` prints the plan.

.PHONY: ratchet ratchet-markers ratchet-files run demo mathlib check gate native check-gimple check-runner check-gimple-runner \
        check-modcache check-selfhost check-runtimediff check-linkmode \
        check-no-new-casts check-coro check-stdlib check-stdlib-interp \
        check-examples-parse \
        check-stdlib-jit check-ab-native check-native-dumpfull \
        check-formal check-formal-dylib check-formal-run check-formal-x86 \
        check-formal-x86-model check-formal-x86-endtoend check-formal-imports \
        check-formal-sweep check-orchestrator check-suite check-list check-plan \
        wholeprogram-help \
        clean clean-bootstrap stdlib bootstrap bootstrap-dylib preflight suite-help \
        stage1 stage2 stage3 verify validate-all dump-all-stage1 \
        dump-all-stage2 dump-all-stage3

# ── Paths ────────────────────────────────────────────────────────────────────
RUNTIME_SRC  = runtime/fire_runtime.c
RUNTIME_HDR  = runtime/fire_runtime.h
# A3 stack-switch coroutine runtime (doc/COROUTINE.html §5.5: the default
# generator/async backend now, gimple_gen_coro.py) — needed by stage2/mojo's
# own hardcoded link recipe below whenever the self-hosted compiler's OWN
# source (fire_compiler.py/myinterpreter.py/...) contains a generator/async
# function, exactly like driver.py's compile_program / build_stdlib_dylib.py
# already needed the identical fix (both `-undefined dynamic_lookup`-style
# paths only surface a missing symbol as a runtime dyld crash, never a link
# error — this one DOES fail at link time since stage2/mojo's link is a
# plain static executable, no dynamic lookup fallback). Plain C, no
# -fgimple needed (mirrors fire_runtime.c's own presence in this same list
# — gcc's -fgimple only forces the strict frontend for a `.ci`-shaped
# translation unit, not for ordinary C sources compiled alongside it).
CORO_ARCH_SRC = $(shell test "$$(uname -m)" = "arm64" -o "$$(uname -m)" = "aarch64" \
                  && echo runtime/fire_coro_ctx_aarch64.S || echo runtime/fire_coro_ctx_generic.c)
CORO_RUNTIME_SRC = runtime/fire_coro.c runtime/fire_coro_gen.c runtime/fire_async_sched.c $(CORO_ARCH_SRC)
# The canonical source that all three stages compile
MOJO_MAIN    = fire.py

# The `mojoc` rule's real prerequisites: the whole self-host closure.
#
# This list used to be `$(MOJO_MAIN) $(RUNTIME_SRC) $(RUNTIME_HDR)` — three
# files, none of which is a codegen source. `mojoc` is a self-compile of the
# compiler, so an edit to ANY of the 58 files below changes it, and with that
# prerequisite list `make mojoc` reported "up to date" and did nothing after
# every one of them. The result was not merely a stale local file: the
# runner's artifact cache (`tools/suite.py`, `ArtifactCache`) publishes
# whatever `make mojoc` left behind under a FRESH key computed from
# cas.selfhost_fingerprint() — the one input set that IS complete. So
# `--no-cache`, whose whole job is to force a real rebuild, published a
# binary built from pre-edit sources under a key that claims otherwise, and
# every later run replayed it. That is precisely the "wrong binary served
# from cache, silently" failure CLAUDE.md documents, live on this branch.
#
# Asked of cas.py rather than restated here, because cas.selfhost_inputs()
# is already the documented input set for `mojoc`, `stage2/mojo` and the
# whole-closure dumps, and tools/suite.py's `mojoc` step already keys on
# cas.selfhost_fingerprint() over the same list. One source of truth, so the
# Makefile's staleness test and the runner's cache key cannot disagree.
# ~26 ms, and the closure-completeness check that keeps the list honest is
# cas.selfhost_closure_is_complete() (walked by test_suite.py).
SELFHOST_INPUTS = $(shell python3 -c 'import cas; print(" ".join(cas.selfhost_inputs()))' 2>/dev/null)

GCC_MP15     = /opt/local/bin/gcc-mp-15
BOOTSTRAP_CC = $(shell command -v gcc-15 >/dev/null 2>&1 && echo gcc-15 || (test -x $(GCC_MP15) && echo $(GCC_MP15)) || echo gcc)
# The C++ twin of BOOTSTRAP_CC, mirroring build_config.find_gxx()'s fallback
# chain. Only the stage2/mojo recipe's companion step names it (g++-15 /
# g++-mp-15 / g++): the dump-full companion (stage1/fire_gen.cpp) is C++20
# coroutine code, which no C frontend compiles.
GXX_MP15     = /opt/local/bin/g++-mp-15
BOOTSTRAP_GXX = $(shell command -v g++-15 >/dev/null 2>&1 && echo g++-15 || (test -x $(GXX_MP15) && echo $(GXX_MP15)) || echo g++)
BOOTSTRAP_OPT ?= -O0
# The C runtime linked into stage2/mojo. -O2 halves the self-built compiler's
# run time but is NOT safe yet: with it, whole-closure compiles fail on a
# module with "unsupported operand type(s) for +: 'str' and 'int'", a
# different module from run to run, which -O0 has not shown. The likely cause
# is the collector missing a live block in optimised code.
BOOTSTRAP_RT_OPT ?= -O0
MOJO_OPT ?= -O2 -g0
# The `python3` that builds everything here. Overridable so the memcap wrapper
# below cannot end up in a different interpreter than the recipe it wraps.
PYTHON   ?= python3

# 512MB main-thread stack (default 8MB). The self-hosted compiler's regex
# engine and generic AST walkers are deeply CPS-recursive — a re.sub/findall
# over a 200KB module source recurses per input position and blows the
# default stack (only reached on the MOJO_NO_SHIM=1 --dump-full path).
BIG_STACK_LDFLAGS = $(shell test "$$(uname -s)" = "Darwin" && echo "-Wl,-stack_size,0x20000000" || echo "-Wl,-z,stacksize=536870912")

# MacPorts GCC can't find SDK headers without this
SDKROOT := $(shell xcrun --show-sdk-path 2>/dev/null)
export SDKROOT

# ── Driving the test runner ─────────────────────────────────────────────────
# The runner is parallel by default, at the machine's CPU count, and `-j1`
# makes it strictly serial with every job's output streamed live:
#
#     make check                # -j ncpu
#     gmake -j8 check           # -j8, propagated
#     gmake -j1 check           # one at a time, slow, output live
#     make check J=4            # 4 at a time, whichever make you are using
#
# `J` is a variable as well as a `make -jN`, because the two makes on this
# machine disagree: Apple ships GNU Make 3.81, whose MAKEFLAGS holds a bare
# `-j` with no count, so `make -j1` and `make -j8` are indistinguishable from
# inside a recipe — and -j1 is exactly the one that has to be honoured. The
# Homebrew `make` 4.4.1 (as `gmake`) does record the count, so with it the
# `-jN` above works directly. The runner's own flag is the authority either
# way: `python3 tools/suite.py -j1 check` does the same thing with no Make
# involved.
#
# MEMLIMIT_GB still means what its documentation always meant — an ABSOLUTE
# ceiling in GB for every memory-capped job, or 0 for none of them:
#
#     make check MEMLIMIT_GB=96
#     make gate  MEMLIMIT_GB=0     # no ceiling anywhere; watch the machine
#
# The per-test defaults (which job gets which ceiling, and why) are the
# MEMCLASS table in tools/suite.py, not here — the ceilings are a fact about
# the workloads, and a fact that lives in two places is a fact that rots.
ifneq ($(strip $(MEMLIMIT_GB)),)
export MEMLIMIT_GB
endif

# ── Memory: reserved before a job starts, and capped while it runs ──────────
# `make mojoc` and `make stage2/mojo` are the two recipes in this file that
# start a whole-closure self-compile: the same workload as
# bootstrap-stage1-transitive plus a `gcc -fgimple` over the resulting 40 MB
# translation unit. Both used to run with no ceiling at all, which is worse in
# a Makefile than it is in the test runner: `make mojoc` is the command a
# developer types by hand when they want the binary, and a runaway there is
# stopped by a human watching the machine.
#
# The class each recipe names is a MEASUREMENT of that recipe's peak, not a
# shape it resembles (3.7 GB for the build, 1.2 GB for the gcc over the
# closure; see the comments at the two recipes and tools/suite.py's
# MEASURED_PEAK_GB). The older numbers in this file — 55.8 GB "healthy", 192 GB
# "runaway", 96 GB "largest footprint observed" — are kept in git history with
# the commits that added them; what they were is not what memcap enforces, and
# a 96 GB RESERVATION is a queue, not a margin.
#
# So the wrapper is spelled ONCE, here, and every recipe that starts a
# compiler uses it. $(call memslot,<label>,<class>) expands to
#
#     python3 tools/memslot.py --gb <GB> --label <label> --
#
# which does two things, in this order, and the order is the point:
#
#   1. RESERVES <GB> out of one machine-wide budget (tools/memslot.py's ledger,
#      ~/.gmojo/memslot, MEMSLOT_BUDGET_GB) and WAITS for room before starting
#      anything. This is the half that was missing everywhere: a per-process
#      ceiling says nothing about how many processes may run at once, and on
#      2026-09-29 about thirty compiler processes at 30-43 GB each — every one
#      inside its own ceiling — collapsed the machine until a human killed them
#      by hand.
#   2. Runs the job under tools/memcap.py at exactly the gigabytes it reserved,
#      SIGKILLing the tree and exiting 125 if it goes over.
#
# So a hand-run `make mojoc` and a `make gate` running the same workload queue
# behind each other in the same ledger instead of stacking, and neither can
# exceed what it was given. `MEMSLOT_BUDGET_GB` moves the machine-wide number.
#
# Both numbers come from tools/suite.py (MEMCLASS, via `--prefix`) rather than
# from a value typed into a recipe, which is how the coverage rotted the first
# time: `make mojoc` and `make stage2/mojo` each had their own idea about
# memory and neither had any. It is also empty when MEMLIMIT_GB=0, the
# run-wide "no ceiling anywhere" switch: that has to remove the wrapper, not
# pass it a zero, because `memcap --limit-gb 0` would kill the first process it
# sampled and `memslot --gb 0` would reserve nothing (i.e. admit everything).
memslot = $(shell $(PYTHON) $(CURDIR)/tools/suite.py --prefix memslot $(1) $(2))

# `make -jN` → J=N, where the make in use records a count (GNU Make 4.x).
MAKE_JOBS := $(patsubst -j%,%,$(filter -j%,$(MAKEFLAGS)))
J         ?= $(strip $(MAKE_JOBS))
SUITE      = python3 tools/suite.py
SUITE_J    = $(if $(strip $(J)),-j$(J),)

# One test, or one bucket, by name. `$(call suite,check-gimple)` is the whole
# recipe of every check-* target, which is the point: the recipe used to be a
# copy of the test's input-file list, and those copies drifted.
define suite
	@$(SUITE) $(SUITE_J) $(1)
endef

# ── Dev targets ──────────────────────────────────────────────────────────────
demo:
	echo "3 + 42 + 0xFF" | python3 fire_compiler.py

# Fetch and build Mathlib for the formal proofs (ONCE per checkout).
#
# `lake update` reads lakefile.toml, whose `rev` is Mathlib's `v4.32.2` tag —
# the same Lean as lean-toolchain, which is why it loads.  Its post-update hook
# then runs `cache get`: the prebuilt oleans come from ~/.cache/mathlib when it
# has them (measured here: 8638 files, no download) and are only fetched over
# the network on a cold cache.  Idempotent: a second run is a no-op.
#
# `.lake/` is gitignored (7.4 GB here, and it is a build artifact), so this
# target is what a fresh clone runs before any proof that imports Mathlib or
# uses `aesop`/`norm_num`.  `formal/lean.py::mathlib_lean_path` finds the
# result automatically; nothing else needs configuring.
mathlib:
	python3 tools/fetch_mathlib.py

suite-help:
	@$(SUITE) --list

# Kept because bugs/hard/CODEGEN_bootstrap_resource_blowup.md points here for the
# memory-containment story. The numbers now live in one place — MEMCLASS in
# tools/suite.py, printed by `make check-list` — instead of in a macro here
# that only one target used.
wholeprogram-help:
	@echo "A WHOLE-PROGRAM self-compile (one process, whole transitive closure)"
	@echo "is RESERVED before it starts and CAPPED while it runs, by one macro:"
	@echo "it takes its gigabytes out of a machine-wide budget and WAITS for"
	@echo "room, then runs under tools/memcap.py, which SIGKILLs the process"
	@echo "tree on breach and exits 125. Both halves are needed: a cap with no"
	@echo "reservation is 30 processes each ALLOWED 30 GB, which is not a bound"
	@echo "on the machine at all (that is what happened on 2026-09-29), and a"
	@echo "reservation with no cap is a promise with nothing behind it."
	@echo ""
	@echo "  which ceiling, and why:   make check-list    (MEMCLASS)"
	@echo "  which jobs are capped:    make check-list    (the mem= column)"
	@echo ""
	@echo "      make check MEMLIMIT_GB=96              # raise every ceiling"
	@echo "      make gate  MEMLIMIT_GB=0               # no cap; watch it"
	@echo "      MEMSLOT_BUDGET_GB=64 make gate         # shrink the machine budget"
	@echo ""
	@echo "EVERY job the runner launches is RESERVED and capped, and so is"
	@echo "every build recipe here that compiles a whole closure — 'make mojoc',"
	@echo "'make stage2/mojo', 'make fire.ci', 'make build/system.o' — through"
	@echo "the one \$$(call memslot,LABEL,CLASS) macro, so the answer does not"
	@echo "depend on which recipe someone remembered to wrap. Reserved means it"
	@echo "takes its gigabytes out of ONE machine-wide budget and waits its turn:"
	@echo "a hand-run 'make mojoc' and a running 'make gate' queue behind each"
	@echo "other instead of stacking, which is what 30 processes at 30 GB each"
	@echo "looks like from the inside."
	@echo ""
	@echo "EXCLUSIVE is about interference, not memory: an exclusive job (mojoc,"
	@echo "ab-native, native-dumpfull, stdlib-dylib) is the only thing running"
	@echo "in ITS run, because each writes a shared artifact another job reads"
	@echo "or links. Its reservation is its class like every other job's, and"
	@echo "the machine-wide bound is the ledger's arithmetic over classes that"
	@echo "are measured — a job that genuinely needs the machine to itself is"
	@echo "one whose class is over half the budget, and cannot share it."
	@echo ""
	@echo "Per-file alternative, bounded and reserved per file:"
	@echo "    gmake -j20 aside bside && make compare-a-b"
	@echo "    python3 tools/memslot.py status"

check-plan:
	@$(SUITE) --dry-run $(or $(BUCKET),check)

check-list:
	@$(SUITE) --list

# The everyday green gate: the GIMPLE unit suite, the execution runner, the
# module-cache end-to-end stages, the self-host compile guard, interpreter-vs-
# JIT runtime parity, the link-mode compile guard (the real
# `driver.compile_program` pipeline `mojo.py build` actually uses — distinct
# from every other check here, which drives codegen through the single-
# translation-unit `do_imports=False` inline path; a link-mode-only bug is
# invisible to all of them, see bugs/COMPILE_FAIL_asyncio_futures.md and the
# two bugs/CODEGEN_link_mode_*.md docs, all found this way), and the
# no-new-container-casts allowlist. All parallel, none memory-hungry, minutes.
#
# `make gate` is the wider one: this plus the coro runtime, both stdlib build
# gates, the self-hosted binary's own codegen, and the whole 3-stage
# bootstrap. `native-dumpfull` and the bootstrap stages touch tens of GB, so
# the runner holds the machine still for them rather than trusting the reader
# to know not to run two at once.
check:
	@$(SUITE) $(SUITE_J) check

# The orchestrator's own tests (swarm/registry/reclass/landing). Not part of
# `check`: they exercise git-facing fleet passes, and the everyday loop must
# not spawn git or need a git binary at all.
check-orchestrator:
	@$(SUITE) $(SUITE_J) orchestrator

gate:
	@$(SUITE) $(SUITE_J) gate

# The self-hosted binary's own compiled codegen: build `mojoc`, then the two
# steps that run it. Its own target because it is the one bucket a developer
# runs when they have just touched codegen and want the binary's opinion, and
# because the `mojoc` build is the single most memory-hungry recipe here —
# it now reserves its class out of the machine-wide budget, so a hand-run
# `make native` queues behind a running gate instead of stacking with it.
native:
	@$(SUITE) $(SUITE_J) native

# Self-host defects without a rebuild (tools/ratchet.py, and the working loop in
# doc/SELFHOST_DIVERGENCE_WORKFLOW.md). `ratchet`: the small compiled-vs-CPython
# cases. `ratchet-markers`: read-as-0 names in a kept fire.ci. `ratchet-files`:
# every compiler source, one at a time, an already built binary (SH=, default
# stage2/) against the Python compiler. Run it, and get it clean, BEFORE any
# `make bootstrap`.
# UPDATE=1 records the run as the new known list.
RATCHET_UPDATE = $(if $(UPDATE),--update,)
ratchet:
	@$(SUITE) $(SUITE_J) ratchet-cases
ratchet-markers:
	@test -n "$(FIRE_CI)" || { echo "usage: make ratchet-markers FIRE_CI=<SH>/work/.fire.build/fire.ci"; exit 2; }
	@python3 tools/ratchet.py markers $(FIRE_CI) $(RATCHET_UPDATE)
identity:
	@tools/identity_round.sh $(if $(OUT),$(OUT),build/identity)

# Every .py under ROOTS through both compilers; resumable, see the tool's help.
#   make identity-corpus BINARY=... OUT=... ROOTS='. ../Python-3.15.2' [TREE=...]
identity-corpus:
	@python3 tools/memslot.py --gb 36 --minutes 900 --label identity-corpus -- \
	    python3 tools/identity_corpus.py $(if $(TREE),--tree $(TREE)) run $(BINARY) $(OUT) $(ROOTS)
	@python3 tools/identity_corpus.py $(if $(TREE),--tree $(TREE)) report $(OUT)
ratchet-diffs:
	@python3 tools/ratchet.py diffs
ratchet-files:
	@$(call memslot,ratchet-files,program) python3 tools/ratchet.py files $(if $(SH),$(SH),stage2) $(FILES) -j $(if $(JOBS),$(JOBS),2) --timeout 1800 $(RATCHET_UPDATE)

# Every individual check, still one `make` target each, now a one-line recipe.
# (The old recipes each carried their own copy of the list of files that
# affects the outcome; that list is now one entry per test in the runner's
# registry, and it is what feeds checked_run.py's cache key.)
check-gimple:         ; $(call suite,gimple)
check-runner:         ; $(call suite,runner)
check-modcache:       ; $(call suite,modcache)
check-selfhost:       ; $(call suite,selfhost)
check-runtimediff:    ; $(call suite,runtimediff)
check-linkmode:       ; $(call suite,linkmode)
check-no-new-casts:   ; $(call suite,no-new-casts)
check-coro:           ; $(call suite,coro)
check-examples-parse: ; $(call suite,examples-parse)
# The two self-hosted-binary checks name `mojoc` too: the old recipes had it
# as a Make prerequisite, and dropping it would have turned `make
# check-native-dumpfull` into "dependency not selected" instead of a build.
# select() de-duplicates, so it is still built once.
check-ab-native:      ; $(call suite,mojoc ab-native)
check-native-dumpfull:; $(call suite,mojoc native-dumpfull)
check-stdlib:         ; $(call suite,stdlib-corpus)
check-silent-noop:    ; $(call suite,silentnoop)
check-formal:         ; $(call suite,formal)
check-formal-call:    ; $(call suite,formal-call-proofgen)
check-formal-run:     ; $(call suite,formal-run)
check-formal-dylib:   ; $(call suite,formal-dylib)
check-formal-imports: ; $(call suite,formal-imports)
check-formal-sweep:   ; $(call suite,formal-sweep)
check-formal-x86:     ; $(call suite,formal-x86)
check-formal-x86-model: ; $(call suite,formal-x86-model)
check-formal-x86-endtoend: ; $(call suite,formal-x86-endtoend)

# `check-gimple-runner` was a stray alias for test_gimple_runner.py, which no
# other target referenced and no gate ran; it stays, running what it always ran.
check-gimple-runner:
	python3 test_gimple_runner.py

# The two halves of check-stdlib, kept for the people who use them.
check-stdlib-interp:
	python3 test_stdlib.py --mode interp
check-stdlib-jit:
	python3 test_stdlib.py --mode jit

# Parse and validate the entire stdlib (all .mojo files) — the runner's
# `stdlib-syntax`, which forwards -j so this is the same parallel sweep.
stdlib:
	@$(SUITE) $(SUITE_J) stdlib-syntax

preflight:            ; $(call suite,preflight)

# The test runner's own test. Cheap (synthetic specs, no toolchain), and worth
# running first whenever tools/suite.py itself is what changed: it is the thing
# every other check in this repo is now dispatched through.
check-suite:          ; $(call suite,suite-self-test)

# ── Bootstrap ────────────────────────────────────────────────────────────────
#
# Three-stage self-hosting verification with transitive-closure compilation:
#
#  Stage 1  Python fire.py --dump-full fire.py (single pass, all imports inline)
#             → stage1/fire.ci  (clean, no deduplication needed)
#  stage2/mojo  GCC -fgimple compiles stage1/fire.ci + runtime → compiled binary
#  Stage 2  stage2/mojo --dump fire.py (single-file for individual validation)
#             → stage2/fire.ci  (+ .tok .ast .pyi for all source files)
#  Stage 3  stage2/mojo --dump fire.py  (idempotency: same binary, same output)
#             → stage3/fire.ci  (+ .tok .ast .pyi for all source files)
#  verify   stage1 == stage2 == stage3  for all generated files
#
# The steps, their order, and their memory ceilings are in tools/suite.py's
# `bootstrap` bucket. Two things that used to live here and are worth keeping
# in the reader's head:
#
#  * The transitive `--dump-full` step runs AFTER that stage's per-file dump
#    loop, not before. The loop writes fire.ci for fire.py as a single module,
#    and the closure dump has to be the last writer of that name or stage2
#    links a skeleton with undefined symbols (and `verify` compares a full
#    closure against a skeleton, which is a permanent mismatch rather than a
#    codegen bug — that step was simply missing from stage2/stage3).
#  * `bootstrap-clean` wipes the stage trees first, because `verify` only
#    compares whatever files happen to be sitting in stage1/, stage2/,
#    stage3/ — it never checks that those files correspond to a CURRENT *.mojo
#    source. A stale artifact from an old file set is still present in one
#    stage dir and missing in another, and verify reports a false failure on
#    an unrelated file. A bootstrap is a from-scratch recompile regardless
#    (every source is re-dumped every stage), so this costs nothing.
#
# The heavy steps are memory-capped (MEMCLASS `program`/`stage` in
# tools/suite.py) and hold the machine to themselves. That is new: this used
# to run the same workload as check-native-dumpfull — measured at 55 GB healthy
# and 192 GB when it ran away — three more times with no ceiling at all.
bootstrap:
	@$(SUITE) $(SUITE_J) bootstrap

# The second bootstrap: per-module dylibs, then used (tools/bootstrap_dylib.py).
# Not part of `check`/`gate`.
bootstrap-dylib:
	@$(SUITE) $(SUITE_J) bootstrap-dylib

stage1:
	@$(SUITE) $(SUITE_J) bootstrap-clean \
	    bootstrap-stage1-dumps bootstrap-stage1-transitive

stage2:
	@$(SUITE) $(SUITE_J) bootstrap-stage2-dumps \
	    bootstrap-stage2-transitive

stage3:
	@$(SUITE) $(SUITE_J) bootstrap-stage3-dumps \
	    bootstrap-stage3-transitive

verify:
	@$(SUITE) $(SUITE_J) bootstrap-verify

validate-all:
	@$(SUITE) $(SUITE_J) bootstrap-validate

dump-all-stage1:
	@$(SUITE) $(SUITE_J) bootstrap-stage1-dumps
dump-all-stage2:
	@$(SUITE) $(SUITE_J) bootstrap-stage2-dumps
dump-all-stage3:
	@$(SUITE) $(SUITE_J) bootstrap-stage3-dumps

# ── Build rules ──────────────────────────────────────────────────────────────
# One-step self-host build: `mojoc` is stage2/mojo without the staging, and is
# the binary the `native` bucket's tests run.
#
# The prerequisites are the whole self-host closure ($(SELFHOST_INPUTS) — see
# its definition for why a three-file list was not enough) plus the A3
# coroutine runtime, which `fire.py build`'s link (driver.py) pulls in when
# the compiler's own source contains a generator/async function and which was
# missing here for the same reason: editing it did not rebuild `mojoc`.
#
# `small` (8 GB) is the class, and it is a MEASUREMENT: 3.7 GB peak RSS of the
# whole process tree, read off a `make gate` log by the same memcap that
# enforces the ceiling (tools/suite.py's MEASURED_PEAK_GB). It used to be
# `stage` (96), on the strength of a "55.8 GB healthy peak" that the runner
# does not measure on this tree — the same closure dumped by python is 1.1-1.2
# GB, twice, on two consecutive days — and a 96 GB reservation is a hand-run
# build queueing behind every other job on the machine, in both directions.
#
# It must stay EQUAL to the runner's `mojoc` step's class, and that is not
# tidiness: the runner admits the job for its class and publishes it in
# MEMSLOT_HELD, so a recipe asking for MORE takes a second reservation inside a
# tree the first one already accounts for — which deadlocks rather than fails
# (tools/memslot.py's `covering`). `bside` depends on this target, so
# `ab-bside` (`program`) used to run this recipe at `stage` and queue for 96 GB
# it could never be admitted for. test_suite.py checks the two cannot drift.
# MEMLIMIT_GB=96 raises it; MEMLIMIT_GB=0 removes the wrapper.
mojoc: $(SELFHOST_INPUTS) $(CORO_RUNTIME_SRC)
	@echo "=== Building mojoc from $(MOJO_MAIN) ($(MOJO_OPT)) ==="
	@$(call memslot,mojoc,module) $(PYTHON) fire.py build fire.py $(MOJO_OPT) -o mojoc
	@echo "✓ mojoc ready"

# stage1/fire.ci is written by the runner's stage1 steps (a whole-closure
# python dump: minutes, memory-capped, and the one thing in the chain that
# cannot be cached or skipped). This is not a real rule — it exists so that
# `make stage2/mojo` on a clean tree does the right thing instead of failing
# with "no rule to make target".
stage1/fire.ci:
	@$(SUITE) $(SUITE_J) bootstrap-stage1-transitive

# -ftrivial-auto-var-init=zero: the generated .ci reads some `char *` locals
# before every codegen path has assigned them (a real gap in the self-hosted
# metadata-dict/AST-field type inference, tracked separately — see the bugs
# list / selfhost-shimless-progress memory). Without this flag GCC leaves such
# a read as classic uninitialized-stack garbage, which — since stage2/mojo's
# OWN compiled codegen always runs now (the python3-subprocess fallback was
# removed entirely from gimple_codegen_compile_to_gimple,
# runtime/fire_runtime.c) — was a flaky SIGSEGV in `_declare_var`'s
# `mojo_str_cat` (strlen on a garbage pointer). Zero-init makes the read
# well-defined (NULL), which the codegen's own `_ptr_slot_in_range` guard
# already treats as "no known type" and falls back on safely.
#
# The gcc -fgimple over the 40 MB closure, and this recipe — the way a developer
# gets `stage2/mojo` by hand — used to run it with no ceiling at all, then with
# `stage` (96 GB) on the strength of a footprint probe rather than a
# measurement. Measured, it is 1.2 GB of summed RSS for the whole tree
# (`bootstrap-stage2-cc` in tools/suite.py's MEASURED_PEAK_GB), so the class is
# `tiny` (4 GB) — and it MUST be the same class as the runner's
# `bootstrap-stage2-cc` step, for the reason spelled out at `mojoc` above: the
# runner admits that job for its class and a recipe asking for more deadlocks
# against its own parent. `MEMLIMIT_GB=96` raises it, `MEMLIMIT_GB=0` removes
# the wrapper.
#
# Companion branch: when stage1/fire_gen.cpp is present (dump-full writes it
# beside fire.ci whenever the closure contains C++20-coroutine units -- the
# contextlib host shim's nested async callbacks are the current instance),
# the .ci carries extern declarations for those units and the link must
# include their definitions. Two-step, mirroring driver.py's link-mode
# build: gcc compiles the .ci and the C runtime sources to objects, g++
# compiles the companion and runtime/fire_async_runtime.cpp, and g++ is the
# final link driver (a one-shot g++ invocation would compile the runtime
# .c sources as C++). The object compiles run sequentially under ONE
# memslot reservation (a shell loop inside the wrapper): one reservation
# per object would re-queue behind the fleet for every runtime file.
# No companion -> the legacy one-shot gcc link below, byte-for-byte the
# recipe this replaces.
stage2/mojo: stage1/fire.ci $(RUNTIME_SRC) $(RUNTIME_HDR) $(CORO_RUNTIME_SRC)
	@mkdir -p stage2
	@echo "=== Compiling stage2/mojo from stage1/fire.ci ==="
	@_done=""; \
	if [ -s stage1/fire_gen.cpp ]; then \
	  echo "=== Compiling stage1/fire_gen.cpp companion (C++20 coroutine units) ==="; \
	  $(call memslot,stage2/mojo,small) sh -c '$(BOOTSTRAP_GXX) -std=c++20 $(BOOTSTRAP_OPT) -fPIC -I runtime -c stage1/fire_gen.cpp -o stage1/fire_gen.o && $(BOOTSTRAP_GXX) -std=c++20 $(BOOTSTRAP_OPT) -fPIC -I runtime -c runtime/fire_async_runtime.cpp -o stage1/fire_async_runtime.o && $(BOOTSTRAP_CC) $(BOOTSTRAP_OPT) -fgimple -ftrivial-auto-var-init=zero -I runtime -c -x c stage1/fire.ci -o stage1/fire.o && for _src in $(RUNTIME_SRC) $(CORO_RUNTIME_SRC); do $(BOOTSTRAP_CC) $(BOOTSTRAP_RT_OPT) -I runtime -c $$_src -o stage1/rt_$$(basename $$_src).o || exit 1; done' || exit 1; \
	  _rtobjs="stage1/fire.o"; \
	  for _src in $(RUNTIME_SRC) $(CORO_RUNTIME_SRC); do \
	    _rtobjs="$$_rtobjs stage1/rt_$$(basename $$_src).o"; \
	  done; \
	  $(call memslot,stage2/mojo,small) $(BOOTSTRAP_GXX) $(BIG_STACK_LDFLAGS) -o stage2/mojo $$_rtobjs stage1/fire_gen.o stage1/fire_async_runtime.o || exit 1; \
	  _done="1"; \
	fi; \
	if [ -z "$${_done}" ]; then \
	$(call memslot,stage2/mojo,small) $(BOOTSTRAP_CC) $(BOOTSTRAP_OPT) -fgimple -ftrivial-auto-var-init=zero -I runtime \
	    $(BIG_STACK_LDFLAGS) \
	    -o stage2/mojo \
	    -x c stage1/fire.ci \
	    -x none $(RUNTIME_SRC) \
	    $(CORO_RUNTIME_SRC); \
	fi
	@chmod +x stage2/mojo
	@echo "✓ stage2/mojo ready"

# Dev build (non-bootstrap quick compile) ─────────────────────────────────────
# FORCE (empty recipe, always-out-of-date) rather than an explicit file list:
# fire.ci is do_imports=True whole-program output of mojo.py's entire transitive
# closure (gimple_codegen.py, module_loader.py, fire_compiler.py, ...) — any of
# those can change without mojo.py itself changing, and a stale fire.ci built
# before such a change silently gets reused otherwise (confirmed: caused a
# bare-vs-qualified symbol mismatch after an unrelated codegen.py edit).
#
# `fire.ci` and `build/system.o` are the other two whole-closure compiles in
# this file — the `--dump-full` that `mojoc`/`stage2/mojo` also start, and the
# `gcc -fgimple` over the 40 MB it writes — and both ran uncapped, so the rule
# applied here is the one that does not rot: every recipe in this file whose
# workload is a whole-closure compile goes through `$(call memslot,...)`, and
# test_suite.py fails the build if a new one does not.
.PHONY: FORCE
FORCE:

fire.ci: $(MOJO_MAIN) FORCE
	$(call memslot,fire.ci,tiny) env PYTHONPATH=. $(PYTHON) fire.py --dump-full $(MOJO_MAIN) 2>/dev/null

build/system.o: fire.ci
	@mkdir -p build
	$(call memslot,build/system.o,tiny) $(BOOTSTRAP_CC) -fgimple -I runtime -c -o $@ -x c fire.ci

build/fire_runtime.o: $(RUNTIME_SRC) $(RUNTIME_HDR)
	$(BOOTSTRAP_CC) -I runtime -c -o $@ $(RUNTIME_SRC)

# A3 stack-switch coroutine runtime (doc/COROUTINE.html §5.5: the default
# generator/async backend now) — this dev build has the identical gap
# stage2/mojo's own recipe had (see CORO_RUNTIME_SRC's own comment above):
# mojo.py's own source has a generator (e.g. gimple_gen_coro.py's `_walk`),
# so `build/system.o` genuinely references __fire_coro_yield_i/__firegco_*
# once compiled, with nothing on this link line to satisfy it.
build/fire_coro.o: runtime/fire_coro.c
	@mkdir -p build
	$(BOOTSTRAP_CC) -I runtime -c -o $@ $<

build/fire_coro_gen.o: runtime/fire_coro_gen.c
	@mkdir -p build
	$(BOOTSTRAP_CC) -I runtime -c -o $@ $<

build/fire_async_sched.o: runtime/fire_async_sched.c
	@mkdir -p build
	$(BOOTSTRAP_CC) -I runtime -c -o $@ $<

build/fire_coro_ctx.o: $(CORO_ARCH_SRC)
	@mkdir -p build
	$(BOOTSTRAP_CC) -I runtime -c -o $@ $<

CORO_RUNTIME_OBJS = build/fire_coro.o build/fire_coro_gen.o build/fire_async_sched.o build/fire_coro_ctx.o

build/fire: build/system.o build/fire_runtime.o $(CORO_RUNTIME_OBJS)
	@mkdir -p build
	$(BOOTSTRAP_CC) $(BIG_STACK_LDFLAGS) -o $@ build/system.o build/fire_runtime.o $(CORO_RUNTIME_OBJS)
	@chmod +x $@
	@echo "build/fire linked successfully"

# ── aside/bside/compare-a-b: per-file self-host A/B sweep at scale ───────────
# This one really is Make's job, and the reason is worth keeping: each file
# needs its own real target so `-j` parallelizes at the file level rather than
# inside one Python process, and the two sides are ~780 independent compiles
# that must all finish before the comparison means anything. It is also why
# the runner's `ab` bucket uses driver='make' for these three steps.
#
# check-native-dumpfull's whole-transitive-closure self-compile is the only
# other test of the self-hosted BINARY's own codegen, and it is a single
# all-or-nothing process: dangerous to run repeatedly (see
# bugs/CODEGEN_noshim_dumpfull_preexisting_divergence.md's 2026-09-15 retry,
# 230 GB RSS) and uninformative when it fails — one diff offset for the WHOLE
# program. This decomposes the same python-vs-native question into one
# `--dump` (do_imports=False, no transitive-closure accumulation) per file, so
# each compile is a bounded, independent process and a crash on one file
# cannot take down the sweep.
#
# Usage: `make -j20 aside bside && make compare-a-b` — prints only FAIL: lines
# (see tools/ab_compare.py's own docstring for the failure categories) plus a
# totals line; no PASS output by design, since the intended workflow is to
# sweep once at scale, then work the FAIL list by hand, one file at a time.
# `make ab-clean` before a full re-sweep after any compiler-source change
# (per-rule Make caching only tracks each rule's own input file + mojoc, not
# the whole compiler source graph).
#
# `-j20` here is twenty concurrent COMPILES of files drawn from this compiler's
# own sources, where one `--dump` has been measured at 15-30 GB. So each
# per-file job RESERVES its class out of the machine-wide budget before it
# starts (tools/ab_run_one.py, `memslot.Slot`): the width `-j20` asks for and
# the memory the machine can give are now separate numbers, and the second one
# wins — four at a time on a 96 GB budget, not twenty. Make's job server still
# decides how many are *ready*; the ledger decides how many run.
#
# The one place that does NOT apply is `tools/suite.py ab`, whose `ab-aside` /
# `ab-bside` jobs already reserved `program` for the whole `make` tree and hand
# it down: a reservation covers its own tree, so the per-file ones are served
# from it instead of double-claiming, and the tree cap of 55 GB is what bounds
# that sweep. Nothing in the gate runs it.
ab.mk: tools/gen_ab_makefile.py tools/ab_filelist.py
	python3 tools/gen_ab_makefile.py > ab.mk

-include ab.mk

.PHONY: aside bside compare-a-b ab-clean
aside: ab.mk $(ASIDE_TARGETS)
bside: ab.mk mojoc $(BSIDE_TARGETS)
compare-a-b:
	python3 tools/ab_compare.py
ab-clean:
	rm -rf aside bside ab.mk .ab_locks

# ── Packaging ────────────────────────────────────────────────────────────────
tar: mojo.tar.gz
mojo.tar.gz:
	-tar cfz mojo.tar.gz $$(cat files.txt files-rest.txt 2>/dev/null)
	-echo tar done

# ── Clean ────────────────────────────────────────────────────────────────────
clean:
	rm -rf build stage1 stage2 stage3 *.ci *.tok *.pyi *.ast *.o

clean-bootstrap:
	rm -rf stage1 stage2 stage3
	@echo "Note: all *.mojo files preserved (hand-edited source files)"
