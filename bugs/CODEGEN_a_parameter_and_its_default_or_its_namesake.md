# CODEGEN: two silent wrong answers about the kind of a parameter

Both measured 2026-12-24, both older than that day's change to
`_default_literal_param_ctype`, and both in the gimple backend.

1. A container default and a body that binds a string:

       def g(r=()):
           r = "a"
           return r
       print(g())        # CPython a; the compiled program crashes in mojo_repr_boxed

   `_default_literal_param_ctype` (`mojo/middle/funcs_shared.py`) keeps the word
   for a body that binds another kind of CONTAINER
   (`infra_infer._rebound_to_other_container`); a scalar is not asked about.
   Next step: let it ask `_param_value_binding_kind` of each binding, and make the
   parameter a box (`boxed_param_names`), since a string and a container in one
   word need a tag.

2. A function and a method of one name:

       def names(stmt, roots):
           roots = set(roots or ())
           return stmt in roots, len(roots)
       class C:
           def names(self, stmt, roots):
               roots = set(roots or ())
               return stmt in roots, len(roots)
       print(names("a", ("a",)), C().names(1, (1, 2)))   # the last is (False, 2), CPython (True, 2)

   Alone, the method is right. Next step: find the table that is keyed by the
   bare name (the string argument of the function is the suspect) and key it by
   the symbol.

Quick tests: add the two programs to `tools/ratchet_cases/` and run
`python3 tools/ratchet.py cases`.
