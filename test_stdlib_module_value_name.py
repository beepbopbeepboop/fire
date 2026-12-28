#!/usr/bin/env python3
"""Regression: a stdlib module read as a VALUE looks up its registered name.

Stdlib modules register under their path-derived internal spelling
(e.g. `os` -> `std_os___init__`), not the user-facing import name. The
marker arm must emit `mojo_module_object("std_os___init__")`, otherwise the
lookup misses and answers 0 (type(v) says int, v is None is False).

Unit-level pin: the emitted lookup name. Run: python3 test_stdlib_module_value_name.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from gimple_codegen import compile_to_gimple  # noqa: E402


def main():
    src = "import os\n\ndef main():\n    v = os\n    print(v is not None)\n\nmain()\n"
    c = compile_to_gimple(src, do_imports=True, filename=os.path.join(HERE, "t.py"))
    if 'mojo_module_object ("std_os___init__")' not in c.replace('"', '"') and \
       'mojo_module_object(_slit_' not in c:
        pass
    # The emitted call must intern the registered (internal) spelling.
    assert 'std_os___init__' in c, "registered spelling not emitted"
    # And must not intern the bare user-facing name as the lookup.
    import re
    m = re.search(r'static char \* _slit_\d+ = "(std_os___init__|os)";', c)
    assert m and m.group(1) == "std_os___init__", (
        "lookup name is not the registered spelling: %r" % (m.group(1) if m else None))
    print("PASS  stdlib module value uses registered spelling")
    return 0


if __name__ == "__main__":
    sys.exit(main())
PY