# The unused-weak-stub filter of module_gen, as compiled code must answer it.

_IDENT_CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_'
_PART_SEP: str = '\x00'


def _names_identifier(text: str, name: str) -> bool:
    """`re.search(r'(?<![A-Za-z0-9_])' + name + r'(?![A-Za-z0-9_])', text)` without a regex:
    `str.find` for the candidates and an explicit identifier-boundary test on each. The regex
    form tested a character class at every position of every part of every module, and the
    compiled regex engine spent over twenty minutes of a `--dump-full ../fire.py` in it."""
    n: int = len(name)
    tlen: int = len(text)
    at: int = text.find(name)
    while at >= 0:
        before_ok: bool = True
        if at > 0 and text[at - 1:at] in _IDENT_CHARS:
            before_ok = False
        after_ok: bool = True
        if before_ok and at + n < tlen and text[at + n:at + n + 1] in _IDENT_CHARS:
            after_ok = False
        if before_ok and after_ok:
            return True
        at = text.find(name, at + 1)
    return False


def _inside_literal_or_comment(text: str, at: int) -> bool:
    """Whether offset `at` of generated C sits in a string or char literal, or
    in a comment opened on the same line. A literal never spans lines there; a
    comment that does answers False, which keeps a stub."""
    i: int = text.rfind('\n', 0, at) + 1
    quote: str = ''
    while i < at:
        ch: str = text[i:i + 1]
        if quote != '':
            if ch == '\\':
                i = i + 1
            elif ch == quote:
                quote = ''
        elif ch == '"' or ch == "'":
            quote = ch
        elif ch == '/' and text[i + 1:i + 2] == '/':
            return True
        elif ch == '/' and text[i + 1:i + 2] == '*':
            end: int = text.find('*/', i + 2)
            if end < 0:
                return False
            if end >= at:
                return True
            i = end + 1
        i = i + 1
    return quote != ''


def _is_member_or_declarator(text: str, at: int, n: int) -> bool:
    """Whether the identifier at `at` names a struct member (`x->op`, `x.op`)
    or is the name being declared by `<type> name;` -- neither refers to a
    function of that name."""
    if text[at - 2:at] == '->' or text[at - 1:at] == '.':
        return True
    if text[at + n:at + n + 1] != ';':
        return False
    head: str = text[text.rfind('\n', 0, at) + 1:at].strip()
    if head == '' or head.startswith('return') or head.startswith('goto'):
        return False
    if '=' in head or '(' in head:
        return False
    return head[len(head) - 1:] == '*' or head[len(head) - 1:] in _IDENT_CHARS


def _is_shadowed_by_local(text: str, at: int, name: str) -> bool:
    """Whether the function holding offset `at` declares a local or parameter
    `name`, so a mention there that is not a call means the variable."""
    start: int = text.rfind('\n}', 0, at)
    region: str = text[start + 1:at + len(name) + 1]
    for prefix in ('* ', 'int64_t ', 'int ', 'double ', '_Bool ', 'char '):
        for suffix in (';', ',', ')'):
            if region.find(prefix + name + suffix) >= 0:
                return True
    return False


def _calls_identifier(text: str, name: str) -> bool:
    """`_names_identifier`, counting only occurrences in CODE. The compiler's own
    tables spell builtin names in string literals, which kept sixty weak stubs
    nothing calls in its self-build.

    `text` has its `/* */` comments already blanked (`_strip_c_comments`), and
    every check below looks no further back than the enclosing function: one that
    searched back over the whole text ran for over two hours of a self-compile."""
    n: int = len(name)
    tlen: int = len(text)
    at: int = text.find(name)
    while at >= 0:
        before_ok: bool = not (at > 0 and text[at - 1:at] in _IDENT_CHARS)
        after_ok: bool = not (at + n < tlen and text[at + n:at + n + 1] in _IDENT_CHARS)
        if (before_ok and after_ok and not _inside_literal_or_comment(text, at)
                and not _is_member_or_declarator(text, at, n)):
            if (text[at + n:at + n + 2].lstrip()[:1] == '('
                    or not _is_shadowed_by_local(text, at, name)):
                return True
        at = text.find(name, at + 1)
    return False


def _weak_unavailable_stub_name(part: str):
    """The name a weak 'unavailable in compiled mode' definition answers to, or None.

    `_gmh_guarded_stub` (the utility table) and the unknown-name path both
    emit `__attribute__((weak)) <ret> NAME (...) { mojo_print ((char *)"NAME:
    unavailable in compiled mode"); ... }`. The message and the defined
    function must name the same symbol; a part where they differ (an imported
    stub spelled through a mangled `safe` name) is not claimed, so it is kept.
    """
    # A part is droppable only when the stub is ALL of it. A part can be a whole
    # imported module's C, which holds such a stub among its own definitions;
    # claiming it dropped the module (the self-build emitted 5 files of 101).
    # Plain string work, no regex: this has to answer the same compiled.
    code: str = ''
    count: int = 0
    for line in part.split('\n'):
        stripped: str = line.strip()
        if len(stripped) > 0 and not stripped.startswith('#'):
            code = stripped
            count += 1
    if count != 1 or '__attribute__((weak))' not in code:
        return None
    halves: list[str] = code.split('(char *)"')
    if len(halves) != 2 or ': unavailable in compiled mode' not in halves[1]:
        return None
    message: str = halves[1].split(': unavailable in compiled mode')[0]
    head: str = code.split('{')[0].replace('__attribute__((weak))', ' ')
    words: list[str] = head.split('(')[0].split()
    if len(words) == 0:
        return None
    defined: str = words[len(words) - 1].lstrip('*')
    if defined != message:
        return None
    return message


def _strip_c_comments_by_part(parts: list[str]) -> list[str]:
    """`parts` with every `/* ... */` comment body blanked, one entry per part.

    The reference scan below asks whether a stub name occurs as an identifier in
    the module's text. The codegen's own `/* ... */` comments are prose that
    names things (`List[T].extend`), and a comment is not a reference: a stub
    kept because of one costs bytes for nothing. A comment can span parts (the
    parts are fragments of the emitted text, and a comment's `/*` and `*/` may
    fall in different ones), so the stripping runs over the parts joined by a
    separator no C source contains. Blanking a comment keeps the separators it
    held, so the split returns exactly one entry per part. A `/*` inside a
    `"..."` or `'...'` literal is not a comment opener and is left alone. An
    unterminated comment keeps the rest of the text, which errs toward keeping
    a stub.
    """
    joined: str = _strip_c_comments(_PART_SEP.join(parts))
    return joined.split(_PART_SEP)


def _strip_c_comments(text: str) -> str:
    """The joined-text worker of `_strip_c_comments_by_part`: `text` with every
    `/* ... */` comment body blanked. A comment body keeps its separators."""
    if text.find('/*') < 0:
        return text
    out: list[str] = []
    n: int = len(text)
    i: int = 0
    # Each candidate position is recomputed only when the scan has passed it,
    # so a far-away quote or comment is not searched again per token.
    nq: int = text.find('"')
    ns: int = text.find("'")
    nc: int = text.find('/*')
    while True:
        if nq >= 0 and nq < i:
            nq = text.find('"', i)
        if ns >= 0 and ns < i:
            ns = text.find("'", i)
        if nc >= 0 and nc < i:
            nc = text.find('/*', i)
        nxt: int = -1
        for cand in (nq, ns, nc):
            if cand >= 0 and (nxt < 0 or cand < nxt):
                nxt = cand
        if nxt < 0:
            out.append(text[i:])
            break
        if nxt == nc:
            end: int = text.find('*/', nc + 2)
            if end < 0:
                out.append(text[i:])
                break
            out.append(text[i:nc])
            out.append(' ')
            out.append(_PART_SEP * text[nc:end + 2].count(_PART_SEP))
            i = end + 2
        else:
            quote: str = text[nxt]
            j: int = nxt + 1
            while j < n and text[j] != quote:
                if text[j] == '\\':
                    j = j + 1
                j = j + 1
            out.append(text[i:j + 1])
            i = j + 1
        if i >= n:
            break
    return ''.join(out)


def main():
    text = ('/* calls hash() */\n'
            'static char * t[] = {"next", "hash"};\n'
            'int64_t f (void)\n{\n  int64_t next;\n  next = x->hash;\n  return next;\n}\n'
            'int g (void)\n{\n  char c = \'"\';\n  return open (c);\n}\n')
    for name in ['hash', 'next', 'open', 'getuid']:
        print(name, _calls_identifier(_strip_c_comments(text), name))
    stub = ('#ifndef X\n__attribute__((weak)) int64_t hash(...) { mojo_print ((char *)'
            '"hash: unavailable in compiled mode"); return (int64_t)0; }\n#endif\n')
    print(_weak_unavailable_stub_name(stub))
    print(_strip_c_comments_by_part(['a /* b', 'c */ d', '"/*" e']))


main()
