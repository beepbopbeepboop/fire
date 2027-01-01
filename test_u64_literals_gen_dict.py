import inspect
import unittest


class TestU64LiteralsNotOnWordFactsStruct(unittest.TestCase):
    """The u64 literal temp->spelling map must not live on WordFacts.

    WordFacts is compiled to a C struct during self-host (mojoc). A new
    field on it is not reliably registered by the struct-field passes, so
    the generated C referenced a non-existent member
    ('WordFacts has no member named u64_literals') and broke the mojoc
    gate. The map belongs on gen as a plain per-function dict, not on a
    struct-compiled class.
    """

    def test_wordfacts_has_no_u64_literals_field(self):
        from mojo.middle.valueinfo import WordFacts

        wf = WordFacts()
        self.assertFalse(
            hasattr(wf, 'u64_literals'),
            "WordFacts.u64_literals breaks self-host struct layout; "
            "store the map on gen._u64_literals instead")

    def test_reset_func_initializes_gen_u64_literals(self):
        # _reset_func sets up per-function state on gen. It must create the
        # u64 literal map on gen (not on WordFacts) so the codegen can record
        # and look up wide-uint64 literal spellings.
        from mojo.backend_gimple.emit_infra import _reset_func

        src = inspect.getsource(_reset_func)
        self.assertIn("gen._u64_literals = {}", src)
        self.assertNotIn("u64_literals", inspect.getsource(
            __import__('mojo.middle.valueinfo', fromlist=['WordFacts']).WordFacts.__init__))

    def test_codegen_uses_gen_u64_literals_not_wordfacts(self):
        # The emit sites must read/write the map on gen, not on gen._words.
        from mojo.backend_gimple import emit_exprs, emit_resolve

        self.assertIn("_u64_literals", inspect.getsource(emit_exprs._lower_IntLiteral))
        self.assertNotIn("_words.u64_literals", inspect.getsource(emit_exprs._lower_IntLiteral))
        self.assertIn("_u64_literals", inspect.getsource(emit_resolve._cast_into))
        self.assertNotIn("_words.u64_literals", inspect.getsource(emit_resolve._cast_into))


if __name__ == '__main__':
    unittest.main()
