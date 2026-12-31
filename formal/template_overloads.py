"""Which of two templates of one name a bracketed call means.

`formal/monomorph.py` instantiates a template from the module's SOURCE, and a
value specialization binds by name in the image, so both need one answer from
the same declarations: `select`. Its readers are
`monomorph._fn_template_source` (which declaration an instantiation is made
from) and `formal/overloads.py` (which definition a call in the statements
reaches).

Only what is certain rules a declaration out: a bracket argument of another
kind, or a type that does not conform to the declared bound. Where nothing
says, the first declaration is taken, and where both certainly apply the call
is ambiguous and the caller refuses it.
"""

import textwrap

import fire_compiler as F

_VALUE_BOUNDS = {
    "Int": "int", "UInt": "int", "Bool": "bool", "String": "str",
    "StringLiteral": "str", "StaticString": "str", "DType": "dtype"}

#: Traits every type written in a bracket here has, or may have without
#: saying so.
_IMPLICIT_TRAITS = frozenset((
    "AnyType", "Copyable", "Movable", "ImplicitlyCopyable", "Deinitable",
    "ImplicitlyDeinitable", "Equatable", "RegisterPassable",
    "TrivialRegisterPassable"))

#: Traits a type has only by declaring them.
_DECLARED_TRAITS = frozenset((
    "Stringable", "Writable", "Intable", "Hashable", "Comparable", "Sized",
    "SizedRaising", "Iterable", "IterableOwned"))

_NUMERIC_TYPES = frozenset((
    "Int", "UInt", "Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16",
    "UInt32", "UInt64", "Float32", "Float64"))
_STRING_TYPES = frozenset(("String", "StaticString", "StringLiteral"))

#: `{builtin type: (traits it has, traits it certainly lacks)}`.
_CONTAINERS = ("Sized", "SizedRaising", "Iterable", "IterableOwned")
_BUILTIN_CONFORMANCE = {
    **{t: (frozenset(("Stringable", "Writable", "Intable", "Hashable",
                      "Comparable")), frozenset(_CONTAINERS))
       for t in _NUMERIC_TYPES},
    "Bool": (frozenset(("Stringable", "Writable", "Intable", "Hashable")),
             frozenset(_CONTAINERS)),
    **{t: (frozenset(("Stringable", "Writable", "Hashable", "Comparable")),
           frozenset(("Intable",)))
       for t in _STRING_TYPES},
}


class Decl:
    """One top-level `def name[…]`: its text, its node, and the bracket
    parameters a source bracket fills (those after `//`, when there is one)."""

    __slots__ = ("text", "fn", "params", "variadic", "deduced")

    def __init__(self, text, fn):
        import elaborate
        self.text, self.fn = text, fn
        names = elaborate.type_param_names(text)
        annotations = getattr(fn, "comptime_param_annotations", None) or {}
        self.deduced = 0
        head = elaborate.mm.head_match(textwrap.dedent(text))
        if head:
            before = 0
            for part in elaborate.split_top_level_commas(head.params):
                if part.strip() == "//":
                    self.deduced = before
                elif part.strip() and not elaborate._is_param_marker(part.strip()):
                    before += 1
        variadic = set(getattr(fn, "variadic_bracket_params", None) or ())
        self.variadic = bool(variadic)
        self.params = [
            (n, str(annotations.get(n.lstrip("*"), "")).strip(),
             n.startswith("*") or n in variadic)
            for n in names[self.deduced:]]

    def bounds(self) -> tuple:
        return tuple(bound for _n, bound, _v in self.params)

    def runtime(self) -> tuple:
        """The runtime parameter types, with bracket parameter names replaced
        by their positions: two declarations with equal tuples take the same
        arguments."""
        names = list(getattr(self.fn, "comptime_params", None) or ())
        out = []
        for _n, ann in self.fn.params or []:
            text = str(ann)
            out.append(f"#{names.index(text)}" if text in names else text)
        return tuple(out)

    def value_only(self) -> bool:
        """Every bracket parameter is a scalar value, so a call of it is not
        instantiated: it binds the definition by name."""
        return (bool(self.params) and not self.deduced
                and all(_VALUE_BOUNDS.get(b) in ("int", "bool", "str")
                        for _n, b, _v in self.params))


def key(fn) -> str:
    """What tells two definitions of one name apart."""
    return repr((fn.params, getattr(fn, "comptime_params", None),
                 sorted((getattr(fn, "comptime_param_annotations", None)
                         or {}).items())))


def declarations(src: str, name: str) -> list:
    """The templates called `name` at the top level of `src`, in source order.
    A definition written again replaces the earlier one."""
    import elaborate
    out: dict = {}
    for text in elaborate.extract_fn_sources(src, name):
        if text[:1].isspace():
            continue
        for s in F.Parser(F.py_tokenize(textwrap.dedent(text))).parse_module():
            if (isinstance(s, F.FunctionDef) and s.name == name
                    and getattr(s, "comptime_params", None)):
                out.pop(key(s), None)
                out[key(s)] = Decl(text, s)
    return list(out.values())


class Module:
    """The type names a module declares, and its literal comptime constants.

    `elsewhere(name)`, when given, is the kind of a name this module's own
    declarations do not decide (an import, a prelude name)."""

    elsewhere = None
    #: `declared_elsewhere(name)` -> `(module, name there)` of an imported
    #: struct, when given.
    declared_elsewhere = None

    def __init__(self, stmts):
        self.structs = {s.name: list(s.bases or []) for s in stmts
                        if isinstance(s, F.StructDef)}
        self.traits = {s.name: list(s.bases or []) for s in stmts
                       if isinstance(s, F.TraitDef)}
        self.constants = {
            s.target: _literal_kind(s.value) for s in stmts
            if isinstance(s, F.ComptimeVarStmt) and isinstance(s.target, str)}

    def bound_kind(self, bound: str) -> str:
        if bound in _VALUE_BOUNDS:
            return _VALUE_BOUNDS[bound]
        if bound.startswith("List["):
            return "list"
        parts = [p.strip() for p in bound.split("&")]
        return "type" if all(
            p in _IMPLICIT_TRAITS or p in _DECLARED_TRAITS or p in self.traits
            for p in parts) else ""

    def argument_kind(self, arg: str, names: dict) -> str:
        """'int', 'bool', 'str', 'dtype', 'list', 'type', or '' when the
        spelling and the declarations in scope do not say. `names` is the
        enclosing function's bracket parameters, `{name: kind}`."""
        if arg in ("True", "False"):
            return "bool"
        if arg[:1] in ("'", '"'):
            return "str"
        if arg.lstrip("-").isdigit():
            return "int"
        if arg.startswith("["):
            return "list"
        if arg.startswith("DType."):
            return "dtype"
        if arg in names:
            return names[arg]
        if arg in _NUMERIC_TYPES or arg in _STRING_TYPES or arg == "Bool" \
                or arg in self.structs or arg in self.traits:
            return "type"
        if arg in self.constants:
            return self.constants[arg]
        head = arg.split("[", 1)[0]
        if head != arg:
            return "type" if self.argument_kind(head, names) == "type" else ""
        if self.elsewhere is None or not arg.isidentifier():
            return ""
        return self.elsewhere(arg)

    def conforms(self, type_name: str, bound: str):
        """Whether `type_name` meets `bound`: True, False, or None."""
        verdicts = [self._conforms_one(type_name, p.strip())
                    for p in bound.split("&") if p.strip()]
        if any(v is False for v in verdicts):
            return False
        return True if all(v is True for v in verdicts) else None

    def _conforms_one(self, type_name, trait):
        if trait == "AnyType":
            return True
        if type_name in self.structs:
            have, todo = set(), list(self.structs[type_name])
            while todo:
                t = todo.pop()
                if t not in have:
                    have.add(t)
                    todo.extend(self.traits.get(t, ()))
            if trait in have:
                return True
            if trait not in _DECLARED_TRAITS and trait not in self.traits:
                return None
            # A base declared elsewhere may refine the trait asked about.
            known = _IMPLICIT_TRAITS | _DECLARED_TRAITS | set(self.traits)
            return False if have <= known else None
        found = self.declared_elsewhere \
            and self.declared_elsewhere(type_name)
        if found:
            module, there = found
            return module._conforms_one(there, trait)
        have, lacks = _BUILTIN_CONFORMANCE.get(type_name, ((), ()))
        return True if trait in have else False if trait in lacks else None


def _literal_kind(value) -> str:
    if isinstance(value, F.BoolLiteral):
        return "bool"
    if isinstance(value, F.IntLiteral):
        return "int"
    return "str" if isinstance(value, F.StringLiteral) else ""


def accepts(decl: Decl, args, module: Module, names: dict = None) -> bool:
    """Whether the bracket `args` can be `decl`'s, as far as anything says."""
    if len(args) > len(decl.params) and not decl.variadic:
        return False
    for (_n, bound, variadic), arg in zip(decl.params, args):
        if variadic:
            break
        want = module.bound_kind(bound)
        got = module.argument_kind(arg, names or {})
        if want and got and want != got:
            return False
        if want == "type" and got == "type" \
                and module.conforms(arg, bound) is False:
            return False
    return True


def _certain(decl, args, module, names) -> bool:
    return all(module.argument_kind(arg, names or {}) == "type"
               and module.conforms(arg, bound) is True
               for (_n, bound, _v), arg in zip(decl.params, args)
               if module.bound_kind(bound) == "type")


def undecided(decls, args, module: Module, names: dict = None) -> str:
    """The bracket argument that could be a type or a value as far as anything
    says, when `decls` differ in which they take there; else ""."""
    for i, arg in enumerate(args):
        wants = {module.bound_kind(d.params[i][1])
                 for d in decls if i < len(d.params)} - {""}
        if len(wants) > 1 and not module.argument_kind(arg, names or {}):
            return arg
    return ""


def select(decls: list, args, module: Module, names: dict = None,
           among=None) -> tuple:
    """`(chosen, rivals)`: the index in `decls` of the declaration the bracket
    `args` means, or None when none can take it, and the indexes of the others
    that certainly take it just as well.

    `among` restricts the choice to the declarations a call's runtime arguments
    fit."""
    fits = [i for i, d in enumerate(decls)
            if (among is None or i in among)
            and accepts(d, args, module, names)]
    if not fits:
        return None, []
    # A declared bound is more specific than `AnyType`.
    specific = [i for i in fits if any(
        b and b != "AnyType" and module.bound_kind(b) == "type"
        and module.conforms(a, b) is True
        for b, a in zip(decls[i].bounds(), args))]
    if specific:
        fits = [i for i in fits if i in specific or any(
            b != "AnyType" for b, _a in zip(decls[i].bounds(), args))]
    chosen = fits[0]
    first = decls[chosen]
    rivals = [i for i in fits[1:]
              if decls[i].bounds() != first.bounds()
              and decls[i].runtime() == first.runtime()
              and any(module.bound_kind(b) == "type"
                      for b in decls[i].bounds())
              and _certain(decls[i], args, module, names)
              and _certain(first, args, module, names)]
    return chosen, rivals
