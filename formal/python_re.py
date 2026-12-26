"""`re` for a program in object words, as the Python `formal/python_modules.py`
has of a module.

A pattern is read into tuples (`_Parser`), these into steps (`_Steps`), and
`Pattern._run` goes through the steps with a stack of the places to go back to,
in the order CPython's engine tries things, so what is found and what each group
holds is the same. A `PatternError` has its message and place. Patterns of
bytes, `\\N{...}`, `re.DEBUG` and `re.LOCALE`, and `re.IGNORECASE` for text
outside ASCII stop the program by name."""

SOURCE = r'''
class RegexFlag:
    def __init__(self, value):
        self.value = value
    def __or__(self, other):
        return RegexFlag(self.value | _number(other))
    def __ror__(self, other):
        return RegexFlag(self.value | _number(other))
    def __and__(self, other):
        return RegexFlag(self.value & _number(other))
    def __rand__(self, other):
        return RegexFlag(self.value & _number(other))
    def __xor__(self, other):
        return RegexFlag(self.value ^ _number(other))
    def __eq__(self, other):
        return self.value == _number(other)
    def __hash__(self):
        return hash(self.value)
    def __bool__(self):
        return self.value != 0
    def __int__(self):
        return self.value
    def __repr__(self):
        return "|".join(["re." + name for name, bit in _FLAGS if self.value & bit]) or "re.NOFLAG"
_FLAGS = (("ASCII", 256), ("IGNORECASE", 2), ("LOCALE", 4), ("MULTILINE", 8), ("DOTALL", 16), ("UNICODE", 32), ("VERBOSE", 64), ("DEBUG", 128))
_LETTERS = {"i": 2, "L": 4, "m": 8, "s": 16, "u": 32, "x": 64, "a": 256}
_ESCAPED = {"\\a": "\a", "\\b": "\b", "\\f": "\f", "\\n": "\n", "\\r": "\r", "\\t": "\t", "\\v": "\v", "\\\\": "\\"}
_MANY = 4294967295
_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_cache = {}
_seen = [None, None]
NOFLAG = RegexFlag(0)
IGNORECASE = RegexFlag(2)
I = RegexFlag(2)
MULTILINE = RegexFlag(8)
M = RegexFlag(8)
DOTALL = RegexFlag(16)
S = RegexFlag(16)
UNICODE = RegexFlag(32)
U = RegexFlag(32)
VERBOSE = RegexFlag(64)
X = RegexFlag(64)
ASCII = RegexFlag(256)
A = RegexFlag(256)
class PatternError(Exception):
    def __init__(self, msg, pattern=None, pos=None):
        self.msg = msg
        self.pattern = pattern
        self.pos = pos
        self.lineno = self.colno = None
        if pattern is not None and pos is not None:
            msg = f"{msg} at position {pos}"
            self.lineno = pattern.count("\n", 0, pos) + 1
            self.colno = pos - pattern.rfind("\n", 0, pos)
            if "\n" in pattern:
                msg = f"{msg} (line {self.lineno}, column {self.colno})"
        super().__init__(msg)
error = PatternError
def _number(flags):
    return flags.value if isinstance(flags, RegexFlag) else flags
def _is_word(c, ascii):
    if c == "_" or "a" <= c <= "z" or "A" <= c <= "Z" or "0" <= c <= "9":
        return True
    return not ascii and c > "~" and c.isalnum()
class _Set:
    """The characters one step takes."""
    def __init__(self, negate, parts, flags):
        self.negate, self.parts = negate, parts
        self.ascii = flags & 256 != 0
        self.fold = flags & 2 != 0
        self.known = {}
    def has(self, c):
        found = self.known.get(c)
        if found is None:
            found = self.holds(c)
            if not found and self.fold and (c < "\x7f" or not self.ascii):
                found = self.holds(c.lower()) or self.holds(c.upper())
            found = found != self.negate
            self.known[c] = found
        return found
    def holds(self, c):
        for low, high in self.parts:
            if high is None:
                kind = low.lower()
                if kind == "w":
                    found = _is_word(c, self.ascii)
                elif kind == "d":
                    found = "0" <= c <= "9" or not self.ascii and c > "~" and c.isdecimal()
                elif kind == "s":
                    found = c in " \t\n\r\f\v" or not self.ascii and c.isspace()
                else:
                    found = kind == "." or c != "\n"
                if found != (kind != low):
                    return True
            elif low <= c <= high:
                return True
        return False
class _Reader:
    """The characters of a pattern or a template, an escape as one."""
    def __init__(self, text):
        self.text, self.chars, self.index = text, list(text), 0
        self.next = None
        self.advance()
    def advance(self):
        this = self.next
        at = self.index
        if at >= len(self.chars):
            self.next = None
            return this
        c = self.chars[at]
        if c == "\\":
            at += 1
            if at >= len(self.chars):
                raise PatternError("bad escape (end of pattern)", self.text, at - 1)
            c = c + self.chars[at]
        self.index = at + 1
        self.next = c
        return this
    def match(self, c):
        if self.next is None or c != self.next:
            return False
        self.advance()
        return True
    def tell(self):
        return self.index - (0 if self.next is None else len(self.next))
    def seek(self, index):
        self.index = index
        self.advance()
    def error(self, msg, offset=0):
        return PatternError(msg, self.text, self.tell() - offset)
    def among(self, letters):
        return self.next is not None and self.next in letters
    def some(self, n, letters):
        out = ""
        while n > 0 and self.among(letters):
            out += self.advance()
            n -= 1
        return out
    def until(self, end, name):
        out = ""
        while True:
            c = self.advance()
            if c is None:
                if not out:
                    raise self.error("missing " + name)
                raise self.error(f"missing {end}, unterminated name", len(out))
            if c == end:
                if not out:
                    raise self.error("missing " + name, 1)
                return out
            out += c
    def check_name(self, name):
        if not name.isidentifier():
            raise self.error(f"bad character in group name {name!r}", len(name) + 1)
    def coded(self, escape):
        """The character of an escape with a number, None for another one."""
        c = escape[1]
        size = 2 if c == "x" else 4 if c == "u" else 8 if c == "U" else 0
        if c == "N":
            _stop("a named character in a pattern is not lowered on this path")
        if not size:
            return None
        escape += self.some(size, "0123456789abcdefABCDEF")
        if len(escape) != size + 2:
            raise self.error("incomplete escape " + escape, len(escape))
        n = int(escape[2:], 16)
        if n > 1114111:
            raise self.error("bad escape " + escape, len(escape))
        return chr(n)
    def octal(self, escape):
        n = int(escape[1:], 8)
        if n > 255:
            raise self.error(f"octal escape value {escape} outside of range 0-0o377", len(escape))
        return chr(n)
class _Parser:
    def __init__(self, text, flags):
        self.source, self.flags = _Reader(text), flags
        self.widths = [None]
        self.names = {}
        self.behind = None
        self.asked = {}
    def checked(self, group):
        return group < len(self.widths) and self.widths[group] is not None
    def check_behind(self, group):
        if self.behind is not None:
            if not self.checked(group):
                raise self.source.error("cannot refer to an open group")
            if group >= self.behind:
                raise self.source.error("cannot refer to group defined in the same lookbehind subpattern")
    def class_escape(self, escape):
        if escape[1] in "dDsSwW":
            return (escape[1], None)
        if escape in _ESCAPED:
            return (_ESCAPED[escape], _ESCAPED[escape])
        c = self.source.coded(escape)
        if c is None:
            c = escape[1]
            if c in "01234567":
                c = self.source.octal(escape + self.source.some(2, "01234567"))
            elif c in _ALPHABET or c in "89":
                raise self.source.error("bad escape " + escape, len(escape))
        return (c, c)
    def escape(self, escape):
        source, c = self.source, escape[1]
        if c in "AbBZz":
            return ("at", "Z" if c == "z" else c, self.flags)
        if c in "dDsSwW":
            return ("set", _Set(False, [(c, None)], self.flags))
        if escape in _ESCAPED:
            return self.literal(_ESCAPED[escape])
        found = source.coded(escape)
        if found is not None:
            return self.literal(found)
        if c == "0":
            return self.literal(chr(int((escape + source.some(2, "01234567"))[1:], 8)))
        if c in "123456789":
            if source.among("0123456789"):
                escape += source.advance()
                if escape[1] in "01234567" and escape[2] in "01234567" and source.among("01234567"):
                    return self.literal(source.octal(escape + source.advance()))
            group = int(escape[1:])
            if group >= len(self.widths):
                raise source.error(f"invalid group reference {group}", len(escape) - 1)
            if not self.checked(group):
                raise source.error("cannot refer to an open group", len(escape))
            self.check_behind(group)
            return ("ref", group, self.flags)
        if c in _ALPHABET:
            raise source.error("bad escape " + escape, len(escape))
        return self.literal(c)
    def literal(self, c):
        if self.flags & 2:
            if c > "~" and not self.flags & 256:
                _stop("re.IGNORECASE for text outside ASCII is not lowered on this path")
            if c in _ALPHABET:
                return ("set", _Set(False, [(c, c)], self.flags))
        return ("char", c)
    def whole(self):
        out = self.branches(0)
        if self.source.next is not None:
            raise self.source.error("unbalanced parenthesis")
        for group, at in self.asked.items():
            if group >= len(self.widths):
                raise PatternError(f"invalid group reference {group}", self.source.text, at)
        return out
    def branches(self, nested):
        items = [self.items(nested + 1, not nested)]
        while self.source.match("|"):
            items.append(self.items(nested + 1, False))
        return items[0] if len(items) == 1 else [("branch", items)]
    def items(self, nested, first):
        source, out = self.source, []
        while source.next is not None and source.next not in "|)":
            this = source.advance()
            if self.flags & 64:
                if this in " \t\n\r\v\f":
                    continue
                if this == "#":
                    while this is not None and this != "\n":
                        this = source.advance()
                    continue
            if len(this) == 2:
                out.append(self.escape(this))
            elif this == "[":
                out.append(self.characters())
            elif this in "*+?{":
                self.repeat(this, out)
            elif this == ".":
                out.append(("set", _Set(False, [("." if self.flags & 16 else "n", None)], 0)))
            elif this == "(":
                self.group(out, nested, first)
            elif this == "^" or this == "$":
                out.append(("at", this, self.flags))
            else:
                out.append(self.literal(this))
        return out
    def characters(self):
        source = self.source
        here = source.tell() - 1
        negate = source.match("^")
        parts = []
        while True:
            this = source.advance()
            if this is None:
                raise source.error("unterminated character set", source.tell() - here)
            if this == "]" and parts:
                break
            low = self.class_escape(this) if len(this) == 2 else (this, this)
            if not source.match("-"):
                parts.append(low)
                continue
            that = source.advance()
            if that is None:
                raise source.error("unterminated character set", source.tell() - here)
            if that == "]":
                parts.append(low)
                parts.append(("-", "-"))
                break
            high = self.class_escape(that) if len(that) == 2 else (that, that)
            if low[1] is None or high[1] is None or high[0] < low[0]:
                raise source.error(f"bad character range {this}-{that}", len(this) + 1 + len(that))
            parts.append((low[0], high[0]))
        if self.flags & 2 and not self.flags & 256:
            for low, high in parts:
                if high is not None and high > "~":
                    _stop("re.IGNORECASE for text outside ASCII is not lowered on this path")
        return ("set", _Set(negate, parts, self.flags))
    def repeat(self, this, out):
        source = self.source
        here = source.tell()
        low, high = 1 if this == "+" else 0, 1 if this == "?" else _MANY
        if this == "{":
            if source.next == "}":
                out.append(self.literal(this))
                return
            least = most = source.some(_MANY, "0123456789")
            if source.match(","):
                most = source.some(_MANY, "0123456789")
            if not source.match("}"):
                out.append(self.literal(this))
                source.seek(here)
                return
            if least:
                low = int(least)
            if most:
                high = int(most)
            if low >= _MANY or most and high >= _MANY:
                raise OverflowError("the repetition number is too large")
            if high < low:
                raise source.error("min repeat greater than max repeat", source.tell() - here)
        if not out or out[-1][0] == "at":
            raise source.error("nothing to repeat", source.tell() - here + len(this))
        if out[-1][0] == "repeat":
            raise source.error("multiple repeat", source.tell() - here + len(this))
        how = "lazy" if source.match("?") else "kept" if source.match("+") else "greedy"
        out[-1] = ("repeat", low, high, how, [out[-1]])
    def close(self, start):
        if not self.source.match(")"):
            raise self.source.error("missing ), unterminated subpattern", self.source.tell() - start)
    def group(self, out, nested, first):
        source, flags = self.source, self.flags
        start = source.tell() - 1
        capture, atomic, name = True, False, None
        if source.match("?"):
            c = source.advance()
            if c is None:
                raise source.error("unexpected end of pattern")
            if c == "P":
                if source.match("<"):
                    name = source.until(">", "group name")
                    source.check_name(name)
                elif source.match("="):
                    name = source.until(")", "group name")
                    source.check_name(name)
                    if name not in self.names:
                        raise source.error(f"unknown group name {name!r}", len(name) + 1)
                    if not self.checked(self.names[name]):
                        raise source.error("cannot refer to an open group", len(name) + 1)
                    self.check_behind(self.names[name])
                    out.append(("ref", self.names[name], flags))
                    return
                else:
                    c = source.advance()
                    if c is None:
                        raise source.error("unexpected end of pattern")
                    raise source.error("unknown extension ?P" + c, len(c) + 2)
            elif c == ":":
                capture = False
            elif c == "#":
                while True:
                    if source.next is None:
                        raise source.error("missing ), unterminated comment", source.tell() - start)
                    if source.advance() == ")":
                        return
            elif c in ("=", "!", "<"):
                self.look(c, out, nested, start)
                return
            elif c == "(":
                self.condition(out, nested, start)
                return
            elif c == ">":
                capture, atomic = False, True
            elif c in _LETTERS or c == "-":
                if self.inline(c):
                    if not first or out:
                        raise source.error("global flags not at the start of the expression", source.tell() - start)
                    return
                capture = False
            else:
                raise source.error("unknown extension ?" + c, len(c) + 1)
        group = None
        if capture:
            group = len(self.widths)
            self.widths.append(None)
            if name is not None:
                if name in self.names:
                    raise source.error(f"redefinition of group name {name!r} as group {group}; was group {self.names[name]}", len(name) + 1)
                self.names[name] = group
        items = self.branches(nested + 1)
        self.close(start)
        scoped = self.flags != flags
        self.flags = flags
        if capture:
            self.widths[group] = self.width(items)
        if atomic:
            out.append(("atomic", items))
        elif capture or scoped:
            out.append(("group", group, items))
        else:
            out.append(("plain", items))
    def look(self, c, out, nested, start):
        source, ahead, behind = self.source, True, self.behind
        if c == "<":
            c = source.advance()
            if c is None:
                raise source.error("unexpected end of pattern")
            if c not in ("=", "!"):
                raise source.error("unknown extension ?<" + c, len(c) + 2)
            ahead = False
            if behind is None:
                self.behind = len(self.widths)
        items = self.branches(nested + 1)
        self.behind = behind
        self.close(start)
        if c == "!" and not items:
            out.append(("fail",))
            return
        out.append(("look", ahead, c == "!", items))
    def condition(self, out, nested, start):
        source = self.source
        name = source.until(")", "group name")
        if name.isdecimal() and name.isascii():
            group = int(name)
            if not group:
                raise source.error("bad group number", len(name) + 1)
            if group not in self.asked:
                self.asked[group] = source.tell() - len(name) - 1
        else:
            source.check_name(name)
            if name not in self.names:
                raise source.error(f"unknown group name {name!r}", len(name) + 1)
            group = self.names[name]
        self.check_behind(group)
        if group < len(self.widths) and self.widths[group] is None:
            _stop("a condition on the group it is in is not lowered on this path")
        yes = self.items(nested + 1, False)
        no = []
        if source.match("|"):
            no = self.items(nested + 1, False)
            if source.next == "|":
                raise source.error("conditional backref with more than two branches")
        self.close(start)
        out.append(("condition", group, yes, no))
    def inline(self, c):
        """Read the flags after `(?`; whether they are for the whole pattern."""
        source, on, off = self.source, 0, 0
        while c != "-":
            if c == "L":
                raise source.error("bad inline flags: cannot use 'L' flag with a str pattern")
            bit = _LETTERS[c]
            on |= bit
            if bit & 288 and on & 288 != bit:
                raise source.error("bad inline flags: flags 'a', 'u' and 'L' are incompatible")
            c = source.advance()
            if c is None:
                raise source.error("missing -, : or )")
            if c in (")", "-", ":"):
                break
            if c not in _LETTERS:
                raise source.error("unknown flag" if c.isalpha() else "missing -, : or )", len(c))
        if c == ")":
            self.flags |= on
            return True
        if c == "-":
            c = source.advance()
            if c is None:
                raise source.error("missing flag")
            if c not in _LETTERS:
                raise source.error("unknown flag" if c.isalpha() else "missing flag", len(c))
            while c != ":":
                bit = _LETTERS[c]
                if bit & 292:
                    raise source.error("bad inline flags: cannot turn off flags 'a', 'u' and 'L'")
                off |= bit
                c = source.advance()
                if c is None:
                    raise source.error("missing :")
                if c != ":" and c not in _LETTERS:
                    raise source.error("unknown flag" if c.isalpha() else "missing :", len(c))
        if on & off:
            raise source.error("bad inline flags: flag turned on and off", 1)
        if on & 288:
            self.flags &= ~288
        self.flags = (self.flags | on) & ~off
        return False
    def width(self, items):
        """The least and the most characters `items` can take."""
        low = high = 0
        for item in items:
            kind = item[0]
            a = b = 0
            if kind == "char" or kind == "set":
                a = b = 1
            elif kind == "group" or kind == "plain" or kind == "atomic":
                a, b = self.width(item[-1])
            elif kind == "ref":
                a, b = self.widths[item[1]]
            elif kind == "branch":
                found = [self.width(one) for one in item[1]]
                a, b = min([w[0] for w in found]), max([w[1] for w in found])
            elif kind == "condition":
                yes, no = self.width(item[2]), self.width(item[3])
                a, b = min(yes[0], no[0]), max(yes[1], no[1])
            elif kind == "repeat":
                a, b = self.width(item[4])
                a, b = a * min(item[1], 65536), b * min(item[2], 65536)
            low, high = min(low + a, _MANY), min(high + b, _MANY)
        return low, high
class _Steps:
    def __init__(self, parser, items):
        self.parser, self.code = parser, []
        self.slots = 2 * len(parser.widths) + 1
        self.add(items)
        self.put("match")
    def put(self, what, a=None, b=None, c=None):
        if len(self.code) > 50000:
            _stop("a pattern with repeats this large is not lowered on this path")
        self.code.append((what, a, b, c))
        return len(self.code) - 1
    def here(self, at):
        """Make step `at` go on after the last one."""
        what, _a, b, c = self.code[at]
        self.code[at] = (what, len(self.code), b, c)
    def add(self, items):
        for item in items:
            kind = item[0]
            if kind == "char" or kind == "set":
                self.put(kind, item[1])
            elif kind == "at":
                self.put("at", item[1], item[2])
            elif kind == "ref":
                self.put("ref", item[1], item[2])
            elif kind == "fail":
                self.put("fail")
            elif kind == "plain":
                self.add(item[1])
            elif kind == "group":
                if item[1] is not None:
                    self.put("mark", 2 * item[1])
                self.add(item[2])
                if item[1] is not None:
                    self.put("mark", 2 * item[1] + 1)
            elif kind == "atomic":
                self.inside("atomic", 0, item[1])
            elif kind == "look":
                back = 0
                if not item[1]:
                    back, most = self.parser.width(item[3])
                    if back != most:
                        raise PatternError("look-behind requires fixed-width pattern")
                self.inside("not" if item[2] else "look", back, item[3])
            elif kind == "condition":
                test = self.put("has", None, item[1])
                self.add(item[2])
                end = self.put("jump")
                self.here(test)
                self.add(item[3])
                self.here(end)
            elif kind == "branch":
                self.branch(item[1])
            else:
                self.repeat(item)
    def inside(self, what, back, items):
        at = self.put(what, None, back)
        self.add(items)
        self.put("match")
        self.here(at)
    def branch(self, items):
        ends = []
        for one in items[:-1]:
            fork = self.put("split")
            self.add(one)
            ends.append(self.put("jump"))
            self.here(fork)
        self.add(items[-1])
        for at in ends:
            self.here(at)
    def repeat(self, item):
        _kind, low, high, how, items = item
        if how == "kept":
            # Nothing goes back into one that was taken, the ones before the
            # last neither.
            self.inside("atomic", 0, [("repeat", low, high, "greedy", [("atomic", items)])])
            return
        one = items[0]
        while one[0] == "plain" and len(one[1]) == 1:
            one = one[1][0]
        if one[0] == "char" or one[0] == "set":
            found = _Set(False, [(one[1], one[1])], 0) if one[0] == "char" else one[1]
            self.put("many" if how == "greedy" else "few", found, low, high)
            return
        if not high:                # read as any other, and no step of it
            size = len(self.code)
            self.add(items)
            self.code = self.code[:size]
            return
        for _i in range(low):
            self.add(items)
        if high == low:
            return
        slot = self.slots
        self.slots += 1
        self.put("reset", slot)
        ends = []
        start = len(self.code)
        for _i in range(1 if high == _MANY else high - low):
            if how == "greedy":
                ends.append(self.put("loop", None, slot))
            else:
                ends.append(self.put("leave"))
                self.put("again", slot)
            self.add(items)
        if high == _MANY:
            self.put("jump", start)
        for at in ends:
            self.here(at)
class mappingproxy:
    def __init__(self, held):
        self.held = held
    def __getitem__(self, key):
        return self.held[key]
    def __contains__(self, key):
        return key in self.held
    def __iter__(self):
        return iter(self.held)
    def __len__(self):
        return len(self.held)
    def __eq__(self, other):
        return self.held == (other.held if isinstance(other, mappingproxy) else other)
    def get(self, key, default=None):
        return self.held.get(key, default)
    def keys(self):
        return self.held.keys()
    def values(self):
        return self.held.values()
    def items(self):
        return self.held.items()
    def __repr__(self):
        return f"mappingproxy({self.held!r})"
def _characters(string):
    if _seen[0] is None or _seen[0] != string:
        _seen[0], _seen[1] = string, list(string)
    return _seen[1]
class Pattern:
    def __init__(self, pattern, flags):
        parser = _Parser(pattern, flags)
        items = parser.whole()
        flags = parser.flags
        if not flags & 256:
            flags |= 32
        elif flags & 32:
            raise ValueError("ASCII and UNICODE flags are incompatible")
        steps = _Steps(parser, items)
        self.pattern, self.flags = pattern, flags
        self.groups = len(parser.widths) - 1
        self.groupindex = mappingproxy(parser.names) if parser.names else {}
        self._code, self._slots = steps.code, steps.slots
        self._first = steps.code[0] if steps.code[0][0] in ("char", "set") else None
    def __repr__(self):
        names = [n for n in ("IGNORECASE", "MULTILINE", "DOTALL", "VERBOSE", "ASCII")]
        said = "|".join(["re." + n for n in names if self.flags & _bit(n)])
        return "re.compile(" + repr(self.pattern)[:200] + (", " + said if said else "") + ")"
    def _run(self, pc, pos, chars, end, marks, whole, must):
        """Where the steps from `pc` on end, -1 if they do not fit at `pos`.
        `whole` is whether that has to be `end`, `must` a place it may not be."""
        code, stack, last = self._code, [], 2 * self.groups + 2
        while True:
            what, a, b, c = code[pc]
            if what == "char":
                if pos < end and chars[pos] == a:
                    pos += 1
                    pc += 1
                    continue
            elif what == "set":
                if pos < end and a.has(chars[pos]):
                    pos += 1
                    pc += 1
                    continue
            elif what == "many":
                at, most = pos, end if c >= end - pos else pos + c
                while at < most and a.has(chars[at]):
                    at += 1
                if at - pos >= b:
                    pc += 1
                    if at - pos > b:
                        stack.append(pc)
                        stack.append(at - 1)
                        stack.append(pos + b)
                    pos = at
                    continue
            elif what == "few":
                at = pos + b
                if at <= end:
                    while pos < at and a.has(chars[pos]):
                        pos += 1
                    if pos == at:
                        if c > b:
                            stack.append(pc)
                            stack.append(pos)
                            stack.append(-2 - (c - b))
                        pc += 1
                        continue
            elif what == "mark":
                stack.append(-1 - a)
                stack.append(marks[a])
                stack.append(0)
                marks[a] = pos
                if a & 1:
                    stack.append(-1 - last)
                    stack.append(marks[last])
                    stack.append(0)
                    marks[last] = a >> 1
                pc += 1
                continue
            elif what == "split":
                stack.append(a)
                stack.append(pos)
                stack.append(-1)
                pc += 1
                continue
            elif what == "jump":
                pc = a
                continue
            elif what == "loop" or what == "again":
                slot = b if what == "loop" else a
                if marks[slot] != pos:
                    stack.append(-1 - slot)
                    stack.append(marks[slot])
                    stack.append(0)
                    marks[slot] = pos
                    if what == "loop":
                        stack.append(a)
                        stack.append(pos)
                        stack.append(-1)
                    pc += 1
                    continue
                if what == "loop":
                    pc = a
                    continue
            elif what == "leave":
                stack.append(pc + 1)
                stack.append(pos)
                stack.append(-1)
                pc = a
                continue
            elif what == "reset":
                stack.append(-1 - a)
                stack.append(marks[a])
                stack.append(0)
                marks[a] = -1
                pc += 1
                continue
            elif what == "at":
                if self._is_at(a, b, pos, chars, end):
                    pc += 1
                    continue
            elif what == "ref":
                size = marks[2 * a + 1] - marks[2 * a]
                if marks[2 * a] >= 0 and size >= 0 and pos + size <= end:
                    if self._same(chars, marks[2 * a], pos, size, b & 2):
                        pos += size
                        pc += 1
                        continue
            elif what == "has":
                pc = pc + 1 if 0 <= marks[2 * b] <= marks[2 * b + 1] else a
                continue
            elif what == "match":
                if (not whole or pos == end) and pos != must:
                    return pos
            elif what != "fail":
                held = marks[:]
                found = self._run(pc + 1, pos - b, chars, end, marks, False, -1) if pos >= b else -1
                if found >= 0:
                    for i in range(len(held)):
                        if marks[i] != held[i]:
                            if what == "not":
                                marks[i] = held[i]
                            else:
                                stack.append(-1 - i)
                                stack.append(held[i])
                                stack.append(0)
                if (found >= 0) == (what != "not"):
                    pc = a
                    if what == "atomic":
                        pos = found
                    continue
            while True:
                if not stack:
                    return -1
                more = stack.pop()
                pos = stack.pop()
                pc = stack.pop()
                if pc < 0:
                    marks[-1 - pc] = pos
                    continue
                if more >= 0:
                    if pos > more:
                        stack.append(pc)
                        stack.append(pos - 1)
                        stack.append(more)
                elif more < -1:
                    if pos >= end or not code[pc][1].has(chars[pos]):
                        continue
                    pos += 1
                    if more < -3:
                        stack.append(pc)
                        stack.append(pos)
                        stack.append(more + 1)
                    pc += 1
                break
    def _same(self, chars, start, pos, size, fold):
        for i in range(size):
            x, y = chars[start + i], chars[pos + i]
            if x != y and not (fold and x < "\x7f" and y < "\x7f" and x.lower() == y.lower()):
                return False
        return True
    def _is_at(self, kind, flags, pos, chars, end):
        if kind == "^":
            return pos == 0 or flags & 8 != 0 and chars[pos - 1] == "\n"
        if kind == "$":
            return pos == end or chars[pos] == "\n" and (flags & 8 != 0 or pos + 1 == end)
        if kind == "A":
            return pos == 0
        if kind == "Z":
            return pos == end
        before = pos > 0 and _is_word(chars[pos - 1], flags & 256)
        after = pos < end and _is_word(chars[pos], flags & 256)
        return (before != after) == (kind == "b")
    def _find(self, string, pos, endpos, how, must=False):
        if not isinstance(string, str):
            if isinstance(string, bytes):
                raise TypeError("cannot use a string pattern on a bytes-like object")
            raise TypeError(f"expected string or bytes-like object, got '{type(string).__name__}'")
        chars = _characters(string)
        if self.flags & 258 == 2 and not string.isascii():
            _stop("re.IGNORECASE for text outside ASCII is not lowered on this path")
        size = len(chars)
        end = size if endpos is None or endpos > size else endpos if endpos > 0 else 0
        pos = 0 if pos < 0 else size if pos > size else pos
        if pos > end:
            return None
        marks = [-1] * self._slots
        first = self._first
        start = pos
        while start <= end:
            if first is not None:
                while start < end and not (chars[start] == first[1] if first[0] == "char" else first[1].has(chars[start])):
                    if how != "search":
                        return None
                    start += 1
                if start == end:
                    return None
            found = self._run(0, start, chars, end, marks, how == "fullmatch", start if must else -1)
            if found >= 0:
                marks[0], marks[1] = start, found
                return Match(self, string, chars, pos, end, marks)
            if how != "search":
                return None
            must = False
            start += 1
        return None
    def match(self, string, pos=0, endpos=None):
        return self._find(string, pos, endpos, "match")
    def fullmatch(self, string, pos=0, endpos=None):
        return self._find(string, pos, endpos, "fullmatch")
    def search(self, string, pos=0, endpos=None):
        return self._find(string, pos, endpos, "search")
    def finditer(self, string, pos=0, endpos=None):
        return self._each(string, pos, endpos, self._find(string, pos, endpos, "search"))
    def _each(self, string, pos, endpos, found):
        while found is not None:
            start, end = found.span()
            following = self._find(string, end, endpos, "search", start == end)
            if following is not None:
                following.pos = found.pos
            yield found
            found = following
    def _all(self, string, pos, endpos):
        out, must = [], False
        while True:
            found = self._find(string, pos, endpos, "search", must)
            if found is None:
                return out
            out.append(found)
            pos = found._marks[1]
            must = found._marks[0] == pos
    def findall(self, string, pos=0, endpos=None):
        out = self._all(string, pos, endpos)
        if not self.groups:
            return [m.group() for m in out]
        if self.groups == 1:
            return [m._text(1, "") for m in out]
        return [m.groups("") for m in out]
    def split(self, string, maxsplit=0):
        out, at, done, must = [], 0, 0, False
        while not maxsplit or done < maxsplit:
            found = self._find(string, at, None, "search", must)
            if found is None:
                break
            start, end = found.span()
            if not out:
                before = 0
            out.append("".join(_characters(string)[before:start]))
            out.extend(found.groups())
            before = at = end
            must = start == end
            done += 1
        if not out:
            self._find(string, 0, None, "match")
            return [string]
        out.append("".join(_characters(string)[before:]))
        return out
    def sub(self, repl, string, count=0):
        return self.subn(repl, string, count)[0]
    def subn(self, repl, string, count=0):
        parts = None
        if not callable(repl):
            if not isinstance(repl, str):
                raise TypeError(f"expected str instance, {type(repl).__name__} found")
            parts = _template(self, repl)
        out, before, at, done, must = [], 0, 0, 0, False
        while not count or done < count:
            found = self._find(string, at, None, "search", must)
            if found is None:
                break
            start, end = found.span()
            out += _characters(string)[before:start]
            out.append(repl(found) if parts is None else found._filled(parts))
            before = at = end
            must = start == end
            done += 1
        if not done:
            self._find(string, 0, None, "match")
            return string, 0
        out += _characters(string)[before:]
        return "".join(out), done
def _bit(name):
    for known, bit in _FLAGS:
        if known == name:
            return bit
    return 0
class Match:
    def __init__(self, pattern, string, chars, pos, endpos, marks):
        self.re, self.string = pattern, string
        self.pos, self.endpos = pos, endpos
        self._chars, self._marks = chars, marks
        last = marks[2 * pattern.groups + 2]
        self.lastindex = None if last < 0 else last
    @property
    def lastgroup(self):
        for name, group in self.re.groupindex.items():
            if group == self.lastindex:
                return name
        return None
    def _number(self, group):
        if isinstance(group, str):
            if group in self.re.groupindex:
                return self.re.groupindex[group]
        elif isinstance(group, int) and 0 <= group <= self.re.groups:
            return int(group)
        raise IndexError("no such group")
    def _text(self, group, default=None):
        start, end = self._marks[2 * group], self._marks[2 * group + 1]
        if start < 0 or end < 0:
            return default
        return "".join(self._chars[start:end])
    def group(self, *groups):
        if len(groups) < 2:
            return self._text(self._number(groups[0]) if groups else 0)
        return tuple([self._text(self._number(g)) for g in groups])
    def __getitem__(self, group):
        return self._text(self._number(group))
    def groups(self, default=None):
        return tuple([self._text(i, default) for i in range(1, self.re.groups + 1)])
    def groupdict(self, default=None):
        return {name: self._text(i, default) for name, i in self.re.groupindex.items()}
    def span(self, group=0):
        group = self._number(group)
        start, end = self._marks[2 * group], self._marks[2 * group + 1]
        return (-1, -1) if start < 0 or end < 0 else (start, end)
    def start(self, group=0):
        return self.span(group)[0]
    def end(self, group=0):
        return self.span(group)[1]
    def _filled(self, parts):
        return "".join([p if isinstance(p, str) else self._text(p, "") for p in parts])
    def expand(self, template):
        return self._filled(_template(self.re, template))
    def __repr__(self):
        return f"<re.Match object; span={self.span()!r}, match={repr(self.group())[:50]}>"
def _template(pattern, text):
    """The text and the numbers of groups a replacement is made of."""
    if "\\" not in text:
        return [text]
    source, out = _Reader(text), []
    def add(group, offset):
        if group > pattern.groups:
            raise source.error(f"invalid group reference {group}", offset)
        out.append(group)
    while source.next is not None:
        this = source.advance()
        if len(this) == 1:
            out.append(this)
            continue
        c = this[1]
        if c == "g":
            if not source.match("<"):
                raise source.error("missing <")
            name = source.until(">", "group name")
            if name.isdecimal() and name.isascii():
                add(int(name), len(name) + 1)
                continue
            source.check_name(name)
            if name not in pattern.groupindex:
                raise IndexError(f"unknown group name {name!r}")
            add(pattern.groupindex[name], len(name) + 1)
        elif c == "0":
            out.append(chr(int((this + source.some(2, "01234567"))[1:], 8) & 255))
        elif c in "123456789":
            if source.among("0123456789"):
                this += source.advance()
                if c in "01234567" and this[2] in "01234567" and source.among("01234567"):
                    out.append(source.octal(this + source.advance()))
                    continue
            add(int(this[1:]), len(this) - 1)
        elif this in _ESCAPED:
            out.append(_ESCAPED[this])
        elif c in _ALPHABET:
            raise source.error("bad escape " + this, len(this))
        else:
            out.append(this)
    return out
def compile(pattern, flags=0):
    flags = _number(flags)
    if isinstance(pattern, Pattern):
        if flags:
            raise ValueError("cannot process flags argument with a compiled pattern")
        return pattern
    if isinstance(pattern, bytes):
        _stop("a pattern of bytes is not lowered on this path")
    if not isinstance(pattern, str):
        raise TypeError("first argument must be string or compiled pattern")
    if flags & 4:
        raise ValueError("cannot use LOCALE flag with a str pattern")
    if flags & 128:
        _stop("re.DEBUG is not lowered on this path")
    found = _cache.get((pattern, flags))
    if found is None:
        found = _cache[(pattern, flags)] = Pattern(pattern, flags)
    return found
def match(pattern, string, flags=0):
    return compile(pattern, flags).match(string)
def fullmatch(pattern, string, flags=0):
    return compile(pattern, flags).fullmatch(string)
def search(pattern, string, flags=0):
    return compile(pattern, flags).search(string)
def findall(pattern, string, flags=0):
    return compile(pattern, flags).findall(string)
def finditer(pattern, string, flags=0):
    return compile(pattern, flags).finditer(string)
def split(pattern, string, maxsplit=0, flags=0):
    return compile(pattern, flags).split(string, maxsplit)
def sub(pattern, repl, string, count=0, flags=0):
    return compile(pattern, flags).sub(repl, string, count)
def subn(pattern, repl, string, count=0, flags=0):
    return compile(pattern, flags).subn(repl, string, count)
def escape(pattern):
    if isinstance(pattern, bytes):
        _stop("a pattern of bytes is not lowered on this path")
    return "".join(["\\" + c if c in "()[]{}?*+-|^$\\.&~# \t\n\r\v\f" else c for c in pattern])
def purge():
    _cache.clear()
'''
