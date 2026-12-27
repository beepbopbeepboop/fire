# A `-> str` function returning a value read from a mixed-type dict.
import _word_str_module as _k


def make(flag: bool):
    d = {'n': 3, 'ok': True, 'list': ['a']}
    if flag:
        d['signature'] = 'int f (void)'
    return d


def main():
    d = make(True)
    s = _k.as_str(d['signature'])
    print(s)
    print(s.replace('f', 'g'), len(s), s + ';')
    t = _k.as_str(d.get('signature'))
    print(t, len(t))


main()
