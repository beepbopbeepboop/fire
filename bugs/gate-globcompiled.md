# Gate: globcompiled is red on master

**Job:** `globcompiled`. Filed by the full gate at `98ac35f5d7`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py globcompiled`), then fix the cause.

## Gate ledger

- **Last known working:** `12ce879b62` integrate fix-replan-gate-native-dumpfull
- **First known not working:** `d516000d88` integrate bug-land-mid-gir-type-solver-2
- **Seen red in the full gate at:** `98ac35f5d7` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-98ac35f5.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-globcompiled.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Done when

`python3 test_glob_compiled.py` prints `PASS  glob.py + fnmatch.py compiled and run: 13 lines identical to CPython`. Then remove `disabled=` from the `globcompiled` registration in `tools/suite.py`, and `git rm` this doc in that same commit, followed by `python3 tools/dangling_doc_refs.py --ratchet`.

## Status (2026-12-11, planning round; no code landed)

**What is red.** `python3 test_glob_compiled.py` fails at link time with `FAIL glob compiled: build failed`. The undefined symbols are `__mojogen_glob__iterdir_{start,resume,value,destroy}`, `__mojogen_glob__{GlobberBase,StringGlobber}__{wildcard,recursive}_selector__*__esc_start`, and `..._recursive_step__esc_*`.

**Why they are undefined.** Those generators are defined in the link-mode inline-module C++ unit, and that unit does not compile. `g++-mp-15` fails on it, so no object is produced and every symbol it defines is missing. The errors are:

```
link_inline_module.cpp:820: error: invalid conversion from 'int64_t' to 'MojoList*'
        entries = glob__StringGlobber_scandir(path);
link_inline_module.cpp:985: (same, in select_recursive_step__esc)
```

The `iterdir` symbols come from the same unit: `_listdir` passes `_iterdir(...)` to `contextlib.closing`, so the compile failure is the only cause.

**Minimal repro** (no glob.py needed; it fails at `fire.py build` today):

```python
class Base:
    @staticmethod
    def scandir(path):
        raise NotImplementedError

    def sel(self, pat):
        def gen(path):
            try:
                entries = self.scandir(path)
            except OSError:
                pass
            else:
                for e in entries:
                    yield e + pat
        return gen


class S(Base):
    @staticmethod
    def scandir(path):
        items = [path, path + "x"]
        return ((it, it + "!") for it in items)


def main():
    f = S().sel("-")
    for v in f("ab"):
        print(v)


main()
```

HEAD `a32182889`: `Generator (.cpp) compilation failed ... error: invalid conversion from 'int64_t' ... to 'MojoList*'` at `entries = S_scandir(path);`, and the build exits 1. The same file builds cleanly at `12ce879b62` (the compile error is the regression; the wrong output below is older).

**Bisect (measured).** First-parent range `12ce879b62..a32182889` (96 commits), the repro above, criterion = `compilation failed` / `to 'MojoList*'` / `link failed` in the build log. Good `55660aa3a`, bad `d516000d8`. The first bad commit is `d516000d88` `integrate bug-land-mid-gir-type-solver-2`, which matches the ledger. The commit is a merge, so the bisect cannot name a single responsible hunk. Note: the base's build log contains an unrelated, non-fatal `invalid conversion in gimple call` from the stdlib SIMD fallback. Do not use that string as the criterion.

**Mechanism (inferred, not yet dumped).** `d516000d88` brings the erasure work from `bugs/mid/GIR_type_solver.md` (S3): `emit_funcs.method_erasable` makes named methods erasable, and `_ret_may_hold_mixed` makes their call sites read the tagged word (`emit_methods._lower_struct_subscript_dunder` `_erased_read`, and the method call path). `_StringGlobber.scandir` is a staticmethod whose body is a generator expression. After the merge, its call returns the word (`int64_t`). The consumer, the moved `select_wildcard__esc` body, still declares `entries` as `MojoList *`, because `for e in entries` makes the local look like a list. The assignment is therefore ill-typed. To confirm, dump the solver row for `S_scandir` and check it is in `_ret_may_hold_mixed` or marked erasable.

**Second, older defect (not the regression).** At `12ce879b62` the same repro compiles and prints garbage (`-` and `H-` for `fn2.py`, expected `ab-` and `abx-`). A generator expression returned from a call and then iterated with `for` is treated as a list. Filed separately: `bugs/CODEGEN_genexp_returned_by_call_iterates_as_list.md`. This blocks the job even after the compile error is gone, because `_StringGlobber.scandir` is exactly that shape.

**Decision needed (owner of `bugs/mid/GIR_type_solver.md`, lane `bug:GIR_type_solver`).** Two parts must both land:

1. Solver side: the return of a function whose value is a generator expression (or any iterable word) should not be erased to a tagged word at its call sites, or the call should be typed as the generator handle. This is the change that caused the regression. Claimed territory, so not edited here.
2. Codegen side (the genexp doc above): iterating a value bound from such a call must go through the generator-handle path, not `MojoList *`.

If only (1) lands, the job compiles and then produces wrong output. If only (2) lands, the regression stays and the call is still ill-typed. Recommended order: (1) first, since it removes the regression and the doc `bugs/mid/GIR_type_solver.md` already owns the erasure rules; then (2).

**Plan once decided.**

1. Dump `S_scandir`'s solver row (`mojo/tsolve`, `_ret_may_hold_mixed` contents) for the repro to confirm the mechanism.
2. Land (1) in the type-solver lane. Quick test: the repro above built and run against CPython's output.
3. Land (2) per the genexp doc.
4. Run `python3 test_glob_compiled.py` (the Done-when test). Then delete this doc and remove `disabled=` from `tools/suite.py` in one commit.
