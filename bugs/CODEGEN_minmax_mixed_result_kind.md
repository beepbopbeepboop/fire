# CODEGEN: min/max whose result kind depends on the values (`max(1.5, 2)`)

`max(1.5, 2)` is `2` in CPython: the winning argument is returned as itself, so the result is an
int here. The compiled path answers `2.0`, because a double among the arguments makes the whole
fold a double (the fix for `min(3, 2.5)` in commit b98e94d04). A static double cannot say which
argument won.

Next step: a result whose kind depends on the values needs a tagged result (the same decision as
the mixed-kind parameters): the fold returns the winning word with its kind, and the consumer
reads it by that kind. Probe: `print(max(1.5, 2))`, expected `2`.
