"""GIR self-host worklist part 10 remainder: the last two CWD-relative
compiler-source lookups beside parts 1 and 2.

Part 1 removed the `'.'`/`'..'` candidates from
`gimple_codegen._selfhost_load_gimplegen_class`; part 2 made
`compiler_source_dir('<bootstrap>')` answer the baked build-time directory
instead of the CWD. Two lookups of the same class were left behind:

  * `mojo/backend_gimple/emit_funcs._selfhost_scan_gimplegen_extra_fields`
    still tried `(_src_dir, _SELFHOST_DIR, '.', '..')` for the compiler's
    implementation files. Its docstring claims the "same fallback order" as
    `_selfhost_load_gimplegen_class`, which part 1 had already changed. A
    program directory holding a `gimple_*.py` (or its parent holding one)
    would be scanned as compiler source and its `gen.<field> = <literal>`
    writes taken as GimpleGen field declarations.

  * `gimple_codegen._run_pipeline`'s self-host entry gate used a bare
    `os.path.isfile('fire_compiler.py')` when the entry filename had no
    directory component: a bare `fire.py` compiled from a directory that
    merely contains a `fire_compiler.py` copy was taken as a compiler entry
    point and triggered the GimpleGen registry seed. The sibling signal is
    now taken only from the entry file's own directory (`_sh_dir`), never
    from the process CWD. A bare filename still qualifies when the CWD *is*
    `_SELFHOST_DIR` (the `abspath('') == cwd` arm), which is the genuine
    run-from-the-repo-root shape.

Both pins are pure Python. Run: python3 test_gir_selfhost_worklist_part10_part3.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

FAILS = []


def check(cond, label):
    if cond:
        print('ok   %s' % label)
    else:
        print('FAIL %s' % label)
        FAILS.append(label)


DECOY_FIELD = '_part10_decoy_field'
DECOY_SRC = 'def _part10_decoy(gen):\n    gen.%s = 1\n' % DECOY_FIELD


def _scan_case(label, cwd_dir, root):
    import gimple_codegen as gc
    from mojo.backend_gimple import emit_funcs as ef

    saved_sd = gc._SELFHOST_DIR
    saved_cwd = os.getcwd()
    empty = os.path.join(root, 'empty_compiler_dir')
    os.makedirs(empty, exist_ok=True)
    gc._SELFHOST_DIR = empty
    try:
        ef._SELFHOST_EXTRA_FIELD_CACHE.clear()
        os.chdir(cwd_dir)
        got = ef._selfhost_scan_gimplegen_extra_fields(None)
    finally:
        os.chdir(saved_cwd)
        gc._SELFHOST_DIR = saved_sd
        ef._SELFHOST_EXTRA_FIELD_CACHE.clear()
    check(DECOY_FIELD not in got,
          'scan [%s]: decoy field absent (got %r)' % (label, sorted(got)[:4]))


def _entry_case(label, cwd_dir, filename, want, root, selfhost_dir):
    import gimple_codegen as gc

    helper = getattr(gc, '_selfhost_entry_src_dir', None)
    if helper is None:
        check(False, 'entry [%s]: gimple_codegen._selfhost_entry_src_dir exists' % label)
        return
    saved_sd = gc._SELFHOST_DIR
    saved_cwd = os.getcwd()
    gc._SELFHOST_DIR = selfhost_dir
    try:
        os.chdir(cwd_dir)
        got = helper(filename)
    finally:
        os.chdir(saved_cwd)
        gc._SELFHOST_DIR = saved_sd
    check(got == want, 'entry [%s]: _selfhost_entry_src_dir(%r) == %r (got %r)'
          % (label, filename, want, got))


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    root = tempfile.mkdtemp(dir=scratch, prefix='part10_part3_')
    saved_home = os.environ.pop('MOJO_HOME', None)
    # Silence the save/restore lint noise: MOJO_HOME is irrelevant here (the
    # helper reads the already-resolved _SELFHOST_DIR), but keep the process
    # environment exactly as found.
    try:
        # --- _selfhost_scan_gimplegen_extra_fields: no '.'/'..' candidates --
        decoy_root = os.path.join(root, 'scan')
        os.makedirs(decoy_root)
        with open(os.path.join(decoy_root, 'gimple_decoy_probe.py'), 'w') as f:
            f.write(DECOY_SRC)
        sub = os.path.join(decoy_root, 'program_dir')
        os.makedirs(sub)
        _scan_case("cwd holds gimple_*.py ('.')", decoy_root, decoy_root)
        _scan_case("cwd's parent holds it ('..')", sub, decoy_root)

        # --- _selfhost_entry_src_dir: no bare-filename CWD sibling ----------
        entry_root = os.path.join(root, 'entry')
        # A decoy "program directory": a user's own fire.py beside a stray
        # fire_compiler.py copy. NOT _SELFHOST_DIR.
        decoy_dir = os.path.join(entry_root, 'program')
        os.makedirs(decoy_dir)
        for name in ('fire.py', 'fire_compiler.py', 'gimple_codegen.py'):
            with open(os.path.join(decoy_dir, name), 'w') as f:
                f.write('# decoy\n')
        empty_compiler = os.path.join(entry_root, 'empty_compiler')
        os.makedirs(empty_compiler)

        # Bare filename from the decoy dir: the CWD copy must not qualify it.
        _entry_case('bare fire.py, cwd holds fire_compiler.py decoy',
                    decoy_dir, 'fire.py', '', root, empty_compiler)

        # Bare filename from _SELFHOST_DIR itself: the genuine repo-root shape.
        _entry_case('bare fire.py, cwd is _SELFHOST_DIR',
                    decoy_dir, 'fire.py', decoy_dir, root, decoy_dir)

        # Path-qualified entry in a real compiler-shaped tree qualifies via
        # its own directory, from any cwd.
        _entry_case('pathed fire.py in a compiler-shaped tree',
                    entry_root, os.path.join(decoy_dir, 'fire.py'),
                    decoy_dir, root, empty_compiler)

        # stage2 shape: '../fire.py' from a subdir, parent is the compiler tree.
        stage2 = os.path.join(decoy_dir, 'stage2')
        os.makedirs(stage2)
        _entry_case("stage2 shape '../fire.py'",
                    stage2, os.path.join('..', 'fire.py'), '..', root, empty_compiler)

        # A non-compiler basename never qualifies, even inside _SELFHOST_DIR.
        _entry_case('non-entry basename inside _SELFHOST_DIR',
                    decoy_dir, 'prog.mojo', '', root, decoy_dir)

        # A pathed user fire.py with no fire_compiler.py sibling: no seed.
        plain = os.path.join(entry_root, 'plain')
        os.makedirs(plain)
        with open(os.path.join(plain, 'fire.py'), 'w') as f:
            f.write('# user program\n')
        _entry_case('pathed user fire.py, no sibling',
                    entry_root, os.path.join(plain, 'fire.py'), '', root, empty_compiler)
    finally:
        if saved_home is not None:
            os.environ['MOJO_HOME'] = saved_home
        shutil.rmtree(root, ignore_errors=True)

    if FAILS:
        print('FAIL: part 10 remainder not fixed (%d check(s))' % len(FAILS))
        return 1
    print('PASS: part 10 part 3 (remainder)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
