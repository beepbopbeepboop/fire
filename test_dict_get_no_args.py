#!/usr/bin/env python3
"""Regression test: _infer_param_types should not infer dict for b.get() without args"""

import os
import sys

# Root directory of the project
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from fire_compiler import Parser, py_tokenize, FunctionDef


def test_dict_get_no_args_bug():
    """Test that b.get() without args does not infer b as MojoDict *"""
    
    # Source to test
    src = '''
def val(b):
    return b.get()
'''
    
    # Parse the source
    parser = Parser(py_tokenize(src))
    mod = parser.parse_module()
    
    # Find the function
    funcs = [n for n in mod if isinstance(n, FunctionDef)]
    assert len(funcs) == 1, f"Expected 1 function, got {len(funcs)}"
    func = funcs[0]
    
    # Build a minimal gen stub that _infer_param_types needs
    class GenStub:
        _current_filename = 'mid.py'
        struct_field_types = {}
        func_return_types = {}
        _param_usage_scan_cache = {}
        _inferred_param_types = {}
        _local_cname_map = None
        _type_aliases = None
        _materialize_generic_struct_mentions = None
        _c_kw_struct_renames = {}
        _func_param_names = {}
        _KNOWN_SIGS = {}
        do_imports = False
        link_imports = False
        _iter_list_guess = {}
        _callsite_tagged_params = {}
    
    gen = GenStub()
    
    # Import the function we want to test
    from mojo.middle.infra_infer import _infer_param_types
    
    # Test before fix (this should demonstrate the bug)
    inferred = _infer_param_types(gen, func, owner_struct=None)
    b_type = inferred.get('b')
    
    # This assertion would fail if the bug still existed:
    # b should NOT be inferred as 'MojoDict *' when b.get() has no args
    if b_type == 'MojoDict *':
        print("BUG STILL PRESENT: b inferred as MojoDict *")
        return False
    else:
        print("FIXED: b not inferred as MojoDict *")
        return True


if __name__ == '__main__':
    success = test_dict_get_no_args_bug()
    sys.exit(0 if success else 1)