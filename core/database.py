"""
Обёртка над SQLite.
"""
import sqlite3
import threading
import difflib
from datetime import datetime


def _now():
    return datetime.utcnow().isoformat(timespec="seconds")


class Database:
    def __init__(self, path="app.db"):
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()
        self._migrate()

    def _init_schema(self):
        with self.lock, self.conn:
            self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                source      TEXT NOT NULL DEFAULT 'max',
                external_id TEXT NOT NULL,
                name        TEXT,
                role        TEXT NOT NULL DEFAULT 'user',
                state       TEXT NOT NULL DEFAULT 'new',
                ai_mode     INTEGER NOT NULL DEFAULT 1,
                created_at  TEXT NOT NULL,
                UNIQUE(source, external_id)
            );
            CREATE TABLE IF NOT EXISTS operations (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                code        TEXT UNIQUE NOT NULL,
                name        TEXT NOT NULL,
                module      TEXT NOT NULL,
                class_name  TEXT NOT NULL,
                keywords    TEXT NOT NULL,
                interactive INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS operation_runs (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id         INTEGER REFERENCES users(id),
                operation_id    INTEGER NOT NULL REFERENCES operations(id),
                status          TEXT NOT NULL,
                requested_query TEXT,
                result          TEXT,
                started_at      TEXT,
                finished_at     TEXT
            );
            CREATE TABLE IF NOT EXISTS messages (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id      INTEGER NOT NULL REFERENCES users(id),
                operation_id INTEGER REFERENCES operations(id),
                run_id       INTEGER REFERENCES operation_runs(id),
                direction    TEXT NOT NULL CHECK(direction IN ('in','out')),
                source       TEXT NOT NULL,
                external_id  TEXT NOT NULL,
                text         TEXT NOT NULL,
                created_at   TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS zayavka_data (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id       INTEGER UNIQUE REFERENCES operation_runs(id),
                user_id      INTEGER REFERENCES users(id),
                service      TEXT NOT NULL DEFAULT '',
                full_name    TEXT NOT NULL DEFAULT '',
                address      TEXT NOT NULL DEFAULT '',
                phone        TEXT NOT NULL DEFAULT '',
                status       TEXT NOT NULL DEFAULT 'service',
                created_at   TEXT NOT NULL,
                updated_at   TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_user      ON messages(user_id, id);
            CREATE INDEX IF NOT EXISTS idx_messages_operation ON messages(operation_id, id);
            CREATE INDEX IF NOT EXISTS idx_messages_run       ON messages(run_id, id);
            """)

    def _migrate(self):
        with self.lock, self.conn:
            cols = [r[1] for r in self.conn.execute("PRAGMA table_info(users)")]
            if "source" not in cols:
                self.conn.executescript("""
                    ALTER TABLE users RENAME TO users_old;
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        source TEXT NOT NULL DEFAULT 'max',
                        external_id TEXT NOT NULL,
                        name TEXT,
                        role TEXT NOT NULL DEFAULT 'user',
                        state TEXT NOT NULL DEFAULT 'new',
                        ai_mode INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL,
                        UNIQUE(source, external_id)
                    );
                    INSERT INTO users(id, source, external_id, name, role, state,
                                      ai_mode, created_at)
                        SELECT id, 'max', external_id, name, role, state,
                               1, created_at
                        FROM users_old;
                    DROP TABLE users_old;
                """)
            elif "ai_mode" not in cols:
                self.conn.execute(
                    "ALTER TABLE users ADD COLUMN ai_mode INTEGER NOT NULL DEFAULT 1")
            cols = [r[1] for r in self.conn.execute("PRAGMA table_info(operation_runs)")]
            if "user_id" not in cols:
                self.conn.execute(
                    "ALTER TABLE operation_runs ADD COLUMN user_id INTEGER REFERENCES users(id)")
            cols = [r[1] for r in self.conn.execute("PRAGMA table_info(operations)")]
            if "interactive" not in cols:
                self.conn.execute(
                    "ALTER TABLE operations ADD COLUMN interactive INTEGER NOT NULL DEFAULT 0")

    def get_user_by_external(self, source, external_id):
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM users WHERE source=? AND external_id=?",
                (source, external_id)).fetchone()

    def get_user_by_id(self, uid):
        with self.lock:
            return self.conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

    def create_user(self, source, external_id, role="user"):
        with self.lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO users(source, external_id, role, state, ai_mode, created_at) "
                "VALUES (?,?,?, 'new', 1, ?)", (source, external_id, role, _now()))
            return cur.lastrowid

    def get_or_create_user(self, source, external_id, role="user"):
        u = self.get_user_by_external(source, external_id)
        if u:
            return u
        uid = self.create_user(source, external_id, role)
        return self.get_user_by_id(uid)

    def set_user_name(self, uid, name):
        with self.lock, self.conn:
            self.conn.execute("UPDATE users SET name=? WHERE id=?", (name, uid))

    def set_user_state(self, uid, state):
        with self.lock, self.conn:
            self.conn.execute("UPDATE users SET state=? WHERE id=?", (state, uid))

    def set_user_role(self, uid, role):
        with self.lock, self.conn:
            self.conn.execute("UPDATE users SET role=? WHERE id=?", (role, uid))

    def get_user_ai_mode(self, uid) -> bool:
        with self.lock:
            row = self.conn.execute(
                "SELECT ai_mode FROM users WHERE id=?", (uid,)).fetchone()
            return bool(row["ai_mode"]) if row else True

    def set_user_ai_mode(self, uid, enabled: bool):
        with self.lock, self.conn:
            self.conn.execute(
                "UPDATE users SET ai_mode=? WHERE id=?", (int(bool(enabled)), uid))

    def list_users(self):
        with self.lock:
            return self.conn.execute("SELECT * FROM users ORDER BY id").fetchall()

    def upsert_operation(self, code, name, module, class_name, keywords, interactive=0):
        with self.lock, self.conn:
            self.conn.execute("""
                INSERT INTO operations(code, name, module, class_name, keywords, interactive)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(code) DO UPDATE SET
                    name=excluded.name,
                    module=excluded.module,
                    class_name=excluded.class_name,
                    keywords=excluded.keywords,
                    interactive=excluded.interactive
            """, (code, name, module, class_name, keywords, int(bool(interactive))))

    def list_operations(self):
        with self.lock:
            return self.conn.execute("SELECT * FROM operations").fetchall()

    def get_operation_by_code(self, code):
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM operations WHERE code=?", (code,)).fetchone()

    def match_operation(self, query):
        q = query.lower().strip()
        ops = [o for o in self.list_operations() if not o["interactive"]]
        for op in ops:
            for kw in (k.strip().lower() for k in op["keywords"].split(",") if k.strip()):
                if kw and kw in q:
                    return op
        best_ratio, best_op = 0.0, None
        for op in ops:
            candidates = [op["name"].lower()] + [
                k.strip().lower() for k in op["keywords"].split(",") if k.strip()
            ]
            for c in candidates:
                ratio = difflib.SequenceMatcher(None, q, c).ratio()
                if ratio > best_ratio:
                    best_ratio, best_op = ratio, op
        return best_op if best_ratio >= 0.6 else None

    def create_run(self, user_id, operation_id, query):
        with self.lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO operation_runs(user_id, operation_id, status, "
                "requested_query, started_at) VALUES (?,?,?,?,?)",
                (user_id, operation_id, "pending", query, _now()))
            return cur.lastrowid

    def set_run_status(self, run_id, status, result=None):
        with self.lock, self.conn:
            if status in ("completed", "stopped", "failed"):
                self.conn.execute(
                    "UPDATE operation_runs SET status=?, result=?, finished_at=? WHERE id=?",
                    (status, result, _now(), run_id))
            else:
                self.conn.execute(
                    "UPDATE operation_runs SET status=? WHERE id=?", (status, run_id))

    def get_run(self, run_id):
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM operation_runs WHERE id=?", (run_id,)).fetchone()

    def get_current_run_for_user(self, user_id):
        with self.lock:
            return self.conn.execute("""
                SELECT r.*, o.name AS operation_name
                FROM operation_runs r JOIN operations o ON o.id = r.operation_id
                WHERE r.user_id=? AND r.status IN ('pending','running','stopping')
                ORDER BY r.id DESC LIMIT 1
            """, (user_id,)).fetchone()

    def get_hello_run_for_user(self, user_id):
        with self.lock:
            return self.conn.execute("""
                SELECT r.* FROM operation_runs r
                JOIN operations o ON o.id = r.operation_id
                WHERE r.user_id=? AND o.code='hello' AND r.status='running'
                ORDER BY r.id DESC LIMIT 1
            """, (user_id,)).fetchone()

    def get_active_runs(self):
        with self.lock:
            return self.conn.execute("""
                SELECT r.*, o.name AS operation_name,
                       u.external_id, u.name AS user_name, u.source AS user_source
                FROM operation_runs r
                JOIN operations o ON o.id = r.operation_id
                JOIN users u ON u.id = r.user_id
                WHERE r.status IN ('pending','running','stopping')
                ORDER BY r.id
            """).fetchall()

    def log_message(self, user_id, operation_id, direction, source,
                    external_id, text, run_id=None):
        with self.lock, self.conn:
            self.conn.execute("""
                INSERT INTO messages(user_id, operation_id, run_id, direction,
                                     source, external_id, text, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (user_id, operation_id, run_id, direction, source,
                  external_id, text, _now()))

    def get_messages_for_user(self, user_id, limit=50):
        with self.lock:
            return self.conn.execute("""
                SELECT * FROM messages WHERE user_id=? ORDER BY id DESC LIMIT ?
            """, (user_id, limit)).fetchall()

    def get_messages_for_run(self, run_id):
        with self.lock:
            return self.conn.execute("""
                SELECT * FROM messages WHERE run_id=? ORDER BY id ASC
            """, (run_id,)).fetchall()

    # --- заявки ---
    def create_zayavka(self, run_id, user_id):
        with self.lock, self.conn:
            now = _now()
            self.conn.execute("""
                INSERT OR IGNORE INTO zayavka_data(run_id, user_id, status, created_at, updated_at)
                VALUES (?, ?, 'service', ?, ?)
            """, (run_id, user_id, now, now))
            return self.get_zayavka_by_run(run_id)

    def get_zayavka_by_run(self, run_id):
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM zayavka_data WHERE run_id=?", (run_id,)).fetchone()

    def update_zayavka(self, run_id, **fields):
        allowed = ("service", "full_name", "address", "phone", "status")
        sets, vals = [], []
        for k, v in fields.items():
            if k in allowed:
                sets.append(f"{k}=?")
                vals.append(v)
        if not sets:
            return
        sets.append("updated_at=?")
        vals.append(_now())
        vals.append(run_id)
        with self.lock, self.conn:
            self.conn.execute(
                f"UPDATE zayavka_data SET {', '.join(sets)} WHERE run_id=?", vals)

    def get_pending_zayavka_for_user(self, user_id):
        with self.lock:
            return self.conn.execute("""
                SELECT z.*, r.status AS run_status
                FROM zayavka_data z
                JOIN operation_runs r ON r.id = z.run_id
                WHERE z.user_id=? AND z.status NOT IN ('confirmed', 'cancelled')
                ORDER BY z.id DESC LIMIT 1
            """, (user_id,)).fetchone()