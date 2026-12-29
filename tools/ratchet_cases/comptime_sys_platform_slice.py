import sys

if sys.platform[:3] == 'win':
    print('windows')
if sys.platform[:3] == 'dar':
    print('darwin')
if sys.platform[0:2] == 'li':
    print('linux')
