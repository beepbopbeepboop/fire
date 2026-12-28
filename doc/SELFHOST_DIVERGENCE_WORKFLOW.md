# Fixing self-host output divergences quickly

The compiler is Python source that is also compiled to C by itself. The
self-hosted binary must emit byte-identical C to the Python reference over the
314-program corpus. A divergence is almost always the *compiled* compiler
misreading a value the Python run reads correctly. A self-host build is
30-50 minutes, so the whole game is spending as few builds as possible, each on
a **measured** cause. Written 2026-12-20 after the corpus went 124 -> 308/314;
bug docs are deleted when their bug is fixed, so the method lives here.

Related: `tools/SELFHOST_TRACE_DIFF.md` (first divergence by determinism-trace
hash stream, for crashes and whole-run divergence) — this page is the
complementary, label-gated approach for a *specific decision*.

## Ratchet first, rebuild last

A self-build costs hours on a loaded machine. Do not use one to find or confirm a
single defect. Cheapest first:

| step | command | cost |
|---|---|---|
| small compiled-vs-CPython cases | `make ratchet` | about a minute each |
| names read as constant 0 | `make ratchet-markers FIRE_CI=<SH>/work/.fire.build/fire.ci` | instant |
| every compiler source, one at a time, against an existing binary | `make ratchet-files [SH=<dir or binary>]` | minutes, no rebuild |
| full self-build and corpus probe | "The loop" below | hours, once per batch |

1. Collect every failure at once with `ratchet-files` and `ratchet-markers`.
   Do not run `make bootstrap` while `ratchet-files` reports anything: bootstrap
   confirms identity, it is not how differences are found.
2. Reduce each cause to a small program in `tools/ratchet_cases/`.
3. Fix until `make ratchet` passes. `UPDATE=1` (or `--update`) records progress;
   the known lists only shrink.
4. Only then self-build, probe, and collect the next list.

## The loop

1. **Build and probe.**
   `SELFHOST_PROBE_KEEP=1 FIRE_KEEP_BUILD_SCRATCH=1 nohup python3 tools/memslot.py --gb 30 --minutes 240 --label X -- python3 tools/selfhost_probe.py build <abs dir> > log &`
   (~25-50 min, ~19 GB peak, one build at a time), then
   `python3 tools/selfhost_probe.py probe <dir> corpus pydiff:314` (~5 min).
   Verdicts: `identical | refused | DIFFERENT`; per program `<dir>/probe/<prog>.mojo|.ref|.ci`.
2. **Diff the generated C, noise filtered:**
   `python3 tools/selfhost_cdiff.py <dir> <prog-prefix> --lines 60`.
   A raw diff opens with temp-declaration churn (`int64_t _t12;` vs `char * _t12;`)
   that hides the first real hunk. `--decls` keeps declarations when the
   divergence *is* a declared type.
3. **Name the decision the first hunk implies**, and put an env-gated trace line
   there, marked `# TEMP-TRACE`:
   `if os.environ.get('GIR_TRACE_T6'): _t3w('T6 label a=' + str(a) + ...)`.
   (`_t3w` in `module_gen.py`, `_t6w` in `emit_infra.py` write to `$GIR_TRACE_OUT`.)
   Print every input to the decision, not just the verdict.
4. **Compare the two sides:**
   `python3 tools/selfhost_gate_trace.py X.mojo --binary <dir>/mojo_selfhost --gate GIR_TRACE_T6 [--prefix 'T6 copy']`.
   Output is the `-` lines only the reference wrote and the `+` lines only the
   binary wrote. The first differing field names the cause (a `v=set()` where the
   reference has `v=start`; `params=[,,]` where it has `params=[text,*args,**kwargs]`).
5. **Fix the named cause, batch it with every other independent fix and the next
   trace, and build once.** Probe once. Land when the count is greener.
6. **Never make a second untraced guess.** Two in a row each cost a 50-minute
   build and moved nothing, while a trace found the real cause first time.

## Cheap checks before a build

- **Reference unchanged:** after an edit, re-dump the program with the Python
  reference and `cmp` against the stored `.ref` (`python3 fire.py --dump-full X.mojo`).
  A behaviour-preserving fix must leave it byte-identical.
- **Replica, ~2 min:** `python3 fire.py build x.py -o x.bin` of a 10-line program
  shows whether a construct compiles right. Keep imports out (a heavy import blew the
  600 s timeout). A passing replica does **not** clear the construct: a tuple-pair read
  passed in a replica and still failed in the real function (see "name reuse" below).
- `python3 compile_stdlib.py` must end `FAILED: 0 (0 expected, 0 unexpected)`.
  `build_stdlib_dylib.py` cannot run on this host (needs `cuda.h`).

## Compiled-compiler quirks (the usual cause)

- **None is the word 0.** `x is None`, `None in some_set`, a typed/untyped dict
  `.get()` miss, and an untyped `==` against a hole are all wrong. Carry an explicit
  flag plus a hole-free set (`has_none` + `rest`), or use truthiness / membership tests.
- **Module-level constants are unreliable:** `op in _SOME_TUPLE`, a frozenset constant,
  a module-level int. Use a plain `==` chain in a function, or a function returning the
  value (`is_fold_unary_op`, `_is_float_param_op`, `_i64_lim()`).
- **Untyped `.attr` is a dynamic getattr** on a handle, returning a boxed word. Use the
  typed views from `fire_compiler` (`_as_ident_node`, `_as_member_node`,
  `_as_structdef_node`, `_as_funcdef_node`, `_as_lambda_node`, `_as_callexpr_node`) and
  `_as_str` for names.
- **Tuple-unpack loop targets and untyped list elements are boxed.** Iterate keys and
  read through typed locals (`slot: dict = seen[g]`); `_as_str` is an identity, it does
  not unbox. `x[i][j]` on a list of pairs needs the two-step typed read.
- **A typed `list` view of a TUPLE misreads it** (`FunctionDef.params` entries are
  `(name, annotation)` tuples: unpack them, do not view them as lists).
- **Name reuse in a huge function:** `_t`/`_v`/`_pairs` bound by an earlier block kept
  that block's type and read back as `set()`. Move the block into its own function with
  fresh typed locals (`_fl_propagate_copies`).
- **A call through a function VALUE does not pad defaulted params.** `visit(c, env)`
  reaching `def f(a, b, callee=None)` got garbage `callee`; give the value-called entry
  exactly the arguments it is called with and delegate.
- **A conditional expression mixing str / None / a field is a bare word.** Build the
  value with statements into a typed local.
- `isinstance(v, str)` on an untyped word is False and `len(v)` on a `str|tuple` word
  reads a `char *` as a list; `isinstance(v, tuple)` is reliable. Module-attribute
  `isinstance(v, gir_types.Type)` is False (use `type_spelling_of`).
- Helpers whose parameters are only forwarded into identity views (`_as_str`, ...) must
  not make the caller box the argument (`infra_infer.forwarded_param_names` skips them).
- **`for a, b in pairs` / `for x in untyped_list` then `x == 'lit'`, `'.' in name`, `!=`**
  are all boxed compares in the compiled compiler (classes_12: a skipped `'.' in name`
  listed every `Struct.method` body twice and OR-ed an `unknown` bit into the
  param-value table; `_found[i][0]` read by index through a typed str works).
- **`d.get(k) != d2[k]` as a fixed-point test stops a round early**; test `k in d` and compare
  `_as_int(d[k])` through typed ints.
- **An untyped value read out of a dict (`d[k]`) handed to a str-taking helper arrives as an
  address**: pass it through `_elem_name` / a typed `str` local first. In Python `_as_str` is
  an identity, so a `Type` stored in `var_types` makes `' ' + _as_str(v)` THROW there: never
  concatenate it, call `_elem_name`.
- **A bool/int flag assigned inside a nested if/for block read back as its initial value**:
  move the block into a function returning an int code (`_lbt_struct_store_arm`).
- **`selfhost_gate_trace.py` diffs trace lines as a SET**: a line the reference writes twice and
  the binary once (or with an identical twin) does not show. Put the receiver/key in every line.

## Quirks found by the type-solver flip (2026-12-21/22)

- **`is not None` on a tuple slot / `FunctionDef` word is always true** in the compiled compiler: use `isinstance`.
  (`scope_index(0)` segfaults in 144 programs.)
- **A local bound to `None` must not be adopted as a pointer**: the None box word cast to `char *` made `if in_str:`
  always true, so the compiled parser never split `a; b` (`Unexpected SEMICOLON`) and the parser class table came out
  empty. Plain `x = None` and tuple-assign `a, b = x, None` both.
- **A container-kind local loses its element types when adopted**; `x: T = v` is an `AssignStmt` with `type_ann`, not a `VarDecl`.
- **A class pointer adopted for another file's class makes its method calls bare stubs.** A unit that compiles before the
  class's module has registered it lowers `sol.knows(...)` to `Solution_knows`, a weak "unavailable in compiled mode" stub.
  Detector: `grep -c '= Solution_knows (' <build>/work/.fire.build/fire.ci` is 0, and
  `grep 'unavailable in compiled mode' fire.ci | grep Solution` is empty. Guard: `_solver_field_class_same_home` /
  `_solver_local_class_ok`, on BOTH field paths (`_solver_field_adoption` and the `GimpleGen` seed
  `_solver_field_class_pointer`; fixing one alone changes nothing).
- **Usage-evidence struct matching can type a parameter as the wrong class.** `infra_infer` matches a param's accessed
  attribute names against `struct_field_types`; a parser dataclass that is not local is skipped, so the one remaining
  struct with those fields wins (`fn_node.return_type` -> `FunctionType *`, wrong offsets, `int64_t` returns in the
  binary). It surfaced only when the strip removed trace lines that had added an extra attribute read, i.e. the
  inference is sensitive to unrelated source. Annotate the parameter (`fn_node: gimple_ctypes.FunctionDef`) rather than
  rely on the match. Look for it with `awk` over `fire.ci` comparing a function's declared param type between two builds.
- **A refused unit is invisible to `gcc -fsyntax-only`** (the dump keeps an `extern` stub and prints `# ERROR: compiling
  imported module`); count `# ERROR:` lines. Some refusals reproduce only in link mode, with P+L both on.
- **Stripping instrumentation is a behaviour change until probed**: build and probe the stripped tree before committing it.

## Landing and worktrees

- Work in `../work-gir-rN`, never `/tmp`; durable artifacts in `../gir-artifacts`.
  Never edit the worktree a running build reads.
- Land from the master checkout: `git merge --no-edit master` in the worktree, then
  `python3 tools/stash_ff.py "$PWD" --no-edit <branch>`. Never push.
- The merged-branch sweeper deletes the worktree after a land (it took `work-gir-r3`
  and `work-gir-r2`). Keep an empty anchor commit on the branch, or branch a new
  `../work-gir-rN` from master.
- Remove the `# TEMP-TRACE` lines once the family they served is closed.
