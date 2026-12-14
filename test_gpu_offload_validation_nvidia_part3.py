"""Pinning regression for GPU offload validation NVIDIA part 3: the Modular
`--target-accelerator` and `--emit` spellings on `fire.py build`.

Before this change the flag was not recognised at all when it came before the
input file (it was taken as the input filename: `Error reading
--target-accelerator`), and when it came after the input file it was consumed
as program argv, so a cross-compile request quietly produced a host run.

The four acceptance bullets, each pinned here:

- `build --target-accelerator nvidia:sm_90a hello.mojo` builds and the binary
  prints `hi`, with the flag before OR after the input file.
- `build --target-accelerator nvidia:sm_90a --emit asm kern.mojo` exits 0 with
  PTX containing `.entry` for the kernel on stdout, and does not run the
  program (its `main` output never appears).
- `--target-accelerator amdgpu:gfx942` and `--emit llvm` exit 2 naming the
  offending value and produce no binary.
- `run hello.mojo --target-accelerator nvidia:sm_90a` is refused (exit 2), not
  a silent host run; the flag is a `build` flag.

Every build runs under `tools/memslot.py --gb 8`. Binaries go in a temp dir
that is removed afterwards.

Quick test: this file only.
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
from exec_budget import SWEEP_TIMEOUT_S, run_captured  # noqa: E402

HELLO_SRC = """\
def main():
    print("hi")
"""

KERNEL_SRC = """\
from std.memory import UnsafePointer


@gpu
def kern(out: UnsafePointer[Float32, MutAnyOrigin], n: Int):
    out[0] = 1.0


def main():
    print("ran-host")
"""


def _run(args, label):
    """Run `fire.py` with `args` under the 8 GB memslot wrapper."""
    cmd = [sys.executable, str(ROOT / "tools" / "memslot.py"),
           "--gb", "8", "--label", label, "--",
           sys.executable, str(ROOT / "fire.py")] + list(args)
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                          timeout=SWEEP_TIMEOUT_S)


class NvidiaTargetAcceleratorTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="p3-", dir=ROOT / ".tmp"))
        self.hello = self.tmp / "hello.mojo"
        self.hello.write_text(HELLO_SRC)
        self.kern = self.tmp / "kern.mojo"
        self.kern.write_text(KERNEL_SRC)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_accelerator_before_input_builds_and_runs(self):
        out = self.tmp / "hello_before"
        r = _run(["build", "--target-accelerator", "nvidia:sm_90a",
                  "-o", str(out), str(self.hello)], "p3-before")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("--target-accelerator", r.stderr)
        b = run_captured([str(out)],  text=True)
        self.assertEqual(b.returncode, 0, b.stderr)
        self.assertEqual(b.stdout.strip(), "hi")

    def test_accelerator_after_input_builds_and_runs(self):
        out = self.tmp / "hello_after"
        r = _run(["build", str(self.hello),
                  "--target-accelerator=nvidia:sm_90a", "-o", str(out)],
                 "p3-after")
        self.assertEqual(r.returncode, 0, r.stderr)
        b = run_captured([str(out)],  text=True)
        self.assertEqual(b.returncode, 0, b.stderr)
        self.assertEqual(b.stdout.strip(), "hi")

    def test_emit_asm_writes_ptx_and_does_not_run(self):
        out = self.tmp / "kern_bin"
        r = _run(["build", "--target-accelerator", "nvidia:sm_90a",
                  "--emit", "asm", str(self.kern), "-o", str(out)],
                 "p3-emit-asm")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"\.visible \.entry shared_kernel_[0-9a-f]{8}\(")
        self.assertIn(".target sm_", r.stdout)
        # Parsed, not run: the program's own output never appears, and no
        # host binary is written.
        self.assertNotIn("ran-host", r.stdout)
        self.assertFalse(out.exists())

    def test_amdgpu_accelerator_refused_by_name(self):
        out = self.tmp / "amd_bin"
        r = _run(["build", "--target-accelerator", "amdgpu:gfx942",
                  "-o", str(out), str(self.hello)], "p3-amd")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("amdgpu:gfx942", r.stderr)
        self.assertFalse(out.exists())

    def test_emit_llvm_refused_by_name(self):
        out = self.tmp / "llvm_bin"
        r = _run(["build", "--target-accelerator", "nvidia:sm_90a",
                  "--emit", "llvm", "-o", str(out), str(self.kern)],
                 "p3-emit-llvm")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("llvm", r.stderr)
        self.assertFalse(out.exists())

    def test_run_with_accelerator_is_refused_not_host_run(self):
        r = _run(["run", str(self.hello),
                  "--target-accelerator", "nvidia:sm_90a"], "p3-run")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        # Whole-line match: memslot's own "child exit" report contains "hi".
        self.assertNotIn("hi", r.stdout.splitlines())
        self.assertIn("--target-accelerator", r.stderr)


if __name__ == "__main__":
    unittest.main()
