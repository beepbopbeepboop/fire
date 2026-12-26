#!/usr/bin/env python3
"""Regression: `+`/`+=` on two Templates lowers to mojo_template_concat.

Split from `bugs/hard/TSTRING_what_differs_from_the_languages.md` part10.
The formal operator table used to refuse `+` on a Template even though the
runtime provides `mojo_template_concat`; the fix lowers the shape in both
emitters (binop and aug-assign) and allows it in string_binary_refusal.

Acceptance (from the bug doc): builds on arm64 and x86_64 with
formal.first_build, runs, exits 0, and matches CPython's output. The `+`
case is also covered by test_formal_tstring_differs.py:concat; this test
pins the augmented-assignment path, which goes through a separate lowering
in each emitter.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ARCHS = ("arm64", "x86_64")
BUILD_TIMEOUT = 600
TMPDIR = os.path.join(HERE, ".tmp")

# Each case: (source, expected-stdout-or-None meaning "match CPython").
CASES = {
    # Augmented assignment: exercises the augassign lowering (a distinct
    # code path from plain BinOp in both arm64 and x86_64 emitters).
    "concat_augassign": (
        'a = t"a{1}"\n'
        'b = t"b"\n'
        'a += b\n'
        'print(a)\n',
        None,
    ),
}


def _run(name, source, expected, arch):
    os.makedirs(TMPDIR, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tstring_aug_", dir=TMPDIR) as folder:
        src = os.path.join(folder, "p.py")
        with open(src, "w") as f:
            f.write(source)
        if expected is None:
            by = subprocess.run([sys.executable, src], capture_output=True,
                                text=True)
            expected = by.stdout
            want_rc = by.returncode
        else:
            want_rc = 0
        out = os.path.join(folder, "p." + arch)
        try:
            r = subprocess.run(
                [sys.executable, "-m", "formal.first_build", arch, out, src],
                capture_output=True, text=True, cwd=HERE, timeout=BUILD_TIMEOUT)
        except subprocess.TimeoutExpired:
            return f"build timed out after {BUILD_TIMEOUT}s"
        if r.returncode != 0:
            tail = (r.stdout + r.stderr).strip().splitlines()[-6:]
            return "did not build:\n  " + "\n  ".join(tail)
        run = subprocess.run([out], capture_output=True, text=True, timeout=60)
        if run.returncode != want_rc:
            return f"exit {run.returncode}, want {want_rc}: {run.stderr.strip()}"
        if run.stdout != expected:
            return f"stdout mismatch:\n  got:  {run.stdout!r}\n  want: {expected!r}"
        return None


def _link_line_scan_failure():
    """The link-line scan must name the helper for `+=` as well as `+`.

    Both spellings desugar onto `mojo_template_concat` in the emitters, so
    the pre-pass that decides which runtime symbols an image names has to
    see the augmented form too. The `+` case is the BinaryOp arm; `AugAssignStmt`
    is a separate node the walk has to recognise.
    """
    from types import SimpleNamespace
    import fire_compiler as F
    from formal import build as formal_build
    from formal import model as M
    tlit = F.TstringLiteral(parts=[("lit", "a", "", ""),
                                   ("expr", "1", "", "")])
    body = [
        F.AssignStmt(target=F.IdentExpr(name="a"), value=tlit),
        F.AugAssignStmt(target=F.IdentExpr(name="a"), op="+",
                        value=F.IdentExpr(name="b")),
    ]
    calls = formal_build._runtime_word_calls([SimpleNamespace(body=body)])
    if M.TSTRING_CONCAT_HELPER not in calls:
        return f"link-line scan omitted {M.TSTRING_CONCAT_HELPER} for `+=`"
    return None


def main():
    failures = []
    for name, (source, expected) in CASES.items():
        for arch in ARCHS:
            err = _run(name, source, expected, arch)
            if err is None:
                print(f"  PASS  {name} [{arch}]")
            else:
                print(f"  FAIL  {name} [{arch}]: {err}")
                failures.append((name, arch))
    scan_err = _link_line_scan_failure()
    if scan_err is None:
        print("  PASS  link_line_scan")
    else:
        print(f"  FAIL  link_line_scan: {scan_err}")
        failures.append(("link_line_scan", "-"))
    total = len(CASES) * len(ARCHS) + 1
    print(f"tstring concat augassign: PASS={total - len(failures)} FAIL={len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
