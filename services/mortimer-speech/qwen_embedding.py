"""Exact, read-only row lookup for a local Qwen text-embedding checkpoint.

The full vocabulary need not remain in Metal memory to look up a sentence.
Keep its original bytes in a read-only mapping and copy only requested rows.
BF16 is reinterpreted from uint16 bits, never numerically converted/quantized.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import struct

import numpy as np

KEY = "talker.model.text_embedding.weight"
DTYPES = {"BF16": ("<u2", "bfloat16"), "F16": ("<f2", "float16"), "F32": ("<f4", "float32")}


class MappedEmbedding:
    def __init__(self, path, expected_shape, expected_dtype, mx):
        self._file = None
        self._data = None
        self._mx = mx
        try:
            self._file = Path(path).open("rb")
            stat = os.fstat(self._file.fileno())
            self._signature = (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            raw = self._file.read(8)
            if len(raw) != 8:
                raise ValueError("incomplete safetensors header")
            size, = struct.unpack("<Q", raw)
            if not 2 <= size <= min(16 * 1024 * 1024, stat.st_size - 8):
                raise ValueError("invalid safetensors header size")
            header = json.loads(self._file.read(size))
            tensor = header[KEY]
            dtype = tensor["dtype"]
            numpy_dtype, mlx_dtype = DTYPES[dtype]
            self.shape = tuple(tensor["shape"])
            self.dtype = getattr(mx, mlx_dtype)
            if (len(self.shape) != 2 or min(self.shape) <= 0
                    or self.shape != tuple(expected_shape) or self.dtype != expected_dtype):
                raise ValueError("embedding layout differs from loaded model")
            begin, end = tensor["data_offsets"]
            nbytes = self.shape[0] * self.shape[1] * np.dtype(numpy_dtype).itemsize
            if not (0 <= begin < end <= stat.st_size - 8 - size and end - begin == nbytes):
                raise ValueError("invalid embedding byte range")
            self._data = np.memmap(self._file, mode="r", offset=8 + size + begin,
                                   dtype=numpy_dtype, shape=self.shape)
            self._bf16 = dtype == "BF16"
        except Exception:
            self.close()
            raise

    def __call__(self, indices):
        if self._file is None:
            raise RuntimeError("embedding source is closed")
        stat = os.fstat(self._file.fileno())
        if (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns) != self._signature:
            raise RuntimeError("embedding checkpoint changed while loaded")
        ids = np.asarray(indices)
        if not np.issubdtype(ids.dtype, np.integer):
            raise ValueError("embedding indices must be integers")
        if ids.size and (ids.min() < -self.shape[0] or ids.max() >= self.shape[0]):
            raise IndexError("embedding index outside vocabulary")
        # Own the copy: no MLX array may outlive the mapping while sharing it.
        rows = np.array(self._data[ids], copy=True)
        result = self._mx.array(rows)
        return result.view(self.dtype) if self._bf16 else result

    def close(self):
        if self._data is not None:
            self._data._mmap.close()
            self._data = None
        if self._file is not None:
            self._file.close()
            self._file = None

    def __del__(self):
        self.close()


def install(model, model_dir, mx):
    """Use only a matching local unquantized table; other layouts stay native."""
    if model_dir is None or not Path(model_dir).is_absolute():
        return False
    embedding = model.talker.model.text_embedding
    weight = getattr(embedding, "weight", None)
    if weight is None or hasattr(embedding, "scales"):
        return False
    path = Path(model_dir) / "model.safetensors"
    try:
        mapped = MappedEmbedding(path, weight.shape, weight.dtype, mx)
    except (OSError, ValueError, KeyError, TypeError):
        return False
    model.talker.model.text_embedding = mapped
    return True
