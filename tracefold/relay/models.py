"""Explicit one-time download. The MCP server never fetches a model."""

import hashlib
import os
import tempfile
import urllib.request
from pathlib import Path

from ..workflows._contract import require
from .config import safe_dir

REV = "ea104dacec62c0de699686887e3f920caeb4f3e3"
BASE = "https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/" + REV + "/"
FILES = {
    "onnx/model.onnx": (
        "onnx/model_quantized.onnx",
        34014426,
        "6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4",
    ),
    "tokenizer.json": (
        "tokenizer.json",
        711396,
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    ),
}


def location():
    return Path.home().resolve(strict=True) / ".tracefold" / ("bge-" + REV)


def verify(folder):
    require(not (folder / "onnx").is_symlink())
    for name, (_, size, checksum) in FILES.items():
        path = folder / name
        require(not path.is_symlink() and path.is_file() and path.stat().st_size == size)
        with path.open("rb") as f:
            require(hashlib.file_digest(f, "sha256").hexdigest() == checksum)


def managed():
    root = location()
    if root.exists():
        verify(safe_dir(root))
        return root
    return None


def setup():
    root = location()
    safe_dir(root.parent)
    if not managed():
        with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
            folder = safe_dir(Path(tmp) / "model")
            safe_dir(folder / "onnx")
            for name, (remote, size, _) in FILES.items():
                with urllib.request.urlopen(BASE + remote, timeout=60) as response:
                    data = response.read(size + 1)
                    require(len(data) == size)
                    (folder / name).write_bytes(data)
            verify(folder)
            os.rename(folder, root)
    return root
