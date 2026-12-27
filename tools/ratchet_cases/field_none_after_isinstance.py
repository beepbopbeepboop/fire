# A dataclass field that holds None, read through an isinstance-narrowed
# unannotated parameter: `is None` / `is not None` must see the stored None.
from dataclasses import dataclass


@dataclass
class IdentExpr:
    name: str


@dataclass
class AssignStmt:
    target: object
    value: object


@dataclass
class VarDecl:
    name: str
    type_ann: object
    value: object


def class_field_decl(field):
    if isinstance(field, AssignStmt) and isinstance(field.target, IdentExpr):
        return field.target.name, field.value
    if isinstance(field, VarDecl) and field.name and field.value is not None:
        return field.name, field.value
    if isinstance(field, VarDecl) and field.name and field.value is None:
        return field.name, None
    return None


def kind(field):
    if isinstance(field, VarDecl) and field.value is not None:
        return "valued"
    if isinstance(field, VarDecl) and field.value is None:
        return "bare"
    return "other"


def parse(text):
    value = None
    if text.endswith("!"):
        value = IdentExpr(text)
    return VarDecl(name=text, type_ann="Int", value=value)


def main():
    fields = [parse("x"), parse("y!"), VarDecl("z", "Int", None),
              AssignStmt(IdentExpr("a"), 3)]
    for f in fields:
        r = class_field_decl(f)
        if r is None:
            print("none", kind(f))
        else:
            print(r[0], r[1] is None, kind(f))


main()
