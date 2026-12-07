import sqlite3

fn main():
    var db = sqlite3.sqlite3_open(":memory:")
    var rows = sqlite3.sqlite3_query_all(db, "SELECT 1")
    sqlite3.sqlite3_close(db)