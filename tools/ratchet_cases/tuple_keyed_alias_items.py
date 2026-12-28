class Work:
    def __init__(self):
        self.alias: dict = {}

    def enqueue(self, key, queue):
        k3 = (key[0], key[1], key[2])
        if k3 not in self.alias:
            self.alias[k3] = None
            queue.append(key)


def main():
    work = Work()
    queue = []
    work.enqueue(('struct', '_ListIter', ('False', 'Int')), queue)
    work.enqueue(('struct', '_ListIter', ('False', 'Int')), queue)
    print(len(queue))
    while queue:
        key = queue.pop(0)
        work.alias[(key[0], key[1], key[2])] = "mangled"
    for (kind, base, args), mangled in work.alias.items():
        print(kind, base, ', '.join(args), mangled)
    print(work.alias.get(('struct', '_ListIter', ('False', 'Int'))))


main()
