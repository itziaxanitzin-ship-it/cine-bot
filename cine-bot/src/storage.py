"""SQLite con estado por noticia y por propuesta (en vez de solo "URL vista").

articles.status:  proposed -> chosen -> sent | failed      (o rejected si no se eligió)
proposals.state:  open -> done | stale                      (claim atómico: nadie procesa dos veces)
"""
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    url TEXT PRIMARY KEY,
    title TEXT, source TEXT, summary TEXT, image_url TEXT,
    status TEXT NOT NULL DEFAULT 'proposed',
    attempts INTEGER NOT NULL DEFAULT 0,
    created_ts REAL NOT NULL, updated_ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_ts REAL NOT NULL, deadline_ts REAL NOT NULL,
    message_id INTEGER,
    state TEXT NOT NULL DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS proposal_items (
    proposal_id INTEGER NOT NULL, position INTEGER NOT NULL,
    url TEXT NOT NULL, titulo_es TEXT, resumen_es TEXT,
    PRIMARY KEY (proposal_id, position)
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""


class Store:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.conn = sqlite3.connect(path, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._import_legacy()
        self.conn.commit()

    def _import_legacy(self) -> None:
        """Importa el historial del prototipo (tabla seen_articles) si existe en el mismo archivo."""
        has = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='seen_articles'"
        ).fetchone()
        if has:
            self.conn.execute(
                "INSERT OR IGNORE INTO articles (url,title,source,summary,image_url,status,created_ts,updated_ts) "
                "SELECT url, title, '', '', '', 'sent', "
                "COALESCE(CAST(strftime('%s', created_at) AS REAL), 0), "
                "COALESCE(CAST(strftime('%s', created_at) AS REAL), 0) FROM seen_articles"
            )

    # ---- noticias ----
    def has(self, url: str) -> bool:
        return self.conn.execute("SELECT 1 FROM articles WHERE url=?", (url,)).fetchone() is not None

    def recent_titles(self, since_ts: float) -> list[str]:
        rows = self.conn.execute("SELECT title FROM articles WHERE created_ts >= ?", (since_ts,)).fetchall()
        return [r["title"] for r in rows if r["title"]]

    def set_status(self, url: str, status: str, only_if: str | None = None) -> None:
        sql, args = "UPDATE articles SET status=?, updated_ts=? WHERE url=?", [status, time.time(), url]
        if only_if:
            sql += " AND status=?"
            args.append(only_if)
        self.conn.execute(sql, args)
        self.conn.commit()

    def bump_attempts(self, url: str) -> None:
        self.conn.execute("UPDATE articles SET attempts = attempts + 1 WHERE url=?", (url,))
        self.conn.commit()

    def article_status(self, url: str) -> str | None:
        row = self.conn.execute("SELECT status FROM articles WHERE url=?", (url,)).fetchone()
        return row["status"] if row else None

    # ---- propuestas ----
    def create_proposal(self, items: list[dict], timeout_s: float, now: float | None = None) -> int:
        now = time.time() if now is None else now
        cur = self.conn.cursor()
        for it in items:
            cur.execute(
                "INSERT OR IGNORE INTO articles (url,title,source,summary,image_url,status,created_ts,updated_ts) "
                "VALUES (?,?,?,?,?, 'proposed', ?, ?)",
                (it["link"], it["title"], it.get("source", ""), it.get("summary", ""),
                 it.get("image_url", ""), now, now),
            )
        cur.execute("INSERT INTO proposals (created_ts, deadline_ts, state) VALUES (?,?, 'open')",
                    (now, now + timeout_s))
        pid = cur.lastrowid
        for pos, it in enumerate(items, 1):
            cur.execute("INSERT INTO proposal_items VALUES (?,?,?,?,?)",
                        (pid, pos, it["link"], it.get("titulo_es", it["title"]), it.get("resumen_es", "")))
        self.conn.commit()
        return pid

    def abort_proposal(self, pid: int) -> None:
        """Deshace una propuesta que no se pudo enviar, para que sus noticias vuelvan a estar disponibles."""
        urls = [r["url"] for r in self.conn.execute("SELECT url FROM proposal_items WHERE proposal_id=?", (pid,))]
        for u in urls:
            self.conn.execute("DELETE FROM articles WHERE url=? AND status='proposed'", (u,))
        self.conn.execute("DELETE FROM proposal_items WHERE proposal_id=?", (pid,))
        self.conn.execute("DELETE FROM proposals WHERE id=?", (pid,))
        self.conn.commit()

    def set_message_id(self, pid: int, message_id: int) -> None:
        self.conn.execute("UPDATE proposals SET message_id=? WHERE id=?", (message_id, pid))
        self.conn.commit()

    def get_proposal(self, pid: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()
        return dict(row) if row else None

    def open_proposals(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM proposals WHERE state='open' ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def claim_proposal(self, pid: int, new_state: str = "done") -> bool:
        """Cierra la propuesta de forma atómica. Solo el primero que llegue obtiene True."""
        cur = self.conn.execute("UPDATE proposals SET state=? WHERE id=? AND state='open'", (new_state, pid))
        self.conn.commit()
        return cur.rowcount == 1

    def proposal_items(self, pid: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT i.position, i.url AS link, i.titulo_es, i.resumen_es, "
            "a.title, a.source, a.summary, a.image_url "
            "FROM proposal_items i JOIN articles a ON a.url = i.url "
            "WHERE i.proposal_id=? ORDER BY i.position", (pid,)).fetchall()
        return [dict(r) for r in rows]

    # ---- clave/valor ----
    def kv_get(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def kv_set(self, key: str, value: str) -> None:
        self.conn.execute("INSERT INTO kv (key,value) VALUES (?,?) "
                          "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
