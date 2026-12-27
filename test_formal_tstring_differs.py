#!/usr/bin/env python3
"""Per-part quick tests for the formal-backend parts of
`bugs/hard/TSTRING_what_differs_from_the_languages.md`.

Each formal part split from that doc names one case here:

    python3 test_formal_tstring_differs.py mojo_source
    python3 test_formal_tstring_differs.py iterate_template
    python3 test_formal_tstring_differs.py iterate_list
    python3 test_formal_tstring_differs.py bare_fields
    python3 test_formal_tstring_differs.py bare_fields_empty
    python3 test_formal_tstring_differs.py bare_fields_records
    python3 test_formal_tstring_differs.py concat
    python3 test_formal_tstring_differs.py spec_field
    python3 test_formal_tstring_differs.py spec_field_runtime

Each program is built by the typed first build (`formal.first_build`) on
arm64 and x86_64, run, and compared against CPython on the same source (or
the hardcoded Mojo-language text for the `.mojo` case). A build that refuses
is a failure, as is a run whose stdout or exit status differs.

    python3 tools/memslot.py --gb 8 --label tstring-formal -- \\
        python3 test_formal_tstring_differs.py <case>
"""
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from exec_budget import BudgetExceeded, run_captured, wall_run_lines

HERE = os.path.dirname(os.path.abspath(__file__))
ARCHS = ("arm64", "x86_64")
BUILD_TIMEOUT = 600

#: `name -> (files, target, expected stdout or None for CPython's)`.
PROGRAMS = {
    # A `.mojo` t-string is rendered written text, not a Python Template.
    "mojo_source": ({
        "p.mojo": "def main():\n"
                  "    x = 3\n"
                  "    print(t\"v={x}!\")\n"
                  "    print(String(t\"v={x}!\"))\n",
    }, "p.mojo", "v=3!\nv=3!\n"),
    # Iterating a Template yields its non-empty literal chunks and its
    # interpolations (CPython's Template.__iter__).
    "iterate_template": ({
        "p.py": "t = t\"n={5}\"\n"
                "for part in t:\n"
                "    print(part)\n",
    }, "p.py", None),
    # Iterating a LIST is untouched by the Template arm: the frame-blob
    # walk reads the blob's own count, and the element prints as the
    # integer it is (the acceptance's "non-Template iterables stay
    # untouched" half, pinned end-to-end through the same harness).
    "iterate_list": ({
        "p.py": "for x in [10, 20, 30]:\n"
                "    print(x)\n",
    }, "p.py", None),
    # The bare fields are sequences: .strings (tuple of text), .interpolations
    # (tuple of Interpolation) and .values (tuple of interpolation values).
    "bare_fields": ({
        "p.py": "t = t\"n={5}\"\n"
                "xs = t.strings\n"
                "ys = t.interpolations\n"
                "vs = t.values\n"
                "print(len(xs), len(ys), len(vs))\n"
                "print(xs[0], xs[1])\n"
                "print(ys[0].value)\n"
                "print(vs[0])\n",
    }, "p.py", None),
    # The empty half of the same three fields: a t-string with no fields has
    # one chunk and EMPTY interpolations/values tuples, so `len` answers 0,
    # the tuples are falsy (CPython's `bool(())` is False, where the word
    # itself — a heap address — is always truthy), and the strings tuple
    # still reads. Pins the count-at-offset-8 read and the truthiness row
    # together: a blob-shaped read would take the data pointer for a count.
    "bare_fields_empty": ({
        "p.py": "t = t\"abc\"\n"
                "xs = t.strings\n"
                "ys = t.interpolations\n"
                "vs = t.values\n"
                "print(len(xs), len(ys), len(vs))\n"
                "print(1 if ys else 0, 1 if vs else 0, 1 if xs else 0)\n"
                "print(xs[0])\n",
    }, "p.py", None),
    # The record members off a NAME-bound interpolations tuple, and the
    # record/values prints: `ys[0].value`/`.expression`/`.format_spec` are
    # the record's own field loads (the same offsets the direct
    # `<T>.interpolations[i].<member>` shape uses), `print(ys[0])` is the
    # runtime's registered-Interpolation repr (CPython's `print` of it), and
    # negative indices wrap over the tuple's own count.
    "bare_fields_records": ({
        "p.py": "t = t\"a{1}b{2}c\"\n"
                "ys = t.interpolations\n"
                "vs = t.values\n"
                "print(ys[0].value, ys[1].value)\n"
                "print(ys[1].expression, ys[0].format_spec)\n"
                "print(ys[0])\n"
                "print(vs[-1])\n",
    }, "p.py", None),
    # Template + Template concatenates (the interpreter's MojoTemplate.__add__
    # and test_tstring_gimple's CPython-3.15 oracle both agree).
    "concat": ({
        "p.py": "a = t\"a{1}\"\n"
                "b = t\"b\"\n"
                "print(a + b)\n",
    }, "p.py", None),
    # A format spec with its own replacement field is evaluated before the
    # Interpolation is built: `t"{x:>{w}}"` holds the spec `>5`.
    "spec_field": ({
        "p.py": "x = 42\n"
                "w = 5\n"
                "print(t\"{x:>{w}}\")\n",
    }, "p.py", None),
    # The nested spec field may be a value only known at run time (a function
    # parameter), where the substituted spec `>3` cannot be folded at build.
    "spec_field_runtime": ({
        "p.py": "def show(v, width):\n"
                "    print(t\"{v:>{width}}\")\n"
                "\n"
                "show(7, 3)\n",
    }, "p.py", None),
}


def _write(folder, files):
    for name, text in files.items():
        with open(os.path.join(folder, name), "w") as f:
            f.write(text)


def _run(files, target, arch, expected, root):
    with tempfile.TemporaryDirectory(prefix="tstring_", dir=root) as folder:
        _write(folder, files)
        source = os.path.join(folder, target)
        if expected is None:
            by = run_captured([sys.executable, target], cwd=folder, text=True)
            expected = by.stdout
            want_rc = by.returncode
        else:
            want_rc = 0
        out = os.path.join(folder, "p." + arch)
        try:
            r = subprocess.run(
                [sys.executable, "-m", "formal.first_build", arch, out, source],
                capture_output=True, text=True, cwd=HERE, timeout=BUILD_TIMEOUT)
        except subprocess.TimeoutExpired:
            return f"build timed out after {BUILD_TIMEOUT}s"
        if r.returncode:
            return ("did not build: " + (r.stderr or r.stdout).strip()[-600:]
                    + f"; want {expected!r}")
        try:
            ran = run_captured([out], cwd=folder, text=True)
        except BudgetExceeded as e:
            return str(e)
        if ran.returncode != want_rc or ran.stdout != expected:
            return (f"printed {ran.stdout[:600]!r}, exit {ran.returncode}; "
                    f"want {expected[:600]!r}, exit {want_rc}")
    return None


def main() -> int:
    wanted = set(sys.argv[1:])
    unknown = wanted - set(PROGRAMS)
    if unknown:
        print(f"unknown case(s): {sorted(unknown)}", file=sys.stderr)
        return 2
    bare = wall_run_lines(__file__)
    failed = 0
    if bare:
        failed += 1
        print(f"  FAIL  every_run_is_cpu_bounded: {bare}")
    root = os.path.join(HERE, ".tmp")
    os.makedirs(root, exist_ok=True)
    jobs = [(name, arch) for name in PROGRAMS
            if not wanted or name in wanted for arch in ARCHS]
    with ThreadPoolExecutor(4) as pool:
        for (name, arch), why in zip(
                jobs, pool.map(
                    lambda t: _run(PROGRAMS[t[0]][0], PROGRAMS[t[0]][1],
                                   t[1], PROGRAMS[t[0]][2], root), jobs)):
            if why:
                failed += 1
                print(f"  FAIL  {name} [{arch}]: {why}")
    print(f"formal tstring differs: PASS={len(jobs) - failed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
