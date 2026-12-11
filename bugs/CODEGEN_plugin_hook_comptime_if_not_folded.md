# Compiled `std.math.exp` aborts with `AttributeError: exp_fn`: a plugin-hook `comptime if` is not folded in a monomorphized body

## Symptom

A three-line compiled program that calls `std.math.exp` builds and links, then
aborts on the first call:

```mojo
from std.math import exp


def main():
    print(exp(1.0))
```

```
python3 fire.py build -o .tmp/exp_probe .tmp/exp_probe.mojo   # exit 0
.tmp/exp_probe
Unhandled exception: AttributeError: exp_fn
0   libmojostdlib.arm64.dylib           0x000000010338d7f0 mojo_raise + 900
1   libmojostdlib.arm64.dylib           0x0000000103393798 mojo_raise_attribute_error + 108
2   libmojostdlib.arm64.dylib           0x00000001033bb3ac mojo_fnptr_call_4 + 0
3   exp_probe                           0x00000001027148a0 _mojo_dispatch_getattr + 40
4   exp_probe                           0x0000000102714b38 exp_5_dtype_7_Float64_5_width_1_1 + 72
5   exp_probe                           0x0000000102714a84 _gimple_main + 20
```

The interpreter answers it correctly (`python3 fire.py run .tmp/exp_probe.mojo`
prints `2.718281828459045`), so this is an interpreter-vs-compiled divergence.

## What was measured

- The failing frame is the **monomorphized instance**
  `exp_5_dtype_7_Float64_5_width_1_1`, which is defined in the **executable**
  (the call site's own instance object), not in the dylib.
- Its body is `std/math/math.mojo:609`'s `exp[dtype, width]`, whose first
  statement is `comptime if CurrentPlugin.exp_fn:` (line 635). In the generated
  C that condition was not folded: the instance reaches a run-time
  `_mojo_dispatch_getattr(..., "exp_fn")`, and `CurrentPlugin` is resolved as a
  module marker with no such attribute.
- `CurrentPlugin` is `comptime CurrentPlugin: PluginHooks = STD_PLUGINS.current`
  in `std/_plugin/_impl.mojo`, and the default (`DefaultPlugin`) leaves
  `exp_fn` empty, so the correct fold is the FALSE arm:
  `STD_PLUGINS.current` -> `DefaultPlugin` -> `exp_fn = None`.
- The same pattern appears at `tanh` (`CurrentPlugin.tanh_fn[dtype, width]`,
  math.mojo:1159), `print`'s emit hook and the memory hooks, so this is a class,
  not one function.
- This is independent of the `@inline(.always)` / `polynomial_evaluate` dylib
  defect (an elaborated generic instance's CAS object dropped from the dylib
  link line, fixed in the same session): a binary built from a tree with that
  fix REVERTED shows the same `AttributeError: exp_fn`, and the failing
  instance is in the executable either way.

## Expected

`comptime if` folds while the instance body is monomorphized, exactly as the
interpreter evaluates it. The hook's value is a compile-time consequence of the
target's `STD_PLUGINS.current`, which is available where the instance is built.

## Next step

The elaborated/isolated instance's comptime evaluator (`elaborate.py` /
`mojo.middle.comptime`) needs to resolve an imported **module-level comptime
alias** whose initializer is itself a comptime member access
(`STD_PLUGINS.current`) and fold `comptime if <alias>.<comptime field>`: when
the condition's value is unknown, the codegen currently emits it as a run-time
test against the module marker, which then reads the missing attribute.

Reproduce with the three-line program above and diff the generated instance
against the interpreter. Acceptance: `fire.py build` + run prints
`2.718281828459045` for `exp(1.0)`, and the compiled `comptime if
CurrentPlugin.tanh_fn[...]` path in `tanh` does not reach
`_mojo_dispatch_getattr` either. `test_interp_oracle.py` is the natural home for
the pin once the fold lands: same text, interpreter and compiled path must agree.
