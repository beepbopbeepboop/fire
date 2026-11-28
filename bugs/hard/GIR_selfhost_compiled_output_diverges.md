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

Second measurement (binary built after that fix; probes `/tmp/shb/p/*.mojo`, `tools/selfhost_probe.py probe -v`): `x = 1;
print(x)` differs in 11 lines (the two-space indent of `mojo_print`/`mojo_cstr_or_int_release` statements, below),
`def g(a): return a + 1` in 45, the f-string program in 135. What is left:
1. (Narrowed 2026-11-26, lldb on `/tmp/shb3/mojo_selfhost`: `_param_ctype` is called three times for `g`'s parameter `a`; the first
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

## Method (so the next round does not rediscover it)

    python3 tools/memcap.py --limit-gb 24 -- python3 tools/selfhost_probe.py build /tmp/shb   # 15 min
    python3 tools/selfhost_probe.py probe /tmp/shb p1.mojo p2.mojo -v                         # seconds
    # a crash needs ASLR ON (lldb defaults it off and hides ASLR-only crashes):
    lldb -b -o 'settings set target.disable-aslr false' -o 'run --dump-full p.mojo' -o 'bt 12' /tmp/shb/mojo_selfhost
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

## Next step (updated 2026-11-28b)

**Measured: the closure now compiles every module — zero `# ERROR: compiling
imported module` lines — and gcc reports 7 errors, a DIFFERENT 7.** Landed this
round:
- `emit_funcs._gen_struct_method`'s frozen-`GimpleGen` row read `_as_list`,
  which a `from mojo.middle.funcs_shared import *` does not bind (star imports
  skip underscore names). Its `NameError` failed the whole `gimple_codegen`
  module compile and was rolled back to inline source inclusion; that fallback
  is what made the pre-round dump peak at 19.3 GB (it compiles the failed
  module twice), and it HID the real
  cross-module errors behind three bare-name and three hash-mismatch errors of
  its own. With the import fixed the dump is 8.9 GB / ~10 min and reports no
  module compile error.
- `_list_store_suffix` now also decides the plain `AssignStmt` list store (the
  constructor-argument `arg_pairs[_ai] = (_want, _cv)` shape): the
  `mojo_list_set_str` argument error is gone.
- A class constructed through a module alias in a module that compiles BEFORE
  its definer (`ginf._RuntimeKinded([...])`) is materialized from its home at
  the call site instead of lowering a bare function call that collides with
  the typedef (`expected expression before '_RuntimeKinded'`, 8 sites).
- The same census found and fixed four sibling unbound names, all pinned by
  the new `compiler-source-names-bound` job (0.1 GB / 2.5 s: `symtable` over
  every compiler source, star imports resolved to their exact export set):
  `emit_calls._lnc_pad_args`'s `kwarg_exprs`,
  `driver._compile_optional_unit`'s `optional_unit_cc`/`optional_unit_cc_flags`,
  `myinterpreter`'s `execute_MatchStmt` (`value`) and `Variant.__repr__`
  (`args`).

The residual 7 (measured 2026-11-28, `--dump-full fire.py` + `gcc-mp-15 -Os
-fgimple -c`) are now ONE class — a cross-module symbol USED before any
declaration reaches the TU:
- `emit_stmts.py:7075` / `emit_calls.py:10382`: `..._push_emit_frame_ba2192`
  and `..._restore_func_state_...`. The definer's `_early_forwarders` bridge
  is emitted at the DEFINITION, later in the TU than the calling module's
  text. Either pin the two signatures (`_SELFHOST_SIGS` row +
  `_NO_OVERLOAD_MANGLE` + the preamble forward declaration
  `_gmp_forward_selfhost_syms` emits) or append the bridge's prototype to the
  CALLER's `_elaborated_externs`, which is emitted before that fragment's
  bodies (see `module_gen`'s `for _decl in self._elaborated_externs`).
- `emit_infra.py:8167` / `11458` (one of them also fails the assignment of the
  call's `int` result to a `MojoDict *`): `elaborate_Elaborator___init__`,
  `..._elaborate_overload_call` and `comptime_ConformancePredicate___init__`
  are now spelled with their HOME qualifier — the materialization above fixed
  the home — but no prototype precedes the call, because the imported-struct
  method prototypes are emitted by `_imported_typedef_structs`' pass, which
  has already run by the time a call site materializes the class. Emit the
  extern from the call site (`func_return_types`/`func_param_types` hold the
  real signature) into `_elaborated_externs`;
  `comptime_fn.py:717`'s "conflicting types" (a real prototype against the
  implicit one) goes with it.

Nothing above is the S4 type-solver class any more. The three hash mismatches
this doc listed before (`_seed_out_res_factory`, `_offload_module_inner`) were
consequences of the inline re-include — a re-included module shares its
caller's inferred parameter types — and disappeared with it, so they were
never independent bugs.
(Previous text, 2026-11-28a:) The closure's own C no longer compiles, so the
binary cannot be rebuilt to re-probe items 1-5 at all. That is upstream of
every item below and is the next step, in this order:
1. the extracted-helper symbol-hash mismatches (`elab_intu.py:1728`,
   `offload.py:1834`, `emit_exprs.py:8274`, `emit_infra.py:1982` and
   `5931/6006`, `build_stdlib_dylib.py:2027`) — the call site and the
   definition infer different parameter types, which is
   `bugs/GIR_type_solver.md`'s S4 class; fix one shape at a time and record
   each in `doc/GIR.md`'s inventory;
2. `module_gen.py:15144`'s `_bound` / `_vn` undeclared (a codegen bug, not a
   hash one);
3. `emit_calls.py:13494`'s `mojo_list_set_str` argument and `cpp_core.py:2720`'s
   `Instr *` from `int`.
`comptime_fn.py:175` (a parenthesised unary-minus operand) is FIXED
(`_tagged_unary_neg` spells `-<temp>`), and the `GimpleGen` prototype conflict
that failed the build before this is fixed in `funcs_shared._signature_ctypes`
+ `emit_funcs._gen_struct_method` (both read the frozen row; see
`doc/GIR.md`). Once the closure compiles and the probe binary builds again,
item 1 (the empty parameter signature) is the first runtime divergence to
re-probe, then 2 and 3.
(Old text:) Reduce item 3 first (it makes every function body empty): probe `def g(a): return a` /
`def g(a): return 1`, find which return expression kinds are lost, then break in `gen_func` (lldb on
`mojo_backend_gimple_emit_funcs_gen_func_*`) and read the `ret_type` and the lowered return value.
Then item 1. `make bootstrap`'s `bootstrap-verify` is the acceptance (stage1 == stage2 == stage3 byte for
byte); `test_selfhost.py` only requires exit 0, valid text and no `unavailable in compiled mode`.
