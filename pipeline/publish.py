"""Publish verified sheets, per-photo credits and progressively available static QA pages."""
import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from filelock import FileLock, Timeout
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".work"
DEFAULT_REPO = "presaint-OvO/portrait-sticker-qa"
PUBLISH_BATCH_SIZE = 25
FIELDS = ["id", "task", "category", "source_id", "author", "license", "original_url",
          "source_path", "revision", "source_sha256", "sheet", "sheet_png", "input_png", "sheet_sha256"]


def run(*args):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1")
    return subprocess.run(args, cwd=ROOT, env=env, check=True, capture_output=True,
                          timeout=200, text=True, encoding="utf-8", errors="replace").stdout.strip()


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", "utf-8")
    tmp.replace(path)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Releases:
    def __init__(self, repo):
        gh = shutil.which("gh") or str(Path(os.environ.get("ProgramFiles", "")) / "GitHub CLI/gh.exe")
        self.session = requests.Session()
        token = os.environ.get("GH_TOKEN") or run(gh, "auth", "token")
        self.session.headers.update({"Authorization": "Bearer " + token, "User-Agent": "portrait-sticker-qa"})
        self.repo = repo
        self.url = "https://api.github.com/repos/" + repo
        self.tags = {}

    def release(self, tag):
        if tag in self.tags:
            return self.tags[tag]
        r = self.session.get(f"{self.url}/releases/tags/{tag}", timeout=40)
        if r.status_code == 404:
            r = self.session.post(f"{self.url}/releases", json={
                "tag_name": tag, "target_commitish": "main", "name": "人物表情包 · " + tag,
                "make_latest": "false",
                "body": "同编号的 source PNG 为输入照片，4x4 PNG 为完整成品。每张照片的作者、原始链接、许可和两份文件的 SHA-256 均在 main 分支的 manifest.csv 中。图片含上游分割处理，表情由 FLUX.2 Klein 9B 生成。"
            }, timeout=60)
        r.raise_for_status()
        release = r.json()
        assets = {}
        page = 1
        while True:
            result = self.session.get(release["assets_url"], params={"per_page": 100, "page": page}, timeout=40)
            result.raise_for_status()
            part = result.json()
            assets.update({a["name"]: a for a in part})
            if len(part) < 100:
                break
            page += 1
        self.tags[tag] = release["upload_url"].split("{")[0], assets
        return self.tags[tag]

    def upload(self, tag, name, path, sha):
        upload_url, assets = self.release(tag)
        if name in assets and assets[name]["state"] == "starter":
            # A failed upload can retain the entire advertised Content-Length.
            # Recheck the exact asset before clearing a stale, uncommitted upload.
            asset_url = f"{self.url}/releases/assets/{assets[name]['id']}"
            latest = self.session.get(asset_url, timeout=40)
            if latest.status_code == 404:
                del assets[name]
            else:
                latest.raise_for_status()
                asset = latest.json()
                if asset["name"] != name or asset["id"] != assets[name]["id"]:
                    raise ValueError("Release asset changed during recovery: " + name)
                assets[name] = asset
                if asset["state"] == "starter" and not asset.get("digest"):
                    updated = datetime.fromisoformat(asset["updated_at"])
                    if (datetime.now(timezone.utc) - updated).total_seconds() < 180:
                        raise RuntimeError("Upload still pending: " + name)
                    self.session.delete(asset_url, timeout=40).raise_for_status()
                    del assets[name]
                    print("Recovered interrupted upload:", name, flush=True)
        if name not in assets:
            with path.open("rb") as f:
                r = self.session.post(upload_url, params={"name": name}, data=f,
                                      headers={"Content-Type": "image/png"}, timeout=(20, 160))
            r.raise_for_status()
            assets[name] = r.json()
        a = assets[name]
        if a.get("digest") != "sha256:" + sha or a["size"] != path.stat().st_size or a["state"] != "uploaded":
            raise ValueError("Remote asset verification failed for " + name)
        return a["browser_download_url"]


def prepare_row(info, releases):
    sample = info["id"]
    if not re.fullmatch(r"p\d{4}", sample) or not 1 <= int(sample[1:]) <= 1000:
        raise ValueError("Invalid sample id")
    src = read(WORK / "selected" / (sample + ".json"))
    original = WORK / "inputs" / (sample + ".png")
    sheet = WORK / "completed" / sample / (sample + "_4x4.png")
    if src["id"] != sample or not src["author"] or not src["original_url"].startswith(("http://", "https://")):
        raise ValueError("Incomplete photo attribution for " + sample)
    if not re.fullmatch(r"https?://creativecommons\.org/licenses/by/2\.0/?", src["license"]):
        raise ValueError("Review source license for " + sample)
    if digest(original) != info["source_sha256"] or info["source_sha256"] != src["sha256"] or digest(sheet) != info["sheet_sha256"]:
        raise ValueError("Local image verification failed for " + sample)
    if info["recipe"]["version"] != 2 or not info["appearance"]["description"].strip():
        raise ValueError("Missing 19:20 recipe or appearance record for " + sample)
    task = (int(sample[1:]) - 1) // 100 + 1
    group = ROOT / f"task{task:02d}"
    local_png = group / "png" / sheet.name
    local_png.parent.mkdir(parents=True, exist_ok=True)
    if not local_png.is_file() or digest(local_png) != info["sheet_sha256"]:
        temp_link = local_png.with_suffix(".part")
        temp_link.unlink(missing_ok=True)
        try:
            os.link(sheet, temp_link)
        except OSError:
            shutil.copyfile(sheet, temp_link)
        temp_link.replace(local_png)
    tag = f"sheets-v2-{task:02d}"
    sheet_url = releases.upload(tag, sheet.name, sheet, info["sheet_sha256"])
    source_url = releases.upload(tag, sample + "_source.png", original, info["source_sha256"])
    preview = group / "sheets" / (sample + ".webp")
    preview.parent.mkdir(exist_ok=True, parents=True)
    with Image.open(sheet) as im:
        if im.size != (2082, 2282):
            raise ValueError("Unexpected sheet size for " + sample)
        temp = preview.with_suffix(".tmp")
        im.save(temp, format="WEBP", quality=84, method=5)
        if temp.stat().st_size > 700_000:
            # Keep the static site within the Pages size budget. The release keeps the full PNG.
            im.resize((1041, 1141), Image.Resampling.LANCZOS).save(temp, format="WEBP", quality=84, method=5)
    preview.with_suffix(".tmp").replace(preview)
    return {**{k: src[k] for k in ["id", "category", "source_id", "author", "license", "original_url", "source_path", "revision"]},
            "task": f"task{task:02d}", "sheet": preview.relative_to(ROOT).as_posix(),
            "sheet_png": sheet_url, "input_png": source_url, "sheet_sha256": info["sheet_sha256"],
            "source_sha256": info["source_sha256"]}


def publish(repo):
    manifest = ROOT / "manifest.json"
    rows = read(manifest) if manifest.exists() else []
    by_id = {r["id"]: r for r in rows}
    releases = Releases(repo)
    receipt = WORK / "publication.json"
    published = read(receipt)["published"] if receipt.exists() else 0
    if len(rows) > published:
        # Finish a previous interrupted push before attempting any more uploads.
        publish_snapshot(by_id, releases)
    ready = sorted((WORK / "completed").glob("*/complete.json"))
    pending = 0
    errors = []
    network_failures = 0
    for marker in ready:
        try:
            info = read(marker)
            if by_id.get(info["id"], {}).get("sheet_sha256") == info["sheet_sha256"]:
                continue
            by_id[info["id"]] = prepare_row(info, releases)
        except (ValueError, RuntimeError, OSError) as exc:
            print(f"Deferred {marker.parent.name}: {exc}", flush=True)
            errors.append(marker.parent.name)
            if isinstance(exc, requests.RequestException):
                network_failures += 1
                if network_failures >= 3:
                    break
            continue
        network_failures = 0
        pending += 1
        if pending >= PUBLISH_BATCH_SIZE:
            publish_snapshot(by_id, releases)
            pending = 0
    if pending or not receipt.exists():
        publish_snapshot(by_id, releases)
    if errors:
        raise RuntimeError("Retry required for " + ", ".join(errors))


def publish_snapshot(by_id, releases):
    from build_pages import build_pages
    manifest = ROOT / "manifest.json"
    rows = sorted(by_id.values(), key=lambda r: r["id"])
    build_pages(ROOT, rows)
    write_json(manifest, rows)
    csv_path = ROOT / "manifest.csv"
    with csv_path.with_suffix(".tmp").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    csv_path.with_suffix(".tmp").replace(csv_path)
    public = ["manifest.json", "manifest.csv", "index.html", "web"]
    if any((ROOT / "appearances").glob("*.json")):
        public.append("appearances/*.json")
    if (ROOT / "sheets").is_dir():
        public.append("sheets")
    public.extend(sorted(p.name for p in ROOT.glob("task[0-9][0-9]") if p.is_dir()))
    # Page build may emit shared static datasets or assets at the root.
    public.extend(p.name for p in ROOT.glob("*.js"))
    public.extend(p.name for p in ROOT.glob("*.css"))
    selection = WORK / "selection_complete.json"
    if selection.exists():
        stats = read(selection)
        records = [read(f) for f in sorted((WORK / "selected").glob("p*.json"))]
        if len(records) != stats["accepted"]:
            raise ValueError("Selection manifest is incomplete")
        write_json(ROOT / "selected.json", records)
        write_json(ROOT / "screening_summary.json", stats)
        public += ["selected.json", "screening_summary.json"]
    run("git", "add", "--", *public)
    if run("git", "diff", "--cached", "--name-only"):
        run("git", "commit", "-m", f"Publish annotation pages and {len(rows)} verified sheets")
    local_head = run("git", "rev-parse", "HEAD")
    try:
        run("git", "push", "origin", "HEAD:main")
    except subprocess.TimeoutExpired:
        # The remote can already have accepted the commit when the client times out.
        print("Checking GitHub's published commit after push timeout", flush=True)
    online = releases.session.get(f"{releases.url}/git/ref/heads/main", timeout=30)
    online.raise_for_status()
    if online.json()["object"]["sha"] != local_head:
        raise RuntimeError("GitHub main has not confirmed the publication commit")
    state = {"published": len(rows), "commit": local_head, "updated_epoch": int(time.time())}
    write_json(WORK / "publication.json", state)
    print(json.dumps(state), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    args = parser.parse_args()
    try:
        with FileLock(WORK / "publish.lock", timeout=0):
            publish(args.repo)
    except Timeout:
        print("Another publisher is active.", flush=True)
    except subprocess.CalledProcessError as exc:
        print(exc.stderr, flush=True)
        raise
