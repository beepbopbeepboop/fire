# The pass that drops unreferenced extern declaration blocks, run as compiled code.
import re

def _drop_unreferenced_extern_decls(text: str) -> str:
    """Drop extern function declaration blocks whose declared symbol is never
    referenced outside those declarations.

    The codegen emits per-symbol extern stubs/forwards in guarded blocks (e.g.
    `#ifndef SYM` / `extern ... SYM ...;` / `#endif`, and the
    `_MOJO_STUB_<local>` form that declares an imported symbol's mangled name).
    A module-level import that no live code path references (for example the
    bodies of a folded `comptime if` branch) therefore leaves a declaration for
    a symbol the object never needs. In generated C that declaration is a
    spurious reference to the other-target body; removing a declaration whose
    symbol is otherwise unused is semantics-preserving (no caller names it).
    """
    # Split on '\n' and re-join with '\n' (the text ends with one, so the last element
    # is '' and the join restores it): NOT `splitlines(keepends=True)`, whose keyword the
    # self-hosted compiler does not apply -- it dropped every newline, and a stage2
    # `.ci` for any module with an unreferenced extern declaration was one long line.
    lines = text.split('\n')

    def _decl_sym(line: str):
        s = line.strip()
        if not s.startswith('extern '):
            return None
        body = s.split('/*', 1)[0].strip()
        if not body.endswith(';') or '(' not in body:
            return None
        before = body[:body.rfind('(')].strip()
        if not before:
            return None
        name = before.split()[-1].lstrip('*')
        if re.match(r'^[A-Za-z_]\w*$', name):
            return name
        return None

    # Identify guarded extern-decl blocks: (#ifndef, [#define,] extern, #endif).
    blocks = []  # (start, end_exclusive, sym)
    i = 0
    n = len(lines)
    while i < n:
        s = lines[i].lstrip()
        if s.startswith('#ifndef '):
            # 4-line form: ifndef / define / extern / endif
            if i + 3 < n:
                s1 = lines[i + 1].lstrip()
                s2 = lines[i + 2].lstrip()
                s3 = lines[i + 3].lstrip()
                sym = _decl_sym(s2)
                if (s1.startswith('#define ') and sym
                        and s3.startswith('#endif')):
                    blocks.append((i, i + 4, sym))
                    i += 4
                    continue
            # 3-line form: ifndef / extern / endif
            if i + 2 < n:
                s1 = lines[i + 1].lstrip()
                s2 = lines[i + 2].lstrip()
                sym = _decl_sym(s1)
                if sym and s2.startswith('#endif'):
                    blocks.append((i, i + 3, sym))
                    i += 3
                    continue
        i += 1

    if not blocks:
        return text

    # Count symbol occurrences inside their own declaration blocks vs total.
    # The block counts are cheap (2-4 short lines per symbol); the whole-text
    # count is NOT done per symbol. That shape is O(symbols x text), and the
    # whole-closure `--dump-full` of `fire.py` carries tens of thousands of
    # guarded externs over a ~40 MB translation unit, so the per-symbol scan
    # ran for tens of minutes and `bootstrap-stage1-transitive` could not
    # finish (measured 43 min and still inside this loop, all samples in
    # `_sre_SRE_Pattern_findall`). One `\w+` tokenisation answers every
    # symbol's count in a single pass: for a symbol `_decl_sym` has already
    # restricted to `[A-Za-z_]\w*`, `\b<sym>\b` matches exactly the tokens
    # equal to it.
    sym_in_blocks = {}
    for start, end, sym in blocks:
        sym_in_blocks.setdefault(sym, 0)
        for j in range(start, end):
            sym_in_blocks[sym] += len(re.findall(r'\b' + re.escape(sym) + r'\b', lines[j]))

    totals = dict.fromkeys(sym_in_blocks, 0)
    for m in re.finditer(r'\w+', text):
        w = m.group(0)
        if w in totals:
            totals[w] += 1

    drop_syms = set()
    for sym, in_blocks in sym_in_blocks.items():
        if totals[sym] > 0 and totals[sym] == in_blocks:
            drop_syms.add(sym)

    if not drop_syms:
        return text

    drop_idx = set()
    for start, end, sym in blocks:
        if sym in drop_syms:
            for j in range(start, end):
                drop_idx.add(j)
    if not drop_idx:
        return text
    kept_lines = []
    for j in range(n):
        if j not in drop_idx:
            kept_lines.append(lines[j])
    return '\n'.join(kept_lines)



def run():
    text = '\n'.join([
        'typedef int x;',
        '#ifndef _MOJO_STUB_mod__mojo_global_get__UNUSED',
        '#define _MOJO_STUB_mod__mojo_global_get__UNUSED',
        'extern int64_t mod__mojo_global_get__UNUSED (void);',
        '#endif',
        '#ifndef _MOJO_STUB_used',
        '#define _MOJO_STUB_used',
        'extern MojoSet * used (void);',
        '#endif',
        '#ifndef three',
        'extern char * three (int64_t e);  /* from mod */',
        '#endif',
        'int main () { used (); }',
        ''])
    print(_drop_unreferenced_extern_decls(text))

run()
