#!/usr/bin/env python3
"""Regression test for CODEGEN_plugin_hook_comptime_if_not_folded.

A generic stdlib function whose body gates on a plugin hook
(`comptime if CurrentPlugin.exp_fn:` in `std.math.exp`,
`comptime if CurrentPlugin.tanh_fn[dtype, width]:` in `std.math.tanh`)
aborted at run time in the COMPILED program with
`Unhandled exception: AttributeError: exp_fn`, while the interpreter
answered correctly. The failing frame was the monomorphized instance,
built as an isolated translation unit whose import text is narrowed by
`elaborate._instance_import_text` to the names the body CALLS PLAIN.
`CurrentPlugin` is never called plainly -- it is read as a member base
(`CurrentPlugin.exp_fn`) -- so its import was dropped, the name resolved
as a bare module marker in the isolated unit, and the member read fell
to a run-time `_mojo_dispatch_getattr` that aborts. In an ordinary
(non-instance) module the same read lowers through the
imported-class-attr path to the unresolved-import stub (0), which is
also the correct fold for the default plugin (`exp_fn`/`tanh_fn` are
empty optionals on `DefaultPlugin`).

Two pins:

1. The unit pin: `_instance_import_text` keeps an imported PascalCase
   name the body reads as a member base (plain and parametrized
   spellings), still keeps plain calls, still honors `as` aliases, and
   still drops an imported lowercase name used only as an instance
   member base (`buffer.flush()`), which is a local, not a type.
2. The instance pin: the isolated instance units generated for
   `std.math.exp[Float64, 1]` and `std.math.tanh[Float64, 1]` (the same
   generator setup the Span tests in test_gimple.py use) carry no
   dispatch-getattr read of `exp_fn`/`tanh_fn`.
3. The caller-TU pin: generating the CALLER module (the body a program
   that only imports `exp`/`tanh` from std.math actually compiles) —
   `elab_intu` materializes the instantiation in-TU, so that generator
   must resolve the home module's `CurrentPlugin` import: the caller C
   reads the hook through the imported-class-attr stub and carries no
   `"exp_fn"`/`"tanh_fn"` string literal for a dispatch read to name.
   This is the pin that distinguishes the fix: with only the isolated
   route fixed, the caller TU's in-TU definition still dispatched and
   aborted (measured in the generated caller C), because that TU never
   saw the home module's `CurrentPlugin` import. For `exp` the pin also
   covers the body's sibling generic calls (`_exp_taylor(r)`,
   `_ldexp_impl(...)`): they must elaborate to their mangled instances,
   not reach the C as unsuffixed weak stubs (which printed
   "unavailable in compiled mode" and made `exp(1.0)` print 1.0).
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)


def _check_import_text():
    import elaborate

    problems = []

    def check(label, module_src, body_src, want_kept, want_dropped):
        got = elaborate._instance_import_text(module_src, body_src)
        for name in want_kept:
            if name not in got:
                problems.append(
                    f"{label}: import of {name!r} dropped; got {got!r}")
        for name in want_dropped:
            if re.search(r'\b%s\b' % re.escape(name), got):
                problems.append(
                    f"{label}: import of {name!r} kept unexpectedly; "
                    f"got {got!r}")

    check(
        "plain member-base read (exp)",
        "from std._plugin import CurrentPlugin, Other\n"
        "from std.math import exp\n",
        "def exp[dtype](x):\n"
        "    comptime if CurrentPlugin.exp_fn:\n"
        "        return CurrentPlugin.exp_fn.value()(x)\n"
        "    return x\n",
        ["CurrentPlugin"], ["Other"])

    check(
        "parametrized member-base read (tanh)",
        "from std._plugin import CurrentPlugin\n",
        "def tanh[dtype, width](x):\n"
        "    comptime if CurrentPlugin.tanh_fn[dtype, width]:\n"
        "        return comptime (CurrentPlugin.tanh_fn[dtype, width].value())(x)\n"
        "    return x\n",
        ["CurrentPlugin"], [])

    check(
        "aliased member-base read",
        "from std._plugin import CurrentPlugin as Cur\n",
        "def f(x):\n"
        "    comptime if Cur.exp_fn:\n"
        "        return 1\n"
        "    return 2\n",
        ["Cur"], [])

    check(
        "lowercase instance member base stays out",
        "from m import buffer, thing\n",
        "def f(buffer):\n"
        "    buffer.flush()\n"
        "    return thing(x)\n",
        ["thing"], ["buffer"])

    check(
        "plain call still kept",
        "from m import helper, unused\n",
        "def f(x):\n"
        "    return helper(x)\n",
        ["helper"], ["unused"])

    return problems


def _check_instance_units():
    import module_loader
    import elaborate
    import monomorphize
    import mojo.middle.comptime_fn as _cfn
    import gimple_codegen
    from fire_compiler import Parser, py_tokenize

    problems = []
    math_path = os.path.join(module_loader.STDLIB_PATH, 'std', 'math',
                             'math.mojo')
    if not os.path.exists(math_path):
        print("SKIP  plugin_hook_instance_units (no stdlib)")
        return problems
    src = open(math_path).read()

    for fname, hook in (('exp', 'exp_fn'), ('tanh', 'tanh_fn')):
        tmpl = elaborate.extract_fn_source(src, fname, arg_count=1)
        targs = elaborate.bind_type_args(tmpl, ['Float64', '1'])
        tmpl = _cfn.resolve_struct_aliases(tmpl, targs, src)
        mangled, concrete = monomorphize.monomorphize_source(tmpl, targs)
        imports = (elaborate._instance_import_text(src, concrete)
                   + elaborate._instance_comptime_text(src, concrete))
        if 'CurrentPlugin' not in imports:
            problems.append(
                f"{fname} instance unit dropped the CurrentPlugin "
                f"import; imports were {imports!r}")
            continue
        gen = gimple_codegen.GimpleGen(emit_entry_points=False,
                                       module_name='', no_mangle={mangled})
        gen._current_filename = math_path
        gen._is_elaborated_instantiation = True
        c_src = gen.gen_module(
            Parser(py_tokenize(imports + concrete))
            .with_filename(math_path).parse_module())
        dispatch = [ln.strip() for ln in c_src.splitlines()
                    if '_mojo_dispatch_getattr' in ln
                    and '"%s"' % hook in ln]
        if dispatch:
            problems.append(
                f"{fname} instance unit still reads {hook} through a "
                f"run-time dispatch getattr: {dispatch[0][:200]}")
        if 'CurrentPlugin.%s' % hook not in c_src:
            problems.append(
                f"{fname} instance unit never reads "
                f"CurrentPlugin.{hook} at all (the hook test vanished "
                f"instead of taking the imported-class-attr path)")

    return problems


def _check_caller_units():
    """Generate the caller module that imports only `exp`/`tanh`: elab_intu
    materializes the instantiation in-TU, so this generator must resolve
    the home module's `CurrentPlugin` (imported-class-attr stub, no
    dispatch string literal), and `exp`'s sibling generic calls must
    elaborate to their mangled instances instead of weak stubs."""
    import gimple_codegen
    from fire_compiler import Parser, py_tokenize

    problems = []
    cases = [
        ('exp', 'exp_fn', 'exp_5_dtype_7_Float64_5_width_1_1',
         ['_exp_taylor_5_dtype_7_Float64_5_width_1_1',
          '_ldexp_impl_5_dtype_7_Float64_5_width_1_1'],
         'from std.math import exp\n\ndef main():\n    print(exp(1.0))\n'),
        ('tanh', 'tanh_fn', 'tanh_5_dtype_7_Float64_5_width_1_1', [],
         'from std.math import tanh\n\ndef main():\n    print(tanh(1.0))\n'),
    ]
    for fname, hook, mangled, helpers, src_text in cases:
        gen = gimple_codegen.GimpleGen(emit_entry_points=False,
                                       module_name='', no_mangle=set())
        gen._current_filename = os.path.join(ROOT, '.tmp',
                                             f'caller_{fname}.mojo')
        c_src = gen.gen_module(Parser(py_tokenize(src_text)).parse_module())
        if ('class attr CurrentPlugin.%s' % hook) not in c_src:
            problems.append(
                f'caller TU for {fname} never reads '
                f'CurrentPlugin.{hook} through the imported-class-attr '
                f'path (the in-TU instantiation did not resolve the home '
                f'module import, so the hook read dispatches at run time)')
        if ('"%s"' % hook) in c_src:
            problems.append(
                f'caller TU for {fname} still carries a "{hook}" string '
                f'literal for a run-time dispatch getattr read')
        if mangled not in c_src:
            problems.append(
                f'caller TU for {fname} never mentions the instance '
                f'symbol {mangled!r} (the call did not elaborate at all)')
        for helper in helpers:
            if helper not in c_src:
                problems.append(
                    f'caller TU for {fname} never mentions the sibling '
                    f'instance {helper!r} (the bare sibling call did not '
                    f'elaborate)')
            stub_macro = '_MOJO_STUB_' + helper.rsplit('_5_dtype', 1)[0]
            if stub_macro in c_src:
                problems.append(
                    f'caller TU for {fname} still carries the weak '
                    f'"unavailable in compiled mode" stub for '
                    f'{helper.rsplit("_5_dtype", 1)[0]!r} (the sibling call '
                    f'stubbed instead of elaborating)')
    return problems


def main():
    problems = (_check_import_text() + _check_instance_units()
                + _check_caller_units())
    if problems:
        print("FAIL  plugin_hook_comptime_if_not_folded:")
        for p in problems:
            print(f"      {p}")
        return 1
    print("PASS  plugin_hook_comptime_if_not_folded "
          "(instance import text keeps member-base type imports; "
          "exp/tanh isolated units stub the hook; caller TUs resolve "
          "CurrentPlugin and elaborate exp's sibling generics)")
    return 0


if __name__ == '__main__':
    sys.exit(main())
