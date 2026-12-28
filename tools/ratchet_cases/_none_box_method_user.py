def lower(gen, api, items):
    slot = gen.star_slot(api, items)
    count = slot if slot is not None else 3
    print(count, slot is None, slot is not None, None is slot, slot == None)
