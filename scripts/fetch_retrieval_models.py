"""Download pinned local BGE models. Only fetch safetensors, configuration and tokenizer files."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
from urllib.request import urlopen

MODELS = {
    "bge-small-zh-v1.5": ("7999e1d3359715c523056ef9478215996d62a620",
                          "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"),
    "bge-reranker-base": ("2cfc18c9415c912f9d8155881c133215df768a70",
                          "ced967c45fd1902eb92716c9ceeca7c95a936770ea9db611f5a841b926e33fbd"),
}


def download(name, root):
    revision, weight_hash = MODELS[name]
    folder = root / name
    folder.mkdir(exist_ok=True, parents=True)
    with urlopen(f"https://huggingface.co/api/models/BAAI/{name}/revision/{revision}?blobs=true",
                 timeout=30) as response:
        files = {item["rfilename"]: item for item in json.load(response)["siblings"]}
    for filename in ("config.json", "tokenizer_config.json", "special_tokens_map.json",
                     "tokenizer.json", "model.safetensors"):
        meta = files[filename]
        dest = folder / filename
        expected = weight_hash if filename == "model.safetensors" else meta.get("lfs", {}).get("sha256")

        def verified(path):
            if not path.exists() or path.stat().st_size != meta["size"]:
                return False
            with path.open("rb") as stream:
                if expected:
                    return hashlib.file_digest(stream, "sha256").hexdigest() == expected
                blob = f"blob {meta['size']}\0".encode() + stream.read()
                return hashlib.sha1(blob).hexdigest() == meta["blobId"]

        if verified(dest):
            continue
        tmp = dest.with_suffix(dest.suffix + ".part")
        for host in (f"https://huggingface.co/BAAI/{name}/resolve/{revision}/",
                     f"https://modelscope.cn/models/BAAI/{name}/resolve/master/"):
            try:
                with urlopen(host + filename, timeout=55) as response, tmp.open("wb") as stream:
                    shutil.copyfileobj(response, stream, length=1024 * 1024)
                if not verified(tmp):
                    raise ValueError("content verification failed")
                tmp.replace(dest)
                print(name, filename, meta["size"], flush=True)
                break
            except (OSError, ValueError) as exc:
                print(name, filename, type(exc).__name__, flush=True)
        else:
            raise RuntimeError(f"Could not fetch verified {name}/{filename}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2] / "models")
    options = parser.parse_args()
    for model in MODELS:
        download(model, options.root)
