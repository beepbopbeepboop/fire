"""`json.dumps` and `json.loads` for a program in object words, as the Python
`formal/python_modules.py` has of a module.

The text is what CPython's encoder and decoder make of the same value, the
message and the place of a `JSONDecodeError` too. An encoder or a decoder class
of the program's own (`cls`) and bytes in UTF-16 or UTF-32 stop it by name."""

SOURCE = r'''
_ESCAPES = {'"': '\\"', "\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t", "\f": "\\f", "\b": "\\b"}
_HEX = "0123456789abcdef"
_BACK = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
class JSONDecodeError(ValueError):
    def __init__(self, msg, doc, pos):
        line = doc.count("\n", 0, pos) + 1
        column = pos - doc.rfind("\n", 0, pos)
        super().__init__(f"{msg}: line {line} column {column} (char {pos})")
        self.msg = msg
        self.doc = doc
        self.pos = pos
        self.lineno = line
        self.colno = column
class _Encoder:
    def __init__(self, skipkeys, ensure_ascii, check_circular, allow_nan, indent, separators, default, sort_keys):
        self.skipkeys, self.ensure_ascii = skipkeys, ensure_ascii
        self.check_circular, self.allow_nan = check_circular, allow_nan
        self.indent, self.default, self.sort_keys = indent, default, sort_keys
        self.item, self.colon = (", " if indent is None else ",", ": ") if separators is None else separators
        self.inside, self.depth = [], 0
        self.out = []
    def quoted(self, s):
        out, start = ['"'], 0
        for i, c in enumerate(s):
            if " " <= c <= "~" and c != '"' and c != "\\" or c > "~" and not self.ensure_ascii:
                continue
            out.append(s[start:i])
            start = i + 1
            if c in _ESCAPES:
                out.append(_ESCAPES[c])
                continue
            n = ord(c)
            for unit in (n,) if n < 65536 else (55296 + (n - 65536 >> 10), 56320 + (n - 65536 & 1023)):
                out.append("\\u" + _HEX[unit >> 12] + _HEX[unit >> 8 & 15] + _HEX[unit >> 4 & 15] + _HEX[unit & 15])
        out.append(s[start:])
        out.append('"')
        return "".join(out)
    def number(self, x):
        if x - x == 0.0:
            return repr(float(x))
        if not self.allow_nan:
            raise ValueError("Out of range float values are not JSON compliant: " + repr(x))
        return "NaN" if x != x else "Infinity" if x > 0.0 else "-Infinity"
    def plain(self, o):
        if isinstance(o, str):
            return self.quoted(o)
        if o is None:
            return "null"
        if o is True:
            return "true"
        if o is False:
            return "false"
        if isinstance(o, int):
            return repr(int(o))
        if isinstance(o, float):
            return self.number(o)
        return None
    def key(self, k):
        if isinstance(k, str):
            return k
        if k is None or isinstance(k, (int, float)):
            return self.plain(k)
        if self.skipkeys:
            return None
        raise TypeError(f"keys must be str, int, float, bool or None, not {type(k).__name__}")
    def enter(self, o):
        if self.check_circular:
            for seen in self.inside:
                if seen is o:
                    raise ValueError("Circular reference detected")
        self.inside.append(o)
    def line(self):
        return "" if self.indent is None else "\n" + self.indent * self.depth
    def put(self, o):
        text = self.plain(o)
        if text is not None:
            self.out.append(text)
        elif isinstance(o, (list, tuple)):
            if not o:
                self.out.append("[]")
                return
            self.enter(o)
            self.depth += 1
            before = "[" + self.line()
            between = self.item + self.line()
            for x in o:
                self.out.append(before)
                before = between
                self.put(x)
            self.inside.pop()
            self.depth -= 1
            self.out.append(self.line() + "]")
        elif isinstance(o, dict):
            if not o:
                self.out.append("{}")
                return
            self.enter(o)
            self.depth += 1
            before = "{" + self.line()
            between = self.item + self.line()
            empty = True
            for k, x in sorted(o.items()) if self.sort_keys else o.items():
                k = self.key(k)
                if k is None:
                    continue
                self.out.append(before + self.quoted(k) + self.colon)
                before, empty = between, False
                self.put(x)
            self.inside.pop()
            self.depth -= 1
            self.out.append("{}" if empty else self.line() + "}")
        else:
            if self.default is None:
                raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")
            self.enter(o)
            self.put(self.default(o))
            self.inside.pop()
def dumps(obj, *, skipkeys=False, ensure_ascii=True, check_circular=True, allow_nan=True, cls=None, indent=None, separators=None, default=None, sort_keys=False):
    if cls is not None:
        _stop("json.dumps with an encoder class is not lowered on this path")
    if indent is not None and not isinstance(indent, str):
        indent = " " * indent
    encoder = _Encoder(skipkeys, ensure_ascii, check_circular, allow_nan, indent, separators, default, sort_keys)
    encoder.put(obj)
    return "".join(encoder.out)
class _Decoder:
    def __init__(self, s, object_hook, parse_float, parse_int, parse_constant, object_pairs_hook):
        self.text, self.s, self.at = s, list(s), 0
        self.size = len(self.s)
        self.object_hook, self.object_pairs_hook = object_hook, object_pairs_hook
        self.parse_float, self.parse_int = parse_float, parse_int
        self.parse_constant = parse_constant
        self.known = {}
    def fail(self, msg, at):
        raise JSONDecodeError(msg, self.text, at)
    def peek(self):
        while self.at < self.size and self.s[self.at] in " \t\n\r":
            self.at += 1
        return self.s[self.at] if self.at < self.size else ""
    def hexadecimal(self, at):
        digits = "".join(self.s[at + 1:at + 5])
        n = 0
        if len(digits) == 4:
            for c in digits.lower():
                if c not in _HEX:
                    n = -1
                    break
                n = n * 16 + _HEX.index(c)
            if n >= 0:
                return n
        self.fail("Invalid \\uXXXX escape", at)
    def string(self):
        s, begin = self.s, self.at
        out, start, i = [], begin + 1, begin + 1
        while True:
            if i >= self.size:
                self.fail("Unterminated string starting at", begin)
            c = s[i]
            if c == '"':
                self.at = i + 1
                if start == begin + 1:
                    return "".join(s[start:i])
                out += s[start:i]
                return "".join(out)
            if c < " ":
                self.fail("Invalid control character at", i)
            if c != "\\":
                i += 1
                continue
            out += s[start:i]
            i += 1
            if i >= self.size:
                self.fail("Unterminated string starting at", begin)
            c = s[i]
            if c != "u":
                if c not in _BACK:
                    self.fail("Invalid \\escape", i - 1)
                out.append(_BACK[c])
                i += 1
            else:
                n = self.hexadecimal(i)
                i += 5
                if 55296 <= n < 56320 and s[i:i + 2] == ["\\", "u"]:
                    low = self.hexadecimal(i + 1)
                    if 56320 <= low < 57344:
                        n = 65536 + (n - 55296 << 10 | low - 56320)
                        i += 6
                out.append(chr(n))
            start = i
    def value(self):
        s, at = self.s, self.at
        c = s[at] if at < self.size else ""
        if c == '"':
            return self.string()
        if c == "{":
            return self.object()
        if c == "[":
            return self.array()
        for text, value in (("null", None), ("true", True), ("false", False)):
            if c == text[0] and self.starts(text):
                self.at = at + len(text)
                return value
        found = self.number()
        if found is not None:
            return found
        for text in ("NaN", "Infinity", "-Infinity"):
            if c == text[0] and self.starts(text):
                self.at = at + len(text)
                return float(text) if self.parse_constant is None else self.parse_constant(text)
        self.fail("Expecting value", at)
    def starts(self, text):
        return "".join(self.s[self.at:self.at + len(text)]) == text
    def one_of(self, letters, i):
        return i < self.size and self.s[i] in letters
    def digits(self, i):
        while i < self.size and "0" <= self.s[i] <= "9":
            i += 1
        return i
    def number(self):
        s, at = self.s, self.at
        i = at + 1 if self.one_of("-", at) else at
        end = i + 1 if self.one_of("0", i) else self.digits(i)
        if end == i:
            return None
        whole = end
        if self.one_of(".", end) and self.digits(end + 1) > end + 1:
            end = self.digits(end + 1)
        if self.one_of("eE", end):
            i = end + 1
            if self.one_of("+-", i):
                i += 1
            if self.digits(i) > i:
                end = self.digits(i)
        self.at = end
        text = "".join(s[at:end])
        if end == whole:
            return int(text) if self.parse_int is None else self.parse_int(text)
        return float(text) if self.parse_float is None else self.parse_float(text)
    def object(self):
        pairs = []
        self.at += 1
        c = self.peek()
        if c == "}":
            self.at += 1
        elif c != '"':
            self.fail("Expecting property name enclosed in double quotes", self.at)
        while c != "}":
            k = self.string()
            k = self.known.setdefault(k, k)
            if self.peek() != ":":
                self.fail("Expecting ':' delimiter", self.at)
            self.at += 1
            self.peek()
            pairs.append((k, self.value()))
            c = self.peek()
            comma = self.at
            if c != "}" and c != ",":
                self.fail("Expecting ',' delimiter", comma)
            self.at += 1
            if c == "," and self.peek() != '"':
                if self.peek() == "}":
                    self.fail("Illegal trailing comma before end of object", comma)
                self.fail("Expecting property name enclosed in double quotes", self.at)
        if self.object_pairs_hook is not None:
            return self.object_pairs_hook(pairs)
        out = dict(pairs)
        return out if self.object_hook is None else self.object_hook(out)
    def array(self):
        out = []
        self.at += 1
        if self.peek() == "]":
            self.at += 1
            return out
        while True:
            out.append(self.value())
            c = self.peek()
            comma = self.at
            if c != "]" and c != ",":
                self.fail("Expecting ',' delimiter", comma)
            self.at += 1
            if c == "]":
                return out
            if self.peek() == "]":
                self.fail("Illegal trailing comma before end of array", comma)
def loads(s, *, cls=None, object_hook=None, parse_float=None, parse_int=None, parse_constant=None, object_pairs_hook=None):
    if cls is not None:
        _stop("json.loads with a decoder class is not lowered on this path")
    if isinstance(s, bytes):
        if 0 in s[:4] or s[:2] in (b"\xff\xfe", b"\xfe\xff"):
            _stop("json.loads of UTF-16 or UTF-32 is not lowered on this path")
        s = (s[3:] if s[:3] == b"\xef\xbb\xbf" else s).decode()
    elif not isinstance(s, str):
        raise TypeError(f"the JSON object must be str, bytes or bytearray, not {type(s).__name__}")
    elif s[:1] == "\ufeff":
        raise JSONDecodeError("Unexpected UTF-8 BOM (decode using utf-8-sig)", s, 0)
    decoder = _Decoder(s, object_hook, parse_float, parse_int, parse_constant, object_pairs_hook)
    decoder.peek()
    out = decoder.value()
    if decoder.peek():
        raise JSONDecodeError("Extra data", s, decoder.at)
    return out
'''
