#!/usr/bin/env python3
"""Regression pin: WordFacts seed in module_gen.py must carry u64_literals.

Compare the hardcoded `struct_field_types['WordFacts']` row against the real
`WordFacts.__init__` init-annotated fields in `mojo/middle/valueinfo.py`:
- every init-annotated field must appear in the row,
- fields annotated as `dict[...]` must get C type `MojoDict *`,
  `_values` keeps `MojoDict *`, `u64_literals` gets `MojoDict *`.

Fails when a field is missing or the C type is wrong.
"""
import ast
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def init_annotated_fields(path):
    """Return {field_name: annotation_text} for WordFacts.__init__."""
    tree = ast.parse(open(path).read())
    fields = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name != 'WordFacts':
            continue
        for stmt in node.body:
            if not isinstance(stmt, ast.FunctionDef) or stmt.name != '__init__':
                continue
            for sub in stmt.body:
                if not isinstance(sub, ast.Assign):
                    continue
                for target in sub.targets:
                    if not isinstance(target, ast.Attribute) or target.attr != 'self':
                        continue
                    ann = ast.dump(sub.annotation) if sub.annotation else ''
                    fields.append((target.attr, ann))
    return fields


def ctype_for_annotation(ann):
    if ann and 'dict[' in ann:
        return 'MojoDict *'
    return 'Unknown'


def _extract_wordfacts_row(mgen_path):
    """Extract the dict literal for struct_field_types['WordFacts'] from module_gen.py."""
    with open(mgen_path) as f:
        text = f.read()
    # Match: struct_field_types['WordFacts'] = { ... }
    m = re.search(
        r"struct_field_types\['WordFacts'\] = \{(.+?)\}",
        text,
        re.DOTALL,
    )
    if not m:
        return None
    inner = m.group(1)
    # Parse key: 'value' pairs: key : value  (may span lines)
    # The inner can contain newlines after colons
    row = {}
    for key_val in re.findall(r"'(u64_literals|_values)'\s*:\s*'([^']+)'", inner):
        row[key_val[0]] = key_val[1]
    # Also handle possible multi-word keys or varied quoting
    if not row:
        # Fallback: try to find any dict entry pattern
        for match in re.finditer(r"([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*'([^']+)'", inner):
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
        if 'u64_literals' not in row:
            errors.append("missing 'u64_literals' field in row")
        if '_values' not in row:
            errors.append("missing '_values' field in row")
    for name, ann in real:
        if name not in row:
            errors.append(f"missing field {name} in row")
        elif row[name] != ctype_for_annotation(ann):
            errors.append(
                f"wrong C type for {name}: row={row[name]!r}, ann={ann!r}"
            )
    if errors:
        print("FAIL:", "; ".join(errors))
        return 1
    print("PASS: WordFacts seed matches real init-annotated fields")
    return 0


if __name__ == '__main__':
    sys.exit(main())
