"""GIR self-host worklist part 10 part 2 (baking): the build-time half of
`module_loader.compiler_source_dir('<bootstrap>')`.

`test_gir_selfhost_worklist_part10_part2.py` pins that the CWD is never the answer.
This file pins the mechanism that replaces it:

  * `gimple_codegen.bake_build_source_dir` rewrites module_loader's single
    `BUILD_SOURCE_DIR = ''` line to the compiler's source directory, only for the
    compiler's own module_loader.py, and raises when the placeholder is not
    exactly once in that file;
  * `module_loader.compiler_source_dir('<bootstrap>')` answers `MOJO_HOME` when it
    is set, else `BUILD_SOURCE_DIR`, else raises; CPython paths are unchanged.

Pure Python; needs no binary. Run: python3 test_gir_selfhost_worklist_part10_part2_bake.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

FAILS = []


def check(cond: bool, label: str) -> None:
    if cond:
        print('ok   %s' % label)
    else:
        print('FAIL %s' % label)
        FAILS.append(label)


def make_compiler_tree(root: str) -> str:
    """A directory shaped like the compiler's source tree: the real
    module_loader.py plus the two siblings that identify it."""
    shutil.copy(os.path.join(HERE, 'module_loader.py'), os.path.join(root, 'module_loader.py'))
    for name in ('fire_compiler.py', 'gimple_codegen.py'):
        with open(os.path.join(root, name), 'w') as f:
            f.write('# stub\n')
    return os.path.join(root, 'module_loader.py')


def main() -> int:
    import module_loader as ml
    import gimple_codegen as gc

    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    root = tempfile.mkdtemp(dir=scratch, prefix='part10_part2_bake_')
    saved_home = os.environ.pop('MOJO_HOME', None)
    saved_bsd = ml.BUILD_SOURCE_DIR
    try:
        # --- bake_build_source_dir -------------------------------------------
        tree = os.path.join(root, 'tree')
        os.makedirs(tree)
        mod_path = make_compiler_tree(tree)
        with open(mod_path) as f:
            src = f.read()
        baked = gc.bake_build_source_dir(src, mod_path)
        want = "BUILD_SOURCE_DIR = '" + tree + "'"
        lines = baked.split('\n')
        check(sum(1 for ln in lines if ln == want) == 1,
              'bake: the placeholder is replaced by the compiler source directory')
        check("BUILD_SOURCE_DIR = ''" not in lines,
              'bake: no placeholder line survives the rewrite')
        check(baked.count('BUILD_SOURCE_DIR = ') == src.count('BUILD_SOURCE_DIR = '),
              'bake: only the one line changes')

        # A file that is not the compiler's module_loader.py is returned unchanged.
        other = os.path.join(root, 'other', 'module_loader.py')
        os.makedirs(os.path.dirname(other))
        with open(other, 'w') as f:
            f.write(src)
        check(gc.bake_build_source_dir(src, other) == src,
              'bake: a module_loader.py without the compiler siblings is left alone')
        check(gc.bake_build_source_dir(src, os.path.join(tree, 'emit_resolve.py')) == src,
              'bake: any other module is left alone')

        # Placeholder missing or duplicated in the compiler's own file: refuse.
        try:
            gc.bake_build_source_dir(src.replace("BUILD_SOURCE_DIR = ''", "X = 1"), mod_path)
            check(False, 'bake: a missing placeholder raises')
        except RuntimeError:
            check(True, 'bake: a missing placeholder raises')
        try:
            gc.bake_build_source_dir(src + "\nBUILD_SOURCE_DIR = ''\n", mod_path)
            check(False, 'bake: a duplicated placeholder raises')
        except RuntimeError:
            check(True, 'bake: a duplicated placeholder raises')

        # --- compiler_source_dir('<bootstrap>') -------------------------------
        ml.BUILD_SOURCE_DIR = tree
        check(ml.compiler_source_dir('<bootstrap>') == tree,
              'bootstrap, MOJO_HOME unset: the baked directory is the answer')

        os.environ['MOJO_HOME'] = os.path.join(root, 'home')
        check(ml.compiler_source_dir('<bootstrap>') == os.path.join(root, 'home'),
              'bootstrap, MOJO_HOME set: MOJO_HOME still wins over the baked directory')
        os.environ.pop('MOJO_HOME', None)

        ml.BUILD_SOURCE_DIR = ''
        try:
            got = ml.compiler_source_dir('<bootstrap>')
            check(False, 'bootstrap, nothing recorded: raises (got %r)' % got)
        except RuntimeError:
            check(True, 'bootstrap, nothing recorded: raises rather than answering the CWD')

        check(ml.compiler_source_dir(mod_path) == tree,
              'CPython path: a real __file__ answers its own directory, unchanged')
    finally:
        ml.BUILD_SOURCE_DIR = saved_bsd
        if saved_home is not None:
            os.environ['MOJO_HOME'] = saved_home
        shutil.rmtree(root, ignore_errors=True)

    if FAILS:
        print('FAIL: %d check(s) failed' % len(FAILS))
        return 1
    print('PASS: part 10 part 2 (bake)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
