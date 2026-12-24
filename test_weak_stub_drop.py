#!/usr/bin/env python3
"""A part that only CONTAINS a weak 'unavailable' stub is never dropped.

`_drop_unreferenced_unimpl_stubs` removes stub definitions nothing names. A part
can be a whole imported module's C holding such a stub among its own
definitions; claiming that part dropped the module, and the self-build emitted
5 of 101 source files (19163 gcc errors on undeclared string literals).
"""
import unittest

from mojo.backend_gimple.module_gen import (_drop_unreferenced_unimpl_stubs,
                                            _gmh_guarded_stub)


class WeakStubDrop(unittest.TestCase):
    def test_a_lone_unreferenced_stub_is_dropped(self):
        stub = _gmh_guarded_stub('iter', 'int64_t iter (int64_t);')
        self.assertEqual(_drop_unreferenced_unimpl_stubs([stub]), [])

    def test_a_referenced_stub_is_kept(self):
        stub = _gmh_guarded_stub('iter', 'int64_t iter (int64_t);')
        parts = [stub, 'void user (void) { iter (0); }']
        self.assertEqual(_drop_unreferenced_unimpl_stubs(parts), parts)

    def test_a_module_holding_a_stub_is_kept(self):
        module = (_gmh_guarded_stub('iter', 'int64_t iter (int64_t);')
                  + '\nvoid module_body (void)\n{\n  return;\n}\n')
        self.assertEqual(_drop_unreferenced_unimpl_stubs([module]), [module])

    def test_a_name_only_in_a_comment_does_not_keep_a_stub(self):
        # A `/* ... */` comment in emitted C is prose, not a reference. The
        # `List` stub below is named only inside one (the codegen's own
        # comments mention `List[T].extend`), so it must be dropped.
        stub = _gmh_guarded_stub('List', 'int64_t List (...);')
        comment = ('void user (void)\n{\n'
                   '  /* broke every build via List[T].extend */\n'
                   '  return;\n}\n')
        self.assertEqual(_drop_unreferenced_unimpl_stubs([stub, comment]),
                         [comment])

    def test_a_comment_split_across_parts_does_not_keep_a_stub(self):
        # Parts are fragments of the emitted text: a comment's `/*` and `*/`
        # can sit in different parts. The prose between them names `List` and
        # is still a comment, so the stub is dropped.
        stub = _gmh_guarded_stub('List', 'int64_t List (...);')
        parts = ['/* broke every build via',
                 'List[T].extend, investigated 2026-07-15 */',
                 'void user (void) { return; }']
        self.assertEqual(_drop_unreferenced_unimpl_stubs([stub] + parts),
                         parts)

    def test_a_name_in_a_string_literal_after_comment_marker_still_keeps(self):
        # A `/*` inside a string literal is not a comment opener: the call
        # after it is real code and must keep the stub.
        stub = _gmh_guarded_stub('List', 'int64_t List (...);')
        user = ('void user (void)\n{\n'
                '  mojo_print ((char *)"/* not a comment"); List (0);\n'
                '  /* a real comment */\n}\n')
        parts = [stub, user]
        self.assertEqual(_drop_unreferenced_unimpl_stubs(parts), parts)


if __name__ == '__main__':
    unittest.main()
