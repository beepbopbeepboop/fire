#!/usr/bin/env python3
"""Regression test for GIR self-host worklist part 9 part 3: the `_free_params.get()`
pattern must not crash on self-host when processing builtins.

The bug: in `mojo/backend_gimple/module_gen.py`, several call-site loops used:
    pnames = _free_params.get(callee)
    if not pnames:
        continue
    for i, a in enumerate(call.args):
        if i >= len(pnames):  # <-- crashes on self-host for builtins

On the reference path (CPython), `_free_params.get('print')` returns None for a
builtin miss, `if not None` is True, and the loop skips. On the self-hosted
binary, a one-arg `.get()` miss returns the shared None box, which is truthy,
so `if not pnames` is False and the code proceeds to `len(pnames)`. `len()` on
a None box raises TypeError in the Mojo runtime (`mojo_len_word` raises for
kind 'n'), crashing compilation before `first_negative` evidence can be
collected if a builtin call is processed first.

The fix: use membership test (`callee in _free_params`) instead of `.get()` +
truthiness, consistent with other fixes in the same file (lines ~13393, ~12828).

This test verifies the fix by checking the source no longer contains the
problematic pattern, and demonstrates the pattern failure with a simulated
self-host dict.
"""
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MODULE_GEN = os.path.join(HERE, 'mojo', 'backend_gimple', 'module_gen.py')


class _TruthyMiss:
    """Simulates the self-host None box: truthy, but len() raises."""
    def __bool__(self):
        return True
    
    def __len__(self):
        raise TypeError("object has no len()")


class _SelfhostSimDict(dict):
    """Dict whose .get() returns a truthy miss object (like self-host None box)."""
    def get(self, key, default=None):
        # Simulate self-host: one-arg .get() miss returns truthy box
        if key not in self:
            return _TruthyMiss()
        return super().get(key, default)


class FreeParamsGetPattern(unittest.TestCase):
    def test_old_pattern_crashes_on_truthy_miss(self):
        """The old `.get()` + `if not` + `len()` pattern crashes on self-host."""
        free_params = _SelfhostSimDict({'first_negative': ['items']})
        
        # Simulate processing a builtin call (miss)
        callee = 'print'
        args = ['hello']  # one arg
        
        # Old pattern:
        pnames = free_params.get(callee)
        # On self-host sim, pnames is _TruthyMiss (truthy), so this is False:
        self.assertFalse(not pnames, "truthy miss should make 'not pnames' False")
        
        # This would crash on self-host (len on box):
        with self.assertRaises(TypeError):
            for i, a in enumerate(args):
                if i >= len(pnames):
                    break

    def test_new_pattern_skips_builtin_correctly(self):
        """The new membership pattern correctly skips builtins."""
        free_params = _SelfhostSimDict({'first_negative': ['items']})
        
        callee = 'print'
        # New pattern: membership test first
        if callee not in free_params:
            # Correctly skips, no len() call on miss
            skipped = True
        else:
            skipped = False
            pnames = free_params[callee]
        
        self.assertTrue(skipped, "builtin should be skipped via membership")

    def test_source_no_longer_has_get_pattern(self):
        """Verify module_gen.py no longer uses `.get()` + `if not` for _free_params."""
        with open(MODULE_GEN, encoding='utf-8') as f:
            src = f.read()
        
        # The bad pattern: pnames = _free_params.get(...) followed by if not pnames:
        # We check for the specific lines that were fixed.
        # Pattern: _free_params.get( followed by optional whitespace/newlines and if not
        bad_pattern = re.compile(
            r'_free_params\.get\([^)]+\)\s*\n\s*if not \w+pnames',
            re.MULTILINE
        )
        matches = bad_pattern.findall(src)
        self.assertEqual(
            len(matches), 0,
            f"Found {len(matches)} instances of the bad .get() pattern in module_gen.py; "
            "they should use membership tests instead. Matches: {matches}")
        
        # Verify the good pattern exists (membership tests)
        good_pattern = re.compile(r'if \w+ not in _free_params:', re.MULTILINE)
        good_matches = good_pattern.findall(src)
        self.assertGreaterEqual(
            len(good_matches), 4,
            f"Expected at least 4 membership tests for _free_params, found {len(good_matches)}")


if __name__ == '__main__':
    unittest.main()
