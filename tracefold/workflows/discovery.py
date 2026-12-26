"""Local, single-writer discovery. Index is a hint, never a source of executable tools."""

import re
import stat
from dataclasses import dataclass
from pathlib import Path

from ._contract import ident, require, text
from ._store import Store, _private, digest


class LocalBGE:
    """Trusted local BGE-small-en-v1.5 ONNX directory. No online model loading."""

    def __init__(self, path):
        import onnxruntime as rt
        from tokenizers import Tokenizer

        path = Path(path)
        opts = rt.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        self.model = rt.InferenceSession(
            str(path / "onnx/model.onnx"), opts, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=256)
        self.tokenizer.enable_padding()

    def encode(self, texts):
        import numpy as np

        rows = self.tokenizer.encode_batch(texts)
        data = {
            field: np.asarray([getattr(t, attr) for t in rows], dtype=np.int64)
            for field, attr in [
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            ]
        }
        x = self.model.run(["last_hidden_state"], data)[0][:, 0, :]
        v = x / np.linalg.norm(x, axis=1, keepdims=True)
        require(bool(np.isfinite(v).all()))
        return v


@dataclass(frozen=True)
class Hybrid:
    encoder: LocalBGE
    limit: int = 3

    def bind(self, store, scope):
        require(type(self.limit) is int and 1 <= self.limit <= 5)
        return Registry(store, self, scope)


def descriptor(tool):
    return (
        tool["name"].replace("_", " ")
        + " "
        + tool["description"].split("Not for:")[0].removeprefix("Use only: ").strip()
    )


def ranked(table, query, vector, limit, mode="hybrid"):
    terms = " ".join(re.findall(r"[^\W_]+", query)[:64])
    if not terms:
        return []
    if mode == "hybrid":
        q = (
            table.search(query_type="hybrid", fts_columns="text", vector_column_name="vector")
            .vector(vector)
            .text(terms)
        )
    elif mode == "fts":
        q = table.search(terms, query_type="fts", fts_columns="text")
    else:
        require(mode == "vector")
        q = table.search(vector, query_type="vector")
    return q.limit(limit).to_list()[:limit]


class Registry:
    def __init__(self, store, opts, scope):
        self.scope = scope
        self.store, self.opts = store, opts
        self.root = store.root / ("search_" + store.key)
        self.table = None

    def _index(self, writing=False):
        import lancedb

        for path in (self.store.root, self.root):
            if writing:
                path.mkdir(mode=0o700, exist_ok=True)
            info = path.lstat()
            require(stat.S_ISDIR(info.st_mode))
            _private(info, 0o700)
        if self.table is None:
            db = lancedb.connect(str(self.root))
            if writing and "tools" not in db.list_tables().tables:
                import pyarrow as pa

                schema = pa.schema(
                    [
                        ("name", pa.string()),
                        ("fingerprint", pa.string()),
                        ("text", pa.string()),
                        ("vector", pa.list_(pa.float32(), 384)),
                    ]
                )
                db.create_table("tools", schema=schema)
            self.table = db.open_table("tools")
        return self.table

    def _entry(self, name):
        require(ident(name) and name != "search_tools")
        return Store(self.store.root, self.scope, ["indexed-v1", self.store.key, name])

    def get(self, name):
        (item,) = self._entry(name).load()
        require(item["tool"]["name"] == name)
        # A stale offered name is not authority, even when its private file survives.
        (row,) = (
            self._index()
            .search()
            .where(f"name = '{name}'")
            .select(["fingerprint"])
            .limit(2)
            .to_list()
        )
        require(row["fingerprint"] == digest(item))
        return item

    def add(self, item):
        name = item["tool"]["name"]
        entry = self._entry(name)
        old = entry.load()
        require(not old or old == [item])
        desc = descriptor(item["tool"])
        vector = self.opts.encoder.encode([desc])[0]
        table = self._index(writing=True)
        if not old:
            entry.add(item)
        row = dict(name=name, text=desc, vector=vector.tolist(), fingerprint=digest(item))
        table.merge_insert("name").when_matched_update_all().when_not_matched_insert_all().execute(
            [row]
        )
        if not table.list_indices():
            from lancedb.index import FTS, BTree

            table.create_index("text", config=FTS(stem=True, remove_stop_words=True))
            table.create_index("name", config=BTree())

    def search(self, query):
        require(text(query, 2048))
        table = self._index()
        k = self.opts.limit
        items = {}
        exact = []
        if ident(query) and query != "search_tools":
            # ident permits only ASCII letters/digits/underscore, no query syntax.
            exact = (
                table.search()
                .where(f"name = '{query}'")
                .select(["name", "fingerprint"])
                .limit(1)
                .to_list()
            )
        vector = self.opts.encoder.encode([query])[0]
        for hit in exact + ranked(table, query, vector, k):
            if len(items) >= k:
                break
            try:
                item = self.get(hit["name"])
                require(digest(item) == hit["fingerprint"])
                items[hit["name"]] = item
            except (OSError, ValueError, TypeError, KeyError):
                continue
        return list(items.values())