"""What a Python program that ends with an error writes last on stderr.

CPython ends an uncaught exception with `ValueError: boom` and status 1. The
images of both backends leave with that status where they stop, and this is the
line, for a `.py` file only: a `raise` and an `assert`, and the checks that stop
in the place of an operation that raises.

`LastWords` is what the two code generators share of it. A text that the source
says is written by `_emit_stop_diagnostic`. One that has a value in it is made
by `dprintf`, after what the program printed has been flushed; the words it
needs are pushed where the exception is made, so that a `finally` cannot change
them."""

import builtins
import copy

import fire_compiler as F
from formal import arm64 as A
from formal import model as M
from formal import x86_64 as X

DIVISION = "ZeroDivisionError: division by zero"
NEGATIVE_SHIFT = "ValueError: negative shift count"
NO_STEP = "ValueError: slice step cannot be zero"
NO_RANGE_STEP = "ValueError: range() arg 3 must not be zero"

#: The checks of the functions that this path adds to a program: each reads a
#: list that is named for it, past its end.
_STOPS = {
    "characters_of_the_string": "IndexError: string index out of range",
    "characters_of_one_byte": "ValueError: chr() arg not in range(0x110000)",
    "pop_from_empty_list": "IndexError: pop from empty list",
    "pop_index": "IndexError: pop index out of range",
    "nothing_to_choose_the_largest_from":
        "ValueError: max() iterable argument is empty",
    "nothing_to_choose_the_smallest_from":
        "ValueError: min() iterable argument is empty",
}
#: The most values of one line, which is what fits the registers of a call.
_MOST = 4


def out_of_range(obj, container, stored=False) -> str:
    """The line for `obj[i]` past the end of a `container`; None where the list
    is this path's own and stands for no operation of Python's."""
    name = getattr(obj, "name", None)
    if name in _STOPS:
        return _STOPS[name]
    if name == "this_list_has_no_more_room":
        return None
    if container == "tuple":
        return "IndexError: tuple index out of range"
    if container != "list":
        return None
    return "IndexError: list assignment index out of range" if stored \
        else "IndexError: list index out of range"


def _constant(e):
    """`(value,)` of a literal, None for anything else."""
    if isinstance(e, F.StringLiteral):
        if hasattr(e, "_fields_said") or e.is_bytes or M.is_interpolated_literal(e):
            return None
        return (F.decoded_literal(e),)
    if isinstance(e, (F.IntLiteral, F.FloatLiteral, F.BoolLiteral)):
        try:
            return (type(e.value)(e.value) if not isinstance(e.value, str)
                    else float(e.value) if isinstance(e, F.FloatLiteral)
                    else int(e.value, 0),)
        except ValueError:
            return None
    if isinstance(e, F.NoneLiteral) or getattr(e, "name", None) == "None":
        return (None,)
    if isinstance(e, F.UnaryOp) and e.op == "-":
        inner = _constant(e.operand)
        if inner and type(inner[0]) in (int, float):
            return (-inner[0],)
    return None


def _base_of(name, structs):
    """The builtin exception that the class `name` is one of, if what Python
    writes for it is the builtin's text of the arguments; None otherwise."""
    seen = set()
    while name in structs:
        s = structs[name]
        if name in seen or len(getattr(s, "bases", ())) != 1:
            return None
        seen.add(name)
        for m in s.methods:
            if m.name in ("__str__", "__repr__", "__new__"):
                return None
            if m.name == "__init__" and any(
                    isinstance(n, F.MemberExpr) and n.member in (
                        "args", "__init__") for n in M.iter_nodes(m.body)):
                return None
        name = str(s.bases[0])
    return getattr(builtins, name) if _is_exception_class(name) else None


def _is_exception_class(name) -> bool:
    """Whether `name` is a builtin exception class."""
    cls = getattr(builtins, name, None)
    return isinstance(cls, type) and issubclass(cls, BaseException)


def _own_init(name, structs) -> bool:
    """Whether the class `name`, or one it is made from, has an `__init__`."""
    seen, todo = set(), [name]
    while todo:
        name = todo.pop()
        if name in seen or name not in structs:
            continue
        seen.add(name)
        if any(m.name == "__init__" for m in structs[name].methods):
            return True
        todo += map(str, getattr(structs[name], "bases", ()))
    return False


def _plain(name, structs) -> bool:
    """Whether `name` is a class of the program that is made from nothing and
    has nothing to run or to refuse when it is called."""
    return name in structs and not getattr(structs[name], "bases", ()) \
        and not structs[name].methods \
        and not getattr(structs[name], "decorators", ())


class Words:
    """A line with values in it: the format and what goes into it."""

    def __init__(self, fmt, operands):
        self.fmt, self.operands = fmt, operands


class LastWords:
    """Of a code generator: `python_source`, and where the program leaves."""

    #: The line of the exception that is on its way out, while the code that
    #: leaves is emitted.
    _leaving = None

    def _say(self, line):
        """`line` on stderr, in a Python program."""
        if self.python_source and line:
            self._emit_stop_diagnostic(line + "\n")

    def _say_leaving(self):
        said = self._leaving
        if isinstance(said, Words):
            self._emit_words(said)
        elif said:
            self._say(said)

    def _emit_raise(self, stmt):
        value = getattr(stmt, "value", None)
        said = self._line_of(value) if self.python_source else None
        self._emit_leaving(said, lambda: self._emit_raise_as_it_is(stmt),
                           self._constructs(value))

    def _emit_leaving(self, said, leave, also=None):
        """`leave()`, which stops the program where `_say_leaving` is called."""
        outer, self._leaving = self._leaving, said
        try:
            if not isinstance(said, Words):
                leave()
                return
            if not self._pushes(said.operands):
                self._leaving = None
                leave()
                return
            if also is not None:
                self._emit_expr(also)
            self._emit_diverge(1)
            if said.operands:           # where the exception was suppressed
                self._drop_words(len(said.operands))
        finally:
            self._leaving = outer

    def _pushes(self, operands) -> bool:
        """Whether the words of a line are pushed. A value that this path does
        not make is no reason to refuse the program: nothing is emitted then."""
        words = [e.expr if isinstance(e, M.FloatPrintOperand) else e
                 for e in operands]
        kept = [(held, k, v, copy.copy(v)) for held in (
            vars(self), vars(self.asm), self.asm.sections)
            for k, v in held.items()]
        try:
            for e in words:
                # A field read of a one-word struct is the struct's own word
                # (`_rewrite_self_fields` collapses it in the main tree); the
                # f-string's pieces were captured before that rewrite, so the
                # MemberExpr has to be collapsed here too, or `_emit_expr`
                # refuses it as a field access through a base it cannot
                # classify. Both backends share this loop.
                if isinstance(e, F.MemberExpr) and isinstance(e.obj, F.IdentExpr):
                    cands = self._one_word_candidates.get(e.obj.name) or []
                    for st in cands:
                        if (M.struct_is_one_field(st)
                                and M.struct_sole_field_name(st) == e.member):
                            e = e.obj
                            break
                    else:
                        # A local bound to a one-word struct's constructor
                        # (`r = B()`): `_one_word_candidates` is seeded from the
                        # frame analysis and may not name a bare constructor
                        # binding, so fall back to the value-kinds table.
                        cc = getattr(self._vkinds, "_ctor_calls", {}).get(
                            e.obj.name if isinstance(e, F.MemberExpr) else "")
                        if isinstance(cc, dict):
                            for _site, val in cc.items():
                                if not isinstance(val, tuple) or not val:
                                    continue
                                st = self._structs.get(val[0])
                                if (st is not None
                                        and M.struct_is_one_field(st)
                                        and M.struct_sole_field_name(st)
                                        == (e.member if isinstance(
                                            e, F.MemberExpr) else None)):
                                    if isinstance(e, F.MemberExpr):
                                        e = e.obj
                                    break
                self._emit_expr(e)
                self._push_word()
            return True
        except M.CodegenError:
            for held, k, v, was in kept:
                if isinstance(v, (list, bytearray)):
                    v[:] = was
                elif isinstance(v, (dict, set)):
                    v.clear()
                    v.update(was)
                held[k] = v
            return False

    def _constructs(self, value):
        """`value` if its class has an `__init__` that has to run."""
        name = getattr(getattr(value, "func", None), "name", None)
        return value if name in (self._structs or {}) \
            and _own_init(name, self._structs) else None

    def _held_construction(self, name):
        """The call that made the instance `name` holds, or None.

        The value-kinds scan keeps every binding of a local: one construction
        site is recorded as `{site: (callee, call)}`, and anything else that
        binds the name leaves a `None` tombstone. Only a single construction
        with literal arguments is answered: its arguments are evaluated where
        the construction is, and writing the line at the `raise` would read
        them again, after the program may have changed them."""
        sites = (getattr(getattr(self, "_vkinds", None), "_ctor_calls", None)
                 or {}).get(name)
        if not isinstance(sites, dict) or len(sites) != 1:
            return None
        _callee, call = next(iter(sites.values()))
        if call.kwargs or any(_constant(a) is None for a in call.args):
            return None
        return call

    def _sole_return(self, name):
        """The call of a class that the function `name` returns, when the
        function takes nothing and does nothing but return that one call; None
        otherwise. The class must be one the program or the builtins name, so
        a function that returns a call of another function is not followed."""
        fn = (getattr(self, "_functions", None) or {}).get(name)
        if not isinstance(fn, F.FunctionDef) or fn.params or fn.decorators \
                or getattr(fn, "is_generator", False) \
                or getattr(fn, "is_async", False) or len(fn.body) != 1:
            return None
        stmt = fn.body[0]
        if not isinstance(stmt, F.ReturnStmt) or not isinstance(
                stmt.value, F.CallExpr) or not isinstance(
                stmt.value.func, F.IdentExpr):
            return None
        cls = stmt.value.func.name
        if cls not in (self._structs or {}) and not _is_exception_class(cls):
            return None
        return stmt.value

    def _line_of(self, value):
        """The last line for `raise value`: a text, `Words`, or None if it is
        not known here."""
        structs = self._structs or {}
        if isinstance(value, F.CallExpr) and isinstance(value.func, F.IdentExpr) \
                and not value.args and not value.kwargs \
                and value.func.name not in structs \
                and not _is_exception_class(value.func.name):
            # `raise make()` with `make` a function: the line is the line of
            # the instance it returns, when that is all the function does.
            returned = self._sole_return(value.func.name)
            return None if returned is None else self._line_of(returned)
        if isinstance(value, F.IdentExpr):
            name, args = value.name, []
            if name in structs and _own_init(name, structs):
                return None
            if name not in structs and not _is_exception_class(name):
                # `e = E("boom")` and then `raise e`: the name holds the
                # instance its one construction made, and CPython's line is
                # the line of that construction.
                held = self._held_construction(name)
                return None if held is None else self._line_of(held)
        elif isinstance(value, F.CallExpr) \
                and isinstance(value.func, F.IdentExpr) \
                and not value.kwargs and not any(
                    isinstance(a, F.UnaryOp) and a.op in ("*", "**")
                    for a in value.args):
            name, args = value.func.name, list(value.args)
        else:
            return None
        base = _base_of(name, structs)
        if base is None:
            return "TypeError: exceptions must derive from BaseException" \
                if not args and _plain(name, structs) else None
        known = [_constant(a) for a in args]
        if None not in known:
            args = [v[0] for v in known]
            if base is SystemExit:
                return str(args[0]) if len(args) == 1 and not isinstance(
                    args[0], (int, type(None))) else None
            try:
                text = str(base(*args))
            except TypeError:
                return None
            if "\0" in text:
                return None
            return f"{name}: {text}" if text else name
        if len(args) != 1 or getattr(self, "_pending_try_handlers", None):
            return None
        if self._constructs(value) is not None and not isinstance(
                args[0], F.IdentExpr):
            return None                 # it would be evaluated twice
        if base is SystemExit:
            return self._words("", args[0], never=("%lld", "%llu"))
        return self._words(name + ": ", args[0],
                           never=("%s",) if base is KeyError else ())

    def _words(self, head, value, never=()):
        """`head` and what `print(value)` writes, as `Words`; None where that
        is more than one call writes, or not known."""
        try:
            frags, operands = self._print_fragments(
                getattr(value, "_fields_said", None) or [value])
        except M.CodegenError:
            return None
        if not 1 <= len(operands) <= _MOST or any(f in never for f in frags):
            return None
        return Words(M.print_format([M.print_literal_text(head), *frags],
                                     ""), operands)

    def _assert_line(self, msg):
        """The line of an `assert` that failed, for `_emit_leaving`."""
        if not self.python_source:
            return None
        if msg is None:
            return "AssertionError"
        known = _constant(msg)
        if known is None:
            return None if getattr(self, "_pending_try_handlers", None) \
                else self._words("AssertionError: ", msg)
        text = str(known[0])
        return f"AssertionError: {text}" if text else "AssertionError"

    # The two that have the value in a register, at a check that stops.
    def _say_text(self, head, reg):
        """`head` and the `repr` of the text in `reg`."""
        if not self.python_source:
            return
        end = self._word_label("end")
        double = self._word_label("double")
        escaped = self._word_label("escaped")
        self._keep_word(reg)
        self._ask_kept("strpbrk", "\\\x7f" + "".join(map(chr, range(1, 32))))
        self._jump_if_word(escaped)
        self._ask_kept("strpbrk", "'")
        self._jump_if_word(double)
        self._write_kept(head + "'%s'\n")
        self._jump(end)
        self.asm.label(double)
        self._ask_kept("strpbrk", '"')
        self._jump_if_word(escaped)
        self._write_kept(head + '"%s"\n')
        self._jump(end)
        self.asm.label(escaped)
        self._emit_say_text_escaped(head)
        self.asm.label(end)

    def _say_number(self, head, reg, tail=""):
        if self.python_source:
            self._keep_word(reg)
            self._write_kept(head + "%lld" + tail + "\n")

    def _say_key(self, key, reg):
        """The line of a dict without the key in `reg`, written as `key`."""
        if not self.python_source:
            return
        kind = self._expr_str_kind(key)
        if kind == M.STR_KIND:
            self._say_text("KeyError: ", reg)
        elif kind == M.INT_KIND and not self._print_operand_is_bool(key):
            self._say_number("KeyError: ", reg)

    def _word_label(self, name):
        self._words_said = getattr(self, "_words_said", 0) + 1
        return f"{self.func_name}_said{self._words_said}_{name}"

    def _say_out_of_range(self, sub):
        """The line for the subscript `sub` past the end of what it reads."""
        if self.python_source:
            self._say(out_of_range(sub.obj, self._sequence(sub.obj),
                                   self._storing_at))

    #: Whether the subscript at hand is assigned to or deleted.
    _storing_at = False

    def _sequence(self, obj):
        """"list" or "tuple", None where the image does not tell them apart."""
        if M.subscript_container_name(obj, self._expr_str_kind(obj)) \
                == "bytearray":
            return None
        if M.is_template_list_kind(self._expr_str_kind(obj)):
            # A Template field tuple: CPython's own emulated line for an
            # out-of-range read of one is `IndexError: tuple index out of
            # range` (measured), and `subscript_container_name` already says
            # "tuple" for the formal diagnostic — the same word here, so the
            # two lines cannot name different containers.
            return "tuple"
        if isinstance(obj, F.TupleExpr) or getattr(obj, "name", None) \
                in getattr(self, "_tuple_vars", ()):
            return "tuple"
        if isinstance(obj, (F.ListExpr, F.Comprehension)):
            return "list"
        if self._no_tuples is None:
            self._no_tuples = not any(
                isinstance(n, F.TupleExpr)
                or isinstance(n, F.IdentExpr) and n.name == "tuple"
                for f in self._functions.values() for n in M.iter_nodes(f.body))
        return "list" if self._no_tuples else None

    _no_tuples = None

    def _say_unpacked(self, reg, targets, starred=False):
        """The line for a list or tuple of `reg` items and `targets` names."""
        if not self.python_source:
            return
        end, few = self._word_label("end"), self._word_label("few")
        self._keep_word(reg)
        head = "ValueError: not enough values to unpack (expected "
        if not starred:
            self._jump_if_kept_less(targets, few)
            self._write_kept("ValueError: too many values to unpack "
                             f"(expected {targets}, got %lld)\n")
            self._jump(end)
        self.asm.label(few)
        self._write_kept(f"{head}{'at least ' * starred}{targets}, "
                         "got %lld)\n")
        self.asm.label(end)

    def _say_unbound(self, names):
        """The line for a read of a variable that has no value, if it can only
        be this one."""
        if len(names) == 1 and not self._cur_fn.name.startswith("__module"):
            name, = names
            self._say("UnboundLocalError: cannot access local variable "
                      f"'{name}' where it is not associated with a value")

    def _trap_calls(self, emit):
        """`emit()`, whose calls are no calls of the program."""
        before = len(self.asm.extern_refs)
        emit()
        for ref in self.asm.extern_refs[before:]:
            (self._compiler_trap_addrs.add if isinstance(
                self._compiler_trap_addrs, set)
             else self._compiler_trap_addrs.append)(ref[1])


class Arm64LastWords(LastWords):
    """The machine half for arm64. X19 holds the word that a line is about: the
    program does not come back, so nobody misses what was in it."""

    def _print_fragments(self, args):
        return self._print_call(args)

    def _push_word(self):
        self.asm.emit(A.encode_stp_sp_pre(0, 31))

    def _drop_words(self, n):
        self.asm.emit(A.encode_add_xd_xn_imm(31, 31, 16 * n))

    def _emit_words(self, said):
        n = len(said.operands)
        room = 64 * sum(isinstance(o, M.FloatPrintOperand)
                        for o in said.operands)
        if room:
            self.asm.emit(A.encode_sub_xd_xn_imm(31, 31, room))
        at = 0
        for i, o in enumerate(said.operands):
            if isinstance(o, M.FloatPrintOperand):
                slot = room + 16 * (n - 1 - i)
                self.asm.emit(A.encode_ldr_xt_xn_imm(0, 31, slot))
                self.asm.emit(A.encode_add_xd_xn_imm(1, 31, at))
                at += 64
                self._float_repr_used = True
                self.asm.emit(A.encode_bl(0))
                self.asm.emit_label_rel(M.FLOAT_REPR_SYMBOL, here_offset=-4)
                self.asm.emit(A.encode_str_xt_xn_imm(0, 31, slot))
        for i in range(n):
            self.asm.emit(A.encode_ldr_xt_xn_imm(
                2 + i, 31, room + 16 * (n - 1 - i)))
        self.asm.emit(A.encode_movz_xd_imm(0, 2))
        self.asm.emit_adrp_add(1, self._intern_string(
            F.StringLiteral(said.fmt)))
        self._emit_extern_call("dprintf", 2 + n)
        if room:
            self.asm.emit(A.encode_add_xd_xn_imm(31, 31, room))

    def _keep_word(self, reg):
        self.asm.emit(A.encode_mov_zr_xn(19, reg))

    def _ask_kept(self, symbol, text):
        def emit():
            self.asm.emit(A.encode_mov_zr_xn(0, 19))
            self.asm.emit_adrp_add(1, self._intern_string(text))
            self._emit_extern_call(symbol, 2)
        self._trap_calls(emit)

    def _write_kept(self, fmt):
        def emit():
            self.asm.emit(A.encode_movz_xd_imm(0, 2))
            self.asm.emit_adrp_add(1, self._intern_string(fmt))
            self.asm.emit(A.encode_mov_zr_xn(2, 19))
            self._emit_extern_call("dprintf", 3)
        self._trap_calls(emit)

    def _jump_if_word(self, label):
        self.asm.emit(A.encode_cbnz_xn(0, 0))
        self.asm.emit_label_rel(label, here_offset=-4)

    def _jump_if_kept_less(self, n, label):
        self.asm.emit(A.encode_cmp_xn_imm(19, n))
        self._emit_b_cond_to("lt", label)

    def _jump(self, label):
        self._emit_b_to(label)

    def _emit_say_text_escaped(self, head):
        """Write `head` and the repr of the kept string, escaping as needed."""
        a = self.asm
        keep_single = self._word_label("esc_sq")
        loop = self._word_label("esc_loop")
        done = self._word_label("esc_done")
        next_ch = self._word_label("esc_next")
        is_backslash = self._word_label("esc_bs")
        is_quote = self._word_label("esc_q")
        is_nl = self._word_label("esc_nl")
        is_tab = self._word_label("esc_tab")
        is_cr = self._word_label("esc_cr")
        is_ctrl = self._word_label("esc_ctrl")
        emit_char = self._word_label("esc_ch")

        # Quote choice: use " only when the string has ' and no ".
        a.emit(A.encode_movz_xd_imm(21, ord("'")))
        self._ask_kept("strpbrk", "'")
        a.emit(A.encode_cbz_xn(0, 0))
        a.emit_label_rel(keep_single, here_offset=-4)
        self._ask_kept("strpbrk", '"')
        a.emit(A.encode_cbnz_xn(0, 0))
        a.emit_label_rel(keep_single, here_offset=-4)
        a.emit(A.encode_movz_xd_imm(21, ord('"')))
        a.label(keep_single)

        def emit_lit(s):
            def emit():
                a.emit(A.encode_movz_xd_imm(0, 2))
                self.asm.emit_adrp_add(1, self._intern_string(s))
                self._emit_extern_call("dprintf", 2)
            self._trap_calls(emit)

        def emit_fmt(fmt, reg, is_char=False):
            def emit():
                a.emit(A.encode_movz_xd_imm(0, 2))
                self.asm.emit_adrp_add(1, self._intern_string(fmt))
                a.emit(A.encode_mov_zr_xn(2, reg))
                self._emit_extern_call("dprintf", 3)
            self._trap_calls(emit)

        # Print head.
        emit_lit(head)
        # Print opening quote.
        emit_fmt("%c", 21)

        # Loop over bytes.
        a.emit(A.encode_mov_zr_xn(20, 19))
        a.label(loop)
        a.emit(A.encode_ldrb_wd_wn(22, 20, 0))
        a.emit(A.encode_cbz_xn(0, 22))
        a.emit_label_rel(done, here_offset=-4)

        # backslash
        a.emit(A.encode_cmp_xn_imm(22, 92))
        a.emit(A.encode_b_cond("eq", 0))
        a.emit_label_rel(is_backslash, here_offset=-4)
        # quote char
        a.emit(A.encode_cmp_xn_xm(22, 21))
        a.emit(A.encode_b_cond("eq", 0))
        a.emit_label_rel(is_quote, here_offset=-4)
        # newline
        a.emit(A.encode_cmp_xn_imm(22, 10))
        a.emit(A.encode_b_cond("eq", 0))
        a.emit_label_rel(is_nl, here_offset=-4)
        # tab
        a.emit(A.encode_cmp_xn_imm(22, 9))
        a.emit(A.encode_b_cond("eq", 0))
        a.emit_label_rel(is_tab, here_offset=-4)
        # carriage return
        a.emit(A.encode_cmp_xn_imm(22, 13))
        a.emit(A.encode_b_cond("eq", 0))
        a.emit_label_rel(is_cr, here_offset=-4)
        # control char (< 0x20) or DEL (0x7f)
        a.emit(A.encode_cmp_xn_imm(22, 0x20))
        a.emit(A.encode_b_cond("cc", 0))
        a.emit_label_rel(is_ctrl, here_offset=-4)
        a.emit(A.encode_cmp_xn_imm(22, 0x7f))
        a.emit(A.encode_b_cond("eq", 0))
        a.emit_label_rel(is_ctrl, here_offset=-4)
        # normal char
        emit_fmt("%c", 22)
        self._emit_b_to(next_ch)

        a.label(is_backslash)
        emit_lit("\\\\")
        self._emit_b_to(next_ch)

        a.label(is_quote)
        # print backslash then quote char
        emit_lit("\\")
        emit_fmt("%c", 21)
        self._emit_b_to(next_ch)

        a.label(is_nl)
        emit_lit("\\n")
        self._emit_b_to(next_ch)

        a.label(is_tab)
        emit_lit("\\t")
        self._emit_b_to(next_ch)

        a.label(is_cr)
        emit_lit("\\r")
        self._emit_b_to(next_ch)

        a.label(is_ctrl)
        emit_fmt("\\x%02x", 22)
        self._emit_b_to(next_ch)

        a.label(next_ch)
        a.emit(A.encode_add_xd_xn_imm(20, 20, 1))
        self._emit_b_to(loop)

        a.label(done)
        # Print closing quote and newline.
        emit_fmt("%c", 21)
        emit_lit("\n")


class X8664LastWords(LastWords):
    """The machine half for x86-64, with RBX for the word."""

    def _print_fragments(self, args):
        frags, operands = [], []
        for part in self._print_call(args):
            if part[0] == "container":
                raise M.CodegenError("more than one call writes it")
            frags.append("%s" if part[0] == "float" else part[1])
            if part[0] != "text":
                operands.append(part[1] if part[0] == "float" else part[2])
        return frags, operands

    def _push_word(self):
        self._push_slot(X.Reg.RAX)

    def _drop_words(self, n):
        self.asm.emit(X.encode_add_r64_imm32(X.Reg.RSP, 16 * n))

    def _load_text(self, reg, text):
        self.asm.emit(X.encode_lea_r64_rip(reg, 0))
        self.asm.emit_label_rip(self._intern_string(text), here_offset=-4)

    def _emit_words(self, said):
        R, n = X.Reg, len(said.operands)
        room = 64 * sum(isinstance(o, M.FloatPrintOperand)
                        for o in said.operands)
        if room:
            self.asm.emit(X.encode_sub_r64_imm32(R.RSP, room))
        at = 0
        for i, o in enumerate(said.operands):
            if isinstance(o, M.FloatPrintOperand):
                slot = room + 16 * (n - 1 - i)
                self.asm.emit(X.encode_mov_r64_rm64(R.RDI, R.RSP, slot))
                self.asm.emit(X.encode_lea_r64_rm64(R.RSI, R.RSP, at))
                at += 64
                self._float_repr_used = True
                self.asm.emit(X.encode_call_rel32(0))
                self.asm.emit_label_rel32(M.FLOAT_REPR_SYMBOL, here_offset=-4)
                self.asm.emit(X.encode_mov_rm64_r64(R.RSP, slot, R.RAX))
        for i, reg in zip(range(n), (R.RDX, R.RCX, R.R8, R.R9)):
            self.asm.emit(X.encode_mov_r64_rm64(
                reg, R.RSP, room + 16 * (n - 1 - i)))
        self._emit_mov_imm(R.RDI, 2)
        self._load_text(R.RSI, F.StringLiteral(said.fmt))
        self._emit_mov_imm(R.RAX, 0)
        self._emit_extern_call("dprintf")
        if room:
            self.asm.emit(X.encode_add_r64_imm32(R.RSP, room))

    def _keep_word(self, reg):
        self.asm.emit(X.encode_mov_r64_r64(X.Reg.RBX, reg))
        self.asm.emit(X.encode_and_r64_imm32(X.Reg.RSP, -16))

    def _ask_kept(self, symbol, text):
        def emit():
            self.asm.emit(X.encode_mov_r64_r64(X.Reg.RDI, X.Reg.RBX))
            self._load_text(X.Reg.RSI, text)
            self._emit_extern_call(symbol)
        self._trap_calls(emit)

    def _write_kept(self, fmt):
        def emit():
            self._emit_mov_imm(X.Reg.RDI, 2)
            self._load_text(X.Reg.RSI, fmt)
            self.asm.emit(X.encode_mov_r64_r64(X.Reg.RDX, X.Reg.RBX))
            self._emit_mov_imm(X.Reg.RAX, 0)
            self._emit_extern_call("dprintf")
        self._trap_calls(emit)

    def _jump_if_word(self, label):
        self.asm.emit(X.encode_test_r64_r64(X.Reg.RAX, X.Reg.RAX))
        self.asm.emit(X.encode_jcc_rel32(5, 0))
        self.asm.emit_label_rel32(label, -4)

    def _jump_if_kept_less(self, n, label):
        self.asm.emit(X.encode_cmp_r64_imm32(X.Reg.RBX, n))
        self.asm.emit(X.encode_jcc_rel32(0xC, 0))
        self.asm.emit_label_rel32(label, -4)

    def _jump(self, label):
        self._emit_jmp(label)

    def _emit_say_text_escaped(self, head):
        """Write `head` and the repr of the kept string, escaping as needed."""
        a = self.asm
        R = X.Reg
        keep_single = self._word_label("esc_sq")
        loop = self._word_label("esc_loop")
        done = self._word_label("esc_done")
        next_ch = self._word_label("esc_next")
        is_backslash = self._word_label("esc_bs")
        is_quote = self._word_label("esc_q")
        is_nl = self._word_label("esc_nl")
        is_tab = self._word_label("esc_tab")
        is_cr = self._word_label("esc_cr")
        is_ctrl = self._word_label("esc_ctrl")

        # Quote choice: use " only when the string has ' and no ".
        self._emit_mov_imm(R.R13, ord("'"))
        self._ask_kept("strpbrk", "'")
        a.emit(X.encode_test_r64_r64(R.RAX, R.RAX))
        a.emit(X.encode_jcc_rel32(0x4, 0))  # je -> no single quote
        a.emit_label_rel32(keep_single, -4)
        self._ask_kept("strpbrk", '"')
        a.emit(X.encode_test_r64_r64(R.RAX, R.RAX))
        a.emit(X.encode_jcc_rel32(0x5, 0))  # jne -> has both
        a.emit_label_rel32(keep_single, -4)
        self._emit_mov_imm(R.R13, ord('"'))
        a.label(keep_single)

        def emit_lit(s):
            def emit():
                self._emit_mov_imm(R.RDI, 2)
                self._load_text(R.RSI, s)
                self._emit_mov_imm(R.RAX, 0)
                self._emit_extern_call("dprintf")
            self._trap_calls(emit)

        def emit_fmt(fmt, reg):
            def emit():
                self._emit_mov_imm(R.RDI, 2)
                self._load_text(R.RSI, fmt)
                a.emit(X.encode_mov_r64_r64(R.RDX, reg))
                self._emit_mov_imm(R.RAX, 0)
                self._emit_extern_call("dprintf")
            self._trap_calls(emit)

        # Print head.
        emit_lit(head)
        # Print opening quote.
        emit_fmt("%c", R.R13)

        # Loop over bytes.
        a.emit(X.encode_mov_r64_r64(R.R12, R.RBX))
        a.label(loop)
        a.emit(X.encode_movzx_r64_rm8(R.R14, R.R12, 0))
        a.emit(X.encode_test_r64_r64(R.R14, R.R14))
        a.emit(X.encode_jcc_rel32(0x4, 0))  # je -> done
        a.emit_label_rel32(done, -4)

        # backslash
        a.emit(X.encode_cmp_r64_imm32(R.R14, 92))
        a.emit(X.encode_jcc_rel32(0x4, 0))
        a.emit_label_rel32(is_backslash, -4)
        # quote char
        a.emit(X.encode_cmp_r64_r64(R.R14, R.R13))
        a.emit(X.encode_jcc_rel32(0x4, 0))
        a.emit_label_rel32(is_quote, -4)
        # newline
        a.emit(X.encode_cmp_r64_imm32(R.R14, 10))
        a.emit(X.encode_jcc_rel32(0x4, 0))
        a.emit_label_rel32(is_nl, -4)
        # tab
        a.emit(X.encode_cmp_r64_imm32(R.R14, 9))
        a.emit(X.encode_jcc_rel32(0x4, 0))
        a.emit_label_rel32(is_tab, -4)
        # carriage return
        a.emit(X.encode_cmp_r64_imm32(R.R14, 13))
        a.emit(X.encode_jcc_rel32(0x4, 0))
        a.emit_label_rel32(is_cr, -4)
        # control char (< 0x20) or DEL (0x7f)
        a.emit(X.encode_cmp_r64_imm32(R.R14, 0x20))
        a.emit(X.encode_jcc_rel32(0x2, 0))  # jb
        a.emit_label_rel32(is_ctrl, -4)
        a.emit(X.encode_cmp_r64_imm32(R.R14, 0x7f))
        a.emit(X.encode_jcc_rel32(0x4, 0))
        a.emit_label_rel32(is_ctrl, -4)
        # normal char
        emit_fmt("%c", R.R14)
        self._emit_jmp(next_ch)

        a.label(is_backslash)
        emit_lit("\\\\")
        self._emit_jmp(next_ch)

        a.label(is_quote)
        emit_lit("\\")
        emit_fmt("%c", R.R13)
        self._emit_jmp(next_ch)

        a.label(is_nl)
        emit_lit("\\n")
        self._emit_jmp(next_ch)

        a.label(is_tab)
        emit_lit("\\t")
        self._emit_jmp(next_ch)

        a.label(is_cr)
        emit_lit("\\r")
        self._emit_jmp(next_ch)

        a.label(is_ctrl)
        emit_fmt("\\x%02x", R.R14)
        self._emit_jmp(next_ch)

        a.label(next_ch)
        a.emit(X.encode_add_r64_imm32(R.R12, 1))
        self._emit_jmp(loop)

        a.label(done)
        # Print closing quote and newline.
        emit_fmt("%c", R.R13)
        emit_lit("\n")
