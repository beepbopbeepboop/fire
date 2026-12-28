#!/usr/bin/env python3
"""imports.py — the module-resolution authority (MODULE_CACHE_DESIGN.md).

`import` is the seam, and *identity* is the rule that makes it safe. Like
CPython's `sys.modules`, a build has **exactly one module per fully-qualified
name**: the first resolution along a single ordered `MOJO_PATH` wins, is cached,
and is shared by every importer (the client and, transitively, every module).
So `import io` denotes one `io` everywhere — two different `io`s can't coexist,
which is the whole point.

Resolving a module also: builds/finds its content-addressed dylib (CAS), reads
its `__mojo_reflect` ABI, and lets the caller record that dylib on the program's
link line. The loader then binds the symbols — we don't reinvent dyld.
"""
import os
import sys

import cas
import build_stdlib_dylib as bsd
from build_config import find_gcc
from module_loader import read_reflection, compiler_source_dir


# How far up the tree a CPython source checkout is looked for. A `Lib/os.py`
# is never more than a couple of levels above a `Tools/<tool>/` entry file
# (`Lib` is a SIBLING of `Tools`, so the root is two levels up from
# `Tools/<tool>/x.py`), and a bound is what keeps this from walking a
# filesystem root on a pathologically deep checkout.
_CPYTHON_LIB_WALK = 8
# start dir -> detected `Lib` (or None). One `os.path.exists` per ancestor per
# DISTINCT start directory, memoized because `_module_candidate_paths` asks the
# same question once per imported module name.
_cpython_lib_cache: dict = {}


def cpython_lib_root(start_dir):
    """`start_dir`'s nearest ancestor's `Lib/` if that ancestor is a CPython
    source checkout, else None.

    A CPython checkout is recognised by `Lib/os.py` — `os` is the one module
    every CPython `Lib/` has, it is a top-level file rather than a package, and
    no ordinary project directory has a `Lib/os.py` in it. This is what lets a
    build whose ENTRY file lives in `Tools/` reach `Lib/`: `Lib` is a SIBLING of
    `Tools`, not an ancestor, so no upward walk from `Tools/c-analyzer/` ever
    arrives there — the whole reason `import argparse` used to degrade to a
    receiver stub from inside a CPython checkout (see
    “The compiler has no way to see CPython's `Lib/` from an entry file outside it”).

    One definition, used by both consumers that need the answer: this
    resolver's `_find` (which can only look along MOJO_PATH, so the directory
    has to be handed to it) and `emit_resolve._module_candidate_paths` (the
    inline importer's own importer-anchored search list)."""
    if not start_dir:
        return None
    key = os.path.realpath(start_dir)
    if key in _cpython_lib_cache:
        return _cpython_lib_cache[key]
    found = None
    d = key
    for _ in range(_CPYTHON_LIB_WALK):
        if not d or d == os.path.sep:
            break
        cand = os.path.join(d, 'Lib')
        if os.path.exists(os.path.join(cand, 'os.py')):
            # `realpath`, not the walked `d`: a checkout reached THROUGH a
            # symlinked `Lib` (a mirrored work tree, a bind mount, a
            # `ln -s` into a scratch dir) otherwise hands the search list a
            # second spelling of every module it contains, and the very next
            # import of one of them resolves through the walked ancestor to
            # the real path instead — the same module compiled twice into one
            # translation unit, which is the one-identity-per-name rule this
            # whole module exists to enforce (and `default_mojo_path` already
            # dedups on `realpath` for the same reason).
            found = os.path.realpath(cand)
            break
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    _cpython_lib_cache[key] = found
    return found


def default_mojo_path():
    """The ordered search path, like sys.path. Because Mojo is a superset of
    Python, we honor both pathing env vars: **$MOJO_PATH first (ours wins)**, then
    $PYTHONPATH, then the project dir, the runtime test dir, and the stdlib root.
    Deduped, order preserved.

    `$PYTHONPATH` naming a CPython `Lib/` works only because `_find` probes the
    `.py` spelling too (see its own comment); before that it silently resolved
    nothing, which is worth stating because the env var looked like it should
    have been enough."""
    parts = []
    for var in ('MOJO_PATH', 'PYTHONPATH'):     # ours preferred, then Python's
        env = os.environ.get(var)
        if env:
            parts += [d for d in env.split(os.pathsep) if d]
    # Resolved per call, not in a module global: this module initialises before
    # module_loader in the self-hosted binary, and there `__file__` names no
    # directory (see `compiler_source_dir`).
    here = compiler_source_dir(__file__)
    parts += [here, os.path.join(here, 'runtime')]
    try:
        from module_loader import STDLIB_PATH
        if STDLIB_PATH and os.path.isdir(STDLIB_PATH):
            parts.append(STDLIB_PATH)
    except Exception:
        pass
    seen, out = set(), []
    for d in parts:
        rd = os.path.realpath(d)
        if rd not in seen:
            seen.add(rd)
            out.append(d)
    return out


# ── Modules that only SOME platform's CPython build provides ───────────────
#
# The missing-module diagnostic (`error: unable to locate module 'X'`, raised
# from `emit_resolve._raise_missing_module`) exists to refuse a name that
# denotes no module at all — a typo, or a module somebody forgot to put on the
# search path. A PLATFORM-SPECIFIC module is neither. `nt`, `_winapi`,
# `_overlapped`, `_wmi`, `msvcrt`, `winreg` and `winsound` are real modules of
# CPython's Windows build; `posix`, `pwd`, `grp`, `fcntl`, `termios`,
# `resource`, `syslog`, `_posixsubprocess` and `_posixshmem` are real modules
# of its POSIX build, and `_scproxy` of its macOS build. A CPython `Lib/`
# source checkout is platform-neutral and names both sides of an if on
# purpose: `os.py` imports `nt` in its `elif 'nt' in _names:` arm, and
# `multiprocessing/popen_spawn_win32.py` — a whole FILE the platform picks at
# run time — imports `_winapi` at module level with no guard at all. Refusing
# those at compile time makes each of those stdlib modules uncompilable on the
# other platform, which is the state recorded by
# the Lib/contextlib compile-fail bug (closed a20n490)
# as "the import closure is the first wall".
#
# Deliberately NOT "every module this compiler cannot resolve":
#   * a genuinely misspelled name must keep its compile-time diagnostic, and
#   * a module that is a shared EXTENSION on one platform and a BUILTIN on
#     another (`_json`, `_csv`, `_sha2`, `_pickle`, `_random`, ...) is
#     resolvable here and must be imported for real, never skipped.
# So the set is exactly the CPython modules whose absence from THIS host says
# nothing about whether the name is real. It is read off the CPython source
# tree the resolver already targets: `PC/config.c`'s `PyImport_Inittab` and the
# per-module `PC/*.c`/`Modules/overlapped.c` files for the Windows-only names,
# and `Modules/Setup.stdlib.in`'s UN*X block plus `@MODULE_PWD_TRUE@` for the
# POSIX-only ones. Names CPython has since REMOVED (`_msi`, `spwd`, `_crypt`,
# `ossaudiodev`) are absent on purpose: `import spwd` is a real error on 3.14
# and must keep its diagnostic.
PLATFORM_ONLY_MODULES = frozenset({
    # Windows build only.
    'nt', '_winapi', '_overlapped', '_wmi', 'msvcrt', 'winreg', 'winsound',
    # POSIX (UN*X) build only.
    'posix', 'pwd', 'grp', 'fcntl', 'termios', 'resource', 'syslog',
    '_posixsubprocess', '_posixshmem',
    # macOS build only.
    '_scproxy',
})


# The standard-library module names of the CPython this compiler was built
# against (`sys.stdlib_module_names`, 3.15), embedded because the SELF-HOSTED
# compiler has no host Python to ask. `emit_resolve._module_missing` decides
# "is this a real Python module" with `importlib.util.find_spec`; the compiled
# binary cannot run that probe, so `import os` / `import ctypes` reported
# `unable to locate module` and `--dump-full fire.py` diverged from the
# reference Python run. The table is consulted ONLY when the host probe could
# not run, so the reference Python's own answer (site-packages included) stays
# authoritative. Regenerate with:
#   python3 -c "import sys; print(sorted(sys.stdlib_module_names))"
STDLIB_MODULE_NAMES = frozenset({
    '__future__', '_abc', '_aix_support', '_android_support', '_apple_support', '_ast',
    '_ast_unparse', '_asyncio', '_bisect', '_blake2', '_bz2', '_codecs', '_codecs_cn',
    '_codecs_hk', '_codecs_iso2022', '_codecs_jp', '_codecs_kr', '_codecs_tw',
    '_collections', '_collections_abc', '_colorize', '_compat_pickle', '_contextvars',
    '_csv', '_ctypes', '_curses', '_curses_panel', '_datetime', '_dbm', '_decimal',
    '_elementtree', '_frozen_importlib', '_frozen_importlib_external', '_functools',
    '_gdbm', '_hashlib', '_heapq', '_hmac', '_imp', '_interpchannels', '_interpqueues',
    '_interpreters', '_io', '_ios_support', '_json', '_locale', '_lsprof', '_lzma',
    '_markupbase', '_math_integer', '_md5', '_multibytecodec', '_multiprocessing',
    '_opcode', '_opcode_metadata', '_operator', '_osx_support', '_overlapped',
    '_pickle', '_posixshmem', '_posixsubprocess', '_py_abc', '_py_warnings',
    '_pydatetime', '_pydecimal', '_pyio', '_pylong', '_pyrepl', '_queue', '_random',
    '_remote_debugging', '_scproxy', '_sha1', '_sha2', '_sha3', '_signal',
    '_sitebuiltins', '_socket', '_sqlite3', '_sre', '_ssl', '_stat', '_statistics',
    '_string', '_strptime', '_struct', '_suggestions', '_symtable', '_sysconfig',
    '_thread', '_threading_local', '_tkinter', '_tokenize', '_tracemalloc', '_types',
    '_typing', '_uuid', '_warnings', '_weakref', '_weakrefset', '_winapi', '_wmi',
    '_zoneinfo', '_zstd', 'abc', 'annotationlib', 'antigravity', 'argparse', 'array',
    'ast', 'asyncio', 'atexit', 'base64', 'bdb', 'binascii', 'bisect', 'builtins',
    'bz2', 'cProfile', 'calendar', 'cmath', 'cmd', 'code', 'codecs', 'codeop',
    'collections', 'colorsys', 'compileall', 'compression', 'concurrent',
    'configparser', 'contextlib', 'contextvars', 'copy', 'copyreg', 'csv', 'ctypes',
    'curses', 'dataclasses', 'datetime', 'dbm', 'decimal', 'difflib', 'dis', 'doctest',
    'email', 'encodings', 'ensurepip', 'enum', 'errno', 'faulthandler', 'fcntl',
    'filecmp', 'fileinput', 'fnmatch', 'fractions', 'ftplib', 'functools', 'gc',
    'genericpath', 'getopt', 'getpass', 'gettext', 'glob', 'graphlib', 'grp', 'gzip',
    'hashlib', 'heapq', 'hmac', 'html', 'http', 'idlelib', 'imaplib', 'importlib',
    'inspect', 'io', 'ipaddress', 'itertools', 'json', 'keyword', 'linecache', 'locale',
    'logging', 'lzma', 'mailbox', 'marshal', 'math', 'mimetypes', 'mmap',
    'modulefinder', 'msvcrt', 'multiprocessing', 'netrc', 'nt', 'ntpath', 'nturl2path',
    'numbers', 'opcode', 'operator', 'optparse', 'os', 'pathlib', 'pdb', 'pickle',
    'pickletools', 'pkgutil', 'platform', 'plistlib', 'poplib', 'posix', 'posixpath',
    'pprint', 'profile', 'profiling', 'pstats', 'pty', 'pwd', 'py_compile', 'pyclbr',
    'pydoc', 'pydoc_data', 'pyexpat', 'queue', 'quopri', 'random', 're', 'readline',
    'reprlib', 'resource', 'rlcompleter', 'runpy', 'sched', 'secrets', 'select',
    'selectors', 'shelve', 'shlex', 'shutil', 'signal', 'site', 'smtplib', 'socket',
    'socketserver', 'sqlite3', 'ssl', 'stat', 'statistics', 'string', 'stringprep',
    'struct', 'subprocess', 'symtable', 'sys', 'sysconfig', 'syslog', 'tabnanny',
    'tarfile', 'tempfile', 'termios', 'textwrap', 'this', 'threading', 'time', 'timeit',
    'tkinter', 'token', 'tokenize', 'tomllib', 'trace', 'traceback', 'tracemalloc',
    'tty', 'turtle', 'turtledemo', 'types', 'typing', 'unicodedata', 'unittest',
    'urllib', 'uuid', 'venv', 'warnings', 'wave', 'weakref', 'webbrowser', 'winreg',
    'winsound', 'wsgiref', 'xml', 'xmlrpc', 'zipapp', 'zipfile', 'zipimport', 'zlib',
    'zoneinfo'
})


def is_stdlib_module(name: str) -> bool:
    """Is the ROOT of `name` (`os` for `os.path`) a CPython standard-library module?"""
    root = name.split('.')[0]
    return root in STDLIB_MODULE_NAMES



def is_platform_only(name: str) -> bool:
    """Does `name` denote a module that only some platform's CPython provides?

    Contract for callers: ask this only AFTER your own resolution of `name`
    FAILED. Several entries resolve on a POSIX host (`posix`, `pwd`, `grp`,
    `fcntl`, `termios`, `resource`, `_posixsubprocess`, `_posixshmem`) and must
    be imported for real; the table's job is what to conclude from a FAILURE,
    not to pre-empt resolution. That is why
    `emit_resolve._module_missing` consults it as its LAST step, after
    `importlib.util.find_spec`, the importer-anchored search path and
    `resolve()` have all come back empty: at that point membership means "the
    name is real; this host's CPython build just does not carry it", so the
    failure belongs to run time (`ImportError`), not to compilation.

    `name` is a bare module name as written (`nt`), not a dotted submodule
    path; a dotted name's root is what resolution fails on first."""
    return name in PLATFORM_ONLY_MODULES


class ModuleEntry:
    """One resolved module: its identity (fully-qualified name), canonical source,
    dylib, and reflection ABI. The dylib/exports are absent if it didn't resolve."""
    __slots__ = ('name', 'source', 'dylib', 'exports')

    def __init__(self, name, source, dylib, exports):
        self.name = name
        self.source = source
        self.dylib = dylib
        self.exports = exports

    @property
    def symbol_prefix(self):
        """Identity as a C symbol prefix: std.io -> std_io. Distinct names get
        distinct prefixes, so a local `io` and `std.io` never collide."""
        return self.name.replace('.', '_')


class Resolver:
    """The module-resolution authority for one build — our `sys.modules`.

    One ordered MOJO_PATH; one module per fully-qualified name; first match wins
    and is cached, so every importer shares the same module. Shadowed candidates
    on the path are reported (first-wins, Python-style) rather than silently
    producing two different modules with the same name.
    """

    def __init__(self, path=None, gcc=None, flags=()):
        # `if path`: the compiled call pads the `None` default with the NULL word, which is not
        # `None` to an `is not None` test, so `list(NULL)` raised "object is not iterable".
        # (An explicit EMPTY search path now means the default path; no caller passes one.)
        self.path = list(path) if path else default_mojo_path()
        self.gcc = gcc or find_gcc()
        # `if flags`: the compiled call pads the `()` default with the NULL word, and
        # `tuple(NULL)` raised "object is not iterable" -- import resolution died
        # on its first use. An empty or missing `flags` is `()` either way.
        self.flags = tuple(flags) if flags else ()
        self._modules = {}     # fqname -> ModuleEntry  (the sys.modules analog)

    def resolve(self, name: str) -> ModuleEntry:
        if name in self._modules:
            return self._modules[name]
        source, shadowed = self._find(name)
        if shadowed:
            sys.stderr.write(
                f"# import note: {name!r} resolved to {source} "
                f"(shadows {shadowed}); first on MOJO_PATH wins\n")
        dylib, exports = None, {}
        if source:
            dylib = self._dylib(source)
            if dylib:
                try:
                    exports = read_reflection(dylib)
                except Exception:
                    exports = {}
        entry = ModuleEntry(name, source, dylib, exports)
        self._modules[name] = entry        # identity fixed for the rest of the build
        return entry

    def _find(self, name: str):
        """First file providing `name` along MOJO_PATH, plus the first shadowed
        candidate if the name is provided more than once.

        Both `.mojo` AND `.py` spellings, because Mojo is a superset of Python
        and a `.py` file on the search path IS a provider — probing only
        `.mojo` made `$PYTHONPATH` useless for pointing at a CPython `Lib/`
        (`$PYTHONPATH=<checkout>/Lib` left `resolve_source('argparse')` at
        None), which is half of why a build whose entry file sits in a CPython
        checkout could not see `Lib/` at all: see
        “The compiler has no way to see CPython's `Lib/` from an entry file outside it”.

        Extension is the INNER priority and LOCATION the outer one, so a real
        match in a closer directory still wins over an unrelated same-named
        `.py` further along the path. That ordering is the same rule
        `emit_resolve._module_candidate_paths` already applies, and it is the
        one that matters here: `$PYTHONPATH` entries come first precisely so
        they can shadow, and the compiler's source and runtime
        directories and `STDLIB_PATH` (this compiler's
        own directories, whose `.py` files are its *implementation*) come last.

        Within one location a `.mojo` file still wins over a `.py` sibling: the
        self-hosted stdlib modules are the ones a compiled program means when it
        says `import std.io`, and a project that ships both has said which it
        wants."""
        rel = name.replace('.', os.sep)
        found, shadowed = None, None
        for d in self.path:
            for cand in (os.path.join(d, rel + '.mojo'),
                         os.path.join(d, rel, '__init__.mojo'),
                         os.path.join(d, rel + '.py'),
                         os.path.join(d, rel, '__init__.py')):
                if os.path.exists(cand):
                    if found is None:
                        found = cand
                    elif shadowed is None and \
                            os.path.realpath(cand) != os.path.realpath(found):
                        shadowed = cand
                    break
        return found, shadowed

    def _dylib(self, source: str):
        src = open(source).read()
        # Fold in the module's imported signatures (review finding #2): they are
        # baked into the generated C as extern decls, so a dependency's signature
        # change must invalidate this dylib even when its own source is unchanged
        # — mirroring cas.module_key.
        sigs = '\n'.join(sorted(bsd._imported_sigs(src)))
        key = 'dylib/' + cas._hash(
            'mojo-dylib-v1', cas.ABI_VERSION, cas.compiler_fingerprint(),
            cas.toolchain_fingerprint(self.gcc, self.flags), src, sigs)
        dylib = cas.path_for(key, '.dylib')
        if not os.path.exists(dylib):
            os.makedirs(os.path.dirname(dylib), exist_ok=True)
            try:
                bsd.build([source], dylib)
            except Exception:
                return None
        return dylib


# ── Process-global authority (our sys.modules), shared by codegen + driver ──

_RESOLVER = None


def get_resolver() -> Resolver:
    global _RESOLVER
    if _RESOLVER is None:
        _RESOLVER = Resolver()
    return _RESOLVER


def reset_resolver(path=None, gcc=None, flags=()):
    """Start a fresh authority (e.g. a new build, or tests with a temp MOJO_PATH)."""
    global _RESOLVER
    _RESOLVER = Resolver(path=path, gcc=gcc, flags=flags)
    return _RESOLVER


# Thin name-keyed accessors — all go through the one authority.
def resolve(name: str) -> ModuleEntry:
    return get_resolver().resolve(name)


def module_dylib(name: str, gcc=None, flags=()):
    return get_resolver().resolve(name).dylib


def import_exports(name: str, gcc=None, flags=()) -> dict:
    return get_resolver().resolve(name).exports


def resolve_source(name: str):
    # Only the source *path* is wanted (codegen parses it to find a struct/generic
    # definition). Do NOT go through resolve(), which builds the whole dylib — that
    # turns a parse into a recursive build of the module's entire import closure
    # (each in its own large-stack thread), which on the stdlib never terminates in
    # any reasonable time. If the module was already fully resolved, reuse its entry.
    r = get_resolver()
    if name in r._modules:
        return r._modules[name].source
    found, _shadowed = r._find(name)
    return found
