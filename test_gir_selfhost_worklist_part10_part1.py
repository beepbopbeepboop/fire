"""GIR self-host worklist part 10 part 1: `_selfhost_load_gimplegen_class` must not
look for `gimple_codegen.py` relative to the process CWD.

`gimple_codegen._selfhost_load_gimplegen_class(_src_dir)` tries
`(_src_dir, _SELFHOST_DIR, '.', '..')`. The last two entries are the process CWD and
its parent: a directory that happens to hold a `gimple_codegen.py` (a program's own
directory, a scratch copy) would be parsed as the compiler's GimpleGen source. The
source directory is either the one the caller resolved (`_src_dir`) or the compiler's
own (`_SELFHOST_DIR`); nothing else.

This test pins the failure: with `_src_dir=None`, `_SELFHOST_DIR` pointed at an empty
directory, and the CWD (or its parent) holding a copy of `gimple_codegen.py`, the
function must return None. Pure Python, no binary; runs in a few seconds.

Run: python3 test_gir_selfhost_worklist_part10_part1.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def _check(label, cwd_dir, decoy_root):
    import gimple_codegen as gc
    saved_sd = gc._SELFHOST_DIR
    saved_cwd = os.getcwd()
    empty = os.path.join(decoy_root, 'empty_compiler_dir')
    os.makedirs(empty, exist_ok=True)
    gc._SELFHOST_DIR = empty
    try:
        os.chdir(cwd_dir)
        got = gc._selfhost_load_gimplegen_class(None)
    finally:
        os.chdir(saved_cwd)
        gc._SELFHOST_DIR = saved_sd
    if got is not None:
        print('FAIL [%s]: GimpleGen was loaded from the CWD-relative decoy' % label)
        return False
    print('ok   [%s]: no CWD-relative gimple_codegen.py is consulted' % label)
    return True


def main() -> int:
    src = os.path.join(HERE, 'gimple_codegen.py')
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    root = tempfile.mkdtemp(dir=scratch, prefix='part10_part1_')
    try:
        # Decoy: a copy of the real file directly in `root`, and a sub-directory
        # used as CWD so the '..' candidate is the one that would match.
        shutil.copy(src, os.path.join(root, 'gimple_codegen.py'))
        sub = os.path.join(root, 'program_dir')
        os.makedirs(sub)
        ok = _check("cwd holds gimple_codegen.py ('.')", root, root)
        ok = _check("cwd's parent holds it ('..')", sub, root) and ok
    finally:
        shutil.rmtree(root, ignore_errors=True)
    if not ok:
        print('FAIL: part 10 part 1 not fixed')
        return 1
    print('PASS: part 10 part 1')
    return 0


if __name__ == '__main__':
    sys.exit(main())
