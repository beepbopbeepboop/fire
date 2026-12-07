import sqlite3

fn main():
    var db = sqlite3.sqlite3_open(":memory:")
    sqlite3.sqlite3_close(db)