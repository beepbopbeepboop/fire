# The host CPython stdlib directory, which the self-hosted compiler needs to
# find modules such as `shutil` and `argparse`: `sysconfig` is not compiled
# in, so the compiled side asks the `python3` on PATH.
import os
import sys

# CPython needs the repo root on the path; `fire.py build` finds it by itself.
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))

from host_python import host_stdlib_dir, _python3_stdlib_dir


def main():
    found = host_stdlib_dir()
    # A condition, not a printed bool: compiled `isfile` prints as 1.
    if os.path.isfile(os.path.join(found, 'shutil.py')):
        print('shutil found')
    print(found == _python3_stdlib_dir())
    os.environ['PATH'] = '/nonexistent'
    print(repr(_python3_stdlib_dir()))
    print(host_stdlib_dir() == found)


main()
