import gimple_codegen


def test_function_body_module_alias_import_visible_in_lifted_lambda():
    # Regression: a function-body `import M as A` used only inside a nested
    # lambda was invisible in the lifted closure body (closure emitted before the
    # enclosing function body ran, alias not captured/seeded), so `A.func(...)`
    # lowered with an undeclared receiver and a bare/unqualified call.
    # (CODEGEN_selfhost_link_two_unqualified_calls, _conforms_to path)
    src = r'''
def outer():
    import some_mod as _m
    f = lambda x, y: _m.do_thing(x, y)
    return f

def main():
    pass
'''
    c = gimple_codegen.compile_to_gimple(src, filename='closure_mod_alias.mojo')
    assert 'ct param or undeclared: _m' not in c
    assert 'module marker: _m' in c
    # Must not degrade to a bare unqualified call to do_thing.
    assert 'do_thing (x, y)' not in c.replace('some_mod', '')  # no bare call
