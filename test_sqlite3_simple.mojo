import sqlite3

fn main():
    # `print`, not `mojo_print`: the latter is the raw runtime sink declared
    # `void mojo_print(char *str)` (runtime/fire_runtime.h:859) and takes a C
    # string, so handing it the int64 row count dereferenced an integer as a
    # pointer and segfaulted after the link was fixed. `print` is the language
    # builtin, which the codegen formats through to a string first.
    var db = sqlite3.sqlite3_open(":memory:")
    if db == 0:
        print("FAIL: open")
        return
    var rc = sqlite3.sqlite3_exec(db, "CREATE TABLE t (id INT, name TEXT)", 0, 0, 0)
    if rc != 0:
        print(sqlite3.sqlite3_errmsg(db))
        return
    rc = sqlite3.sqlite3_exec(db, "INSERT INTO t VALUES (1, 'a'), (2, 'b')", 0, 0, 0)
    if rc != 0:
        print(sqlite3.sqlite3_errmsg(db))
        return
    var rows = sqlite3.sqlite3_query_all(db, "SELECT * FROM t ORDER BY id")
    var n = sqlite3.sqlite3_row_count(rows)
    print(n)
    sqlite3.sqlite3_close(db)