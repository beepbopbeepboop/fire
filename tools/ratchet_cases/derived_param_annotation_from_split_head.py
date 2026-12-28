# A generic struct head's derived parameter `mut: Bool`: `':' in p` on a str slot
# held as a box answered False, so the parameter lost its annotation.
import re

_ORIGINISH = re.compile(
    r'\b(origin_of\([^)]*\)|iterable_origin|iterable_mut|origin|'
    r'Self\.\w*origin\w*|Self\.iterable_\w+)\b')


def _matching_bracket(s: str, open_at: int):
    """Index of the `]` matching the `[` at `open_at`, or None (bracket depth
    only — no string skipping: iterator-type RHS text contains no brackets
    inside string literals in the measured stdlib, and a mismatch is a
    refusal, not a guess)."""
    depth = 0
    for i in range(open_at, len(s)):
        if s[i] == '[':
            depth += 1
        elif s[i] == ']':
            depth -= 1
            if depth == 0:
                return i
    return None


def _downcast_sub(text: str) -> str:
    """`downcast[A, B]` -> A, iterated (a downcast may nest another)."""
    # Search and splice, not `re.sub` with a callback: a compiled `re.sub` callback is
    # handed the matched TEXT, so `m.group(1)` in it raised AttributeError.
    pat = r'downcast\[\s*([^,\]]+)\s*,[^,\]]*\]'
    m = re.search(pat, text)
    while m:
        text = text[:m.start()] + m.group(1).strip() + text[m.end():]
        m = re.search(pat, text)
    return text


def expand_inner(container_src: str, inner_base: str, rhs: str,
                 elem: str, mut: bool) -> dict | None:
    """The FULL explicit type-argument list for the inner iterator struct.

    `rhs` is the container's iterator-type RHS (`_ListIter[downcast[Self.T,
    Copyable], iterable_origin, True]` for a borrowed List); the inner
    struct's own head may carry DERIVED parameters before a `//` marker that
    the RHS never spells (`_ListIter[mut: Bool, //, T, origin, forward]` —
    the stdlib calls it with the three explicit parameters and the compiler
    derives `mut` from the origin). Positionally bind the RHS arguments onto
    the explicit parameters, fill derived ones (`mut`-annotated -> the
    pass-mode Bool, everything else origin-ish -> the `ImmOrigin`
    placeholder), and substitute `Self.T`/`downcast` with the concrete
    element. Returns {'names': [...], 'args': [...]} (parallel lists, for
    the mangle's `{param: value}` dict) or None when anything the measured
    stdlib does not write survives — a parameter left unbound with no
    default, or a `Self.` member no rule covers — and the caller then
    refuses rather than guessing."""
    _m_end = container_src.index(inner_base + '[') + len(inner_base) + 1
    close = _matching_bracket(container_src, _m_end - 1)
    if close is None:
        return None
    head = container_src[_m_end:close]
    # Parameter NAMES in order. The `//` marker (a line of its own or inline)
    # separates the derived prefix from the explicit parameters —
    # `_ListIter[mut: Bool, //, T, origin, forward]` is called with the three
    # explicit parameters and the compiler derives `mut` from the origin.
    # With NO `//` at all (`_ListIterOwned[T: Movable & Deinitable]`) every
    # parameter is explicit: the marker, not position, is what makes a
    # parameter derived.
    parts = [p.strip() for p in _split_top_commas(head)]
    names, derived_n = [], []
    seen_sep = False
    for p in parts:
        if not p or p in ('//', '/', '*', '**'):
            if p == '//':
                seen_sep = True
            continue
        nm = p.split(':', 1)[0].strip()
        if seen_sep:
            names.append(nm)
        else:
            derived_n.append(nm)
    if not seen_sep:
        names, derived_n = derived_n + names, []
    bracket = rhs[rhs.index('[') + 1:rhs.rindex(']')]
    rhs_args = [a.strip() for a in _split_top_commas(bracket)] if bracket else []
    defaults = {}
    for p in parts:
        if p and '=' in p and p not in ('//', '/'):
            h, _, d = p.partition('=')
            nm = h.split(':', 1)[0].strip()
            if nm:
                defaults[nm] = d.strip()

    def sub(a: str) -> str:
        a = _downcast_sub(a)
        a = a.replace('Self.T', elem)
        a = _ORIGINISH.sub(lambda m: 'ImmOrigin'
                           if 'mut' not in m.group(1) else str(mut), a)
        return a

    out = []
    for nm in derived_n:
        ann = ''
        for p in parts:
            if p.split(':', 1)[0].strip() == nm:
                ann = p.split(':', 1)[1] if ':' in p else ''
                break
        out.append(str(mut) if 'Bool' in ann else 'ImmOrigin')
    for i, nm in enumerate(names):
        if i < len(rhs_args):
            out.append(sub(rhs_args[i]))
        elif nm in defaults:
            out.append(sub(defaults[nm]))
        else:
            return None
    # A `Self.` member no rule covered is an unmeasured shape, not an error
    # to paper over: refusing keeps the call site on its old (honest) path.
    if re.search(r'\bSelf\.\w+', ' '.join(out)):
        return None
    return {'names': derived_n + names, 'args': out}


def _split_top_commas(s: str) -> list[str]:
    """Top-level comma split (bracket-depth aware, string-skip — the same
    rule `mojo.middle.exprtypes._split_top_level_commas` applies; re-imposed
    here so this module stays free of a dependency on that module)."""
    out, buf, depth = [], [], 0
    i, n, q = 0, len(s), ''
    while i < n:
        c = s[i]
        if q:
            buf.append(c)
            if c == q and s[i - 1] != '\\':
                q = ''
            i += 1
            continue
        if c in ('"', "'"):
            q = c
            buf.append(c)
        elif c in '[(':
            depth += 1
            buf.append(c)
        elif c in '])':
            depth -= 1
            buf.append(c)
        elif c == ',' and depth == 0:
            out.append(''.join(buf))
            buf = []
        else:
            buf.append(c)
        i += 1
    out.append(''.join(buf))
    return out



def main():
    s = 'struct _ListIter[\n    mut: Bool,\n    //,\n    T: Copyable,\n    origin: Origin[mut=mut],\n    forward: Bool = True,\n](ImplicitlyCopyable):\n'
    r = expand_inner(s, '_ListIter', "_ListIter[downcast[Self.T, Copyable], iterable_origin, True]", "Int", False)
    print(r['names'])
    print(r['args'])


main()
