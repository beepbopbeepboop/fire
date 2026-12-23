#!/usr/bin/env python3
"""Regression: a dylib module's generated C must not depend on which modules
the same process compiled before it.

`build_stdlib_dylib.build` hands modules to pool workers, so the set and order
of siblings a worker has already compiled is scheduling, not input. A module's
compile used to publish its C signatures to a process-wide registry that the
next module's import pass read. `std/python/_cpython.mojo`, when it landed in a
worker that had done `std/ffi/__init__.mojo`, declared
`extern _DLHandle * ..._borrow` for a struct it never typedefs: gcc refused the
unit and about one stdlib dylib build in five printed a `skip` line that the
next build did not.

The fixture is that shape reduced: `OwnedHandle.borrow()` returns a private
struct the importer has no typedef for. The importer goes through the real
per-module job first, after its definer, and with foreign evidence in the
process; every C text must be the same. Then `build()` itself, in process,
must leave its caller's cross-module evidence as it found it.

The object cache is the same leak across builds: an importer's call sites
decide how the definer types a field, so that evidence has to be in the
definer's key, or a changed importer replays the object the old one asked for.

Run: python3 test_dylib_module_isolation.py
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
# The cache check below must miss for its own reasons, not hit an object an
# earlier run published, so the store is private. Set before `cas` is imported.
_STORE = tempfile.TemporaryDirectory(prefix='dylib_isolation_cas_')
os.environ['GMOJO_HOME'] = _STORE.name

import build_stdlib_dylib as bsd
import mojo.middle.cross_module as cross_module

PASS, FAIL = [], []

DEFINER = '''\
struct _RawHandle(ImplicitlyCopyable):
    var word: Int

    def __init__(out self, word: Int):
        self.word = word


struct OwnedHandle:
    var raw: _RawHandle

    def __init__(out self, word: Int):
        self.raw = _RawHandle(word)

    def borrow(self) -> _RawHandle:
        return self.raw
'''

IMPORTER = '''\
from isodefiner import OwnedHandle


struct Library:
    var lib: OwnedHandle

    def __init__(out self):
        self.lib = OwnedHandle(7)

    def touch(self) -> Int:
        print(self.lib.borrow())
        return 1
'''


# `show` prints a field whose class only an importer's `put(...)` decides.
LABEL = '''\
class Label:
    def __init__(self):
        self.s = None
    def put(self, s):
        self.s = s
    def show(self):
        print(self.s)
'''


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if detail and not cond else ""))


def job(path, workdir):
    """(generated C, error) of one uncached per-module job."""
    row = bsd._compile_module_job(path, workdir, False)
    with open(os.path.join(workdir, row[1] + '.c')) as f:
        return f.read(), row[4]


def differing_lines(a, b):
    other = set(b.splitlines())
    return [line for line in a.splitlines() if line not in other][:5]


with tempfile.TemporaryDirectory() as td:
    paths = {}
    for stem, text in (('isodefiner', DEFINER), ('isoimporter', IMPORTER)):
        paths[stem] = os.path.join(td, stem + '.mojo')
        with open(paths[stem], 'w') as f:
            f.write(text)

    alone, err = job(paths['isoimporter'], td)
    check('importer compiles before its definer', err is None, err)
    check('the fixture reaches the imported method',
          'OwnedHandle_borrow' in alone and '_RawHandle' not in alone)
    definer_first, err = job(paths['isodefiner'], td)
    check('definer compiles', err is None, err)
    after, err = job(paths['isoimporter'], td)
    check('importer compiles after its definer', err is None, err)
    check('importer C is the same after its definer', after == alone,
          differing_lines(after, alone))
    definer_again, err = job(paths['isodefiner'], td)
    check('definer C is the same after its importer', definer_again == definer_first,
          differing_lines(definer_again, definer_first))

    # Evidence a surrounding compile holds: a job must not read it, and a
    # build must give it back.
    held = {'kinds': {'isodefiner.OwnedHandle.__init__': {'#1': ['p']}},
            'ret_classes': {'isodefiner': {'OwnedHandle.borrow': 'refs'}},
            'number_slots': {os.path.realpath(paths['isodefiner']): {
                'name': 'isodefiner', 'fields': {'OwnedHandle': {'raw': 'float'}},
                'fns': {'OwnedHandle.borrow': {'params': {}, 'ret': 'float', 'locals': []}},
                'globals': []}}}
    cross_module.install(held)
    seeded, err = job(paths['isoimporter'], td)
    check('a job ignores evidence it was not handed', seeded == alone,
          differing_lines(seeded, alone))
    cross_module.install(held)
    real_job = bsd._compile_module_job
    seen = []

    def _recording_job(path, *args, **kwargs):
        row = real_job(path, *args, **kwargs)
        seen.append(os.path.basename(path))
        return row

    class _StopAfterModules(Exception):
        pass

    def _stop(*_args, **_kwargs):
        # Everything after the per-module jobs is the runtime compile and the
        # link, which this check has no use for.
        raise _StopAfterModules()

    real_defined = bsd._defined_symbols_by_object
    real_runtime = bsd.runtime_units
    bsd._compile_module_job = _recording_job
    bsd._defined_symbols_by_object = _stop
    bsd.runtime_units = _stop
    try:
        bsd.build([paths['isodefiner'], paths['isoimporter']],
                  os.path.join(td, 'iso' + bsd._dylib_ext()), use_cache=False, jobs=1)
        stopped = False
    except _StopAfterModules:
        stopped = True
    finally:
        bsd._compile_module_job = real_job
        bsd._defined_symbols_by_object = real_defined
        bsd.runtime_units = real_runtime
    check('build() ran both modules',
          stopped and seen == ['isodefiner.mojo', 'isoimporter.mojo'], (stopped, seen))
    check("build() restores its caller's evidence", cross_module.snapshot() == held,
          cross_module.snapshot())

with tempfile.TemporaryDirectory() as td:
    path = os.path.join(td, 'isolabel.py')
    with open(path, 'w') as f:
        f.write(LABEL)
    texts, hits = [], []
    for arg in ('"x"', '3', '3'):
        cross_module.reset()
        cross_module.scan_module_calls(
            f'from isolabel import Label\n\ndef main():\n    a = Label()\n    a.put({arg})\n',
            'isomain')
        row = bsd._compile_module_job(path, td, True,
                                      cross_snapshot=cross_module.snapshot())
        check(f'cached job compiles for put({arg})', row[4] is None, row[4])
        with open(os.path.join(td, row[1] + '.c')) as f:
            texts.append(f.read())
        hits.append(row[5])
    check('the evidence changes the definer C', texts[0] != texts[1])
    check('changed evidence misses the cache, the same evidence hits it',
          hits == [False, False, True], hits)

print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
