"""GIR self-host worklist part 10 part 2: `module_loader.compiler_source_dir('<bootstrap>')`
must not answer the process CWD.

The self-hosted binary's `__file__` is the `<bootstrap>` placeholder, and
`compiler_source_dir` then returned `dirname(abspath('<bootstrap>'))` == CWD whenever
MOJO_HOME was unset. Every compiler-source decision keyed on `gimple_codegen._SELFHOST_DIR`
therefore followed whatever directory the binary was started in. This test pins the
failure at the one function that decides it: with MOJO_HOME unset and the CWD holding a
`gimple_codegen.py`, the answer must not be that CWD. Returning a value that is the
build-time compiler source directory is the fix; raising is also acceptable to this test,
since a loud failure is better than a silent wrong directory.

Pure Python; runs in a fraction of a second.

Run: python3 test_gir_selfhost_worklist_part10_part2.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def main() -> int:
    import module_loader as ml

    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    root = tempfile.mkdtemp(dir=scratch, prefix='part10_part2_')
    saved_cwd = os.getcwd()
    saved_home = os.environ.pop('MOJO_HOME', None)
    try:
        shutil.copy(os.path.join(HERE, 'gimple_codegen.py'),
                    os.path.join(root, 'gimple_codegen.py'))
        os.chdir(root)
        try:
            got = ml.compiler_source_dir('<bootstrap>')
        except Exception as e:  # a loud refusal is an acceptable fix
            print('ok   [MOJO_HOME unset, CWD holds gimple_codegen.py]: refused (%s)'
                  % type(e).__name__)
            print('PASS: part 10 part 2')
            return 0
    finally:
        os.chdir(saved_cwd)
        if saved_home is not None:
            os.environ['MOJO_HOME'] = saved_home
        shutil.rmtree(root, ignore_errors=True)

    if os.path.realpath(got) == os.path.realpath(root):
        print('FAIL: compiler_source_dir(<bootstrap>) answered the CWD %s' % got)
        print('FAIL: part 10 part 2 not fixed')
        return 1
    print('ok   [MOJO_HOME unset, CWD holds gimple_codegen.py]: answered %s, not the CWD' % got)
    print('PASS: part 10 part 2')
    return 0


if __name__ == '__main__':
    sys.exit(main())
