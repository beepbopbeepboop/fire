#!/usr/bin/env python3
"""Regression pin: WordFacts seed in module_gen.py must match the real class.

Compare the hardcoded `struct_field_types['WordFacts']` row against the real
`WordFacts.__init__` init-annotated fields in `mojo/middle/valueinfo.py`:
- every init-annotated field must appear in the row with the right C type,
- no stale extra field may remain in the row.

Fails when a field is missing, has the wrong C type, or is stale.
"""
import ast
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def init_annotated_fields(path):
    """Return [(field_name, annotation_text)] for self.* fields in WordFacts.__init__."""
    tree = ast.parse(open(path).read())
    fields = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name != 'WordFacts':
            continue
        for stmt in node.body:
            if not isinstance(stmt, ast.FunctionDef) or stmt.name != '__init__':
                continue
            for sub in stmt.body:
                if isinstance(sub, ast.AnnAssign):
                    target = sub.target
                    if (isinstance(target, ast.Attribute)
                            and isinstance(target.value, ast.Name)
                            and target.value.id == 'self'):
                        ann = ast.unparse(sub.annotation) if sub.annotation else ''
                        fields.append((target.attr, ann))
                elif isinstance(sub, ast.Assign):
                    for target in sub.targets:
                        if (isinstance(target, ast.Attribute)
                                and isinstance(target.value, ast.Name)
                                and target.value.id == 'self'):
                            fields.append((target.attr, ''))
    return fields


def ctype_for_annotation(ann):
    if ann and 'dict[' in ann:
        return 'MojoDict *'
    return 'Unknown'


def _extract_wordfacts_row(mgen_path):
    """Extract the dict literal for struct_field_types['WordFacts'] from module_gen.py."""
    with open(mgen_path) as f:
        text = f.read()
    m = re.search(
        r"struct_field_types\['WordFacts'\] = \{(.+?)\}",
        text,
        re.DOTALL,
    )
    if not m:
        return None
    inner = m.group(1)
    row = {}
    for match in re.finditer(r"'([^']+)'\s*:\s*'([^']+)'", inner):
        row[match.group(1)] = match.group(2)
    return row


def main():
    mgen_path = os.path.join(HERE, 'mojo', 'backend_gimple', 'module_gen.py')
    row = _extract_wordfacts_row(mgen_path)

    real = init_annotated_fields(os.path.join(HERE, 'mojo', 'middle', 'valueinfo.py'))
    errors = []
    if row is None:
        errors.append("could not extract WordFacts row from module_gen.py")
    else:
        real_names = {name for name, _ in real}
        for name, ann in real:
            expected = ctype_for_annotation(ann)
            if name not in row:
                errors.append(f"missing field {name} in row")
            elif row[name] != expected:
                errors.append(
                    f"wrong C type for {name}: row={row[name]!r}, ann={ann!r}"
                )
        for name in row:
            if name not in real_names:
                errors.append(f"stale extra field {name} in row (not in WordFacts.__init__)")
    if errors:
        print("FAIL:", "; ".join(errors))
        return 1
    print("PASS: WordFacts seed matches real init-annotated fields")
    return 0


if __name__ == '__main__':
    sys.exit(main())
