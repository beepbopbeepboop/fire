import _getattr_module_class_helper as helper

Leaf = getattr(helper, 'Leaf', None)

print(Leaf is None, isinstance(helper.Leaf(1), Leaf))
