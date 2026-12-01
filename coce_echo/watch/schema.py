"""Version 10 schema: append-only observations and a manual monitoring queue."""

SCHEMA = (
    """CREATE TABLE watch_metrics (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        organization_id INTEGER, source_id INTEGER, platform TEXT NOT NULL, metric TEXT NOT NULL,
        value REAL, unit TEXT NOT NULL, period_start TEXT NOT NULL, period_end TEXT NOT NULL,
        source TEXT NOT NULL, imported_at TEXT NOT NULL, fingerprint TEXT NOT NULL,
        UNIQUE(project_id,id), UNIQUE(project_id,fingerprint),
        FOREIGN KEY(project_id,organization_id) REFERENCES discovery_organizations(project_id,id),
        FOREIGN KEY(project_id,source_id) REFERENCES discovery_sources(project_id,id)
    )""",
    "CREATE INDEX watch_metrics_period ON watch_metrics(project_id,period_start,period_end)",
    """CREATE TABLE watch_positions (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        keyword_id INTEGER NOT NULL, organization_id INTEGER,
        platform TEXT NOT NULL, result_type TEXT NOT NULL, region TEXT NOT NULL,
        device TEXT NOT NULL, observed_on TEXT NOT NULL, position INTEGER,
        found_url TEXT NOT NULL, method TEXT NOT NULL, source TEXT NOT NULL,
        imported_at TEXT NOT NULL, fingerprint TEXT NOT NULL,
        UNIQUE(project_id,id), UNIQUE(project_id,fingerprint),
        FOREIGN KEY(project_id,keyword_id) REFERENCES semantic_keywords(project_id,id),
        FOREIGN KEY(project_id,organization_id) REFERENCES discovery_organizations(project_id,id)
    )""",
    "CREATE INDEX watch_positions_date ON watch_positions(project_id,observed_on)",
    """CREATE TABLE watch_events (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, occurred_on TEXT NOT NULL, title TEXT NOT NULL,
        details TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(project_id,id)
    )""",
    """CREATE TABLE watch_monitors (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        source_id INTEGER NOT NULL, kind TEXT NOT NULL, every_days INTEGER NOT NULL CHECK(every_days BETWEEN 1 AND 365),
        created_at TEXT NOT NULL, UNIQUE(project_id,id), UNIQUE(project_id,source_id,kind),
        FOREIGN KEY(project_id,source_id) REFERENCES discovery_sources(project_id,id)
    )""",
)
