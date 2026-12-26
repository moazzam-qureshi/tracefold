"""One private POSIX directory under trusted parents, one serial writer. No trace store."""

import json
import os
import stat
from hashlib import sha256
from tempfile import NamedTemporaryFile

from ._contract import encode, require

LIMIT = 524288


def digest(value):
    return sha256(encode(value)).hexdigest()


def _private(info, mode):
    require(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == mode)


class Store:
    def __init__(self, path, scope, menu):
        self.key = digest(["workflow-v1", vars(scope), menu])
        self.root = path.absolute()
        self.file = self.root / (self.key + ".json")

    def load(self):
        self.root.mkdir(mode=0o700, exist_ok=True)
        info = self.root.lstat()
        require(stat.S_ISDIR(info.st_mode))
        _private(info, 0o700)
        try:
            fd = os.open(self.file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return []
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            _private(info, 0o600)
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= LIMIT)
            data = stream.read(LIMIT + 1)
        require(len(data) <= LIMIT)
        obj = json.loads(data)
        items = obj["items"]
        require(type(items) is list and len(items) <= 24 and self._pack(items) == data)
        return items

    def _pack(self, items):
        # Detect corruption and accidental cross-namespace copies. Not an authentication tag.
        return encode(dict(items=items, checksum=digest([self.key, items])))

    def add(self, item):
        items = self.load()
        require(len(items) < 24 and all(x["tool"]["name"] != item["tool"]["name"] for x in items))
        data = self._pack([*items, item])
        require(len(data) <= LIMIT)
        with NamedTemporaryFile(dir=self.root, delete=False) as out:
            try:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
                os.replace(out.name, self.file)
            except BaseException:
                os.unlink(out.name)
                raise
