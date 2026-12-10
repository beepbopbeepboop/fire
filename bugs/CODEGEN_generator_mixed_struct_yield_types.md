# CODEGEN: a generator that yields two different struct types falls back to the int64 stack-switch lowering

## Symptom

A generator whose `yield`s produce instances of two different user structs, with
a consumer that dispatches with `match item:` / `case Table():`, is not compiled
through the C++20 coroutine path. Its module falls back to interpreting the
source, and the stack-switch trampolines (`__mgco_iter_items_start/_resume/_value`,
`int64_t` values) are the only lowering on offer.

Reproducer, nested in a function (this is the shape the C++ path serves; see
Status):

```python
class Table:
    title: str
    mode: int
    def __init__(self, title: str, mode: int):
        self.title = title; self.mode = mode

class Section:
    title: str
    mode: int
    def __init__(self, title: str, mode: int):
        self.title = title; self.mode = mode

def outer():
    def iter_items(base: int):
        for i in range(2):
            if i % 2 == 0:
                yield Table("table", i)
            else:
                yield Section("section", i)

    def consume():
        for item in iter_items(0):
            match item:
                case Table():
                    t = item.title
                    print(f"table {t} {item.mode}")
                case Section():
                    t = item.title
                    print(f"section {t} {item.mode}")
            yield 0

    for _ in consume():
        pass

outer()
```

Expected (CPython): `table table 0` then `section section 1`.

## Done when

`test_regress_codegen_generator_closure_factory.py`: the nested snippet above
compiles through `compile_to_gimple_with_cpp` to the tagged-word coroutine, the
companion `.cpp` passes `-fsyntax-only`, and the program prints the CPython
output. NOT yet met in its literal form: the program test uses `mode = i + 1`
(output `table table 1` / `section section 2`), because a zero int field prints
as `None` on the generator path (see bugs/CODEGEN_fstring_int_zero_prints_none.md).
Restore the `i` modes and the `0` output when that doc is fixed; then this doc
is deleted.

## Status (2026-12-09, round 4: mixed struct join LANDED)

### Landed

- **Join:** `exprtypes._generator_yield_ctype` joins two DIFFERENT user-struct
  pointers to the tagged word (`int64_t`). Any other yield beside them refuses
  (`_struct_join`, `_is_known_struct_ptr`).
- **Producer:** `cpp_core` marks struct yield sites `/*Y:obj:<Struct>*/`;
  `cpp_async._cpp_tag_struct_yield_sites` boxes each as `mojo_box_from_ptr` (new
  runtime kind-'o' box, `runtime/fire_runtime.[ch]`).
- **Consumer:** the `for` target is recorded in `gen._cpp_struct_tagged_names`
  (not a scalar tagged word). `match` on it lowers each `case C():` to
  `mojo_read_type_tag(mojo_box_ptr_word(item)) == <id>` and narrows the body;
  `item.field` reads through `(((C *)mojo_box_ptr_word(item)))->field`
  (`cpp_async._cpp_match_struct_tagged`, `cpp_core._cpx_member_expr`). A bare
  read, a method call, or a `list()`/`next()`/`yield from` consumer refuses.
- **Gating:** `coro._struct_tagged_consumers_ok` (for-loop-only references).
- **Tests:** `test_regress_codegen_generator_closure_factory.py` adds
  `test_generator_mixed_struct_yield_is_tagged_word` (fails on master: refused),
  `..._cpp_is_valid`, `..._program_prints_cpython_output` (builds and runs, output
  matches CPython with nonzero modes), and two refusal guards.
  `test_gimple_generator_runner.py`: 546 passed.

### Still open

- Stack-switch analysis (`coro._yield_kind` / `_generator_value_kind`) still
  reports a hole for struct yields. The C++ path does not consult it for this
  shape, so this is left as is; a top-level generator never reaches the C++ path.
- Zero-valued int fields print `None` on the generator path:
  bugs/CODEGEN_fstring_int_zero_prints_none.md. The Done-when is met only with
  nonzero modes until that is fixed.

## Status (2026-12-09, round 3: step 0 answered; class-pattern miscompile fixed)

### Landed this round

- **Step 0 answered (measured).** A TOP-LEVEL generator never gets a C++ unit:
  `def gen(n): for i in range(n): yield i*2` gives `cpp_len 0` with or without a
  top-level consumer, and its gimple uses the A3 stack-switch shim (`__mgco_`,
  `gen_start`). A NESTED generator in `outer()` does get a C++ unit. So the C++
  path serves nested generators; the nested quick-test shape is correct, and a
  top-level snippet must not be used as a quick test.
- **Separate silent miscompile, fixed.** `cpp_async._cpp_match_stmt` lowered a
  class pattern `case C():` / `case C(x):` as a truthiness test
  (`if ((item != 0))`), so every non-null subject matched every class case. On
  master, a nested generator whose consumer does `case Section(): print("section")
  case _: print("other")` over a `Table` yield printed `section` (CPython: `other`).
  It now lowers through the same `isinstance` expression the C++ path already
  uses (`cpp_core.py` isinstance lowering: static type, else
  `mojo_read_type_tag` MRO-aware compare), so the emitted condition is
  `mojo_read_type_tag((int64_t)(item)) == <Section id>`.
  Pinned by `test_generator_match_struct_class_pattern_is_type_test` in
  `test_regress_codegen_generator_closure_factory.py` (fails on master, passes now).
  `fire.py run` on the same program prints `other` twice, as CPython does.

### Still open (the mixed-struct JOIN, Steps 1-5 above, unchanged)

The reproducer still REFUSES (`iter_items` has a mixed `Table`/`Section` yield
join and no tagged struct word). The quick test in `## Done when` is not yet
met. Next step is Step 1 (`coro.py:_yield_kind` `o:<Struct>` kind) together with
Steps 2-4 in one change: a half-landed kind or join would change the refusal
reason with no runtime box, and produce invalid C. Step 4 is now simpler: the
consumer's `case <Struct>()` already lowers correctly through the isinstance
path, so the tagged consumer needs the word to be unboxed to a struct pointer
(and a `mojo_isinstance` of a boxed struct box), not a new class-pattern lowering.

## Status (2026-12-09, round 2: measured, planning guide; nothing landed)

### Measured state (master, `compile_to_gimple_with_cpp` / `_run_pipeline`, `do_imports=False`, under `tools/memslot.py --gb 8`)

- **Nested mixed-struct (the snippet above): REFUSED.** `gen_module` raises
  `RuntimeError: cannot compile module: function(s) consume, iter_items (generator
  function(s) ...) ... falling back to interpreting this module from source`.
  The refusal reason for `iter_items` is exactly: `every yield must carry a value,
  and all values must agree on one scalar type (int64_t/double/_Bool) — they
  disagree, or one of them's value kind could not be resolved at all`.
- **Interpreter output is correct:** `python3 fire.py run` on the nested snippet
  prints `table table 0` / `section section 1`. So the wrong part is the
  COMPILED path refusing the generator (whole-module interpretation), not a wrong
  answer. A miscompile was not observed.
- **Control, nested single struct** (`yield Table(...)` only, same `outer()`
  shape): compiles, `cpp` = 9852 chars. **Control, nested int yields:** compiles,
  `cpp` = 14702 chars. So struct-pointer yields are fine alone; the failure is the
  JOIN of two different struct pointer types.
- **Top-level generators never reach the C++ path.** A top-level generator (the
  snippet as the doc originally had it, with no `def outer():`) gives `cpp` = 0
  with NO refusal recorded (`gen._cpp_refusal_reasons == {}`) even for plain int
  yields. The C++ unit loop (`module_gen.py` ~23280, `_gen_cpp_generator_unit`)
  is not reached for them. Do NOT use a top-level snippet as the quick test; it
  cannot pass for an unrelated reason. Open question: is top-level-generator
  stack-switch-only by design? Check this first in the next round (see step 0).

### The refusal chain (where the join fails)

1. `mojo/middle/coro.py:_yield_kind` (~line 1066) has no case for a struct
   constructor call (`Table(...)`), so each such yield is a KIND HOLE (`None`).
2. `coro.py:_generator_value_kind` (~2141): kinds `{None}` pass the hole checks
   (`None in kinds and kinds - {None,'i'}` is empty here) and fall through to the
   int64 default. The stack-switch fallback therefore has no struct kind to carry.
3. `mojo/middle/exprtypes.py:_generator_yield_ctype` (~2003), the C++ promise
   type join: `Table *` is the first yield type, and `Section *` differs. The
   branch `elif ctype != t:` takes the `else: return None` arm because neither is
   `char *` (the only pointer widening it allows, `exprtypes.py:2127`). A single-struct
   generator never hits this, so it keeps `Table *` as its promise type.
4. `mojo/backend_gimple/cpp_async.py` (~1304 onward) receives `value_ctype = None`
   and raises the "every `yield` must carry a value" refusal (~line 1527).

### Decision needed (the controller's, but the recommendation is below)

**Decision A: lowering for a mixed struct-pointer yield.**
- (i) **Tagged struct word (recommended).** Treat a yield of a struct-constructor
  or struct-typed value as kind `o:<Struct>` in `_yield_kind`. In
  `_generator_yield_ctype`, a join of DIFFERENT struct pointer ctypes becomes the
  tagged word (`'int64_t'` with `_tagged_yield`), each site boxed with its
  struct's type id. The consumer's `case Table():` lowers to
  `mojo_isinstance(word, _struct_type_id('Table'))` (`exprtypes.py:_struct_type_id`,
  deterministic, already stamped into each struct's leading `__mojo_type_id`), and
  the matched branch unboxes with a `(Table *)` cast. This reuses the existing
  tagged-word and `_cpp_tag_yield_sites` machinery that scalar mixes already use.
- (ii) Document the stack-switch int64 payload as supported and make the `match`
  consumer read through it. Rejected: the int64 payload has no type tag, so the
  `case` tests cannot be answered from the word.

### Implementation plan for (i) (exact sites)

Step 0 (measure first, no code): confirm why top-level generators never enter
`_gen_cpp_generator_unit` (`module_gen.py` ~23280 and the `_generator_fns` build
~18414). If top-level generators are intentionally stack-switch-only, the quick
test must use the nested shape; record that in this doc.

Step 1 (`coro.py`): in `_yield_kind`, a `CallExpr` whose `func` is an `IdentExpr`
naming a known struct (use the module's struct-name set, passed through `env` the
same way `'dict'` is) returns `'o:<Struct>'`. Keep `'o:'` out of
`_KIND_TO_SLOT_CTYPE` for the scalar paths; `_generator_value_kind` must treat it
as a positive, tagged-eligible kind (add it to the `_tag_kinds` allow-list next
to `'p'`, `'d'`, `'b'`).

Step 2 (`exprtypes.py:_generator_yield_ctype`): replace the `else: return None`
(the non-cstr branch of `elif ctype != t:`) with: if BOTH ctypes end in `*` and
each names a struct (`ctype[:-2] in known_structs`), set the promise to the tagged
word sentinel (`'int64_t'`, plus a flag the caller reads like `_tagged_yield`).
Everything else still returns None.

Step 3 (`cpp_async.py`, ~1400-1470): when the promise is the tagged sentinel from
Step 2, tag every yield site with its struct's ctype, boxed by
`mojo_box_from_ptr(<ptr>, _struct_type_id(...))` (add this runtime helper to
`runtime/fire_runtime.c` / `.h`; the box must carry the type id so that
`mojo_isinstance` can answer it). Mark the generator `tagged` in `_generator_api`
so consumers know.

Step 4 (`cpp_core.py`, the consumer `match`/`case <Struct>()` on a tagged word):
the `case` test lowers to `mojo_isinstance(word, _struct_type_id(name))` and the
bound `item.<field>` unboxes through the `(<Struct> *)` cast. Grep
`_cpp_is_tagged_word_expr` for the existing tagged-word read path to reuse, and
do not add a second one.

Step 5 (`coro.py`, the stack-switch fallback must agree with the C++ tag): the
consumer side of `_generator_value_kind` must also accept the struct kind so the
module does not refuse for the consumer alone.

### Tests that prove it

- **Quick test (replaces the top-level snippet in the doc's old Done-when):**
  in `test_regress_codegen_generator_closure_factory.py`, a nested version of the
  snippet above:
  1. `compile_to_gimple_with_cpp(SRC, do_imports=False)[1]` is non-empty and
     contains `iter_items`'s `co_yield` with a box (`mojo_box_from_ptr`);
  2. the C++ companion compiles with `-fsyntax-only` (the file's existing
     `_compile_cpp` + `find_gxx` pattern);
  3. the program prints `table table 0` / `section section 1`, via the
     `fire.py run` / `_build_and_run`-style harness the file already uses.
- **Regression pin (fails before, passes after):** `_generator_yield_ctype` on a
  two-struct join returns the tagged sentinel, not `None`.
- **Keep green:** `test_gimple_generator_runner.py`'s
  `generator_mixed_yield_kinds_*` and `generator_unresolvable_yield_kind_beside_*`
  cases (they pin the scalar mixes and the refusals of the int/str/double/dict
  mixes; Step 2 must not change them, which is why Step 2 only widens the
  both-struct-pointer join).

### Archived attempt

`refs/archive/work/bug-compile-fail-tools-scripts-summarize-2` (commit
`94cbde8dc`) tried `'o:<Struct>'` kinds in `coro.py`, a struct-pointer tag in
`cpp_async.py`, and tagged-word field access in `cpp_core.py`. Its own test
still failed on its tip. It predates master by 6691 commits, so use it only as a
reference for Steps 1-4, not as a patch.

## Why it matters

`bugs/COMPILE_FAIL_Tools_scripts_summarize_stats.md` lists `iter_*` generators
over `Stats`/`Rows` structs as an open refusal. Not yet checked whether this
join refusal is one of its blockers on master; the summarize doc's own measured
blockers are the factory gate, nested capture, and typed params.
