"""sqlite3 — formal backend compatible SQLite bindings.

Uses formal backend's heap list instead of gimple runtime's MojoList.
"""

from heap import list_alloc, list_len, list_get, list_append, heap_free


ADMITTED_EXIT_STATUS = 125
"""The status an admitted call exits with; `formal/hostmods/subprocess.mojo` says why. 125 is INSIDE 0..255 and no exit code can be outside it, so this is a RESERVED nonzero status and the diagnostic on stdout is the channel that says "refused", not the number."""


def _admitted(what: str) -> int:
    """Refuse to answer, naming the contract that would have to be trusted."""
    printf("sqlite3: %s is an ADMITTED contract on this target\n", what)
    printf("sqlite3: this image does not have a verified SQLite binding\n")
    printf("sqlite3: the answer is not computed, and no pointer here is verified.\n")
    exit(ADMITTED_EXIT_STATUS)
    return 0


# ── SQLite C API bindings ──────────────────────────────────────────────────

@admitted("a connection handle when sqlite3_open reports 0 (SQLITE_OK), and 0 when it reports another status")
def sqlite3_open(filename: String) -> Pointer[UInt8]:
    """Open a SQLite database.

    Returns the connection handle, or 0 when the open failed.  That is the
    answer `runtime/fire_sqlite3.c::mojo_sqlite3_open` produces: it closes the
    handle `sqlite3_open` sets on a failed open and returns NULL.  The C
    function itself answers a status word plus that handle, which the `truth`
    group measures; the value this model answers is the handle-or-0 the shim
    hands back.
    """
    return _admitted("sqlite3_open")


@admitted("0 when the connection closes, and 5 (SQLITE_BUSY) while a prepared statement is unfinalized")
def sqlite3_close(db: Pointer[UInt8]) -> Int:
    """Close a SQLite database."""
    return _admitted("sqlite3_close")


@admitted("0 for SQL that runs, the SQLite error code for SQL that does not, and the message in the errmsg out-parameter on failure")
def sqlite3_exec(
    db: Pointer[UInt8], 
    sql: String, 
    callback: Pointer[UInt8], 
    arg: Pointer[UInt8], 
    errmsg: Pointer[Pointer[UInt8]]
) -> Int:
    """Execute SQL statement(s)."""
    return _admitted("sqlite3_exec")


@admitted("0 and a compiled statement for the first statement of the SQL, with the tail after it")
def sqlite3_prepare_v2(
    db: Pointer[UInt8],
    sql: String,
    n_byte: Int,
    stmt: Pointer[Pointer[UInt8]],
    tail: Pointer[String]
) -> Int:
    """Prepare a SQL statement for execution."""
    return _admitted("sqlite3_prepare_v2")


@admitted("100 (SQLITE_ROW) with a row to read and 101 (SQLITE_DONE) at the end of the rows")
def sqlite3_step(stmt: Pointer[UInt8]) -> Int:
    """Execute a prepared statement."""
    return _admitted("sqlite3_step")


@admitted("0 when the statement made no error, and the most recent step's error code otherwise")
def sqlite3_finalize(stmt: Pointer[UInt8]) -> Int:
    """Finalize a prepared statement."""
    return _admitted("sqlite3_finalize")


@admitted("number of columns in the result set")
def sqlite3_column_count(stmt: Pointer[UInt8]) -> Int:
    """Return number of columns in result set."""
    return _admitted("sqlite3_column_count")


@admitted("text of a result column, as a string")
def sqlite3_column_text(stmt: Pointer[UInt8], col: Int) -> String:
    """Return column value as text (string)."""
    return _admitted("sqlite3_column_text")


@admitted("the low 32 bits of a result column, as an integer")
def sqlite3_column_int(stmt: Pointer[UInt8], col: Int) -> Int:
    """Return column value as 32-bit integer."""
    return _admitted("sqlite3_column_int")


@admitted("the 64-bit integer value of a result column")
def sqlite3_column_int64(stmt: Pointer[UInt8], col: Int) -> Int:
    """Return column value as 64-bit integer."""
    return _admitted("sqlite3_column_int64")


@admitted("the bit pattern of a result column's double, as a 64-bit integer")
def sqlite3_column_double(stmt: Pointer[UInt8], col: Int) -> Int:
    """Return column value as double (returns bit pattern as int64)."""
    return _admitted("sqlite3_column_double")


@admitted("type code of a result column: 1 INTEGER, 2 FLOAT, 3 TEXT, 4 BLOB, 5 NULL")
def sqlite3_column_type(stmt: Pointer[UInt8], col: Int) -> Int:
    """Return column type (SQLITE_INTEGER, SQLITE_FLOAT, SQLITE_TEXT, SQLITE_BLOB, SQLITE_NULL)."""
    return _admitted("sqlite3_column_type")


@admitted("message of the most recent failed call on the connection")
def sqlite3_errmsg(db: Pointer[UInt8]) -> String:
    """Return error message for most recent failed operation."""
    return _admitted("sqlite3_errmsg")


@admitted("a fixed English description of a status code: 0 is not an error, 5 is database is locked, 14 is unable to open database file")
def sqlite3_errstr(rc: Int) -> String:
    """Return string description of error code."""
    return _admitted("sqlite3_errstr")


@admitted("rowid of the most recent successful INSERT")
def sqlite3_last_insert_rowid(db: Pointer[UInt8]) -> Int:
    """Return rowid of most recent successful INSERT."""
    return _admitted("sqlite3_last_insert_rowid")


@admitted("rows changed by the most recent INSERT, UPDATE or DELETE")
def sqlite3_changes(db: Pointer[UInt8]) -> Int:
    """Return number of rows changed by most recent INSERT/UPDATE/DELETE."""
    return _admitted("sqlite3_changes")


@admitted("total number of rows changed on the connection by INSERT, UPDATE or DELETE")
def sqlite3_total_changes(db: Pointer[UInt8]) -> Int:
    """Return total number of rows changed since database opened."""
    return _admitted("sqlite3_total_changes")


@admitted("0, and a blocked write waits the given milliseconds before reporting database is locked (5)")
def sqlite3_busy_timeout(db: Pointer[UInt8], ms: Int) -> Int:
    """Set busy timeout in milliseconds."""
    return _admitted("sqlite3_busy_timeout")


@admitted("1 enables and 0 disables load_extension on the connection")
def sqlite3_enable_load_extension(db: Pointer[UInt8], onoff: Int) -> Int:
    """Enable or disable load_extension()."""
    return _admitted("sqlite3_enable_load_extension")


@admitted("a non-zero status for a file that cannot be loaded")
def sqlite3_load_extension(
    db: Pointer[UInt8], 
    zFile: String, 
    zProc: String, 
    pzErrMsg: Pointer[Pointer[UInt8]]
) -> Int:
    """Load an SQLite extension."""
    return _admitted("sqlite3_load_extension")


# ── Formal heap list helpers for query results ─────────────────────────────

def sqlite3_row_count(rows: Pointer[UInt8]) -> Int:
    """Get row count from formal heap list of rows."""
    return list_len(rows)


def sqlite3_row_get(rows: Pointer[UInt8], index: Int) -> Pointer[UInt8]:
    """Get a row (formal heap list of columns) from rows."""
    return list_get(rows, index)


def sqlite3_col_count(row: Pointer[UInt8]) -> Int:
    """Get column count from a row."""
    return list_len(row)


def sqlite3_col_get(row: Pointer[UInt8], index: Int) -> Int:
    """Get column value from a row (as integer)."""
    return list_get(row, index)


@admitted("the NUL-terminated UTF-8 bytes at the pointer, as a string")
def _ptr_to_string(ptr: Pointer[UInt8]) -> String:
    """Convert a pointer to a string."""
    return _admitted("_ptr_to_string")


def sqlite3_col_get_text(row: Pointer[UInt8], index: Int) -> String:
    """Get column value from a row (as string)."""
    var ptr = list_get(row, index)
    return _ptr_to_string(ptr)


# ── High-level query helper ────────────────────────────────────────────────

def sqlite3_query_all(db: Pointer[UInt8], sql: String) -> Pointer[UInt8]:
    """Execute query and return formal heap list of rows.
    
    Each row is a formal heap list of column values (integers).
    Returns a formal heap list of rows, or 0 on error.
    
    Example:
        var rows = sqlite3_query_all(db, "SELECT id, name FROM users")
        var n = sqlite3_row_count(rows)
        for i in range(n):
            var row = sqlite3_row_get(rows, i)
            var id = sqlite3_col_get(row, 0)
            var name = sqlite3_col_get_text(row, 1)
    """
    return _admitted("sqlite3_query_all")


# ── Error code constants ──────────────────────────────────────────────────

# SQLite result codes
var SQLITE_OK: Int = 0
var SQLITE_ERROR: Int = 1
var SQLITE_INTERNAL: Int = 2
var SQLITE_PERM: Int = 3
var SQLITE_ABORT: Int = 4
var SQLITE_BUSY: Int = 5
var SQLITE_LOCKED: Int = 6
var SQLITE_NOMEM: Int = 7
var SQLITE_READONLY: Int = 8
var SQLITE_INTERRUPT: Int = 9
var SQLITE_IOERR: Int = 10
var SQLITE_CORRUPT: Int = 11
var SQLITE_NOTFOUND: Int = 12
var SQLITE_FULL: Int = 13
var SQLITE_CANTOPEN: Int = 14
var SQLITE_PROTOCOL: Int = 15
var SQLITE_EMPTY: Int = 16
var SQLITE_SCHEMA: Int = 17
var SQLITE_TOOBIG: Int = 18
var SQLITE_CONSTRAINT: Int = 19
var SQLITE_MISMATCH: Int = 20
var SQLITE_MISUSE: Int = 21
var SQLITE_NOLFS: Int = 22
var SQLITE_AUTH: Int = 23
var SQLITE_FORMAT: Int = 24
var SQLITE_RANGE: Int = 25
var SQLITE_NOTADB: Int = 26
var SQLITE_NOTICE: Int = 27
var SQLITE_WARNING: Int = 28
var SQLITE_ROW: Int = 100
var SQLITE_DONE: Int = 101

# Column types
var SQLITE_INTEGER: Int = 1
var SQLITE_FLOAT: Int = 2
var SQLITE_TEXT: Int = 3
var SQLITE_BLOB: Int = 4
var SQLITE_NULL: Int = 5