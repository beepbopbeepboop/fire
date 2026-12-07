import sqlite3

fn main():
    var db = sqlite3.sqlite3_open(":memory:")
    if db == 0:
        print("FAIL: could not open database")
        return
    var rc = sqlite3.sqlite3_exec(db, "CREATE TABLE IF NOT EXISTS t (id INT, name TEXT)", 0, 0, 0)
    if rc != 0:
        print(sqlite3.sqlite3_errmsg(db))
        sqlite3.sqlite3_close(db)
        return
    rc = sqlite3.sqlite3_exec(db, "INSERT INTO t VALUES (1, 'hello'), (2, 'world')", 0, 0, 0)
    if rc != 0:
        print(sqlite3.sqlite3_errmsg(db))
        sqlite3.sqlite3_close(db)
        return
    var rows = sqlite3.sqlite3_query_all(db, "SELECT * FROM t")
    var n = sqlite3.sqlite3_row_count(rows)
    print("rows:")
    var i = 0
    while i < n:
        var row = sqlite3.sqlite3_row_get(rows, i)
        var id = sqlite3.sqlite3_col_get(row, 0)
        var name = sqlite3.sqlite3_col_get_text(row, 1)
        print(id)
        print(name)
        i = i + 1
    sqlite3.sqlite3_close(db)