# CODEGEN: a `def`-typed comptime parameter is a real argument in the definition but not at the call

Four stdlib modules fail `compile_stdlib.py` gcc's syntax check on this tree
(`606 passed / 4 failed`, `0 expected`, and the four are the failure). Every one
of them is *latent wrong C*: the module still links through
`build_stdlib_dylib.py` (which only requires the dylib to load), and the
`.ci` gcc is handed is genuinely ill-formed.

    std/simd.mojo:3028:9        too few arguments to function
                                'std_simd_SIMD_reduce_0120be'; expected 2, have 1
    std/python/bindings.mojo:769:9   too few arguments to function ...
    std/collections/string/iterators.mojo:599:81  passing argument ...
    std/memory/pointer.mojo:1429:8   assignment to 'int64_t *' { ... }   (different class)

## The measured shape (`std/simd.mojo`)

`std/simd.mojo`'s `SIMD.reduce` takes a comptime parameter of `def` type:

    def reduce[
        func: def[width: Int](...) -> ...,
        size_out: SIMDLength,
    ](self) -> ...:
        @inline(.always)
        def body[width: SIMDLength](lhs, rhs) -> ...:
            return func[width](lhs, rhs)
        return self.reduce[body, size_out]()

The elaborated instance's own definition has the `def` parameter as a REAL C
parameter:

    int64_t std_simd_SIMD_reduce_0120be (SIMD * self, int64_t func)   /* 2 params */

and the call the instance's own body emits for `self.reduce[body, size_out]()`
passes only the receiver:

    _t3 = std_simd_SIMD_reduce_0120be (self);                          /* 1 arg */

The clincher that the split is definition-vs-call, not "an argument is
dropped": the same body allocates and fills the handle it should have passed,

    _env_body = _alloc_SIMD_reduce_0120be_body_env ();
    _env_body->func = func;

so the value is built and then not used.

## Where it is, measured

- `elaborate._elab_signature` answers the instance's parameter types from the
  MONOMORPHIZED source's own `s.params`. The `def`-typed `func` is a *comptime
  type parameter*, not a value parameter, so `_elab_signature` alone would say
  one parameter — the second (`int64_t func`) comes from the erased-parameter
  fill (`elaborate.erased_only_params` / `_fill_erased_params`), which the
  DEFINING unit applies.
- The call side (`emit_resolve._elaborate_generic_call` ->
  `_emit_generic_instantiation`) builds `arg_pairs` from `node.args` ONLY and
  then pads with placeholders:

      while len(arg_pairs) < len(info['params']):
          arg_pairs.append(('int', '0'))

  so a two-parameter `info['params']` should get `(self, 0)` — it did not, which
  means the call that reaches gcc is NOT emitted through that function. A spy on
  `GimpleGen._emit_call` and on `GimpleGen._call_expr` that reports
  `len(arg_pairs) < len(self.func_param_types[fname])` prints NOTHING while
  compiling this module, so the short call comes from a third path (the
  instance's own TU, where the call is a self-call to a symbol already in
  `func_param_types`).

## Ruled out (measured after filing)

- **A stale cache artifact.** `cas._inst_hash` already folds
  `compiler_fingerprint()`, and `_COMPILER_SOURCES` covers 130 sources
  including every `mojo/backend_gimple/*` and `mojo/middle/*` module, so a
  codegen change invalidates instantiations. The 1-arg call is produced by the
  current compiler.
- **`_emit_call` / `_call_expr` / `build.assign`.** Spies on all three (the
  class methods AND the module-level `emit_infra._emit_call` /
  `emit_resolve._call_expr` that callers import directly, plus
  `mojo.ir.build.assign`) log every `SIMD_reduce` call while compiling
  `std/simd.mojo`: every one passes **2** arguments (the unmangled
  `std_simd_SIMD_reduce`), and `build.assign` never sees a line containing
  `SIMD_reduce_0120be`. So the mangled 1-arg self-call is assembled by a
  fourth emitter (raw `gen.body_lines` text, or `_rt_call`/`_void_call`),
  which is where to instrument next.

## Next step

Instrument the *instance* compile (the TU whose body is the `self.reduce[...]`
call) rather than the caller's: find the emission site for a self-call to an
elaborated instance and give it the erased `def`-parameter handle
(`_env_body` here) the body already builds. Then re-run
`python3 compile_stdlib.py` and expect `610 passed / 0 failed (0 unexpected)`.

`std/memory/pointer.mojo:1429` is a different failure (`assignment to
'int64_t *'`), so do not expect that one to close with this fix.

## Why the earlier green runs were not evidence

`compile_stdlib`'s gcc step is CAS-cached keyed on
`(gcc, flags, runtime fingerprint, C source)`, and a hand-run reproduction that
omits `-x c` makes gcc treat the `.ci` as a linker input and exit 0 with no
diagnostics — a false pass. Reproduce through `compile_stdlib._gcc_syntax_cached`
(or add `-x c`) or the answer is not the one this job gives.
