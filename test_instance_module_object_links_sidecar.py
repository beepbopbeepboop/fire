#!/usr/bin/env python3
"""Pin the `.links` sidecar cache paths of `monomorphize._instance_module_object`.

F9 (commit b3de56e83, under the gate-gimple filing deleted with its fix
`513acde30`) made a standalone
module-object compile publish a `.links` sidecar under its CAS key, made a
cache hit return the memoised dependency list, and made a hit whose object
predates the sidecar rebuild once to learn it. Probes only exercised the
miss path; this pin covers all four paths of `_instance_module_object`
(`monomorphize.py`, memo `_INSTANCE_MODULE_OBJECTS`) with the compiler
boundary stubbed -- no compiler build, no gcc:

1. miss: build, publish `.o`, publish `.links` from
   `build_stdlib_dylib._LAST_INSTANCE_OBJECTS`, memoise `(path, deps)`,
   append each dep to `gen._link_objects`.
2. memo hit: no rebuild; the memoised deps are re-appended to a DIFFERENT
   gen's `_link_objects`.
3. CAS hit without a sidecar: rebuild once, publish the rebuilt `.o` and
   the `.links` sidecar; the following call is a memo hit.
4. build failure: memoise the falsy `''`; the next call returns None
   without retrying.

Red-before experiments (run against this file, then reverted):

- Memo-hit dependency re-append deleted from `_instance_module_object`:
  `FAIL case2-memo-hit: memo hit did not re-append deps to the new gen:
  []`, and case 3's follow-up memo-hit call fails the same way (2 passed,
  2 failed).
- Missing-sidecar rebuild branch deleted
  (`if _hit and cas.lookup(key, '.links') is None: ...`):
  `FAIL case3-cas-hit-without-sidecar: hit without sidecar did not
  rebuild once (0 builds)` (3 passed, 1 failed).

This pin landed with the deletion of its part doc (the `gate-gimple`
gate doc's part 2): the behaviour was already in-tree, only unpinned.
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cas
import monomorphize
import build_stdlib_dylib as _bsd

MODULE = 'fake.mod'
GCC = 'fake-gcc-stub'
FLAGS = ('-O0',)
SRC_TEXT = 'fn fake() -> Int:\n    return 1\n'

# One build counter + fake deps for the whole run; every case resets them.
STATE = {'build_calls': 0, 'fail_build': False, 'deps': []}


class FakeGen:
    """The part of a `GimpleGen` `_instance_module_object` touches."""

    def __init__(self, src_path):
        self._link_objects = []
        self._target_arch = None
        self._src_path = src_path

    def _parsed_import(self, module):
        return (self._src_path, SRC_TEXT, module)


class _Completed:
    stdout = 'fake-gcc-stub 1.0\n'
    returncode = 0


def _fake_compile_module_to_c(src, path, module_name, linkable=True,
                              no_mangle=(), publish_signatures=False,
                              arch=None):
    STATE['build_calls'] += 1
    if STATE['fail_build']:
        raise RuntimeError('fake compile failure')
    _bsd._LAST_INSTANCE_OBJECTS[:] = list(STATE['deps'])
    return '/* fake C */\n'


def _fake_run(argv, **_kw):
    """`subprocess.run` stand-in: materialise the `-o` output, run nothing."""
    argv = list(argv)
    if '-o' in argv:
        with open(argv[argv.index('-o') + 1], 'wb') as f:
            f.write(b'FAKEOBJ-%d' % STATE['build_calls'])
    return _Completed()


def _key(src_path):
    return cas.instantiation_key(
        'instance-module-object\x1f' + MODULE + '\x1f' + str(src_path),
        {}, None, GCC, FLAGS)


def _call(gen):
    return monomorphize._instance_module_object(gen, MODULE, GCC, FLAGS)


def _fresh_case(cas_dir):
    cas.CAS_DIR = cas_dir
    monomorphize._INSTANCE_MODULE_OBJECTS.clear()
    STATE['build_calls'] = 0
    STATE['fail_build'] = False
    STATE['deps'] = [os.path.join(cas_dir, 'inst', 'fake-dep-%d.o' % i)
                     for i in (1, 2)]


def _links_of(key):
    path = cas.lookup(key, '.links')
    assert path is not None, 'no .links sidecar published'
    with open(path, 'rb') as f:
        return json.loads(f.read().decode())


def case_miss(src_path):
    cas_dir = tempfile.mkdtemp(prefix='mojo_imobj_cas_')
    try:
        _fresh_case(cas_dir)
        key = _key(src_path)
        gen = FakeGen(src_path)
        path = _call(gen)
        assert path is not None, 'miss returned None'
        assert STATE['build_calls'] == 1, \
            'build called %d times, want 1' % STATE['build_calls']
        assert path == cas.path_for(key, '.o') and os.path.exists(path), \
            'returned path is not the published object: %r' % (path,)
        with open(path, 'rb') as f:
            assert f.read() == b'FAKEOBJ-1', 'object bytes not from the build'
        assert _links_of(key) == STATE['deps'], \
            'sidecar deps %r, want %r' % (_links_of(key), STATE['deps'])
        assert monomorphize._INSTANCE_MODULE_OBJECTS.get(key) == \
            (path, tuple(STATE['deps'])), 'memo does not carry (path, deps)'
        assert gen._link_objects == STATE['deps'], \
            'gen._link_objects %r, want the deps' % (gen._link_objects,)
    finally:
        shutil.rmtree(cas_dir, ignore_errors=True)


def case_memo_hit(src_path):
    cas_dir = tempfile.mkdtemp(prefix='mojo_imobj_cas_')
    try:
        _fresh_case(cas_dir)
        gen_a = FakeGen(src_path)
        path_a = _call(gen_a)
        assert path_a is not None and STATE['build_calls'] == 1
        # A different gen links the object next: the memoised deps must
        # ride along onto ITS link line, without a rebuild.
        gen_b = FakeGen(src_path)
        path_b = _call(gen_b)
        assert path_b == path_a, \
            'memo hit returned %r, want %r' % (path_b, path_a)
        assert STATE['build_calls'] == 1, \
            'memo hit rebuilt (build calls %d)' % STATE['build_calls']
        assert gen_b._link_objects == STATE['deps'], \
            'memo hit did not re-append deps to the new gen: %r' \
            % (gen_b._link_objects,)
        # No duplicates when the new gen already carries a dep.
        gen_c = FakeGen(src_path)
        gen_c._link_objects.append(STATE['deps'][0])
        assert _call(gen_c) == path_a
        assert gen_c._link_objects == STATE['deps'], \
            'memo hit duplicated a dep: %r' % (gen_c._link_objects,)
    finally:
        shutil.rmtree(cas_dir, ignore_errors=True)


def case_cas_hit_without_sidecar(src_path):
    cas_dir = tempfile.mkdtemp(prefix='mojo_imobj_cas_')
    try:
        _fresh_case(cas_dir)
        key = _key(src_path)
        cas.publish(key, '.o', b'PREEXISTING-OBJ')
        assert cas.lookup(key, '.links') is None
        gen = FakeGen(src_path)
        path = _call(gen)
        assert STATE['build_calls'] == 1, \
            'hit without sidecar did not rebuild once (%d builds)' \
            % STATE['build_calls']
        with open(path, 'rb') as f:
            assert f.read() == b'FAKEOBJ-1', \
                'returned object is not the rebuilt one'
        assert _links_of(key) == STATE['deps'], \
            'rebuild did not publish the .links sidecar'
        assert gen._link_objects == STATE['deps'], \
            'deps from the rebuilt sidecar not appended: %r' \
            % (gen._link_objects,)
        assert monomorphize._INSTANCE_MODULE_OBJECTS.get(key) == \
            (path, tuple(STATE['deps']))
        # The following call is a memo hit: no second rebuild.
        gen2 = FakeGen(src_path)
        assert _call(gen2) == path
        assert STATE['build_calls'] == 1, 'follow-up call rebuilt'
        assert gen2._link_objects == STATE['deps']
    finally:
        shutil.rmtree(cas_dir, ignore_errors=True)


def case_build_failure(src_path):
    cas_dir = tempfile.mkdtemp(prefix='mojo_imobj_cas_')
    try:
        _fresh_case(cas_dir)
        key = _key(src_path)
        STATE['fail_build'] = True
        gen = FakeGen(src_path)
        assert _call(gen) is None, 'failed build did not yield None'
        assert STATE['build_calls'] == 1
        assert not monomorphize._INSTANCE_MODULE_OBJECTS.get(key), \
            'failure did not memoise the falsy marker'
        assert gen._link_objects == []
        assert cas.lookup(key, '.o') is None, \
            'failed build published an object'
        # Even with the build healthy again, the memoised failure is
        # honoured without retrying.
        STATE['fail_build'] = False
        gen2 = FakeGen(src_path)
        assert _call(gen2) is None, 'memoised failure was retried'
        assert STATE['build_calls'] == 1, \
            'memoised failure rebuilt (%d builds)' % STATE['build_calls']
        assert gen2._link_objects == []
    finally:
        shutil.rmtree(cas_dir, ignore_errors=True)


def main():
    base = tempfile.mkdtemp(prefix='mojo_imobj_')
    src_path = os.path.join(base, 'fake_mod.mojo')
    with open(src_path, 'w') as f:
        f.write(SRC_TEXT)
    orig_cas_dir = cas.CAS_DIR
    orig_memo = dict(monomorphize._INSTANCE_MODULE_OBJECTS)
    orig_last = list(_bsd._LAST_INSTANCE_OBJECTS)
    orig_compile = _bsd.compile_module_to_c
    orig_run = monomorphize.subprocess.run  # the shared subprocess module
    orig_verify = monomorphize._verify_object_target
    _bsd.compile_module_to_c = _fake_compile_module_to_c
    monomorphize.subprocess.run = _fake_run
    monomorphize._verify_object_target = lambda *_a, **_k: None
    cases = [
        ('case1-miss', case_miss),
        ('case2-memo-hit', case_memo_hit),
        ('case3-cas-hit-without-sidecar', case_cas_hit_without_sidecar),
        ('case4-build-failure', case_build_failure),
    ]
    failed = []
    try:
        for name, fn in cases:
            try:
                fn(src_path)
            except Exception as e:
                failed.append(name)
                print('FAIL %s: %s' % (name, e))
            else:
                print('PASS %s' % name)
    finally:
        _bsd.compile_module_to_c = orig_compile
        monomorphize.subprocess.run = orig_run
        monomorphize._verify_object_target = orig_verify
        _bsd._LAST_INSTANCE_OBJECTS[:] = orig_last
        cas.CAS_DIR = orig_cas_dir
        monomorphize._INSTANCE_MODULE_OBJECTS.clear()
        monomorphize._INSTANCE_MODULE_OBJECTS.update(orig_memo)
        shutil.rmtree(base, ignore_errors=True)
    print('%d passed, %d failed' % (len(cases) - len(failed), len(failed)))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
