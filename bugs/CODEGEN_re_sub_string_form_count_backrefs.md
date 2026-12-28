# CODEGEN: re.sub's replacement-STRING form ignores `count` and never expands `\1`

Found 2026-12-28 while fixing the callback form of the re.sub-callback gap
in the self-host dump-match work's compiled-path gaps. The callback
form now rides the run-time pattern handle (`_re_sub`); the replacement-STRING
form was left on the static-table/POSIX arms, and those arms lack two features
CPython's `re.sub` has — while the handle path the callback form now uses has
BOTH.

## What was run

```python
import re

def main():
    r = re.compile(r'(\w)')
    print(r.sub(r'\1\1', 'ab'))               # handle path
    print(re.sub(r'(\w)', r'\1\1', 'ab'))     # module form
    print(re.sub(r'[0-9]+', '#', 'a1b22c333', 2))   # module form + count
    print(r.sub('#', 'a1b22c333', 2))         # handle path + count

main()
```

CPython (the third line warns about positional count but obeys it):

    aabb
    aabb
    a#b#c333
    ##b22c333

Compiled (GIMPLE backend):

    aabb          <- handle path expands \1 correctly
    \1\1\1\1      <- module form: template copied verbatim, per match
    a#b#c#        <- module form: count IGNORED (3 replacements, want 2)
    ##b22c333     <- handle path honors count

Pre-existing on HEAD (the module form's lowering is unchanged by the item-1
fix; the runtime's own comments admit "No backreference support in repl, same
as mojo_re_sub_str").

## Why

* `mojo_regex_sub_str` (static tables) and `mojo_re_sub_str` (POSIX) copy the
  replacement text as-is per match — no `_re_expand` call, no count parameter.
* The codegen's module-form lowering (`emit_methods.py`'s `re.sub` arm) passes
  only pattern/repl/src; a positional `count` (args[3]) is dropped before it
  reaches any runtime function.
* The handle path (`_re_sub`, reached by `pat.sub(repl, src)` and now by
  `re.sub(pat, cb, src)`) does both: `_re_expand` for the template, `a2` as
  count.

## Expected

CPython's four lines above.

## Exact next step

The consolidation the callback fix started: route the module form's
replacement-STRING call through the same `_re_sub` entry —
`mojo_re_compile(pattern)` + `mojo_re_call(pat, "sub", [repl_str, subj,
count], NULL)` — exactly as the callback form now does (`emit_methods.py`'s
`re.sub` arm; the args packing is already written there). `_re_sub` handles
the template (backreferences, `\g<name>`) and count, so both gaps close with
one routing and the string form's two runtime entry points
(`mojo_regex_sub_str`/`mojo_re_sub_str`) lose their last callers.

Before landing it, measure the cost the static-table path exists to avoid:
the compiler's own source calls `re.sub` with literal patterns in
`replace_multiline_strings` (fire_compiler.py — the `"""[\s\S]*?"""` shape)
and elsewhere; runtime `fre_compile` per call is microseconds, but the
self-host build calls these paths per file. If the probe shows a real
self-host slowdown, the alternative is narrower: add `count` to the two string
entry points and call `_re_expand` from `mojo_regex_sub_str` (it is in the
same file) — two features, two edits, no routing change.

Test: the four-line program above as a `tools/ratchet_cases/` entry, plus
`re.sub(pat, repl, src, count=2)` keyword spelling if the dialect's re.sub
arm grows kwargs handling (it ignores kwargs today).