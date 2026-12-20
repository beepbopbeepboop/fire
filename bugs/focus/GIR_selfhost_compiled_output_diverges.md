SPLIT: GIR_selfhost_compiled_output_diverges-part1, GIR_selfhost_compiled_output_diverges-part2, GIR_selfhost_compiled_output_diverges-part4 (part3 landed: no `_KindRow` for an all-`i` list, pinned by `test_ptr_registry.py --group kinds_table`; part4 landed: a bare value-discarding statement call frees a fresh result, pinned by `test_statement_call_result_free.py`; part5 landed: `print(x)` frees a fresh argument temp, pinned by `test_print_frees_fresh_temp.py`)

# GIR: the self-hosted compiler's output diverges from the reference's

Found 2026-11-25 while making `selfhost` (the gate job) green. The binary now builds, links,
starts and exits 0 on a program, and writes valid UTF-8; its `.ci` is still not the reference's.
Every item below was measured with `tools/selfhost_probe.py` (build once, probe in seconds, diff each
probe against `python3 fire.py --dump-full`) and `lldb`.

## Measured divergences

2026-11-25, first measurement (binary at `51a54776f`): 36 diff lines on `x = 1; print(x)`, 51 on `def g(a): return a + 1`,
178 on the f-string program. ROOT CAUSE of most of it, found and fixed the same day (`codegen: mod.Class.method(args)
through a module alias`, two commits): `gimple_ctypes.TypeLattice.<predicate>(x)` (about 2,600 call sites after the stage-4
codemod) was lowered to the unknown-method stub, so every type predicate was false in the compiled compiler. The closure's
stubbed calls went from 2,941 to 611.

Second measurement (binary built after that fix; probes `*.mojo`, `tools/selfhost_probe.py probe -v`): `x = 1;
print(x)` differs in 11 lines (the two-space indent of `mojo_print`/`mojo_cstr_or_int_release` statements, below),
`def g(a): return a + 1` in 45, the f-string program in 135. What is left:
1. (Narrowed 2026-11-26, lldb on `mojo_selfhost`: `_param_ctype` is called three times for `g`'s parameter `a`; the first
   call, from `free_func_param_ctypes`, answers `"int64_t"` (the miss path: `gen._resolve_type(None)`), and the second and
   third, from `gmp_infer_return_types` and `free_func_param_ctypes` again, answer a STATIC EMPTY STRING. The read is
   `mojo_dict_get_int (gen->_inferred_param_types, 'g')` then `mojo_dict_subscript_str (_ipt_fn, 'a')`, both correct as
   emitted, so `_inferred_param_types['g']['a']` was WRITTEN as `''` by a pass between the first and second call. Find the
   writer (`grep "_inferred_param_types\[" mojo/`: `_gmi_apply_call_site_param_evidence`, `_reconcile_param_container_kinds`,
   the Pass 1.x `_infer_param_types` loop at `module_gen.py:17230`) with an lldb watchpoint on the dict slot, or by
   breaking `mojo_dict_set_str` with `pname == 'a'`.)
   Lead: the first `_param_ctype` call's `param_aug_rebinding_ctype` returns a non-NULL HEAP pointer (lldb `finish` on
   `mojo_middle_funcs_shared_param_aug_rebinding_ctype_48f492.part.0`: x0 = 0x...504b0) for a parameter with no rebinding,
   where the reference returns None; `_param_ctype` then does `if _aug_wide is not None: ctype = _aug_wide`. A function
   returning `None` beside a string in a `str | None` signature is the shape stage 5c's rule 1 says is NULL; check what
   it returns (the None box, or a stale string).
   A function header and prototype with BLANK parameter types and a zero overload hash: `int64_t g_000000 ( a)` where the reference
   has `int64_t g_9f63a2 (int64_t a)`; the call site names the same `g_000000 (3)`. `_signature_ctypes` returns a one-element list
   holding `''` (lldb: `mojo_list_get_str(result, 0)` is `""`), `_param_ctype` itself answers `int64_t` when asked directly, and
   `GimpleGen__param_ctype` is never called, so the empty entry comes from another branch of `_signature_ctypes`
   (`funcs_shared.py` ~152-300; candidates: the `_msig_ct` per-method table, `c_client_callable_ctype(ct)` whose `isinstance(ct, str)`
   is `mojo_isinstance_p (ct, 4)` on an unannotated word).
2. An integer literal operand of a binary operation is empty: `_t1 = ;` where the reference has `_t1 = 1LL;`, and the `a + _t1`
   statement disappears (`def g(a): return a + 1`).
3. Statements built from `_rt_void` / `_void_call` are `'opaque'` (printed at column 0, no `#line`) instead of modelled calls
   with indent 2: `mojo_print (_t3);` at column 0.
4. `print(<int word>)` takes the printf arm in some programs (`malloc (256); sprintf (_t3, "%d", ...)` and an extra `"%d"` string
   literal): a decision that reads a table the binary leaves empty.
5. 611 stubbed calls remain in the closure (`grep stubbed selfhost.ci`): most are real externals (`sys.exit`, `tempfile`,
   `importlib`, `os.makedirs`), and a group is calls into compiler modules this compile had not finished
   (`monomorphize.mangle` x26, `elaborate.extract_struct_source` x27, `module_loader.module_name_for_path` x11,
   `gimple_ctypes.CallExpr(...)` constructor x16): the same order dependence inside the import cycle.

## Status 2026-11-30 — FIXED: every statement-position call lowered to `(int64_t)0`

Re-probed after the 2026-11-28 state (`tools/selfhost_probe.py build shp`, then
`probe shp corpus`, diffed against `python3 fire.py --dump-full`). The 18-program corpus was
**0 identical / 18 DIFFERENT**; `print(1)` alone produced

    void _toplevel (void) { ...
      _t1 = (int64_t)0;        /* the whole print(1) statement */
    }

with no `mojo_print` anywhere in the `.ci`.

Root cause, lldb-measured (`breakpoint set -n
mojo_backend_gimple_emit_stmts__gen_stmt_ExprStmt_ba2192`, then the instruction after its call to
`try_lower_constrained`): **`_try_lower_constrained` answered its "not a constrained call" miss with
a NON-ZERO word.** Both `isinstance` checks at the top of `_gen_stmt_ExprStmt` pass (verified by
reading the node: header tag `287938429` = ExprStmt, `value` pointer header `2039066003` = CallExpr),
`raw_name` is `'print'`, and then the caller's

    _constrained_res = ggc._try_lower_constrained(gen, node.value)
    if _constrained_res is not None:
        return

returned before the print arm. Two representation mistakes composed:

1. `_try_lower_constrained`'s miss was bare `return None`, while its other arms return 2-tuples; in
   the compiled binary that slot is a word and the `None` came back as the shared None box
   (non-zero), not the NULL the reference's Python `None` means.
2. Its own miss DETECTION was `if cond_node is None:`, and `cond_node` starts as the bare word `0`
   — which `mojo_word_is_none(0)` answers False for — so a non-constrained call (`print`,
   `len`, any call) was treated as constrained, its missing condition evaluated, and a REAL tuple
   returned for it.

The fix (both halves, one contract): detection is an explicit `_is_constrained` flag set only by
the callee-name match, and the miss is the INTEGER `0` (the zero word), with both callers testing
`if result:` (`!= 0`). `()` was measured and rejected — an empty tuple is a heap MojoList pointer,
also non-zero. `None` is wrong for the same reason. The failure modes are documented at the
function, so the next "returns optional, tested with `is not None`" helper does not repeat it.

Measured after (`shs`, same corpus):

    print(1):   _t1 = mojo_cstr_or_int_str (1); mojo_print (_t1); ... mojo_print (newline)
    corpus:     6 identical / 12 DIFFERENT   (was 0 / 18)
                identical: m2 (while), m3 (for), m4 (dict), o1, o3, q1 (annotated call)

The remaining 12 are the pre-existing inference/string divergences this doc already lists (the
unannotated-parameter evidence in item 1, the `a + 1` string join in item 2's neighbourhood, item 4's
printf arm, item 5's stubs) — not the universal call loss. New pin: `test_selfhost.py`'s
`run_produced_binary` now links and RUNS the `.ci` the compiled compiler produces for `print(1)` and
requires stdout `1\n`; content-shape checks alone cannot see a `.ci` that compiles and prints
nothing.

## Status 2026-11-30b — next divergences measured (the 12 remaining probes)

After the miss-sentinel fix (`_try_lower_constrained`, above), t5
(`def g(a): return a + 1` / `print(g(3))`) still differs in three independent ways, and this is the
script for the next round:

1. **The unannotated parameter is `char *` in the self, `int64_t` in the reference.** Asked the
   reference directly: `infra_infer._infer_param_types(gen, g)` returns **`{}`** (the body gives no
   evidence), and `funcs_shared.param_aug_rebinding_ctype`'s `None` returns are emitted as
   `(char *)(int64_t)0` with the caller testing `_t != 0` — i.e. the reference's whole chain answers
   NULL/`int64_t` for this shape. So the self's `char *` is NOT the reference path: it is a
   compiled-path miscompile in the signature/evidence chain, and the earlier lldb lead still
   stands (the first `_param_ctype` call answers `int64_t`, the second/third read an EMPTY STRING
   out of `_inferred_param_types['g']['a']`; the writer is between the calls).
   Next: one instrumented build with `_debug_note` in `_param_ctype`
   (func/pname/ptype/`ctype` at entry and after the `_ipt_fn` read) and at the writers
   (`_gmi_apply_call_site_param_evidence` end, `_gmh_reconcile_augmented_param_types`,
   `_gmp_collect_param_value_obs`), run on t5 with `MOJO_DEBUG=1`.
2. **`1` is `_t1 = 1LL;` in the reference, `_t1 = (int64_t)1;` in the self** (a literal lowering
   difference; localise with `emit_exprs._lower_IntLiteral`'s two branches — the self took the
   `_new_temp` arm, whose guard is `-0x80000000 <= value <= 0x7FFFFFFF`).
3. **The startup constructor attribute**: the reference emits
   `void __attribute__((constructor, used)) _mojo_register_str_pool(void);` + definition
   (`module_gen._gmp_emit_str_pool_globals`), the self emits
   `static void __attribute__((constructor)) _mojo_register_str_pool(void) {` — a spelling that
   exists NOWHERE in `module_gen.py`, and the source is an implicit ADJACENT-STRING-LITERAL
   concatenation. Treat that as its own lead: check what the compiled parser does with adjacent
   string literals in a call argument before assuming the emitter.

The 6 programs that became identical (`m2`, `m3`, `m4`, `o1`, `o3`, `q1`) are the regression guard
for the landed fix; the 12 above are the next queue.

## Status 2026-11-30c — the `char *` parameter: two None-box traps fixed, the remaining signal measured

`def g(a): return a + 1` / `print(g(3))` still gives `char * g(char * a)` in the self where the
reference has `int64_t`. Two representation traps in this chain are fixed and landed
(`param_aug_rebinding_ctype`'s miss and the empty `_inferred_param_types` read, see commit
`78b58e977`); the residual is now localised further than the 2026-11-28 text:

- Root of the SIGNATURE: the self's `_infer_param_types(g)` returns `{'a': 'char *'}` where the
  reference returns `{}`. `_param_ctype` then believes the table; nothing else in the chain is
  wrong.
- lldb on the clean binary (`si2`, the tree WITHOUT probes): the write is
  `mojo_dict_set_str(inferred, "a", "char *")` from `_infer_param_types`, and the machine code
  performing it is the **last-resort arm** — the block computes `len(_struct_evidence_list) == 0`
  (`mojo_list_len`; `cset eq`) and then stores `char *`, i.e. it is the
  `if pname not in inferred and is_string_method and len(_struct_evidence_list) == 0` site. So
  `is_string_method` is TRUTHY in the compiled engine for a body whose only expression is
  `a + 1`.
- The `+` arm itself is not the source: an instrumented build printed
  `ADDARM: param=a b_int=1 b_str=0 b_ident=0 strish=0` — `_expr_is_stringish(<IntLiteral 1>)` is
  False in the binary exactly as in the reference. The setter that flips `is_string_method`
  therefore sits elsewhere in the scan; the bool-dict slot is reused across the function
  (`[x29,#0x698]` has five writers), so the next measurement is a typed probe of that slot at the
  last-resort, or a dedicated nested-closure setter probe.
- **Instrumentation cost, measured:** adding debug notes to `infra_infer`'s nested closures makes
  the selfhost build FAIL with `implicit declaration of function
  'elaborate_Elaborator___init__'` (a declaration-order regression the probes perturb); the same
  tree with the probes removed builds cleanly. Keep probe edits out of that file, or add them in
  the outer function only, and expect to bisect.

Verification of the landed parts: `compile_stdlib` 610/0 (0 unexpected, 0 refusals),
`test_gimple` 476/0; the reference still emits `int64_t g_9f63a2 (int64_t a)` for the repro.

**Re-probed after the 151fee1f3 landing (same tree): corpus 7 identical / 11 DIFFERENT**
(was 6/12; `m1` — `x = [1,2,3]; print(len(x))` — joined the identical set, so the same class of fix is
still moving the line). The residual `char *` parameter cluster is `t5` and `q2`-`q5`, i.e. the
unannotated-scalar case above; commit 151fee1f3's own message says the wrong `char *` parameter types
in stage2's `.ci` "come from elsewhere and are still being measured", so that class is UNDER ACTIVE
WORK in the integrator's lane — do not race it here. The `1LL` vs `(int64_t)1` literal difference
recorded in the 2026-11-30b entry is gone from `t5`'s diff at this HEAD.

## Status 2026-11-30d — 17 of 18 probes identical; the char* class was the boxed-bool bug

Re-probed on the tree with `377b3dda7` (the 2026-11-30c entry's "under active work" lane):

    corpus: 17 identical / 1 DIFFERENT      (0 / 18 at this doc's start; 7 / 18 before 377b3dda7)
    identical: m1 m2 m3 m4 m5 m6 m7 o1 o3 o4 q1 q2 q3 q4 q5 t5 tc
    different: o2

The whole `char *` parameter cluster (`t5`, `q2`-`q5`, `m5`, `m6`) is GONE, and `377b3dda7`'s own
message names the exact mechanism this doc's 2026-11-30c entry was chasing: its `and/or` arms
re-boxed an already-boxed Python bool (`(int)` of the box pointer is non-zero), so
`_infer_param_types`' last-resort/`or` chain read a boxed FALSE as true and typed integer parameters
`char *`. That is the "last-resort arm measured" entry above — the flag was not set by the scan, it
was read as true by the disjunction. No work is owed here; the record stays as the measurement that
matched it.

The one remaining probe is `o2` (`f(): empty=[]; print(len(empty)); s=[1,2]; print(s)`), and its
difference is a REPR-HELPER CHOICE plus the preamble that choice pulls in:

    ref:   _t10 = mojo_repr_list_ints (s);
    self:  _t10 = _mojo_repr_list (s);

and because the second name is one of the generic-repr cluster helpers, the self's module keeps the
whole 300-line cluster (`_mojo_dispatch_repr`, `_mojo_repr_list`, `_mojo_generic_elem_repr`,
`__mojo_register_struct_repr_o2`, …) that `_drop_unreachable_repr_cluster` withdraws from the
reference. So the program's own output is right; what differs is `_list_repr_fn`'s reading of the
element type for `s` (`gen._elem_types` / `_struct_slot_kinds` at the print site): the reference
still knows `s` is an int list, the self does not and falls to the generic helper. Both engines'
literal lowering is identical (`mojo_list_append_int` + `mojo_list_set_kinds("ii")`), so the missing
fact is the compile-time propagation from the literal temp to the bound NAME.

## Status 2026-12-01 — corpus 18 of 18 identical; the next class is CLASS-INSTANCE CONSTRUCTION

`o2`'s element type was the LAST divergence in the small-probe corpus, and it is fixed:

    corpus: 18 identical / 0 DIFFERENT      (built from 653fa749e + this change)

Root cause, measured with a temporary `_debug_note` in `_list_repr_fn` and the
`MOJO_DEBUG=1 /tmp/<build>/mojo_selfhost --dump-full o2.mojo` run, then normalized away: the
element type is RECORDED (`gen._elem_types['s']` names `int64_t`), but the raw table read
`gen._elem_types.get(rav)` hands the compiled engine the table's stored slot rather than a value the
type predicates accept — `TypeLattice.is_word` answered False in the self while the reference
answered True for the same spelling. `gimo._elem_stored` is the documented stage-4 accessor for
exactly this ("bridges the table's three shapes … and the self-hosted erased-slot sentinel"), so
`_list_repr_fn` now takes its three element-type answers through it:

    is_list(_elem_stored(..)) / is_list(_elem_stored(..)) / et = _elem_stored(..)

and the same raw-read-to-predicate class is closed at its four other sites: `emit_calls.py`'s
`sum`/average element test (`is_double`) and two element-carry `is_word` tests, `emit_stmts.py`'s
field-list `is_dict`, `emit_resolve.py`'s boxed-tuple-element `is_word`. Those five are
behaviour-identical on the reference path (`_elem_stored` returns a `Type` as-is, a spelling
unchanged) and normalize the compiled path's erased slot.

`o4` (`a = []; a.append(n); print(len(a))`) is identical again too. It showed a stray
`_t3 = mojo_box_none()` with a 29-line diff in one intermediate build; the clean rebuild on the SAME
source is identical, so that was a build that raced an integrator landing, not a tree defect — the
reason the doc already says to re-derive after a landing.

### The next class is measured: class instances, not expressions

The small-probe corpus is clean, so the next step needs a BIGGER program. `pydiff:8` (the first eight
of `tools/pydiff_ok.txt`) measures:

    8 / 8 DIFFERENT, and 4 of them rc=139 (SIGSEGV in the built binary):
      classes_01_basic_class             rc=0     291 diff lines
      classes_02_mixed_field_types       rc=139  1979
      classes_03_none_field_later_set    rc=139  1554
      classes_04_list_field_append       rc=139  1940
      classes_05_return_values           rc=0     385
      classes_06_methods_calling_methods rc=0     292
      classes_07_default_arguments       rc=139  1712
      classes_08_class_vs_instance_attrs rc=0     457

The FIRST divergence in `classes_01` is the whole shape of an instance construction:

    ref:   _init_Rectangle (&_owned_storage1_r);  _t2 = &_owned_storage1_r;  r = _t2;
    self:  _t1 = _alloc_Rectangle ();  Rectangle___init__ (_t1, _t2, _t3);  r = _t1;

i.e. the reference takes `emit_infra.maybe_stack_alloc_owned_ctor` (ownership analysis decides the
instance can live on the stack) and the self declines it and heap-allocates. Every temp number after
it shifts, which is why the diff is a whole-body rewrite rather than one line; the four SIGSEGVs sit
on top of that (an analysis result the reference relies on is missing). This is the item for the next
round: decide which input to `maybe_stack_alloc_owned_ctor` differs (its eligibility check reads
`_owned_free_candidates`, the annotation, and `_is_selfhost_file`-keyed tables), then re-probe
`classes_01` and `pydiff:8`.

## Status 2026-12-01b — FIXED: a tuple-unpack loop target was `(\x01, \x01)` in the compiled compiler

The class-instance work above led to the real root of a much larger class, and it is the
unannotated-return-value bug in one parser method. Measured with the `.ast` dump (`--dump`), which
is the compiled compiler's own parse, so it shows the corruption before any codegen:

    ref:  ForStmt(target='(alpha, bb)', iterable=...)
    self: ForStmt(target='(\x01, \x01)', iterable=...)

`Parser._parse_unpack_target` had NO return annotation, so the compiled compiler typed it `int64_t`.
`_parse_for` does `names = [target]` from that result and then `", ".join(names)`; with an int64 list
the join emitted ONE 0x01 BYTE per element (the length of the name is NOT involved: `alpha` and `bb`
both came out as a single 0x01). The annotation `-> str` fixes it, and the same idiom the file already
documents for `_loop_continue_bb` ("the `-> str` return annotation is load-bearing for the
self-hosted compiler") is now stated at the method too.

What the corruption was costing, all measured on one binary:

    user program `for alpha, bb in pairs: print(alpha); print(bb)`:
      before: `int64_t \x01;` + ` \x01 = ...` in the C, then `/* ct param or undeclared: alpha */`
              -> both names read as the undeclared word 0 (and `-fgimple` rejects the C)
      after:  the loop compiles and RUNS correctly (prints 10 / xyzw / 3 / xy)
    the compiler's own source: every `for a, b in ...` in it bound nothing, which silently
      disabled the passes that iterate pairs — `literal_bindings.scoped_calls` (call-site
      parameter evidence), `_summarize_params` (`(pname, type)` pairs), `_gmi_apply_call_site_param_
      evidence`, Pass 2c's `zip(struct.methods, overload_ids)` scans
    corpus: still 18 identical / 0 different (no regression)
    pydiff:8: still 8/8 different; classes_01 still emits no `_owned_storage` (the two
      `_init_Rectangle` in it are the helper's definition and the call inside it, not stack
      allocations). The analysis can finally walk `callee.params`, but its struct-receiver
      arm is still skipped — see 2026-12-01c.

Next, in order (2026-12-01b):
1. The other three of classes_01's five `Rectangle(...)` bindings still heap-allocate. With the parse
   fixed, re-measure `_compute_owned_free_candidates` for `main`: which of the five is still absent
   and why (`_definitely_assigned`'s terminal set, or a use the scan still treats as an escape).
2. `classes_02/03/04/07` still SEGFAULT the compiler (rc=139). With tuple targets no longer corrupt,
   the first remaining crash is a fresh stack, not the old analysis.

## Status 2026-12-01c — FIXED: the ownership analysis's struct-receiver arm (classes_01/05/06/08 identical)

The class-instance divergence above was the ownership analysis silently losing every struct-method
call. Two defects, both the module's own documented self-hosting classes:

1. **Chained reads.** `node.func` / `node.func.obj` are read off an untyped parameter, so the
   compiled backend answers them through dynamic dispatch; `isinstance(node.func.obj, IdentExpr)`
   then saw a boxed word and the receiver arm never ran. `fire_compiler` already provides the cure and
   `mojo/middle/infra_infer.py` uses it — the `_as_callexpr_node` / `_as_member_node` /
   `_as_ident_node` views, which make the following field loads direct. `ownership_destruct` was the
   one analysis module that never adopted them. Measured: before, the arm printed nothing; after,
   every `r.area()` / `r.perimeter()` / `r.scale(...)` reaches it.
2. **`dict.get` of a class table, no default.** `_resolve_callee` returned
   `funcs.get(name)` / `methods.get(member)`, and a miss on the compiled path is NOT Python's None (it
   is the shared None word / the miss sentinel), so `callee is None` was FALSE for every method call
   and the receiver arm was skipped even when reached. Measured with a three-operand probe:
   `and3 011 -> 0` (operand 1 = `callee is None` was `0`). Now presence test + indexed read, at both
   levels of the `facts.structs` dict-of-dicts as well.

Result on the self-hosted binary built from this tree:

    corpus:   18 identical / 0 different (no regression)
    pydiff:8: 4 identical / 4 different, and the four that are different all still SIGSEGV the
              compiler; before this change 0 of the 8 were identical
      classes_01_basic_class            identical   (was 291 diff lines)
      classes_05_return_values          identical   (was 385)
      classes_06_methods_calling_methods identical  (was 292)
      classes_08_class_vs_instance_attrs identical  (was 457)
      classes_02/03/04/07               rc=139, compiler SIGSEGV

`classes_01` now emits the reference's three stack allocations
(`_owned_storage1_r`, `_owned_storage23_z`, `_owned_storage30_n`) and the same `_init_Rectangle`
calls; 9 `_owned_storage` occurrences, the reference's count.

### The next class is measured, and it is `None` as a CALL ARGUMENT

All four remaining crashes take `None` into a parameter (`Record(..., None, True)`,
`self.owner = None`, `for x in None`-shaped defaults). Reduced to five lines:

    def f(x):
        if x is None:
            return 1
        return 0
    print(f(None))

    ref:  _t1 = mojo_box_none ();  _t2 = f_9f63a2 (_t1);   -> prints 1
    self: _t2 = (int64_t)0;       _t1 = f_9f63a2 (_t2);   -> prints 0

The callee's body is byte-identical in both (`mojo_word_is_none (x)`); the CALL SITE differs. The
reference boxes because it decides `f`'s parameter is a box-holding parameter
(`_box_param_call_args` -> `box_word_value`, whose `None` arm is `mojo_box_none`) and the self does not
make that decision. `g(x=None)` (a default) and a local copy both work, so this is specific to the
argument binding. Next round: find the box-holding-parameter decision (`boxed_param_names` /
`param_default_none_names` / `_infer_param_types`' `None` evidence) that the compiled compiler does not
reach, and the SIGSEGV in the four class programs should go with it. The `None` representation itself
is the stage-5c vocabulary — landed 2026-12-02, its doc deleted with the fix, the decision rules
living on in test_gimple_runner's stage5c cases — so the fix belonged to that vocabulary.

## Status 2026-12-04 — the compiled compiler builds and runs again: corpus 2 -> 14 of 18 identical

The self-host closure had regressed (2026-12-01..03 landings) to a binary that did
not build (gcc errors), then did not start, then matched 2 of 18 probes. Landed:

- build: NVIDIA sidecar entry points renamed `nvidia_*` (two sibling modules shared a
  free-function name, so the self-host import was "ambiguous"); `ownership_check.check_module`
  -> `check_module_ownership` and both modules added to `_SELFHOST_SIBLING_MODULE_PREFIXES`;
  `_adopt_emitted_sig` keeps the `'...'` sentinel; `gen._cast` instead of inline `(void *)`
  in call operands; class-attr `TypeLattice` aliases (`T = TypeLattice`) removed (dynamic
  getattr); `_as_set` views in `ownership_destruct`; `compile_to_gimple` prototype carries
  `auto_gpu`/`gpu_target`.
- startup: `comptime._HOST_MACHINE`, `stdlib_path` (no `os.environ_snapshot`), module-level
  `import os` in `closures.py`, `tsolve.lower` imported as `_lower`.
- raw `id(list)` dict keys -> odd keys `id(x)*2+1` (a list key was classified by value and
  raised "unhashable type: 'list'"); `readers: dict[int, bool]` annotation in `tsolve/solve.py`.
- the None-as-argument class, three more sites: `_lie_global_window` tested
  `_imp_fields is not None` on a None passed as a call argument (true -> every module-global
  read became `__globals.`); `_param_struct_name` tested `ptype is None` on the word 0;
  `_direct_call_binding_message` used untyped `.get()` (a miss is the shared None BOX, truthy)
  and iterated an untyped `node.args or []` (flaky SIGSEGV: a string walked as a list).
  Rule: presence test + indexed read, typed locals, never `.get(k) or ...` / `x or []` on
  an untyped receiver in the self-hosted path.

Remaining 4 of 18 (all small, all the word-representation class): m6 (`if x:` on an untyped
parameter lowers to `x != 0` instead of `mojo_truthy_word`), q2/t5 (`1 + a` constant folded
operand emitted as a `1LL` literal word instead of the reference's two-temp `mojo_add_words`),
tc (a `char *` temp where the reference has `int64_t`). Next: probe `p1.mojo`
(`f(None)`) and these four with `selfhost_probe.py probe ... -v`. Verification this round:
compile_stdlib FAILED 0 (0 unexpected); test_ownership_check 40/40, test_tsolve 84 OK,
test_type_lattice_predicates, test_type_string_ratchet pass; test_gimple_lint has 1 failure
(`emit_nvidia.py:219`, not touched here). Not run: bootstrap/gate (owner's call).

## Status 2026-12-04b — corpus 18/18 identical again, `f(None)` identical, `pydiff:40` crash-free (22 of 40 still differ)

Landed after the 2026-12-04 entry above (commits fd30e414c..6159f08cc), all in the compiled
compiler's own source, each found by a debugger trace of one divergent program:

- an absent parameter annotation is the word 0 in a tuple element: the shared `_ann_absent()`
  (fire_compiler.py) replaces `p[1] is None` at 18 sites (infer, emit_infra, module_gen, solvers,
  exprtypes, emit_calls, emit_stmts); this one class closed m6/q2/t5/tc (untyped-parameter truthiness
  and `1 + a`) and the class-constructor `char *` parameter evidence (classes_02/04/11/41 identical).
- a None passed as a call argument is 0 in the callee: `_restore_binding(saved)` (every comprehension
  over a free name), `_lie_global_window` (`__globals.` for every module global), `_param_struct_name`.
- untyped `.get()` miss is the truthy None box; untyped `node.args or []` walked as a list: typed locals
  and presence tests in `_direct_call_binding_message` (the flaky SIGSEGV).
- function-local stdlib imports and `getattr(module, ...)` are null/dynamic in the compiled binary:
  `unknown_decl_check` now holds a literal builtin-name set and imports `_BUILTIN_NAMES` directly
  (this was the `f(None)` blocker: `None` read as undeclared, empty-message SyntaxError).
- the pointer-view helpers `_as_str(e: object)` & co. read as box-holding, so a call on a `char *`
  boxed it and returned the BOX: `_as_str(list_ptr) in d` missed a present key and every `for w in
  words` read through `mojo_list_get_boxed_tagged`. `_box_param_call_args` now exempts the helpers.
- `str(id(x))` keys instead of raw int keys where an int-keyed dict is iterated (`_vu_refs`), odd-id
  tuple keys for two caches, `Parser._try_finally_stack` row in the hardcoded Parser layout (upstream
  PEP 765 added the field without it), runtime `MojoInterpolation`/`MojoTemplate` C types renamed
  `MojoTStr*` (they collided with the generated structs of the interpreter classes of the same name).

Measured: `selfhost_probe.py probe <dir> corpus` 18/18 identical, `p1.mojo` (`f(None)`) identical,
`pydiff:8` and `pydiff:40` every program runs rc=0 (no segfault, no unhandled exception). Still different
in `pydiff:40`: 22 programs, all codegen-text divergences, smallest first: containers_07 (24 lines:
`mojo_repr_list_intlists` vs `mojo_list_get_kinds`+`mojo_repr_list_kinds` — the list's per-slot kinds are
not recorded), classes_12 (27: field `value` typed `int64_t` instead of `char *` — constructor literal
evidence through a default-None parameter), containers_20 (38), classes_14 (73), classes_38 (86).

Verification: compile_stdlib `FAILED: 30 (0 expected, 30 unexpected)` — the same 30 at upstream
commit 0578c9397 in a clean worktree (all `t"..."` uses; upstream's open PEP 750 t-string
gimple-lowering bug), so this work adds none; build_stdlib_dylib builds
(16 modules skipped); test_ownership_check 40/40, test_tsolve OK, test_type_lattice_predicates pass;
test_type_string_ratchet and test_gimple_lint each have failures that this work did not add (0 added
`gen._emit(`/`endswith('*')` lines since 0578c9397). Not run: bootstrap / gate (owner's call).

## Status 2026-12-05 — pydiff:40 22 -> 12 differing programs; the next wall is `Type` objects in the compiled compiler

Landed after the 2026-12-04b entry (commits 29a23fc63 and the four after it), each found by tracing one
divergent probe with lldb:

- constructor literal evidence reached the wrong parameter: the `__init__` parameter list compared an
  unpacked name `!= 'self'` by pointer (so `self` led the list), the struct-method signature loop tested
  `ptype is None` (absent annotation = word 0), and `getattr(x, 'param_defaults')` on an untyped receiver
  made `pname in defaults` true for every parameter once any default existed (module_gen.py).
- `_inferred_param_types.get(fn, {}).get(p)` misses were the truthy None box, so a parameter's FIRST
  observation was never recorded: `_ipt_get` (presence tests, '' when absent) at the five gates;
  `_param_ctype` (funcs_shared.py) used `ptype is None` so a forwarded `mk(v)` was `int64_t` at its
  definition and `char *` at its prototype.
- `_get_actual_type` / global reads / raw `_elem_types` reads handed a `Type` OBJECT to a `str` consumer.

Measured: corpus 18/18 identical; `pydiff:40` every program rc=0; still different (12): classes_08 (516
lines), 14 (73), 25 (212), 26 (589), 28 (13), 30 (8), 38 (86), containers_01/03/06/07/10/20.

NEXT WALL (reproduced by `k6`: `r.xs = []; r.xs.append(E(..)); print(r.xs[1].amount)` -> `_t22.amount`
where the reference emits `_t22->amount`): `gen._elem_types` / `_actual_types` hold interned `Type`
objects (GIR stage 4). In the compiled compiler `isinstance(v, gir_types.Type)` on an untyped `v` is False
(attribute read off the module alias `gir_types`), so `_elem_stored` / `_elem_name` / `_elem_of` fall to
`_as_str(v)` and return the object pointer as a string (lldb: `_get_actual_type` returned an object whose
header word is 0x28035a and whose first field points at the `Type` class descriptor; "Z\x03(" as text).
Tried and reverted: a NAME import (`from mojo.ir.types import Type as _GirType`) makes the isinstance
true, but then the `Type` branches run and `AttributeError: name` appears (m5, classes_01): a dynamic
`.name` read on a `Type` — `Type`'s fields are not in the closure's struct tables. The fix is both halves:
the name import AND typed `.name`/`.kind`/`.bits` reads (`_et: Type = v; _et.name`) at every `Type`
consumer in mojo/middle/types.py, mojo/ir/types.py methods that compare `self is INT` (module-global
identity), emit_infra `_elem_of`, emit_loops `_get_actual_type`; or stop storing `Type` in
`_actual_types` (declared `dict[str, str]`). Probe with `k6`/`k7`-shaped files after each step.

Verification (no gate/bootstrap run): compile_stdlib `FAILED: 30 (0 expected, 30 unexpected)` — identical to
upstream commit 0578c9397 in a clean worktree (all `t"..."`, the PEP 750 t-string gimple-lowering bug);
build_stdlib_dylib 16 modules skipped, built; test_ownership_check 40/40; test_tsolve OK;
test_type_lattice_predicates 0 failures; test_link_mode 57/57; `c_oracle check` 288 programs + 35 coroutine
programs identical; test_gimple_lint 2 failures not from this work (`2 binary operations are spelled as
text`; `rt_sigs.py` was stale from upstream's t-string runtime and is regenerated here).

## Status 2026-12-05b — `make bootstrap`: stage-2 dumps all green; the compiled compiler now parses `fire.py`

`bootstrap-stage2-dumps` (every file, incl. `fire_compiler.py` ~33 min and `myinterpreter.py` ~33 min) passes;
`bootstrap-stage2-transitive` (`./mojo --dump-full ../fire.py`) was reached and failed twice, each fixed:
`AttributeError: getmtime` (runtime `mojo_os_path_getmtime` + lowering) and `AttributeError: group` (the
compiled `re.sub` callback receives only group 0, so `_merge_string_literals` now scans instead of
`re.sub(..., lambda m: m.group(1) ...)`). Stage 3, `bootstrap-verify`, `bootstrap-validate` have not yet run.

Hazards the compiled compiler has, each found and fixed on the way (rules for new compiler source):
- an untyped `.get()` miss is a truthy None box: `d.get(a) or d.get(b) or []` breaks (`_pdefs_for`, `_ipt_get`);
- untyped list elements / tuple-unpack slots are erased words: index the pair, use `_as_str` /
  `_as_funcdef_node` / `_as_structdef_node`; `getattr(obj, 'x', dflt)` on them yields the default;
- `isinstance(x, gimple_ctypes.X)` on a param inferred `list` is constant false: annotate `x: object`;
- tuple dict keys are encoded objects (rebuilt keys mismatch): text keys (`_dict_key_callable_ret`);
- `dict(list_of_pairs)`, list/generator comprehensions and `+=` over untyped results are unsafe;
- a dynamic `os.path.X` with no lowering raises AttributeError; `re.sub` callbacks see group 0 only.
Also: `_local_bindings` was one walk per name (26 min dump) and is now one cached walk per body.

## Status 2026-12-07 — `--dump-full ../fire.py` no longer crashes; it is correct but over the 60-minute step limit

`bootstrap-stage2-transitive` (`cd stage2 && ./mojo --dump-full ../fire.py`) now runs to the 150-minute
test ceiling with ZERO errors (`s2t15`, `s2t19`: rc=124, peak 31-39 GB, no `# ERROR` line), so the
remaining failure is TIME and MEMORY, not output. What got it there, each a committed fix (branch
`gir-perf`; master was mid-merge in `formal/macho.py` when these landed):
- `mojo_list_slot_kind` read past the NUL-terminated kinds string and boxed struct pointers (`AttributeError: line`).
- `Summarizer._push/_pop`, `find_*_in`, `scope.cls`: None through a tuple slot / `object` field, mixed-kind
  list rows and `.get()`-miss truthy Nones (homogeneous lists, membership tests, `scope.cls != ''`).
- the tokenizer's per-line `reversed(out)` copy and the per-character `strlen`/code-point scans were
  quadratic (runtime resume cache + length cache), and a look-behind `src[i - 1]` rescanned from byte 0
  (the resume cache now walks back).
- `coro_lower_imported` / `coro_register_imported`: two-hop module attribute reads
  (`gimple_codegen.gimple_gen_coro.lower`) are missed at run time; one-hop helpers instead.
- `imports.is_stdlib_module` (a frozen name table): the compiled binary cannot run
  `importlib.util.find_spec`, so `import os/ctypes/hashlib` reported "unable to locate module".
- `_wrap_signed64`: a literal of 19+ digits reached the bignum branch, `int('1844...')` is `-1` compiled, and
  the bignum subtract faulted. Now wrapped on the decimal text with two 32-bit limbs (equal to CPython on 40k values).
- `module_gen.xg_record_scalar_args`: `_xenc is not None` on a value from a `(call, enc)` tuple slot (None
  compiled is not what `is not None` tests) passed a null def to `scope_index`; `isinstance(.., FunctionDef)`.
- runtime: `_key_is_int_text` (every str-keyed dict probe) and `_class_find` were linear scans; now hash indexes.

2026-12-07 later, measured on the rebuilt stage 2 (branch `gir-perf2`): (a) `_drop_unreferenced_unimpl_stubs` ran a
lookaround regex over every part of every module; one 25-minute sample of `--dump-full ../fire.py` was 95%
`fre_run` under that call. Replaced by `_names_identifier` (`str.find` + boundary test, equal to the regex on 60k
random strings). (b) With that gone the run is no longer time-bound, it is MEMORY-bound: `s2t21` hit a 55 GB
ceiling in ~10 min and `s2t22` hit 96 GB (the `stage` class) in ~15 min, with the profile then dominated by
registry probes (`_pr_has`/`_pr_home` via `mojo_is_boxed`, `mojo_is_registered_list`...) because the `_reg_*`
tables hold tens of millions of entries and every probe is a cache miss. (c) Reference point: CPython's
`python3 fire.py --dump-full fire.py` peaks at 9.8 GB in 7.5 min (2889 `_compile_imported_module` calls, ~30M set
elements snapshotted across 14 rollback sets). (d) Heap of a 100 s `--dump-full ../imports.py`: 7.4 GB, 91.7M live
blocks (avg 76 B), ~2 GB of it the big registry/kinds tables (1.3 GB + 0.5 GB single blocks). So the compiled
compiler needs ~10-20x CPython's memory and cannot be rescued by a bigger ceiling (the machine has 128 GB).
THE NEXT STEP IS MEMORY RECLAMATION, not another hot spot: nothing the compiler allocates is ever freed
(`_reg_dict`/`_reg_box`/`_reg_tuple`/kinds rows keep every dict, list and box reachable, ~1 KB and ~13,500
allocations per trivial function). Ordered options: (1) extend `ownership_destruct.py`/`_emit_owned_local_frees` past
its "no try/except, no nested def" exclusion (the big compiler functions all have one; `_compile_imported_module`
alone snapshots ~15 sets per call and frees none); (2) stop registering short-lived boxes/lists (a per-call arena
reset around `_walk`-style passes); (3) a precise sweep over the registries, since they already enumerate every
list/dict/box; measure each with `heap <pid> -s` and `malloc_history -callTree -invert` on `--dump-full ../imports.py`
(100 s, 7 GB) rather than on `fire.py`.

MEMORY/TIME PROFILE (measured earlier; superseded in part by the paragraph above). The compiler allocates and never frees: about 2 MB and 13,500
allocations per trivial function (1600 one-line functions: 3.3 GB, 100 s; hello world 44 MB). Only ~2% is
unreachable because `_reg_dict`/`_reg_box`/`_reg_tuple` keep every dict, list and box reachable.
`malloc_history` puts `mojo_dict_new` first: `_mojo_dispatch_asdict` per AST node per walk in
`middle/coro.py::_walk` (passes `scan_callsite_param_kinds`, `dead_ternary_calls`,
`compute_pointer_evidence`), then function-local dicts in `quick_type_raw`, `closure_info_for_ident`,
`param_ctype`, `infer_local_var_types_core`, `infer_param_types`. NEXT STEP, in order: (1) iterate a node's
fields without building a dict per visit in the coroutine pre-pass walker; (2) free function-local dicts
(`doc/OWNERSHIP_MODEL.md` Phase 3); (3) re-sample the real run (`sample <pid> 30`) at 25/50/80 minutes to
find what dominates after (1)-(2). Stage 3, `bootstrap-verify` and `bootstrap-validate` have not run.

## Status 2026-12-07b — the memory wall moved: the full `fire.py` run now passes 16 minutes at about 50 GB

Measured with `stage2/mojo --dump-full ../fire.py` under `tools/memslot.py --gb 96`, one binary per row:

| run | binary adds | RSS at 5 / 12 min | result |
|---|---|---|---|
| s2t25 | snapshot release, trie probe by path, keyword lists | 25.7 / 68.9 GB | killed at 96 GB, ~15 min |
| s2t26 | + `coro._walk`/`_walk_ast_into` without per-node dicts and lists | 23.9 / 60.7 GB | killed at 96 GB, ~16 min |
| s2t27 | + `candidate_rules` type-code fast path, lazy `_all_nodes`, erased-None fixes | ~14 (at 4 min) / 62.9 GB | still running at 17+ min, 45-51 GB (memory FELL after 12 min) |

What landed (all on `gir-perf2`, each rebuilt with `bootstrap-stage1-transitive bootstrap-stage2-cc` 4/4, and each
output compared with the previous stage 2 on `cas.py --dump-full`, identical after path normalisation; `c_oracle`
289 programs + 35 coroutine programs byte-identical for the walker commits):
- `ast_rewriter.candidate_rules` returns one shared empty list for a term whose type code no rule starts with (101 of
  455,757 real terms have any candidate), instead of a discriminator list, two strings and a joined key per node.
- `coro._walk`, `register_async_result_kinds._walk_async_funcs` and `fire_compiler._scan_yield_bearing` read a node's
  children through one cached per-class field-name list (`fire_compiler._ast_field_names`), not `__dict__` /
  `dataclasses.fields` per node. `exprtypes._walk_ast_into` no longer allocates a default list per lookup.
- `_dead_branch_calls` walks each top-level statement once for dead ternaries (it re-walked a statement's subtree
  once per nesting level); `_all_nodes` is built at the first namedtuple instead of for every module.
- Two erased-None sites that dropped imported modules with `AttributeError: name` (found by an lldb breakpoint on
  `mojo_raise_attribute_error`): `ownership_destruct`'s `callee` (`isinstance(callee, N.FunctionDef)`), and
  `presence_set_emit`'s unannotated `sdef`.

Still open, in order:
1. One `# ERROR: compiling imported module 'mojo.middle.module_shared' ... ValueError: not enough values to unpack
   (expected 2, got 0)` in the full run: a module is silently dropped. Break on `mojo_raise_unpack_error` the same
   way (the unpack is in compiled-compiler code, not in `module_shared.py`'s own try/except at line 753).
2. The run has not yet been seen to finish; the stage-2 transitive step still needs a time and memory ceiling it fits.
3. Live data is about 10 GB (CPython's peak for the same job); everything above that is garbage the compiled runtime
   never frees. Registry tables alone were 17 GB at 12 min (`_kinds` rows 40 B at load <= 0.5, `_PtrReg`).


## Status 2026-12-08 (the dump parses and type-solves; it does not yet fit in memory)

**Where it stands.** `cd stage2 && ./mojo --dump-full ../fire.py` no longer crashes: the rollback segfault
(`list(d.keys() - snapshot)` read a list as a set's slot array in `compile_imported_module`) is fixed, and
`module_shared` no longer drops. It still dies at the memory ceiling: footprint grows ~5-8 GB/min and a 90 GB
ceiling is hit at ~11 minutes (60 GB at ~7). Footprint is `phys_footprint` (resident + compressed); RSS
under-reads it by 2-3x once macOS compresses, so every RSS curve earlier in this doc under-states the
growth. Use `footprint <pid>` (tools/memcap.py does).

**Landed this round (each with the rebuild `bootstrap-stage1-transitive` + `bootstrap-stage2-cc` green):**
- rollback maps scanned explicitly, not `d.keys() - snapshot` (2918576e5, was the exit-139 crash)
- `py_tokenize_named` memoized on the source text (c07f17c60): a run made 29,970 tokenize calls over
  312M characters of which only 4,331 sources were distinct (93% repeat); the per-character scan allocates
  and nothing is freed, so the tokenizer was ~26 of 38 GB in the first allocation profile
- `scan_imported_names` (3e594c438): the per-function `re.search(... re.M)` over the whole source in
  `ModuleLoader.load_module_from_path` was ~45 of 57 GB of REQUESTED bytes (transient, freed by the regex
  engine, so not live, but it dominated time)
- compiled `s |= t` on a set is in place (`mojo_set_update`) like `list +=`; the interpreter rebound (an
  alias did not see the update); `sorted({0, 1})` printed `[None, 1]` (63c4d5657, new
  `set_ior_is_in_place` case in test_runtime_diff.py)
- docstring self-import check skipped for an unchanged file it already passed; a module's lines split once
  for `_signature_item_positions` (3d00bba39)

**Measuring method that works (use it, do not re-derive):** a sampling `malloc` interposer that tracks LIVE
sampled pointers (1 in 2048 by count, 8-frame backtrace, `free` removes) and dumps every 20 s; preload it
with a `python3` launcher (`os.execve` with `DYLD_INSERT_LIBRARIES`; `/usr/bin/env` and `/bin/bash` strip
`DYLD_*`); symbolize with `nm -n` plus the load address from `vmmap <pid> | grep __TEXT` (the slide the
dylib reads is wrong). Attribute by OBJECT COUNT, not bytes: the big registry tables are single
allocations and are missed by sampling. A `heap -s` at 31.6 GB footprint: 285M live malloc nodes, avg
102 B, plus 5.2 GB / 2.1 GB registry tables.

**Why it still does not fit.** ~170M live objects at 30 GB footprint; per object the registries (`_PtrReg`
8 B x load 0.5, `_KindRow` 40 B x load 0.5) cost about as much as the payload. The live set is diffuse: no
function holds more than ~15% (`ast_rewriter.candidate_rules` ~23M objects, `Parser.*` ~30M,
`coro._walk` ~7M, ...). Chipping the top five lowers the rate but cannot make a 2900-import closure fit
under 96 GB; completion needs memory REUSE.

**Next steps, in order:**
1. Extend `doc/OWNERSHIP_MODEL.md` Phase 3's automatic frees past functions with `try` / nested defs /
   closures: most of the live objects are per-call temporaries of passes that return (candidate lists,
   discriminator lists, `found = found + child.rules` concatenations, per-visit dicts).
2. `candidate_rules`: avoid the per-node `found = found + x` / `frontier` / `nxt` lists and the per-gpath
   `_term_discriminator` list (return a shared empty list when `child.rules` is empty).
3. Slim the registries: a `_KindRow` only for lists that hold a non-int kind; an int-only list needs none.
4. Only then a mark-sweep arena reset per top-level pass (every container is already in a `_PtrReg`).


## Status 2026-12-08b (footprint rate down ~35%; the wall is now allocation COUNT, not any one allocator)

`--dump-full ../fire.py` footprint at 10 minutes, same binary recipe, ceiling raised each time so the run
is not what ends the comparison: 75 GB (before ClosureLoader/candidate_rules) -> 59 -> 48 -> 50 (after
`mk_round` and the from-imports memo, which did not move it). Still killed at the 80-90 GB ceiling at
12-16 minutes; no run has been seen to finish. `heap -s` at ~30 GB footprint: 253M live malloc nodes
(285M before this round) averaging 83 B, plus ~7 GB of registry tables (`_KindRow`, `_PtrReg`).

Landed on top of the entry above (all with the rebuild `bootstrap-stage1-transitive` +
`bootstrap-stage2-cc` green, `compile_stdlib.py` FAILED 0, `build_stdlib_dylib.py` 0 skips):
`ast_rewriter.candidate_rules` allocation-free in the common case (identical rule lists on 642,840 AST
nodes); `ClosureLoader.resolve` parses a path once (the solver keeps only the first tree per path;
return the cached STATEMENT LIST, not a stored `ModuleFile`: a compiled dict of `object` hands back an
erased word and `res.path` raised `AttributeError: path`); `coro._walk` without per-node child lists
(identical order on 12,852 walks); the `_walk_ast` memo dropped past 6M elements (not while a derived
index is mid-build); `mk_round` builds each `,name,` spelling once per growth of the set;
`_scan_from_imports_flat` memoized per source.

**What the remaining live set is.** ~250M objects, 57% of them 32-63 bytes, spread over every pass (no
function above ~7%): per-call temporaries nothing frees. `ownership_destruct` frees a named local that is
assigned once from a container constructor and does not escape; the garbage is mostly UNNAMED
intermediates (call results, `+` concatenations, slices, f-strings, `str(...)`, comprehension results).
Chipping allocators by profile now buys a few percent per round.

**What it takes (a feature project, not a fix):** automatic reclamation of unnamed temporaries. Two
designs, in order of risk: (1) extend `doc/OWNERSHIP_MODEL.md` Phase 3 from named locals to
expression-statement temporaries and call-result arguments whose callee is known not to retain them (the
`_summarize_params` machinery already computes non-escaping parameters); (2) a conservative mark-sweep over
the runtime's own registries (every list/dict/set/box is already in a `_PtrReg`): roots are the C stack,
registers (`setjmp`) and the data/bss segments, with every allocation routed through a tracked
`mojo_malloc` so the heap can be walked. Neither fits in a round of this size; (1) is the incremental one.


## Status 2026-12-08c (the live set is 85M lists, 7M dicts, 6M sets and 135M small strings; per-site fixes no longer move the curve)

Footprint of `./mojo --dump-full ../fire.py` at 10 minutes, one run per change, same 80 GB ceiling:
75 GB (start of 12-08) -> 59 -> 48 -> 50 -> 54 -> 47 GB. Every run is still killed at the ceiling at 11-12
minutes; none has finished. Four rounds of allocator fixes in a row (listed below) left the curve inside the
run-to-run noise, so more profile-driven chipping is not a route to the end.

**The measurement that replaces the allocator ranking** (`heap -s` at 29.6 GB footprint, 253.5M live malloc
nodes, 28.4 GB). By block size: 64 B x 85.2M = 5.5 GB (a `MojoList` is 56 B: ~85M live lists); 640 B x 7.25M =
4.6 GB (a `MojoDict` with its 8-slot, 72-byte-slot inline table); 320 B x 6.2M = 2.0 GB (`MojoSet`, 8 inline
slots); 32 B x 65M and 16 B x 70M = 3.2 GB (small strings and boxes); 1.25 KB x 0.86M = 1.1 GB; and ~7 GB in
the open-addressing registries (`_reg_list` alone is a 2.1 GB table). The live set is therefore the containers
and strings the passes build and drop, i.e. garbage: the real data (the AST of the 184-module closure, ~5.5M
nodes) is a small fraction. No function accounts for more than ~7% of the live objects (sampling profile on the
same binary), which is why no single fix helps.

Landed this round (each with the stage1/stage2 rebuild green, `compile_stdlib.py` FAILED 0, `build_stdlib_dylib.py`
0 skips): `coro._walk` pushes children without a per-node list; the walk memo is dropped past 6M elements;
`mk_round` builds each callee-kind spelling once; `_scan_from_imports_flat` memoized per source; the
`list(vars(node).items())` loops in `coro.py` iterate `_ast_field_names(node)` (identical key order on 82,681
nodes); Int-keyed SUBSCRIPT reads in `exprtypes._walk_ast_into` use `.get(k, _NO_EDGES)` (compiled, a subscript
read formats the key into a pooled decimal block and never releases it: the slot-read record keeps the text for
a later escape; `.get` releases it; the general fix is in `emit_calls._ls_dict` / `_ls_scalar_word` /
`_mark_unknown_dict_value`, which could record the source WORD instead of the text); `extract_struct_source` keeps
the blocks cut from the last source; `infer_local_var_types_core` no longer copies the struct table into a set
per call; `coro.lower` takes each closure module's coroutine facts once (it walked every earlier module for each
later one: quadratic) and the quadratic gate is the only change of the five that is structurally certain to help
larger closures, though it did not move this curve.

**Open, separate: SIGKILL at ~30 GB.** Two of the last six runs ended `child exit -9` at 29-31 GB with memcap
silent (ceiling 80 GB) and nothing of ours killing; another lane's `suite.py` jobs were running in the main tree.
Not reproduced under a launcher that records the wait status (that run reached the ceiling normally). If it
recurs, capture `log show --predicate 'process == "kernel"'` for the minute of the exit.

**What it takes.** The runtime has to reclaim what the passes drop; three designs, in the order I would try them:
1. *Sound per-site ownership* (`doc/OWNERSHIP_MODEL.md` Phase 3 extended past named locals): free expression
   temporaries (call results consumed once, `+` / slice / f-string intermediates, comprehension results) when the
   consumer is known not to retain them (`ownership_destruct._summarize_params` already computes non-escaping
   parameters). Incremental, each step verifiable with the byte-identical-C check, but each site class buys a
   few percent, so it needs many classes.
2. *Shrink the objects* (a constant factor, no semantics): `_DictSlot` is 9 x 8 = 72 B but `kind`, `keykind` and
   `key_from_str` fit in bytes and `repr`/`keyobj` are rare (move behind one pointer): 72 -> 48 B halves the
   dict-table cost; `_SetSlot` 32 -> 24 B (`val_i`/`val_s` are exclusive by `tag`); `MOJO_LIST_INLINE` 4 -> 2 makes a
   list 40 B (48 B class). Together ~15% of the live bytes. Worth doing for the constant, not an answer.
   LANDED 2026-12-08: `_DictSlot` 72 -> 56 B (the three tag fields are `int8_t`, adjacent), a dict 640 -> 496 B;
   header census, runtimediff, gimple, stdlib compile and dylib green; the 10-minute footprint of the full run is
   unchanged within noise (56 GB; runs vary 47-56), as predicted. `_SetSlot` and the list inline size are not done.
3. *A conservative mark-sweep over a runtime-owned heap* (the general answer): route the runtime's `malloc` /
   `calloc` / `realloc` / `free` (and the header's, so generated `_alloc_X` is covered) to a size-class arena with
   a mark bitmap; roots are the main and coroutine stacks, `setjmp` registers and the image's `__DATA`; mark follows
   every word that points into the arena; sweep frees unmarked blocks and, for a block registered as a
   list/dict/set/box, removes its registry row (`_pr_del`) first; the registries themselves live outside the arena
   so they are not roots. `strdup`/`asprintf` blocks come from libc and stay unmanaged (they are freed by the
   existing explicit `free`, which must tell the two apart by address). Collect when the footprint has doubled
   since the last collection. A multi-day project with real soundness risk (hidden pointers, coroutine stacks,
   registry/address reuse), so its first step is the arena and the `free` dispatch with collection disabled and
   `test_runtime_diff.py` / the bootstrap byte-identity check green, then collection behind an env switch.

## Status 2026-12-10b (the self-hosted compiler runs: 155 of 293 corpus programs byte-identical)

`fire.py build fire.py` now links in link mode (12 min warm, 27 MB `mojoc`) and the binary compiles.
The measurement is `--dump-full` of each program in `tools/pydiff_ok.txt` by the binary against
`python3 fire.py --dump-full`, `cmp` on the `.ci` (run from a directory that does NOT contain the
program: the binary's `_SELFHOST_DIR` is its cwd, so a program beside it is taken for compiler source).
Series: 8 same -> 17 -> **155 same / 110 differ / 28 crash** (293 programs).

Fixed on the way (each found by a 3-line program, not the closure): `-fgimple` externs spelled with the
definer's class in a shared translation unit (`module_gen`, `funcs_shared._upgrade_home_struct_*`);
`--emit`/`--sanitize` erased-None (`fire.py`, `driver.py`); `_generator_api_for_call` result tested
`is not None` (a plain call took the generator path); the constant folder's boxed None became the
literal `NoneLL` (`_const_int_fold_text`); the type solver read `STy` fields through the dynamic
getattr table (typed returns/params in `mojo/tsolve`, `Solution.prog: Program`).

Remaining, measured on the 155/110/28 run: crashes `AttributeError: bit_length` x13, `copy.deepcopy`
not compiled in x4, `tsolve: no fixpoint` x3, `object is not subscriptable` x1. Smallest diffs (2-6
lines) are all the `Type` wall below.

**The `Type` wall, tried again and reverted (commit 4f63488ff, reverted by 3fda802e8).** A NAME import
`from mojo.ir.types import Type as _GirType` in `mojo/middle/types.py` + `emit_infra.py` (so `isinstance`
is true) with typed `_tname/_tptr/_tstar` readers links fine, but EVERY program then segfaults at startup
in `ast_rewriter_build_trie` (`_list_raw_push` on a string pointer) before any `Type` is touched: the new
import changes module initialization order in the linked binary and an `ast_rewriter` global list is not
initialised yet. So the next step is not more typing: either keep the import out of `types.py` (put the
`isinstance` discriminator in a leaf module that nothing in the init chain depends on), or stop storing
`Type` in `_actual_types` / `_elem_types` for the compiled path (they are declared `dict[str, str]`).
Probe: `r.xs = []; r.xs.append(E(..)); print(r.xs[1].amount)` -> `_t.amount` where Python emits `_t->amount`.

## Status 2026-12-10 (the compiler closure compiles module by module: 90 of 90; the second bootstrap is not built yet)

Measured with `fire.py dylib` semantics (`build_stdlib_dylib.build`, CAS-cached, one module per
process, 6 at a time): the 90 modules of the self-host closure each build to an object on their own
in about 4 min warm / 15 min cold (it was 62 of 90 at the start of the day). What landed
(commits 39f1bc3c1..e75722029 on gir-perf2, merged to master):

- Symbols: a module under a package is qualified by its package path (`mojo/middle/types.py` is
  `mojo_middle_types`), so definer, call site and extern stub agree; a function-local
  `from X import f` records the call's C symbol for the end-of-module extern; a project sibling's
  export entry is rebuilt from the definer's parse so unannotated parameters hash the same.
- Imported Python classes: an importer re-parses the home module, so a class whose fields are
  `self.x: T = v` in `__init__` has NO fields there. `py_class_init_fields` derives the layout when
  every stored field is annotated; otherwise the old behaviour. 107 closure classes are NOT
  derivable; annotating them (plus a lint) is the remaining work for typed access across modules.
- Container-kind guesses by field name coerce instead of refusing (`_guessed_container_reads`).
- `build_stdlib_dylib` runs the A3 generator lowering for `.py` modules, so no C++20 coroutine
  definitions are left that this path cannot link (elaborate, myinterpreter were the last two).
  `MOJO_DYLIB_RELAXED=1` (stub unsupported generators instead of refusing) is no longer needed.
- Two whole-program link failures found by `fire.py build fire.py` and fixed: `_gmm_sms_key`
  parameter types, and a generator's bare name shadowing `coro._walk` (master fixed it too).

Not done: (1) the second bootstrap (link the 90 objects into one dylib + a `fire.py` driver, run
tiny programs against CPython); `fire.py dylib <90 files>` is serial and timed out at 40 min, so use
the per-module parallel loop and link the objects. `--link-dylib` is formal-only. (2) the
self-hosted solver `AttributeError: key` has not been re-run since these fixes. (3) a full
`--dump-full` has still not finished.

## Status 2026-12-09 (a conservative GC is always on; the unpack ValueError is fixed; the full dump has not finished yet)

- **Landed (see `doc/GC.md`):** the conservative mark-sweep collector (`runtime/fire_gc.inc`), on by default (`MOJO_GC=0` off).
  Knobs: `MOJO_GC_MB`, `MOJO_GC_FACTOR` (default 2: the next collection waits for max(`MOJO_GC_MB`, 2 x live bytes)),
  `MOJO_GC_STRESS=n`, `MOJO_GC_POISON=1` (swept blocks are filled with 0xDD and kept; a later use aborts with a backtrace and the
  collection number that swept it), `MOJO_GC_ZERO=0`. Crash handler with a frame-pointer backtrace on a 64 KB alternate stack
  (stack overflows used to kill the debugger's command flow). `mojo_coro_outer_sp()` bounds a parked coroutine's stack.
  `fire_compiler._scan_yield_bearing` carries an on-path set so a cyclic walk (it reaches `Type`, where `I64.cls is I64`) ends.
- **Measured:** at factor 1, 72% of the wall clock of `./mojo --dump-full ../fire.py` was collecting; factor 2 brings it to ~44%.
  The 260-minute run g16 (real frees, no crash) reached collection #166 at 12.7 GB live (186M objects), still growing, and was
  killed by its time limit. So the collector is not the wall any more; the live set is.
- **Fixed:** `ValueError: not enough values to unpack (expected 2, got 0)` in `mojo.middle.module_shared` and
  `mojo.backend_gimple.module_gen` (commit `527cb4bef`). `emit_calls._lower_call`/`_lower_named_call` tested tuple-valued arms
  with `is not None`; an untyped None is the erased word 0 in the compiled compiler, so the arm returned 0 and the generated
  wrapper's `a, b = ...` failed (the call was `load_module(...)` at `module_shared.py:760`). 29 sites now test truthiness.
  Method: the unpack site was found in the disassembly (the generated `GimpleGen__lower_call` wrapper unpacks the callee's
  result), a probe wrapper named the call, and the one-minute `./mojo --dump ../mojo/middle/module_shared.py` reproduced it
  after each rebuild. Both modules now dump clean.
- **Still open:** (a) the full `--dump-full ../fire.py` (run g17 is in progress); (b) the live set grows to >12 GB: 85M lists,
  7M dicts and 135M small strings are live that the AST does not need, so something keeps them reachable (the conservative scan
  of stale stack/registers and the `_AST_FIELD_NAMES` cache, 3,588 entries against ~100 AST classes and a `type(node)` key that
  returned a wrong list once, are the first suspects); (c) a premature free seen under `MOJO_GC_POISON=1` in
  `overload_suffix_for` (g8): rerun poisoned to read the sweeping collection from the tombstone; (d) stage 3, `bootstrap-verify`
  and `bootstrap-validate` have not run on the GC build.

## Status 2026-12-09 — design (1) increment: a fresh temp tested only for truthiness is freed

Landed on branch `work/bug-gate-native-dumpfull-2`: one helper,
`emit_infra.free_fresh_truthiness_operand(gen, node, ctype, val)`, called after
`_ensure_bool_cond` has emitted the truthiness read at the six pure-truthiness
sites — the plain `if` condition and each `elif` (`emit_stmts._gen_stmt_IfStmt`),
`while` (`_gen_stmt_WhileStmt`), the `not` operand's delegated branch
(`emit_exprs._lower_UnaryOp`), the ternary condition (`_lower_TernaryExpr`),
the comprehension filter (`emit_resolve._gen_compr_append`) and `bool(x)` when
`_lnc_bool` answered (`emit_calls`, judged on the ORIGINAL argument node so the
`_truthy_operand` `and`/`or` rewrite cannot free a selected operand). The guard
is the standing one (`is_fresh_container_operand` plus still in `_fresh_vals`
after the read): a name, a walrus binding and an `and`/`or` operand selected AS
the result are never freed (the `and`/`or` sites do not call the helper at all;
their merge temp is never credited fresh, verified in the lowering). Loop
conditions emit the free inside the condition block, so each iteration frees
its own temp. The pattern-match arm is deliberately untouched: a binding
pattern re-reads the value into the arm body.

Pin: `test_truthiness_frees_fresh_temp.py` (17 cases: slice/strip/list-display/
fresh-call temps freed once after `mojo_truthy_cstr`/`mojo_list_len`; named,
walrus, plain-name and `and`/`or`-selected operands never freed; `if not <fresh>`
freed exactly once). Red before, green after. Runtime-checked separately:
11 compiled-and-linked snippets (via `test_gimple.program_stdout_linked`)
match CPython, including a `while s[1:2]:` loop (no double free), walrus and
named survival, and `and`/`or` selection. Existing pins still pass
(`test_print_frees_fresh_temp.py`, `test_statement_call_result_free.py`).
`test_gimple.py`: 483 passed, 2 failed — the identical 2 failures on an
unmodified HEAD worktree (482 passed: `test_aliased_and_reexported_imports...`
`_full_param_names` AttributeError, and `func_state_snapshot_covers_reset_func`
for `_cur_bigint_params`, both pre-existing and unrelated).

Not done here, by design: the gate job `native-dumpfull` (and `bootstrap-*`)
still needs the integrator's heavy run (`./mojoc --dump-full fire.py`); this
increment does not claim them. Measured remaining design-(1) consumer classes
(same probe method, `compile_to_gimple` on snippets): `repr(<fresh>)` operand;
`",".join(<fresh list>)`, `sorted(<fresh>)`, `sum`/`min`/`max(<fresh>)` input
lists; `in` operands (`s[1:4] in s`, list membership); the `str_repeat` result
operand (`s[0:1] * 3`); slice-of-call receiver (`s.replace(...)[1:3]`);
subscript-of-slice (`s[1:4][0]` — receiver freeing is UNSAFE in general there:
a list subscript returns a borrowed element); and the general call-argument
class (`take(s[1:4])`), which needs a per-callee non-escaping-parameter summary
at codegen call sites — `ownership_destruct._summarize_params`
(`ownership_destruct.py:398`) already computes exactly that summary and is
imported by `emit_infra`/`infra_infer`, but no call-site lowering consumes it
for argument temps yet. That wiring is the next increment.

## Status 2026-12-09b — design (1) next increment: a fresh argument of a non-escaping parameter is freed after the call

Landed on `work/bug-gate-native-dumpfull`: the wiring the 2026-12-09 entry named as next. A call to THIS
unit's single top-level definition (`_local_def_overloads` with one node, the symbol the call emitted) frees
each fresh container/string argument (`is_fresh_container_operand`: the argument expression produces the value,
and the temp is still in `_fresh_vals`) whose parameter `ownership_destruct._summarize_params` proves does not
escape the callee. Two call sites: `emit_calls._lower_named_call` (value and void returns) and
`emit_stmts._gen_stmt_ExprStmt`'s bare-statement user-call path, both through
`emit_calls._free_fresh_args_of_local_call` -> `emit_infra.free_fresh_nonescaping_call_args`. The summary memo
is `gen._nonescape_summary_memo`, declared in `gimple_codegen.py`'s generator init beside `_fresh_vals`.

Declined, so the owner is kept (no free): keyword arguments; a `*`/`**` spread or any star parameter; keyword-only
or comptime parameters; a call whose argument count differs from the parameter list; a summary with no name in it.
The summary is computed with EMPTY `funcs`/`methods` tables, so a parameter forwarded to another function is
treated as escaping. That is conservative (the owner is kept), and it is also why the forwarding case is NOT
freed yet.

Pin: `test_call_arg_nonescaping_frees.py` (7 cases, red before and green after): a reader callee frees its slice
argument after the call (expression and bare-statement forms); a callee that returns its parameter (directly and
through a local) and one that forwards it keep the argument; a named argument is never freed; a loop frees once
per iteration; and a linked 1000-iteration run prints 3000 (`program_stdout_linked`). Verified: the new file 7/7,
`test_truthiness_frees_fresh_temp.py` + `test_print_frees_fresh_temp.py` + `test_statement_call_result_free.py`
29/29, `test_gimple.py` 483 passed / 2 failed. The 2 failures are the ones the 2026-12-09 entry recorded on an
unmodified HEAD (`_full_param_names`, `func_state_snapshot_covers_reset_func`). Adversarial probes (`global`
append, rebinding a global, return-through-local, return-in-tuple) emit no free.

NOT verified here, and owed to the integrator: the stdlib compile, and the self-host build (`emit_infra.py` and
`emit_calls.py` are themselves compiled by the compiled compiler, so the new helper's `in`-on-list test and
`callee.params[i][0]` reads must be checked there). The byte-identity and the `native-dumpfull` job are not run.

Still open, measured not changed: (a) callees across modules and methods (`obj.m(s[1:4])`), which need the unit's
`funcs`/`methods` tables (`infra_infer._build_analysis_funcs`) passed to the summary, so a forwarded parameter can
be judged; (b) an argument freed only on the normal return path, so a `raise` out of the callee still leaks it
(`claim_fresh_temp` would cover that with a cleanup thunk); (c) the remaining design-(1) classes listed in the
2026-12-09 entry (`repr(<fresh>)`, `join`/`sorted`/`sum` inputs, `in` operands, slice-of-call receivers).

## Status 2026-12-09d — planning guide for design (1) open item (a): METHOD callees (no code landed this round)

Measured, not changed. The next round should land item (a) as code; this is the map so it does not re-derive it.

**What already exists (verified by reading):**
- `infra_infer._build_analysis_structs(stmts)` (mojo/middle/infra_infer.py) returns `{struct: {method: FunctionDef}}`,
  ALREADY per-struct, so it fixes the `methods`-keyed-by-member-name problem noted in 2026-12-09c. It excludes
  structs with bases, structs defining `__new__`, and any method name defined twice, decorated, async or a generator.
  Stored as `gen._analysis_structs` (gimple_codegen.py `_prepare_analysis_funcs`).
- `ownership_destruct._summarize_params(callee, funcs, methods, memo, visiting, structs)` (ownership_destruct.py:398)
  takes a `methods` table. Currently `free_fresh_nonescaping_call_args` passes `{}` for it
  (mojo/backend_gimple/emit_infra.py ~2758). The `self` parameter is `callee.params[0]`; the argument list maps to
  `callee.params[1:]`, so the offset is one, not zero.
- The method-call lowering is `emit_methods._lower_struct_method_call(gen, ov, ot, method, node, virtual=True)`
  (emit_methods.py:10734). The receiver's C type is `ot`; `gimple_exprtypes._struct_name_of(ot)` gives the struct name
  (the same test the `_lower_struct_method_call` `get_ref_with_*` arm uses). Its `virtual=True` path dispatches
  through a helper, so the call may reach an OVERRIDE.
- Base-class info: `gen._struct_bases` (gimple_codegen.py ~2374) maps struct -> base list.

**Design of the increment:**
1. In `_lower_struct_method_call`, after the call is emitted on EVERY path that emits a direct call to the method's
   symbol (not the early pass-through arms), compute `sn = _struct_name_of(ot)` and
   `callee = gen._analysis_structs.get(sn, {}).get(method)`.
2. Free only when the dispatch is provably the static one: `virtual=False`, OR no struct in `gen._struct_bases`
   names `sn` as a base (directly or transitively), so no override can run. Without this check a subclass override
   that stores its argument would be freed under it. This is the subtle part; a test for it is mandatory.
3. Reuse `ginf.free_fresh_nonescaping_call_args`'s checks, generalised to take an offset of 1 and the per-struct table:
   pass `gen._analysis_funcs` as `funcs` and `_analysis_structs[sn]` as `methods`, with `structs=gen._analysis_structs`.
   Keep the same declines (kwargs, `*` params, kwonly, comptime, arity).
4. The method's own arguments are the `arg_pairs` the caller already built; find where `_lower_struct_method_call`
   builds them (it does not take `arg_pairs` today, so the implementer must thread them or re-lower nothing and read
   the args from `node.args` with their emitted values).

**Tests that prove it (add to test_call_arg_nonescaping_frees.py, same style):**
- `c.method(s[1:4])` where `method` only reads its parameter: the slice temp is freed once, after the call. RED before.
- `method` that returns or stores its parameter: NOT freed.
- Override case: `class A` with `m` that only reads, `class B(A)` overriding `m` to store the argument, and a call
  `a.m(s[1:4])` where `a` is typed `A` and bound to a `B`. Must NOT free (the summary of `A.m` is not the dispatched
  behaviour). Use `virtual` dispatch and assert no free.
- A linked run (`test_gimple.program_stdout_linked`) of a 1000-iteration method call printing a value derived from its argument.

**Unverified; the first step of the next round:** (i) which branches of `_lower_struct_method_call` emit a direct call to
the method symbol (a grep for `_call_expr` / `_void_call` in that function, and the `virtual` helper's shape); (ii)
whether `ot` is `Struct *` at every call site, or only in the `self.m()` form. Measure both with `compile_to_gimple`
on the three test shapes before writing the free. Byte-identity and `native-dumpfull` stay the integrator's.

**Still open, unchanged:** (b) the raise path (a `raise` out of the callee leaks the argument; `claim_fresh_temp` would
cover it with a cleanup thunk, but it frees at statement end, not after the call, so it needs the loop-scope analysis
first); (c) the remaining consumer classes from the 2026-12-09 entry.

## Status 2026-12-09f — design (1) consumer class: `in` / `not in` operands (code landed, not measured)

The 2026-12-09 list's `in` operands are freed now: `emit_exprs._lower_in_impl_values` frees a fresh left or right
operand after the membership test reads it (`emit_infra.free_fresh_read_operand`, renamed from
`free_fresh_truthiness_operand`). Compare chains are excluded (the middle operand is the next link's left operand).
Pin: `test_in_frees_fresh_operand.py` (5 red before, 9 green after; sibling free pins 51 passed). Still open from
the list: `repr(<fresh>)`, `join`/`sorted`/`sum`/`min`/`max` inputs, slice-of-call receivers, subscript-of-slice,
the raise path (b), and cross-module methods (a). The self-host measurement is the integrator's.

## Status 2026-12-09g — design (1) consumer class: `repr(<fresh>)` (code landed, not measured)

`emit_calls._lc_repr_arm` frees a fresh operand behind the `_repr_value` read (`free_fresh_read_operand`). The repr
result is a new string, so the operand is released after it. Pin: `test_repr_frees_fresh_operand.py` (3 red before,
6 green after). Still open from the 2026-12-09 list: `join`/`sorted`/`sum`/`min`/`max` inputs, `%r`/`!r` operands,
slice-of-call receivers, subscript-of-slice, the raise path (b), and cross-module methods (a).

## Method (so the next round does not rediscover it)

    python3 tools/memcap.py --limit-gb 24 -- python3 tools/selfhost_probe.py build shb   # 15 min
    python3 tools/selfhost_probe.py probe shb p1.mojo p2.mojo -v                         # seconds
    # a crash needs ASLR ON (lldb defaults it off and hides ASLR-only crashes):
    lldb -b -o 'settings set target.disable-aslr false' -o 'run --dump-full p.mojo' -o 'bt 12' mojo_selfhost
    # an AttributeError: -o 'breakpoint set -n mojo_raise_attribute_error'
    # a wrong string: break on the producer, `finish`, then `memory read -s1 -c40 -fc $x0`

Classes of defect found this way, in the order they were peeled (each is a landed fix with a pin test;
the pattern is what to look for in the next one):
- an unannotated parameter/field read as `.field` is a dynamic getattr on a boxed word
  (`sdef.presence_fields`, `ctx.var_types`, `getattr(gen, name, '')`);
- field-usage struct inference picks the only struct with that field (`node.args` -> `Ex`);
- a call path that skips the tagged-parameter convention (`= None` parameters, forwarding wrappers);
- `dict.get(k)` with no default on an untyped value domain is the BOXED read;
- an annotated `self.f: T = call()` field typed from the value (erased) instead of the annotation;
- order dependence inside the import cycle (presence bits, parameter hashes).

## Next step (updated 2026-11-28c)

**The whole-closure C COMPILES: 0 gcc errors.** `python3 fire.py --dump-full fire.py` prints no
`# ERROR: compiling imported module` line, and `gcc-mp-15 -x c -fgimple -fsyntax-only -Iruntime -I. fire.ci`
exits 0 (91 errors at the start of the session, 7 at `f81472674`, 0 now). Measured with it: dump peak
19.6 GB -> 8.3 GB, corpus 288 unchanged (OK 186 / WRONG 85 / CRASH 13 / ERROR 2 / GCC 2),
`compile_stdlib` 610 passed / 0 failed, runner 688 passed / 0 failed.

The last errors were not inference at all, they were DECLARATION ORDER — a cross-module symbol used before
anything declared it. What closed them (each a landed fix with its own pin):
- `emit_funcs._gen_struct_method`'s frozen-`GimpleGen` row read `_as_list`, which reached the module only
  through a `from mojo.middle.funcs_shared import *` and a star import does not bind underscore names. The
  `NameError` failed the whole `gimple_codegen` module compile, which was then rolled back and re-included
  inline; THAT was the reason the closure had 7 "unrelated" errors (three bare-name module-alias calls and
  three parameter-hash mismatches) and two of the same module compiled: a fatal error was being masked by
  a fallback. The same audit found and fixed six more instances of that class (the `emit_calls` padding
  path's `kwarg_exprs`, `driver._compile_optional_unit`'s two `optional_unit_cc*`, `myinterpreter`'s
  `Variant.__repr__` and eleven `execute_MatchStmt` reads, `emit_methods`' five unimported
  `funcs_shared` registrars, and `cpp_core._MISSING`'s non-identical sentinel), pinned by the new
  `compiler-source-names-bound` job (`symtable` over every compiler source, star imports resolved to their
  exact export set, 0.1 GB / ~3 s).
- Module-alias class construction (`elaborate.Elaborator()`, `comptime_eval.ConformancePredicate(...)`):
  `_note_module_alias_struct_home` pins the class's home from the alias at the call site and
  `_ensure_struct_typedef_for_home` queues its StructDef, so the qualified call gets the qualified
  prototype ahead of it.
- A `-> None` sibling helper called before its definition (`emit_infra.push_emit_frame` /
  `restore_func_state`): `_sibling_member_decl` emits the `extern` into `_elaborated_externs`, which is
  spliced in before the bodies. Deliberately narrow — only an explicit `-> None` return needs no body
  inference.
- `_local_def_pts` is now tier 0 for a local name, so a call site after the definition hashes and coerces
  against the committed signature (`_seed_out_res_factory`'s seven bare words against `_Work *`/
  `MojoDict *`/`char *`/`ModuleEntry *`).
- `_offload_module_inner`'s two sinks are annotated `dict` (they are dicts; the callers say `dict | None`).
- `_RuntimeKinded` (a `list` subclass marker) has no C representation of its own: it lowers to the falsy
  sentinel the previous weak stub returned, after evaluating its argument.
- `_list_store_suffix` takes the value's lowered type AND its temp's declared type, and every list-store
  site in `emit_stmts`/`emit_exprs` uses it (the `mojo_list_set_str` argument error is gone).

Next, in order:
1. `tools/c_oracle.py check --closure` against `ba5afb8d4`: the artifact still carried 24 weak
   "unavailable in compiled mode" stub DEFINITIONS, four of them the module GLOBALS
   `PRESENCE_WORD`, `_IDENT_CHARS`, `_NONE_TYPE_MARKER`, `_WALK_AST_MAX_DEPTH` (a global-shaped
   entry was stubbed as a function in every section that inherited the root's `imported_symbols`;
   it is now skipped, so a read in a gen that could not register one is a hard undeclared-symbol
   error). That class is fixed: the 2026-11-28 census over the whole closure is **0** stubs.
2. Then re-probe this doc's items 1-5 (the runtime divergences) with `tools/selfhost_probe.py`; a binary
   can now be built again, which is what items 1-5 were waiting for.
3. `make bootstrap` remains the owner's acceptance (`bootstrap-verify` is the byte-for-byte stage1 ==
   stage2 == stage3 check; nothing else can see a compiled-codegen divergence).

History (2026-11-28b, kept as the reason the earlier "7 errors" list misled: every entry in that list was a
consequence of the re-include, not an independent bug). With `_as_list` bound, gcc first reported 13
errors: eight `expected expression before '_RuntimeKinded'` sites — a module-alias class constructed
before its definer has no layout yet — plus the plain list store. Those cleared with
`_note_module_alias_struct_home`'s typedef queueing and `_list_store_suffix`; the residual 7 were the
declaration-order class above, closed by `_sibling_member_decl` and the committed-signature tier. The
three parameter-hash mismatches this doc listed (`_seed_out_res_factory`, `_offload_module_inner`) were
artifacts of the inline re-include sharing its caller's inferred types.
(Old text:) Reduce item 3 first (it makes every function body empty): probe `def g(a): return a` /
`def g(a): return 1`, find which return expression kinds are lost, then break in `gen_func` (lldb on
`mojo_backend_gimple_emit_funcs_gen_func_*`) and read the `ret_type` and the lowered return value.
Then item 1. `make bootstrap`'s `bootstrap-verify` is the acceptance (stage1 == stage2 == stage3 byte for
byte); `test_selfhost.py` only requires exit 0, valid text and no `unavailable in compiled mode`.

## Next step (updated 2026-12-01c)

The small-probe corpus is closed (18/18 identical) and the class-instance stack allocation is fixed
for `classes_01/05/06/08` (all four now byte-identical). What is left in `pydiff:8` is ONE class:
`None` as a CALL ARGUMENT (the reference boxes it; the self passes `(int64_t)0`, so the callee's
`x is None` is false), and the four remaining class programs still SIGSEGV the compiler with a `None`
argument in the body. Fix that binding (the box-holding-parameter decision) next, then take
`pydiff:40` as the corpus. `make bootstrap`'s `bootstrap-verify` remains the owner's acceptance.

## Status 2026-12-09c — design (1): a forwarded argument is judged through the module's function table

Landed on `work/bug-gate-native-dumpfull-2`, closing the first of the 2026-12-09b open items that is
self-contained: `emit_infra.free_fresh_nonescaping_call_args` passes `gen._analysis_funcs` (the module's
defined-once, undecorated function table the ownership analysis already resolves calls against) to
`_summarize_params`, not `{}`. A parameter forwarded to another such function now takes that function's
escape summary, so `fwd(s[1:4])` with `def fwd(s): return count(s)` frees the slice after the call; a forward
into a keeper still keeps it. Pins: `test_call_arg_nonescaping_frees.py` (the old "forwarding keeps the
argument" pin is replaced by the reader case and a keeper case, plus a linked forwarded run). 38 passed with
the other three free pins. Still open from 2026-12-09b: (a) METHOD callees (`obj.m(s[1:4])`, `self.m(...)`)
and the cross-module case, which need a struct-method table passed the same way (`_analysis_structs`), with the
caveat that `methods` is keyed by member name only, so it must be per-struct; (b) the raise path; (c) the
remaining consumer classes. The self-host build and `native-dumpfull` are the integrator's to run:
`emit_infra.py` is itself compiled by the compiled compiler, so the new `gen._analysis_funcs` read must be checked
there.

## Status 2026-12-10c — design (1) consumer class: a fresh string receiver of a slice is freed

`emit_calls._lower_slice` frees a fresh `char *` receiver after `mojo_cstr_slice_cp` / `mojo_cstr_slice_step` has
read it (`ginf.free_fresh_read_operand`). Both helpers return a new malloc on every path, never the receiver, so
`s.upper()[1:3]`, `s.replace(...)[::2]` and the inner slice of `s[1:4][1:2]` are released behind the copy. Named
receivers are untouched. Pin: `test_slice_frees_fresh_receiver.py` (RED 3/5 before, GREEN 5/5 after; a linked
1000-iteration loop matches CPython). Still open from design (1): `sorted`/`min`/`max` inputs (their elements
can be owned by the list, so a plain list free is unsafe there), `%`-format operands, subscript-of-slice (a list
subscript yields a borrowed element), the raise path (b), and cross-module methods (a). The job is not measured
green; the integrator's `native-dumpfull` run is the measurement.

## Status 2026-12-10e — design (1) consumer class: a `%d`-family piece's sprintf buffer is freed

`_lower_percent_format` marks a piece fresh when its conversion is one of `d i o u x X f F e E g G`
(`_PERCENT_SPRINTF_CONVS`): `_format_percent_spec` renders those through `_sprintf_n`, a fresh `malloc`, so the cat that copies
it releases it (`"%d!" % n` leaked a 256-byte block per evaluation). Pinned by `test_percent_format_frees_fresh_operand.py`
(RED 2 failed before, GREEN 9 passed after; `test_gimple.py` 483 passed, 2 failed as before). Not measured by the job. Still open:
`%r`/`%5s` inner results, `%c`, a lone `%d` piece returned unfreed, `sorted`/`min`/`max`, subscript-of-slice, the raise path (b),
cross-module methods (a). Detail in `bugs/hard/gate-native-dumpfull.md` Status 2026-12-10e.

## Status 2026-12-10f — design (1) consumer class: the `%`-format width forms (code landed, not measured)

`_format_percent_spec`'s `%s`/`%r`/`%c` width arms free their `_sprintf_n` buffer (registered via
`note_fresh_result`, released by the cat's new `part_val in gen._fresh_vals` membership term) and the
operand/render the spec consumed (via `free_fresh_read_operand` / the new `free_fresh_render_temp`); a
bare `%r` frees the operand the repr read, and a bare `%s` of a fresh container frees the list. Pin:
`test_percent_format_frees_fresh_operand.py` (RED 8 failed / GREEN 18 passed); sibling free pins 76
passed; `test_gimple.py` 483 passed, 2 failed (the pre-existing two). Not measured by the job. Also
found while measuring: a `%c` static-width correctness gap (`"%5c" % 72` printed `H`, not `    H`) —
not a leak, not fixed this round; since fixed (`test_percent_c_static_width.py`). Detail in `bugs/hard/gate-native-dumpfull.md` Status
2026-12-10f.

## Status 2026-12-13 — design (1) consumer classes: read-once scalar conversions (`hash`/`int`/`float` of a fresh string) and `len(<fresh bytes>)`

Measured first with `compile_to_gimple` on snippets: `hash(s[1:4])` lowered to `mojo_cstr_slice_cp` ->
`mojo_hash_str` with no free of the slice temp; `int(s[1:4])` / `float(s[1:4])` likewise leaked the slice
(`mojo_make_int` / `mojo_make_float` read the characters and answer a scalar that copies nothing out), and
`len(s.encode())` / `len(bytes(s, "utf-8"))` leaked the MojoBytes temp (the bytes intermediate of the
2026-12-10f still-open list: neither producer credited its result fresh, and the `len` arm's fresh-operand
release covered only set/dict/list). Landed, all in `mojo/backend_gimple/emit_calls.py` unless named:

- `_lc_hash`'s `char *` arm frees the operand behind `mojo_hash_str` (`free_fresh_read_operand`). The
  `MojoStr *` arm is untouched: there the hashed value is `_stringify_value`'s render temp, a different temp.
- The generic named-call tail frees a fresh `char *` operand behind `mojo_make_int` / `mojo_make_float`
  (`int(...)` one-arg, whose cstr case `_lnc_int` declines, and `float(...)`), guarded on the emitted
  symbol being the runtime helper, so a user function shadowing `int`/`float` keeps its argument.
- `int(x, base)` frees a fresh `char *` operand behind `mojo_make_int_base`.
- `len`'s `_LEN_FNS` arm now releases a fresh `MojoBytes *` operand (`mojo_bytes_free` via
  `owned_free_fn_for`), and the two producers credit their results fresh: `str.encode` in `emit_methods.py`
  and every `_lc_bytes_ctor` arm in `emit_calls.py` (each allocates a new MojoBytes in the runtime:
  `mojo_bytes_alloc`-backed empty/zeros, copy, from_str, from_list, memoryview_tobytes). A name or a return
  claims the temp through the usual bind path; probed shapes (`print(s.encode())`, `if s.encode():`,
  `97 in s.encode()`, named `b = s.encode()` then len/print/subscript, `return s.encode()`) show each temp
  freed at most once, and 1000-iteration linked runs of the print/truthiness/in/named shapes match CPython.

Pin: `test_scalar_conv_frees_fresh_operand.py` (14 cases: slice/concat/fresh-call operands of each
conversion freed once after the read; named, pooled-literal operands never freed; `int(x, base)`; bytearray
not credited; a linked 1000-iteration loop). RED before (no frees), GREEN after.

Verification (this tree vs a clean `b02161c90` baseline worktree): sibling free pins pass (58 under pytest
for the data-driven files, plus the script-runner set); `test_gimple.py` 486 passed / 10 failed on BOTH
trees, the identical 10 names (generator cpp-path x2, `user_defined_dunder_repr_is_called`,
`gen_taking_middle_helper_is_never_reached_by_a_local_import`, `func_state_snapshot_covers_reset_func`,
`callable_return_type_survives_its_carrier`, `len_of_a_local_declared_from_None_is_cast_into_its_int64_t_copy`,
`prelude_sort*_runs_the_real_sort` x2, `preseeded_ast_struct_tables_match_the_dataclasses`), so this change
adds none; `python3 tools/suite.py stdlib` exit 0 (`stdlib-syntax` passed; `stdlib-dylib` is DISABLED
upstream behind `bugs/gate-stdlib-dylib.md`, so its skip count was not measured here); `compile_stdlib.py`
directly: `FAILED: 0 (0 expected, 0 unexpected)`, 610 passed, on both trees (U unchanged). Still NOT
verified here, owed to the integrator: the self-host build (`emit_calls.py`/`emit_methods.py` are compiled
by the compiled compiler: the new `fname` guard, the indexed pair read and the two `note_fresh_result`
calls must be checked there), the `stdlib-dylib` skip count, and `native-dumpfull` itself. Detail in
`bugs/hard/gate-native-dumpfull.md` Status 2026-12-13.

Still open from the design-(1) list: the general bytes subscript arm (`s.encode()[0]` still leaks its
receiver; only the `as_bytes()` shape frees), bytes concat operands (the `_as_bytes` `mojo_bytes_from_cstr`
intermediate in `emit_exprs.py`, and fresh operands of `mojo_bytes_concat`/`mojo_bytes_repeat`), the
`bytearray()` ctor's fresh credit, a callee returning `s.encode()`/`bytes(...)` not being credited
fresh-returning by the call-site analysis (so `len(mk())` there still leaks), subscript-of-slice for the
remaining receiver shapes, the raise path (b), and cross-module methods beyond what has landed.

## PARKED 2026-12-13 (owner directive) — cold-resume state

This doc was moved `bugs/hard/` → `bugs/xhard/` by the park commit carrying this section; all content
above is intact through the 2026-12-13 round-1 entry (whose still-open list is superseded by round 2
below where noted). Landing stack regenerates indexes/citations; do not hand-fix citations from here.

**Where:** branch `work/a20by-gir-selfhost-compiled-` for claim
`a20by-gir-selfhost-compiled-` (parent-registered; do not release/renew from the worker).
Base `b02161c90`. Commits: `daf668522` (round 1: hash/int/float/len
fresh-operand frees + pin + the Status entry above) and `36610b9c4` (round-2 PARK checkpoint, below);
this section's move/amend is the following commit on the same branch.

**Round 2 landed (reference-path verified only; self-host UNVERIFIED — see Remaining):**
- `ownership_destruct.analyze_returns_fresh` now credits fresh-bytes returns via new
  `_is_fresh_bytes_expr` (used at the direct-return site and the `all_display` fact): `bytes()`/
  `bytearray()` (declined when the module defines that name), `<provably-str>.encode()` (str/`char *`
  param, string literal, slice/`+` of those — bytes/struct/member/local-alias receivers measured to
  alias and correctly decline), and `b"..."` literals (`mojo_bytes_new_lit` per evaluation). Pin
  `test_returns_fresh_bytes_credit.py` (17 cases, GREEN reference path; all 8 credited shapes measured
  leaking before: zero frees).
- Bytes consumers freed (superseding the round-1 still-open list): general subscript receiver
  (`s.encode()[0]`, `b[1:3][0]`), bytes slice result credit + receiver free, `mojo_bytes_concat`/
  `mojo_bytes_repeat` fresh operands + result credit, mixed-arm `_as_bytes` intermediates by
  membership, and `bytearray()` producer credit. Pin `test_bytes_subscript_concat_frees.py` (13 cases,
  GREEN reference path; named/literal operands pinned unfreed; linked 1000-iteration loop matches
  CPython). Adjacent pins re-run green under this round: 95 passed (pytest set incl. round-1 scalar pin,
  sum/sorted/minmax/slice/repeat pins).
- `_SELFHOST_SIGS['jit_compile_and_execute']` row 6 → 7 slots (`gimple_codegen.py`), matching
  `fire.py:1283`'s seven parameters (the drift the parent note flagged).
- `module_gen` agen prelude: `_supported_async_gen` added to `_gmp_emit_agen_word_prelude`'s condition
  and to the narrow-block exclusion at ~29036. Measured repro: struct-yielding (non-`agen_word`) async
  generator — companion .cpp references dyn-async runtime, main C lacked `<fire_async_runtime.h>`.
  Pin `test_async_gen_runtime_include.py` (GREEN).
- Link fixes (pre-existing at base `b02161c90`, in files round 1 did not touch): `fire.py` Step-B
  async-runtime link block dedented out of `if cpp_code:` and widened to
  `c_code or cpp_code or sibling_cpp_objs`; `driver.py` condition widened to
  `c_code or cpp_code or needs_cxx`. Measured root cause on the closure: root `cpp_code == ''` and
  root C (267 MB generated) contains the include, while the single sibling CAS companion
  (the contextlib AsyncExitStack sibling CAS companion, content-hash `29afc895…`)
  references `mojo_dyn_async_*`; the block was nested under `if cpp_code:`, so the runtime object was
  never linked.

**Build states (self-host):** build #1 (round-2 code minus link fixes): FAIL at link, undefined
`_mojo_dyn_async_lookup/register/unregister`, `_mojo_async_schedule_ready`. Build #2 (agen prelude fix
only): same link fail. Build #3 (all fixes): **PENDING/UNVERIFIED at park** — first launch killed by
the harness daemon while queued for the memslot; restarted identically (shell `sh_270d22e95001pREYPFMwkNS7Gu`,
wrapper PID 2287 at park time) and still running/queued when parked per owner directive (do not wait was
instructed; cold resume must check the build #3 log and the `mojo_selfhost` binary in that build's
output directory, and rerun if the daemon killed it again). Small-program builds on
the fixed tree (dyntest2/dyntest3 shapes via `fire.build_executable`, in temp dirs): build_ok + run
rc=0 (dyntest3 prints `3`; dyntest2 prints the
pre-existing A3 `__mgco_agen_start: unavailable` stub text, unchanged from baseline behaviour class).

**Exact remaining (in order):**
1. Self-host build #3 verdict: `python3 tools/memslot.py --gb 30 --minutes 240 --label
   a20by-gir-selfhost-compiled- -- python3 tools/selfhost_probe.py build <build_dir>`
   (binary lands at `<build_dir>/mojo_selfhost`). If link still fails on dyn symbols, next
   suspects: CAS-stale sibling/root objects (root via `compile_to_gimple_with_cpp` is uncached, but
   sibling companions are CAS-keyed by module source — a stale companion can outlive generator fixes),
   then the driver-route equivalent for link-mode programs.
2. Reference-vs-self-hosted probes on the round-1/2 pin shapes: five probe programs were prepared at
   park time in the temp probe dir (`p_hash_int_slice`, `p_len_encode`, `p_mk_encode_len`, `p_bytes_ops`,
   `p_float_base` `.mojo`; recreate them from the pin-test sources if the temp dir is gone):
   `python3 tools/selfhost_probe.py probe <build_dir> <those files>` expecting `identical`. Any
   DIFFERENT localizes a compiled-compiler divergence in the touched files — prime suspects are the
   self-host traps documented in those files (indexed pair reads in emit_calls' generic tail,
   `_as_str` wraps in ownership_destruct's new predicate, `gen._fresh_vals` membership reads in
   emit_exprs, the `fname` guard). This build is also the owed check from round 1's entry.
3. `test_gimple.py` failure-set vs clean baseline (baseline = detached worktree at `b02161c90`, removed
   at park — recreate it; round-1 baseline was 486 passed / 10 failed, identical names; note
   `handwritten_selfhost_signature_tables_match_the_source` inside it should now pass the jit arity).
4. `python3 tools/suite.py stdlib` (round 1: exit 0; `compile_stdlib` FAILED 0 both trees;
   `stdlib-dylib` DISABLED upstream — skip count still owed).
5. Then commit the build/probe/verification evidence as a dated Status entry HERE (file now lives in
   `bugs/xhard/`), and only delete the doc when scope is empty or honestly refused-by-design.

**Still open beyond round 2 (unchanged):** subscript-of-slice remaining receiver shapes, the raise
path (b), cross-module methods beyond what has landed, `analyze_returns_fresh` transitivity
(a callee returning another fresh-returning callee's result is still declined), member/local-derived
`encode()` receivers (declined by design above; leak only), and the whole-document scope
(`native-dumpfull`/bootstrap byte-identity remains the owner's gate).

**Caveats:** every round-2 pin above is reference-path (CPython-driven `compile_to_gimple`); nothing
round-2 has been compiled BY the compiled compiler yet — `ownership_destruct.py`, `emit_calls.py`,
`emit_exprs.py`, `emit_methods.py`, `module_gen.py`, `fire.py`, `driver.py`, `gimple_codegen.py` are
all in the self-host closure, so build #3 + probes (items 1–2) are load-bearing, not ceremony.
Build artifacts in-tree (`build/suite.log` etc.) are gitignored; the shared CAS store is left alone.

## ADDENDUM 2026-12-13 (post-park, parent-recorded from branch commit 4c2fc656c)

Self-host build #3 completed after parking: probe child exited 0 and produced
`mojo_selfhost` (18.6 MB) on checkpoint `36610b9c4`; the SIGTERM in the
notification hit the memslot wrapper after the child finished. So all touched
files compile self-hosted and link (the `fire.py`/`driver.py` link fixes and
sig row are confirmed at link level). Reference-vs-self-hosted probes on the
pin shapes, `test_gimple` vs `b02161c90` baseline, and `suite.py stdlib`
remain owed on resume — see the PARKED section's exact remaining list.

## Status 2026-12-13 (gir-reg: regression round, mojoc113 -> mojoc122)

Upstream None-box churn (not the in-flight agent edits) regressed 13 corpus programs between mojoc104 and mojoc113 (266 vs 276 SAME).
Root causes, all compiled-binary quirks of the known class (None is word 0, untyped reads unwrap/misread boxes, caches sized once):
`ownership_destruct._exc_candidate_name` (boxed `exc_type` through `isinstance(str)`), `emit_infra._list_repr_fn` (untyped
`_nested_elem_types`), and the runtime per-slot box cache read past its end after `append` (a layout-dependent flake that flipped
funcs/39 between runs; fixed in `_slot_box_cached`, pinned in `test_ptr_registry.py` boxkinds).
Counts: mojoc113 266, mojoc120 268, mojoc121 278 (funcs/39 flaky), mojoc122 279 SAME (superset of mojoc104's 276; 13 DIFF, params/41 refused by both engines).
Evidence: gir-artifacts/prog/res113/120/121/122.txt, patches/reg.md, reg/fix.diff, reg/fix_runtime.diff.
Next step: whole-fire `--dump-full` by the compiled compiler remains blocked (memory/time and three open module errors; see
bugs/focus/GIR_selfhost_worklist.md Status 2026-12-13); master's own self-host build is broken at fire_compiler.py:11169.

## Status 2026-12-13 (a20n93 resume slice: round-1/2 verification on current master; no code change)

Resume of the PARKED section + ADDENDUM above, on branch `work/a20n93-gir-selfhost-compiled-output-d`
(move commit `ed2df77e5`, xhard -> hard; base master `a6a0b8395`). Ancestry first: `daf668522`
(round 1), `36610b9c4` (round-2 checkpoint) and `4c2fc656c` (park record) are all ancestors of
current master HEAD (landed via merge `d5242cf75`), so the round-1/2 code is already on master and
this slice is the owed verification: PARKED items 3-4 discharged at reference level, items 1-2
(build + probes on current master) still owed. No code changed.

Pins re-run on current master (which includes the cmp-result `_Bool` era, `9690b16bf`): the four
round-1/2 pins 44 passed under pytest (`test_scalar_conv_frees_fresh_operand` 14,
`test_returns_fresh_bytes_credit` 17, `test_bytes_subscript_concat_frees` 13;
`test_async_gen_runtime_include` is script-style and also passes as a script: 3 PASS / ALL PASSED),
plus 76 adjacent free-pin pytest cases (sum/sorted/minmax/slice/repeat-string/repeat-list/in/join/
repr/subscript-of-slice/subscript-fresh-receiver/bytes-cstr-intermediate), all green.

`test_gimple.py` via its own runner (`python3 test_gimple.py`, the suite `gimple` driver; plain
pytest on the file collects only 50 with 9 fixture errors and is not the driver):
- baseline `b02161c90` (detached temp worktree): 486 passed / 10 failed, identical names to the
  round-1 record.
- round-2 checkpoint `36610b9c4` (detached temp worktree): 486/10, same 10 names;
  `handwritten_selfhost_signature_tables_match_the_source` PASS -- the jit 7-slot sig row PARKED
  item 3 waited on is confirmed.
- current master `a6a0b8395`: 498 passed / 1 failed. Sole failure
  `flagged_re_compile_is_not_lowered_as_the_bare_pattern` (built binary prints nothing, want
  `a\na\n`): PASS at both `b02161c90` and `36610b9c4`, so it was introduced by post-`36610b9c4`
  master commits (438 commits separate the checkpoint from base `a6a0b8395`; the cmp-result `_Bool`
  fix `9690b16bf` is in that window but is a candidate only, not proven cause), NOT by round 1/2.
  The other 9 baseline failures are gone on current master. This one needs an owner/bisect; it is
  not this doc's round-1/2 scope.

Stdlib: `compile_stdlib.py` direct on current master: exit 0, PASSED 610, `FAILED: 0 (0 expected,
0 unexpected)` -- U unchanged vs round 1. `MEMLIMIT_GB=8 python3 tools/suite.py stdlib`: exit 0
(1 passed stdlib-syntax, 1 disabled stdlib-dylib behind `bugs/gate-stdlib-dylib.md`; suite wall
1.8 s on CAS warmed by the direct run just before -- the direct run is the cold evidence).
`stdlib-dylib` skip count still owed when its doc closes.

Build/probes (PARKED items 1-2) NOT re-run this slice: the memslot ledger at slice time showed
12 queued tickets / 270 GB ahead (tickets 2506-3002, including four other gb30 self-host builds);
a gb30 build would not admit within the slice, so no ticket was taken and NO probe verdict is
claimed. Build #3 LINKED on `36610b9c4` (ADDENDUM) stands. Integrator steps, in order: (1) when
the queue admits gb30, build with an absolute out_dir (`tools/memslot.py --gb 30 --minutes 240
--label a20n93-gir-selfhost -- python3 tools/selfhost_probe.py build <build_dir>`; fresh tree =
cold CAS, sibling binaries are not proof) and probe the five pin-shape programs
(`p_hash_int_slice`, `p_len_encode`, `p_mk_encode_len`, `p_bytes_ops`, `p_float_base`, recreated
from the pin-test sources) expecting `identical` -- any DIFFERENT localizes a compiled-compiler
divergence in `emit_calls.py`/`emit_exprs.py`/`ownership_destruct.py`; (2) bisect/own the
`flagged_re_compile` failure above; (3) `stdlib-dylib` skip count when `bugs/gate-stdlib-dylib.md`
closes.

Doc disposition: stays in `bugs/hard/`. Whole-document scope (`native-dumpfull`/bootstrap
byte-identity) remains the owner's gate; what this slice discharges is reference-level verification
of round 1/2 on current master plus the item-3/4 failure-set and stdlib verdicts. Still open beyond
round 2 unchanged (see PARKED): subscript-of-slice remaining receivers, raise path (b),
cross-module methods, `analyze_returns_fresh` transitivity, member/local-derived `encode()`
receivers.

### Status 2026-12-14 (lane gir-hr): self-host corpus 271/293 (mojoc167); self-host build restored and fast again

`fire.py build fire.py` builds (~25 min, 15 GB) and `mojoc167` matches **271 of 293** corpus programs
(21 DIFF, 1 CRASH = params/41; the last good binary `mojoc122` matched 279). Landed this round:
- `emit_resolve._compile_imported_module` never compiles a dylib member's HOST Lib source (17f7dd49e made
  it readable for home resolution; the build then inlined the whole CPython Lib graph, 90+ min, with a
  cascade of `# ERROR: compiling imported module`);
- `funcs_shared._upgrade_home_struct_params` also upgrades a `void *` importer spelling
  (`push_emit_frame`/`restore_func_state` `conflicting types`);
- `module_gen`: `elab_intu.run` annotated `-> list` and read through a typed list (`list(stmts) + <erased>`
  left `stmts` garbage: all 293 programs faulted in `mojo_list_len`);
- `emit_funcs.method_measured_ret`: the `FunctionDef` view gets its OWN name (the parameter `node` is
  `MojoFunction *` in the compiled compiler, so rebinding it kept that layout and `node->body` read NULL:
  every unannotated method measured `void`); 239 -> 271.
Still lost vs the 279 baseline (10): classes/06, 09, 11, 17, 25; containers/31; funcs/13, 19, 34, 37.
Classic DIFFs (also in `res167`): flow/14, flow/24, flow/35, funcs/22, 26, 27, min/big_int_bitwise,
min/ptr_print, params/32, params/33, strings/32; params/41 CRASH (needs the `_mojo_dflt_` cell design).
Measurement caveat: master's own stdlib dylib is currently unloadable from any compiled program
(`dyld: symbol not found '__py_warnings__deprecated_<hash>'`, the typing-literal lane's open defect, fixed
in their unlanded trees); the corpus numbers above were taken with that lane's `a20n398` dylib dropped into
`build/`. Harness: gir-artifacts/prog/cmp_one4.sh; the binary reads compiler sources from the tree it was
built in, so keep that worktree (with an UNMERGED anchor commit) alive while measuring.

## Status 2026-12-15 (lane a20n456, census first — committed before any code touch)

Base `7347a4eaa` on `work/a20n456-gir-selfhost-compiled-output-d`. Every prerequisite this doc
names was checked with `git merge-base --is-ancestor <h> HEAD` and `find bugs -name '<stem>.md'`
before any code was touched:

**Already ancestor (landed):** round 1 `daf668522`, round-2 checkpoint `36610b9c4`, park record
`4c2fc656c` (all via merge `d5242cf75`); baselines `b02161c90`/`a6a0b8395`/`9690b16bf`; the
2026-11-30 `char *` chain (`78b58e977`, `151fee1f3`, `377b3dda7`); GIR family closures landed since
this doc's last Status — part6/a20n441 `a27cfa1e8` (strings/10 identical, doc deleted), part2-part3/
a20n443 `0fc68eebc` (tuple-slot spreads identical, doc deleted), part9/a20n444 `e8cda04ca`
(funcs/32+params/21 identical, docs deleted), part4 umbrella/a20n452 `fbce96c0a`+`88e7ebb3d` (census
all-closed, gb30 link-red recorded), part2-part2/a20n449 `1c3cbb944`, part2-part4-part3/a20n448
`72457e290`, fleet green `3169f082c`, last-green-for-family `71962515a`. SPLIT stems part1/part2/
part3/part4/part5 of THIS doc: all absent (`find bugs` empty) — their landed pins stand
(`test_ptr_registry.py --group kinds_table`, `test_statement_call_result_free.py`,
`test_print_frees_fresh_temp.py`). The 2026-12-09d METHOD-callee planning guide is already
implemented: `emit_methods.py:12994-13023` calls `ginf.free_fresh_nonescaping_call_args(...,
methods= form)` and `emit_infra.py:2807` carries the generalised helper — not re-implemented here.

**Known external block (present at this HEAD, pre-registered):** `ec65f01d9c` (merge resolution)
and `eaec095e1` are ancestors; the reflection-dispatch gate at `module_gen.py:3805, 20098, 21272,
21336, 31263, 31548` still reads `emit_registration_functions and not self._extra_no_mangle`
(verified by grep this round). Fresh gb30 from-tree builds link-fail on undefined
`__mojo_dispatch_*`/`__mojo_repr_*`/`__mojo_elem_repr_*` (a20n452 exit 1 peak 15.7 GB at
`fbce96c0a`; a20n449/a20n448 corroborate on the same base). Fix commits `b563ef100`+`b1931a1a9`
exist on lane a20n446's branch and are NOT ancestors of HEAD (`--is-ancestor` false) — not
duplicated here. Consequence: every binary-probe clause below (PARKED items 1–2, the a20n93
five pin-shape probes, any fresh corpus number) is blocked until that lane lands; no sibling/CAS
binary is proof and none is claimed. `test_gimple.py` baseline on this line is 499 passed/19
failed (a20n452 record); deltas vs that only are claimed for any code touched this round.
`stdlib-dylib` remains registry-DISABLED behind `bugs/gate-stdlib-dylib.md` (present), so its
skip count stays owed there, not here.

**Genuinely open at this HEAD (after the census):**
1. Binary clauses (blocked above): PARKED items 1–2 (fresh build + five pin-shape probes
   `p_hash_int_slice`, `p_len_encode`, `p_mk_encode_len`, `p_bytes_ops`, `p_float_base` expecting
   `identical`); the gir-hr 271/293 corpus measurement (2026-12-14 entry) is pre-ec65 and stale
   at HEAD — its lost-vs-279 list (classes/06,09,11,17,25; containers/31; funcs/13,19,34,37) and
   classic DIFFs are owned by the `GIR_selfhost_worklist` parts, not re-measured until a binary
   links; `params/41` CRASH needs the `_mojo_dflt_` cell design (both engines refuse alike).
2. a20n93 integrator step (2): bisect/own `flagged_re_compile_is_not_lowered_as_the_bare_pattern`
   (sole failure at `a6a0b8395`, PASS at `b02161c90` and `36610b9c4`) — re-checked fresh this round.
3. Design-(1) still-open classes (PARKED list, reference-checkable): `analyze_returns_fresh`
   transitivity (a callee returning another fresh-returning callee's result is declined — the
   docstring at `ownership_destruct.py:1558` states the deliberate refusal); `encode()` receivers
   that are locals/members (declined by `_provably_str_expr`'s bound); subscript-of-slice
   remaining receiver shapes; the raise path (b); cross-module methods beyond what landed.
4. Whole-document scope: `native-dumpfull`/bootstrap byte-identity remains the owner's gate
   (not run by lanes; `make gate`/`bootstrap` are owner's call per CLAUDE.md).

Closing sequence for the binary clauses, in order: (1) a20n446's ec65 fix lands on master such
that the monolith root still emits the reflection definitions while the dylib generic-instance
dedup is kept; (2) one fresh sole gb30 fleet-form build from that master (`tools/memslot.py
--gb 30 --minutes 240 -- tools/selfhost_probe.py build <absolute out_dir>`, no nested memcap,
no `--no-cache`); (3) probes at step 1 above expecting `identical`, plus a fresh corpus count;
(4) only then may this doc be deleted (with `dangling_doc_refs.py --ratchet` zero-NEW). Reference
loci in item 3 are worked locus-by-locus below this entry as they land.

## Status 2026-12-15b (lane a20n456): census + two design-(1) loci landed; binary clauses still blocked on ec65

Commits on `work/a20n456-gir-selfhost-compiled-output-d`: `fa42d5c47` (census above),
`cee71dbfe` + `7c3ec7dcb` (transitivity + chain-threading fix), `f415debfc` (list slice receiver).
Reference-path verified only; the self-host build clause is recorded below.

**Landed locus 1 — `analyze_returns_fresh` transitivity.** `_is_fresh_returning_call`
(`ownership_destruct.py`) recurses into the full analysis for a plain identifier callee in
`funcs` (presence + indexed read): a wrapper `return mk(s)` or `b = mk(s); return b` is now
credited when `mk` is, at both the direct-return site and the single-assignment-local fact.
Every existing refusal carries across the hop (identity/parameter callee, decorated/async/
generator, non-fresh return path, closure capture); cycles decline. Measured leak before:
direct/local/two-hop transitive shapes all declined, `len(wrapper(...))` leaked per call.
Two bounds learned the hard way this round: (a) the accumulated chain must thread through
`_summarize_params` too (its sub-facts reset `fresh_chain`, and an analyze<->summarize
ping-pong then recursed 80 levels into `RecursionError` compiling `fire_compiler.py` -- the
one-case `test_gimple` delta (`499/19 -> 498/20`) that caught it, fixed in `7c3ec7dcb`);
(b) the cap is 4 names (3-hop credits, 6-hop declines). The shadowed-`bytes` pin in
`test_returns_fresh_bytes_credit` was strengthened, not weakened: a user `bytes` returning
its parameter still declines, while one provably returning `b"z"` now credits through its
own proof. Pin: `test_fresh_return_transitivity.py` (registered `fresh-return-transitivity`,
check bucket), RED before (6 credited shapes) / GREEN after incl. a linked 1000-iteration
runtime where the identity-list shape stays alive.

**Landed locus 2 — a fresh LIST receiver of a slice is freed behind the copy.** The char*/
bytes arms of `_lower_slice` already freed their receivers (2026-12-10c); the list arm did
not: `[1,2,3,4,5][1:4][1:2]` leaked the inner slice temp and `g(1)[::2]` the call result
(measured 0 frees). `mojo_list_slice`/`_step` copy element words into a new list and never
alias the receiver, so the list arm now frees a fresh receiver via
`free_fresh_read_operand` -- plain `mojo_list_free` only, declining receivers in
`_owned_str_elem_vals` (`s.split(",")[1:3]`), whose strings the outer slice borrows. Pins in
`test_slice_frees_fresh_receiver.py` (RED 4 list shapes / GREEN after; stepped arm frees the
call-result temp behind its materialized copy).

**flagged_re_compile locus (census item 2): does not reproduce at this HEAD.** The exact
test body replicated at base `7347a4eaa` (pre-edit build): `fire.py build` (inline fallback
after the link-mode stdlib-dylib ld failure) prints `a\na`, rc=0 -- PASS. It is also absent
from both full `test_gimple` failure lists below.

**Investigated, not landed — `encode()` on a proven-str local/member receiver.** Sound
extension needs a binding-form census `_scan_stmt` does not have: locals are rebound by
`for` targets, except-handler names and comprehension targets outside the `note_assign`
site, so "every assignment was provably-str" cannot be stated from the current facts; a
member receiver additionally needs a field-type table the ownership facts do not carry
(`structs` holds methods only). Next step for its own lane: add an `all_str_assign` fact
recorded at every binding form (for/except/comprehension/walrus included) plus a
definitely-assigned check at the encode site, then flip the two declined pins in
`test_returns_fresh_bytes_credit` (`..._of_local_alias_...`, `..._of_member_...`).

**Verification (this tree vs a detached baseline worktree at `7347a4eaa`, both fresh):**
- `test_gimple.py` full runs: baseline 499 passed / 19 failed; after (all three code commits)
  499 passed / 19 failed with IDENTICAL failure-name sets (set diff empty both ways).
- `compile_stdlib.py`: PASSED 610, `FAILED: 0 (0 expected, 0 unexpected)`; GCC CAS 610/610
  hits, i.e. generated C byte-identical for every stdlib module (neither new free shape
  fires there).
- `MEMLIMIT_GB=8 python3 tools/suite.py stdlib`: exit 0 (stdlib-syntax PASS; stdlib-dylib
  DISABLED behind `bugs/gate-stdlib-dylib.md`, skip count still owed there).
- Pins: pytest batch over transitivity/returns-fresh-bytes/call-arg/slice/subscript neighbours
  97 passed; `test_ownership_destruct.py` 184/184 fixture cases. Runtime-linked halves run
  under memslot gb16 throughout.

**Self-host build (sole from-tree gb30, this HEAD): exit 1 at LINK, peak 18.1 GB, no
`mojo_selfhost` produced** (`tools/memslot.py --gb 30 --minutes 240 -- tools/selfhost_probe.py
build <abs out>`, no nested memcap, no `--no-cache`, no sibling/CAS binary). Every one of the
67 undefined symbols is the ec65 family (`__mojo_dispatch_asdict/fields/getattr/is_dataclass/
repr_owned/setattr/shallow_copy`, `__mojo_elem_repr_<Struct>` per struct,
`__mojo_generic_elem_repr`, `__mojo_repr_dict/list/set`, all referenced from `fire.o`) --
identical in kind to a20n452's fresh build at `fbce96c0a`. The load-bearing half for this
round: codegen and C compilation of the touched files COMPLETED (`ownership_destruct` and
`emit_calls` symbols are in `fire.o`; no undefined symbol names `_is_fresh_returning_call`
or any slice-free helper), so both loci compile self-hosted; only the link is blocked, by
the a20n446-owned gate. No probe verdict is claimed on this base.

**Disposition:** this doc STAYS. Binary clauses (fresh gb30 build + pin-shape probes +
corpus recount) remain blocked on the ec65/a20n446 external block named in the census;
closing sequence unchanged. Still open unchanged: raise path (b), `sorted`/`min`/`max`
inputs, encode local/member receivers (above), subscript-of-slice remaining shapes beyond
the list twin landed here, and the whole-document owner gate.

## Status 2026-12-15 (lane a20n463): ec65 landed, encode() remainder landed; fresh build red on a NEW pre-existing block (415 conflicting types)

Base `b8057a713` on `work/a20n463-gir-selfhost-compiled-output-d`. Ancestry re-checked
(`git merge-base --is-ancestor`): a20n456's loci `cee71dbfe`/`7c3ec7dcb`/`f415debfc` and
census `fa42d5c47`, plus ec65 lineage `f08ffd1dd` (and its `b563ef100`/`b1931a1a9`), are ALL
ancestors of HEAD. The ec65 link block is therefore discharged as a20n456 recorded it; the
fresh build below is red on a different, newer block.

**Landed locus — `encode()` receivers (commit `8cfd34eda`), closing a20n456's recorded
remainder.** `analyze_returns_fresh` now credits `<recv>.encode()` when recv is:
(a) a local every binding of which a new sequential whole-body census
(`ownership_destruct._census_str_locals`) proved string — every other binding form
poisons: for/comprehension targets (string-form targets included), except-handler and
with names, walrus, augmented assigns, non-elementwise tuple unpacks, imports, `del`,
globals, match-pattern captures, and nested-scope names (nested bodies are not walked);
a string annotation on the binding proves it directly; a rebound parameter is governed
by the census, not its annotation; and encode-receiver locals join the existing
definite-assignment gate at the return (including via a bare-returned local's sole
assignment RHS, and tuple-unpack targets now count as definitely assigned in `_dfa_stmt`);
or (b) a member `recv.field` whose receiver struct is known (parameter annotation,
`Struct(...)` prescan bind, or `var x: Struct`) and whose field is proven string-typed
by the new `infra_infer._build_str_field_table` — EVERY `self.<field>` store in EVERY
method of the full StructDef method list (not only the analysable subset), no augmented
store, no `setattr` call; threaded through `_build_fresh_returning`
(`gimple_codegen._prepare_analysis_funcs`, `emit_infra` re-export). Pin:
`test_returns_fresh_bytes_credit.py` grown 18 -> 34 cases (the two declined pins flipped
to credited; 14 new adversarial declines/credits incl. for/walrus/augassign/non-str
rebinds, maybe-unassigned local, bytes-param alias, rebound parameter, bytes-valued and
bytes-restored fields; two linked 1000-iteration runtime shapes). Adjacent pins:
101 passed (transitivity/scalar/bytes-subscript/call-arg/slice batch);
`test_ownership_destruct.py` 184/184.

**Verification:** `test_gimple.py` 517 passed / 0 failed on this tree -- delta zero vs
the master 517/0 baseline (no a20n456 numbers re-claimed). `compile_stdlib.py`:
PASSED 610, `FAILED: 0 (0 expected, 0 unexpected)`, 0 refusals (cold CAS 0/610 hits --
the fingerprint moved with the analysis change; all 610 regenerated green).
`MEMLIMIT_GB=8 python3 tools/suite.py stdlib`: exit 0 (stdlib-syntax PASS;
stdlib-dylib still DISABLED behind `bugs/gate-stdlib-dylib.md`, skip count still owed
there). No gate/bootstrap/native run (owner's call).

**Self-host build (sole from-tree gb30 fleet-form, this HEAD `8cfd34eda`): exit 1 at
C COMPILE, peak 15.0 GB, no `mojo_selfhost` produced** (`tools/memslot.py --gb 30
--minutes 240 -- tools/selfhost_probe.py build <abs out>`, no nested memcap, no
`--no-cache`, no sibling/CAS binary): 415 `error: conflicting types for ...` in the
reference-generated `fire.ci` -- the same symbol declared `void(GimpleGen *, ...)` in
one module's externs and defined `void(void *, ...)` in another's (first instance:
`mojo_backend_gimple_emit_infra__emit_cf_6b5e66` at `rt_call.py:457` vs declaration
noted at `emit_resolve.py:84`; the family is emit_infra/emit_methods free-fresh and
struct helpers). No error names a symbol this round added (`_census_*`,
`_build_str_field_table`, `_provably_str_expr` compile with warnings only).

**Attribution (second gb30, parent tree):** the identical build on unmodified parent
`b8057a713` (detached temp worktree, ec65 `f08ffd1dd` verified ancestor there too) is
red identically: exit 1, peak 17.7 GB, 415 conflicting-types errors, and the 418-symbol
sets extracted from both logs are byte-identical (`diff` empty). So the block is
PRE-EXISTING at `b8057a713` -- it appeared in the window after a20n456's C-compile-green
build (`0ddd286c7` tree): the ec65 landing `f08ffd1dd` (module_gen reflection gate) is
the prime suspect by elimination, with `aa7fa8040`'s emit_methods change and the formal
merges in the same window; no lane has recorded a post-`f08ffd1dd` build verdict before
this round. It is NOT the 67-symbol ec65 link failure a20n456 measured (that failure
was at link after C compiled; this one stops gcc at compile).

**Disposition: this doc STAYS.** Binary clauses (five pin-shape probes
`p_hash_int_slice`/`p_len_encode`/`p_mk_encode_len`/`p_bytes_ops`/`p_float_base` --
recreated in the build temp dir this round, plus local/member variants -- and the
corpus recount) remain blocked, now on the conflicting-types block above, owned by
the module_gen/extern-generation lane that landed `f08ffd1dd`. Closing sequence,
updated: (1) that lane fixes the 415 `void *` vs `GimpleGen *` declaration conflicts
so the reference-generated `fire.ci` compiles; (2) one fresh sole gb30 fleet-form
build from that master; (3) the pin-shape probes expecting `identical`, plus a fresh
corpus count; (4) only then may this doc be deleted (with `dangling_doc_refs.py
--ratchet` zero-NEW). Still open unchanged: raise path (b), `sorted`/`min`/`max`
inputs, subscript-of-slice remaining shapes beyond the landed list twin, and the
whole-document owner gate (`native-dumpfull`/bootstrap byte-identity).

## Status 2026-12-15 (lane a20n470): registration-ctor locus CLOSED (probes identical); _is_instance wall locus closed; corpus recount 288 identical / 25 DIFFERENT / 1 refused -- doc stays

Base `63123f506` on `work/a20n470-gir-selfhost-compiled-output-d` (a20n460
`5d2dab269`/`c26b48cdf` and a20n464 `4c96934fb` verified ancestors). Two loci
landed, each with a pin; the binary clauses above are discharged.

**Locus 1 -- the `_ctor_no_mangle` registration-ctor family (commit
`ac0b60267`).** Root-caused at reference level before any build, with an
exact-shape snippet (13-parameter class mirroring `GimpleGen.__init__`; caller
mirroring `_run_pipeline`'s kwargs), reference-compiled and run: omitted
`no_mangle` gave `len(_ctor_no_mangle) == 1` (want 0), and a temp-gen shape
(`emit_struct_defs=False`, sentinel omitted) gave
`emit_registration_functions == 1` (want 0). Dump inspection of the snippet
named both mechanisms: (i) the `()` default travels as a tuple-list default
CELL and reaches `set(no_mangle)` cast bare to `MojoSet *`
(`_t8 = (MojoSet *)_root_globals._mojo_dflt_Gen___init___no_mangle`), and
`set(x)` with a set-typed operand lowers to `mojo_set_copy`, which read the
list as a set (len 1 phantom element) -- so every
`len(self._ctor_no_mangle) == 0` gate in module_gen was false in the binary
while ungated dispatch definitions emitted (a20n460/a20n464's measured
shape exactly); (ii) `emit_registration_functions: bool = None` typed the
slot `_Bool`, where the caller's padded `mojo_box_none()` coerces to TRUE
and the body's `is None` folds constant-false
(`_t7 = (_Bool)0` in the dump). Fixes: `mojo_set_copy`
(`runtime/fire_runtime.c`) dispatches on the registered kind -- a genuine
set keeps the verbatim slot copy, any other iterable converts via the
existing kind-dispatching `mojo_set_from_iterable` (generated C unchanged
everywhere; only the previously-UB list-as-set read changes); `arch` and
`emit_registration_functions` in `GimpleGen.__init__` are unannotated now
(plain-word sentinel slots; the fields they feed keep precise types), with
the measured mechanism documented at both sites. Pin:
`test_set_copy_and_none_sentinel.py` (registered `set-copy-none-sentinel`),
linked and CPython-exact across root/temp/explicit-False/explicit-True/
explicit-tuple/explicit-set shapes plus a 1000-iteration loop.

**Locus 2 -- the build wall (commit `126e6bd29`).** The first sole gb30
fleet build from this tree failed at gcc, peak 17.9 GB, with exactly 7
errors, all `passing argument 3 of
'myinterpreter_Interpreter__is_instance' makes pointer from integer
without a cast` at the external `<MojoClass>.interpreter._is_instance(f,
'<literal>')` sites (`myinterpreter.py:4706` x2, `:4752`, `:4775` x3,
`:6061`) -- identical to the wall three sibling lanes corroborated at this
HEAD, and earlier than the ctor probe point. Reproduced minimally with a
`do_imports=True` two-class snippet (MojoClass before Interpreter, as in
the real file): the external call coerced the literal through
`(void *)`/`(int64_t)` temps into the temp-gen registration's placeholder
`int64_t` for the unannotated `class_name` slot (the getattr-name body
evidence only resolves once fire_compiler is inlined), while the
definition and every post-definition `self._is_instance` call spell
`char *`. Fix: `class_name: str` on `Interpreter._is_instance`
(`myinterpreter.py:8110`, mechanism documented there) pins every
registration to `char *`. Pin: `test_is_instance_arg_typing.py`
(registered `is-instance-arg-typing`): do_imports C-text shape asserting
the external arg3 IS the `char *` literal temp (verified red with the
annotation stripped from the snippet: arg3 becomes the `(int64_t)` cast
temp), plus a source assertion on the annotation itself. The general
form (an unannotated getattr-name parameter in an imported module
registering the int64 placeholder) is recorded as residual; the
annotation is this codebase's established pinning mechanism for exactly
this inference gap.

**Verification (fresh, this tree):** `test_gimple.py` 528 passed / 0 failed
-- delta zero vs the master 528/0 baseline, run both before and after the
`_is_instance` annotation. `compile_stdlib.py`: PASSED 610, `FAILED: 0
(0 expected, 0 unexpected)` (cold CAS 0/610; U unchanged). Adjacent pins
green: `test_reflection_dispatch_registration_gate.py` 4/4,
`test_inline_extern_home_struct_spelling.py` 3/3. No gate/bootstrap/native
run (owner's call).

**Self-host builds (sole gb30 fleet-form, no `--no-cache`):** build 1
(pre-annotation-fix tree): exit 1 at gcc compile, peak 17.9 GB, exactly
the 7 `_is_instance` errors above, first-hand. Build 2 (both fixes):
**exit 0, `mojo_selfhost` linked, peak 18.1 GB.**

**Probes on build 2 -- all identical:** trivial `print(1)` (binary
`__mojo_register_*` mentions 8 = reference 8; was 0), `strings/17` (was 31
diff lines), `strings/19` (57), `strings/20` (51), and the five pin-shapes
`p_hash_int_slice`/`p_len_encode`/`p_mk_encode_len`/`p_bytes_ops`/
`p_float_base` (recreated) -- 9/9 `identical`, 0 diff lines.
**Corpus recount:** `probe corpus pydiff:296` = 314 probes: **288
identical / 25 DIFFERENT / 1 refused** (corpus 18/18 identical; pydiff
270 identical, 25 DIFFERENT, `params_41` refused-by-both). The 25
DIFFERENT are the other-locus families already on this doc's worklist
(classes_09/11/25/28, containers_23 (binary rc=1, `unknown declaration
'rest'` on a star-unpack -- unattributed this round), containers_31,
flow_14/24/30/35, funcs_19/22/24/27/34/37, min_big_int_bitwise,
min_ptr_print, params_14/20/22/30/32/33, strings_32); none is a
registration-line diff.

**Disposition: this doc STAYS.** This lane's named locus (the
`_ctor_no_mangle` registration-ctor family) and its build wall are
closed with pins and identical probes. Still open unchanged: the 25
corpus DIFFERENT above (owned by the worklist parts), design-(1)
remainders (raise path (b), `sorted`/`min`/`max` inputs,
subscript-of-slice remaining shapes), the general unannotated-param
registration residual noted at locus 2, and the whole-document owner
gate (`native-dumpfull`/bootstrap byte-identity). Deletion awaits those.

## Status 2026-12-15 (lane a20n493 census, committed before any code touch)

Base `6181c3fbf` on `work/a20n493-gir-selfhost-compiled-output-d`.
This census is doc-only; the code tree it describes is exactly
`6181c3fbf`. Regression under investigation (a20n489, measured at
`f1e74b1f8`): sole gb30 build links rc0, but the binary compiles
nothing -- probe corpus 0/18 identical (4x `AttributeError:
_fwg_children`, 12x `TypeError: object of type 'int' has no len()`,
1x `AttributeError: kind`, 1x q4 SIGSEGV in tsolve `--Solver_run`),
trivial `print(1)` `--dump-full` rc1 `AttributeError: _fwg_children`
deterministic, binary `--dump fire_compiler.py` rc1 with no `.ci`.
a20n470's pre-merge base `63123f506` (+ its `ac0b60267`/`126e6bd29`
loci, branch tip `91944e3ef`) was identical-green (288/314 above).

**Ancestry / diff window (verified with `git merge-base
--is-ancestor`).** Landing merge `c9de66bc4` parents are
`7b60d3190` (master) and `91944e3ef` (a20n470). The 92-file diff
`91944e3ef..c9de66bc4` is the master side; `63123f506..7b60d3190`
is 95 commits. Compiler-touching files in `91944e3ef..f1e74b1f8`:
`gimple_codegen.py`, `emit_exprs/emit_infra/emit_loops/emit_resolve/
emit_stmts/module_gen/cpp_core.py`, `coro/exprtypes/funcs_shared/
infra_infer/resolve_shared/rt_sigs/stmts_shared.py`,
`runtime/fire_runtime.{c,h}` (17 files). Post-`f1e74b1f8` compiler
commits to HEAD with code effect: `cd9364a49` (bool-local copies
rebound to str), `ec635c239`+`3392b196b` (part9-part3 collection-loop
module-qualified reader -> membership). The regression is already
measured at `f1e74b1f8`, so its locus is in the pre-`f1e74b1f8`
window; the post-window commits are re-measured, not blamed.

**`_fwg_children` introduction, discriminated.** `git log -S
_gex_gdr._fwg_children` (pickaxe over all refs this round) gives
exactly one introducer of the VALUE read
`_gex_gdr_children = _gex_gdr._fwg_children`
(`module_gen.py:18552` at HEAD, in
`_gmp_seed_global_dict_read_records`): `4766b6f51`. It is an
ancestor of the green base `63123f506`, of `91944e3ef`, and of
`7b60d3190` -- so it cannot be the solo introducer of a regression
that `63123f506`+a20n470 did not have; the candidate is refuted as
stated. The window diff `91944e3ef..f1e74b1f8` over
`module_gen.py`/`emit_exprs.py` adds exactly ONE `_fwg_children`
site: `418c53a7e` ("an own-module global bool prints True/False
inside a function", NOT an ancestor of `63123f506`/`91944e3ef`, IS
an ancestor of `7b60d3190`/`f1e74b1f8`/`HEAD`). It added
`_gmp_seed_own_global_bools` (`module_gen.py:18636`), called from
`gen_module_impl:30218` on every module, whose nested `_walk_b`
calls the function-scoped alias DIRECTLY:
`for _child in _gex_ogb._fwg_children(_node):` (`:18708`), where
`_gex_ogb` is `from mojo.backend_gimple import emit_exprs as
_gex_ogb` inside the enclosing function (`:18677`). The definition
is `emit_exprs.py:7563`. The sibling dict-read seed (`4766b6f51`)
deliberately uses the VALUE form instead.

**Reference-level exact-shape repro (scratch, memslot gb8, HEAD;
not committed -- pin candidates below).** Fixture mirroring the
site: `pkg/helper.py` with `def _fwg_children(node: object):`
(unannotated return), a method that function-scope-imports
`from pkg import helper as _gex`, then (a) value form
`_children = _gex._fwg_children` called inside a nested closure,
(b) direct form `_gex._fwg_children(n)` inside the nested closure,
(c) direct form at the enclosing function's top level,
(d) module-scope alias + direct form in a nested closure,
(e) alias copied to a local `_g = _gex` then direct-called in the
nested closure. Results, per-file (`compile_module_to_c`, the pin
harness of `test_codegen_module_alias_function_value.py`) and
whole-program (`fire.build_executable`, the self-host build mode)
agree on the discrimination that matters:

    value form, nested closure:      PASS both modes (prints 2)
    direct form, nested closure:     FAIL both modes --
        AttributeError: _fwg_children, rc1 (dispatch getattr on
        the captured alias word; backtrace in the nested walker)
    direct form, enclosing top:      PASS whole-program (prints 2)
    module-scope alias, nested:      PASS whole-program (prints 2)
    alias copied to local, nested:   FAIL whole-program (same rc1)

So HEAD's reference codegen already miscompiles the
`418c53a7e` site's exact shape, and the pre-existing pin
(`test_codegen_module_alias_function_value.py`, 18/18 PASS at
`f1e74b1f8` per a20n489) does not cover it: its shapes bind the
value at module/function scope and call the VALUE, or call through
a MODULE-scope alias -- never a direct call through a
function-scoped alias captured by a nested closure. The general
locus is the module-alias CALL resolution when the alias is a
captured local of an enclosing function (the nested walker's
`_gex_ogb` read is an erased word, so the call falls to dynamic
getattr); the site locus is that `418c53a7e` introduced a new
direct-form use of that shape on the every-module path, where
`4766b6f51`'s sibling seed uses the value form that works.

**Int-len / kind / q4 shapes: unattributed, window candidates
named only.** Compiler commits in the window that touch the
machinery those errors read (`len()` on a word, `.kind` on a word,
tsolve `Solver_run`): `4d144243c`/`f6373a608` (is-None integer-zero
word), `4beb62475`+`c02027cef`+`d5ef6f8bf` (tsolve S4/S5/S6
adoption flips, later reverted in part by `3af89d2e8`),
`a816bca16` (a20n470 interim landing on the master side),
`418c53a7e` itself (exprtypes `_own_global_bool` arm). Whether
these are separate loci or downstream of the `_fwg_children` crash
(masking: a seed that raises differently per module shape) is for
the binary repro below to discriminate; no verdict is claimed
here.

**Repro plan (next, in order).** (1) ONE sole gb30 fleet-form build
at this census tree (`tools/memslot.py --gb 30 --minutes 240 --
tools/selfhost_probe.py build <abs>/build/selfhost-a20n493`, no
nested memcap, no `--no-cache`): trivial `print(1)` `--dump-full`
must rc1 `AttributeError: _fwg_children` (reproducing a20n489 at
HEAD), then probe corpus shapes counted verbatim. (2) Fix
locus-by-locus: the general captured-alias direct-call locus
and/or the `module_gen.py:18708` site (value form, mirroring
`:18552`), with a pin grown from the exact-shape fixture above
(RED at reference level before the fix -- already measured RED
for shapes (b)/(e)). (3) Rebuild sole gb30, trivial rc0, probes
17/19/20 + pin shapes identical, corpus recount vs the 288/314
baseline; `test_gimple` delta-zero vs a fresh 529/0 (a20n492
record) and `compile_stdlib` U-delta-zero if the fix touches
broad codegen. Doc stays unless Done-when is fully met including
dispositioning the 25 DIFFERENT.

## Status 2026-12-15 (lane a20n493): five loci landed; binary compiles again (corpus 10/18 identical, recount 86/314) -- doc stays

Base `6181c3fbf`, census `66e956434` above. HEAD repro (sole gb30,
peak 17.7 GB, rc0): exact a20n489 shapes -- corpus 0/18 identical,
4x `AttributeError: _fwg_children`, 12x int-len, 1x `AttributeError:
kind`, 1x q4 SIGSEGV. Five loci landed since, each pinned:

**Locus 1 -- from-import submodule alias not registered by the import
pre-scan (`1bc63a1c6`).** `_collect_body_import_bindings`
(`emit_funcs.py`, FromImport branch) recorded the lexical scope frame
but never `_module_alias_names`/`imported_symbols` for a submodule
binding -- the plain-import branch does both, with a comment saying
lifted closures need it. Lifted closures emit BEFORE the enclosing
body, so `_gen_stmt_FromImportStmt`'s registration had not run when
`_gmp_seed_own_global_bools`'s nested `_walk_b` lowered its direct
`_gex_ogb._fwg_children(...)` call (418c53a7e): dynamic getattr on the
captured alias word, `AttributeError: _fwg_children` on every module
(lldb: `__gmp_seed_own_global_bools__walk_b -> mojo_obj_getattr`).
Fix: mirror the body pass's submodule registration in the pre-scan
(signature-entry guard included), plus the value pre-bind at the
`418c53a7e` site mirroring the dict-read twin. Pin:
`test_codegen_module_alias_function_value.py` 18->20 shapes (new
nested-closure shape RED `AttributeError: _fwg_children` before /
GREEN after, per-file and whole-program; plain-import and
module-scope variants were already green and stay green as guards).

**Locus 2 -- `_mkrf_round` memo `.get()`+`is None` (`38352a9bb`).**
Every defining program died `TypeError: int has no len()` at
`__mkrf_round__mkrf -> mojo_len_word` (lldb): the miss sentinel
reached `len(_kinds)`. Fixed by presence test, mirroring the sibling
`_mk_round`. Pin: `test_mkrf_cache_presence.py` (registered
`mkrf-cache-presence`).

**Locus 3 (root cause for locus 2's class) -- `.get()`-bound
`is None` (`576045936`).** `4d144243c` widened the box-kind arm with
`_dyn_loc` and added a plain-integer fold; for a local bound from a
typed dict `.get()` the miss is NULL/0 (`mojo_dict_get_str`), which
`mojo_word_is_none` reads as present -- generated C at HEAD shows
`mojo_word_is_none(pc)` where green shows the generic
`mojo_box_word(mojo_box_none())` compare (measured by per-file dump
diff of the fixture). `_lbt_boxed_none_compare` now asks BOTH miss
conventions (box-kind OR bare zero, the pointer arm's union) for
`.get()`-bound int words, detected via `_local_bindings`; the fold
for plain int locals is unchanged. Pin:
`test_dict_get_none_compare.py` (typed/boxed/cache shapes + fold
guards; `test_dict_read_source_propagation.py` Tests 1-25 PASS).
Note: `_local_bindings` does not reach loop-nested assigns -- locus 5
is that remainder at its sites.

**Locus 4 -- `value_ctype` on the erased ClosureInfo word
(`85bff83a3`).** `_quick_type_raw`/`_record_closure_alias` tested
`_ci is not None` on the delegate's ClosureInfo word (NULL miss read
as present) and dispatched `_ci.value_ctype()` on 0: `AttributeError:
value_ctype` on while / unannotated-arith programs (lldb:
`mojo_obj_getattr <- _quick_type_raw`, multiple caught hits then the
final). Fix: `_closure_value_ctype_for_ident` (str, `''` on miss,
truthiness guard in its defining module) + GimpleGen delegate +
emit_infra re-export; both sites consume the string. Pin:
`test_closure_value_ctype_miss.py`.

**Locus 5 -- `_infer_param_types` lookup arms (`f33b2f55b`).**
`sig = gen._KNOWN_SIGS.get(func_name)` subscripted the boxed miss
word (`mojo_box_word` of the None box is 0; disassembly-confirmed
`mojo_dict_get_boxed -> mojo_box_word -> mojo_word_is_none ->
mojo_word_subscript` in `_infer_param_types`): `TypeError: object is
not subscriptable` x41 on fixed4, concentrated in classes_*. The two
`_func_param_names.get(...)` truthiness arms have the identical shape
(truthy miss box). All three now membership-then-index. Pin:
`test_infer_param_presence.py`.

**Verification (fresh, this tree):** `test_gimple.py` 529 passed /
0 failed (twice: after loci 1-3 and after loci 1-5 -- delta zero vs
the 529/0 baseline both times). `compile_stdlib.py`: PASSED 610,
`FAILED: 0 (0 expected, 0 unexpected)` (twice; GCC CAS 610/610 hits
-- generated C byte-identical for every stdlib module). All five
pins PASS (20-shape module-alias, mkrf, dict-get-none, closure-value,
infer-param-presence; last two registered `check`). No
gate/bootstrap/native run (owner's call); no `--no-cache` used.

**Builds (sole gb30 fleet-form each, no nested memcap):** HEAD repro
rc0 peak 17.7 GB; fixed1 (locus 1) rc0 17.1 GB; fixed3 (loci 1-3) rc0
17.1 GB; fixed4 (loci 1-4) rc0 17.3 GB; fixed5 (loci 1-5) rc0
18.4 GB. (fixed2 was killed mid-dump by exact pid when its snapshot
raced the locus-3 edit; superseded by fixed3, no verdict claimed.)

**Probes on fixed5:** trivial `print(1)` identical; strings/17, /19,
/20 identical (the a20n487/a20n489 int-len/value_ctype shapes --
cleared by loci 3-4); corpus 10/18 identical (m3 m6 m7 o1 o2 o3 o4
q2 q3 q5), 7 rc0-DIFFERENT small (m1 35, m2 89, m4 80, m5 31, q1 9,
t5 15, tc 103 lines), q4 SIGSEGV. Recount `corpus pydiff:296` (314):
fixed4 83 identical / 231 DIFFERENT / 0 refused (rc 151/150/13);
fixed5 **86 / 228 / 0** (rc 163/138/13; subscriptable 41->29,
unpack x3, path x1). Against a20n470's 288/314 green the binary is
still far behind -- but every program that reaches codegen now
either compiles rc0 or fails at one of the named remaining loci,
where HEAD compiled nothing.

**Remaining loci (each traced, none suppressed):**
1. rc0 small diffs -- binary drops the BinaryOp LEFT operand in
   returns (`q1`: ref `_t2 = mojo_add_words(a,_t1); return _t2;` vs
   self `return _t1;`; `t5` same shape). Reference C for q1 is
   byte-identical green<->HEAD (per-file dump compared), and
   `_lower_binary`/`BinaryOp` have no window diff -- a compiled-only
   erased-return/typing divergence in window commits to
   emit_infra/funcs_shared/tsolve wiring. m1/m2/m4/m5/tc diffs are
   the same rc0 class, unseparated.
2. rc139 x13 SIGSEGV -- q4 traced: NULL STy deref in
   `mojo_tsolve_solve__Solver_run +1320` (`[x0,#8]` then
   `mojo_cstr_cmp`; a `.kind` compare on a null STy word in
   `solve.py`'s `ev`/`run`). containers_01/flow_*/params_* segvs
   unattributed, likely same tsolve word family.
3. rc1 subscriptable x29 remaining (classes_* partially cleared by
   locus 5; more erased-word subscript sites downstream), unpack
   `ValueError: not enough values to unpack (expected 2, got 0)` x3
   (traced one: `len(s.encode())` -> `_lower_builtin_len ->
   GimpleGen__lower_call` tuple-return unpack -- same erased
   delegate-return family as (1)), `AttributeError: path` x1.
4. Pin-shape recreations (a20n470's temp originals are gone):
   `p_len_encode` is (3)'s unpack; `p_hash_int_slice` (47 lines) and
   `p_bytes_ops` (98) are rc0 diffs of class (1); `p_mk_encode_len`
   and `p_float_base` identical.

**Later-master walls NOT at this base (dispositioned separately):**
emit_loops char*<-int64_t x13 at `9569ee8ce` (a20n499 -- that tree's
build dies at C-compile; this tree's builds link rc0 five times) and
the `_mojo_dup` dyld load abort at `1cf9c3fa6..9569ee8ce` (a20n500 --
`git log -S _mojo_dup` finds no source introducer in any ref; it is a
generated mangling absent here: `nm -u` on fixed3/fixed4 binaries
shows no `_mojo_dup`, and an `os.dup` program compiles/links/runs at
this base with no such reference). Both windows postdate
`6181c3fbf`; candidates named by their lanes (n490 coro runtime for
dup) -- neither is loci 1-5 (no dup emission in this diff series).
They gate the CURRENT master's binary, not this tree's.

**Disposition: this doc STAYS.** Loci 1-5 are closed with pins and
identical strings/trivial probes. Still open: remaining families
(1)-(3) above, the 25 a20n470 DIFFERENT (superseded by the fixed5
recount's 228 -- dispositioning awaits the rc0-diff and segv loci),
design-(1) remainders, and the whole-document owner gate. Exact
next steps, in order: (a) trace the BinOp left-drop in the compiled
`_lower_binary` (lldb on fixed5 q1: breakpoint the delegate, read
`node.left`'s lowered temp vs the right's -- the left call is absent
from the output, so the divergence is before emission, in the
operand typing/`_quick_type` answers the binary computes);
(b) the tsolve NULL-STy site in `Solver.run`/`ev` for q4 (smaller
repro: `def g(a): return a * 2` only); (c) recount after each.
The parent has already landed loci 1-3 (`1bc63a1c6`/`38352a9bb`/
`576045936` via `1cf9c3fa6` per a20n500's census); loci 4-5
(`85bff83a3`/`f33b2f55b`) are this branch's remainder for landing.

## Status 2026-12-15 (lane a20n542): Priority-1 regressions closed; emit_loops wall cleared; corpus 124/314 -- doc stays

Base `ca1272479`. Commits on `work/a20n542-gir-selfhost-compiled-output-d`:
`d61a6751a`, `0eb929bdb`, `dc2381982`, `1d3fba2a5`, `6a561f16a`.

**Priority 1 -- the three merged-master test_gimple regressions**
(parent-verified 531/3 at `d3d73fdf1`; delta-bisected per test):

(a) `callable_return_type_survives_its_carrier` line 12 (`True` vs `<>`):
n467's pin is present on the merged tree (989131a39's emit_stmts arm) but
never fires: measured at the declare site `v='_t5'`, `_bound_method_ret_types`
EMPTY, while `_return_bound_method_ret_types={'mk_str': 'char *'}` -- the
carry reads that record onto the name AFTER `_declare_var`. New shared
`emit_infra.factory_bound_method_ret` reads it before the slot type is
chosen; the AssignStmt pin now fires and the VarDecl twin (`var g = mk_str(...)`,
same measured `True`) got the same pin before `_bind_local_decl`. The
`0e1e956f7` write-only-local routing itself is present and effective; the
parent's emit_infra dict-arm-order suspect was not the mechanism.
(b) `int_dispatch_on_struct_ordinary_path`: stdout 42 and the `Value___int__`
dispatch were BOTH present; the failing half was a dead
`_t1 = _funcptr_mojo_make_int;` load emitted by 8a12586d3's speculative
`gen.lower_expr(node.func)` at the `_lower_call` tail on its way to
`_lower_named_call`. The tail now probes without emitting
(`_bound_method_ret_types` by name / `_quick_type`); CallExpr-callee shapes
keep `_lc_non_ident_callee`. Generated C no longer carries `mojo_make_int`.
(c) `every_ast_mutation_site_invalidates_the_walk_memo`: already PASSING on
`ca1272479` (standalone census 241 sites; fixed by the de40 integrate between
`d3d73fdf1` and `ca1272479`) -- no change needed. Both filed bug docs for
(a)/(b) deleted (`0eb929bdb`, ratchet rc0).

**emit_loops x13 wall -- CLEARED (`dc2381982`).** Sole gb30 build1 on this
tree: rc1, peak 18.4 GB, exactly 13 `assignment to 'char *' from 'int64_t'`
at emit_loops.py:891,1385,1420,1639,1643,1647,1718,1841,1890,1918,1926,1973,
5348 -- every `gen._gen_for_list(...)` call site, identical lines to the
a20n499 measurement. 770d216fc added `return len_t` to `_gen_for_list`
unannotated: single-module reference C infers int64_t correctly (verified
gcc-clean, byte-size identical after the fix), but the whole-program
registration of the `GimpleGen._gen_for_list` delegate resolves `char *`.
`-> int` on both definitions pins every registration; rebuild rc0 peak
17.3 GB. Ancestry: emit_loops.py has exactly one commit since 6181c3fbf
(770d216fc); the wall postdates the a20n493 base, which is why its five
builds linked.

**Compiled-binary loci from the a20n493 Status -- four more closed, all
the stage-5c erased-None shape** (a helper declines with Python None,
spelled bare word 0 compiled; caller's `is not None` reads present).
Traced with `_debug_note` instrumentation on the binary (DBG53, removed
after) + lldb:

- BinOp left-drop (q1/t5, `1d3fba2a5`): `_eci` Ident arm folded a parameter
  as constant 0 (miss word 0 passes isinstance int), and its BinaryOp
  fallback took `eval_const`'s declined None word 0 as a genuine int left
  operand -- `return a + 1` -> `_t1 = 1LL; return _t1;` binary-only.
  Presence test (mirroring `eval_const`'s arm) + flagged
  `eval_const_bool_state` decline detection. q1/t5 now identical.
- Refuse pass (104 of 138 rc1 at fixed5): `_nontuple_generator_callee`
  declined correctly (debug: `target='_' istuple=False ->
  decline-istuple`) yet `callee is not None` raised for EVERY
  function-scope `for` in a module with any def (`callee=0` at the raise).
  Truthiness at both raise sites. Minimal repros (`for i in range(n)` /
  `for _ in xs` in a def) were rc1, now rc0 (b identical; c rc0-diff,
  temp-renumber family below).
- tsolve q4 segv: `_repeated`'s decline word 0 passed `rep is not None`
  in `mul_of`, returning 0 as the term type; `Solver.run` faulted at
  `val.kind == 'bot'` (disasm-confirmed site). Truthiness at both rep
  tests. q4 identical, no segv.
- Subscriptable x29 (`6a561f16a`): lldb auto-continue trace isolated the
  fatal hit to `_gmp_emit_funcptr_builtins__funcptr_target` --
  `_async_value_api`'s None word 0 passed its `is not None` guard and was
  subscripted. Truthiness guard. funcs_06 identical; family now 0.

**Verification (fresh, this tree):** `test_gimple.py` 535 passed / 0 failed
(twice: after Priority-1 and after all loci; baseline 531/3 at d3d73fdf1,
529/0 at 27deb359c -- count grew by pins only). `compile_stdlib.py`:
PASSED 607, `FAILED: 3 (0 expected, 3 unexpected)` (test_span,
test_product, test_memory) vs clean-ca1272479 baseline 602/8 measured in a
disposable worktree (removed): U delta -5, strict subset. `test_tsolve`
OK; `test_reg_dispatched_for_loop` PASS. No gate/bootstrap/native run;
no `--no-cache`.

**Builds (sole gb30 fleet-form each):** build1 (Priority-1 tree) rc1 peak
18.4 GB x13 wall; build2 (+annotation) rc0 17.3 GB, corpus 10/18 =
a20n493 fixed5 exactly, recount 86/228 rc 163/138/13 (binary baseline
reproduced); build6 (+three loci) rc0 18.0 GB; build7 (+subscript) rc0
18.5 GB. **Recount build7: corpus 13/18 identical (q1/q4/t5 joined);
`corpus pydiff:296` (314) = 124 identical / 190 DIFFERENT, rc 294/17/3**
(vs fixed5 86/228, rc 163/138/13).

**Remaining families (each traced or named, none suppressed):**
1. rc0 DIFFERENT ~170 -- temp-renumber/type divergences, same class as
   corpus m1 (35) m2 (89) m4 (80) m5 (31) tc (77) and the mini/c shape
   above (one early temp shift cascades ~1000 diff lines). Unseparated.
2. Unpack x5 rc1 (`ValueError: not enough values to unpack (expected 2,
   got 0)`, classes_07/09/15/32/41): lldb-traced to the
   `GimpleGen._lower_call` delegate's tuple unpack (emit_calls delegate
   return erased word 0 compiled, `print(c.increment())` shape) -- the
   erased delegate-return family a20n493 named for (1). Next: breakpoint
   the delegate's return arms for a method-call print argument.
3. `AttributeError: group` x6 rc1 (containers_29/35, flow_30/42,
   funcs_23/24): newly unmasked (programs now get past the refuse/
   subscript loci to regex match-object dispatch). Untraced.
4. SIGSEGV x3 rc139 (funcs_19/20/22): cpp_async path --
   `mojo_ir_instr_Ex_show` -> `mojo_cstr_cmp` on a string-contents word
   (addr decodes as ASCII), from `_gen_cpp_generator_unit`. Erased Ex.op
   in the compiled cpp generator emitter; separate locus.
5. Singles: `AttributeError: path` x1, `TypeError: object is not
   iterable` x1, containers_23 unknown-declaration `rest` x1, three
   C++20-coroutine-symbol RuntimeError refusals differing from the
   reference's verdict.

**Disposition: this doc STAYS.** Closed this round: Priority-1 (a)(b)(c),
the emit_loops x13 build wall, BinOp left-drop, the refuse-pass family
(x104), tsolve segv family (x13 -> x3 cpp_async), subscriptable x29.
Still open: families 1-5 above (~190 DIFFERENT of 314), design-(1)
remainders, and the whole-document owner gate. Exact next steps, in
order: (a) the delegate-return unpack trace for family 2 (lldb on
`GimpleGen._lower_call` arms for a method-call print argument, read the
returned word per arm); (b) group-dispatch trace for family 3; (c) the
Ex.op erased-field trace for family 4 (cpp_async generator units);
(d) recount after each fix vs the 124/314 build7 baseline.

## Status 2026-12-20 (lane gir-r2), part 9: corpus 306/314 (305 identical + 1 refused)

sh26: flow_24 flipped (`max("abc", "abd")`: `for _ap in arg_pairs[1:]: ... _ap[1]` read an EMPTY second operand off the untyped loop element; every
`arg_pairs` loop in `_lnc_min_max_*` now takes a typed `_ap: list = arg_pairs[i]`). **Remaining 8:** classes_09 (382), classes_12 (123), funcs_22
(reference refuses, binary compiles), funcs_27 (67), funcs_34 (29), min_big_int_bitwise (809), params_20 (133), params_30 (625).
funcs_34 reduction (6 lines): `for_each([[1], []], lambda lst: print("len", len(lst)))` -- the lifted lambda emits ONLY `mojo_print(first_arg)` then
`return 0` (reference: `_t4 = mojo_cstr_or_int_str(len)`, separators, `\n`, `mojo_box_none()`). `emit_infra._gen_print` (breakpoint at its entry,
hit count 0 with `lldb breakpoint set -n mojo_backend_gimple_emit_infra__gen_print_62f3bc`) is NOT reached for the lambda body in the binary
although a plain `def show(lst): print("len", len(lst))` hits it, so the lambda's ExprStmt print takes a different statement-level route
(see `emit_calls` ~14507 `syn_body` and `emit_stmts` ~7886 `raw_name == 'print'`): find which path emits the first arg only.

## Status 2026-12-20 (lane gir-r2), part 8: corpus 305/314 (304 identical + 1 refused), 0 crashes

sh25 (`gir-artifacts/sh25`, `logs/probe25.log`); 292 -> 305, no regression. ONE systemic root cause moved 11-12 programs (the whole
generic-dispatch loop family funcs_04/07/32, params_11/14/19/22/27/28, min_none_print, flow_06 ...):
**`infra_infer.forwarded_param_names` flagged any parameter whose only uses are call arguments as a "forwarded tagged word", and a
call to the identity view `_as_str(x)` counted as such a call.** Every call site of such a helper then boxed its `str` argument
(`mojo_box_from_str`, seen in lldb at the `starred_slot_name(_as_str(_leaf))` call), and the callee read the box's tag byte `\x01` as its text
(`canon.leaf leaf=\x01`; the empty-type `()v` cast in gir-s4's hunk). Fix: `_is_identity_view_helper` -- identity views are not tagged-word
receivers. Python-side output is unchanged (the helpers do not occur in user programs).
Also landed: `types._elem_stored/_elem_type_of/_as_type` test `Type` through `type_spelling_of` (module-attribute `isinstance(v, gir_types.Type)`
is False self-hosted: every stored Type came back as the box pointer read as text, "Z("), and `list[str]` for the canon leaf lists.
**Debugging method that found it:** lldb `breakpoint set -f <file>.py -l <line>` on the generated binary (debug info maps back to the Python
source line), `thread step-in`, `frame variable` -- the boxing call (`mojo_box_from_str`) was visible in two steps after eight builds of guessing.
**Remaining 9 DIFFERENT:** classes_09 (382) / classes_12 (123) (repr-cluster statics; re-read T2 traces now `_elem_stored` is fixed),
flow_24 (5 lines), funcs_22 (reference REFUSES, binary compiles), funcs_27 (67), funcs_34 (29), min_big_int_bitwise (809),
params_20 (133), params_30 (625).

## Status 2026-12-20 (lane gir-r2), part 7: corpus 292/314 (291 identical + 1 refused), 0 crashes

sh23 (`gir-artifacts/sh23`, `logs/probe23.log`). Flipped vs sh20: classes_11, classes_25, params_33 (solver `_declare_struct` typed view + `none_is`
annotation), funcs_24, flow_30 (genexp kinds). sh21/sh22 REGRESSED to 278 with 11-16 rc=139 and the cause is the lesson of the round:
fixing a compiled-dead loop makes its body run for the first time, and that body then meets the untyped-word quirks for real.
 * `_classify`'s `for pname, kinds in slot.items()` was dead (zero iterations); as an index walk it crashed in `mojo_list_get_int` until
   `slot: dict` / `kinds0: set` were typed locals (replica `gir-artifacts/repro4/v.py` -> `w.py`, 2 min via `fire.py build`).
 * `_yield_kind`'s env arm: `len(v)` on a `str | tuple` word READS A char* AS A LIST (crash), `isinstance(v, str)` is False, but
   `isinstance(v, tuple)` IS reliable (replica `repro4/y.py`). Pattern: `isinstance(v, tuple)` first, any other truthy value is the str kind.
**Method that worked:** trace patches by three agents, ONE build, read the traces, fix from evidence; reproduce any suspect Python pattern in a
10-line replica built with `fire.py build x.py` (~2 min) BEFORE committing to a 50-minute self-host build.
**Remaining 22 DIFFERENT:** classes_09/12/28 (repr cluster; solver now knows methods so re-read their traces: `GIR_TRACE_T2=1`), flow_06,
funcs_04/07/32/34, params_11/14/19/22/27/28, min_none_print (generic-dispatch loop; gir-t1 canon fix landed in sh23, re-diff their FIRST hunk),
flow_19 (`forlist.kd plain_int` False in binary: who writes `gen._tuple_slot_types` for a list-of-tuples literal?), funcs_22 (reference
refuses, binary compiles: re-read `T3 classify`/`ambiguous` now that classify runs), funcs_27, params_20/30, min_big_int_bitwise, flow_24 (BAD-UTF8).

## Status 2026-12-19 (lane gir-r2), part 6: traces read from sh20 (corpus 287/314: 286 identical + 1 refused)

sh20 = part 5 + gir-t1/t2/t3 trace patches and their fixes (flipped flow_14, min_ptr_print). The traces then LOCATED four real compiled-only
defects, each fixed here without a rebuild (verify with sh21):
1. **gir-t1 canon block** (funcs_04 + ~11): `canon.leaf leaf=` was EMPTY although `n_leaf_names=1`: `_target_leaf_names(target: str)` was
   ANNOTATED `str` and is called with the boxed `var`, so the compiled param was a bare `char *` and `_as_str(target)` a no-op on the box
   pointer. Param is now unannotated. (General rule: never annotate a helper's param `str` when a call site passes an untyped/boxed word.)
2. **gir-t2 solver** (classes_09/11/12/25/28): the binary's `FIRE_TSOLVE_LEDGER` listed only `.main`; no `Cls.method` was ever declared.
   `summarize._declare_struct` read `.methods/.fields/.bases/.name` off an untyped handle (dynamic getattr words). Now a typed
   `N._as_structdef_node(node0)` view.
3. **gir-t3 coro classify** (funcs_22 refusal, funcs_27, params_33): `_classify()`'s `for pname, kinds in slot.items()` body ran ZERO times
   compiled (no `T3 classify` line at all). Converted to index walks like the container half below it.
4. **gir-t3 none_is** (params_33): `getattr(_fd, 'return_type', None)` came back empty (`none_is.ann ann=`); now a typed `FunctionDef` view.
5. **gir-t3 genexp kinds** (funcs_24/flow_30): `static_env.for` list-literal iterable (`ek=` empty) and `_yield_kind`'s IdentExpr arm
   (`resolve_gen_kind r0=i` with `env={c=p}`) both used `isinstance(<str|tuple>)` / `.get()` on boxed words; now membership + len + `_cm_as_str` tag.
**Still open after this round:** flow_19 (`forlist.kd`: binary `plain_int=False`, reference True: who writes `gen._tuple_slot_types` for a
list-of-tuples literal in the binary?), funcs_27 `_int64_may_hold_float` (probably fixed by 3), params_20/30 (surplus_pos fix did not flip),
flow_24 BAD-UTF8, min_big_int_bitwise, classes_28/12 later hunks, and the sibling `.items()` tuple-unpack loops elsewhere in coro.py/tsolve
(grep `for .*, .* in .*\.items()` in code the binary runs).

## Status 2026-12-19 (lane gir-r2), part 5: corpus 285/314 (284 identical + 1 refused)

Build `gir-artifacts/sh19` (gir-s4 + gir-s5 merged), probe `logs/probe19.log`. 283 -> **285**: flipped flow_33 (`_fl_pre_bind` as two
str dicts + `_fl_retype_if_moved`) and flow_35 (`_gmp_box_global_walk`).
**NOT flipped although predicted:** gir-s4's `_emit_word_copy`/`_emit_retype_init` rebind (real: `forwarded_param_names` flagged the
`str` params, so call sites double-boxed them) moved funcs_04 by only 2 lines (1244 -> 1242): its first hunk is the REFERENCE having
~40 more temps from the top of `run_all` (`_t3 = (int64_t)0`, a list temp, `void *` temp, ... the canonical-word block and
the per-arm length temps) that the binary never emits. gir-s5's classes_09/11/12/25/28 repr-cluster and overload-id fixes changed NOTHING
in those five diffs (382/421/123/546/1487 lines, identical sizes) -- they are not the cause or are not reached compiled.
`isidentifier()` was measured fine compiled (`fire.py build` of a 10-line program), so the canon-block guard is not that.
**Method learned:** hypotheses cannot be tested without a ~20 min build. Next round: put env-gated traces
(`GIR_TRACE_STUB`/`GIR_TRACE_OUT` style: append one line per decision to a file under gir-artifacts, remove after) at EVERY candidate
decision point of the group in ONE patch set, build once, read the trace, then fix. Remaining 29: classes_09/11/12/25/28 (repr cluster
statics), flow_06/funcs_04/07/32/34/params_11/14/19/22/27/28/min_none_print (generic-dispatch loop body missing arms/temps),
flow_19/params_33/min_big_int_bitwise (fw/int-fold evidence), funcs_24/flow_30 (genexp value return type), funcs_27, params_20/30,
min_ptr_print, flow_14, flow_24 (BAD-UTF8), funcs_22 (refusal).

## Status 2026-12-19 (lane gir-r2), part 4: corpus 283/314 (282 identical + 1 refused)

Build `gir-artifacts/sh18` (all of gir-s2 + gir-s3 merged), probe `logs/probe18.log`. 274 -> **283**.
Flipped: classes_04/07/29/30/32/36/38/39 (method scalar-obs `_ann_absent` in `_apply_method_scalar_obs`; phantom `""` field was
`_gmi_collect_self_assigns` in module_shared.py, NOT the collect-self-reads site), params_32, flow_09 family.
**gir-s2's second fix (emit_loops canon-words, `_canon_names`/`_canon_temps`) did NOT flip its predicted list** (funcs_04/07/32/34,
params_11/14/19/20/22/27/28/30, flow_06, min_none_print, min_ptr_print all still 1100-2300 lines): the first hunk of those is
something else; re-diff `sh18/probe/<prog>.ref` vs `.ci` from scratch and read the FIRST hunk only. Also not flipped: flow_33
(5 lines), flow_35 (21), funcs_22 (refusal), classes_09/11/12/25/28 (first hunks: extra `_mojo_dispatch_repr` /
`_mojo_at_int64_t` statics), funcs_24/flow_30 (`__mgco___genexp_0_value` return type), flow_19/params_33/min_big_int_bitwise
(temp decl types), flow_14, funcs_27, params_20, params_30, flow_24 (BAD-UTF8 output).
**31 DIFFERENT remain**, all rc=0. Method for the next round: for each, `diff .ref .ci | grep -v '#line' | head -30` (first hunk only),
group by first-hunk text, fix the shared root cause; no program needs a crash fix any more.

## Status 2026-12-19 (lane gir-r2), part 3: corpus 274/314 (273 identical + 1 refused); generator crashes gone

Build `gir-artifacts/sh17` (rc 0), probe `logs/probe17.log`. Progression this day: 124 -> 219 (build green) -> 264 (`_var_spelling`
for loop-target init `()0`) -> 270 (vkind sentinel, `ord` fold, retype-init `_as_str`, class-attr `_wf`) -> **274** (agent gir-s1:
unannotated-param annotations via `_cm_as_str` in coro `_eligible` so generators stay on the stack-switch path; `_as_ex` in
`cpp_core._cpp_assign_line`; `_Scan._node` binds a starred unpack target).
Fixed: funcs_19/20/21 (identical), containers_23 (identical), strings_32, classes_08/18/19/20/40, flow_09 and ~30 loop-target programs.
**Still DIFFERENT (40):** funcs_22_gen_with_args (3475 lines: the reference REFUSES it, the binary now compiles it -- match the
refusal sentence in `classify`'s terms or make both compile); the agent gir-h1 phantom-field fix (`_gmi_collect_self_reads`) is
landed but did NOT shrink classes_04/36/38/39 (still 18/36/18/18 lines) -- its prediction was wrong, re-diff those four from
`sh17/probe` first; flow_33 (d5, `_shadow3_item = _shadow1_item` retype init still missing: not `_as_str` of the compare, find
which branch of `_gfl_declare_target_name` mints the shadow); flow_35 (`NOTHING is None` -> box compare, ref uses
`mojo_word_is_none`), params_32 (implicit `return None` epilogue dropped), flow_14, classes_30 (`label` param `int64_t`);
and the large (>400-line) programs, almost all one shared first hunk -- diff `.ref` vs `.ci` of classes_07 first.

## Status 2026-12-19 (lane gir-r2), part 2: the self-host build is GREEN again; corpus 219/314 (was 124/314)

**Result (build `gir-artifacts/sh14`, rc 0, peak 18.2 GB; `probe sh14 corpus pydiff:314`):** 218 identical + 1 refused = 219 of
314; 95 DIFFERENT (90 rc=0 text diffs, 3 SIGSEGV rc=139 = generator programs funcs_19/20/22, 2 rc=1 = containers_23 star-unpack
`head, *rest` and funcs_21). Probe log: `gir-artifacts/logs/probe14.log`.

**Three fixes landed this round (the whole red was gcc, not the compiler logic):**
1. `emit_funcs.py` (`_gen_struct_method`): `_home_struct_method_sigs[mangled] = (ret, list(param_ctypes_only))`, a COPY. The tuple
   held the same list object other passes refine in place, so by the time an importer (`funcs_shared`, `emit_loops`) read it
   `FunctionDef *` had become `int64_t` and `module_gen` emitted the `_MOJO_STUB_..ParamFlow_use_ok` extern with the wrong
   spelling (found with a 3-line trace at the stub emitter + the publish site; a cold-cache build proved it was not a stale
   module cache).
2. `module_gen.py` (~11313, the signature pre-registration loop): a `*args`/`**kwargs` method's MODULE-QUALIFIED key is now
   `_signature_ctypes(...)` (same as the bare key), not per-parameter `_param_ctype`, which typed the star slots `int64_t`.
   That was 8 `-Wint-conversion` errors at `self.invoke(f, *a, **kw)` / `self.invoke(f, x)`.
3. `myinterpreter.py`: `_bind_bracket_comptime(self, obj, attrs: list)`: its caller (compiled before the definition) passed an
   untyped `getattr` word; the annotation registers `MojoList *` up front. The general form (a method whose param type is only
   inferred AFTER an earlier caller is lowered keeps the stale word in the qualified `func_param_types` key unless the method is
   overloaded or in-TU, `module_gen.py` ~21429) is still open; it is why this needed a source annotation.
The `29b3a817b` preamble hack (`module_gen.py` ~31237 `use_ok` extern/typedefs) is now redundant; delete it in a round that
rebuilds (removal needs a ~20 min build to prove, so it was left).

**Tooling:** `SELFHOST_PROBE_KEEP=1` + `FIRE_KEEP_BUILD_SCRATCH=1` keep a failed build's `fire.ci`. A gcc failure log lists EVERY
error: tally with `grep " error: " log | sed 's/.*error: //' | sort | uniq -c` (grepping one error text hid 9 others for 6 builds).
`GMOJO_HOME=<dir>` gives a cold cache for a build without touching `~/.gmojo`.

**Next (in order):** (a) the ~90 rc=0 text DIFFs (temp renumbering; delegate-return Unpack x5; `AttributeError: group` x6);
(b) the 3 SIGSEGVs and the 2 rc=1; (c) delete the `29b3a817b` preamble hack and rebuild.

## Status 2026-12-19 (lane gir-r2): master's self-host build is RED on ONE prototype conflict; root cause narrowed, plan below

**Measured (sole gb30 build, `tools/selfhost_probe.py build`, rc1, peak 16-17 GB, three times identically):**
gcc `conflicting types for 'mojo_middle_coro__ParamFlow_use_ok'` -- `_Bool(_ParamFlow *, int64_t, char *, MojoSet *)`
against `_Bool(_ParamFlow *, FunctionDef *, char *, MojoSet *)`. Nothing else is red.

**Where the declarations come from** (kept scratch: `gir-artifacts/sh5/work/.fire.build/fire.ci`, or rebuild with the
two new switches below):
- line 46, 14788, ... and the real definition/prototype (607943, 565255): `FunctionDef *` (correct; `fd: N.FunctionDef`).
- line 46 is ALSO the one-function hack `module_gen.py` ~31237-31240 (a preamble `typedef struct FunctionDef` +
  `extern _Bool mojo_middle_coro__ParamFlow_use_ok (...)`), added by 29b3a817b; a second hack pre-seeded
  `gen.func_param_types['mojo_middle_coro__ParamFlow_use_ok']` in `gimple_codegen.py` (REMOVED this round, build unchanged).
- line 13780 is the offender: a `#ifndef _MOJO_STUB_mojo_middle_coro__ParamFlow_use_ok` block declaring
  `extern _Bool ... (_ParamFlow *, int64_t, char *, MojoSet *)`. It sits in a long run of stubs for the methods of
  structs of OTHER compiled modules (`mojo_tsolve_Solution_*`, `mojo_middle_coro__ParamFlow_*`), so it is the
  imported-struct-method extern emitter, not `_lsmc_autostub` (that one emits weak `(...)` definitions) and not
  the `std`-only block in `emit_infra.register_imported_symbol`. Its sibling `ParamFlow_source_ok` (same annotation
  `fd: N.FunctionDef`) is spelled correctly (`FunctionDef *`); `use_ok` and `passed_from_source` are not.
- `coro.py` alone (`fire.py --dump-full mojo/middle/coro.py`, `gir-artifacts/dump1/coro.ci`) has NO such stub, and a
  small two-module repro (`gir-artifacts/repro1`) does not reproduce it: the stub only appears in the whole-compiler closure.

**Fixed this round (landed with this entry):**
- `funcs_shared._upgrade_home_struct_params` resolves a dotted annotation (`fd: N.FunctionDef`) through the home module's
  own `import fire_compiler as N` (new `_dotted_home_struct_names`), and treats a `void *` importer spelling like the word.
- `tools/selfhost_probe.py build`: `SELFHOST_PROBE_KEEP=1` puts the work dir at `<out_dir>/work`, kept.
  `fire.py`: `FIRE_KEEP_BUILD_SCRATCH=1` keeps `build_executable`'s `.<stem>.build/` (a failed gcc step now leaves `fire.ci`).
  Use both with an `<out_dir>` under `../gir-artifacts` (not `/tmp`: cleared daily).

**Plan (next AI), in order:**
1. Find the emitter of that stub run: search the preamble stub emitters that print `extern {ret} {sym} ({params});` under
   `#ifndef _MOJO_STUB_{sym}` for struct METHODS (`module_gen.py` near the `_util_pairs`/`_gmh_guarded_stub` code ~16630-16660
   and ~31539, `module_gen.py:9462` `stub_guard`, `emit_infra.py:2127/2391`). Add a one-off `traceback.print_stack()` when the
   emitted text contains `ParamFlow_use_ok`, rebuild with the keep switches, read the stack.
2. The param types it prints come from `func_param_types[...]` at emission time; for `use_ok` that list is
   `[_ParamFlow *, int64_t, char *, MojoSet *]` while `source_ok`'s is correct. Find what overwrote `use_ok`'s entry
   (`_inferred_param_types` / call-site refinement ignoring the annotation, or registration order) and make the stub emitter
   take the DEFINER's recorded signature (`_emitted_sym_sigs`, as `module_gen.py` ~9440-9462 does for definitions) so
   stub and definition agree by construction.
3. Delete BOTH hacks (the `module_gen.py` preamble `use_ok` extern/typedefs from 29b3a817b) once the build is green;
   the `FunctionDef` typedef may still be needed by the preamble, keep only what a probe proves necessary.
4. Rebuild (`SELFHOST_PROBE_KEEP=1 FIRE_KEEP_BUILD_SCRATCH=1 python3 tools/memslot.py --gb 30 --minutes 240 -- python3
   tools/selfhost_probe.py build <abs out_dir>`), then `probe <dir> corpus pydiff:N` and record the count against 124/314.

## Status 2026-12-19 (lane gir-s1): the generator SIGSEGV / rc=1 family traced to three compiled-word bugs; fixes landed, NOT build-verified

Binary used: `gir-artifacts/sh15/mojo_selfhost` (it DOES carry line info: `lldb ... -n mojo_middle_coro__eligible_c92788`
works, names are the nm name minus one leading `_`; `frame variable` shows locals but most are optimised out).

**Root cause 1 (funcs_19/20/22 SIGSEGV, funcs_21 rc=1): every generator with an UNANNOTATED parameter was refused by
`coro._eligible`, which sent it to the C++20 companion path.** Measured with lldb: `thread step-out` of
`mojo_middle_coro__eligible_c92788` returned the tuple `(False, "param 'limit' type 0 (v0 scalar-only)")`.
In `_eligible`, `for pname, pann in params:` types `pann` as `int64_t`, so `pann is not None` is constant-true and
the absent annotation (word 0) was tested as `0 not in _SCALARISH`. The reference stack-switches such a generator (a
`.ci` with `__mgco_*`, no companion); the binary instead ran `_gen_cpp_generator_unit` (crash, root cause 2) or, for
funcs_21, hit `_refuse_dropped_companion` where the reference compiles. Smallest repro (a2): `def evens(limit): for i in
range(limit): yield i`. Fix (coro.py): read the annotation as `_ps = _cm_as_str(pann)` and test `_ps and _ps not in
_SCALARISH` in `_eligible` (both the scalar-only loop and the classmethod loop), in `_eligible_async_common`, and
in `_scan_callsite_param_kinds._unannotated` (`pann is None or pann == ''` compared the word with a literal; it now
answers `not _ps`, so compiled call-site kind inference sees unannotated params as Python does). Observable check:
a2/funcs_19/20/21 produce a `.ci` byte-identical to the reference; funcs_21 stops printing "cannot compile this
program to a single .ci".

**Root cause 2 (the cpp_async SIGSEGV itself, lead "Ex.op erased" was wrong -- it is not `.op`):**
`cpp_core._cpp_assign_line` did `i.rhs = ex_text(rhs) if isinstance(rhs, str) else rhs`. `lhs`/`rhs` are untyped
words compiled, `isinstance(rhs, str)` is false, so the raw `char *` ("mojo_list_new()") was stored in an `Ex`
field; `Instr.show` -> `Ex.show(self=<char*>)` -> `mojo_cstr_cmp` on string bytes (lldb: `Ex_show` self
`"mojo_list_new()"`, x20 = ASCII "t_new)("). Fix: both sides go through the existing `_as_ex` helper (tests
`isinstance(v, Ex)`, the established pattern); same for `_coawait_ex`. Also needed for funcs_22, whose reference
verdict is the companion refusal RuntimeError: the unit must still be generated before the refusal. Suspect, not
changed: `cpp_core.py` ~12769 `tname = t if isinstance(t, str) else ...` (same shape; `s.targets` elements).
Observable: funcs_22 exits 1 with the same "cannot compile this program to a single .ci" text as the reference.

**Root cause 3 (containers_23 rc=1): not a self-host bug.** `unknown_decl_check` rejected `head, *rest = xs` in the
PYTHON reference too (`UnaryOp('*', IdentExpr)` target: the generic walk does not carry `binding` into `operand`), the two
differed only in the error rendering. Fixed in `unknown_decl_check._Scan._node` (bind the operand of a binding `*`);
the reference now compiles the program, so the probe will compare real output. Needs the recount to see whether the
compiled star-unpack lowering matches.

**Verified (no build):** `compile_stdlib.py` `FAILED: 0 (0 expected, 0 unexpected)`; `build_stdlib_dylib.py` 0 skips;
test_unknown_decl_check.py and test_gimple_generator_runner*.py (see commit message). **Next:** one self-host build,
then `probe <dir> corpus pydiff:314`; expect funcs_19/20/21 identical, funcs_22 refused-identical, containers_23
either identical or a new, real diff. If the `_unannotated` change shifts counts, it is the only one with behavioural
reach beyond these programs (call-site kinds now actually populate compiled).
||||||| 323802925


## Status 2026-12-19 (lane gir-h1): probe divergences, first root cause landed (classes_04/36/38/39)

**Landed (module_gen.py `_gmi_collect_self_reads`, ~4913):** the None test is now on the helper's own answer
(`_sm = _gmi_self_member(node)`; `if _sm is None: continue`), and the name is bound as a str AFTER it
(`fn = _as_str(_sm)`). Python semantics are unchanged.

**Root cause.** `_gmi_self_member` (mojo/middle/module_shared.py:1865) answers `str` for `self.<m>` and `None` for every
other MemberExpr (`self.entries.append`, `Widget.created`, `self.stock.get`). The collector bound the result straight to
`fn`, which the compiled path typed as an int word, so `fn is not None` lowered to
`mojo_box_word(fn) != mojo_box_word(mojo_box_none())` (the int-word arm of `_lower_binary_tail`, emit_exprs.py ~9620-9680).
The erased 0 compares "not None", so the NULL key went into `found` and `_reads`, and the minted field came out named `""`:
the phantom `int64_t ;` + `__mojo_present` member, its getattr/setattr/fieldnames lines. Evidence:
`gir-artifacts/sh15/gmi_reads_selfhost.c` (bb_18-bb_25, the `_t69`/`_t70`/`_t71` box compare) vs
`gmi_reads_ref.c`. The reference C carries the same lowering, so the bug is in the emitted semantics of this
function, and the fix is at the source.

**Expected to clear** (diffs were entirely phantom-field lines): classes_04, classes_36, classes_38, classes_39.
This is a prediction, not a measurement: no self-host build was run (owner's call). The owner's probe recount
is the confirmation.

**Not explained:** why only 5 probe programs mint the `""` field (classes_04/30/36/38/39). classes_11 has the same
`self.items.append(...)` shape and no phantom. The NULL key reaches `found` for every such class, so the filter after
it (`already`, `_class_attrs`, `_inh_method_names`, struct_field_types) decides, and I did not trace that filter.

**Verification:** `compile_stdlib.py`: `FAILED: 0 (0 expected, 0 unexpected)`. `build_stdlib_dylib.py` cannot run on
this machine: it dies in the runtime unit `runtime/fire_cuda.c` (`cuda.h` absent) before any stdlib module compiles,
so the `skip` count was NOT measured (0 printed only because no module ran). `test_gimple.py`: see the final line below.

**Not fixed, with what was found (each still an open root cause):**
- **flow_35 (real output divergence).** `NOTHING is None` on a module global `NOTHING = None`: ref
  `_t38 = mojo_word_is_none(_t36); _t39 = _t38 != 0`, ci `_t38 = mojo_box_word(_t37); _t39 = _t36 == _t38`. The ci form
  answers False for the None box, so the probe prints False where CPython prints True. The global read
  `_t36 = _root_globals.NOTHING` is identical in both, so the difference is a compile-time flag on the read temp that
  the ref path sets and the ci path does not (`_word_may_be_box` / `_maybe_none` / `_mixed_none` in the decision
  at emit_exprs.py ~9440-9680). No module-global None registry turned up (grep for `global_none` is empty), so the
  flag must come from the generic word tables. Next: trace which flag the ref answers for `_t36` (instrument the ref
  path, not the binary).
- **params_32 (`only_some` fall-off).** ci drops the implicit `return None` epilogue. Emit side: emit_funcs.py ~7554
  requires `_nid(node.body) in gen._mixed_return_bodies`. Classifier side: module_gen.py ~21938 adds it only when
  `_has_scalar` holds, and `_arm_is_scalar` (module_gen.py ~21723) must accept `n * 10`. The call site also differs:
  ref `mojo_repr_boxed`, ci `mojo_cstr_or_int_str`, so ci classifies the return slot as str-or-int, not mixed.
  Not traced beyond that.
- **flow_14 (try/else).** `result = n * 2` after `n = int(text)` in a try body: ref `mojo_mul_word(n, _t50)`, ci
  `n * _t50` then `mojo_box_int`. The ref treats `n` as an untyped word and ci infers int64. Output is the same for
  these inputs, so this is text divergence only. Not traced.
- **classes_30 (not on the list).** Its phantom lines match the classes_04 family, but it also has a param typing
  difference: ci `Report_add (Report *, int64_t, int64_t)`, ref `(Report *, char *, int64_t)`, for `r.add("", 0)`.
  Not traced.
**test_gimple.py (final, this tree):** `Results: 539 passed, 0 failed` (log: gir-artifacts/sh15/h1_test_gimple.log).

## Status 2026-12-19 (lane gir-s2): two compiled-word root causes for the big family; fixes landed, NOT build-verified

Method: shrank classes_07 with `gir-artifacts/s2/run.sh <name>` (ref and binary run in SEPARATE dirs: running both on one
`.ci` path lets the second overwrite the first and shows a false "identical"; a `.ci` also embeds the directory name in closure
symbols, so compare in same-named dirs). `GMH_PARAM_CHAIN=<Struct_method>:<param>` on both sides localised the first one.

**Root cause A (classes_07, 11?, 29, 32, and anything whose first hunk is an unannotated METHOD param typed `int64_t` where the
reference says `char *`/`double`):** minimal repro `class P: def render(self, text): return text` + `p.render("hi")`; ref
`PARAM-CHAIN P_render.text inferred='char *'`, binary `inferred=None`. `_apply_method_scalar_obs` (module_gen.py, "respect
explicit annotation") built `ann` with `if _at is not None:`; compiled, an absent annotation is the word 0 and `0 is not None` is
true, so EVERY method param read as annotated and every call-site `char *`/`double` observation was skipped. Fix: `if not
_ann_absent(_at)` (the rule `_gmp_scalar_params_from_observations` already uses).

**Root cause B (funcs_04/07/32/34, params_11/19/22/27/28, flow_06, min_none_print ... the "temps shifted, `_t3 = (int64_t)0` and
the post-loop `_t != 0` copy block missing" family):** minimal repro `def run_all(values): out=[]; for v in values: out.append(v)`.
The generic-dispatch loop (`_gen_for_iter`, int-word iterable) mints one canonical post-loop word per target leaf. Compiled it
minted none: the block was guarded by `isinstance(var, str)` with `var = node.target` an untyped word (the runtime
`mojo_isinstance_p(word, 4)` answers False for a bare `char *`; a single-module compile of emit_loops.py shows exactly
`mojo_isinstance_p (_t, 4)`), and the consumers walked `{leaf: temp}` with `for var, canon in canons.items()` (tuple-unpack
slots box). Fix (emit_loops.py): guard dropped (the other `for_target_names(var)` sites in the function are unguarded; Python
differs only for a non-str target node, which now also gets canonical words), the dict replaced by two parallel lists
(`_canon_names`/`_canon_temps`) read by index, `_emit_canon_copies(gen, names, temps, ran_len)` updated at all 7 call sites.

Python reference output is byte-identical on all 314 probe programs (compared with the sh17 `.ref`s, directory names
normalised; one ordering difference in funcs_34's `_funcptr_` statics is unrelated to these edits - it also varies with the
directory name). `compile_stdlib.py` FAILED: 0 (0 expected, 0 unexpected); `build_stdlib_dylib.py` 0 skips; suite
`method-none-default-boxed reg-codegen-enumerate-unpack-shadow-store-cast itcursor-cursor-for tuple-enumerate-var-refinement`
pass (gimple/gimplerunner/linked-list-iteration are DISABLED by their own docs).

**Expected to flip after the next self-host build:** root cause A: classes_07, classes_29, classes_32 (the `Basket_add` /
`QueryBuilder_where` `char *` params), plausibly classes_11/12/25/30. Root cause B: funcs_04, 07, 32, 34, params_11, 14, 19, 20,
22, 27, 28, 30, flow_06, min_none_print, min_ptr_print. Not covered / unknown: classes_09 and classes_28 (extra
`_mojo_dispatch_repr` / `_mojo_at_int64_t` statics: a different first hunk), funcs_24 and flow_30 (`__mgco___genexp_0_value`
return type), flow_19, params_33, min_big_int_bitwise (temp decl types, not diagnosed). Other `x is None` on annotation slots
remain in `mojo/middle/coro.py` (4728 `pa is not None`, 9732/9742/9928/9931 `_pa2 is None`) - same word-0 hazard, left alone
because they decide generator eligibility and would change which generators stack-switch.
||||||| 6c765c233


## Status 2026-12-19 (lane gir-s3): probe divergences, second root-cause round (code landed, NOT build-verified)

Evidence: `gir-artifacts/sh17/probe/*.ref|.ci` (binary built 19:36, AFTER da8ecfbae, so the gir-h1 fix was in it and was
not the cause). Reduction harness: `gir-artifacts/s3/cmp.sh prog.mojo` (ref vs `sh17/mojo_selfhost`, each run seconds).
Method note: a pattern's COMPILED behaviour can be tested without a self-host build: `python3 fire.py build t.mojo -o t.bin`
(~2 min, link-mode cuda.h warning is harmless) compiles a probe program with the same codegen the compiler's own source
goes through. Used to rule out `{p[0] for p in params}` + `x.name in names`, `for a, b, c in list_of_tuples` +
`d.get(a, {}).get(k)`, `D.get(getattr(fn, 'name', None))` and the `_classify` set algebra: all behave as in Python, so those
are NOT the quirk in funcs_22 / classes_30 (see Unknown below).

**Landed (all Python-semantics-neutral):**
- classes_04/36/38/39 (+ classes_30's phantom lines): the real remaining phantom `""` field source was NOT `_gmi_collect_self_reads`
  but `_gmi_collect_self_assigns` (module_shared.py ~1764-1772): the `MultiAssignStmt` and `AugAssignStmt` arms did
  `fn = _gmi_self_member(x); if fn is not None`, so `n += 1`, `Widget.created += 1`, `self.stock[name] -= qty` (target not
  `self.<m>`) minted `found[""] = 'int64_t'`. Reduction: a method with a local `n += 1` (`f.mojo`) reproduces the `int64_t ;`
  phantom exactly. Fixed with the None-test-on-the-helper-answer pattern. Same shape guarded at module_gen.py ~13121/13133
  (`_gmi_self_member(..) == field` -> `_as_str` both sides, None checked first). Expected to flip: classes_04, 36, 38, 39 (all
  their diff lines are the phantom), classes_30's phantom lines (its `label` line remains, see below).
- flow_33 (`_shadow3_item = _shadow1_item;`): emit_loops.py `_gen_for_list` built `_fl_pre_bind` under `if var in gen.var_types`
  (bare param, address-compared compiled) while the sibling `_gfd_pre_bind` already used `_as_str(var)`; the binding was never
  recorded so `elif _as_str(var) in _fl_pre_bind` was never entered and `_emit_retype_init` never called (fresh-slot branch,
  which uses `set(gen.var_types)`, worked). Now `_as_str(var) in gen.var_types`; the tuple-target `for _lk in (a, b)` rows
  (boxed tuple-literal slots) also go through `_as_str` (both list and dict variants). Reduction `h.mojo` (2 loops over the same
  list) reproduced it; ref calls `_emit_retype_init(_shadow3_item, int64_t, _shadow1_item, int64_t)`. Expected: flow_33.
- flow_35: two coupled facts. (a) module_gen.py `_gmp_seed_box_global_names` never seeded `NOTHING`: candidates were a list of
  `(name, rhs)` tuples read back as boxed words (`_cand[0]` missed `_seeded`/`_global_var_types`), `_gt` came from
  `.get(_n, '') or ''`. Now parallel lists, `_as_str` names, membership+index. (b) `_gmp_may_be_none_box_rhs` /
  `..._subscript` used `_rhs_by_name.get(..)` + `is not None` (miss = truthy box): membership+index. Symptoms in the probe:
  toplevel store `_t15 = mojo_box_word(_t14)` (double-boxed, emit_stmts.py ~2487 `_box_global_dest and _word_bind_box`) and the
  read compared boxes instead of `mojo_word_is_none` (emit_exprs.py ~1471 reads `_box_global_names`). Expected: flow_35 (the
  `int` vs `int64_t` temp-type line `_t38` in the probe diff is the same call and should go with it; if it persists the
  `_dis_none`/`_pis_none` `gen._call_expr('int', ...)` result type is being re-spelled int64_t compiled -- look there next).
- params_32 (`only_some` epilogue): mini `l.mojo` (`return n * 10`) reproduces, `return 10` and `return n` do not, so the break
  is the `BinaryOp` arm of `value_class_of` (emit_infra.py): `_op in _PV_SCALAR_BINOPS`, a module-level ALIAS of
  `infra_infer.SCALAR_ARITH_OPS` (imported frozenset global). Replaced by `infra_infer.is_scalar_arith_op(op)` (literal
  comparison chain), the same for the sibling use in `_mixed_scalar_binding_kind` and `arith_expr_kind`; recursive class
  results bound to `str` names before comparing. Expected: params_32 (the `mojo_repr_boxed` / `_t5 = mojo_box_none()` lines).
  Moderate confidence: the alias read is the only untyped-global in that arm; if it persists, `param_value_class` for `n` is next.

**Not closed (exact state):**
- funcs_22 (reference refuses, binary compiles): reproduced as `q3.mojo` (`def g(x): yield x` with `g(1)` and `g("a")`).
  In the reference the refusal is `coro._eligible` -> `_ambiguous_yielded_params` (`ok=False`, "yields ['x'], whose call sites do
  not all pass the same statically-known type"), which then lets `_refuse_dropped_companion` print the probe's sentence. The binary
  takes the stack-switch path (`__mgco_g_start(int64_t)`), so `_CALLSITE_PARAM_CONFLICTS['g']` is empty or the yield walk finds
  nothing. Defensive edits landed in coro.py: table reads by membership+index on `_cm_as_str(fn.name)`, `names` built by an index
  loop, `ident.name`/`it.name` through `_cm_as_str`. They are not proven (the compiled-pattern tests above all behaved);
  the decisive next measurement is a `GMH`-style print of `_CALLSITE_PARAM_CONFLICTS` and `seen` after `_classify()` in the
  binary (or `selfhost_probe.py chain`-style env trace) on `q3.mojo`: empty `seen` = the call-site scan (`_visit_call`/`_argkind`
  of a StringLiteral vs IntLiteral) is the broken stage; non-empty `seen` with empty conflicts = `_classify`.
- classes_30 (`Report_add(Report *, int64_t, ...)` for `r.add("food", 25)`): reduced to `v.mojo` (unannotated method param, one
  string-literal call on a local struct). The path is module_gen.py Pass 1.3e `_collect_method_scalar_obs` (~26183): the
  receiver is resolved through `self._inferred_var_types.get(caller_name, {}).get(recv.name)` with `caller_name` a tuple-unpack
  loop target of `_method_caller_bodies`, then `isinstance(t, str)`; for a LOCAL receiver (`r = Report()` in main) the lookup
  misses compiled, so `rstruct` stays None and no observation is recorded (`self.method()` forwarding is unaffected). Plan: iterate
  `_method_caller_bodies` by index, `caller_name = _as_str(_b[0])`, and replace the `.get(..., {}).get(..)` chain by two
  membership tests; same for the twin loops at ~27588 and ~28510. Not applied because the three compiled-pattern tests
  (tuple unpack, `.get` chain, `isinstance(t, str)`) did not misbehave in isolation: the failing sub-expression is not yet
  isolated, so the edit would be a guess.
- flow_14 (`n * 2` native in the binary, `mojo_mul_word` in the reference, `result` box-stored): reduced to `w.mojo`. The binary
  takes `_lbt_word_arith_arm` (emit_exprs.py ~11510: `_fw_evidenced_operand(n)` and `_fw_fixed_width_evidence` both true)
  where the reference does not; `n` (`n = int(text)`) must not be fw. Suspects, in order: `v in gen._fw_temps` /
  `_fw_store_evidence` at the assign hook (emit_stmts.py ~3240: a stale or aliased `_fw_temps` entry makes `_fw_assign_seed`
  true and re-adds `n` to `_fw_locals`), `_fw_single_store_names`. Measure by printing `_fw_assign_seed` for `n` in the binary.
  Output is the same for these inputs; text-only divergence.

**Verification:** `compile_stdlib.py`: `PASSED: 610, FAILED: 0 (0 expected, 0 unexpected)`. `build_stdlib_dylib.py` cannot run here
(`runtime/fire_cuda.c` needs `cuda.h`; dies before any module), so the `skip` count was not measured. `test_gimple.py`: see the
final line: `Results: 539 passed, 0 failed`. No self-host build was started; the binary-side effects above are predictions.

## Status 2026-12-19, part 5 (gir-s4): empty-type temp / empty cast `()v` in the generic dispatch loop

Reproduced with the sh18 binary on a 7-line program (`def run_all(fn, values): out=[]; for v in values: out.append(fn(v))`,
caller `run_all(abs, [10, 20])`). The binary's output carries a type-less temp declaration (the "empty" type is the single
byte `\x01`, not a blank) and `_tN = ()v; _shadow1_v = _tN;` where the reference has `_tN = (int64_t)v; _shadow1_v = _tN;`.
12 of the 13 listed programs show it (funcs_04/07/32/34, params_11/14/19/22/27/28, min_none_print, flow_06; params_20 does
NOT -- its first hunk is a kwargs/varargs divergence, a separate cause).

Root cause (read off `sh18/work/.fire.build/fire.ci`, the reference compile of the compiler): every call to
`_emit_retype_init` / `_emit_word_copy` passes the `dst_type` / `src_type` string argument as
`_tN = mojo_box_from_str(x); _tM = (char *)_tN;` -- a BOX handed to a `char *` parameter. Mechanism:
`infra_infer.forwarded_param_names` flags a parameter that is only ever forwarded as a whole call argument to a callee
parameter in `_param_box_names`; `_elem_name(elem)` tests `isinstance(elem, Type)`, so `elem` is a kind-test (tagged)
parameter, and `dst_type`/`src_type` (only read as `_elem_name(dst_type)`) were flagged forwarded. Call sites therefore box the
argument, while the definition keeps the annotated `char *` slot. Inside, `_elem_name(box_from_str(<box>))` boxes the box a
second time and reads its tag byte `\x01` as the spelling: `dt` is garbage, so neither the word nor the float arm matches,
the pointer arm (`ends_in_star(st)`) does, and `gen._cast(dt, src)` spells `(\x01)v` with a `\x01` temp type. Verified by
running `forwarded_param_names` on the parsed function: before `{'dst_type','src_type'}` / `{'src_type'}`, after `set()`.
(`dst`/`src` were never flagged because both are rebound `dst = _as_str(dst)`, a non-argument reference that disqualifies.)

Fix (mojo/backend_gimple/emit_loops.py): `_emit_word_copy` and `_emit_retype_init` rebind `src_type`/`dst_type` to
`_elem_name(...)` first (same idiom as `dst = _as_str(dst)`), and replace `x or 'int64_t'` with an explicit emptiness test.
Python semantics unchanged; the reference dump of the 7-line program is byte-identical before/after.

Expected to flip: the first hunk of funcs_04, funcs_07, funcs_32, funcs_34, params_11, params_14, params_19, params_22,
params_27, params_28, min_none_print, flow_06 (and the type-less temp / `()` cast lines everywhere else). The canonical-word
block (`_canon_names`) is NOT involved: in the sh18 binary it still emitted nothing (no `_t3 = (int64_t)0` word, no post-loop
copy), a separate known item. Other hunks in those programs (e.g. the missing canonical words, the shorter arm bodies) may
remain; they need the next binary to be measured. Unknown: whether other `*_type`-style parameters elsewhere that are only
forwarded to `_elem_name` have the same latent box-as-`char *` mismatch (a scan `forwarded_param_names` over all
`str`-annotated free functions whose callee is `_elem_name` would list them).

**Verification:** `compile_stdlib.py`: `FAILED: 0 (0 expected, 0 unexpected)`. `build_stdlib_dylib.py` cannot run here
(`runtime/fire_cuda.c` needs `cuda.h`), so the `skip` count was not measured. `test_reg_dispatched_for_loop.py` and
`test_codegen_enumerate_unpack_shadow_store_cast.py` pass. No self-host build started.
||||||| d480c13ad


## Status 2026-12-19 (lane gir-s5): probe divergences round 3 (code landed, NOT build-verified)

Evidence `gir-artifacts/sh18/probe/*.ref|.ci` + binary `sh18/mojo_selfhost`. Reduction harness `gir-artifacts/s5/cmp.sh prog.mojo [n]`
(ref vs binary, each in its own directory). Every ref `.ci` was re-diffed against the old `.ref` after each edit (Python output unchanged).
Method note: `FIRE_TSOLVE_LEDGER=<file>` works in the BINARY too: it showed `adopted Q.get solver=dyn` in the reference and NO line in the
binary for classes_11, which separated "solver answer" from "backend decision" without a build.

**Landed (Python-semantics-neutral), each with the reduction that pinned it:**
- classes_09/12/28 (extra `_mojo_dispatch_repr*`/`_mojo_repr_list`/`_mojo_at_*` cluster): reduction `p/b.mojo` -- `def reset(self): return self.history`
  then `print(c.reset())`. Reference prints through `mojo_repr_list_ints`, binary through `_mojo_repr_list`, which keeps the whole repr
  cluster alive (`_repr_cluster_reachable`, itself proven correct compiled by a `fire.py build` of a replica). Cause: the element type of a
  method call result comes from `_quick_container_elem`'s `MemberExpr` arm (emit_infra.py): `gen.struct_field_types[_pst].get(m)` and
  `gen._field_elem_types.get(_pst, {}).get(m)` chains on untyped words. Now membership-then-index on typed locals. A free function
  returning a list was already fine, a method returning `self.<list field>` was not.
- classes_11/25 (`Queue_dequeue` `char *` vs `int64_t`): the S3 solver `dyn` -> erased-word decision for METHODS never ran compiled.
  `module_gen._gmp_collect_boxed_return_names` guarded it with `not _moids_e[_mi]` (and the imported-struct twin `not _hoids[_mi]`),
  `emit_funcs._gen_struct_method` with `if not overload_id`: the overload id is `''`, whose non-null address made every method look
  overloaded. New `module_gen._no_overload_id()` (typed `len(...) == 0`), `len(_as_str(overload_id)) == 0` at the definer.
  Free-function twin `p/d.mojo` was already identical, which is what located it.
- flow_19 (tuple-target `for a, b in pairs`: ref emits the per-element kind-dispatch `mojo_unpack_target_word`/`mojo_is_registered_list`
  chain, binary does not): `_kind_dispatch_kd` needs `_tuple_boxed_slots`; two of its inputs read the tuple-slot table by
  `.get(...)`: `loops_shared._tuple_slot_types_plain_int` (`_sts is None`) and `emit_loops._fl_no_slot_record`
  (`.get(it_val) is None`). Both now membership + indexed read. NOT proven the cause (the first hunk is consistent with it; see below).
- flow_33 (`_shadow3_item = _shadow1_item;`): s3's `_as_str(var) in gen.var_types` fix was in sh18 and did NOT flip it, so the
  remaining suspect is the `(cname, ctype)` TUPLE stored in the `_fl_pre_bind` dict and unpacked `_pre_cn, _pre_ct = ...` (boxed slots,
  then `_as_str(cname) != _pre_cn`). `_fl_pre_bind` is now a presence dict beside two str->str dicts and the five retype sites go
  through one helper `_fl_retype_if_moved` (typed `str` locals, one `!=`).
- flow_35 (`NOTHING = None` not a box global): `_gmp_seed_box_global_names` collected candidates with two NESTED closures (`_record`,
  recursive `_walk`) capturing lists/dict and a `None` gate sentinel; s3's parallel-list rewrite left that in place and the probe still
  differed. Now module-level `_gmp_box_global_walk`/`_gmp_box_global_record` with every table an argument and a `gated: bool`.
- funcs_24/flow_30 (`__mgco___genexp_0_value` `char *` vs `int64_t`): `coro._iter_elem_kind` -- (a) `k = _argkind(...)` is a
  `str | tuple | None` union, `k == 'p'` is an address compare compiled (and `isinstance(k[1], (str, tuple))` reads a boxed tuple slot):
  a string-literal iterable now answers `'p'` before the union is touched; the `('list', k)` element is tested by truthiness.

**Not closed, exact state and next measurement (no build was allowed):**
- params_33 / flow_14 / funcs_27 / min_big_int_bitwise (temp types, `_Bool` folds, `mojo_float_arith_select`): all four are the
  fw-evidence / call-site-evidence tables (`_fw_evidenced_operand`, `_int64_may_hold_float`). params_33: reference folds
  `get_count(2) is not None` to `(_Bool)1` because `_const_int_fold_text(gen, <call node>)` succeeds through the comptime call hook
  (`emit_infra._comptime_call_probe` evaluates `get_count`'s body); the binary takes the generic word compare. First step: a `fire.py build`
  replica of `comptime_eval.eval_const_int_flagged` over a user-function call, then read `_comptime_call_probe`. funcs_27: the reference
  records `start` in `_int64_may_hold_float` (call sites `total(10)` and `total(0.5, 1, 2)`), the binary does not: look at
  `_gmp_scalar_params_from_observations` (`'double' in types` on a set of runtime strings; `_as_set(pmap[pname])`) and at how the
  `_scalar_obs` rows are produced for a function with `*nums`.
- funcs_22 (reference refuses, binary compiles): untouched; `_ambiguous_yielded_params` and `_classify` already use membership. New
  suspect found while reading: `coro._argkind` starts `k = _literal_kind(expr); if isinstance(k, (str, tuple))` -- the same
  isinstance-on-untyped-word shape as the fixed `_iter_elem_kind`; if it is false compiled every literal call-site arg becomes a hole
  and the two call sites of `g(1)`/`g("a")` are not seen as `{'i','p'}`. Replace by `if k is not None`-free truthiness (`if k: return k`).
- classes_30, params_20/30, min_ptr_print, flow_24 (BAD-UTF8): not examined.

## Status 2026-12-19 (lane gir-t1): TRACE PATCH `GIR_TRACE_T1` for the funcs_04 family (canonical-word block of the generic-dispatch loop) + likely fix

Family: funcs_04/07/32/34, params_11/14/19/22/27/28, min_none_print, flow_06. Reduction: the 8-line `run_all(abs, [10, -20])` program.
Reading the probe pair: the binary's `run_all` has the SAME seven arms (`mojo_file_lines` + 6 `mojo_*_len`) as the reference, and lacks exactly
the canonical-word block: `_t3 = (int64_t)0` before the file arm and, after every arm, the `if (len != 0) canon = v` copy (reference 102 vs
binary 73 `goto`/len/zero lines; 143 vs 127 temps). So the arms are NOT missing: `_canon_names` is empty (or `ran_len` is falsy) in the binary.
Reference trace (fire.py, for comparison; this is what the binary must print, 6 copy blocks):
`canon.entry var=v len_var=1 isinstance_str=True n_for_target_names=1 n_leaf_names=1`, `canon.leaf leaf=v isidentifier=True in_var_types=False`,
`canon.minted leaf=v temp=_t3 n_names=1`, `arm.file.guard used_as_object=False n_canon=1`, `copies.entry n_names=1 n_temps=1 ran_len=_t10
ran_len_is_none=False`, `copies.leaf ... same=False` (x7 arms), `canon.post n_canon=1`.

**Likely fix shipped (no env gate):** `for_target_names(var)` is `isinstance(target, str)`-first; `var = node.target` is a boxed field read, and compiled
`isinstance(untyped_word, str)` is False, so the string arm is skipped and it returns `[]` -> no leaf, no canonical word, every `_emit_canon_copies` returns
at `len(canon_names) == 0`. (The earlier "drop `isinstance(var, str)`" fix removed the guard at the CALLER only; the callee has its own.) New
`emit_loops._target_leaf_names(target: str)` restates the string arm with `_as_str`, `len`, `target_slots` only (no isinstance, no `None`
sentinel such as `_target_group_inner`'s `str | None`) and the canon block iterates it. CPython output byte-identical (`p.ci` before/after `cmp`).
Proven/refuted by `canon.entry`: `n_for_target_names=0 n_leaf_names=1` and `isinstance_str=False` => hypothesis H1 (callee isinstance) confirmed and fixed.

**Trace lines** (all `GIR_TRACE_T1=1`, output appended to `$GIR_TRACE_OUT` or stderr; each marked `# TEMP-TRACE`; helper `_t1_trace` in
`mojo/backend_gimple/emit_loops.py`, remove with `grep -n TEMP-TRACE`). Binary must print exactly the reference sequence above.
- `T1 canon.entry` (emit_loops.py, start of the canonical-word block in `_gen_for_iter`): `var` text, `len_var` (0 => the word is not a readable str:
  H0 `node.target` unreadable), `isinstance_str` (False => H1), `n_for_target_names` (0 while `n_leaf_names` 1 => H1 confirmed; both 0 => `target_slots` /
  `.strip()` / `[0]` indexing of a runtime str is broken compiled, H2). If NO `T1 canon.entry` line appears at all for run_all, the whole
  `is_int_word_or_voidp(it_type)` branch is not the one taken (H3: arms come from another branch -- look for the other emitter of the same arms).
- `T1 canon.leaf`: `leaf`, `isidentifier` (False => H4 `str.isidentifier` compiled; the earlier note says it measured fine), `in_var_types`
  (True => the pre-loop copy arm is taken instead of the `0` word; False is expected here).
- `T1 canon.minted`: a canon word was appended; `n_names` > 0 here but `copies.entry n_names=0` later => the lists lose state (H5: list append on typed `list` locals).
- `T1 arm.file.guard`: `used_as_object` (H6: `_loop_var_used_as_object` True would drop the file arm; expected False) and `n_canon`.
- `T1 arm.dict.reached`: the dict/list/set/generator arms are reached after the file arm; `n_canon` as above.
- `T1 copies.entry` (`_emit_canon_copies`, once per arm): `n_names`/`n_temps` (0 => H1/H5), `ran_len` text and `ran_len_is_none`
  (True or `ran_len=None`/`0` => H7: `_gen_for_list` returns an erased None for the arm length, so every copy is skipped; expect `_tN`).
- `T1 copies.leaf`: `var`, `arm_cname`, `canon`, `same` (True => `gen._cname(var)` returned the canon name, H8; False is expected, a `char *`/`_shadowN_v` name).
- `T1 canon.post`: `n_canon` after `bb_after`, before the `_c_names` re-pointing.
Verification: `compile_stdlib.py`: `FAILED: 0 (0 expected, 0 unexpected)`; no self-host build started.
||||||| 5accbea1b


## Status 2026-12-19 (lane gir-t2): TRACE PATCH, tag `T2` (classes_09/11/12/25/28); one unconditional fix

No build was allowed. Every line below is gated by `GIR_TRACE_T2` (output file `GIR_TRACE_OUT`, default stderr), marked `# TEMP-TRACE`,
and uses only str()/len() reads. The REFERENCE traces for classes_11 and classes_09 are in `gir-artifacts/t2/ref_trace_classes_11.txt` /
`ref_trace_classes_09.txt`: run the same program with the binary under `GIR_TRACE_T2=1 GIR_TRACE_OUT=<file>` and diff the `T2` lines
(line ids in the numbered `_tN` values differ only if the divergence has already happened).

**Fix shipped (no env gate):** `emit_funcs.method_definer_ret` read `node.name` / `node.body` on an UNTYPED method handle (an element of
`_st.methods`); compiled, those resolve by bare name across the closure's classes (the hazard `method_measured_ret` documents), so the
solver key `Cls.m` could be wrong, `sol.knows` miss, and no method was ever erased/refined (classes_11/25: `char *` vs `int64_t`). It now
reads them through a typed `FunctionDef` view (`_as_funcdef_node`). Proved/refuted by `T2 definer_ret.entry` (`name_len` must equal the real
name length, `key=` must read `Queue.dequeue`) and `T2 definer_ret.res` (`why=dyn`, ctype `int64_t` for `Queue.dequeue` / `Pair.__getitem__`).
The `_no_overload_id()` guards from part 5 are NOT confirmed effective; `T2 boxret.method` and `T2 gsm.gate` show them directly.

**Trace lines (tag, file, meaning).** Reference values for classes_11/09 in the artifacts files.
- `T2 fix.method_ret_elem` (module_gen.py, `_gmp_infer_return_types_fixpoint`, method loop): `key`, `ret_elem`, `none` (= `_ret_elem is None`),
  `prepass_struct`, `old` (`_return_elem_types.get(key)`), `ann`. Reference: `none=True` for every Counter/Queue method on iter 0 (field elem types
  are not recorded for int lists). If the binary shows a non-None `ret_elem` or `prepass_struct` empty/garbled -> the fixpoint seeds the wrong table.
- `T2 qce.member` (emit_infra.py `_quick_container_elem`, MemberExpr arm): `pst`, `mem`, `pst_raw_truthy`, `in_sft`, `mem_in_fields`, `ft`, `in_fet`,
  `fem`. Reference classes_09: `pst=Counter mem=history in_sft=True mem_in_fields=True ft=MojoList * in_fet=False`. A binary `pst=` empty or
  `in_sft=False` means `getattr(gen,'_prepass_struct',None)` / `struct_field_types` read is the culprit (part-5 fix hypothesis refuted if ft differs).
- `T2 ret.pub` (emit_stmts.py `_gen_stmt_ReturnStmt`, just before `_return_elem_types[...] = ...`): `func`, `v`, `vtype`, `v_in_elem`, `elem`,
  `empty_lit`, `node` (type name), `old_ret_elem`. THE key line for the repr cluster: reference `func=Counter_reset ... v_in_elem=True elem=int64_t
  empty_lit=False node=MemberExpr`. Binary `v_in_elem=False` -> the field-read temp lost its element type (`_elem_put` at the
  `_field_elem_types`/`_elem_of` default in emit_exprs ~2865); `empty_lit=True` -> `_is_empty_container_literal` misreads a MemberExpr;
  `elem=` other than int64_t -> `_elem_stored` range guard.
- `T2 call.method` / `T2 call.subscript_dunder` (emit_methods.py, both call-site `_return_elem_types` blocks): `mangled`, `in_ret_elem`, `ret_elem`,
  `ret_type`. Reference `Counter_reset in_ret_elem=True ret_elem=int64_t ret_type=MojoList *`. Binary `in_ret_elem=False` while `ret.pub` published ->
  the key (`mangled`) differs from `gen.current_func_name` at publish (module-qualified vs bare, or a boxed str compare).
- `T2 lrf` (emit_infra.py `_list_repr_fn` wrapper; the old body is now `_list_repr_fn_pick`): `rav`, the chosen helper, `slotkinds`
  (`_word_has_slot_kinds`), `elem_stored`, `in_elem_types`, `runtime_kinded`, `nested_pair_len`, `nested_text`, `ssk_none`, `func`. Reference for
  `print(c.reset())`: `-> mojo_repr_list_ints elem_stored=int64_t slotkinds=False`. Binary `-> _mojo_repr_list` with `elem_stored=None` -> elem type
  lost upstream (see `ret.pub`/`call.method`); `slotkinds=True`/`runtime_kinded=True` with the ints answer expected -> a flag read is truthy compiled;
  `elem_stored=int64_t` yet `_mojo_repr_list` -> `TypeLattice.is_word(et)` itself misbehaves on a boxed type.
- `T2 cluster.reach` / `T2 cluster.none` (module_gen.py `_repr_cluster_reachable`): which cluster name was found in the non-cluster text (`name`,
  `at` offset, `outside_len`) or that none was. Reference: `cluster.none`. Binary `cluster.reach` names the first reference keeping the cluster alive
  (confirms `_mojo_repr_list` from `lrf` vs another user such as `_mojo_generic_elem_repr` in a per-struct shim).
- `T2 definer_ret.entry|out|res` (emit_funcs.py `method_definer_ret`): key, `sol_on`, `where_len`, `name_len`; `out` = knows miss; `res` = decided
  `ctype`/`why`/`body_given`. Reference `Queue.dequeue -> int64_t why=dyn`.
- `T2 adopt` (emit_funcs.py `_solver_adoption`, every function and method): `name`, `measured`, `knows`, `annotated`, `body_given`, `boxable`,
  `erased_word`, `ret_kind` (`dyn` is the erase trigger), `solver_ctype`, `why_none`. Reference `Queue.dequeue measured=char * ... erased_word=True
  ret_kind=dyn solver_ctype=int64_t`. Binary `knows=False` -> key wrong; `ret_kind` not `dyn` -> solver itself differs compiled;
  `erased_word=False` with `ret_kind=dyn` -> `_is_boxable_ctype(measured)` or `_tsolve_on`/path guard.
- `T2 boxret.method` / `T2 boxret.dr` (module_gen.py `_gmp_collect_boxed_return_names`, method loop): `n_oids`, `oid_len`, `no_oid` per method, then the
  definer answer. Reference `no_oid=True oid_len=0`. Binary `no_oid=False` or `n_oids` short -> overload-id list read still wrong.
- `T2 gsm.gate` (emit_funcs.py `_gen_struct_method`): `oid_len`, `measured` at the S3 adoption gate; the `T2 adopt` line that follows is the adoption.
  Absence of that `adopt` line after a `gsm.gate` with `oid_len=0` -> the `len(...) == 0` test failed compiled.

classes_12 (node chain) and classes_28 (`_mojo_at_int64_t`, `count_done` param typed `int64_t` vs `MojoList *`/`Task *` temps) share `ret.pub`,
`call.method` and `lrf`; their first non-cluster hunks (a `cur.next is not None` loop in `last_value`, `for t in tasks` over an untyped list param)
are NOT separately traced here: if `T2 lrf`/`ret.pub` agree with the reference, those need the loop/param-elem tables (`_param_elem_types`) next.
||||||| 5accbea1b


## Status 2026-12-19 (lane gir-t3): TRACE PATCH T3 (families fw/int-fold, genexp value kind, kwargs/varargs, min_ptr_print, flow_24, funcs_22) + four fixes

Branch `gir-t3`, NOT build-verified (no self-host build was allowed). Every trace is `if os.environ.get('GIR_TRACE_T3'):` ->
`_t3w(...)` (one helper per file, appends to `$GIR_TRACE_OUT`, default `/dev/stderr`), marked `# TEMP-TRACE`, plain `str()`/`len()`
only. Remove all of them with `grep -rn "TEMP-TRACE" mojo` once read. Reference values below are from `fire.py --dump-full` on
`gir-artifacts/sh19/probe/<prog>.mojo` with the env set (traces are the Python-driven reference's answer; the binary's answer is the
thing to compare). Python outputs of every touched probe were checked byte-identical to master; `compile_stdlib.py`: FAILED 0 (0 unexpected).

**Fixes shipped (no gate), and the trace line that proves/refutes each:**
1. min_ptr_print (`[(i, c) for i, c in enumerate("hi")]` -> binary emitted `/* TODO: unknown expr NoneType */` + `mojo_list_extend`):
   `emit_exprs._lower_comprehension`'s enumerate arm never assigned `gen._compr_pending_inner`; `emit_resolve._gen_compr_append` reads it
   via `getattr(gen, '_compr_pending_inner', None)`, a MISS being the truthy box compiled, so `_inner is not None` held. Now assigned `None`
   before/after the enumerate loop. Proof: `T3 compr_append ... has_attr=` (reference False/True? read `inner_not_none`; must be False
   for every kind=list comprehension; True on the binary = hypothesis confirmed). Reduction: `[i for i, c in enumerate("hi")]` (also
   fails the binary), `[(i,i) for i in range(2)]` and `[c for c in "hi"]` do not.
2. flow_14 (native `*` arm wrongly taken for `n = int(text)`): `_comptime_bindings_fold(...) is not None` is true for a DECLINED fold
   compiled; `_fwg_plain_value`/`_fwl_plain_nc`/`_fwl_list_plain` therefore called `int(text)` plain and the census proved `n`
   fixed-width. New `_comptime_bindings_fold_flagged`/`_comptime_bindings_plain_int` ([ok, in_range] via `eval_const_int_flagged`) used at
   all five sites. Proof: `T3 fw_census.done` (reference `qualified=[]` for `attempt`; binary showing `qualified=[n]` = confirmed),
   `T3 fw_plain_fold ... folded=` (reference 0 for the `int(text)` call).
3. funcs_24/flow_30 (`__mgco___genexp_0_value` `char *` vs `int64_t`): `coro._static_env`'s for-target arm for a STRING LITERAL iterable
   compared `_literal_kind(it)` (a `str|tuple|None` word) with `== 'p'`; now decided on the node class first (`StringLiteral`/
   `TstringLiteral`, not bytes). The `_iter_elem_kind` fix of part 5 never ran for these (it is reached only for reversed/sorted/list/tuple
   of an operand). Proof: `T3 static_env.for` (reference `ek=p is_str=True` for `it_str=True`; binary `ek=None` or `is_str=False` with
   `ek_truthy=True` would mean the final `isinstance(ek, str)` is the second wall -- then replace it by truthiness), `T3 resolve_gen_kind`
   (`r0=p`/`r0=i` and the env text).
4. flow_24 (BAD-UTF8: run-to-run garbage in `mojo_char_to_str (<garbage>)` / `mojo_list_cmp (<garbage>, ...)`): reproduced with the sh19
   binary (6 runs, 4 BAD): the FIRST operand's value string of `min`/`max` over strings/lists is a dangling word, read as `arg_pairs[0][1]`
   (nested tuple-slot read; the later operands via `_ap[1]` are fine). Two-step index (`_mm_ap0: list = arg_pairs[0]`) at all five
   min/max arms in `emit_calls`. Proof: `T3 minmax.args ... t= v= direct_t= direct_v=` (reference identical t/v and direct; a binary whose
   `v`/`direct_v` differ or are garbage confirms) and `T3 minmax.str` (`is_cstr=True`; False compiled = the `char`-vs-`char *` wrong
   branch), `T3 minmax.list acc=`.
5. params_20/params_30 (spurious `mojo_raise_type_error("wrap() takes 1 positional argument but 3 were given")` for a `*args` callee):
   `emit_calls` surplus-positional judgment found `*args` by `'...' in gen.func_param_types[name]` (untyped `in` over runtime strings =
   address compare) and then by an isinstance-pair walk. Now element-wise `_ggc_as_str(x) == '...'` and a two-step indexed declaration
   walk. Proof: `T3 surplus_pos fn= has_star=` (reference True; False in the binary = confirmed; then compare `params=[..]` to see
   whether the declaration walk is the second wall).

**Trace lines (tag T3), what each value decides:**
- coro.py: `T3 classify <gen>.<param> n= kinds=[..] none_in= plain= ptr_ev= minus_none_n=` (funcs_22: reference `take_every.items n=3
  kinds=[None,('list','i'),('list','p')] none_in=True`; `n` off or `none_in=False` = set-of-runtime-strings / None-in-set wall);
  `T3 classify.result <gen> resolved= conflicted= hole_only=` (reference `take_every conflicted=1`); `T3 ambiguous.enter <fn> in_conflicts=
  n_conflict_gens=` (False for take_every = the table lookup by name missed); `T3 ambiguous.exit <fn> bad= names= via= out=` (reference
  `take_every bad=1 names=2 out=1`; `names=0` = the params tuple-slot wall, `bad=0` = conflict set lost); `T3 eligible.amb <fn> n_amb=`
  (reference 1 -> refusal; 0 -> binary compiles = funcs_22); `T3 iter_elem_kind`, `T3 static_env.for`, `T3 resolve_gen_kind` (above).
- emit_exprs.py (params_33, `get_count(2) is not None` -> `(_Bool)1`; NOTE the fold is NOT the comptime call hook: the mechanism is
  `_lbt_proven_int_is_none`'s CallExpr arm via the callee's `-> int` annotation): `T3 none_is.boxed_arm op= returned=` (must be False for
  the reference; True = `_lbt_boxed_none_compare` swallowed it first), `T3 none_is.gate op= op_in= lnone= rnone= ne= lt= rt=` (reference
  `op_in=True ne=True`; `op_in=False` = `op in ('is','is not')` is an address compare compiled), `T3 none_is.enter` (arm reached),
  `T3 none_is.callarm <fn> fd_found= ot= ot_intword=` (`fd_found=False` = `_root_function_def` wall), `T3 none_is.ann ann= fam= fam_none=
  ann_c_int= fam_c_int= fam_bool=` (reference `ann=int fam=int fam_c_int=True`; `ann` empty = the `or ''` wall), `T3 none_is.result
  proven_int=` (reference True).
- emit_exprs.py fw tables (flow_14, flow_19, min_big_int_bitwise): `T3 fw_operand name= val= ctype= dyn= tagged= box= mixed= in_fw_temps=
  allow_const= contract= const_fold= fw_locals= in_var_types= census= global= const_locals= param_ev=` (reference for `n` in flow_14:
  everything False but `in_var_types`); `T3 native_arith.gate op= res= lt= rt= res_word= l_int= r_int= l_narrow= r_narrow= l_ev= r_ev=
  l_contract= r_contract=` (reference `l_ev=False r_ev=True l_contract=False r_contract=False`: the arm needs `l_ev` AND a contract side);
  `T3 fw_param name= ann=[..] in_dtype_ann= n_dtype_ann= decl_ann_n=` (reference `ann=[] in_dtype_ann=False n_dtype_ann=8`;
  `n_dtype_ann=0` = the module-level frozenset alias is unreadable compiled and `_FW_INT_DTYPE_ANN` answers wrongly), `T3 fw_census_local`
  and `T3 fw_census.done func= decls=[name:count/fwann/castseed] candidates= qualified=` (reference `n:0/0/True`, `qualified=[]`),
  `T3 fw_store_evidence v= in_fw_temps= ident= call= box= dyn=`, `T3 fw_plain_fold node_ident= node_call= folded= in_range=`, `T3 fold_text
  ok= node= text=` (min_big_int_bitwise: reference prints the full decimal of every big fold; the binary showing a wrapped/zero text, or
  `ok=1` with an int64-truncated text, is the compiled-int wall; the range check after it is `len(_digits) > 19`).
- emit_loops.py (flow_19): `T3 forlist.kd it= kd= boxed_slots= has_slot_kinds= no_slot_record= in_tst= in_nested= in_dict_items=
  plain_int= share_sibling= proven_real= nslots=` (reference `kd=True boxed_slots=True plain_int=True in_tst=True in_nested=True
  no_slot_record=False`; the binary with `plain_int=False` = `_tuple_slot_types_plain_int` wall (`is_int_word` of the stored slot types),
  `in_tst=False`/`in_nested=False` = the tables keyed by a different string than `_as_str(it_val)`).
- module_gen.py (funcs_27): `T3 scalar_obs.add caller= callee= pname= st= has_st= pc_none= n_pnames=` (reference for `total.start`:
  `int64_t`, `int64_t`, (None), `int64_t`, `double`; missing `double` row = the observation is not recorded, `n_pnames` the `*nums` effect)
  and `T3 scalar_params <callee>.<pname> n= types=[..] has_dbl= has_cs= void_in= annotated=` (reference `total.start n=2
  types=[double,int64_t] has_dbl=True`; `n=1`/`has_dbl=False` = set of runtime strings / `'double' in types` wall; `has_dbl=True` with
  no `_int64_may_hold_float` entry = the later `len(types) > 1 and not _has_cs` conjunct).
- emit_calls.py: `T3 minmax.args/str/list` (fix 4), `T3 surplus_pos fn= has_star= in_param_types= n_names_v= n_kwonly= n_pos= nargs=
  has_kwargs= params=[..] names_v=[..]` (fix 5; reference `wrap has_star=True`), `T3 kwonly_check fn= n_kwonly= n_pos= has_star_args=
  n_params= nargs=` (the sibling keyword-only judgment; only prints for a callee with keyword-only parameters).
- emit_resolve.py: `T3 compr_append kind= has_attr= inner_not_none= inner_is_comp=` (fix 1).

**Not examined:** `_comptime_call_probe` is NOT on params_33's path (no trace needed). min_ptr_print's repr-cluster statics
(`_mojo_repr_list` etc. kept alive) are the classes_09/11/12 family and should vanish with fix 1 if the extend path was what referenced them.

Method and compiled-compiler quirk list: `doc/SELFHOST_DIVERGENCE_WORKFLOW.md`; helpers `tools/selfhost_cdiff.py`, `tools/selfhost_gate_trace.py`.

## Status 2026-12-20: where we are (311 of 314 identical; 2 open)

**Measured** with `tools/selfhost_probe.py probe <dir> corpus pydiff:314` on binaries built from master `225e27767` (probe
`a1b1`/`sh42`): **311 identical, 2 DIFFERENT, 1 refused, 0 crashes.** The corpus stood at 124 identical when this lane resumed.
`compile_stdlib.py` ends `FAILED: 0 (0 expected, 0 unexpected)` after every change below. The `refused` row is
`params_41_mutable_default_beside_module_global`: the reference refuses it and the binary refuses it too (correct).

### What works (landed on master, probe-verified)
- The root causes behind most of the 187 programs fixed since 124: identity-view helpers (`_as_str`, ...) no longer make callers box
  forwarded arguments (`infra_infer.forwarded_param_names`); `type_spelling_of` instead of module-attribute `isinstance` for `Type`;
  typed node views (`_as_structdef_node`, `_as_funcdef_node`, `_as_lambda_node`, `_as_callexpr_node`, `_as_ident_node`) for untyped
  handle `.attr` reads; typed locals for untyped dict-of-dict walks in `coro._classify`; the `None`-hole split (`has_none` + hole-free
  set) in `_classify`; `_visit_call` entry (a call through a function value does not pad defaults); `_is_float_param_op` /
  `is_fold_unary_op` plain comparisons for module-level tuples; the float-possible copy propagation (`_fl_propagate_copies`, own function
  with fresh typed locals; the in-place loop had inherited `_t/_v/_pairs` from the str loop and read the copy source as `set()`); typed
  `FunctionDef.params` tuple unpack for `*args` detection (params_20/30); `_eval_const_int_flagged` passing `strict=1` so the `*`/`**`
  overflow guards run (min_big_int_bitwise); `ret.pub` through `_elem_of` (classes_09).
- Tooling: `doc/SELFHOST_DIVERGENCE_WORKFLOW.md` (the loop and the compiled-compiler quirk list), `tools/selfhost_cdiff.py`,
  `tools/selfhost_gate_trace.py`.

### What does not work yet
1. **classes_12_linked_list_nodes (123 diff lines).** `LinkedList_last_value`: the reference lowers `cur.next is not None` through the
   both-conventions arm (refs-none and maybe-none); the binary takes the kind-only `mojo_word_is_none` arm. Measured (T8 trace): for
   `Node___init__/next_node` the Python side's `param_value_class` reads `n_obs=3 in=True bits=1` and answers `refs`; the binary answers
   `unknown` (`word_param_obs pvc=unknown`), and for `ll.head` `member_arm` reads `decided=False` where the reference has True. Fixes tried
   that did NOT move it (each probed): `_lme_struct_field` cache as membership facts; `_PV_REFS/_PV_SCALAR/_PV_UNKNOWN/_PV_SEP` as functions;
   typed str locals in the class loop; `member_word_none_param_obs` reading stores by index. Next: read the `T9 pvc` / `T9 cls` lines
   (agent build `a1b4`) to see which input of `param_value_class` differs (the observation count, the key lookup, or the bits).
2. **funcs_22_gen_with_args (3,475 diff lines).** The reference REFUSES this program ("cannot compile this program to a single .ci: it
   uses 4 C++20-coroutine generator symbols": the generators are not stack-switch eligible); the binary compiles it. Measured (T3
   `classify`): `windows.seq` has 2 kinds in the reference (`[p, ('list','i')]`, `resolved=2 conflicted=0`) and 3 in the binary
   (`resolved=1 conflicted=1`). Two tuple kinds that the reference holds as one survive in the compiled set: a compiled set hashes a tuple
   by ADDRESS, and elements read out of the set are boxed (`isinstance(k, tuple)` is False for them, so `_merge_list_holes`, my
   content-key dedupe in `_classify` and the `T9 kindkey` trace all never ran their tuple branch). Landed-but-ineffective attempts:
   `_merge_list_holes` by truthiness/`startswith`; tuple dedupe in `_classify`. In flight (sh44, not yet probed): `coro._slot_add` keys
   each kind by content (`_kind_key`) AT INSERTION, where the value is fresh, and drops the `('list', None)` hole while a concrete list kind
   is present; `kmaps` is cleared per `_one_pass`.

### Not done / unverified
- `make gate`, `make bootstrap` and the byte-identity chain were NOT run (agents do not); `build_stdlib_dylib.py` cannot run on this host
  (needs `cuda.h`), so its `skip <module>:` count is unmeasured.
- 128 `# TEMP-TRACE` lines (env-gated `GIR_TRACE_T1..T9`, no-ops by default) are still in `mojo/`; remove them when the two programs above
  close. The `29b3a817b` preamble hack (`module_gen.py` ~`use_ok`) is redundant and still to be deleted and proven with a rebuild.
- The ~190 `for a, b in d.items()` tuple-unpack loops in `coro.py`/`module_gen.py` have only been fixed where a divergence showed; the
  untyped dict-of-dict shape is the one that fails.

Delete this doc in the commit that closes classes_12 and funcs_22 (then `python3 tools/dangling_doc_refs.py --ratchet`).
