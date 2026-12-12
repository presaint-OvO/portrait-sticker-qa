"""Build a static, offline-capable annotation site from published sample rows."""
import csv
import io
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

WEB = Path(__file__).resolve().parents[1] / "web"
EMOTIONS = {
    "happy": "开心", "crying": "哭泣", "angry": "生气", "loving": "喜爱", "shy": "害羞",
    "surprised": "惊讶", "confused": "困惑", "tired": "疲惫", "proud": "得意",
    "emotionally_touched": "感动", "kissing": "飞吻", "upset": "委屈", "thinking": "思考",
    "excited": "兴奋", "frightened": "害怕",
}


def _write(path: Path, data: bytes):
    if path.exists() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(data)
    try:
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def build_pages(root: Path, rows: list[dict]):
    root = Path(root)
    samples = []
    seen = set()
    for row in sorted(rows, key=lambda r: r["id"]):
        key = row["id"]
        if not re.fullmatch(r"p[0-9]{4}", key) or not 1 <= int(key[1:]) <= 1000 or key in seen:
            raise ValueError(f"无效或重复的样本编号 {key!r}")
        seen.add(key)
        sample = {k: str(row[k] or "") for k in ("id", "sheet", "author", "license", "original_url", "category")}
        if not sample["sheet"]:
            raise ValueError(f"{key} 缺少图片路径")
        sample["sheet_png"] = str(row.get("sheet_png") or "")
        sample["sheet_sha256"] = str(row.get("sheet_sha256") or "")
        sample["task"] = (int(key[1:]) - 1) // 100 + 1
        samples.append(sample)

    catalog = {"emotions": list(EMOTIONS.items()), "samples": samples}
    template = (WEB / "page.html").read_text(encoding="utf-8")
    for name in ("app.js", "style.css"):
        _write(root / "web" / name, (WEB / name).read_bytes())
    for task in range(11):
        folder = root if not task else root / f"task{task:02d}"
        html = template.replace("@@ROOT@@", "../" if task else "./").replace("@@TASK@@", str(task))
        _write(folder / "index.html", html.encode())
        if task:
            stream = io.StringIO(newline="")
            writer = csv.writer(stream)
            writer.writerow(("id", "emotion", "label", "verdict", "sheet_sha256"))
            for sample in samples:
                if sample["task"] == task:
                    writer.writerows((sample["id"], code, label, "", sample["sheet_sha256"]) for code, label in EMOTIONS.items())
            _write(folder / "manifest.csv", stream.getvalue().encode("utf-8-sig"))
    payload = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
    _write(root / "catalog.js", ("window.PORTRAIT_QA = " + payload + ";\n").encode())
