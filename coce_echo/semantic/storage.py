"""Project-owned keys, provenance, and reversible cluster assignments."""

from datetime import datetime, timezone
from coce_echo.discovery.registry import atomic

from .analysis import groups, lemmas, normalize

SCHEMA = (
    """CREATE TABLE semantic_runs (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        UNIQUE(project_id, id)
    )""",
    """CREATE TABLE semantic_clusters (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL, auto_run INTEGER, UNIQUE(project_id, id),
        FOREIGN KEY(project_id, auto_run) REFERENCES semantic_runs(project_id, id)
    )""",
    """CREATE TABLE semantic_keywords (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        phrase TEXT NOT NULL, normalized TEXT NOT NULL, cluster_id INTEGER, auto_run INTEGER,
        priority TEXT NOT NULL DEFAULT 'normal', intent TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL, target_url TEXT NOT NULL DEFAULT '', UNIQUE(project_id, id),
        UNIQUE(project_id, normalized),
        FOREIGN KEY(project_id, cluster_id) REFERENCES semantic_clusters(project_id, id),
        FOREIGN KEY(project_id, auto_run) REFERENCES semantic_runs(project_id, id)
    )""",
    """CREATE TABLE semantic_evidence (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, keyword_id INTEGER NOT NULL,
        phrase TEXT NOT NULL, source TEXT NOT NULL, source_ref TEXT NOT NULL, received_at TEXT NOT NULL,
        frequency INTEGER CHECK(frequency IS NULL OR frequency >= 0), region TEXT NOT NULL,
        FOREIGN KEY(project_id, keyword_id) REFERENCES semantic_keywords(project_id, id) ON DELETE CASCADE
    )""",
    "CREATE INDEX semantic_evidence_key ON semantic_evidence(project_id, keyword_id)",
    """CREATE TABLE semantic_rules (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, term TEXT NOT NULL, PRIMARY KEY(project_id, kind, term)
    )""",
)

SOURCES = {"manual", "discovery", "crawler", "wordstat", "chatgpt", "external_research"}
PRIORITIES = {"low": "Низкий", "normal": "Обычный", "high": "Высокий"}
INTENTS = {"": "Не указано", "informational": "Информационное", "commercial": "Коммерческое",
           "transactional": "Транзакционное", "navigational": "Навигационное"}
STATUSES = {"candidate": "Кандидат", "confirmed": "Подтверждён", "excluded": "Исключён"}


def keywords(db, pid):
    rows = {row["id"]: {**row, "evidence": []} for row in db.execute(
        "SELECT * FROM semantic_keywords WHERE project_id=? ORDER BY id", (pid,)
    )}
    for row in db.execute("SELECT * FROM semantic_evidence WHERE project_id=? ORDER BY id", (pid,)):
        rows[row["keyword_id"]]["evidence"].append(dict(row))
    return list(rows.values())


def add_keywords(db, pid, rows, source):
    if source not in SOURCES:
        raise ValueError("Неизвестный источник ключей.")
    prepared = []
    for row in rows:
        phrase = row.get("phrase")
        region, ref = row.get("region", ""), row.get("source_ref", "")
        frequency = row.get("frequency")
        if (not isinstance(phrase, str) or len(phrase) > 1000 or not lemmas(phrase)
                or not isinstance(region, str) or not isinstance(ref, str)):
            raise ValueError("Укажите непустую фразу до 1000 символов, регион и ссылку на источник текстом.")
        if frequency is not None and (source != "wordstat" or type(frequency) is not int
                                      or not 0 <= frequency <= 2**63 - 1):
            raise ValueError("Частотность Wordstat должна быть целым неотрицательным числом.")
        prepared.append((phrase, normalize(phrase), region.strip(), ref, frequency))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    status = "confirmed" if source in {"manual", "wordstat"} else "candidate"
    created = 0
    with atomic(db):
        for phrase, normalized, region, ref, frequency in prepared:
            created += db.execute(
                """INSERT INTO semantic_keywords(project_id, phrase, normalized, status) VALUES(?,?,?,?)
                   ON CONFLICT(project_id, normalized) DO NOTHING""", (pid, phrase, normalized, status)
            ).rowcount
            key_id = db.execute("SELECT id FROM semantic_keywords WHERE project_id=? AND normalized=?",
                                (pid, normalized)).fetchone()["id"]
            if source == "wordstat":
                db.execute("UPDATE semantic_keywords SET status='confirmed' WHERE id=? AND status='candidate'", (key_id,))
            evidence = (pid, key_id, phrase, source, ref, region, frequency)
            db.execute(
                """INSERT INTO semantic_evidence(project_id, keyword_id, phrase, source, source_ref, region, frequency, received_at)
                   SELECT ?,?,?,?,?,?,?,? WHERE NOT EXISTS (
                       SELECT 1 FROM semantic_evidence WHERE project_id=? AND keyword_id=? AND phrase=?
                       AND source=? AND source_ref=? AND region=? AND frequency IS ?)""", (*evidence, now, *evidence)
            )
    return created


def clusters(db, pid):
    return [dict(row) for row in db.execute("SELECT * FROM semantic_clusters WHERE project_id=? ORDER BY id", (pid,))]


def save_cluster(db, pid, name, cluster_id=None):
    name = name.strip()
    if not name or len(name) > 150:
        raise ValueError("Введите название кластера до 150 символов.")
    with db:
        if cluster_id is None:
            return db.execute("INSERT INTO semantic_clusters(project_id,name) VALUES(?,?)", (pid, name)).lastrowid
        if not db.execute("UPDATE semantic_clusters SET name=?, auto_run=NULL WHERE project_id=? AND id=?",
                          (name, pid, cluster_id)).rowcount:
            raise ValueError("Кластер не найден.")
    return cluster_id


def edit_keyword(db, pid, key_id, cluster, priority, intent, status, target):
    from coce_echo.crawler.transport import checked_url

    if priority not in PRIORITIES or intent not in INTENTS or status not in STATUSES:
        raise ValueError("Проверьте приоритет, намерение и статус.")
    target = checked_url(target) if target.strip() else ""
    with db:
        if cluster is not None and not db.execute("SELECT 1 FROM semantic_clusters WHERE project_id=? AND id=?",
                                                   (pid, cluster)).fetchone():
            raise ValueError("Кластер не найден.")
        if not db.execute(
            """UPDATE semantic_keywords SET auto_run=CASE WHEN cluster_id IS ? THEN auto_run END,
               cluster_id=?, priority=?, intent=?, status=?, target_url=? WHERE project_id=? AND id=?""",
            (cluster, cluster, priority, intent, status, target, pid, key_id)
        ).rowcount:
            raise ValueError("Ключ не найден.")


def rules(db, pid):
    result = {"stop": [], "minus": []}
    for row in db.execute("SELECT kind, term FROM semantic_rules WHERE project_id=? ORDER BY term", (pid,)):
        result[row["kind"]].append(row["term"])
    return result


def save_rules(db, pid, stop, minus):
    terms = {(pid, kind, normalize(term)) for kind, terms in (("stop", stop), ("minus", minus))
             for term in terms if lemmas(term)}
    with db:
        db.execute("DELETE FROM semantic_rules WHERE project_id=?", (pid,))
        db.executemany("INSERT INTO semantic_rules VALUES(?,?,?)", terms)


def auto_group(db, pid):
    config = rules(db, pid)
    assignments = groups([key for key in keywords(db, pid) if key["cluster_id"] is None and key["status"] != "excluded"],
                         config["stop"], config["minus"])
    if not assignments:
        return 0
    count = 0
    with db:
        run = db.execute("INSERT INTO semantic_runs(project_id) VALUES(?)", (pid,)).lastrowid
        for members in assignments:
            name = min((key["phrase"].strip() for key in members), key=len)[:150]
            cluster = db.execute("INSERT INTO semantic_clusters(project_id,name,auto_run) VALUES(?,?,?)",
                                 (pid, name, run)).lastrowid
            changes = sum(db.execute(
                """UPDATE semantic_keywords SET cluster_id=?,auto_run=?
                   WHERE project_id=? AND id=? AND cluster_id IS NULL AND status!='excluded'""",
                (cluster, run, pid, key["id"])
            ).rowcount for key in members)
            if changes:
                count += 1
            else:
                db.execute("DELETE FROM semantic_clusters WHERE project_id=? AND id=?", (pid, cluster))
    return count


def undo_group(db, pid):
    with db:
        # Take the write lock before choosing a run, so concurrent undo cannot pick it twice.
        db.execute("DELETE FROM semantic_runs WHERE project_id=? AND 0", (pid,))
        run = db.execute("SELECT max(id) FROM semantic_runs WHERE project_id=?", (pid,)).fetchone()[0]
        if run is None:
            return 0
        changed = db.execute("UPDATE semantic_keywords SET cluster_id=NULL,auto_run=NULL WHERE project_id=? AND auto_run=?",
                             (pid, run)).rowcount
        db.execute("""DELETE FROM semantic_clusters WHERE project_id=? AND auto_run=? AND NOT EXISTS (
                        SELECT 1 FROM semantic_keywords WHERE project_id=? AND cluster_id=semantic_clusters.id)""", (pid, run, pid))
        db.execute("UPDATE semantic_clusters SET auto_run=NULL WHERE project_id=? AND auto_run=?", (pid, run))
        db.execute("DELETE FROM semantic_runs WHERE project_id=? AND id=?", (pid, run))
    return changed
