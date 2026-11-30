def main():
    # Test only open/close which use opaque handles
    var db = mojo_sqlite3_open(":memory:")
    if db == 0:
        print("FAIL: open")
        return 1
    print("SUCCESS: opened database")
    mojo_sqlite3_close(db)
    print("SUCCESS: closed database")
    return 0