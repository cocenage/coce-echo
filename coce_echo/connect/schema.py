SCHEMA = (
    """CREATE TABLE connect_connections (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL, kind TEXT NOT NULL, site TEXT NOT NULL, root TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'unchecked', checked_at TEXT, check_detail TEXT NOT NULL DEFAULT '',
        UNIQUE(project_id,id)
    )""",
    """CREATE TABLE connect_operations (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, connection_id INTEGER NOT NULL, package_id INTEGER NOT NULL,
        status TEXT NOT NULL, token TEXT NOT NULL, payload TEXT NOT NULL, scan_floor INTEGER,
        created_at TEXT NOT NULL, UNIQUE(project_id,id), UNIQUE(project_id,token),
        FOREIGN KEY(project_id,connection_id) REFERENCES connect_connections(project_id,id),
        FOREIGN KEY(project_id,package_id) REFERENCES optimizer_packages(project_id,id)
    )""",
    """CREATE TABLE connect_backups (
        project_id INTEGER NOT NULL, operation_id INTEGER NOT NULL, path TEXT NOT NULL,
        original BLOB NOT NULL, before_hash TEXT NOT NULL, after_hash TEXT NOT NULL,
        PRIMARY KEY(operation_id,path),
        FOREIGN KEY(project_id,operation_id) REFERENCES connect_operations(project_id,id) ON DELETE CASCADE
    )""",
    """CREATE TABLE connect_events (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, operation_id INTEGER NOT NULL,
        status TEXT NOT NULL, occurred_at TEXT NOT NULL, detail TEXT NOT NULL,
        FOREIGN KEY(project_id,operation_id) REFERENCES connect_operations(project_id,id) ON DELETE CASCADE
    )""",
    "CREATE INDEX connect_events_project ON connect_events(project_id,id)",
)
