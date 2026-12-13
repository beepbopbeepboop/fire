# FORMAL: the bare `.interpolations[i]` refusal CRASHES instead of speaking — `template_member_refusal` gets a SubscriptExpr

Found 2026-12-10 while landing the x86_64 mirror of the arm64 Template
field reads (part 6, commit 2689f4d2c on the pa-3 branch; that mirror reached
master as the pa-5 ADAPT 2d9c36175, from e66c14c98). NOT fixed there: the
part-6 doc required mirroring arm64's acceptance set EXACTLY, and arm64
crashes on this shape, so the mirror reproduces the crash. This is the
arm64-side defect, measured on both backends. Re-verified on master
2026-12-12 (the LAND-pa-3 round): `fire.py build --formal --no-prove
--backend=arm64` on the program below still ends in the same AttributeError,
raised at `formal/arm64_codegen.py` L10069 via `formal/model/strings.py`
L4101; the x86_64 arm is the identical shape at L5134.

## What I ran

```
def main(n):
    t = t"n={n}"
    printf("[%s]", t.interpolations[0])
    return 0
```

built with `fire.py build --formal --no-prove --backend=arm64` and
`--backend=x86_64` (2026-12-10, this worktree).

## What I saw

Both backends fail the build, but neither says the refusal sentence. The
build output ends in:

    AttributeError: 'SubscriptExpr' object has no attribute 'member'.
    Did you mean '.obj.member' instead of '.member'?

raised while constructing the refusal text: `formal/arm64_codegen.py`'s
`_emit_template_field` bare-element arm (the `member not in
("value", "expression", "format_spec")` raise, L10069) passes the WHOLE
SubscriptExpr (`t.interpolations[0]`) to `M.template_member_refusal`, and
that function (`formal/model/strings.py` L4101) reads `expr.member` — a
field only `MemberExpr` has. The x86_64 mirror fails identically, by
design: same arm (L5134), same shared function, same node.

Every OTHER Template field read shape refuses cleanly with the shared text
(measured the same round): `.conversion` (the whole read is a MemberExpr,
so `.member` exists; `.format_spec` is lowered on both backends since the
part-7 x86 arm in 2d9c36175, so it no longer reaches a refusal at all), a
non-literal index (the arm passes `member_node`, a MemberExpr), bare
`.strings`, `t[...]`. Only the bare `.interpolations[i]` element — where
the subscript IS the whole read — crashes.

## What I expected

The named refusal, the way every sibling shape gets it: the build fails
with `template_member_refusal`'s sentence ("... reads the field ... of a
Template value ... refused rather than read"), not a traceback.

## Why the test row does not catch it

`tstring_member_access_is_refused` (test_formal_run.py, the row for exactly
this program) expects `refuse:Template` and PASSES on both backends —
because the needle "Template" appears in the traceback's SOURCE DISPLAY of
the f-string line inside `template_member_refusal` itself
(`f"{spelled(expr)} reads the field \`{expr.member}\` of a Template "`).
The row pins "a failure whose text contains the word Template", and a crash
that happens to echo the word satisfies it. Reword that one line of the
message, or change how tracebacks display source, and the row breaks for a
reason that has nothing to do with the refusal — the anti-rot direction the
tree's `refuse_without:` rows exist for, running backwards.

## Exact next step

One decision, then a small change on both emitters at once (the text is
shared, so the two cannot drift — that is the point of the function):

1. Decide what the bare-element refusal should NAME. Two candidates, both
   measured available:
   - Pass `member_node` (`t.interpolations`) instead of the whole subscript
     at the bare-element arm — the message becomes "t.interpolations reads
     the field `interpolations` ...", which is what x86_64 said for this
     shape BEFORE the part-6 mirror (measured 2026-12-10, pre-mirror tree).
     One-line change in each emitter's `_emit_template_field`
     (`formal/arm64_codegen.py` L10069 and `formal/x86_64_codegen.py`
     L5134), no model change.
   - Or extend `template_member_refusal` to accept a SubscriptExpr (spell
     the subscript, name the field from the subscript's own member node) —
     the message names the whole read, "t.interpolations[0] reads the field
     `interpolations` ...".
2. Whichever is chosen, both emitters change in the SAME commit (the
   mirror rule), and `tstring_member_access_is_refused`'s needle is
   tightened to the actual message words (or the row joins a message-pinning
   mechanism) so it pins the sentence and not a traceback artifact.
3. Check the sibling arms while there: the `.conversion` raise passes the
   whole MemberExpr and is clean today (`.format_spec` is lowered, not
   refused, since 2d9c36175); only the bare-element path passes a node
   without `.member`.

Do NOT "fix" it on one backend only — a clean refusal on one machine and a
crash on the other is the divergence this pair of emitters exists to never
have, in the opposite direction from the part-6 bug.
