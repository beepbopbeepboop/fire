"""Which keys and elements are text, so that equal strings are equal keys.

A string is the address of its bytes, and only the literals of one image share
an address when they share a text. So `d[a + b]`, or a key another library
made, has to be compared by its bytes; and a number must not be, because its
word is no address. A word does not say which it is.

What the words are is asked of the inference in `formal/true_division.py`, over
the whole unit, and said on the nodes the emitters read: `M.note_text` on a key,
`M.note_keys` on a container. `M.key_comparison` decides from those two, for
both backends.

A container that holds strings and other things cannot be compared by text. In
it equal strings are made one word instead: a computed string goes through
`_fire_key_word`, which answers the literal of the same text, or the first
string of that text it was given.
"""

import fire_compiler as F

from formal import model as M
from formal import module_variables as MV

WORD = M.KEY_WORD
_SEEN = "_fire_key_seen"
_AS_TEXT, _AS_CELL = "_fire_key_text", "_fire_key_cell"

_SOURCE = f'''\
{_SEEN} = 0

def {_AS_TEXT}(w: String) -> String:
    return w

def {_AS_CELL}(w: Int) -> UnsafePointer[Int64]:
    return w

def _fire_key_new(s: String, following: Int) -> Int:
    var cell: UnsafePointer[Int64] = malloc(16)
    if cell == 0:
        external_call["abort", Int]()
    cell[0] = s
    cell[1] = following
    return cell

def {WORD}(s: String) -> String:
    global {_SEEN}
    var cell: UnsafePointer[Int64] = {_AS_CELL}({_SEEN})
    while cell != 0:
        if {_AS_TEXT}(cell[0]) == s:
            return {_AS_TEXT}(cell[0])
        cell = {_AS_CELL}(cell[1])
    {_SEEN} = _fire_key_new(s, {_SEEN})
    return s
'''

_ONCE_SOURCE = f'''\
def {M.PAIRS_ONCE_TEXT}(blob: UnsafePointer[Int64]) -> Int:
    n: Int = blob[0]
    kept: Int = 0
    i: Int = 0
    while i < n:
        k: Int = blob[1 + 2 * i]
        j: Int = 0
        while j < kept:
            other: Int = blob[1 + 2 * j]
            if other == k:
                break
            if other != 0 and k != 0:
                if {_AS_TEXT}(other) == {_AS_TEXT}(k):
                    break
            j = j + 1
        if j == kept:
            blob[1 + 2 * j] = k
            kept = kept + 1
        blob[2 + 2 * j] = blob[2 + 2 * i]
        i = i + 1
    blob[0] = kept
    return 0
'''
_ONCE_WORD_SOURCE = _ONCE_SOURCE.replace(
    M.PAIRS_ONCE_TEXT, M.PAIRS_ONCE_WORD).replace(_AS_TEXT, "")

_SETS = ("|", "&", "-", "^")


def _parsed(source) -> list:
    return F.Parser(F.py_tokenize(source)).parse_module()


def _operator(node) -> str:
    return node.op.rstrip("=") or node.op


def _call(name, key):
    from formal import true_division as TD                     # lazy — cycle
    return TD._at(key, F.CallExpr, func=TD._at(key, F.IdentExpr, name=name),
                  args=[key], kwargs=[])


class _Keys:
    """The sites of one unit that compare keys, and what is compared there."""

    def __init__(self, unit, nodes):
        from formal import true_division as TD                 # lazy — cycle
        self.unit, self.TD = unit, TD
        #: `(container node, key node, (holder, field) to replace the key in)`
        self.sites, self.displays, self.pairs = [], [], []
        self.calls = [n for n in nodes if isinstance(n, F.CallExpr)]
        for n in nodes:
            self._site(n)

    def _site(self, n):
        if isinstance(n, F.SubscriptExpr):
            self.sites.append((n.obj, n.index, (n, "index")))
        elif isinstance(n, F.BinaryOp) and n.op in ("in", "not in"):
            self.sites.append((n.right, n.left, (n, "left")))
        elif isinstance(n, F.CompareChain):
            for i, op in enumerate(n.ops):
                if op in ("in", "not in"):
                    self.sites.append((n.operands[i + 1], n.operands[i], None))
        elif isinstance(n, F.BinaryOp) and n.op in _SETS:
            self.pairs.append((n.left, n.right))
        elif isinstance(n, F.AugAssignStmt) and _operator(n) in _SETS:
            self.pairs.append((n.target, n.value))
        elif isinstance(n, F.CallExpr) and isinstance(n.func, F.MemberExpr) \
                and n.func.member in ("add", "append", "remove", "discard",
                                      "index", "count") and len(n.args) == 1:
            self.sites.append((n.func.obj, n.args[0], (n.args, 0)))
        elif isinstance(n, (F.DictExpr, F.SetExpr, F.ListExpr, F.TupleExpr)):
            self.displays.append(n)
            for i, key in enumerate(self._written(n)):
                if not isinstance(n, F.DictExpr):
                    self.sites.append((n, key, (n.elements, i)))
                elif key is not None:
                    self.sites.append((n, key, (n.pairs, i)))
        elif isinstance(n, F.Comprehension):
            self.displays.append(n)
            self.sites.append((n, n.element, (n, "element")))

    @staticmethod
    def _written(n):
        if isinstance(n, F.DictExpr):
            return [None if v is None or isinstance(k, F.UnaryOp)
                    and k.op in ("*", "**") else k for k, v in n.pairs]
        return n.elements

    # ── what is known of a node ──

    def of(self, node):
        """The types of a key; of a container display, the display itself."""
        return self.unit.types.get(id(node), self.TD._T)

    def boxes(self, node):
        """The containers `node` may be, or None if it may be anything else, or
        a dict and a sequence: those are walked differently."""
        held = self.of(node) - self.TD._N - self.TD._T
        if not held or not all(isinstance(a, tuple) and a[0] == "box"
                               for a in held):
            return None
        found = [a[1] for a in held]
        return found if len({self.is_pairs(b) for b in found}) == 1 else None

    def is_pairs(self, key) -> bool:
        """Whether this container is a dict."""
        return key[1] == "dict" or self.unit.shapes.get(key) == "dict" \
            or key[0] == "annotation" and key[1].lower().startswith("dict")

    def kinds(self, key):
        """What the keys of a dict are, or the elements of another container."""
        box = dict.__getitem__(self.unit.boxes, key)
        return box.key if self.is_pairs(key) else box.elem

    def is_text(self, node) -> bool:
        held = self.of(node)
        return (self.TD.STR in held
                and (held - self.TD._T) <= self.TD._S | self.TD._N)

    def holds_text(self, node) -> bool:
        boxes = self.boxes(node)
        return boxes is not None and all(
            self.kinds(b) <= self.TD._S | self.TD._N for b in boxes)

    def computed(self) -> set:
        """The containers whose strings are not all literals of this unit."""
        TD, out = self.TD, set()
        displays = {id(n) for n in self.displays
                    if not isinstance(n, F.Comprehension)}
        for key in dict.keys(self.unit.boxes):
            if key[0] not in displays or key[1] not in ("", "dict"):
                out.add(key)
        for group in self.unit.groups:
            out.update(a[1] for a in group if a[0] == "box")
        # What a setter is given was made in another unit, literals and all.
        for fn in self.unit.stmts:
            if isinstance(fn, F.FunctionDef) and fn.name.startswith(MV.SET):
                out.update(a[1] for a in self.unit.vars.get(
                    ("module", fn.name[len(MV.SET):]), ())
                    if isinstance(a, tuple) and a[0] == "box")
        for held, key, at in self.sites:
            if TD.STR in self.of(key) and not isinstance(key, F.StringLiteral):
                if at is not None and isinstance(at[0], F.BinaryOp):
                    continue                              # `in` writes nothing
                out.update(self.boxes(held) or ())
        return out

    def note_shape(self, node) -> None:
        """Say that `node` is a dict, unless a declaration does."""
        boxes = self.boxes(node)
        if boxes and all(self.is_pairs(b) and b[0] != "annotation"
                         for b in boxes):
            M.note_dict(node)

    def note_values(self, nodes) -> None:
        """What a subscript of a call's dict reads: the kind of the call is
        that of its keys."""
        TD = self.TD
        for n in nodes:
            if isinstance(n, F.SubscriptExpr) and isinstance(n.obj, F.CallExpr) \
                    and all(self.is_pairs(b) for b in self.boxes(n.obj)
                            or (("", ""),)):
                held = self.of(n)
                if held == TD._S or held and held <= TD._I | TD._B:
                    M.note_value(n, M.STR_KIND if held == TD._S
                                 else M.INT_KIND)

    # ── containers of strings and other things ──

    def _either(self) -> list:
        """The sites whose key is a string in one run and something else in
        another."""
        TD = self.TD
        return [s for s in self.sites if TD.STR in self.of(s[1])
                and not self.of(s[1]) <= TD._S | TD._N
                and not self.of(s[1]) & (TD._T | TD._FL)]

    def _handed_over(self) -> list:
        """The arguments that become the key of such a site, each as a site of
        its own: where it is written says that it is a string."""
        either = {id(key): held for held, key, _at in self._either()
                  if isinstance(key, F.IdentExpr)}
        if not either:
            return []
        params = {}                       # {(function, parameter): container}
        for fid, fn in self.unit.defs.items():
            names = {n for n, _ann in self.unit._params(fn)}
            for n in self.TD._everything(fn.body):
                if id(n) in either and n.name in names:
                    params.setdefault((fid, n.name), []).append(either[id(n)])
        out = []
        for call in self.calls:
            for fid, bound in self.unit.sites.get(id(call), {}).items():
                names = [n for n, _ann in self.unit._params(
                    self.unit.defs[fid])][bool(bound):]
                given = [*zip(names, call.args, [(call.args, i) for i in range(
                    len(call.args))]), *((k, v, (call.kwargs, i)) for i, (k, v)
                                         in enumerate(call.kwargs))]
                out += [(held, value, at) for name, value, at in given
                        for held in params.get((fid, name), ())]
        return out

    def for_other_units(self, imported) -> None:
        """Send each string through `M.MODULE_KEY` of the unit that will look
        it up there by its word, or whose dict it is looked up in here."""
        from formal import imports                         # lazy — cycle
        TD = self.TD
        here = {fn._home_path: name for name, fn in imported.items()
                if getattr(fn, "_home_name", None) == M.MODULE_KEY}
        for call in self.calls:
            fn = self.unit.reached.get(id(call))
            own = here.get(getattr(fn, "_home_path", None))
            if own is None:
                continue
            asked = MV.unstated_keys(imports.module_statements(
                fn._home_path), fn)
            names = [p[0] for p in fn.params][TD._abi_of(fn).is_method(fn):]
            for i, value in enumerate(call.args[:len(names)]):
                if names[i] in asked and self.of(value) == TD._S:
                    call.args[i] = _call(own, value)
            for i, (name, value) in enumerate(call.kwargs):
                if name in asked and self.of(value) == TD._S:
                    call.kwargs[i] = (name, _call(own, value))
        for held, key, at in self.sites:
            fn = imported.get(getattr(getattr(held, "func", None), "name", None))
            if not MV.is_accessor(getattr(fn, "_home_name", None)) \
                    or not self.of(key) & TD._S or self.holds_text(held):
                continue
            own = here.get(fn._home_path)
            if own is None or at is None or self.of(key) != TD._S:
                raise M.CodegenError(
                    f"`{M.spelled(key)}` is looked up in a dict of another "
                    f"library whose keys are strings and other things, and "
                    f"nothing here says which it is")
            setattr(*at, _call(own, key))

    def shared_words(self):
        """The keys to send through `WORD`, which are the strings that meet a
        container that also holds what is not a string, and those containers."""
        TD = self.TD
        sites = [(self.boxes(held), key, at) for held, key, at in
                 [*self.sites, *self._handed_over()]
                 if at is not None and self.of(key) == TD._S]
        sites = [s for s in sites if s[0] and not any(
            self.kinds(b) & (TD._T | TD._FL) for b in s[0])]
        mixed = {b for held, key, _at in self._either()
                 for b in self.boxes(held) or ()
                 if TD.STR in self.kinds(b)
                 and not self.kinds(b) & (TD._T | TD._FL)}
        mixed |= {b for boxes, _k, _at in sites for b in boxes
                  if TD.STR in self.kinds(b)
                  and not self.kinds(b) <= TD._S | TD._N}
        while True:
            more = {b for boxes, _k, _at in sites
                    if not mixed.isdisjoint(boxes)
                    and not all(self.kinds(x) <= TD._S | TD._N for x in boxes)
                    for b in boxes} - mixed
            if not more:
                break
            mixed |= more
        return [(key, at) for boxes, key, at in sites
                if not mixed.isdisjoint(boxes)], mixed


def _worth_asking(nodes, imported) -> bool:
    """Whether the unit has a string and somewhere to look one up, or uses a
    dict another unit answers or a function there that looks a string up."""
    if any(getattr(fn, "_home_name", None) == M.MODULE_KEY
           or str(fn.return_type).lower().startswith("dict[") for fn in imported):
        return True
    return any(isinstance(n, F.StringLiteral) for n in nodes) and any(
        isinstance(n, (F.DictExpr, F.SetExpr, F.Comprehension))
        or isinstance(n, F.BinaryOp) and n.op in ("in", "not in")
        or isinstance(n, F.CompareChain)
        or isinstance(n, F.SubscriptExpr)
        and not isinstance(n.index, F.IntLiteral) for n in nodes)


def _drop_repeats(n) -> None:
    """A dict display's literal keys written once, with the last value, where
    nothing is lost: a value that is not evaluated has to be a literal too."""
    first, kept = {}, []
    for k, v in n.pairs:
        word = None if v is None or getattr(k, "is_bytes", False) \
            else M.set_literal_word_key(k)
        if word is not None:
            at = first.get(word[1])
            if at is not None and isinstance(kept[at][1], (
                    F.IntLiteral, F.BoolLiteral, F.StringLiteral,
                    F.FloatLiteral)):
                kept[at] = (kept[at][0], v)
                continue
            first.setdefault(word[1], len(kept))
        kept.append((k, v))
    n.pairs[:] = kept


def note(stmts, whole) -> None:
    """Say on the nodes of `stmts` which keys are text, and add what the
    comparisons call."""
    from formal import true_division as TD                     # lazy — cycle
    if any(isinstance(s, F.FunctionDef) and s.name.startswith("_fire_key_")
           for s in stmts):
        return
    nodes = list(TD._everything(stmts))
    for n in nodes:
        if isinstance(n, F.DictExpr):
            _drop_repeats(n)
        elif isinstance(n, F.SetExpr):
            n.elements = M.set_literal_distinct_elements(
                n.elements)[0] or n.elements
    if not _worth_asking(nodes, whole.foreign()):
        return
    unit = whole.unit()
    keys = _Keys(unit, nodes)
    computed = keys.computed()
    for held, key, _at in keys.sites:
        if keys.is_text(key):
            M.note_text(key)
            continue
        if not keys.holds_text(held):
            continue
        # A dict's keys being text means this key is text. A SEQUENCE's
        # elements being text does not mean its index is text — `xs[0]` (or
        # `xs[i]`, `xs[-1]`) into a list/tuple of strings is a positional
        # index, and marking it `_is_text` makes the codegen refuse it as a
        # "string index on unstated-shape base" (gate-formal-os, 2026-12-31).
        # The d3ae3de369 shortcut (note a key as text when its container holds
        # only strings) is right for a string key in a string-keyed dict,
        # wrong for a positional index into a string-element sequence.
        boxes = keys.boxes(held)
        if (boxes is not None
                and not any(keys.is_pairs(b) for b in boxes)
                and _at is not None
                and isinstance(_at[0], F.SubscriptExpr)
                and _at[1] == "index"):
            continue
        # A definitely-numeric key is not a text key either, even where the
        # container context is ambiguous.
        key_t = keys.of(key)
        if ((not (key_t & TD.STR)) and key_t
                and key_t <= TD._I | TD._FL | TD._B | TD._N):
            continue
        if isinstance(key, (F.IntLiteral, F.FloatLiteral, F.BoolLiteral)):
            continue
        if (isinstance(key, F.UnaryOp) and key.op in ("-", "+", "~")
                and isinstance(key.operand, (F.IntLiteral, F.FloatLiteral))):
            continue
        M.note_text(key)
    for held in [s[0] for s in keys.sites] + [
            x for pair in keys.pairs for x in pair]:
        if keys.holds_text(held):
            M.note_keys(held, M.KEYS_LITERAL if computed.isdisjoint(
                keys.boxes(held)) else M.KEYS_TEXT)
            keys.note_shape(held)
    keys.note_values(nodes)
    keys.for_other_units(whole.imported)
    shared, words = keys.shared_words()
    if any(not isinstance(key, F.StringLiteral) for key, _at in shared):
        texts = {}
        for held, _key, _at in keys.sites:
            if not words.isdisjoint(keys.boxes(held) or ()):
                keys.note_shape(held)
        sent = set()
        for key, (holder, field) in shared:
            if isinstance(key, F.StringLiteral):
                texts.setdefault(F.decoded_literal(key), key)
                continue
            if id(key) in sent:
                continue
            sent.add(id(key))
            call = _call(WORD, key)
            if isinstance(field, str):
                setattr(holder, field, call)
            elif isinstance(holder[field], tuple) and holder[field][0] is key:
                holder[field] = (call, holder[field][1])
                M.note_keys(next(n for n in keys.displays if isinstance(
                    n, F.DictExpr) and n.pairs is holder), M.KEYS_WORDS)
            elif isinstance(holder[field], tuple):          # `name=key`
                holder[field] = (holder[field][0], call)
            else:
                holder[field] = call
        added = _parsed(_SOURCE)
        word = added[-1]
        word.body[1:1] = [TD._at(word, F.IfStmt, condition=TD._at(
            word, F.BinaryOp, op="==", left=TD._at(word, F.IdentExpr, name="s"),
            right=text), then_body=[TD._at(word, F.ReturnStmt, value=text)],
            elifs=[], else_body=[]) for text in texts.values()]
        stmts += added
    once = {M.pairs_once(n) for n in keys.displays} - {None}
    if once:
        have = {s.name for s in stmts if isinstance(s, F.FunctionDef)}
        if _AS_TEXT not in have:
            stmts += [s for s in _parsed(_SOURCE) if getattr(
                s, "name", None) == _AS_TEXT]
        for name, source in ((M.PAIRS_ONCE_TEXT, _ONCE_SOURCE),
                             (M.PAIRS_ONCE_WORD, _ONCE_WORD_SOURCE)):
            if name in once:
                stmts += _parsed(source)
