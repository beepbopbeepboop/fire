# A `None` passed on through an unannotated `=None` parameter to a `str`
# parameter must still be None there, not the text "0".


def record(info: dict, name: str, original_name: str = None) -> None:
    orig = str(original_name) if original_name is not None else None
    if not orig or orig == name:
        info.pop('original_name', None)
    else:
        info['original_name'] = orig


class Gen:
    def record(self, info, name: str, original_name=None):
        return record(info, name, original_name)


def direct(o: str = None):
    print('direct', o is not None)


def via(o=None):
    direct(o)


def show(info):
    print('original_name' in info, info.get('original_name'))


def main():
    direct(None)
    direct()
    via(None)
    via()
    via('x')
    g = Gen()
    info = {'k': 'v'}
    g.record(info, 'sym', None)
    show(info)
    g.record(info, 'sym')
    show(info)
    g.record(info, 'sym', 'other')
    show(info)
    g.record(info, 'sym', None)
    show(info)


main()
