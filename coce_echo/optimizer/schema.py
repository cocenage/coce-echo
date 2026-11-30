SCHEMA = (
    """CREATE TABLE optimizer_packages (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, audit_id INTEGER NOT NULL,
        name TEXT NOT NULL, token TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(project_id, id),
        FOREIGN KEY(project_id, audit_id) REFERENCES intelligence_audits(project_id, id)
    )""",
    """CREATE TABLE optimizer_changes (
        id INTEGER PRIMARY KEY, package_id INTEGER NOT NULL REFERENCES optimizer_packages(id) ON DELETE CASCADE,
        payload TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    "CREATE INDEX optimizer_changes_package ON optimizer_changes(package_id, id)",
    """CREATE TABLE optimizer_history (
        change_id INTEGER NOT NULL REFERENCES optimizer_changes(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL, event TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(change_id, revision)
    )""",
    """CREATE TABLE optimizer_settings (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        scope TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(project_id, scope)
    )""",
    """CREATE TABLE optimizer_reviews (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        platform TEXT NOT NULL, reference TEXT NOT NULL, author TEXT NOT NULL, body TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(project_id, platform, reference)
    )""",
    """CREATE TABLE optimizer_media (
        project_id INTEGER NOT NULL, package_id INTEGER NOT NULL, result_id INTEGER NOT NULL,
        platform TEXT NOT NULL, target TEXT NOT NULL, service TEXT NOT NULL,
        PRIMARY KEY(package_id, result_id, platform, target, service),
        FOREIGN KEY(project_id, package_id) REFERENCES optimizer_packages(project_id, id) ON DELETE CASCADE,
        FOREIGN KEY(result_id) REFERENCES media_results(id)
    )""",
)
