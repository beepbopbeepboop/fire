# CODEGEN: a float `comptime` binding is materialized as its truncated int on both formal backends

**Area:** formal/ (the `_emit_comptime_read` path of both code generators)
**Filed:** 2026-12-13, found while fixing `mojo/middle/comptime.py`'s int true
division (the `pydiff-ratchet` failure on `tools/pydiff_corpus/flow/23_mixed_int_float.py`, fixed in d1f8af0d4). Not fixed there:
it is the formal backends' own read path, not the folder.

## What I ran

`mojo/middle/comptime.py`'s `resolve_var` binds the folded value of
`comptime NAME = <expr>` — including a FLOAT (`eval_const` returns one for a
float literal or a float operation). Both formal backends then materialize a
READ of that name with the machine-word path in `_emit_comptime_read`:

    formal/arm64_codegen.py:15743     self._emit_mov_imm("X0", int(val))
    formal/x86_64_codegen.py:3344     self._emit_mov_imm(Reg.RAX, int(val))

so the stored float is truncated to an integer before it is ever used.

Reproduced on arm64 (the only arch this host builds without a cross toolchain),
one tiny program, `python3 fire.py build --formal --no-prove`:

    def f(n):
        comptime c = 1.5
        if c == 1:
            return 1
        if c == 0:
            return 2
        return 3

    def main(n: Int) -> Int:
        return f(n)

    $ python3 tools/memslot.py --gb 8 --label ctfloat2 -- \
        python3 fire.py build --formal --no-prove -o .tmp/ct_float2_bin .tmp/ct_float2.mojo
    Built: .tmp/ct_float2_bin  [arm64/macho]
    $ .tmp/ct_float2_bin; echo $?
    1

## What I saw

Exit `1`, i.e. `c == 1` matched: the binding was materialized as
`int(1.5) == 1`. The source says `c` is `1.5`, so neither `c == 1` nor
`c == 0` is true and the program must return `3`. A second program
(`comptime c = 1.5` then `if c * 2 == 3: return 1`) returns `0` on the same
build where CPython's answer for the same computation is `1`.

`python3 fire.py run` of the same two programs exits `0` as well, which is a
DIFFERENT fact about a different path (the reference interpreter's handling of
a `comptime` declaration, `test_comptime_parity.py`'s documented divergence
neighbourhood) — do not read it as evidence about the formal backends.

The gimple backend does NOT have this defect: `_lie_comptime_val`
(`mojo/backend_gimple/emit_exprs.py`'s `_lower_IdentExpr` arm) has an explicit
float case and emits a `double` literal, whose comment names
`std.math.polynomial`'s `comptime c_last = coeffs[n - 1]` as the real source
that needed it.

## What was expected

A `comptime` binding is the folded constant (rule 1 in
`mojo/middle/comptime.py`'s module docstring): `comptime c = 1.5` binds the
Float64 `1.5`, and a read of it yields that value, not a truncation of it. The
same is true for every float-producing fold — `comptime c = 7 / 2` now binds
`3.5` (`mojo/middle/comptime.py:fold_arith_float`, after the int folder stopped
answering `/` as floor division), which this read path would also truncate to
`3`.

## Exact next step

1. Add the float arm to `_emit_comptime_read` on BOTH backends, mirroring what
   the gimple path already does: materialize the value from a double constant
   (arm64: `fmovi d0, #<bits>` or a literal-pool load; x86-64: the
   `mov rax, <bits>` + `movq xmm0, rax` shape its float-literals already use)
   and keep the `int(val)` word path for ints/bools only. `isinstance(val,
   float)` first, since `bool` is not a float but `int` must not swallow it.
2. If a float cannot be materialized in the register the read site expects,
   REFUSE the binding with `comptime_fold_refusal`-style text instead of
   truncating — a silent wrong answer is the one outcome not allowed here.
3. Tests: add the paired-CPython rows above to `test_formal_run.py`'s case
   table (the run suite, not the proof suite — this is an emission bug), one
   row for `comptime c = 1.5` and one for `comptime c = 7 / 2`, each expected
   to match CPython's answer for the same computation. `test_formal_run.py`
   builds and runs, so it is the same harness the `comptime` division-by-zero
   refusal rows already use at its `comptime_division_by_zero_is_refused_not_a_crash`.
