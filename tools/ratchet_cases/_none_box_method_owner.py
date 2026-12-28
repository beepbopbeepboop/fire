def star_slot(api: dict, items: list) -> int | None:
    slot = api.get('star_slot')
    if slot is None:
        return None
    for a in items:
        if a == 7:
            return None
    return slot


class Owner:
    def __init__(self):
        self.x = 0

    def star_slot(self, api: dict, items: list):
        return star_slot(api, items)
