#!/usr/bin/env python3
"""Per-part quick tests for `bugs/hard/FORMAL_a_word_does_not_say_what_it_is.md`.

Each part split from that doc names one case here in its `## Done when`.
The programs are built by the typed first build (`formal.first_build`, which
is the build a library, a `.mojo` file and a build with proofs get), run, and
compared against CPython on both architectures: stdout, exit status and the
last line of stderr.

    python3 test_formal_word_said.py [case ...]

No case is registered in a gate bucket: a failing case is the expected state
until its part lands.
"""

import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from exec_budget import BudgetExceeded, run_captured, wall_run_lines

HERE = os.path.dirname(os.path.abspath(__file__))
ARCHS = ("arm64", "x86_64")
BUILD_TIMEOUT = 600

#: `name -> (files, the file to run)`. Every program's expected result is what
#: CPython writes for the same files.
PROGRAMS = {
    # part1: a library's function answers a string for one call and a number
    # for another.
    "library_return_mixed": ({
        "lib.py": "def pick(a, b):\n    return a if b else 4\n",
        "p.py": "from lib import pick\nprint(pick(\"x\", 1), pick(\"y\", 0))\n",
    }, "p.py"),
    # part2: a library function reading a module variable that is no number.
    "library_text_module_var": ({
        "lib.py": "WORDS = [\"a\"]\n\n\ndef use(s):\n"
                  "    return s + WORDS[0]\n",
        "p.py": "from lib import use\nprint(use(\"x\"), use(\"y\"))\n",
    }, "p.py"),
    # A module variable rebound inside top-level control flow must be read as
    # the module's final value (not the pre-rebound binding).
    "library_text_module_var_rebound": ({
        "lib.py": "WORDS = [\"a\"]\n\n\ndef use(s):\n"
                  "    return s + WORDS[0]\n\n\n"
                  "if True:\n    WORDS = [\"b\"]\n",
        "p.py": "from lib import use\nprint(use(\"x\"))\n",
    }, "p.py"),
    "library_number_module_var_rebound": ({
        "lib.py": "N = 1\n\n\ndef use(s):\n"
                  "    return s + str(N) + \"!\"\n\n\n"
                  "if True:\n    N = 2\n",
        "p.py": "from lib import use\nprint(use(\"x\"))\n",
    }, "p.py"),
    # part2's mechanism, pinned beyond the one shape above: a string module
    # variable, read beside the parameter.
    "library_string_module_var": ({
        "lib.py": "NAME = \"ab\"\n\n\ndef use(s):\n"
                  "    return s + NAME + \"!\"\n",
        "p.py": "from lib import use\nprint(use(\"x\"))\n",
    }, "p.py"),
    # part2's mechanism, pinned beyond the one shape above: two calls of two
    # functions handed different kinds, so two copies are made and the one
    # module variable both read is brought in once.
    "library_module_var_two_kinds": ({
        "lib.py": "WORDS = [\"a\"]\n\n\ndef use(s):\n"
                  "    return s + WORDS[0]\n\n\n"
                  "def show(xs):\n    return WORDS[0] + xs[0]\n",
        "p.py": "from lib import use, show\nprint(use(\"x\"), show([\"q\"]))\n",
    }, "p.py"),
    # part2's mechanism, pinned beyond the one shape above: a dict and a bool
    # module variable, read through a ternary the copy answers for itself.
    "library_dict_bool_module_vars": ({
        "lib.py": "D = {\"k\": \"v\"}\nFLAG = True\n\n\ndef use(s):\n"
                  "    return s + D[\"k\"] if FLAG else s\n",
        "p.py": "from lib import use\nprint(use(\"x\"), use(\"y\"))\n",
    }, "p.py"),
    # part3: a library function with an inner function.
    "library_text_inner_function": ({
        "lib.py": "def use(s):\n    def inner():\n        return \"z\"\n"
                  "    return s + inner()\n",
        "p.py": "from lib import use\nprint(use(\"x\"))\n",
    }, "p.py"),
    # part4: a library function with a try.
    "library_text_try": ({
        "lib.py": "def use(s):\n    try:\n        return s + \"!\"\n"
                  "    except ValueError:\n        return s\n",
        "p.py": "from lib import use\nprint(use(\"x\"))\n",
    }, "p.py"),
    # part4's mechanism, pinned beyond the one shape above: a tuple of
    # exception types, which the copy carries as text the same way.
    "library_text_try_tuple": ({
        "lib.py": "def use(s):\n    try:\n        return s + \"!\"\n"
                  "    except (ValueError, TypeError):\n        return s\n",
        "p.py": "from lib import use\nprint(use(\"x\"))\n",
    }, "p.py"),
    # part4's mechanism, pinned beyond the one shape above: a bare `except:`.
    "library_text_try_bare": ({
        "lib.py": "def use(s):\n    try:\n        return s + \"!\"\n"
                  "    except:\n        return s\n",
        "p.py": "from lib import use\nprint(use(\"x\"))\n",
    }, "p.py"),
    # part4's mechanism, pinned beyond the one shape above: a `finally` with
    # an effect, whose line CPython writes before the caller's own.
    "library_text_try_finally": ({
        "lib.py": "def use(s):\n    try:\n        return s + \"!\"\n"
                  "    except ValueError:\n        return s\n"
                  "    finally:\n        print(\"f\")\n",
        "p.py": "from lib import use\nprint(use(\"x\"))\n",
    }, "p.py"),
    # part5: a decorated library function.
    "library_text_decorator": ({
        "lib.py": "def tag(f):\n    return f\n\n\n@tag\ndef use(s):\n"
                  "    return s + \"!\"\n",
        "p.py": "from lib import use\nprint(use(\"x\"))\n",
    }, "p.py"),
    # part6: a library method handed a string for an undeclared parameter.
    "library_text_method": ({
        "lib.py": "class Box:\n    def __init__(self):\n        self.n = 1\n\n"
                  "    def use(self, s):\n        return s + \"!\"\n",
        "p.py": "from lib import Box\nb = Box()\nprint(b.use(\"x\"))\n",
    }, "p.py"),
    # part6's mechanism, pinned beyond the one shape above: two classes whose
    # methods share a name — a copy is keyed as its class names it, so one
    # class's method never stands in for the other's.
    "library_text_method_two_classes": ({
        "lib.py": "class Box:\n    def use(self, s):\n        return s + \"!\"\n"
                  "\n\nclass Cup:\n    def use(self, s):\n        return s + \"?\"\n",
        "p.py": "from lib import Box, Cup\nb, c = Box(), Cup()\n"
                "print(b.use(\"x\"), c.use(\"y\"))\n",
    }, "p.py"),
    # part6's mechanism, pinned beyond the one shape above: the string arrives
    # as a keyword, which names the parameter the receiver does not.
    "library_text_method_keyword": ({
        "lib.py": "class Box:\n    def use(self, s):\n        return s + \"!\"\n",
        "p.py": "from lib import Box\nb = Box()\nprint(b.use(s=\"x\"))\n",
    }, "p.py"),
    # part6's mechanism, pinned beyond the one shape above: a method that reads
    # a module variable, part2's mechanism reached through a method.
    "library_text_method_module_var": ({
        "lib.py": "WORD = \"z\"\n\n\nclass Box:\n    def use(self, s):\n"
                  "        return s + WORD\n",
        "p.py": "from lib import Box\nb = Box()\nprint(b.use(\"x\"))\n",
    }, "p.py"),
    # part6's mechanism, pinned beyond the one shape above: a static method,
    # whose first parameter is an ordinary one — the call hands it no receiver.
    "library_text_static_method": ({
        "lib.py": "class Box:\n    @staticmethod\n    def use(s):\n"
                  "        return s + \"!\"\n",
        "p.py": "from lib import Box\nb = Box()\nprint(b.use(\"x\"))\n",
    }, "p.py"),
    # part7: `from m import *` brings no declarations in.
    "library_star_import": ({
        "lib.py": "def back(s):\n    return s\n",
        "p.py": "from lib import *\n"
                "print(back(\"x\"), back(3), back(True), back(None))\n",
    }, "p.py"),
    # part7's mechanism, pinned beyond the one shape above: `from lib import *`
    # binds a function the starred module ITSELF re-exports from another module
    # (`lib` imports `back` from `other`). `imported_function_defs` must walk the
    # starred module's own imports via `_module_function_defs` and report `back`
    # keyed by its own name; before the star-import block, `back("x")` printed
    # an address instead of `x`.
    "star_import_re_exported": ({
        "other.py": "def back(s):\n    return s\n",
        "lib.py": "from other import back\n",
        "p.py": "from lib import *\n"
                "print(back(\"x\"), back(3), back(True), back(None))\n",
    }, "p.py"),
    # part8: `a == b` of parameters that are lists in one call and numbers in
    # another.
    "list_equality_kinds": ({
        "p.py": "def f(a, b):\n    return a == b\n"
                "print(f([1], [1]), f(1, 1))\n",
    }, "p.py"),
    # part9: a function that answers True or an int.
    "bool_or_int": ({
        "p.py": "def f(b):\n    return True if b else 3\n"
                "print(f(1), f(0))\n",
    }, "p.py"),
    # part10: a library function that answers None or an int.
    "library_none_or_int": ({
        "lib.py": "def pick(n):\n    return None if n else 0\n",
        "p.py": "from lib import pick\nprint(pick(1), pick(0))\n",
    }, "p.py"),
    # part11: a stored 0 read through a conditional None.
    "stored_zero_is_none": ({
        "p.py": "d = {1: 0}\n\n\ndef f(k):\n"
                "    v = d[k] if k in d else None\n"
                "    if v is None:\n        return 1\n    return 0\n"
                "print(f(1), f(2))\n",
    }, "p.py"),
    # part12: a unit that names `bytes` anywhere.
    "bytes_named_in_unit": ({
        "p.py": "def size(b):\n    return len(b)\n\n\n"
                "def show(s):\n    print(s[0])\n\n\n"
                "print(size(b\"hey\"))\nshow(\"hey\")\n",
    }, "p.py"),
    # part13: a formatted field of an object in a raise message.
    "raise_object_field_format": ({
        "p.py": "class C:\n    def __init__(self, n):\n        self.n = n\n\n\n"
                "def f():\n    c = C(\"boom\")\n"
                "    raise ValueError(f\"bad {c.n}\")\n\n\n"
                "print(1)\nf()\n",
    }, "p.py"),
    # part14: a formatted untyped parameter of a library in a raise message.
    "raise_library_parameter_format": ({
        "lib.py": "def boom(s):\n    raise ValueError(f\"bad {s}\")\n",
        "p.py": "from lib import boom\nboom(\"x\")\n",
    }, "p.py"),
    # part15: a container in a raise message.
    "raise_message_container": ({
        "p.py": "print(1)\nraise ValueError([1, 2])\n",
    }, "p.py"),
    # part15b: a nested container and a one-element tuple in a raise, on both
    # architectures, rendered by the source rewrite of `shown_containers.py`.
    "raise_message_nested_container": ({
        "p.py": "print(1)\nraise ValueError([[1, 2], [3]])\n",
    }, "p.py"),
    "raise_message_tuple_container": ({
        "p.py": "raise ValueError((7,))\n",
    }, "p.py"),
    # the dict's `key: value` pairs, with a bool element (CPython's `True`,
    # not the word's 1).
    "raise_message_dict_container": ({
        "p.py": "raise ValueError({1: True, 2: False})\n",
    }, "p.py"),
    # a bool list held in a name: its elements must survive inference even
    # though the value escapes into the exception.
    "raise_message_bool_name_container": ({
        "p.py": "print(1)\nflags = [True, False]\nraise ValueError(flags)\n",
    }, "p.py"),
    # an int list held in a name.
    "raise_message_name_container": ({
        "p.py": "print(1)\nxs = [1, 2]\nraise ValueError(xs)\n",
    }, "p.py"),
    # part15c: `print` of containers on stdout, nested and with a one-element
    # tuple, through the source rewrite of `shown_containers.py` (a guard that
    # the print path still renders them on both backends).
    "print_container_stdout": ({
        "p.py": "print([1, 2], (3,), [[True], []])\n",
    }, "p.py"),
    # part16: a KeyError whose text needs an escape.
    "raise_key_needs_escape": ({
        "p.py": "d = {\"x\": 1}\nprint(d[\"x\"])\nprint(d[\"a\\nb\"])\n",
    }, "p.py"),
    # part17: a sequence that may be a list or a tuple.
    "raise_sequence_list_or_tuple": ({
        "p.py": "def f(xs, i):\n    return xs[i]\n\n\n"
                "print(f([1, 2], 1))\nprint(f((1, 2), 5))\n",
    }, "p.py"),
    # part18: an exception held in a name, in place of the exception's class.
    "raise_exception_by_name": ({
        "p.py": "class E(Exception):\n    pass\n\n\n"
                "def f():\n    e = E(\"boom\")\n    raise e\n\n\nf()\n",
    }, "p.py"),
    # part19: an exception returned by a call, in place of its class.
    "raise_exception_by_call": ({
        "p.py": "class E(Exception):\n    pass\n\n\n"
                "def make():\n    return E(\"boom\")\n\n\n"
                "def f():\n    raise make()\n\n\nf()\n",
    }, "p.py"),
    # part20: an f-string value with a conversion.
    "fstring_conversion_value": ({
        "p.py": "x = \"ab\"\ns = f\"{x!r}\"\nprint(s)\n",
    }, "p.py"),
    # part21: an f-string value with a format spec.
    "fstring_format_spec_value": ({
        "p.py": "x = 7\ns = f\"{x:>4}\"\nprint(s)\n",
    }, "p.py"),
    # part22: an f-string value with a float field.
    "fstring_float_field_value": ({
        "p.py": "x = 1.5\ns = f\"{x}\"\nprint(s)\n",
    }, "p.py"),
    # part22's mechanism, pinned beyond the one shape above: a composed
    # string value with a float field and literal pieces, so the field's
    # text is one operand of a `+` rather than the whole value.
    "fstring_float_field_concat_value": ({
        "p.py": "x = 1.5\ns = f\"v={x}\"\nprint(s)\n",
    }, "p.py"),
    # part22's mechanism, pinned beyond the one shape above: a bare `str()`
    # of a float held in a name and concatenated — the same value-position
    # lowering the f-string field reaches, spelled without the f-string.
    "str_float_value_concat": ({
        "p.py": "x = -2.25\ns = str(x)\nprint(s + \"!\")\n",
    }, "p.py"),
    # part24: `a == b` reached through a function of the same unit — `g`
    # passes its mixed parameters to `f`, which compares them. `g` is copied
    # for the list call, then `f` is reached through the copy.
    "list_equality_through_function": ({
        "p.py": "def g(x, y):\n    return f(x, y)\n\n\n"
                "def f(a, b):\n    return a == b\n\n\n"
                "print(g([1], [1]), g(1, 1))\n",
    }, "p.py"),
}


def _write(folder, files):
    for name, text in files.items():
        with open(os.path.join(folder, name), "w") as f:
            f.write(text)


def _ended(ran):
    return ran.returncode, ran.stdout, ran.stderr.splitlines()[-1:]


def _run(files, target, arch, root):
    with tempfile.TemporaryDirectory(prefix="said_", dir=root) as folder:
        _write(folder, files)
        source = os.path.join(folder, target)
        by = run_captured([sys.executable, target], cwd=folder)
        out = os.path.join(folder, "p." + arch)
        try:
            r = subprocess.run(
                [sys.executable, "-m", "formal.first_build", arch, out, source],
                capture_output=True, text=True, cwd=HERE, timeout=BUILD_TIMEOUT)
        except subprocess.TimeoutExpired:
            return f"build timed out after {BUILD_TIMEOUT}s"
        if r.returncode:
            return ("did not build: " + (r.stderr or r.stdout).strip()[-400:]
                    + f"; want CPython's {by.stdout!r} {by.stderr.splitlines()[-1:]!r}")
        try:
            ran = run_captured([out], cwd=folder)
        except BudgetExceeded as e:
            return str(e)
        if _ended(ran) != _ended(by):
            return (f"printed {ran.stdout.strip()!r}, exit {ran.returncode}, "
                    f"stderr {ran.stderr.splitlines()[-1:]!r}; want CPython's "
                    f"{by.stdout.strip()!r}, exit {by.returncode}, "
                    f"stderr {by.stderr.splitlines()[-1:]!r}")
    return None


def main() -> int:
    wanted = set(sys.argv[1:])
    unknown = wanted - set(PROGRAMS)
    if unknown:
        print(f"unknown case(s): {sorted(unknown)}", file=sys.stderr)
        return 2
    bare = wall_run_lines(__file__)
    failed = 0
    if bare:
        failed += 1
        print(f"  FAIL  every_run_is_cpu_bounded: {bare}")
    root = os.path.join(HERE, ".tmp")
    os.makedirs(root, exist_ok=True)
    jobs = [(name, arch) for name in PROGRAMS
            if not wanted or name in wanted for arch in ARCHS]
    with ThreadPoolExecutor(4) as pool:
        for (name, arch), why in zip(
                jobs, pool.map(
                    lambda t: _run(PROGRAMS[t[0]][0], PROGRAMS[t[0]][1],
                                   t[1], root), jobs)):
            if why:
                failed += 1
                print(f"  FAIL  {name} [{arch}]: {why}")
    print(f"formal word said: PASS={len(jobs) - failed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
