"""A `None` returned by a method of a class the calling module never imports
must still answer `is None` -- the self-hosted compiler padded a generator
method call's arguments without end over this."""
from _none_box_method_owner import Owner
from _none_box_method_user import lower

lower(Owner(), {'base': 'x'}, [1])
lower(Owner(), {'star_slot': 2}, [1])
lower(Owner(), {'star_slot': 2}, [7])
