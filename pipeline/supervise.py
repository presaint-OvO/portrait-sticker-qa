"""Supervise the local Windows batch until every accepted sheet is published and served."""
import ctypes
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import requests
from filelock import FileLock, Timeout
from batch_control import pause_at

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".work"
LOGS = WORK / "logs"


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def save(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    temporary.replace(path)


def busy(path):
    import msvcrt
    if not path.exists():
        return False
    try:
        with path.open("r+b") as f:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    except (PermissionError, BlockingIOError):
        return True
    return False


def start(cmd, log):
    with log.open("ab") as output:
        subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                         creationflags=subprocess.CREATE_NO_WINDOW)


def remote_ready(config, rows):
    url = config["pages"].rstrip("/")
    response = requests.get(url + "/manifest.json", params={"verify": int(time.time())}, timeout=45)
    response.raise_for_status()
    live = response.json()
    if [(r["id"], r["sheet_sha256"]) for r in live] != [(r["id"], r["sheet_sha256"]) for r in rows]:
        raise RuntimeError("Pages deployment is still updating")
    for r in rows[::max(1, len(rows)-1)]:
        for endpoint in (r["task"] + "/index.html", r["sheet"]):
            check = requests.get(url + "/" + endpoint, timeout=45, stream=True)
            with check:
                check.raise_for_status()
                if not next(check.iter_content(1024), b""):
                    raise RuntimeError("Pages served an empty artifact")


def supervise():
    cfg = read(WORK / "host.json")
    os.environ["PATH"] = os.pathsep.join([*cfg["tool_dirs"], os.environ["PATH"]])
    runtime = Path(cfg["runtime"])
    workers = {
        "appearance": (WORK / "appearance-finished.json", WORK / "appearance.lock",
                       [str(runtime / ".venv/Scripts/python.exe"), "-u", "pipeline/describe_people.py"]),
        "selection": (WORK / "selection_complete.json", WORK / "selector/selector.lock",
                      [cfg["selector_python"], "-u", "pipeline/select_people.py"]),
        "generation": (WORK / "generation/finished.json", runtime / ".runtime/ComfyUI/psqa-gpu.lock",
                       [str(runtime / ".venv/Scripts/python.exe"), "-u", "pipeline/generate_batch.py", "--runtime", str(runtime)]),
    }
    last_launch = {}
    last_publish_error = 0
    while not (WORK / "finished.json").exists():
        try:
            ready = sum(1 for _ in (WORK / "completed").glob("*/complete.json"))
            limit = pause_at(WORK)
            paused = limit is not None and ready >= limit
            for name, (finish, lock, cmd) in workers.items():
                if paused and name == "generation":
                    continue
                if not finish.exists() and not busy(lock) and time.monotonic() - last_launch.get(name, -999) > 90:
                    logging.info("Launching %s", name)
                    start(cmd, LOGS / (name + "-process.log"))
                    last_launch[name] = time.monotonic()
            selected = sum(1 for _ in (WORK / "selected").glob("p*.json"))
            state = read(WORK / "publication.json") if (WORK / "publication.json").exists() else {}
            published = state.get("published", 0)
            finished = all(marker.exists() for marker, _, _ in workers.values())
            batch_size = 3 if published < 10 else 8
            if ready > published and (published == 0 or finished or paused or ready-published >= batch_size or time.time()-state.get("updated_epoch",0) >= 1200):
                if time.monotonic() - last_publish_error > 60:
                    with (LOGS / "publication.log").open("ab") as log:
                        result = subprocess.run([sys.executable, "-u", "pipeline/publish.py", "--repo", cfg["repo"]],
                                                cwd=ROOT, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
                    if result.returncode:
                        last_publish_error = time.monotonic()
                        raise RuntimeError("Publisher will retry; see publication.log")
                    state = read(WORK / "publication.json")
                    published = state["published"]
            progress = {"selected": selected, "completed": ready, "published": published,
                        "updated_epoch": int(time.time()), "pid": os.getpid()}
            if limit is not None:
                progress.update(pause_at=limit, status="syncing" if paused else "running")
            save(WORK / "progress.json", progress)
            if paused and ready == published and not busy(workers["generation"][1]):
                rows = read(ROOT / "manifest.json")
                if len(rows) != ready:
                    raise RuntimeError("Incomplete local manifest at pause point")
                remote_ready(cfg, rows)
                if pause_at(WORK) == limit:
                    progress.update(status="paused", commit=state["commit"], pages=cfg["pages"])
                    save(WORK / "progress.json", progress)
                    logging.info("Paused with all completed sheets online: %s", progress)
                    return
            if finished and published == ready == selected == read(workers["selection"][0])["accepted"] == read(workers["generation"][0])["completed"]:
                rows = read(ROOT / "manifest.json")
                if len(rows) != selected:
                    raise RuntimeError("Incomplete local manifest")
                remote_ready(cfg, rows)
                save(WORK / "finished.json", {**progress, "commit": state["commit"], "pages": cfg["pages"]})
                logging.info("Complete %s", progress)
                if cfg.get("startup_link"):
                    shortcut = Path(cfg["startup_link"])
                    expected = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup" / (cfg["task_name"] + ".lnk")
                    if shortcut.resolve() == expected.resolve():
                        shortcut.unlink(missing_ok=True)
                elif cfg.get("task_name", "").startswith("PortraitStickerQA-"):
                    subprocess.run(["schtasks", "/Delete", "/TN", cfg["task_name"], "/F"],
                                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                return
        except Exception:
            logging.exception("Supervisor check failed; retrying")
        time.sleep(25)


if __name__ == "__main__":
    LOGS.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=LOGS / "supervisor.log", encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        with FileLock(WORK / "supervisor.lock", timeout=0):
            if not (WORK / "finished.json").exists():
                # A running multi-day GPU batch requires the machine to stay awake.
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
                try:
                    supervise()
                finally:
                    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
    except Timeout:
        pass
