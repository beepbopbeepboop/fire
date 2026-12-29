# A tuple slot read back into a name an earlier statement bound to a str is a
# boxed word, not a `char *`: `'G.' + fn` must spell the string in the box.
# The self-built compiler recorded its field annotations under `G.\x01` so.


def run(out: dict, targets: list, memo: list):
    for fn, av in memo:
        out['R.' + fn] = av
    hits: list = []
    for t in targets:
        fn = t
        hits.append((fn, 'list[str]'))
    for fn, av in hits:
        out['G.' + fn] = av


d: dict[str, str] = {}
run(d, ['mg'], [])
for k in d:
    print(k)
    print(d[k])
