# CODEGEN: a callable `open` default is called with the wrong C arity (`mode ''`)

**Status 2026-12-10 (round 6): PARTIAL — the blocker `CODEGEN_generator_builtin_
open_call_refused.md` is half-landed; Done-when 2 is still red, one level deeper.**
Landed (commit on this branch, quick test `_regression_builtin_open_call_in_
generator` FAILS with the open arm disabled and PASSES after):

- `cpp_core.py::_cpp_builtin_open_call_ex`: a direct builtin `open(file[, mode]
  [, newline=])` in a compiled generator body lowers to `mojo_open_file_ex` (NULL
  mode/newline = the runtime's defaults); any other argument refuses honestly.
- `cpp_core.py`'s assignment chain: `x = open(...)` registers `x` as a word
  local (so its `for` takes `mojo_iter_word` -> `mojo_file_lines`, not the list arm).
- `cpp_core.py::_cpp_receiver_ctype`: `infile.read()` (on a word), `.strip()/
  .lower()/.upper()/.replace()` on a char*, and `RT_SIGS` char* returns are char*
  receivers, so `.splitlines()` / `.replace().split()` chained off them lower.

Measured now: `MOJO_CORO=cpp python3 test_gimple_tables_consumer_link.py` BUILDS
(the generator-open refusal and its sibling stub are gone; was `bad header ''`
after a silent empty sibling) and fails at RUN time with `bad header ''` again.
Cause, measured: `c_common/strutil.py::_iter_significant_lines(lines)` is compiled
with `lines` as `MojoList *`. The iteration-only demotion
(`module_gen.py::_gmh_demote_unproven_iteration_lists`) keeps the list guess
because a SAME-MODULE call site (`parse_entries`, `lines = mojo_str_splitlines`)
proves a container. The real caller is in ANOTHER module (`_check_s.py` /
`read_table`) and hands it a FILE word, so the walk is zero-length and the header
is `''`. Single-file repro of the same shape (`.tmp/rt/ca/_single.py`) works, so
the cross-module signature is the variable. Tried and REVERTED this round: dropping
the container-proof exemption from the demotion (`_ig_cobs`) did NOT change the
param type (still `MojoList *`), so the list guess is kept by a path other than
the one the demotion pass covers: next step is to find which pass sets
`_inferred_param_types['_iter_significant_lines']['lines']` to `MojoList *` on
the do_imports build of `strutil.py` (grep `_iter_list_guess` consumers and
`_gmh_resolve_param_containers`), then make a cross-module-visible iteration-only
parameter the word regardless of in-module container proof. Done-when 1 still
passes.

**Status 2026-12-10 (round 3): PARTIAL — the list-guess root cause is fixed;
the consumer still fails on symptom B.** Landed: the `do_imports` iteration-only
`MojoList *` guess is now demoted to the kind-neutral word unless a call site
proves a container or a scalar (`infra_infer.py` records it;
`module_gen.py::_gmh_demote_unproven_iteration_lists` settles it). Measured:
the build-path signature for `h(infile)` is now `void h_... (int64_t infile)`
with the `mojo_file_lines` arm present (was `MojoList *`); the Done-when 1 test
`_regression_file_param_iteration` FAILS on HEAD (empty stdout) and PASSES after;
`test_codegen_container_param_unknown_arg.py` still passes (the refusal fires for
`each(n)` beside `each([4, 5])`). Still open: `MOJO_CORO=cpp python3
test_gimple_tables_consumer_link.py` still prints `ValueError: bad header ''`
(Done-when 2) because of symptom B below. The doc is kept, not deleted.
Stdlib gate (`compile_stdlib.py`) not run here: the integrator owns it, and this
change flips iteration-only params across the stdlib (expect `skip`/`U` movement).

**Status 2026-12-10 (round 4): symptom B's ROOT CAUSE is fixed; the consumer
is still red on a second, separate chain.** Landed: `runtime/fire_runtime.c::
_list_append_described` now records a non-int slot (`mojo_list_append_str`,
`_double`) on a list that has no kinds row. It used to drop the kind, so a csv
row built by `csv.reader`'s runtime read as all-int: `tuple(row)` yielded from a
compiled generator printed `(525642776592, 525642776608)` for `('a', 'b')`.
Regression test `_regression_csv_row_tuple_through_generator`
(test_gimple_generator_runner.py) FAILS on the pre-fix runtime (measured:
`'(4386975504, 4386975520)\n...'`) and PASSES after. `test_ptr_registry.py`
40/40. A C probe (`clang` of `runtime/fire_runtime.c` + a 6-line main) shows
`row kinds=(none)` before, `pp` after.

**Done-when 2 still fails** (`test_gimple_tables_consumer_link.py`: `bad header
''`), and the cause is NOT in this bug. Measured chain, in a copy of
`Tools/c-analyzer/c_common` (`.tmp/rt/ca`):

- `c_common/strutil.py` has `parse_entries`, a generator whose body calls
  builtin `open(filename)`. The compiled generator path refuses that call
  (`a call to unresolved callee 'open(...)'`, `cpp_core.py::_cpp_call_expr`'s
  final refusal), so `gen_module` takes `_gmp_refuse_or_stub_generators`.
- That stub silently empties the SIBLING generator `_iter_significant_lines`:
  `_check_s.py` (`for line in strutil._iter_significant_lines(open(...))`)
  prints nothing and exits 0. Delete `parse_entries` from the copy and the same
  program prints the three lines. So the header read sees `''` and raises.
- Filed as `bugs/CODEGEN_generator_builtin_open_call_refused.md` (the refusal
  and its stub fallback). Once `open(...)` lowers in a generator body the
  consumer's remaining shapes (`with infile:`, `.read().splitlines()`,
  `try/except FileNotFoundError`, `logger.debug(f'...')`) need the same check.

**Status 2026-12-10 (round 5): Done-when 1 re-verified PASSING on this branch;
Done-when 2 still blocked by the separate generator-`open` refusal.** Re-ran
`_regression_file_param_iteration`, `_regression_csv_row_tuple_through_generator`
and `_regression_callable_open_default_arity` (driver imports
`test_gimple_generator_runner`, each called directly): all three PASS.
`test_codegen_container_param_unknown_arg.py` PASSES (negative control holds).
Done-when 2 (`MOJO_CORO=cpp python3 test_gimple_tables_consumer_link.py`) is the
remaining red and its cause is the separate bug
`bugs/CODEGEN_generator_builtin_open_call_refused.md` (a generator body's
builtin `open(...)` is refused, and the refusal stubs out a sibling generator),
not this one. This bug's doc stays until that blocker lands and Done-when 2
passes; no code change this round.

## Done when

The bug is fixed when BOTH of these pass, and then this doc is deleted in the
same commit:

1. The quick test `test_gimple_generator_runner.py` gains
   `_regression_file_param_iteration` (cpp-pinned, `with coro.pinned('cpp')`):
   a plain function `h(infile)` doing `for line in infile: print(...)` called
   as `h(open('data.tsv'))`, plus the generator shape in "Repro" below. Stdout
   must equal CPython's (3 lines each). It FAILS on HEAD (empty stdout) and
   passes after the fix.
2. `MOJO_CORO=cpp python3 test_gimple_tables_consumer_link.py` prints PASS (it
   currently fails with `ValueError: bad header ''`).

The negative control `test_codegen_container_param_unknown_arg.py` must stay
green (a proven int beside a list still refuses). Its test body is not changed.

## Repro (measured)

    # .tmp/rt/p.py  (any scratch dir inside the worktree)
    def h(infile):
        for line in infile:
            print('P ' + repr(line))

    h(open('data.tsv'))        # data.tsv = "a\tb\n1\t2\n3\t4\n"

CPython: three `P '...'` lines. Compiled (`python3 fire.py build -o p.bin
p.py`, default backend AND `MOJO_CORO=cpp`): NO output, exit 0. The same
shape as a generator (`def g(infile): for line in infile: yield line`, driven
by `for x in g(open(...))`) also prints nothing on both backends. What DOES
work: `for line in f:` at module level over a top-level `f = open(...)`, and
`with open(...) as f: f.read()`. So this is not the cpp backend and not the
callable-value path; it is iteration of a file-typed PARAMETER.

## Root cause (measured)

`mojo/middle/infra_infer.py::_infer_param_types`, the `is_subscripted or
is_iterated` branch, last-resort guess (`_fallback = 'MojoList *'`, ~L1640-1660).
An unannotated parameter that is only iterated (`for x in param:`, no subscript,
no method call, no string evidence) is typed `MojoList *`.

The keep-the-word rule for iteration-only params is gated, at ~L1654:

    if _sub_only or not (getattr(gen, 'do_imports', True)
                         or getattr(gen, 'link_imports', False)):
        _fallback = None          # kind-neutral int64_t word

So the word is kept ONLY for separately compiled definers. Under `do_imports`
(the `fire.py build` path: `compile_to_gimple_cached(..., do_imports=True)`,
fire.py ~L1385) the list guess is kept. A file object passed to that parameter
is then walked with `mojo_list_len` on a FILE*; the length is garbage/zero, the
loop body runs zero times, and `read_table`'s header read sees `''`.

Evidence, from the dump of the build path (no link needed):

    compile_to_gimple_cached(src, do_imports=True)   # what fire.py build uses
      -> void h_815e8f (MojoList * infile)           # list guess
         _t1 = mojo_list_len (infile);               # no mojo_file_lines call
    compile_to_c(src)                                # do_imports=False
      -> void h_9f63a2 (int64_t infile)              # word
         _t2 = mojo_file_lines (_t1);                # file arm present

The `p.bin` produced by the build never references `mojo_file_lines`
(`nm -u p.bin`), and lldb's breakpoint on `mojo_file_lines` never fires.

The word path already has the right arms: `emit_loops.py::_gen_for_iter`'s
`is_int_word_or_voidp` branch calls `mojo_file_lines` first, then the
dict/list/set/gen-handle dispatch (`runtime/fire_runtime.c::mojo_file_lines`,
`mojo_iter_word`). The file arm is what is missing on the list-guess path.

## Why the guard exists (do not just delete it)

Commit `89c41e7de` ("Fix codegen container param mixed unknown-arg refusal")
added the `do_imports` clause on purpose. Its negative control,
`test_codegen_container_param_unknown_arg.py`
(`a_proven_int_beside_a_list_still_refuses`), requires that a parameter called
with a proven int at one site and a list at another REFUSE at compile time. The
refusal needs the `MojoList *` guess: a word param can't be refused.

## Readings (measured this round)

Experiment E1: replace the guard with `if True:` (drop the list guess under
do_imports) in `infra_infer.py`, then:

| check | HEAD | E1 |
|---|---|---|
| repro `p.py` (build, run) | no output | prints 3 `P '...'` lines (CPython-equal) |
| `test_codegen_container_param_unknown_arg.py` | passes | FAILS: `a_proven_int_beside_a_list_still_refuses [single-TU]: compiled, so the binary would read the int as a list` |
| `MOJO_CORO=cpp test_gimple_tables_consumer_link.py` | `bad header ''` | still `Unhandled exception: ValueError: bad header ''` |
| single-file `read_table` shape `rt.py` under cpp | `bad header ''` | header read passes; rows print as raw pointers `(525642776592, 525642776608)` |

So E1 is not acceptable as-is (it breaks the negative control), and it is not
sufficient for the consumer (there is a second defect, below).

## Decision D1 (needs your call, I recommend option (a))

What should an iteration-only parameter be when no call site proves a scalar?

- (a) RECOMMENDED: word (`int64_t`) unless a call site PROVES a scalar. Keep
  the `MojoList *` guess only when a proven-scalar argument reaches the
  parameter, so the refusal still fires. File objects, strings and lists then
  all take the runtime dispatch (`mojo_file_lines` / list / dict / set).
- (b) Keep the list guess everywhere under do_imports and instead emit a file
  arm inside the `MojoList *` path. Rejected: the loop variable's element type
  is unknown there (`int64_t line` in the dump), so a `char *` file arm and
  the list arm disagree on the variable's type (the `_declare_var`
  first-decl-wins hazard the emit_loops comments describe).
- (c) Narrow: special-case a call site whose argument is literally `open(...)`.
  Rejected: it fixes the repro and not the consumer (its file arrives through a
  `with _open(...) as infile` alias and a `yield from` recursion), and it is
  input special-casing, which CLAUDE.md forbids.

## Implementation plan for (a)

1. `mojo/middle/infra_infer.py`, the guard at ~L1654: record that the
   iteration-only list guess was taken, instead of silently keeping it. E.g.
   `gen._iter_list_guess` set of `(func_name, pname)`; do not change the
   `_fallback` value yet. Keep `_sub_only` behaviour exactly as is.
2. `mojo/backend_gimple/module_gen.py`: a new pass after
   `_gmi_apply_forwarded_param_evidence` (the fixed point at ~L21190-21210) and
   before `_gmh_resolve_param_containers` (~L22759). For each `(f, p)` in
   `_iter_list_guess`: if ANY call site passes a PROVEN scalar
   (`_gmh_is_noncontainer_arg` with an int ctype, the same rule the refusal
   uses), leave `MojoList *` so the refusal still fires; otherwise set
   `self._inferred_param_types[f][p] = 'int64_t'` (word). Use the existing
   `_gmi_scoped_calls` / `_gmi_arg_literal_ctype` machinery for call sites.
   Ordering constraint: the pass must run after both `_infer_param_types`
   passes (L21172, L21177) and before `_gmh_resolve_param_containers`
   (L22759) and the contract rounds, or the refusal and the emitted
   signatures disagree (`CODEGEN_separate_compile_definer_signature_hash`).
3. Symptom B (must be fixed too for the consumer): under the word param, a
   csv reader row reaching `tuple(row)` in `read_table`'s
   `for row in _get_reader(lines, ...)` prints as pointer integers. The
   element type of a word-typed `_get_reader` loop is lost. Start at
   `cpp_core.py::_cpf_word_iterable` (~L12591, `_elem_ctype` from
   `_FOREIGN_CALLABLE_ITER_ELEM`) and the gimple twin in
   `emit_loops.py::_gen_for_iter` word branch, which binds `_elem_put` only for
   the file arm. Not root-caused; the repro is `.tmp/rt/rt.py` +
   `MOJO_CORO=cpp`, with E1 applied.
4. Tests: add `_regression_file_param_iteration` (Done-when 1) next to
   `_regression_callable_open_default_arity` in `test_gimple_generator_runner.py`.
   Re-run `test_codegen_container_param_unknown_arg.py` (must pass) and the
   consumer test (Done-when 2). Stdlib compile (`compile_stdlib.py`) is the
   integrator's gate: the change flips iteration-only params from `MojoList *`
   to `int64_t` across the stdlib, so expect `skip` and `U` movement there.

## Re-measure (copy-paste)

    # build-path C without linking (seconds):
    python3 -c "import sys; sys.path.insert(0,'.'); import gimple_codegen as g; \
      print(g.compile_to_gimple_cached(open(sys.argv[1]).read(), do_imports=True, \
      filename=sys.argv[1]))" p.py | grep -n "^void h_"
    # expect today: `void h_... (MojoList * infile)`; after the fix: `(int64_t infile)`

    MOJO_CORO=cpp python3 fire.py build -o consumer_bin p.py   # then run
    MOJO_CORO=cpp python3 test_gimple_tables_consumer_link.py  # expect PASS

## Surprises that cost time (for the next round)

- A background `fire.py build` with `&` in the same line as `cd` runs the
  second command in the wrong directory; use absolute or per-subshell `cd`.
- A cold build of a 3-line program is ~2-4 min (it recompiles the stdlib
  closure after any compiler source change); warm CAS builds are seconds.
- `sed` with `\x27` inside a double-quoted script breaks; use a python edit.


## Symptom (original, before e893f2c1f)
With the C++ coroutine backend, a generator that takes `open` as a callable
default and calls it fails at run time:

    def g(a, *, opener=open):
        fh = opener(a)
        data = fh.read()
        yield data

    def main():
        f = g
        for v in f('/tmp/nd5data.txt'):
            print(len(v))

CPython prints `4` (the file's length). The compiled binary raises

    OSError: [Errno 2] cannot open '/tmp/nd5data.txt' (mode '')
      # mojo_open_default -> mojo_open_file_ex

The real c-analyzer consumer also failed with the same header error. Its
cause is NOT the open arity (that is fixed); see the root cause above:

    MOJO_CORO=cpp python3 test_gimple_tables_consumer_link.py
    -> ValueError: bad header ''

`c_common/tables.py::read_table` calls `self._open(infile, newline='')`; with
`_open=open` as its default, the second argument (`newline`) lands in the
runtime wrapper's `mode` slot, so the file is opened with mode `''`.
