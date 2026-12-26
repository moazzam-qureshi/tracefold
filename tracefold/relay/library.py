"""One local LanceDB per grant. A ranked hit is not permission to execute."""

import fcntl
import os
from contextlib import contextmanager
from datetime import timedelta

from ..workflows._contract import encode, ident, require, text
from ..workflows._store import digest
from ..workflows.discovery import LocalBGE, descriptor, ranked
from .config import parse, raw, safe_dir, save
from .models import managed


class Library:
    def __init__(self, p, legacy):
        p.check()
        self.p = p
        self.key = legacy.key
        self.root = safe_dir(safe_dir(legacy.root) / ("search_v2_" + self.key))
        self.approvals = safe_dir(self.root / "approved")
        self.recent = self.root / "recent.json"
        self._table = None
        self.encoder = None
        marker = self.root / "migrated.json"
        if legacy.file.exists() and not marker.exists():
            with self.writer():
                if not marker.exists():
                    for entry in legacy.load():
                        name = entry["tool"]["name"]
                        if self.exists(name):
                            require(self.get(name) == entry)
                        else:
                            self._insert(entry)
                    save(marker, {"scope": self.key})

    @contextmanager
    def writer(self):
        fd = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.p.check()
            yield
        finally:
            os.close(fd)

    @property
    def table(self):
        if self._table is None:
            import lancedb
            import pyarrow as pa

            root = safe_dir(self.root / "db")
            require(not (root / "tools.lance").is_symlink())
            db = lancedb.connect(str(root), read_consistency_interval=timedelta(0))
            schema = pa.schema(
                [
                    ("name", pa.string()),
                    ("record", pa.string()),
                    ("text", pa.string()),
                    ("vector", pa.list_(pa.float32(), 384)),
                    ("embedded", pa.bool_()),
                ]
            )
            self._table = db.create_table("tools", schema=schema, exist_ok=True)
        return self._table

    def _rows(self, name):
        require(ident(name))
        return self.table.search().where(f"name = '{name}'").select(["record"]).limit(2).to_list()

    def exists(self, name):
        self.p.check()
        return bool(self._rows(name))

    def get(self, name):
        self.p.check()
        (row,) = self._rows(name)
        entry = parse(row["record"])
        expected = parse(raw(self.approvals / (name + ".json")))
        require(expected == digest([self.key, name, entry]))
        require(entry["tool"]["name"] == name)
        return entry

    def add(self, entry):
        with self.writer():
            require(not self.exists(entry["tool"]["name"]))
            self._insert(entry)

    def _recent(self):
        if not self.recent.exists():
            return []
        names = parse(raw(self.recent))
        require(type(names) is list and len(names) <= 3 and all(ident(n) for n in names))
        return names

    def _insert(self, entry):
        name = entry["tool"]["name"]
        require(ident(name))
        desc = descriptor(entry["tool"])
        recent = self._recent()
        # Approval lives outside the database. A copied table is not a grant.
        save(self.approvals / (name + ".json"), digest([self.key, name, entry]))
        self.table.add(
            [
                dict(
                    name=name,
                    record=encode(entry).decode(),
                    text=desc,
                    vector=[0.0] * 384,
                    embedded=False,
                )
            ]
        )
        from lancedb.index import FTS, BTree

        indexed = {tuple(i.columns) for i in self.table.list_indices()}
        if ("text",) not in indexed:
            self.table.create_index("text", config=FTS(stem=True, remove_stop_words=False))
        if ("name",) not in indexed:
            self.table.create_index("name", config=BTree())
        require(self.get(name) == entry)
        save(self.recent, [name, *recent[:2]])

    def _embed_missing(self):
        # Backfill in small batches, including tools saved before setup-search.
        with self.writer():
            while True:
                rows = self.table.search().where("embedded = false").limit(32).to_list()
                if not rows:
                    return
                vectors = self.encoder.encode([r["text"] for r in rows])
                for r, v in zip(rows, vectors, strict=True):
                    r.update(vector=v.tolist(), embedded=True)
                self.table.merge_insert("name").when_matched_update_all().execute(rows)

    def search(self, query, mode="auto"):
        self.p.check()
        if not query:
            return [self.get(n) for n in self._recent()]
        require(text(query, 2048) and mode in ("auto", "vector", "fts", "hybrid"))
        if not (self.root / "db" / "tools.lance").exists():
            return []
        vector = None
        if mode != "fts":
            if self.encoder is None:
                path = self.p.grant["options"].get("bge") or managed()
                if path:
                    self.encoder = LocalBGE(path)
            if self.encoder is None:
                if mode != "auto":
                    raise ValueError("Run tracefold setup-search first")
                mode = "fts"
            else:
                self._embed_missing()
                vector = self.encoder.encode([query])[0]
                if mode == "auto":
                    mode = "hybrid"
        names = [query] if ident(query) and self.exists(query) else []
        for hit in ranked(self.table, query, vector, 3, mode):
            if hit["name"] not in names:
                names.append(hit["name"])
        return [self.get(name) for name in names[:3]]
