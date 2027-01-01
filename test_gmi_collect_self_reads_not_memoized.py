import unittest

from mojo.backend_gimple.module_gen import _gmi_collect_self_reads
import fire_compiler as ast


class TestGmiCollectSelfReadsNotMemoized(unittest.TestCase):
    def test_rescan_sees_field_added_after_first_scan(self):
        # Regression for gate-mojoc: the self-reads pass memoized its answer
        # keyed on id(body). A body is mutated in place between passes (fields
        # added), so the cached read list dropped fields from the emitted
        # struct and broke the self-hosted build.
        body = [ast.ExprStmt(value=ast.MemberExpr(
            obj=ast.IdentExpr(name='self'), member='x'))]
        found = {}
        _gmi_collect_self_reads(set(), body, found)
        self.assertIn('x', found)

        # Mutate the same body object in place: add a read of self.y.
        body.append(ast.ExprStmt(value=ast.MemberExpr(
            obj=ast.IdentExpr(name='self'), member='y')))
        found2 = {}
        _gmi_collect_self_reads(set(), body, found2)
        self.assertIn('x', found2)
        self.assertIn('y', found2,
                      'stale memo dropped a field added after the first scan')


if __name__ == '__main__':
    unittest.main()
