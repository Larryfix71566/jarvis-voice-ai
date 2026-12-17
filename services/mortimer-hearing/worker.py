"""Single-session local recognizer. Only framed PCM in, JSON strings out."""
import errno
import hashlib
import importlib.metadata
import json
import socket
import sys
from pathlib import Path


def verify(directory):
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 9)) not in (errno.EPERM, errno.EACCES):
            raise RuntimeError("network isolation required")
    manifest = json.loads(Path(__file__).with_name("nano.json").read_bytes())["files"]
    if directory.is_symlink():
        raise ValueError("linked model")
    files = {}
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise ValueError("linked model component")
        if not path.is_dir():
            if not path.is_file():
                raise ValueError("invalid component")
            with path.open("rb") as stream:
                files[path.relative_to(directory).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    if files != manifest:
        raise ValueError("model mismatch")
    for line in Path(__file__).with_name("requirements.txt").read_text().splitlines():
        package, version = line.split("==")
        if importlib.metadata.version(package) != version:
            raise ValueError("dependency mismatch")


def main(directory):
    verify(directory)
    import numpy as np
    from mlx_audio.stt import load
    model = load(str(directory))
    source = sys.stdin.buffer
    print(json.dumps("ready"), flush=True)
    while header := source.read(4):
        size = int.from_bytes(header, "big")
        if len(header) != 4 or not 0 < size <= 640000 or size % 2:
            return
        pcm = source.read(size)
        if len(pcm) != size:
            return
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        result = model.generate(samples, language="en", transcript_mode="verbatim",
                                sample_rate=16000, max_tokens=128)
        print(json.dumps(result.text.strip()), flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
