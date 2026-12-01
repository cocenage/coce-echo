"""Append migrations in order. Each tuple advances PRAGMA user_version by one."""

MIGRATIONS = (
    (
        """CREATE TABLE projects (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            city TEXT NOT NULL CHECK (length(trim(city)) > 0)
        )""",
        """CREATE TABLE workspace (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            active_project_id INTEGER NOT NULL REFERENCES projects (id)
        )""",
        "INSERT INTO projects (id, name, city) VALUES (1, 'Fitnes Sfera', 'Пыть-Ях')",
        "INSERT INTO workspace (id, active_project_id) VALUES (1, 1)",
    ),
)

# Discovery is one atomic upgrade of an existing Foundation database.
from .discovery.profiles import SCHEMA as PROFILE_SCHEMA
from .discovery.queries import SCHEMA as QUERY_SCHEMA
from .discovery.schema import SCHEMA as REGISTRY_SCHEMA

MIGRATIONS += (PROFILE_SCHEMA + QUERY_SCHEMA + REGISTRY_SCHEMA,)

from .crawler.storage import SCHEMA as CRAWLER_SCHEMA

MIGRATIONS += (CRAWLER_SCHEMA,)

from .semantic.storage import SCHEMA as SEMANTIC_SCHEMA

MIGRATIONS += (SEMANTIC_SCHEMA,)

from .intelligence.store import SCHEMA as INTELLIGENCE_SCHEMA

MIGRATIONS += (INTELLIGENCE_SCHEMA,)

from .media.library import SCHEMA as MEDIA_SCHEMA

MIGRATIONS += (MEDIA_SCHEMA,)

from .optimizer.schema import SCHEMA as OPTIMIZER_SCHEMA

MIGRATIONS += (OPTIMIZER_SCHEMA,)

# Require the attachment and processed photo to belong to the same project.
MIGRATIONS += ((
    "CREATE UNIQUE INDEX media_results_owner ON media_results(project_id, id)",
    """CREATE TABLE optimizer_media_v8 (
        project_id INTEGER NOT NULL, package_id INTEGER NOT NULL, result_id INTEGER NOT NULL,
        platform TEXT NOT NULL, target TEXT NOT NULL, service TEXT NOT NULL,
        PRIMARY KEY(package_id, result_id, platform, target, service),
        FOREIGN KEY(project_id, package_id) REFERENCES optimizer_packages(project_id, id) ON DELETE CASCADE,
        FOREIGN KEY(project_id, result_id) REFERENCES media_results(project_id, id)
    )""",
    """INSERT INTO optimizer_media_v8 SELECT project_id, package_id, result_id, platform, target, service
       FROM optimizer_media""",
    "DROP TABLE optimizer_media",
    "ALTER TABLE optimizer_media_v8 RENAME TO optimizer_media",
),)

from .research import SCHEMA as RESEARCH_SCHEMA

MIGRATIONS += (RESEARCH_SCHEMA,)

from .watch.schema import SCHEMA as WATCH_SCHEMA

MIGRATIONS += (WATCH_SCHEMA,)

from .connect.schema import SCHEMA as CONNECT_SCHEMA

MIGRATIONS += (CONNECT_SCHEMA,)

from .automation.schema import SCHEMA as AUTOMATION_SCHEMA

MIGRATIONS += (AUTOMATION_SCHEMA,)
