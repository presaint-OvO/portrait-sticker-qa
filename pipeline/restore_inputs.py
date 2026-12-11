"""Restore the exact numbered inputs from the public selection manifest."""
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".work"


def restore(record, released):
    ident = record["id"]
    if not re.fullmatch(r"p[0-9]{4}", ident):
        raise ValueError(ident)
    entry = WORK / "selected" / (ident + ".json")
    if entry.exists() and json.loads(entry.read_text("utf-8-sig")) != record:
        raise ValueError(f"Conflicting local selection for {ident}")
    image = WORK / "inputs" / (ident + ".png")
    if not image.exists() or hashlib.sha256(image.read_bytes()).hexdigest() != record["sha256"]:
        if ident in released:
            result = requests.get(released[ident]["input_png"], timeout=120)
        else:
            from modelscope.hub.api import ModelScopeConfig
            url = "https://www.modelscope.ai/datasets/GoatGroup/StickerProject_train_v3/resolve/"
            result = requests.get(url + record["revision"] + "/" + record["source_path"],
                                  cookies=ModelScopeConfig.get_cookies(), timeout=120)
        result.raise_for_status()
        if hashlib.sha256(result.content).hexdigest() != record["sha256"]:
            raise ValueError(f"Source checksum mismatch for {ident}")
        temp = image.with_suffix(".part")
        temp.write_bytes(result.content)
        temp.replace(image)
    temp = entry.with_suffix(".part")
    temp.write_text(json.dumps(record, ensure_ascii=False, indent=2), "utf-8")
    temp.replace(entry)


if __name__ == "__main__":
    for name in ("inputs", "selected"):
        (WORK / name).mkdir(parents=True, exist_ok=True)
    rows = json.loads((ROOT / "selected.json").read_text("utf-8"))
    published = {r["id"]: r for r in json.loads((ROOT / "manifest.json").read_text("utf-8"))}
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda r: restore(r, published), rows))
    stats = json.loads((ROOT / "screening_summary.json").read_text("utf-8"))
    if len(rows) != stats["accepted"]:
        raise ValueError("Incomplete selection manifest")
    tmp = WORK / "selection_complete.tmp"
    tmp.write_text(json.dumps(stats, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(WORK / "selection_complete.json")
    print(f"Verified {len(rows)} original inputs.")
