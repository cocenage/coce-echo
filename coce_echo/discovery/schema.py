"""Discovery schema, appended as one versioned database migration."""

SCHEMA = (
    """CREATE TABLE discovery_organizations (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL CHECK(length(trim(name)) > 0),
        city TEXT NOT NULL CHECK(length(trim(city)) > 0),
        address TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT '',
        website TEXT NOT NULL DEFAULT '',
        yandex_maps TEXT NOT NULL DEFAULT '',
        doublegis TEXT NOT NULL DEFAULT '',
        social_links TEXT NOT NULL DEFAULT '[]',
        discovery_source TEXT NOT NULL DEFAULT '',
        discovered_at TEXT NOT NULL,
        verification_status TEXT NOT NULL DEFAULT 'unverified'
            CHECK(verification_status IN ('unverified','verified','rejected')),
        comment TEXT NOT NULL DEFAULT '',
        organization_type TEXT NOT NULL DEFAULT 'direct'
            CHECK(organization_type IN ('direct','indirect','reference','own')),
        UNIQUE(project_id, id)
    )""",
    """CREATE TABLE discovery_sources (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        original_url TEXT NOT NULL,
        normalized_url TEXT NOT NULL,
        source_type TEXT NOT NULL DEFAULT 'website'
            CHECK(source_type IN ('website','maps','directory','social','catalog','mention')),
        organization_id INTEGER,
        added_at TEXT NOT NULL,
        availability_status TEXT NOT NULL DEFAULT 'unchecked'
            CHECK(availability_status IN ('unchecked','available','unavailable')),
        UNIQUE(project_id, normalized_url),
        FOREIGN KEY(project_id, organization_id)
            REFERENCES discovery_organizations(project_id, id)
    )""",
    """CREATE INDEX discovery_sources_organization
        ON discovery_sources(project_id, organization_id)""",
    """CREATE TABLE discovery_journal (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL,
        action TEXT NOT NULL,
        details TEXT NOT NULL
    )""",
    "CREATE INDEX discovery_journal_project ON discovery_journal(project_id, id)",
)
