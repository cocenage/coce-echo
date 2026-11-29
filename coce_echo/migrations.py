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
