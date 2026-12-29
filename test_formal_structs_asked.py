#!/usr/bin/env python3
"""Per-part quick tests for `bugs/hard/FORMAL_a_structs_method_is_not_asked.md`.

Each part split from that doc names one case here in its `## Done when`.
The programs are built by the typed first build (`formal.first_build`, which
is the build a library, a `.mojo` file and a build with proofs get), run, and
compared against CPython on both architectures.

    python3 test_formal_structs_asked.py [case ...]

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

R = '''class R:
    def __init__(self, n):
        self.n = n

    def __bool__(self):
        return self.n > 3
'''

R_LOOP = '''class R:
    def __init__(self, n):
        self.n = n

    def __bool__(self):
        t = 0
        for i in range(2):
            t += self.n
        return t > 3
'''

#: `name -> (files, the file to run)`. Every program exits 0 on CPython.
PROGRAMS = {
    # part1: a library gives its own struct to a function it imports.
    "imported_function_handoff": ({
        "lib.py": "def ask(x):\n    return 1 if x else 0\n",
        "two.py": "from lib import ask\n\n\nclass T:\n"
                  "    def __init__(self, n):\n        self.n = n\n\n"
                  "    def __bool__(self):\n        return self.n > 3\n\n\n"
                  "def tell():\n    return ask(T(1))\n",
        "p.py": "from two import tell\n\nprint(tell())\n",
    }, "p.py"),
    # part2: names unpacked from a returned tuple display.
    "unpack_returned_tuple": ({
        "p.py": R + "\ndef pair():\n    return R(1), R(9)\n"
                    "x, y = pair()\nprint(1 if x else 0, 1 if y else 0)\n",
    }, "p.py"),
    # part21: names unpacked from a list — a display, a call answering one,
    # or a nested group over one — keep the word's truth: the split walk
    # reads a tuple's positions, and a list is an Items join with none.
    "unpack_from_a_list": ({
        "p.py": R + "\ndef pair():\n    return [R(1), R(9)]\n"
                    "x, y = [R(1), R(9)]\n"
                    "a, b = pair()\n"
                    "(c, d), e = ([R(1), R(9)], R(2))\n"
                    "print(1 if x else 0, 1 if y else 0, "
                    "1 if a else 0, 1 if b else 0, "
                    "1 if c else 0, 1 if d else 0, 1 if e else 0)\n",
    }, "p.py"),
    # part3: nested tuple unpacking.
    "unpack_nested_tuple": ({
        "p.py": R + "\ndef three():\n    return (R(1), R(9)), R(2)\n"
                    "(a, b), c = three()\n"
                    "print(1 if a else 0, 1 if b else 0, 1 if c else 0)\n",
    }, "p.py"),
    # part3: the same unpack where the struct has no truth method — the word
    # itself is true, never the first field's value.
    "unpack_nested_tuple_without_bool": ({
        "p.py": "class Q:\n    def __init__(self, a, b):\n        self.a = a\n"
                "        self.b = b\n\n\ndef three():\n"
                "    return (Q(0, 1), Q(1, 1)), Q(0, 1)\n"
                "(a, b), c = three()\n"
                "print(1 if a else 0, 1 if b else 0, 1 if c else 0)\n",
    }, "p.py"),
    # part4: starred unpacking.
    "unpack_starred": ({
        "p.py": R + "\ndef many():\n    return [R(1), R(9), R(2)]\n"
                    "x, *rest = many()\nprint(1 if x else 0, len(rest))\n",
    }, "p.py"),
    # part4: the same unpack from a returned tuple, and a fixed name after the
    # star — both select the right element kinds and tail.
    "unpack_starred_tuple_middle": ({
        "p.py": R + "\ndef pair():\n    return R(1), R(9), R(2)\n"
                    "y, *tail = pair()\n"
                    "a, *mid, b = [1, 2, 3, 4]\n"
                    "print(1 if y else 0, len(tail), a, len(mid), b)\n",
    }, "p.py"),
    # part5: an object kept by a library in a module variable.
    "library_keeps_object": ({
        "lib.py": "LAST = None\n\n\ndef keep(x):\n    global LAST\n"
                  "    LAST = x\n\n\ndef kept():\n    return 1 if LAST else 0\n",
        "p.py": "from lib import keep, kept\n\n\nclass Q:\n"
                "    def __init__(self, n):\n        self.n = n\n\n"
                "    def __bool__(self):\n        return self.n > 3\n\n\n"
                "keep(Q(1))\nprint(kept())\n",
    }, "p.py"),
    # part6: a name holds a one-field struct in one place and a number in another.
    "name_struct_or_number": ({
        "p.py": R + "\ndef f(k):\n    if k:\n        v = R(1)\n    else:\n"
                    "        v = 5\n    return 1 if v else 0\n"
                    "print(f(True), f(False))\n",
    }, "p.py"),
    # A name holds a one-field struct on one path and a list on the other:
    # the list's truth is its length (an empty list is false), not the
    # struct's word and not the pointer's nonzero.
    "name_struct_or_list": ({
        "p.py": R + "\ndef f(k):\n    if k:\n        v = R(1)\n    else:\n"
                    "        v = []\n    return 1 if v else 0\n"
                    "print(f(1), f(0))\n",
    }, "p.py"),
    # Three-way: a struct, a word and a list on three paths. The list path
    # must answer by the list's length (empty is false, non-empty is true).
    "name_struct_word_or_list": ({
        "p.py": R + "\ndef f(k):\n    if k == 1:\n        v = R(1)\n"
                    "    elif k == 2:\n        v = 5\n    else:\n        v = []\n"
                    "    return 1 if v else 0\n\n"
                    "def g(k):\n    if k == 1:\n        v = R(1)\n"
                    "    elif k == 2:\n        v = 5\n    else:\n        v = [1, 2]\n"
                    "    return 1 if v else 0\n\n"
                    "print(f(1), f(2), f(3))\nprint(g(1), g(2), g(3))\n",
    }, "p.py"),
    # part7: a field holds a one-field struct in one place and a number in another.
    "field_struct_or_number": ({
        "p.py": R + "\nclass H:\n    def __init__(self, r):\n        self.r = r\n"
                    "h = H(R(1))\nprint(1 if h.r else 0)\nh.r = 7\n"
                    "print(1 if h.r else 0)\n",
    }, "p.py"),
    # part8: a list grown with +=.
    "list_iadd_object": ({
        "p.py": R + "\nxs = [1]\nxs += [R(1)]\n"
                    "print([1 if x else 0 for x in xs])\n",
    }, "p.py"),
    # part9: a list grown through a second name for it.
    "list_alias_object": ({
        "p.py": R + "\ndef f():\n    xs = [1]\n    ys = xs\n    ys.append(R(1))\n"
                    "    return [1 if x else 0 for x in xs]\nprint(f())\n",
    }, "p.py"),
    # module-level follow-on: a module-level list grown through a second name.
    "module_list_alias_object": ({
        "p.py": R + "\nxs = [1]\nys = xs\nys.append(R(1))\n"
                    "print([1 if x else 0 for x in xs])\n",
    }, "p.py"),
    # part9: a chain of second names is the same list, and appends through
    # every name share its one room and its element kinds.
    "list_alias_chain_both_names": ({
        "p.py": R + "\ndef f():\n    xs = [1]\n    ys = xs\n    zs = ys\n"
                    "    xs.append(R(9))\n    zs.append(R(1))\n"
                    "    return [1 if x else 0 for x in xs]\nprint(f())\n",
    }, "p.py"),
    # The same aliased list read by an explicit `for`, not a comprehension: the
    # per-element kind shadows must still follow the alias and the append.
    "list_alias_object_loop": ({
        "p.py": R + "\ndef f():\n    xs = [1]\n    ys = xs\n    ys.append(R(1))\n"
                    "    out = []\n    for x in xs:\n"
                    "        out.append(1 if x else 0)\n    return out\n"
                    "print(f())\n",
    }, "p.py"),
    # part10: a copied library function's module dict with a tuple key.
    "copied_dict_tuple_key": ({
        "lib.py": "D = {\"a\": 1, (1, 2): 3}\n\n\ndef ask(x):\n"
                  "    return D[\"a\"] if x else 0\n",
        "p.py": "from lib import ask\n\n\n" + R_LOOP + "\nprint(ask(R(9)), ask(R(1)))\n",
    }, "p.py"),
    # part11: adding a key to a module dict a copied function may replace.
    "dict_add_key_after_replace": ({
        "lib.py": "D = {\"a\": 1}\n\n\ndef ask(x):\n    global D\n    if x:\n"
                  "        D = {\"a\": 1, \"b\": 2}\n    return 1 if x else 0\n\n\n"
                  "def put():\n    D[\"new\"] = 1\n    return len(D)\n",
        "p.py": "from lib import ask, put\n\n\n" + R
                + "\nprint(ask(R(9)), ask(R(1)), put())\n",
    }, "p.py"),
    # part12: a module dict's room for computed-key stores.
    "module_dict_many_keys": ({
        "p.py": "D = {}\n\n\ndef go():\n    global D\n"
                "    for i in range(300):\n        D[i] = i\n    return len(D)\n"
                "print(go())\n",
    }, "p.py"),
    # a module dict's room for computed-key stores made through a call inside a
    # bounded loop: the loops around the CALL bound how often the store in the
    # callee runs, so the room follows the callers' loops, multiplied down a
    # chain of calls.
    "module_dict_key_through_call": ({
        "p.py": "D = {}\n\n\ndef put(i):\n    global D\n    D[i] = i\n\n"
                "for i in range(300):\n    put(i)\nprint(len(D))\n",
    }, "p.py"),
    "module_dict_key_through_call_in_function": ({
        "p.py": "D = {}\n\n\ndef put(i):\n    global D\n    D[i] = i\n\n"
                "def go():\n    for i in range(300):\n        put(i)\n\n"
                "go()\nprint(len(D))\n",
    }, "p.py"),
    "module_dict_key_through_nested_call": ({
        "p.py": "D = {}\n\n\ndef go():\n    def put(i):\n        global D\n"
                "        D[i] = i\n    for i in range(300):\n        put(i)\n\n"
                "go()\nprint(len(D))\n",
    }, "p.py"),
    "module_dict_key_through_chained_calls": ({
        "p.py": "D = {}\n\n\ndef put(i):\n    global D\n    D[i] = i\n\n"
                "def mid(base):\n    for i in range(50):\n        put(base + i)\n\n"
                "for j in range(6):\n    mid(j * 50)\nprint(len(D))\n",
    }, "p.py"),
    # a function that calls itself runs an unbounded number of times: the room
    # cannot follow the calls, and the run-time store check is the net — the
    # build still finishes and the small program still runs.
    "module_dict_key_recursive_helper": ({
        "p.py": "D = {}\n\n\ndef f(n):\n    global D\n    D[n] = n\n"
                "    if n > 0:\n        f(n - 1)\n\nf(3)\nprint(len(D))\n",
    }, "p.py"),
    # part13: a dict handed to a library function declaring neither parameter.
    "library_dict_param_key_text": ({
        "lib.py": "def given(d, k):\n    return 1 if k in d else 0\n\n\n"
                  "def go():\n    return given({\"ab\": 1}, \"a\" + \"b\".lstrip())\n",
        "p.py": "from lib import go\n\nprint(go())\n",
    }, "p.py"),
    # part14: an object's dict field looked in by a method with an undeclared key.
    "library_field_key_text": ({
        "lib.py": "class Box:\n    def __init__(self):\n"
                  "        self.d = {\"ab\": 8, \"cd\": 9}\n\n"
                  "    def has(self, k):\n        return 1 if k in self.d else 0\n",
        "p.py": "from lib import Box\n\n\ndef mk(a, b):\n    return a + b\n"
                "b = Box()\nprint(b.has(\"ab\"), b.has(mk(\"a\", \"b\")))\n",
    }, "p.py"),
    # part15: a container whose key's kind nothing states, or that holds one.
    "library_container_key_text": ({
        "lib.py": "def has(xs, k):\n    return 1 if k in xs else 0\n\n\n"
                  "def go():\n    return has({\"ab\", \"cd\"}, \"a\" + \"b\".strip())\n",
        "p.py": "from lib import go\n\nprint(go())\n",
    }, "p.py"),
    # part16: a library's comparison of containers holding text.
    "library_container_compare_text": ({
        "lib.py": "def eq(a, b):\n    return 1 if a == b else 0\n\n\n"
                  "def le(a, b):\n    return 1 if a <= b else 0\n",
        "p.py": "from lib import eq, le\n\n"
                "print(eq({\"ab\"}, {\"ab\"}), le({\"ab\"}, {\"ab\", \"cd\"}))\n",
    }, "p.py"),
    # part17: merging two dicts with |.
    "dict_merge": ({
        "lib.py": "def merge(a, b):\n    c = a | b\n    return len(c)\n",
        "p.py": "from lib import merge\n\n"
                "print(merge({\"ab\": 1}, {\"cd\": 2}))\n",
    }, "p.py"),
    # part18: a library's dict .pop and .setdefault.
    "dict_pop_setdefault": ({
        "lib.py": "def go(d, k):\n    a = d.pop(k, 0)\n"
                  "    b = d.setdefault(k, 5)\n    return a * 10 + b\n",
        "p.py": "from lib import go\n\n"
                "print(go({\"ab\": 1}, \"ab\"), go({\"ab\": 1}, \"zq\"))\n",
    }, "p.py"),
    # part19: a library's dict .update.
    "dict_update": ({
        "lib.py": "def go(d):\n    d.update({\"cd\": 5})\n    return len(d)\n",
        "p.py": "from lib import go\n\nprint(go({\"ab\": 1}))\n",
    }, "p.py"),
    # part19 follow-up: the SELF-MERGE. `d.update(d)` is CPython's no-op, and
    # its argument is a DIFFERENT NODE of the same name as the receiver — the
    # receiver's dict-ness note does not carry to it, so the note walk covers a
    # method call's ARGUMENTS too (`formal/dict_walks.py`). Without that, the
    # very call the receiver guard admits is refused at its argument.
    "dict_update_self_merge": ({
        "lib.py": "def go(d):\n    d.update(d)\n    return len(d)\n",
        "p.py": "from lib import go\n\nprint(go({\"ab\": 1}))\n",
    }, "p.py"),
    # part20: a library's set .remove and .discard.
    "set_remove_discard": ({
        "lib.py": "def go(s, k):\n    s.remove(k)\n    s.discard(\"cd\")\n"
                  "    return len(s)\n",
        "p.py": "from lib import go\n\n"
                "print(go({\"ab\", \"cd\", \"ef\"}, \"ab\"))\n",
    }, "p.py"),
}


def _write(folder, files):
    for name, text in files.items():
        with open(os.path.join(folder, name), "w") as f:
            f.write(text)


def _run(files, target, arch, root):
    with tempfile.TemporaryDirectory(prefix="asked_", dir=root) as folder:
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
            return "did not build: " + (r.stderr or r.stdout).strip()[-400:]
        try:
            ran = run_captured([out], cwd=folder)
        except BudgetExceeded as e:
            return str(e)
        if (ran.returncode, ran.stdout) != (by.returncode, by.stdout):
            return (f"printed {ran.stdout.strip()!r} (exit {ran.returncode}), "
                    f"want CPython's {by.stdout.strip()!r} (exit {by.returncode})")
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
    print(f"formal structs asked: PASS={len(jobs) - failed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
