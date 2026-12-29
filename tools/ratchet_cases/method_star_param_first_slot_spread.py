# A spread into a method whose `*args` is its first parameter after `self`:
# the star's recorded index is 0, which must not read as "no star".
class Collector:
    def text(self, *nodes) -> None:
        print(len(nodes), list(nodes))

    def go(self, args, kwargs):
        self.text(*args)
        self.text(*args, *[v for _k, v in kwargs])


Collector().go([1, 2], [("a", 3)])
