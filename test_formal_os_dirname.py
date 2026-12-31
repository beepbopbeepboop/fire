#!/usr/bin/env python3
"""Regression: dirname (tuple index in a string-list context) must compile.

gate-formal-os: key_text.note() marked an integer subscript index as text
when the container held text elements, so `h[0]` in os.path.dirname (where
`h` is the tuple result of split()) was refused as "string index on
unstated-shape base" and dirname was dropped from the os_path dylib.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, "fire.py")


def main():
    with tempfile.TemporaryDirectory() as tmpdir:
        src = os.path.join(tmpdir, "t.mojo")
        out = os.path.join(tmpdir, "t")
        with open(src, "w") as f:
            f.write(
                "from os.path import dirname\n"
                "\n"
                "def main():\n"
                "    print(dirname(\"a/b/c\"))\n"
            )
        r = subprocess.run(
            [sys.executable, FIRE, "build", "--formal", "--no-prove",
             "-o", out, src],
            capture_output=True, text=True)
        if r.returncode != 0:
            print("FAIL: build failed")
            print((r.stdout + r.stderr)[-2000:])
            return 1
        r2 = subprocess.run([out], capture_output=True, text=True)
        got = r2.stdout.strip()
        if r2.returncode != 0 or got != "a/b":
            print("FAIL: bad run", r2.returncode, repr(r2.stdout), repr(r2.stderr))
            return 1
        print("PASS")
        return 0


if __name__ == "__main__":
    sys.exit(main())
