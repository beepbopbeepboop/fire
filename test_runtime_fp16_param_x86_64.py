#!/usr/bin/env python3
"""Regression test: `mojo_half_to_bits` must compile for x86_64 clang.

Commit 5472e2f40 declared `mojo_half_to_bits(__fp16 v)`. On non-ARM clang
targets (measured: x86_64 Apple and Linux triples, riscv64) `__fp16` is
rejected in parameter position — "parameters cannot have __fp16 type" —
so every cold x86_64 `fire_runtime.c` build failed, taking the
`x86-examples` gate job (and every formal x86_64 link through
`formal/link.py::get_runtime_object_path`) with it. The runtime now spells
that parameter `mojo_fp16_param_t`, an alias of `_Float16` exactly on the
clang targets that reject `__fp16` there.

This pins the two halves of the fix:

1. `runtime/fire_runtime.c` compiles for x86_64 (the exact command that
   failed before the fix), and
2. a caller holding a plain `__fp16` local still passes it to
   `mojo_half_to_bits` — the two spellings are the same type in value
   positions, so existing `__fp16` callers must not need a cast.

Darwin-only: cross-compiling the runtime needs `-arch x86_64` clang and
the matching SDK headers. Elsewhere the test skips rather than guessing
at a target triple/sysroot.

Run: python3 test_runtime_fp16_param_x86_64.py
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402

RUNTIME_C = os.path.join(HERE, "runtime", "fire_runtime.c")
RUNTIME_DIR = os.path.join(HERE, "runtime")

_CALLER = """\
#include <stdint.h>
#include "fire_runtime.h"
int64_t caller_bits(void) {
    __fp16 v = (__fp16)-1.5;
    return mojo_half_to_bits(v);
}
"""

_CLANG = shutil.which("clang")
_SUPPORTED = sys.platform == "darwin" and _CLANG is not None


def _clang_x86_64(args, **kw):
    return subprocess.run([_CLANG, "-arch", "x86_64", *args],
                          capture_output=True, text=True,
                          timeout=COMPILE_TIMEOUT_S, **kw)


@unittest.skipUnless(_SUPPORTED, "needs darwin clang (see module docstring)")
class TestFp16ParamX8664(unittest.TestCase):
    def test_fire_runtime_compiles_for_x86_64(self):
        """The cold x86_64 runtime build that used to die on
        `mojo_half_to_bits(__fp16)` now succeeds."""
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as td:
            obj = os.path.join(td, "fire_runtime_x86_64.o")
            r = _clang_x86_64(["-c", RUNTIME_C, "-o", obj, "-O2"])
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertTrue(os.path.exists(obj))

    def test_fp16_local_passes_to_mojo_half_to_bits(self):
        """A `__fp16` local/cast (accepted on every target) converts to the
        alias-spelled parameter with no caller change."""
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as td:
            src = os.path.join(td, "caller.c")
            with open(src, "w") as fh:
                fh.write(_CALLER)
            r = _clang_x86_64([f"-I{RUNTIME_DIR}", "-fsyntax-only", src])
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
