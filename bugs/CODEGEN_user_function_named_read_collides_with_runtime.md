# A user `def read()` fails to build: `conflicting types for 'mojo_read'`

Found 2026-12-23, present on master at `2f217eb0a`.

```python
def read():
    print("r")

read()
```

`fire.py build` fails: the function is emitted as `mojo_read`, which the runtime header
already declares. Next step: find where a user function name is prefixed `mojo_`
(`_safe_name`) and either use a prefix the runtime does not own or check the runtime's names.
