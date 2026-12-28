# Helper for module_value_is_object.py (a leading underscore marks a helper
# module that a case imports). Any module with a function will do; the case
# passes the MODULE itself as a value.
def double_it(x):
    return x * 2