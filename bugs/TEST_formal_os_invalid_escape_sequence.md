# test_formal_os.py carries an invalid escape sequence: a SyntaxWarning today, a SyntaxError tomorrow

**File:** `test_formal_os.py` lines 1669-1670 (the `group_notprovided`
docstring). Filed 2026-12-13 by the `fix-gate-formal-host-import-shapes`
round, which saw it on every tree walk; not fixed there because
`test_formal_os.py` is the subject of the `fix-gate-formal-os`
(`gate:formal-os`) claim and this doc is a report, not an edit.

## What was run

    python3 -W error::SyntaxWarning -c "import ast; ast.parse(open('test_formal_os.py').read())"

on master at `48d0d3e7` and still on the `fix-gate-formal-host-import-shapes`
branch. It also appears as a bare `SyntaxWarning` on every run that parses or
imports the file — the `formal-host-import-shapes` gate job (which walks every
`.py` in the tree) printed it six times in one 62 s run
(`/Users/mrs/net/chatgpt/claude/work-verify/build/suite-48d0d3e7e.log`).

## What was seen

    test_formal_os.py:1669: SyntaxWarning: "\`" is an invalid escape sequence.
    Such sequences will not work in the future. Did you mean "\\`"? A raw
    string is also an option.

With `-W error::SyntaxWarning` the same parse is a hard `SyntaxError`. The
docstring of `group_notprovided` quotes the refusal message with `\`` on
lines 1669-1670 (`\`os\``, `\`<name>\``), and `\`` is not a valid Python
escape: CPython has warned about invalid escapes since 3.6 and has stated
they will become a `SyntaxError` in a future release. On that day this file
stops importing, taking the `formal-os` job and every whole-tree parse with
it.

## What is expected

The docstring should quote the refusal the way the code raises it. The real
message is at `formal/model/calls.py:4266`:

    f"{name}(): `{module}` is a linked module but it exports no "

— plain backticks, no backslashes. So the `\` in the docstring is a stray
escape, not a quotation of the message.

## Exact next step

In `test_formal_os.py` lines 1669-1670, replace the four `\`` with plain
backticks (`` \`os\` `` → `` `os` ``, `` \`<name>\` `` → `` `<name>` ``), so
the docstring matches the message `formal/model/calls.py` raises. A raw
string (`r"""..."""`) is the WRONG fix here: it would keep the stray
backslashes and still misquote the message. Verify with:

    python3 -W error::SyntaxWarning -c "import ast; ast.parse(open('test_formal_os.py').read())"

(should print nothing and exit 0), then `grep -n '\\`' test_formal_os.py`
(should print nothing). Whoever lands the `formal-os` fix is already in this
file and can carry this one-line change; do not file it twice.
