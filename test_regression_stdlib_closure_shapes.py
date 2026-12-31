"""Regression pins for shapes met while compiling the Python stdlib closure
(bugs/focus/CODEGEN_python_stdlib_closure_compilation.md).

Each program is built with `fire.py build`, run, and compared with CPython on
the same text.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

# A method whose result is another generator method's handle: the call was
# typed as the int64 word of the `mojo_gen_note_a3` ABI although the method's
# own definition returns `MojoGenerator *` (gcc -Wint-conversion).
RETURNED_GENERATOR = '''
class L:
    def __init__(self):
        self.v = [1, 2]
    def gen(self):
        for x in self.v:
            yield x
    def m(self):
        return self.gen()
    @property
    def items(self):
        return self.gen()

def main():
    x = L()
    for n in x.m():
        print(n)
    for n in x.items:
        print(n)

main()
'''

# A `@property` that is a generator (email._header_value_parser's
# `MimeParameters.params`): it is split into a generator method and a property
# returning its handle, so the body gets the ordinary lowering (dict of lists,
# `sorted(key=...)`).
PROPERTY_GENERATOR = '''
from operator import itemgetter

class L(list):
    @property
    def params(self):
        params = {}
        for token in self:
            name = token.strip()
            if name not in params:
                params[name] = []
            params[name].append((len(token), token))
        for name, parts in params.items():
            parts = sorted(parts, key=itemgetter(0))
            yield name, len(parts)

def main():
    x = L()
    x.append(' aa ')
    x.append('b')
    x.append('aa')
    for n, c in x.params:
        print(n, c)

main()
'''

# `operator.itemgetter` / `attrgetter` / `methodcaller` as a `key=` argument
# (`operator` is not compiled into a binary), and a negative tuple index in a
# key lambda, whose str keys were ordered by address.
OPERATOR_KEYS = '''
import operator
from operator import itemgetter, attrgetter as ag, methodcaller

class P:
    def __init__(self, n, s):
        self.n = n
        self.s = s
    def up(self):
        return self.s.upper()

def main():
    t = [(2, 'b'), (1, 'c'), (3, 'a'), (1, 'a')]
    print(sorted(t, key=itemgetter(0)))
    print(sorted(t, key=itemgetter(1, 0)))
    print(max(t, key=itemgetter(1)), min(t, key=operator.itemgetter(-1)))
    t.sort(key=itemgetter(1))
    print(t)
    ps = [P(2, 'x'), P(1, 'y'), P(1, 'a')]
    for p in sorted(ps, key=ag('n')):
        print(p.s)
    for p in sorted(ps, key=ag('n', 's')):
        print(p.s)
    for p in sorted(ps, key=methodcaller('up')):
        print(p.s)

main()
'''

# `self._add('alt', *args, **kw)` (email.message's `add_attachment` family):
# the never-taken arm of the spread binder stored a bare `0` into a `char *`
# temp, which gcc's GIMPLE front end refused.
SPREAD_MISSING_ARM = '''
class M:
    def _add(self, sub, *args, _disp=None, **kw):
        if _disp:
            print('disp', _disp)
        print(sub, len(args))
    def add_related(self, *args, **kw):
        self._add('related', *args, _disp='inline', **kw)
    def add_alt(self, *args, **kw):
        self._add('alt', *args, **kw)

def main():
    m = M()
    m.add_related(1)
    m.add_alt(2, 3)
main()
'''

SPREAD_INTO_VARARGS_METHOD = '''\
class M:
    def _add(self, sub, *args, _disp=None, **kw):
        print(sub, len(args), _disp, len(kw))
        for a in args:
            print(' ', a)
    def add_related(self, *args, **kw):
        self._add('related', *args, _disp='inline', **kw)
    def add_alt(self, *args, **kw):
        self._add('alt', *args, **kw)
    def two(self, xs, ys):
        self._add('two', *xs, 'mid', *ys)

def main():
    m = M()
    m.add_related(1)
    m.add_related(1, 2, 3, z=1)
    m.add_alt(2, 3)
    m.add_alt('p', q=4, _disp='forwarded')
    m.two([5], (6, 7))
main()
'''

SURPLUS_INTO_PACK_BEFORE_KWARGS = '''\
class M:
    def f(self, *args, **kw):
        print(len(args), args, len(kw))
    def g(self, *args):
        print(len(args), args)

def main():
    m = M()
    m.g(1)
    m.f(1)
    m.f(1, 2)
    m.f(z=1)
main()
'''

SUPER_PROPERTY_THROUGH_AN_INHERITING_BASE = '''\
class Base(list):
    @property
    def value(self):
        return 'base:' + str(len(self))

class Mid(Base):
    pass

class Leaf(Mid):
    @property
    def value(self):
        if len(self) > 1:
            return 'leaf'
        return super().value

def main():
    a = Leaf()
    a.append(1)
    print(a.value)
    a.append(2)
    print(a.value)
main()
'''

LIST_SUBCLASS_FROM_AN_INSTANCE = '''\
class TL(list):
    pass

class Owner(TL):
    def fix(self):
        res = TL(self)
        if res[0] == 1:
            res[0] = 10
        res[-1] = 20
        return res[0] + res[-1]

def main():
    o = Owner()
    o.append(1)
    o.append(2)
    print(o.fix())
    print(o[0], o[1], len(o))
    src = [3, 4]
    c = TL(src)
    c.append(5)
    print(len(src), len(c))
main()
'''

COROUTINE_KEYWORD_HOLE = '''\
import asyncio

async def fetch(a, *, tag=1):
    await asyncio.sleep(0)
    return tag + a

async def pos(a, b=0, tag=1):
    await asyncio.sleep(0)
    return tag + a + b

def gen(a, *, tag=1):
    yield tag + a

async def run():
    print(await fetch(2))
    print(await pos(2, b=5))
    print(await pos(2))

def main():
    print(list(gen(2)))
    asyncio.run(run())
main()

async def later(a, b=3, c=4):
    await asyncio.sleep(0)
    return a * 100 + b * 10 + c

async def run2():
    print(await later(1, c=9))
    print(await later(1, b=9))
    print(await later(c=2, a=7))

asyncio.run(run2())
'''

SUBCLASS_RETYPES_AN_INHERITED_WORD_FIELD = '''\
class M:
    def __init__(self):
        self._payload = None
    def set_payload(self, p):
        self._payload = p
    def get(self):
        return self._payload

class S(M):
    def clear(self):
        self._payload = []

def main():
    a = S()
    a.set_payload('x')
    print(a.get())
    a.set_payload(b'yz')
    print(a.get())
    a.clear()
    print(a.get())
    m = M()
    m.set_payload(3)
    print(m.get())
main()
'''

# A str default no call site overrides types the generator's parameter, so
# `list()` of a method or plain generator yielding it keeps a string (it
# printed the address).
OMITTED_DEFAULT_YIELD = '''
class C:
    def g(self, a, tag='m'):
        yield tag

def gi(a, tag='m', n=7, x=2.5):
    yield tag

def gn(a, n=7):
    yield n

def main():
    print(list(C().g(1)))
    print(list(C().g(1, 'zz')))
    print(list(gi(1)))
    print(list(gn(1)))
    for x in C().g(1):
        print(x, x + 'q')

main()
'''

# Objects made inside a dylib member print through their own `__repr__`
# (they printed their address), str values they hold are quoted, and a field
# name the member also uses (`items`) still reads the program's list.
ARGPARSE_OBJECTS = '''
import argparse

def main():
    p = argparse.ArgumentParser(prog='x')
    p.add_argument('--items', nargs='*')
    p.add_argument('pos', nargs='+')
    ns = p.parse_args(['u', 'v', '--items', 'a', 'b'])
    print(ns.items)
    print(ns)

main()
'''

# `obj.__dict__` lists `setattr` attributes as `vars(obj)` does, and a
# template with two conversions spreads a tuple held in a word of unknown kind.
DICT_VIEW_AND_PERCENT = '''
class O:
    pass

def pick(x):
    return x

def main():
    o = O()
    setattr(o, 'k', 1)
    o.z = 2
    print(sorted(o.__dict__))
    print(sorted(vars(o)))
    print('%d/%d' % pick((3, 4)))
    print('%s and %s' % pick(('a', 'b')))

main()
'''

# A function (or closure) returning a str from one arm and a container literal
# from another returns the tagged word, not `char *`.
STR_OR_CONTAINER_RETURN = '''
def k(n):
    def g():
        if n == 1:
            return 'one'
        if n == 2:
            return ['a']
        if n == 3:
            return ('a', 'b')
        return None
    return g()

def main():
    for i in range(5):
        r = k(i)
        print(r, isinstance(r, str), isinstance(r, list))
    a, b = k(3)
    print(a + b)

main()
'''

# `type(name, bases, {})` where the name and the bases tuple arrive as
# parameters (email.headerregistry's `_reconstruct_header`).
RUNTIME_CLASS_FROM_PARAMS = '''
class Base:
    def hi(self):
        return 'base'

class Mix:
    def yo(self):
        return 'mix'

def rec(name, bases):
    return type(name, bases, {})

def main():
    c = rec('_M', (Mix, Base))
    print(c.__name__)
    o = c()
    print(o.hi(), o.yo())
    try:
        rec('x', 5)
    except TypeError:
        print('TypeError')

main()
'''

# unittest.mock's `mock_open`: nested generators that read locals bound further
# down, take `*args` / `**kwargs`, delegate to a later-defined sibling, call a
# method with a spread on an object held in a list slot, and escape as values.
CLOSURE_GENERATORS_LATE_BOUND = '''
class Stream:
    def __init__(self, lines):
        self.lines = lines
    def readline(self):
        if self.lines:
            return self.lines.pop(0)
        return ""

class Handle:
    def __init__(self):
        self.rv = None

def mock_open(data):
    state = [Stream(data), None]

    def readline_side_effect(*args, **kwargs):
        yield from iter_side_effect()
        while True:
            yield state[0].readline(*args, **kwargs)

    def iter_side_effect():
        if handle.rv is not None:
            while True:
                yield handle.rv
        for line in state[0].lines:
            yield line

    handle = Handle()
    state[1] = readline_side_effect()
    g = state[1]
    print(next(g))
    print(next(g))
    return iter_side_effect

def main():
    f = mock_open(["a", "b", "c"])
    for v in f():
        print(v)

main()
'''

# The reduced pair: a capture bound after the `def`, and star parameters on an
# escaping generator.
CLOSURE_GENERATOR_STAR_PARAMS = '''
def make(n):
    def gen():
        for i in range(k):
            yield i + n
    k = 3
    return gen

def star(base):
    def gen(*args, **kwargs):
        for a in args:
            yield a + base
        for key in kwargs:
            yield kwargs[key] + base
    return gen

def main():
    for v in make(10)():
        print(v)
    for v in star(100)(1, 2, x=3):
        print(v)

main()
'''

PROGRAMS = [
    ('subclass-retypes-an-inherited-word-field', SUBCLASS_RETYPES_AN_INHERITED_WORD_FIELD),
    ('coroutine-keyword-hole-takes-its-default', COROUTINE_KEYWORD_HOLE),
    ('super-property-through-an-inheriting-base', SUPER_PROPERTY_THROUGH_AN_INHERITING_BASE),
    ('list-subclass-from-an-instance', LIST_SUBCLASS_FROM_AN_INSTANCE),
    ('spread-into-varargs-method', SPREAD_INTO_VARARGS_METHOD),
    ('surplus-into-pack-before-kwargs', SURPLUS_INTO_PACK_BEFORE_KWARGS),
    ('spread-missing-arm', SPREAD_MISSING_ARM),
    ('returned-generator', RETURNED_GENERATOR),
    ('property-generator', PROPERTY_GENERATOR),
    ('operator-keys', OPERATOR_KEYS),
    ('omitted-default-yield', OMITTED_DEFAULT_YIELD),
    ('runtime-class-from-params', RUNTIME_CLASS_FROM_PARAMS),
    ('str-or-container-return', STR_OR_CONTAINER_RETURN),
    ('argparse-objects', ARGPARSE_OBJECTS),
    ('dict-view-and-percent', DICT_VIEW_AND_PERCENT),
    ('closure-generators-late-bound', CLOSURE_GENERATORS_LATE_BOUND),
    ('closure-generator-star-params', CLOSURE_GENERATOR_STAR_PARAMS),
]


def run_one(name: str, source: str) -> bool:
    want = run_captured([sys.executable, '-c', source])
    td = tempfile.mkdtemp(prefix='closure_')
    src_path = os.path.join(td, 'prog.py')
    with open(src_path, 'w') as f:
        f.write(source)
    out = os.path.join(td, 'prog')
    built = subprocess.run(
        [sys.executable, os.path.join(HERE, 'fire.py'), 'build', src_path, '-o', out],
        capture_output=True, text=True, cwd=td)
    if built.returncode != 0 or not os.path.exists(out):
        print(f'FAIL  {name}: build rc={built.returncode}: {built.stderr[-1500:]}')
        return False
    got = run_captured([out])
    if got.returncode != 0 or got.stdout != want.stdout:
        print(f'FAIL  {name}: rc={got.returncode} stdout={got.stdout!r} '
              f'want={want.stdout!r} stderr={got.stderr[:500]!r}')
        return False
    print(f'PASS  {name}')
    return True


# Modules of the host CPython stdlib that are compiled alone through gcc.
# `email.message` needs a box-keeping local copied into a `MojoBytes *` name
# (`bpayload = payload`), a subclass field that stays the word its base holds
# (`MIMEPart._payload`), and the spread arm above.
HOST_MODULES = ['email.message', 'email._header_value_parser', 'email.headerregistry']

GIMPLE_COMPILE = r'''
import os, subprocess, sys, sysconfig, tempfile
sys.path.insert(0, sys.argv[1])
import gimple_codegen
path = os.path.join(sysconfig.get_paths()['stdlib'], *sys.argv[2].split('.')) + '.py'
c_code = gimple_codegen.compile_to_gimple_with_cpp(open(path).read(), do_imports=False, filename=path)[0]
unit = os.path.join(tempfile.mkdtemp(prefix='closure_mod_'), 'unit.c')
open(unit, 'w').write(c_code)
import build_config
r = subprocess.run([build_config.find_gcc(), '-fgimple', '-I', os.path.join(sys.argv[1], 'runtime'),
                    '-c', '-o', unit + '.o', unit], capture_output=True, text=True)
print('\\n'.join([l for l in r.stderr.splitlines() if 'error:' in l][:5]))
sys.exit(r.returncode)
'''


def compile_host_module(name: str) -> bool:
    built = subprocess.run([sys.executable, '-c', GIMPLE_COMPILE, HERE, name],
                           capture_output=True, text=True)
    if built.returncode != 0:
        print(f'FAIL  {name}: {(built.stdout + built.stderr)[-1500:]}')
        return False
    print(f'PASS  {name} compiles through gcc')
    return True


def main() -> int:
    ok = [run_one(name, src) for name, src in PROGRAMS]
    ok += [compile_host_module(name) for name in HOST_MODULES]
    print(f'{sum(ok)} passed, {len(ok) - sum(ok)} failed')
    return 0 if all(ok) else 1


if __name__ == '__main__':
    sys.exit(main())
