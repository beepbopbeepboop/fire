# `po.R` is a module bound in another module's namespace. The self-built compiler
# carried the resolved name as a box and lowered the module to 0
# (formal/one_source.py's `python_objects.R`).
from module_attr_pkg import po

print(sorted(set(po.R.TABLE)))
