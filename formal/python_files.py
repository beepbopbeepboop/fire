"""`os`, `os.path` and `open` for a program in object words, as the Python
`formal/python_modules.py` has of a module.

A file that is read is read whole when it is opened; what is written goes to
the C library at each call. Where CPython keeps it in a buffer until the file
is closed, a program that reads the file before that stops by name: the two
would not read the same."""

#: An error of the system as the exception it is.
_REFUSED = """
def _refused(number, path):
    text = _error_text(number)
    if number == 1 or number == 13:
        raise PermissionError(number, text, path)
    if number == 2:
        raise FileNotFoundError(number, text, path)
    if number == 17:
        raise FileExistsError(number, text, path)
    if number == 20:
        raise NotADirectoryError(number, text, path)
    if number == 21:
        raise IsADirectoryError(number, text, path)
    _stop("this error of the system: " + text)
"""

#: The functions of `os` and what of `posixpath` asks the system. An error has
#: the number and the text of the C library.
OS = """
sep = "/"
altsep = None
extsep = "."
pathsep = ":"
linesep = "\\n"
curdir = "."
pardir = ".."
name = "posix"
devnull = "/dev/null"
F_OK = 0
X_OK = 1
W_OK = 2
R_OK = 4
def _done(number, path):
    if number:
        _refused(number, path)
def _path(p):
    if not isinstance(p, str):
        _stop("a path that is no string")
    return p
def getcwd():
    return _cwd()
def getenv(key, default=None):
    if not isinstance(key, str):
        raise TypeError(f"str expected, not {type(key).__name__}")
    v = _env(key)
    return default if v is None else v
class _Environment:
    def __getitem__(self, key):
        v = getenv(key)
        if v is None:
            raise KeyError(key)
        return v
    def get(self, key, default=None):
        return getenv(key, default)
    def __contains__(self, key):
        return getenv(key) is not None
    def __setitem__(self, key, value):
        if not isinstance(key, str) or not isinstance(value, str):
            raise TypeError(f"str expected, not {type(value if isinstance(key, str) else key).__name__}")
        _setenv(key, value)
    def setdefault(self, key, default):
        if key not in self:
            self[key] = default
        return self[key]
    def __iter__(self):
        _stop("all of os.environ")
    def __len__(self):
        _stop("all of os.environ")
    def __repr__(self):
        _stop("all of os.environ")
    def keys(self):
        _stop("all of os.environ")
    def values(self):
        _stop("all of os.environ")
    def items(self):
        _stop("all of os.environ")
    def copy(self):
        _stop("all of os.environ")
    def pop(self, key, *default):
        _stop("os.environ.pop")
environ = _Environment()
def getpid():
    return _pid(0)
def getppid():
    return _pid(1)
def access(path, mode):
    return _call("access", _path(path), mode) == 0
def remove(path):
    _done(_call("unlink", _path(path), 0), path)
def unlink(path):
    _done(_call("unlink", _path(path), 0), path)
def rmdir(path):
    _done(_call("rmdir", _path(path), 0), path)
def mkdir(path, mode=511):
    _done(_call("mkdir", _path(path), mode), path)
def rename(src, dst):
    if _path(src) and _path(dst) and _renamed_to(src, dst):
        _stop("an error of rename")
"""

PATH = """
sep = "/"
altsep = None
extsep = "."
pathsep = ":"
curdir = "."
pardir = ".."
def _text(p):
    if not isinstance(p, str):
        _stop("a path that is no string")
    return p
def _mode(path):
    if isinstance(path, str):
        return _status(path, 0)
    _stop("a path that is no string")
def exists(path):
    return _mode(path) >= 0
def lexists(path):
    return _mode(path) >= 0 or _status(path, 2) >= 0
def isfile(path):
    return _mode(path) >= 0 and _mode(path) & 61440 == 32768
def isdir(s):
    return _mode(s) >= 0 and _mode(s) & 61440 == 16384
def islink(path):
    return _status(_text(path), 2) >= 0 and _status(path, 2) & 61440 == 40960
def getsize(filename):
    n = _status(_text(filename), 1)
    if n < 0:
        raise FileNotFoundError(2, "No such file or directory", filename) if n == -2 else _stop("an error of stat")
    return n
def normcase(s):
    return _text(s)
def isabs(s):
    return _text(s).startswith("/")
def join(a, /, *p):
    path = _text(a)
    for b in p:
        if _text(b).startswith("/") or not path:
            path = b
        elif path.endswith("/"):
            path = path + b
        else:
            path = path + "/" + b
    return path
def split(p):
    i = _text(p).rfind("/") + 1
    head, tail = p[:i], p[i:]
    if head and head != "/" * len(head):
        head = head.rstrip("/")
    return head, tail
def basename(p):
    return p[_text(p).rfind("/") + 1:]
def dirname(p):
    return split(p)[0]
def splitdrive(p):
    return "", _text(p)
def splitext(p):
    at = _text(p).rfind("/")
    dot = p.rfind(".")
    if dot > at:
        i = at + 1
        while i < dot:
            if p[i] != ".":
                return p[:dot], p[dot:]
            i = i + 1
    return p, ""
def normpath(path):
    if not _text(path):
        return "."
    root = ""
    if path.startswith("/"):
        root = "//" if path.startswith("//") and not path.startswith("///") else "/"
    parts = []
    for part in path.split("/"):
        if not part or part == ".":
            continue
        if part != ".." or not root and not parts or parts and parts[-1] == "..":
            parts.append(part)
        elif parts:
            parts.pop()
    return root + "/".join(parts) or "."
def abspath(path):
    if not _text(path).startswith("/"):
        path = join(_cwd(), path)
    return normpath(path)
def relpath(path, start="."):
    if not _text(path):
        raise ValueError("no path specified")
    a = [x for x in abspath(start).split("/") if x]
    b = [x for x in abspath(path).split("/") if x]
    i = 0
    while i < len(a) and i < len(b) and a[i] == b[i]:
        i = i + 1
    return "/".join([".."] * (len(a) - i) + b[i:]) or "."
def commonprefix(m):
    if not m:
        return ""
    s1, s2 = min(m), max(m)
    for i, c in enumerate(s1):
        if c != s2[i]:
            return s1[:i]
    return s1
"""

#: The mode of `open` as CPython reads it, and a file as the class it is.
FILES = """
_unwritten = []
def _checked(mode):
    if not isinstance(mode, str):
        raise TypeError(f"open() argument 'mode' must be str, not {type(mode).__name__}")
    for c in mode:
        if c not in "axrwb+t" or mode.count(c) > 1:
            raise ValueError(f"invalid mode: {mode!r}")
    if "t" in mode and "b" in mode:
        raise ValueError("can't have text and binary mode at once")
    kinds = [c for c in mode if c in "axrw"]
    if len(kinds) != 1:
        raise ValueError("must have exactly one of create/read/write/append mode")
    if "+" in mode:
        _stop("a file that is read and written")
    return kinds[0]
def open(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None):
    kind = _checked(mode)
    binary = "b" in mode
    if binary and encoding is not None:
        raise ValueError("binary mode doesn't take an encoding argument")
    if binary and errors is not None:
        raise ValueError("binary mode doesn't take an errors argument")
    if binary and newline is not None:
        raise ValueError("binary mode doesn't take a newline argument")
    if not isinstance(file, str) or buffering != -1 or errors not in (None, "strict") or newline not in (None, "", "\\n") or encoding not in (None, "utf-8", "utf8", "UTF-8", "ascii"):
        _stop("this way to open a file")
    if file in _unwritten:
        _stop("a file that is opened again before it is closed")
    if kind == "r":
        data = _contents(file)
        if isinstance(data, int):
            _refused(data, file)
        if not binary:
            data = data.decode(encoding or "utf-8")
            if newline is None and "\\r" in data:
                data = data.replace("\\r\\n", "\\n").replace("\\r", "\\n")
            elif newline == "" and "\\r" in data:
                _stop("a file with carriage returns and newline=''")
        return _File(file, mode, 0, data, encoding)
    handle = _opened(file, kind)
    if handle < 0:
        _refused(-handle, file)
    _unwritten.append(file)
    return _File(file, mode, handle, None, encoding)
{REFUSED}class _File:
    def __init__(self, name, mode, handle, data, encoding):
        self.name = name
        self.mode = mode
        self.closed = False
        self._handle = handle
        self._binary = "b" in mode
        self._data = data
        self._at = 0
        self._lines = None
        self._encoding = encoding or "utf-8"
    def __repr__(self):
        _stop("the text of a file object")
    def _open(self, reading):
        if self.closed:
            raise ValueError("I/O operation on closed file." if not self._binary or self._data is None else "I/O operation on closed file")
        if reading != (self._data is not None):
            _stop("a file read that is written, or written that is read")
    def _rest(self):
        if self._lines is not None:
            self._data = (b"" if self._binary else "").join(self._lines[self._at:])
            self._lines, self._at = None, 0
        return self._data
    def _split(self):
        if self._lines is None:
            end = b"\\n" if self._binary else "\\n"
            parts = self._data[self._at:].split(end)
            last = parts.pop()
            self._lines = [p + end for p in parts]
            if last:
                self._lines.append(last)
            self._at = 0
    def read(self, size=-1):
        self._open(True)
        self._rest()
        at = self._at
        if size is None or size < 0:
            self._at = len(self._data)
            return self._data[at:]
        out = self._data[at:at + size]
        self._at = at + len(out)
        return out
    def readline(self, size=-1):
        self._open(True)
        if size is not None and size >= 0:
            _stop("readline with a size")
        self._split()
        if self._at >= len(self._lines):
            return b"" if self._binary else ""
        self._at += 1
        return self._lines[self._at - 1]
    def readlines(self, hint=-1):
        self._open(True)
        if hint is not None and hint > 0:
            _stop("readlines with a size")
        self._split()
        at, self._at = self._at, len(self._lines)
        return self._lines[at:]
    def __iter__(self):
        self._open(self._data is not None)
        return self
    def __next__(self):
        line = self.readline()
        if not line:
            raise StopIteration
        return line
    def write(self, text):
        if self._binary:
            if not isinstance(text, bytes):
                raise TypeError(f"a bytes-like object is required, not '{type(text).__name__}'")
            self._open(False)
            _put(self._handle, text)
        else:
            if not isinstance(text, str):
                raise TypeError(f"write() argument must be str, not {type(text).__name__}")
            self._open(False)
            _put(self._handle, text.encode(self._encoding))
        return len(text)
    def writelines(self, lines):
        for line in lines:
            self.write(line)
    def flush(self):
        if self.closed:
            raise ValueError("I/O operation on closed file.")
        if self._data is None and self.name in _unwritten:
            _unwritten.remove(self.name)
    def readable(self):
        self._open(self._data is not None)
        return self._data is not None
    def writable(self):
        self._open(self._data is not None)
        return self._data is None
    def close(self):
        if not self.closed:
            self.closed = True
            if self._data is None:
                _closed(self._handle)
                if self.name in _unwritten:
                    _unwritten.remove(self.name)
    def __enter__(self):
        if self.closed:
            raise ValueError("I/O operation on closed file.")
        return self
    def __exit__(self, kind, value, trace):
        self.close()
"""

#: What `open` is spelled with; a program has the name without an import.
BUILTIN = {"open": ("files", "open")}
SOURCES = {"os": OS + _REFUSED, "posixpath": PATH,
           "files": FILES.replace("{REFUSED}", _REFUSED[1:])}
_STOP = {"_stop": ("file_stop", 1), "_error_text": ("system_error", 1)}
NATIVE = {
    "os": {**_STOP, "_cwd": ("working_directory", 0), "_env": ("environment", 1),
           "_setenv": ("set_environment", 2),
           "_pid": ("process", 1), "_call": ("path_call", 3),
           "_renamed_to": ("path_renamed", 2)},
    "posixpath": {**_STOP, "_cwd": ("working_directory", 0),
                  "_status": ("path_status", 2)},
    "files": {**_STOP, "_contents": ("file_contents", 1),
              "_opened": ("file_opened", 2), "_put": ("file_put", 2),
              "_closed": ("file_closed", 1)},
}

#: `struct stat` of this system: the mode is 16 bits at 4, the size at 96.
RUNTIME = r'''
def P_file_stop(why: Int) -> Int:
    P_die(P_cat(P_text(why), _fire_num_word(" is not lowered on this path")))
    return NONE

def P_errno() -> Int:
    return P_load(external_call["__error", Int](), 0) & 4294967295

def P_system_error(n: Int) -> Int:
    return P_lit(external_call["strerror", Int](P_num(n)))

def P_working_directory() -> Int:
    b: Int = P_bytes(4096)
    if external_call["getcwd", Int](b, 4096) == 0:
        P_die("the working directory has no name")
    return P_lit(b)

def P_environment(w: Int) -> Int:
    s: Int = external_call["getenv", Int](P_text(w))
    if s == 0:
        return NONE
    return P_lit(s)

def P_set_environment(key: Int, value: Int) -> Int:
    if external_call["setenv", Int32](P_text(key), P_text(value), 1) != 0:
        P_die("setenv() of this name is not lowered on this path")
    return NONE

def P_process(parent: Int) -> Int:
    if P_num(parent) == 1:
        return P_int(external_call["getppid", Int32]())
    return P_int(external_call["getpid", Int32]())

def P_path_call(what: Int, path: Int, mode: Int) -> Int:
    s: Int = P_text(path)
    r: Int = 0
    if P_same_text(P_text(what), _fire_num_word("access")):
        r = external_call["access", Int32](s, P_num(mode))
    elif P_same_text(P_text(what), _fire_num_word("unlink")):
        r = external_call["unlink", Int32](s)
    elif P_same_text(P_text(what), _fire_num_word("rmdir")):
        r = external_call["rmdir", Int32](s)
    else:
        r = external_call["mkdir", Int32](s, P_num(mode))
    if r != 0:
        return P_int(P_errno())
    return P_int(0)

def P_path_renamed(a: Int, b: Int) -> Int:
    return P_int(external_call["rename", Int32](P_text(a), P_text(b)))

def P_path_status(path: Int, what: Int) -> Int:
    b: Int = P_bytes(512)
    r: Int = 0
    if P_num(what) == 2:
        r = external_call["lstat", Int32](P_text(path), b)
    else:
        r = external_call["stat", Int32](P_text(path), b)
    if r != 0:
        return P_int(0 - P_errno())
    if P_num(what) == 1:
        return P_int(P_load(b, 12))
    return P_int(P_byte(b, 4) + 256 * P_byte(b, 5))

def P_file_contents(path: Int) -> Int:
    f: Int = external_call["fopen", Int](P_text(path), "r")
    if f == 0:
        return P_int(P_errno())
    if P_num(P_path_status(path, P_int(0))) & 61440 == 16384:
        external_call["fclose", Int32](f)
        return P_int(21)
    size: Int = 65536
    n: Int = 0
    b: Int = P_bytes(size + 1)
    got: Int = external_call["fread", Int](b, 1, size, f)
    while got > 0:
        n = n + got
        if n == size:
            more: Int = P_bytes(2 * size + 1)
            P_copy_bytes(more, 0, b, 0, n)
            b = more
            size = 2 * size
        got = external_call["fread", Int](b + n, 1, size - n, f)
    external_call["fclose", Int32](f)
    v: Int = P_bytes_new(0)
    P_set(v, 1, n)
    return P_set(v, 2, P_set_byte(b, n, 0))

def P_file_opened(path: Int, kind: Int) -> Int:
    how: Int = P_text(kind)
    if P_byte(how, 0) == 120:
        how = _fire_num_word("wx")
    f: Int = external_call["fopen", Int](P_text(path), how)
    if f == 0:
        return P_int(0 - P_errno())
    return P_int(f)

def P_file_put(f: Int, v: Int) -> Int:
    n: Int = P_get(v, 1)
    if external_call["fwrite", Int](P_get(v, 2), 1, n, P_num(f)) != n or external_call["fflush", Int32](P_num(f)) != 0:
        P_die("an error while a file was written")
    return NONE

def P_file_closed(f: Int) -> Int:
    external_call["fclose", Int32](P_num(f))
    return NONE

'''
