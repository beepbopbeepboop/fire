# Strings taken out of a split() that only the loop holds must survive the loop
# when the body keeps them: the list may not free them with itself.
def kept(text):
    out = []
    for line in text.split('\n'):
        if line:
            out.append(line)
    return out


def last(text):
    for word in text.split(' '):
        pass
    return word


def numbered(text):
    out = []
    for i, word in enumerate(text.split(' ')):
        out.append(word)
    return out


def paired(left, right):
    out = {}
    for a, b in zip(left.split(' '), right.split(' ')):
        out[a] = b
    return out


def stripped(text):
    out = []
    for word in text.split(','):
        out.append(word.strip())
    return out


def churn():
    for i in range(200):
        ('x' * 20 + str(i)).split('x')


def main():
    for i in range(3):
        k = kept('alpha = 1\n\nbeta = 2\ngamma = %d' % i)
        w = last('one two three%d' % i)
        n = numbered('red green blue%d' % i)
        p = paired('k1 k2%d' % i, 'v1 v2%d' % i)
        s = stripped(' a%d , b , c ' % i)
        churn()
        print(k, w, n, p, s)


main()
