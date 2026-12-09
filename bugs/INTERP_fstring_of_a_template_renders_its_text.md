# INTERP: `f"{template}"` renders the template's text, but `str(template)` / the compiled path give its repr

Filed 2026-12-09 while fixing the PEP 750 t-string gimple lowering (that fix
made the compiled path answer `str(template)`/`print(template)` with the
`Template(...)` repr, matching CPython 3.15 and the interpreter's own
`MojoTemplate.__str__`).

## What I ran

    def main():
        x = 7
        t = t"a {x} b"
        print(str(t))
        print(f"{t}")
        print(t)

`python3 fire.py run prog.py` — the interpreter:

    Template(strings=('a ', ' b'), interpolations=(Interpolation(7, 'x', None, '', self_documenting=False),))
    a 7 b
    Template(strings=('a ', ' b'), interpolations=(Interpolation(7, 'x', None, '', self_documenting=False),))

`fire.py build` + run the binary — the compiled path:

    Template(strings=('a ', ' b'), interpolations=(Interpolation(7, 'x', None, '', self_documenting=False),))
    Template(strings=('a ', ' b'), interpolations=(Interpolation(7, 'x', None, '', self_documenting=False),))
    Template(strings=('a ', ' b'), interpolations=(Interpolation(7, 'x', None, '', self_documenting=False),))

CPython 3.15 (`string.templatelib`) on the equivalent Template object:

    Template(strings=('a ', ' b'), interpolations=(Interpolation(7, 'x', None, ''),))
    Template(strings=('a ', ' b'), interpolations=(Interpolation(7, 'x', None, ''),))

## Why

`Interpreter._eval_fstring_field` (myinterpreter.py, in the
`isinstance(value, MojoTemplate)` branch) replaces a Template with
`value.to_string(self)` before `str()`/`repr()` run. CPython's Template
defines no `__str__` beyond `__repr__`, so an f-string field of a Template is
the repr there — and this interpreter's own `str(t)` and `String(t)` already
answer the repr, so the f-string path is the odd one out. `!r` is also
affected: `f"{t!r}"` renders `repr()` of the RENDERED text, not of the
Template.

## Expected

`f"{t}"`, `f"{t!r}"` and `str(t)` agree inside one engine, and the two engines
agree with CPython: an f-string field of a Template is its
`Template(strings=..., interpolations=...)` repr.

## Exact next step

Delete the `isinstance(value, MojoTemplate): value = value.to_string(self)`
branch from `_eval_fstring_field` (the compiled path already has no such
step) and check `MojoTemplate.to_string`: with that branch gone its only
caller is its own nested-template recursion, so either keep it as a public
convenience or remove it with the branch. Then add an `f"{t}"` line (and the
`!r` spelling) to `test_tstring_gimple.py`'s program — it compares the
compiled binary against `fire.py run` on the same text, so it fails on the
branch's presence and passes without it — and run
`python3 tools/memslot.py --gb 8 --label tstring-gimple -- python3
test_tstring_gimple.py`.
