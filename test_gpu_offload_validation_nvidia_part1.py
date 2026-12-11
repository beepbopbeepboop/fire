"""Pinning regression for GPU offload validation NVIDIA part 1: the A100
target descriptor and the `max.gpu.host.info` module spelling.

`compile_offload_bundle_order.mojo` passes `A100.target` to
`compile_info[..., target=...]`; part 1 only makes that descriptor exist and
resolve, on both paths:

- `from max.gpu.host.info import A100` must resolve (it used to raise
  `ModuleNotFoundError: No module named 'max'`: the alias table only
  canonicalised the exact spelling `max.gpu.host`).
- `from std.gpu.host.info import A100` must bind the real descriptor on the
  interpreter (it used to bind the auto-stub integer `0`).
- `A100.target` must render as an NVIDIA target, never `0`.
- `GPUInfo.from_name['sm_90']()` must still resolve on the interpreter.
- The COMPILED path must build the same probe and print the same rendering
  (the compiled definition, not a stub).

Quick test: this file only.

Run budgets: the runs are CPU-bounded (`exec_budget.run_captured`), not
wall-clocked. Measured at HEAD on 2026-12-11: a warm `fire.py run` of a tiny
program is 0.16 s of CPU (1.1 s on a cold .pyc), so the interpreter run gets
`RUN_INTERP_CPU_S = 20`, about 100x that warm worst case. The compiled probe
binary runs in 0.004-0.02 s of CPU and keeps the default `RUN_CPU_BUDGET_S`.
The compile (`fire.py build`) keeps its wall budget `BUILD_TIMEOUT`.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from exec_budget import run_captured

ROOT = Path(__file__).resolve().parent

RUN_INTERP_CPU_S = 20
BUILD_TIMEOUT = 600

PROBE_MAX = """\
from max.gpu.host.info import A100


def main():
    print(A100.target)
"""

PROBE_STD = """\
from std.gpu.host.info import A100


def main():
    print(A100.target)
"""

PROBE_FROM_NAME = """\
from max.gpu.host import DeviceContext, DeviceBuffer, GPUInfo


def main():
    ctx = DeviceContext()
    info = GPUInfo.from_name['sm_90']()
    print('ok')
"""


def _tmp_source(src, suffix=".mojo"):
    (ROOT / ".tmp").mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", suffix=suffix, delete=False, dir=ROOT / ".tmp"
    ) as f:
        f.write(src)
        return Path(f.name)


def _fire_run(src, label):
    """`fire.py run` on `src` (the interpreter), returning the process."""
    path = _tmp_source(src)
    try:
        return run_captured(
            [sys.executable, "fire.py", "run", str(path)],
            cwd=ROOT,
            cpu_s=RUN_INTERP_CPU_S,
        )
    finally:
        path.unlink(missing_ok=True)


def _build_and_run_compiled(src, stem):
    """`fire.py build` then run the binary. `build` rather than bare
    `fire.py <file>`, because the bare form silently falls back to the
    interpreter when the compile fails, and that would hide the compiled
    backend never resolving the import."""
    path = _tmp_source(src)
    binary = ROOT / ".tmp" / stem
    binary.unlink(missing_ok=True)
    try:
        built = subprocess.run(
            [
                sys.executable,
                "tools/memslot.py",
                "--gb",
                "8",
                "--label",
                stem,
                "--",
                sys.executable,
                "fire.py",
                "build",
                "-o",
                str(binary),
                str(path),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=BUILD_TIMEOUT,
        )
        if built.returncode != 0:
            return built, None
        ran = run_captured([str(binary)], cwd=ROOT)
        return built, ran
    finally:
        path.unlink(missing_ok=True)
        binary.unlink(missing_ok=True)


def _names_nvidia_target(stdout):
    """The rendering names an NVIDIA target and is not the auto-stub `0`."""
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if len(lines) != 1:
        return False
    line = lines[0]
    return line != "0" and "nvidia" in line.lower()


class TestA100TargetDescriptorPart1(unittest.TestCase):
    def test_max_spelling_resolves_and_names_nvidia_target(self):
        r = _fire_run(PROBE_MAX, "gpu-nvidia-part1-max-interp")
        self.assertEqual(
            r.returncode, 0,
            msg=f"max.gpu.host.info must resolve\n"
                f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertNotIn("Traceback", r.stderr)
        self.assertTrue(
            _names_nvidia_target(r.stdout),
            msg=f"A100.target must render as an NVIDIA target, got:\n{r.stdout!r}",
        )

    def test_std_spelling_binds_the_real_descriptor(self):
        r = _fire_run(PROBE_STD, "gpu-nvidia-part1-std-interp")
        self.assertEqual(
            r.returncode, 0,
            msg=f"std.gpu.host.info must resolve\n"
                f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertTrue(
            _names_nvidia_target(r.stdout),
            msg=f"std spelling must bind the descriptor, not the stub 0; "
                f"got:\n{r.stdout!r}",
        )

    def test_both_spellings_render_identically(self):
        r_max = _fire_run(PROBE_MAX, "gpu-nvidia-part1-max-same")
        r_std = _fire_run(PROBE_STD, "gpu-nvidia-part1-std-same")
        self.assertEqual(r_max.stdout, r_std.stdout)

    def test_gpuinfo_from_name_still_resolves(self):
        r = _fire_run(PROBE_FROM_NAME, "gpu-nvidia-part1-fromname")
        self.assertEqual(
            r.returncode, 0,
            msg=f"GPUInfo.from_name['sm_90']() must still resolve\n"
                f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}",
        )
        self.assertIn("ok", r.stdout)

    def test_compiled_path_builds_and_names_nvidia_target(self):
        built, ran = _build_and_run_compiled(PROBE_MAX, "gpu-nvidia-part1-compiled")
        self.assertEqual(
            built.returncode, 0,
            msg="compiled backend must build the max.gpu.host.info probe\n"
                f"stdout:\n{built.stdout}\nstderr:\n{built.stderr}",
        )
        self.assertEqual(
            ran.returncode, 0,
            msg=f"compiled binary must run\nstdout:\n{ran.stdout}\n"
                f"stderr:\n{ran.stderr}",
        )
        self.assertTrue(
            _names_nvidia_target(ran.stdout),
            msg=f"compiled A100.target must render as an NVIDIA target, got:\n"
                f"{ran.stdout!r}",
        )


if __name__ == "__main__":
    unittest.main()
