# Plain `Enum` classes (ast_rewriter.desugar_enums): members have identity, `.name` / `.value`,
# `str` / `repr`, iteration, `Color(v)` lookup, aliases, methods and a ValueError on a bad value,
# and every program must print exactly what CPython prints. Before the desugar a member was the
# bare int, so `.name` / `.value` / iteration failed and `print(Color.RED)` printed `1`.
import os, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from build_config import find_gcc
from gimple_codegen import compile_to_gimple
from test_dict_tuple_key import RUNTIME

PROGRAMS = {
    "members_name_value_str": '''
from enum import Enum
class Color(Enum):
    RED = 1
    GREEN = 2
print(Color.RED, Color.GREEN.value, Color.RED.name, repr(Color.RED))
print(Color(2), [c.name for c in Color], len(Color))
print(Color.RED == Color.RED, Color.RED is Color.GREEN)
print(Color.__name__)
''',
    "methods_aliases_functions_and_errors": '''
from enum import Enum
class Color(Enum):
    RED = 1
    GREEN = 2
    BLUE = 3
    CRIMSON = 1

    def describe(self):
        return self.name.lower() + "=" + str(self.value)

class Mode(Enum):
    READ = "r"
    WRITE = "w"

def pick(c):
    if c is Color.RED:
        return "is red"
    if c == Color.GREEN:
        return "is green"
    return "other " + c.name

def main():
    print(Color.CRIMSON is Color.RED, Color.CRIMSON.name)
    print(Color.BLUE.describe())
    for c in Color:
        print(c.name, c.value, pick(c))
    print(Mode("w"), Mode.READ.value, [m.value for m in Mode])
    try:
        Color(9)
    except ValueError as e:
        print("error:", e)
    x = Color.GREEN
    print(x, repr(x), f"{x}", "%s" % x, isinstance(x, Color))
main()
''',
    # Regression: a boolean-producing expression must print True/False, not the
    # integer 1/0. isinstance reported its result as C `int` (unlike all/any,
    # which report `_Bool`), so print's boxed-dict-slot discriminator
    # (mojo_cstr_or_int_str) rendered the 0/1 bit as a bare integer — the
    # estate audit's `Color.GREEN Color.GREEN 1` where CPython prints `True`.
    # The isinstance lines are the ones that failed before the fix; the
    # all/any/comparison lines guard the shared `_Bool` path they all take.
    "bool_results_print_true_false": '''
from enum import Enum
class Color(Enum):
    RED = 1
    GREEN = 2

x = Color.GREEN
print(isinstance(x, Color))
print(isinstance(1, int), isinstance("a", str))
print(all([1, 0]), any([1, 0]))
print(x == Color.RED, x is Color.RED)
''',
}


def _run_compiled(src):
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        cfile, exe = os.path.join(tmp, "t.c"), os.path.join(tmp, "t")
        with open(cfile, "w") as f:
            f.write(compile_to_gimple(src))
        r = subprocess.run([find_gcc(), "-fgimple", "-I" + RUNTIME, "-o", exe, cfile,
                            os.path.join(RUNTIME, "fire_runtime.c"), "-lm"], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-500:]
        return subprocess.run([exe], capture_output=True, text=True)
    finally:
        for f in os.listdir(tmp):
            os.unlink(os.path.join(tmp, f))
        os.rmdir(tmp)


def test_plain_enums_match_cpython():
    for name, src in PROGRAMS.items():
        p = _run_compiled(src)
        want = subprocess.run([sys.executable, "-c", src], capture_output=True, text=True).stdout
        assert p.returncode == 0, f"{name}: exit {p.returncode}: {p.stderr[-200:]}"
        assert p.stdout == want, f"{name}: got {p.stdout!r}, CPython {want!r}"


# A module whose enum is ITERATED AT MODULE LEVEL and imported by the entry
# file. This is the shape `Tools/c-analyzer/c_parser/info.py` has, and the one
# a single-file test cannot reach: an imported module's source goes through
# `mojo.middle.module_parse.parse_module_source`, not through
# `_run_pipeline`, so the enum desugar used to be skipped there and `for m in
# Kind` iterated the class AS A VALUE — its struct type id word — raising
# `TypeError: object is not iterable` while the program was still starting up.
# The dict update is CPython's "iterable of pairs" form: its argument is a
# generator expression, which the old dict.update lowering handed to
# `mojo_dict_update(MojoDict *)` and read the generator's allocation as a dict
# header (one garbage entry).
CLOSURE_MODULE = '''
import enum

@enum.unique
class Kind(enum.Enum):
    TYPE = 'typedef'
    DECL = 'decl'
    OTHER = 'other'

    def upper(self):
        return self.name.upper()

    @classmethod
    def group_name(cls, m):
        return 'type' if m in cls.TYPES else m.value

MEMBER_VALUES = [m.value for m in Kind]
MEMBER_LABELS = [m.upper() for m in Kind]
TYPE_GROUP = frozenset([Kind.TYPE])
Kind.TYPES = TYPE_GROUP
Kind.EXTRA = 'extra'
Kind._GROUPS = {'type': TYPE_GROUP}
Kind._GROUPS.update((m.value, {m}) for m in Kind)
GROUP_COUNT = len(Kind._GROUPS)
# `class Base: kind = Kind.TYPE` — a CLASS-BODY attribute whose value is an
# enum member (a `Kind *` module global after the desugar). It is stored by
# the class statement's top-level store and read back through the run-time
# class table from a class OBJECT in a list, which is c_parser/info.py's
# `KIND_CLASSES = {cls.kind: cls for cls in [Variable, Function, ...]}`.
class Base:
    kind = Kind.TYPE

class Child(Base):
    pass

GROUPED = [c.kind.value for c in [Base, Child]]
'''

CLOSURE_ENTRY = '''
import enum_closure_mod
from enum_closure_mod import Kind as _KIND

print(enum_closure_mod.MEMBER_VALUES)
print(enum_closure_mod.MEMBER_LABELS)
print(enum_closure_mod.GROUP_COUNT)
# A CONSUMER module: the enum class is imported, so its member references and
# its iteration are NOT rewritten by the desugar (which only models the
# defining module). These are the `Tools/c-analyzer` shapes:
#   c_parser/match.py: `for k in _KIND` / `_KIND.TYPEDEF`
#   c_parser/__main__.py: `kind is KIND.FUNCTION`
print(_KIND.TYPE.value, _KIND.DECL.name)
# A post-hoc class attribute installed in the DEFINING module
# (`KIND._TYPE_DECLS = [...]` in c_parser/info.py, read by c_parser/match.py).
print(_KIND.EXTRA, len(_KIND.TYPES))
print(_KIND.group_name(_KIND.DECL), _KIND.group_name(_KIND.TYPE))
_imported = []
for _m in _KIND:
    _imported.append(_m.value)
print(_imported)
print([m.value for m in _KIND])
# `_KIND = _info.KIND` — the enum class reached through a MODULE and aliased
# to a module-level name, exactly c_parser/match.py's `_KIND = _info.KIND`.
# Its reads and classmethod calls resolve through the alias.
import enum_closure_mod as _em
_ALIAS = _em.Kind
print(_ALIAS.TYPE.value, _ALIAS.DECL.name)
print(_ALIAS.group_name(_ALIAS.DECL), _ALIAS.group_name(_ALIAS.TYPE))
print(len(_ALIAS.TYPES))
print({m.name: m.value for m in _ALIAS})
print(enum_closure_mod.GROUPED)
'''


def _run_compiled_closure(files):
    """Compile `files` (name -> text) with imports inlined, then run it.

    The entry is `__main__.py`; `compile_to_gimple(do_imports=True)` is the
    whole-closure path `fire.py build` uses, and the only one that exercises
    an imported module's own enum lowering."""
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in files.items():
            with open(os.path.join(tmp, name), "w") as f:
                f.write(text)
        cfile, exe = os.path.join(tmp, "t.c"), os.path.join(tmp, "t")
        c_src = compile_to_gimple(
            files["__main__.py"], do_imports=True,
            filename=os.path.join(tmp, "__main__.py"))
        with open(cfile, "w") as f:
            f.write(c_src)
        sources = [cfile, os.path.join(RUNTIME, "fire_runtime.c")]
        # A generator expression becomes a real coroutine: link its runtime
        # exactly as test_dict_tuple_key.run_compiled does.
        import platform
        arch = ("fire_coro_ctx_aarch64.S"
                if platform.machine().lower() in ("arm64", "aarch64")
                else "fire_coro_ctx_generic.c")
        sources += [os.path.join(RUNTIME, x) for x in
                    ("fire_coro_gen.c", "fire_coro.c", "fire_async_sched.c", arch)]
        r = subprocess.run([find_gcc(), "-fgimple", "-I" + RUNTIME, "-o", exe, *sources, "-lm"],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-800:]
        return subprocess.run([exe], capture_output=True, text=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_imported_module_enum_iterates_like_cpython():
    files = {"enum_closure_mod.py": CLOSURE_MODULE, "__main__.py": CLOSURE_ENTRY}
    p = _run_compiled_closure(files)
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in files.items():
            with open(os.path.join(tmp, name), "w") as f:
                f.write(text)
        want = subprocess.run([sys.executable, "__main__.py"], cwd=tmp,
                              capture_output=True, text=True).stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert p.returncode == 0, f"imported enum: exit {p.returncode}: {p.stderr[-300:]}"
    assert p.stdout == want, f"imported enum: got {p.stdout!r}, CPython {want!r}"


# The smallest shape of the same cross-module fault. The classmethod's return is
# `'type' if m is Kind.TYPE else m.value`: the solver answers `str` (a refined row) while the
# backend's measured type for an untyped `m.value` is the boxed word. The DEFINER
# adopts the solver's `char *`, but an importer that measured the word first kept
# `int64_t` for the call site, so `-Wint-conversion` rejected the caller's
# `char *` assignment. Both sides must read one S3 decision (`method_definer_ret`).
REFINED_METHOD_MODULE = '''
from enum import Enum
class Kind(Enum):
    TYPE = 'typedef'
    DECL = 'decl'

    @classmethod
    def group_name(cls, m):
        return 'type' if m is Kind.TYPE else m.value
'''

REFINED_METHOD_ENTRY = '''
from enum_closure_mod import Kind
print(Kind.group_name(Kind.DECL))
print(Kind.group_name(Kind.TYPE))
'''


def test_imported_refined_method_return_matches_definer():
    files = {"enum_closure_mod.py": REFINED_METHOD_MODULE, "__main__.py": REFINED_METHOD_ENTRY}
    p = _run_compiled_closure(files)
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in files.items():
            with open(os.path.join(tmp, name), "w") as f:
                f.write(text)
        want = subprocess.run([sys.executable, "__main__.py"], cwd=tmp,
                              capture_output=True, text=True).stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert p.returncode == 0, f"refined method: exit {p.returncode}: {p.stderr[-300:]}"
    assert p.stdout == want, f"refined method: got {p.stdout!r}, CPython {want!r}"


# The smallest shape of the S4 parameter-adoption fault (gate-enum-desugar,
# fixed 2026-12-22): FIRE_TSOLVE_PARAMS defaults ON, so the solver refines
# `group_name`'s unannotated parameter `m` to `Kind *`. The `in` lowering then
# cast the needle to `char *` and asked `mojo_in_dispatch_str` — STRING
# membership against the frozenset of members — and a struct word is not a
# string, so every test answered False and `group_name(Kind.TYPE)` printed the
# member's value where CPython prints 'type'. The needle must reach the
# word-aware `mojo_in_dispatch_int`, which classifies the word by provenance
# (a struct instance is not a str). Pins the shape without the iteration /
# aliasing machinery of the cases above, so a future bisect names this.
MEMBER_NEEDLE_MODULE = '''
from enum import Enum
class Kind(Enum):
    TYPE = 'typedef'
    DECL = 'decl'

    @classmethod
    def group_name(cls, m):
        return 'type' if m in cls.TYPES else m.value

TYPE_GROUP = frozenset([Kind.TYPE])
Kind.TYPES = TYPE_GROUP
'''

MEMBER_NEEDLE_ENTRY = '''
from member_needle_mod import Kind
print(Kind.group_name(Kind.TYPE))
print(Kind.group_name(Kind.DECL))
'''


def test_struct_needle_membership_under_solver_defaults():
    files = {"member_needle_mod.py": MEMBER_NEEDLE_MODULE, "__main__.py": MEMBER_NEEDLE_ENTRY}
    p = _run_compiled_closure(files)
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in files.items():
            with open(os.path.join(tmp, name), "w") as f:
                f.write(text)
        want = subprocess.run([sys.executable, "__main__.py"], cwd=tmp,
                              capture_output=True, text=True).stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert p.returncode == 0, f"struct needle: exit {p.returncode}: {p.stderr[-300:]}"
    assert p.stdout == want, f"struct needle: got {p.stdout!r}, CPython {want!r}"


# The CALL-valued sibling of the case above (CODEGEN_classattr_seed_clobbers_imported_posthoc_attr).
# `Kind.TYPES = frozenset([Kind.TYPE])` stores a computed value from the definer's toplevel, but
# the entry's `_mojo_classattr_init` seeded `_classattr_Kind__TYPES` to a zero set and ran AFTER
# the definer's toplevel, so every read saw an empty set and `TYPE` answered not-a-member. A
# literal RHS re-seeds the same value (harmless); only a computed RHS exposes the ordering.
CALL_RHS_MEMBER_MODULE = '''
from enum import Enum
class Kind(Enum):
    TYPE = 'typedef'
    DECL = 'decl'

    @classmethod
    def group_name(cls, m):
        return 'type' if m in cls.TYPES else m.value

Kind.TYPES = frozenset([Kind.TYPE])
'''


def test_call_rhs_post_hoc_classattr_survives_importer_seed():
    files = {"member_needle_mod.py": CALL_RHS_MEMBER_MODULE, "__main__.py": MEMBER_NEEDLE_ENTRY}
    p = _run_compiled_closure(files)
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in files.items():
            with open(os.path.join(tmp, name), "w") as f:
                f.write(text)
        want = subprocess.run([sys.executable, "__main__.py"], cwd=tmp,
                              capture_output=True, text=True).stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert p.returncode == 0, f"call rhs classattr: exit {p.returncode}: {p.stderr[-300:]}"
    assert p.stdout == want, f"call rhs classattr: got {p.stdout!r}, CPython {want!r}"


def test_module_alias_attr_chain_uppercase():
    """Pin: `import mod as M` with an uppercase alias must not lower `M.Kind`
    to the UNRESOLVED-import 0 stub, so `M.Kind.group_name(M.Kind.TYPE)` and
    `M.Kind.TYPE.value` no longer dereference NULL (SIGSEGV)."""
    files = {"member_needle_mod.py": MEMBER_NEEDLE_MODULE,
             "__main__.py": "import member_needle_mod as M\n"
                            "print(M.Kind.group_name(M.Kind.TYPE))\n"
                            "print(M.Kind.TYPE.value)\n"}
    p = _run_compiled_closure(files)
    tmp = tempfile.mkdtemp(dir=HERE)
    try:
        for name, text in files.items():
            with open(os.path.join(tmp, name), "w") as f:
                f.write(text)
        want = subprocess.run([sys.executable, "__main__.py"], cwd=tmp,
                              capture_output=True, text=True).stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert p.returncode == 0, f"module alias attr chain: exit {p.returncode}: {p.stderr[-300:]}"
    assert p.stdout == want, f"module alias attr chain: got {p.stdout!r}, CPython {want!r}"


if __name__ == "__main__":
    test_plain_enums_match_cpython()
    test_imported_module_enum_iterates_like_cpython()
    test_imported_refined_method_return_matches_definer()
    test_struct_needle_membership_under_solver_defaults()
    test_call_rhs_post_hoc_classattr_survives_importer_seed()
    test_module_alias_attr_chain_uppercase()
    print("PASS")
