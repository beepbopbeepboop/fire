import sqlite3

fn main():
    var db = sqlite3.sqlite3_open(":memory:")
    var rows = sqlite3.sqlite3_query_all(db, "SELECT 1 AS x")
    var n = sqlite3.sqlite3_row_count(rows)
    print(n)
    sqlite3.sqlite3_close(db)