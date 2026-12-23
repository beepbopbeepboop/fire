"""One build of a program with the kinds read from its source, and no other.

    python3 -m formal.first_build ARCH OUT SOURCE

A Python program that this refuses is built again by `formal/python_objects.py`
or, with imports, by `formal/one_source.py`, and may then be answered. What this
one says of it is still what a `.mojo` file, a build with proofs or a library
gets, so the tests of a refusal ask here.
"""

import sys

from formal.build import CodegenError, FormalBuildError, compile_formal

#: Inside the compile lock (`build.py`), the build of a program with imports as
#: one file and the build with object words.
_first = compile_formal.__wrapped__.__wrapped__.__wrapped__


def main(arch, out, source) -> int:
    try:
        _first(source, output=out, prove=False, check=False, arch=arch)
    except (CodegenError, FormalBuildError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
