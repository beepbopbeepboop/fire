# Regression: Python 3.15 frozendict builtin (compiled/GIMPLE path).
import sys
sys.path.insert(0, '.')
import test_gimple_runner as tgr

CASES = [
    ('gimple_frozendict_basic', '''\
def main():
    fd = frozendict({'a': 1, 'b': 2})
    print(fd['a'])
    print(len(fd))
    print('a' in fd)
    print('z' in fd)
    print(fd.get('a'))
    print(fd.get('z', 9))
    print(fd == {'a': 1, 'b': 2})
    print({'a': 1, 'b': 2} == fd)
    print(list(fd))
main()
'''),
    ('gimple_frozendict_constructors', '''\
def main():
    print(frozendict())
    print(frozendict({'a': 1}))
    print(frozendict(a=1, b=2))
    print(frozendict([('a', 1), ('b', 2)]))
    print(frozendict(frozendict({'a': 1})))
main()
'''),
    ('gimple_frozendict_isinstance', '''\
def main():
    fd = frozendict({'a': 1})
    d = {'a': 1}
    print(isinstance(fd, frozendict))
    print(isinstance(fd, dict))
    print(isinstance(d, frozendict))
    print(isinstance(d, dict))
    print(isinstance(fd, (dict, frozendict)))
    print(isinstance(d, (list, frozendict)))
main()
'''),
    ('gimple_frozendict_or_method', '''\
def main():
    fd = frozendict({'a': 1})
    print(fd.__or__({'b': 2}))
    print(fd | {'b': 2})
main()
'''),
    ('gimple_frozendict_fromkeys', '''\
def main():
    print(frozendict.fromkeys(['a', 'b'], 0))
    print(frozendict.fromkeys(['x']))
    print(frozendict.fromkeys([1, 2], 7))
    d = dict.fromkeys([1, 2], 'v')
    print(d[1], d[2])
    fd = frozendict.fromkeys([b'a', b'b'], 1)
    print(fd[b'a'], fd[b'b'])
    print(b'b' in fd)
    print(len(fd))
    db = dict.fromkeys([b'x'], 7)
    print(db[b'x'])
main()
'''),
    ('gimple_frozendict_fromkeys_iterables', '''\
def main():
    print(frozendict.fromkeys(range(3), 'x'))
    print(frozendict.fromkeys((1, 2), 0))
    print(dict.fromkeys(range(3), 7))
    fd = frozendict({}).fromkeys([1, 2], 0)
    print(fd)
    print(isinstance(fd, frozendict))
    d = {}.fromkeys(['a'], 1)
    print(d)
    print(isinstance(d, dict))
main()
'''),
    ('gimple_frozendict_fromkeys_callable_value', '''\
def main():
    fk = frozendict.fromkeys
    print(fk([1, 2], 0))
    print(fk([None, 'a'], 5)[None])
main()
'''),
    # Float keys in fromkeys (segfault fixed 2026-12-29): a NON-integral float
    # key used to fall through to the legacy string path, which read the
    # double's OWN BITS as a `char *` and hashed them (SIGSEGV in _str_hash).
    # The fix coerces the key to its decimal spelling in the str key domain,
    # exactly as the dict-literal store and the pair path
    # (`d.update([(k, v), ...])`) already do. These cases pin len/lookups/membership;
    # float-key repr is covered by gimple_dict_float_bool_key_repr below.
    ('gimple_dict_fromkeys_float_key', '''\
def main():
    d = dict.fromkeys([1.5], 0)
    print(len(d))
    print(d[1.5])
    print(1.5 in d)
    d[2.5] = 1
    print(len(d), d[2.5])
main()
'''),
    ('gimple_dict_fromkeys_mixed_int_float_keys', '''\
def main():
    d = dict.fromkeys([1, 2.5], 0)
    print(len(d))
    print(d[1], d[2.5])
main()
'''),
    ('gimple_dict_fromkeys_appended_float_keys', '''\
def main():
    ds = []
    ds.append(1.5)
    ds.append(2.5)
    d = dict.fromkeys(ds, 0)
    print(len(d))
    print(d[1.5], d[2.5])
main()
'''),
    ('gimple_frozendict_fromkeys_float_key', '''\
def main():
    fd = frozendict.fromkeys([1.5], 0)
    print(len(fd))
    print(fd[1.5])
    print(1.5 in fd)
main()
'''),
    # An integral float key narrows to the int key (1.0 == 1): the pre-existing
    # behaviour, pinned so the float-key fix cannot regress it.
    ('gimple_dict_fromkeys_integral_float_key', '''\
def main():
    d = dict.fromkeys([2.0], 0)
    print(len(d))
    print(d[2], d[2.0])
main()
'''),
    # The pair path's double arm (`dict([(k, v)])` / `.update([(k, v)])`) with
    # a non-integral float key: same coercion, and the pooled decimal block
    # goes back to the pool it came from (a free() of it left a dangling entry
    # in the _int_blocks registry, which could mark an unrelated later string
    # as int-key text).
    ('gimple_dict_pair_float_key', '''\
def main():
    d = {}
    d.update([(1.5, 'a')])
    print(len(d), d[1.5])
    d2 = dict([(2.5, 'b')])
    print(len(d2), d2[2.5])
main()
'''),
    # Dict float/bool key repr must match CPython (integral float keeps float
    # spelling, bool keeps True/False; non-integral float prints unquoted).
    # Lookups already worked; only repr diverged. Covers fromkeys, pair-update,
    # and literal stores.
    ('gimple_dict_float_bool_key_repr', '''\
def main():
    d = dict.fromkeys([2.0], 0)
    print(d)
    print(d[2], d[2.0])
    d2 = dict.fromkeys([True, 2], 7)
    print(d2)
    print(d2[True], d2[1], d2[2])
    d3 = {}
    d3.update([(True, 9)])
    print(d3)
    d4 = {1.5: "a"}
    print(d4)
    print(d4[1.5])
    d5 = dict.fromkeys([1.5], "x")
    print(d5)
    d6 = {2.0: "a"}
    d6[2] = "b"
    print(d6)
    d7 = {2: "a"}
    d7[2.0] = "b"
    print(d7)
    d8 = {True: "a"}
    d8[1] = "b"
    print(d8)
main()
'''),
]

ERROR_CASES = [
    ('gimple_frozendict_del', '''\
def main():
    fd = frozendict({'a': 1})
    del fd['a']
main()
''', 'does not support item deletion'),
    ('gimple_frozendict_ior', '''\
def main():
    fd = frozendict({'a': 1})
    fd |= {'b': 2}
main()
''', "__ior__"),
    ('gimple_frozendict_popitem', '''\
def main():
    fd = frozendict({'a': 1})
    fd.popitem()
main()
''', "popitem"),
    ('gimple_frozendict_delitem_method', '''\
def main():
    fd = frozendict({'a': 1})
    fd.__delitem__('a')
main()
''', 'does not support item deletion'),
    # The same call in a `__GIMPLE`-tagged struct method: the guard used to be
    # emitted as `if (ov && ...->frozen) mojo_raise_type_error (...);`, and raw
    # GIMPLE rejects both the `&&` and a non-`goto` `if` body, so the method
    # failed to compile at all.
    ('gimple_frozendict_delitem_method_in_a_gimple_body', '''\
struct S:
    def go(self):
        var fd = frozendict({'a': 1})
        fd.__delitem__('a')

def main():
    var s = S()
    s.go()
main()
''', 'does not support item deletion'),
]

if __name__ == '__main__':
    for name, src in CASES:
        tgr.test_gimple_matches_cpython(name, src)
    for name, src, sub in ERROR_CASES:
        tgr.test_gimple_runtime_error(name, src, sub)
    if tgr._FAIL or tgr._TIMEOUT:
        sys.exit(1)

