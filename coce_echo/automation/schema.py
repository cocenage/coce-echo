SCHEMA = (
    """CREATE TABLE automation_runs (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(project_id,id))""",
    """CREATE TABLE automation_steps (
        project_id INTEGER NOT NULL, run_id INTEGER NOT NULL, name TEXT NOT NULL, position INTEGER NOT NULL,
        dependencies TEXT NOT NULL, state TEXT NOT NULL, result TEXT, error TEXT,
        PRIMARY KEY(run_id,name),
        FOREIGN KEY(project_id,run_id) REFERENCES automation_runs(project_id,id) ON DELETE CASCADE)""",
    """CREATE TABLE automation_actions (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        identity TEXT NOT NULL, module TEXT NOT NULL, target TEXT NOT NULL, reason TEXT NOT NULL,
        priority INTEGER NOT NULL, due TEXT NOT NULL, status TEXT NOT NULL, decision TEXT NOT NULL DEFAULT '',
        deferred_until TEXT, active INTEGER NOT NULL DEFAULT 1, UNIQUE(project_id,identity))""",
    """CREATE TABLE automation_events (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        entity TEXT NOT NULL, entity_id INTEGER NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL,
        occurred_at TEXT NOT NULL)""",
    "CREATE INDEX automation_events_scope ON automation_events(project_id,entity,entity_id,id)",
    """CREATE TABLE automation_research (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        token TEXT NOT NULL UNIQUE, items TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE automation_review_batches (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        token TEXT NOT NULL UNIQUE, snapshot TEXT NOT NULL, imported_at TEXT, created_at TEXT NOT NULL)""",
    """CREATE TABLE automation_review_revisions (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        review_id INTEGER NOT NULL REFERENCES optimizer_reviews(id) ON DELETE CASCADE,
        state TEXT NOT NULL, answer TEXT NOT NULL, created_at TEXT NOT NULL)""",
    "CREATE INDEX automation_review_scope ON automation_review_revisions(project_id,review_id,id)",
)
