"""The bridge lane's proof generator, shared by its tests and by the peak harness.

The bridge lane proves a comparison-only arm64 program through ONE theorem,
`eval_eq_mojo` (see `test_formal_eval_eq_mojo_bridge.py` for the argument).
`PROGRAMS` is the corpus the bridge tests generate from, and `generate_proof`
is the one place that turns a program into its bridge proof file. Both
`test_formal_eval_eq_mojo_bridge.py` and `tools/measure_proof_peaks.py`
(stem `bigbody_proof`) call it, so the proof a test checks and the proof the
harness measures cannot come from two different generators.
"""
import os

# One program per shape the ten failures had in common, kept small and
# self-contained (they do NOT read formal/examples/, which is a separate
# parser invariant with its own test).  Each is a function whose whole body is
# an `if` on a comparison, so the bridge is the only thing that can fail.
PROGRAMS = {
    # ifonly: one comparison, one `return` in each arm.
    "ifonly": "def ifonly(n):\n"
              "    if n > 0:\n"
              "        return 1\n"
              "    return 0\n",
    # condassign: the `if` assigns a local and the value is returned after it,
    # so the goal reads the variable back out of the environment.
    "condassign": "def condassign(n):\n"
                  "    x = 0\n"
                  "    if n > 0:\n"
                  "        x = 1\n"
                  "    return x\n",
    # elif3: three comparisons in one body, and the second one is only reached
    # on the fallthrough of the first.
    "elif3": "def elif3(n):\n"
             "    if n > 10:\n"
             "        return 3\n"
             "    elif n > 5:\n"
             "        return 2\n"
             "    elif n > 0:\n"
             "        return 1\n"
             "    else:\n"
             "        return 0\n",
    # bigbody: many conditions reading locals - the class the fix targets
    "bigbody": "def bigbody(n):\n"
               "    b1 = 0\n"
               "    b2 = 0\n"
               "    b3 = 0\n"
               "    b4 = 0\n"
               "    b5 = 0\n"
               "    b6 = 0\n"
               "    if (n & 1) == 1:\n"
               "        b1 = 1\n"
               "    else:\n"
               "        b1 = 0\n"
               "    if (n & 2) == 2:\n"
               "        b2 = 1\n"
               "    else:\n"
               "        b2 = 0\n"
               "    if (n & 4) == 4:\n"
               "        b3 = 1\n"
               "    else:\n"
               "        b3 = 0\n"
               "    if (n & 8) == 8:\n"
               "        b4 = 1\n"
               "    else:\n"
               "        b4 = 0\n"
               "    if (n & 16) == 16:\n"
               "        b5 = 1\n"
               "    else:\n"
               "        b5 = 0\n"
               "    if (n & 32) == 32:\n"
               "        b6 = 1\n"
               "    else:\n"
               "        b6 = 0\n"
               "    return b1 + b2 + b3 + b4 + b5 + b6\n",
}


def generate_proof(out_dir, source, name, arch="arm64"):
    """Write `source` as `<out_dir>/<name>.mojo` and compile it through the bridge lane.

    Returns the path of the proof file `compile_formal` writes
    (`<out_dir>/<name>_proof.lean`). `prove=True, check=False`: the proof is
    generated and NO Lean is started. Raises whatever `compile_formal` raises;
    callers decide whether a generator failure is an error or a report.
    """
    import formal.build as fb
    src = os.path.join(out_dir, name + ".mojo")
    with open(src, "w") as f:
        f.write(source)
    out = os.path.join(out_dir, name + ".aout")
    r = fb.compile_formal(src, arch=arch, output=out, prove=True, check=False)
    return r["proof_path"]
