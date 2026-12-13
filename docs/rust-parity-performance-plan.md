# Rust parity & performance plan: tiny benchmarks, nanosecond accounting, and the road to same-or-better

**Status:** plan (2026-12-12). This document defines the work; it contains **no
results and no performance claims**. Every claim this programme eventually
publishes must link to a case id in `tools/rustbench/`, a commit, and the
machine + flag matrix it was measured under (§12).

**One-sentence goal:** for every tiny, isolatable thing Rust programs do,
produce the equivalent Fire (Python-source) program, measure both at
nanosecond / cycle resolution, and drive Fire to **same-or-better** — by fixing
*our* wiring (type solver, codegen shapes, runtime helpers, gcc flags we hand
gcc), and by documenting, with evidence, the residue that is genuinely
gcc's responsibility.

---

## 1. Non-goals and ground rules

1. **We do not patch gcc.** We may change: generated C shapes, helper
   inlining/attributes, *which* gcc flags we pass, TU splitting, PGO use,
   and documented gcc limitations (§9.3). If measurement shows the loss is
   inside gcc's own codegen (register allocation, vectoriser quality) given
   identical C, we record a gcc-limitation entry and move on.
2. **No asymmetric comparisons presented as fair.** Release-vs-release is
   the headline; best-vs-best is allowed only when labelled as such, with
   both flag sets printed (§4). Rust-debug vs Fire-`-O0` (or vice versa)
   is a labelled diagnostic row, never a headline.
3. **No win by semantics change.** A faster Fire program that diverges
   (wraps instead of bignum, skips UTF-8 validation, leaks the drop) is a
   correctness failure, not a benchmark result. Semantic equivalence is
   contracted per case (§5.2) and checked before timing (§6.3).
4. **No cherry-picked sizes.** Every case sweeps size (§7); the headline is
   the named size class, and the full sweep ships in the results JSON.
5. **Refusals are data, not wins.** Where Rust *rejects* a program (borrow
   checker, trait bounds) and Fire accepts it, that is scored on a separate
   diagnostics/soundness scoreboard (§8), never counted as a Fire speed win.

## 2. Starting point (measured on this tree, 2026-12-12)

| Fact | Evidence |
|---|---|
| Python corpus to mirror: **296 programs**, 7 categories | `tools/pydiff_corpus/{classes 41, containers 42, flow 43, funcs 42, min 47, params 41, strings 40}` |
| Backend: Python → GIMPLE → C → **gcc**; runtime is one C file | `gimple_codegen.py` (8,784 lines), `runtime/fire_runtime.c` (28,561 lines) |
| **Build default is `-O0`**; only the dylib path defaults `-O2` | `driver.py:222` (`opt or '-O0'`), `fire.py:1357`, `driver.py:475-492` |
| Fixed-width provenance exists but is partial | `_fw_locals/_fw_temps/_fw_globals`, single-store const locals (`gimple_codegen.py`, `mojo/middle/boundnames.py`); residual bug docs for struct fields / call returns |
| Escape analysis exists; ownership freeing is emitted per-site | `mojo/middle/solvers.py` (`_scan_for_escaping`), many `*_frees_fresh_*` tests |
| **No saturating/wrapping/checked arithmetic spelling** found in compiler/runtime/stdlib sources (grep, 2026-12-12; vendored `.pixi/` headers excluded) | §10 worked example |
| SIMD width plumbing exists; no atomics/threading surface found in runtime | `mojo/middle/simd_width.py`; §7.11 audits and prices these |
| Toolchain on the dev machine | `gcc-mp-15 15.3.0`, `rustc/cargo 1.100.1` (Homebrew), `arm64`, Python 3.15.2 |

The single largest known headwind is row 3: Rust release is `-O3`-class,
Fire build is `-O0`. Phase 0 measures the flag matrix before any codegen
work, so we never "fix" in codegen what a flag already fixes — and never
credit a flag change as a compiler improvement.

## 3. Verdict bands and equivalence classes

Every case ends in exactly one verdict per size class:

| Verdict | Meaning (median of §6, ratio Fire/Rust time) |
|---|---|
| `WIN` | ≤ 0.95 (Fire at least 5% faster) |
| `PARITY` | 0.95 – 1.05 (inside the noise band; also the band we must *prove* we are inside, §6.4) |
| `LOSE` | 1.05 – 1.25 |
| `LOSE-BIG` | > 1.25, or a worse asymptotic class at the largest size |
| `BLOCKED-SEMANTIC` | no equivalent program exists (§5.2 classes below) |
| `GCC-LIMIT` | loss persists at identical generated-C quality; evidence attached (§9.3) |

Equivalence classes (declared in each case manifest, §5.3):

- `EXACT` — same observable semantics, including overflow/error behaviour.
- `REFUSED-DIVERGENT` — Rust rejects (borrow/type/lifetime), Fire accepts.
  Scored in §8 only.
- `FIRE-ONLY` — Python feature with no Rust analogue (dynamic dispatch on
  unannotated values, automatic bignum). Benchmarked against the closest
  Rust construction (e.g. `num-bigint`) and labelled non-exact.
- `RUST-ONLY` — Rust feature with no Fire equivalent yet. Each is a
  backlog entry with an owner (§9/§10), not a silent omission.
- `MODE-DECLARED` — equivalence holds only under a declared mode, e.g.
  Rust release wrapping overflow ≡ Fire `Int64`-annotated fixed-width
  spelling. The mode is part of the case name.

## 4. Flag matrix (the only fair fights)

Both sides are built under a named profile; a results row always carries
both profile names. Headline profile pair: `R3` vs `G3` (release-class).

| Profile | Rust (`cargo`/`rustc`) | Fire/gcc |
|---|---|---|
| `debug` | `opt-level=0`, overflow checks on, debug assertions on | `-O0 -g` (today's build default) |
| `R2`/`G2` | `opt-level=2` | `-O2` |
| `R3`/`G3` (headline) | `opt-level=3`, `codegen-units=1` | `-O3 -flto=auto -fno-semantic-interposition` |
| `best` | `R3` + `lto=fat`, `panic=abort` (labelled), `target-cpu=native` | `-O3 -flto -march=native`-equivalent (`-mcpu=native` on arm64 gcc), `-fprofile-use` when a profile exists (§9.2) |
| `size` | `opt-level=z/s` | `-Os` |

Notes that must accompany published numbers: Rust release still inserts
overflow checks unless the profile disables them — `MODE-DECLARED` cases
state which; `panic=abort` changes code layout and is never mixed silently
into `R3`; on arm64, gcc `-march=native` is spelled `-mcpu=native`, and
the exact spelling used is recorded in the results JSON (§6.5).
The `-O0` Fire default is itself a Phase-0 finding to re-litigate with
data: if `G3` dominates, the plan's recommendation (owner decision, §13)
is whether `fire.py build` should default to release-class flags.

## 5. Corpus design

### 5.1 Two corpora, one manifest

1. **`tools/rustbench/corpus/` — the mirror corpus.** One Rust program per
   `tools/pydiff_corpus` program (296 cases), same category/name:
   `containers/07_list_append_extend.py` ↔ `containers/07_list_append_extend.rs`.
   The Python side is the *existing* pydiff file, reused as-is wherever it
   already isolates the operation; where a pydiff case is a correctness
   vignette rather than an isolatable op, a `bench_*` sibling is added
   next to it rather than rewriting the correctness corpus.
2. **`tools/rustbench/rustonly/` — the Rust-first corpus.** Features Rust
   has that pydiff never needed: borrow/lifetime shapes, trait objects,
   atomics, const generics, niche layouts, SIMD, `Drop` ordering,
   allocation-failure. Each case carries either a Fire equivalent or an
   explicit `RUST-ONLY` backlog entry (§3). This corpus is the "expansive
   list of rust code" the programme is named for; the mirror corpus alone
   would only ever test the intersection.

### 5.2 Equivalence contract per case

Each case states, in its manifest: the input (seeded, identical bytes on
both sides), the operation under test (one op, §7), the declared mode
(overflow mode, panic mode, hash seed), and the sink (a checksum printed
once after timing, §6.2). Cases whose honest equivalent needs a
precondition Rust enforces statically (e.g. "index is in bounds", "str
slice lands on a char boundary") write the precondition down and
benchmark the *checked* Rust form against the Fire form that carries the
same check — never the unchecked Rust form against the checked Fire one.

### 5.3 Manifest schema (one file per case, `*.toml`)

```toml
id = "containers/07_list_append_extend"      # mirrors pydiff path
equiv = "EXACT"                              # §3 classes
op = "Vec.push amortised"                    # §7 taxonomy entry id
sizes = [0, 1, 4, 16, 64, 256, 4096, 65536]  # swept, not chosen
seed = 0xC0FFEE
mode = { overflow = "wrap-release", hash = "fixed" }
rust = { fn = "bench_push", file = "containers/07_list_append_extend.rs" }
fire = { fn = "bench_push", file = "../../tools/pydiff_corpus/containers/07_list_append_extend.py" }
note = "append-only; growth policy is part of the measurement"
```

Case ids use the §7 taxonomy prefix (`arith/`, `borrow/`, `gcc/`…) when a
case has no pydiff mirror, so results sort by feature the way users will
read them.

## 6. Harness and measurement (nanoseconds, cycles, allocations)

### 6.1 Shape: in-process batching, process-level replication

Tiny ops run in **microseconds or less**, so process-per-measurement
timing would measure `exec`+linker, not the op. Each bench binary
therefore contains the harness loop (Criterion-style, hand-rolled, no
external crates on the Rust side; a small C/Python-shared convention on
the Fire side):

1. **Calibrate:** run the op with doubling batch `N` until one batch
   takes ≥ 100 ms (or `N` hits 2^31). Record `N`.
2. **Time:** `M = 9` batches, timer = `clock_gettime(CLOCK_MONOTONIC_RAW)`
   (Linux) / `mach_absolute_time` (macOS), converted to ns.
3. **Report:** `ns_per_op = median(batch_ns) / N`, plus the full batch
   list in the JSON (no hidden trimming; min is reported alongside).
4. **Replicate at process level:** the runner (`tools/rustbench/run.py`)
   launches each binary ≥ 5 times, **interleaved ABAB** (Rust, Fire, Rust,
   Fire…) so thermal/turbo drift hits both sides equally, on an
   otherwise idle machine (memslot budget respected; runs never overlap
   the gate).

Empty-loop overhead is measured per binary per session and recorded;
`ns_per_op` is *not* silently overhead-subtracted — both raw and
overhead-subtracted values ship in the JSON.

### 6.2 Anti-cheat: sinks, black boxes, identical inputs

- Every op's result folds into a `u64` checksum (wrapping add/xor of the
  relevant words) returned from the timed fn; the binary prints one line:
  `id checksum ns_per_op cycles_per_op allocs bytes_alloced N`.
  Rust uses `std::hint::black_box`; Fire relies on the checksum escaping
  to `print` after timing (verified in Phase 1 by a deliberately-dead
  variant that must be caught by checksum mismatch).
- Inputs are generated from the manifest seed by a tiny shared
  splitmix64/xorshift routine implemented identically in Rust and in
  Python, generated **before** timing, outside the timed region.
- HashMap cases use a fixed-seed hasher on the Rust side
  (`BuildHasherDefault`) and the equivalent fixed seed on the Fire side;
  per-process random hash keys would otherwise add unbounded variance
  and hide a real algorithmic delta. This is declared in `mode.hash`.

### 6.3 Correctness gate before any timing

A case is timed only if, at every size: stdout checksums match exactly,
exit codes match, and (Fire side) the interpreter oracle agrees on the
same program (`python3 fire.py run` vs CPython is already gated by
`test_interp_oracle.py`; rustbench reuses that verdict per case).
Allocation counts (§6.6) are compared for equality-class too: a case
where Fire allocates 3× but wins on time is reported as exactly that,
never rounded into a silent win.

### 6.4 Statistics and the "one cycle slower" question

The user-visible question is *"is it even one cycle slower?"*, so the
runner reports, per case and size: median `ns/op`, `p10/p90`, and
**cycles/op** where a cycle counter exists:

- Linux x86-64 / arm64 with `perf_event_open`: true `cycles` and
  `instructions` per batch → `cycles/op`, `instr/op`, IPC. This is the
  gold tier and the reason a Linux runner is in §13's decisions.
- macOS dev machines (no user PMU access): cycles/op is *derived* —
  `ns/op × calibrated_GHz`, where calibration is a measured spin-loop
  (count iterations in a timed 100 ms window) sampled at session start
  and recorded in the JSON. Derived cycles are labelled `cycles_est`
  and never quoted to more than 2 significant figures.
- Verdict bands (§3) are applied to the *process-replicated medians*,
  and a `PARITY` verdict additionally requires the inter-process spread
  (IQR/median) < 5%; otherwise the verdict is `NOISY — rerun`, which is
  a failing state for the nightly (§11), not a quiet pass.

Worked reading of a result row: `arith/i64_addwrap @10⁶: rust 0.31 ns/op
(≈1.0 cyc), fire 1.24 ns/op (≈4.0 cyc) → LOSE-BIG, Δ≈+3 cycles/op —
one boxed-word call per add; see gcc/06`. That delta, in cycles, is the
unit every optimisation in §9 is justified in.

### 6.5 Environment record (stamped into every JSON)

`rustc --version`, `gcc --version`, both full flag strings, `uname -a`,
CPU model + core count, `sysctl` perf-level info (macOS) / governor
(Linux), ambient load average at start, git commit of the tree, and the
manifest hash. A row without an environment record is not publishable.

### 6.6 Allocations and bytes

Time alone rewards leaking. Rust side: a counting `GlobalAlloc` wrapper
in the harness template. Fire side: counting via the runtime's existing
alloc census hooks (`runtime/fire_alloc_census.h`) exposed to the bench
printout, plus `malloc` interposition as a cross-check in Phase 1.
Reported per op: `allocs/op`, `bytes/op`, peak RSS delta of the process.
A `WIN` with `bytes/op` 10× the Rust side is demoted to a flagged row
(`WIN*` in publications) until explained.

## 7. Taxonomy: the tiny benchmarks (what "everything Rust can do" means, enumerated)

Each row is one bench family; the manifest instantiates it per type/size.
Sizes sweep `0,1,4,16,64,256,4k,64k,1M` unless the op is scalar (then the
batch `N` sweep of §6.1 applies). "Fire spelling" is the Python-source
form under test; where none exists yet, the row names the backlog item.

### 7.1 `arith/` — scalars, overflow modes, bit tricks

| Family | Rust forms | Fire spellings under test |
|---|---|---|
| Widths × ops | `i8..i128, u8..u128` × `+ - * / % << >>` | unannotated `int` (bignum path), `Int64`/`Int8`… annotations (fixed-width path), per width |
| Overflow modes | wrapping, checked (`Option`), saturating, overflowing (flag), `div_euclid/rem_euclid`, `abs`, `pow`, `min/max/clamp` | wrapping ≡ `@Int64` fixed-width (`MODE-DECLARED`); **saturating/checked: no spelling yet → §10 gap G1** |
| Bit ops | `& \| ^ !`, `rotate_left/right`, `swap_bytes`, `reverse_bits`, `count_ones/zeros`, `leading/trailing_zeros`, `bit_reverse` | operators; gaps named per missing spelling |
| Widening/narrowing | `widening_mul`, `checked_mul`→`u128`, `as` casts, `clamp` | `int()` conversions, annotation boundaries |
| Floats | `f32/f64` arith, `sqrt`, `sin/cos/exp/log`, `fma`, classification (`is_nan`…), `round/floor/ceil/trunc`, float↔int casts (saturating in Rust!), `to_bits/from_bits`, `total_cmp` | operators, `math.*`, casts; Rust float→int saturates, Fire must match or declare mode |
| Mixed | int↔float compare/convert (exactness!), `i64 as f64` lossy | pydiff `min/float_arith.py`, exact bigint-vs-double compare |

Scalar headline cases are the canary: `i64` add/mul/div in a register
must cost ~1 cycle/op in both. Any delta here is pure wiring (boxed word
+ runtime call vs inline op) and is fixed before anything exotic (§9).

### 7.2 `flow/` — control, pattern matching, closures, iterators

`if`/`match` on literals, ranges, or-patterns, guards, nested
destructuring, slicing patterns; `while`/`for`/`loop` with
`break`/`continue`/labelled breaks; recursion (depth sweep, tail-shape);
closures `Fn/FnMut/FnOnce` (call cost, capture cost, escaping vs
non-escaping); iterator adapters chained (`map/filter/fold/zip/enumerate/
chain/flatten/take_while`) lazy vs Fire eager list-comp/`map` (declared
non-exact where evaluation order can be observed); `Option`/`Result`
`?`-propagation happy path and error path (§7.8).

### 7.3 `data/` — layout, structs, enums, containers

| Family | Rust | Fire |
|---|---|---|
| Structs | field access, packing (`repr(C)` vs `repr(Rust)` reorder), nested structs, arrays of structs vs struct of arrays | classes, `struct` defs, field reads/writes (fw-provenance residuals are known here) |
| Enums/unions | tag-checked match, **niche optimisation** (`Option<&T>`, `Option<Box<T>>`, `NonZero` = pointer-sized), enum-in-struct layout | `Optional` fields, tagged containers; niche question → gap G4 |
| Tuples/arrays | tuple destructuring, `[T; N]` stack arrays, slice indexing with/without bounds check | tuples, lists; bounds-check cost isolated per access kind |
| `Vec`/`String` | push/pop amortised, `with_capacity`, reserve, insert/remove at index, `swap_remove`, extend, drain, shrink | `list.append/pop/insert/...` (pydiff `containers/01–12, 33–34`) |
| Maps/sets | `HashMap`/`HashSet` get/insert/contains/iterate (fixed seed, §6.2), `BTreeMap` ordered ops | `dict` incl. the int-key `_kw` twins (pydiff `containers/13–22, 36`) |
| Other std | `VecDeque`, `BinaryHeap`, `LinkedList`, `Box`, `Rc/Arc` refcount inc/dec, `Cow` | `collections` counterparts; `Rc` clone cost vs Fire refcount-on-store cost |
| Sorting/search | `sort`/`sort_unstable`, `binary_search`, `dedup`, `partition`, `rotate`, `windows/chunks` | `sorted/list.sort/min/max/sum` (pydiff `containers/10, 29–30`) |

Every container row reports `allocs/op` and `bytes/op` (§6.6) — growth
policy (Rust `Vec` doubling vs Fire list growth) is part of the result,
and a divergence there is a wiring fix candidate, not a footnote.

### 7.4 `str/` — strings and text

Byte-length vs char-length, `chars()` vs `bytes()` iteration, indexing
(byte index in Rust — slicing a non-boundary panics; char index in
Python — declared mode), concat/`push_str`, `format!` vs f-strings/
`%`-format (pydiff `strings/01–16`), `split/trim/case/replace/join`,
parse `i64`/`f64` from text, `to_string`/repr, non-ASCII (2/3/4-byte
UTF-8) sweeps where Rust pays validation Fire may skip — and Fire must
pay it too wherever semantics require it (§1.3).

### 7.5 `generic/` — generics, traits, dispatch

Generic fn/struct instantiated at 3+ concrete types (is there
per-instantiation overhead?); trait-bounded calls; **trait objects**
(`dyn Trait` vtable call per op) vs static dispatch; blanket/impl
resolution; const generics `[T; N]`; operator overloading via traits
(`Add`, `Index`, `Deref` — Deref is a *zero-cost* claim to verify on
both sides); `Iterator` implemented by hand vs adapters (§7.2).
Fire axis: same program unannotated (dispatch solver path), annotated
(static path), and via `Protocol`-style typing where available — the
*annotation delta* per case is a headline number for the type solver (§8).

### 7.6 `borrow/` — ownership, borrowing, lifetimes, drop (see also §8)

Move vs copy vs clone cost; `&T` shared borrow pass (no inc/dec);
`&mut` exclusive pass; disjoint field borrows; reborrow; last-use ends
the borrow (NLL shape); `Box` move/drop; `Rc`/`Arc` inc/dec on
clone/drop; `RefCell` borrow-flag check; `Cell` copy-out; `Cow`
borrowed-vs-owned arms; `Drop` impl cost + drop-order side effects;
stack-allocated-after-escape-analysis vs heap (the Fire escape solver's
whole purpose — priced here). Compile-fail shapes live in §8.2, not here.

### 7.7 `mem/` — allocation behaviour

`Vec::new`+first-push, `Box::new` stack-to-heap, `String` from literal,
repeated alloc/free churn (allocator fast path), large alloc (> mmap
threshold), alloc-failure = abort path (labelled, not timed as a win),
`mem::forget`/`ManuallyDrop` (leak-vs-win honesty check), zero-size
types (ZST alloc = free in Rust; Fire singleton cost measured).

### 7.8 `err/` — errors, panic, unwind

`Result`/`Option` `?` happy path (must be ~free) and `Err` path;
`unwrap`/`expect` panic cost; `panic!` unwind through 3 frames vs
`panic=abort` (labelled profiles only); Fire `try/except` raise+catch
cost and zero-cost-when-no-raise cost (exceptions via setjmp-style
runtime vs Rust `Result`); `main -> Result` exit-code path; error
boxing (`Box<dyn Error>`) alloc cost.

### 7.9 `conc/` — threads, atomics, channels, locks

Thread spawn+join (scoped threads), channel send/recv ping-pong
(`mpsc` + a zero-dep comparison), uncontended/contended `Mutex`,
`RwLock` read path, atomics (`load/store/fetch_add/compare_exchange`)
at relaxed/acquire/release/seq-cst, `Arc` clone across threads,
`OnceLock`/`LazyLock` first-access vs steady-state. Fire surface today:
coroutine runtime (`runtime/fire_coro*`) is single-threaded; threads/
atomics spellings are audit items (§13) — rows land as `RUST-ONLY`
backlog until a spelling exists, except coro ping-pong, which benchmarks
now against Rust `async` (§7.10).

### 7.10 `async/` — futures and coroutines

Future poll-to-ready cost, `async` fn call cost, `.await` suspension +
resume (state-machine step), channel ping-pong in async form, task
spawn. Rust side: hand-rolled `Future` + `block_on` in the harness (no
tokio dependency in the baseline; tokio is a labelled variant if ever
needed). Fire side: generator/coroutine runtime paths. This family
double-checks §7.9's line: cooperative scheduling is **not** threads.

### 7.11 `simd/` + `ffi/` — vectors and the C boundary

Portable SIMD (`std::simd` is nightly — flagged; stable `core::simd`
shapes via arrays + autovectorisation are the baseline), widening
narrowing ops, horizontal reductions; Fire: `simd_width.py` vector
types + autovectorised loops over typed lists. FFI: `extern "C"` call
overhead (empty fn), `repr(C)` struct pass/return by value (sret),
varargs, callback through fn pointer, panic-across-FFI is UB in Rust
(declared, not benchmarked). FFI rows are where gcc-vs-LLVM ABI lowering
differences legitimately appear — prime `GCC-LIMIT` candidates (§9.3).

### 7.12 `gcc/` — wiring-only microbenchmarks (our flags, gcc's code)

These isolate §9 from language features: empty fn call (direct/indirect/
PLT), `static inline` helper vs out-of-line runtime call per op,
`__builtin_expect` branch layout, restrict-pointer loop, loop over
`int64_t*` with/without aliasing hints, memcpy/memset small sizes,
`switch` jump tables, function alignment padding. Each is the *same C*
compiled by gcc under the §4 matrix; the Fire question is which shape our
codegen emits today, measured by pointing the same bench at our
generated C.

## 8. The type-solver / borrow-checker programme (parity of *guarantees*, priced in cycles)

Rust's headline advantage is not speed — it is that borrowing, moving,
and drop are *proven* at compile time, so the generated code carries no
refcount traffic for the common case. Our equivalent claim must be
earned in three separately-scored layers:

### 8.1 Inference precision census (the precondition for every borrow win)

Before benchmarks, measure on the pydiff corpus + the stdlib-compile
corpus: % of params proven non-escaping (borrowable), % of locals proven
non-escaping (stack-allocatable, free-elidable), % of container elements
with proven static kind (the `_kw`-twin and fw-provenance machinery
already exploit this locally — `mojo/middle/solvers.py`,
`boundnames.py`, `infra_infer.py`). Gate: the census tool
(`tools/rustbench/census.py`) runs in CI; a precision regression blocks
like a test failure. Targets per layer are set after the first census,
not before — no invented percentages.

### 8.2 Soundness/diagnostics scoreboard (compile-fail corpus)

`tools/rustbench/compilefail/` holds the Rust-rejected shapes: use-after-
move, double `&mut`, borrow across free, move out of borrowed content,
lifetime-too-short return, `Send` violation. For each: does Fire's
typed subset *reject with a comparable diagnostic*, accept-and-run-
correctly (documented divergence), or accept-and-misbehave (bug)?
Scoring is honest-labelling, not speed: `REJECTS / ACCEPTS-SOUND /
ACCEPTS-UNSOUND`. The typed/annotated subset is the enforcement surface;
unannotated Python keeps runtime checks and is scored there too, so the
boundary is data, not vibes.

### 8.3 The performance payoff rows

Each §7.6 `borrow/` case is run in three Fire spellings — unannotated,
annotated (borrow-proven), and annotated-with-explicit-move/consume where
the language offers it — against the Rust shape. The deltas answer, in
cycles: what does a borrow cost us today (refcount inc/dec? clone?
free?), what does last-use drop elision save, what does escape-analysis
stack allocation save vs `Box`? Optimisation order follows the largest
measured delta (§9), not the prettiest theory.

### 8.4 Staged solver upgrades (each gated by §8.1 + §8.2, never by hope)

1. **Widen fw/escape evidence** along paths the census shows are common:
   struct fields (known residual), call returns, container element kinds
   behind proven-homogeneous containers.
2. **Borrow-shaped parameters:** an annotation surface for
   borrow-vs-consume on parameters of typed functions, lowering to
   no-inc/no-free calls where proven (the `non-escaping` tests are the
   seed corpus).
3. **Last-use drop elision:** free-at-last-use needs the solver to prove
   the use is last; where unproven, keep today's safe free and count it.
4. **Refusal diagnostics** for the compile-fail corpus, one shape at a
   time, each pinned by a test in the 8.2 harness before it is claimed.

## 9. Optimisation playbook: our wiring into gcc (not gcc itself)

Ranked by expected delta-per-effort; each item lands only with its
bench family moving and the §11 ratchet green. Items are *hypotheses
ranked by the Phase-0 matrix*, re-ranked by data.

### 9.1 Flags first (Phase 0, days not weeks)

Measure the full §4 matrix on the seed corpus (§12) and publish the
table *including compile time*. Candidates beyond `-O3`: `-flto` over
program+runtime (runtime compiled per-program today as separate units —
LTO is the wiring that lets gcc inline runtime helpers across the
boundary), `-mcpu=native`, `-fno-semantic-interposition`, function/data
sections + `--gc-sections`, `-ftrivial-auto-var-init=zero` is already
passed (keep; cost it once in `gcc/`), visibility (`-fvisibility=hidden`
on the runtime with explicit exports) enabling interposition-free
inlining. **Decision output:** the `fire.py build` default profile (§13).

### 9.2 Codegen shapes we control

- **Hot scalar ops must not be runtime calls.** Where fw provenance
  proves a plain `int64_t`, emit the operator (machinery exists);
  extend proof coverage per §8.4.1. The `arith/` canary quantifies the
  remaining boxed-call tax in cycles/op.
- **Helpers as `static inline` in a generated header** for the top
  runtime hot spots (word-tag dispatch, dict slot read — the `_kw`
  twins pattern generalised), so `-O3` inlines them; out-of-line copies
  kept for cold paths. Measure with `gcc/` family before/after.
- **Hints we can emit:** `restrict` on freshly-minted buffers, `likely`
  on tag/length checks, `__builtin_assume_aligned` where alignment is
  proven, `__attribute__((hot/cold))` splitting error exits from hot
  loops, alignment of loop heads. Each hint is a separate bench row —
  hints that don't move cycles get removed, not kept as folklore.
- **Vectorisation reports as a gate:** `-fopt-info-vec-optimized` (and
  `-missed`) over the `simd/` + typed-loop families; a missed-vectorise
  on a typed loop is a codegen-shape bug (aliasing, early-exit) until
  proven gcc's.
- **PGO:** two-stage build (`-fprofile-generate` → run corpus →
  `-fprofile-use`) as the labelled `best` Fire profile; PGO stability
  (profile mismatch warnings = rebuild, never silently stale) is part
  of the wiring to own.

### 9.3 The gcc-responsibility boundary (documented limitations)

A loss is recorded as `GCC-LIMIT` only with all of: (a) the same C
compiled by gcc-15 vs the Rust/LLVM output disassembly side by side
(`objdump -d`, normalised), (b) the §4 matrix showing no flag closes
it, (c) a one-paragraph limitation entry in
`docs/gcc-limitations.md` (new, created by Phase 2) naming the gcc
pass/heuristics at fault (e.g. vectoriser, if-conversion, scheduling),
the affected bench ids, and the size of the residual in cycles/op.
Without (a)–(c) it stays `LOSE` and ours to fix. This boundary is what
keeps "gcc's fault" from becoming an excuse category.

## 10. Gap backlog seeded by the audit (worked examples of the process)

- **G1 Saturating/checked/wrapping arithmetic.** No spelling found
  (§2). Process: (1) audit stdlib dtype surface for the intended
  spelling (`Int64.saturating_add`? operator? builtin?); (2) decide the
  Python-source surface (§13); (3) lower via gcc builtins —
  `__builtin_add_overflow` returns the flag; saturation is then
  branchless select/`max` on overflow, letting gcc emit `cmov`/
  `csel` (arm64) rather than a runtime call — verify in `arith/` +
  `gcc/` disassembly; (4) bench vs Rust `saturating_add` at 3 widths.
  Rust float→int casts saturate too; Fire cast semantics get the same
  treatment or an explicit `MODE-DECLARED`.
- **G2 Borrow diagnostics** (§8.2 seed corpus).
- **G3 Atomics/threads surface** (§7.9) — spelling decision before bench.
- **G4 Niche/layout optimisation** — does `Optional[T]` avoid a tag word
  for pointer payloads today? `data/` rows answer; fix is a layout +
  solver change, priced before/after.
- **G6 `int.bit_count` missing in compiled mode** (measured 2026-12-12:
  `AttributeError: bit_count` from a compiled binary; the interpreter
  delegates to the host and answers). Rust `count_ones` is one
  instruction-class op. Fix belongs in codegen/runtime method tables.
- **G7 ~~No wrapping fixed-width loop accumulator spelling~~ — FIXED
  2026-12-12**: whole-function fw census (`_fw_annotated_locals` in
  `mojo/backend_gimple/emit_exprs.py`): an `Int64`-annotated (or
  int-cast-seeded) local whose EVERY store is fw-preserving wraps
  natively, loop-carried included; shifts on such locals take the
  native shift arm. Canary `arith/i64_add_wrap` re-measured at
  PARITY (ratio 1.002, `tools/rustbench/results/phase1-canary.json`).
  A constant is still a value, not a contract (`Int64(2**62) <<
  Int64(2)` stays a bignum shift; flow/20 unannotated loops stay
  unbounded).
- **G8 No compiled-mode wall clock** (measured 2026-12-12):
  `time.perf_counter_ns`/`monotonic_ns`/`time_ns` return 0 with an
  "unavailable in compiled mode" warning in compiled binaries, so
  in-program timing is impossible today; rustbench times the Fire
  side from the runner instead. A `time.monotonic_ns` lowering to
  `clock_gettime`/`mach_absolute_time` closes it.
- **G9 Loop vectorisation blocked by deferral calls** (measured
  2026-12-12): gcc's tree vectorizer refuses every loop whose body
  contains the conditional slow-path call in our int-read inlines
  (`mojo_list_get_int_checked` / `mojo_list_get_int`), even in plain C
  with a `for` loop; direct `data[i]` loops vectorize in the same
  nests. Evidence, flag matrix and residual in
  `docs/gcc-limitations.md` GCC-LIMIT-1. Fix is emitter loop
  versioning (guard outside, raw-`data[]` fast clone) in
  `_gen_for_list`, or proven-real-list tracking from the
  `_materialize_as_list` sites; counted-subscript spellings
  additionally need a body-mutation proof.
  **Proven-real half landed:** `_gen_for_list(proven_real=True)` from
  audited materialized/registry-dispatched sites (fresh lists, drained
  handles, registered-list and `mojo_iter_word` arms) now emits the raw
  reload-`data` read behind the len==0→0 select, via the strict-GIMPLE-
  safe `_mojo_at_int64_t` helper; the direct site (range variables
  included) and the element-evidence coercion keep the lenient call by
  design. **Loop-shape remainder landed (2026-12-13):** the earlier
  claim that call-free emitter while loops are refused for shape alone
  does not survive controlled dissection (GCC-LIMIT-1 addendum,
  experiments E1–E6): the emitted while/`_loop_head` shapes vectorize
  for call-free int bodies at base flags, the `f64_sqrt_sum` loops do
  contain the checked subscript call, and double-accumulator loops
  refuse in *every* spelling for want of FP-reassociation permission
  (`-ffast-math`, deliberately unpassed — a semantics boundary, not
  shape). The one real shape gap was `for`-over-`range`: its
  runtime-decided bignum arms (two backedges, in-loop
  `mojo_range_big_*` calls, `latch block not empty`) plus word-dispatch
  arithmetic on the loop variable. `_gen_for_range` now emits the
  plain single-backedge shape with no calls when all bounds are
  `_fw_evidenced_operand`-proven native words, and fw-marks the loop
  variable for the body (dropped at loop close; demoting stores
  re-decide through `_write_dest`); unproven bounds keep the dispatch
  byte-identically. A proven-bound int range loop vectorizes at base
  flags (16-byte). Still open: dispatch-arm body calls (list loop-var
  fw provenance needs its own proof — an element word may be a box),
  range-vs-list discrimination at the direct site, the subscript
  body-mutation proof, and the FP-reassociation boundary.
- **G5 Hash determinism/perf** — dict hashing cost vs Rust fixed-seed
  `SipHash` (declared mode) and vs `FxHash`-style (labelled variant):
  algorithm choice is *our* runtime decision, benchmarked honestly
  including worst-case (adversarial keys labelled, not hidden).

## 11. Roadmap (each phase has an exit criterion; no phase starts on vibes)

| Phase | Work | Exit criterion |
|---|---|---|
| **0. Audit & flag matrix** | Re-measure §2 facts; run seed corpus (Appendix A) across the full §4 matrix both sides; census runtime hot helpers (call-vs-inline per op via disassembly census) | Published matrix table; `build`-default-profile recommendation (§13); ranked §9 list re-ordered by data |
| **1. Harness** | `tools/rustbench/` (§12): runner, Rust harness template (black_box, counting allocator, splitmix inputs), Fire bench convention (checksum print), JSON + env record, interleaved replication | Dead-variant test caught (§6.2); empty-loop overhead < 0.05 ns/op reported; repeatability: same-binary rerun spread < 2% |
| **2. Mirror corpus** | 296 rustbench cases mirroring pydiff (`EXACT` or declared mode), correctness gate green | All 296 at `PARITY`-or-better *correctness* (timing verdicts recorded, not yet gated) |
| **3. Rust-first corpus** | §7 families with no pydiff mirror (§7.5–7.11), incl. compile-fail corpus (§8.2) | Every family has ≥ 1 case or a `RUST-ONLY` backlog entry with owner |
| **4. Wiring sprints** | §9.1→9.2 in measured-delta order; `docs/gcc-limitations.md` seeded | Headline `G3` vs `R3`: no `LOSE-BIG` outside `GCC-LIMIT`-evidenced rows |
| **5. Solver programme** | §8.4 stages 1–4, census ratchet in CI | Census targets met; compile-fail scoreboard published; `borrow/` annotation delta ≤ 5% |
| **6. Publication** | Generate user-facing results doc from JSON (§12.3); claims reviewed against §1 | `docs/rust-parity-results.md` exists, every number linked to case+commit+env |

Phases 2–3 can overlap 4–5; 0–1 gate everything. Per CLAUDE.md, the
quality gate for each landing remains the owner's `make gate`;
rustbench itself is a *nightly/separate* bucket (§12.2) because perf
noise must never flake the correctness gate.

## 12. Deliverables & file layout

### 12.1 `tools/rustbench/`

```
tools/rustbench/
  run.py            # build (cached via cas where sound), interleave, JSON out
  census.py         # §8.1 precision census
  report.py         # JSON -> markdown tables (the only publisher of numbers)
  harness/
    bench.rs        # template: calibrate, time, checksum, counting alloc
    bench_fire.py   # conventions + splitmix input gen (mirror of bench.rs)
  corpus/<cat>/<id>.rs + <id>.toml        # §5.1 mirror (296)
  rustonly/<cat>/<id>.rs + <id>.toml      # §5.1 rust-first
  compilefail/<id>.rs + <id>.toml         # §8.2
  results/<date>-<commit>-<machine>.json  # immutable, committed
  baseline.json                           # ratchet reference (§12.2)
```

### 12.2 Governance

- **Ratchet, not gate:** a case regressing > 10% median vs `baseline.json`
  (same machine class) fails the rustbench nightly loudly; it does not
  block `make gate`. Baseline updates are explicit commits citing the
  landing that earned them.
- **Registration:** one `tools/suite.py` entry, bucket `rustbench`,
  `disabled=`-style honesty rules apply if it is ever too expensive to
  run — the doc-is-the-switch convention (CLAUDE.md) governs.
- **Reproducibility:** `run.py --case <id> --profile R3/G3` must reproduce
  a headline row on a clean checkout; CI nightly runs the seed set.

### 12.3 Eventual user-facing publication (`docs/rust-parity-results.md`, Phase 6)

Generated, never hand-edited numbers. Shape: the §3 verdict table per
family, a "where we win / where we lose / gcc's limitations" narrative
where every sentence links a case id, and the full flag/env appendix.
Banned: max-only cherry-picks, unlabelled best-vs-best, debug comparisons,
and any "faster than Rust" sentence without its family + size class
attached. The virtues this system can honestly extol — automatic
bignum-to-fixed-width promotion, Python ergonomics at native speed where
proven, zero-cost-borrow traversal in the typed subset — are earned by
rows, in that order.

## 13. Open decisions for the owner

1. **Default build profile:** does `fire.py build` move from `-O0` toward
   `-O2/-O3` once Phase 0 prices compile-time cost? (Affects every user
   binary; bench compile-time is part of the data.)
2. **Runner fleet:** macOS-arm64 only, or also a Linux x86-64 runner for
   true cycle/perf-counter rows (§6.4 gold tier) and allocator parity?
3. **Saturating surface (G1):** method spellings on dtype structs,
   builtins, or operators — and do unannotated Python ints ever saturate
   (they must not; presumably typed-subset only)?
4. **Borrow enforcement surface (§8.2):** annotation-required subset
   only, or best-effort inference + diagnostics for unannotated code too?
5. **Threads/atomics spelling (G3)** before `conc/` can move off
   `RUST-ONLY`: Python `threading` shape, dtype atomics, or defer?
6. **Hash algorithm (G5):** accept Rust's SipHash-class cost as the
   comparison class, or also publish a labelled fast-hash variant row?

## 14. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Timer noise / thermals fake a `LOSE` | §6.1 interleaving, §6.4 spread gate, `NOISY` is a failing verdict |
| Dead-code elimination fakes a `WIN` | §6.2 checksum + dead-variant canary in Phase 1 |
| Semantic mismatch fakes a `WIN` | §5.2 contracts, §6.3 correctness+alloc gate before timing |
| Flag asymmetry fakes a `WIN` | §4 profiles printed on every row; `best` always labelled |
| "Everything" scope never converges | §11 exit criteria per phase; corpus grows family-by-family, seed set (App. A) is the minimum viable truth |
| gcc limitation becomes excuse category | §9.3 evidence bar (a)–(c) |
| Bench rot (stale flags, dead cases) | §12.2 ratchet + nightly; a case that stops building is `BLOCKED`, loudly |

## Appendix A — Seed corpus (first 48 cases; Phase 0/1 exit evidence)

One per family canary, chosen so every §9 hypothesis has a row before
any optimisation begins:

`arith/i64_add_wrap`, `arith/i64_mul_div`, `arith/i128_add`,
`arith/u8_saturating_add` (G1), `arith/f64_add_sqrt`, `arith/popcount64`,
`flow/match_literal`, `flow/match_nested`, `flow/closure_call`,
`flow/iter_chain_lazy`, `data/vec_push_amortised`, `data/vec_index`,
`data/hashmap_get_fixedseed`, `data/hashmap_insert_fixedseed`,
`data/struct_field_rw`, `data/option_niche_layout` (G4),
`data/sort_i64`, `data/sort_str`, `str/concat`, `str/format_ints`,
`str/parse_i64`, `str/chars_iter_nonascii`, `generic/static_trait_call`,
`generic/dyn_trait_call`, `borrow/shared_ref_pass`, `borrow/mut_ref_pass`,
`borrow/box_move_drop`, `borrow/rc_clone_drop`, `mem/box_new_drop`,
`mem/string_growth`, `err/result_happy`, `err/result_err`,
`err/try_raise_catch`, `conc/mutex_uncontended`, `conc/atomic_fetch_add`
(G3), `async/poll_ready`, `async/coro_pingpong`, `simd/f64x4_add`,
`simd/reduction_sum`, `ffi/empty_call`, `ffi/struct_by_value`,
`gcc/empty_direct_call`, `gcc/inline_helper_vs_call`, `gcc/memcpy_64`,
`gcc/switch_jump_table`, plus compile-fail seeds `borrow/use_after_move`,
`borrow/double_mut`, `borrow/return_dangling` (§8.2).

## Appendix B — Reading a headline row (template for every publication)

*(Numbers below are illustrative placeholders showing the format — not
measurements. Real rows are generated by `report.py` from JSON, §12.3.)*

```
data/vec_push_amortised @4096, G3 vs R3, arm64, gcc-15.3/rustc-1.100.1, <commit>
rust: 2.1 ns/op (≈6.8 cyc_est)  allocs 0.001/op   32 B/op
fire: 2.3 ns/op (≈7.5 cyc_est)  allocs 0.002/op   48 B/op   → PARITY (band) / bytes flagged
delta: +0.7 cyc/op — list growth copies 4 ptrs/append amortised vs Vec 2; see gcc/… 
```

`PARITY` with a bytes flag is the honest shape of most early rows, and
the delta-in-cycles line is the work order for the next sprint.
