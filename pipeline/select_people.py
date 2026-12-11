"""Stream qualified upper-body portraits from the pinned ModelScope dataset."""
import argparse
import contextlib
import csv
import hashlib
import io
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
from pathlib import Path
from urllib.parse import urlparse

import cv2
import mediapipe as mp
import numpy as np
import requests
from mediapipe.tasks.python import BaseOptions, vision
from modelscope.hub.api import ModelScopeConfig
from PIL import Image, UnidentifiedImageError


ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".work"
CACHE = WORK / "selector"
HOST = "https://www.modelscope.ai"
REPO = "GoatGroup/StickerProject_train_v3"
REV = "b3c8039f7cf4ece67217d288a0263d534c360650"
RESOLVE = f"{HOST}/datasets/{REPO}/resolve/{REV}/"
TREE = f"{HOST}/api/v1/datasets/63651/repo/tree"
CATEGORIES = ("Boy", "Girl", "Man", "Woman")
POSE_URL = ("https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
            "pose_landmarker_lite/float16/1/pose_landmarker_lite.task")
POSE_SHA = "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a"
INDEX_SHA = "dc7905ea6a735ea66c0aaaf541a219c08a5e1c27b25fc7d3687c1bf5565c965c"
FACE_SHA = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
FACE_URL = ("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/"
            "models/face_detection_yunet/face_detection_yunet_2023mar.onnx")
SESSIONS = threading.local()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def put_json(path, data):
    atomic(path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


def get(url, digest=None, **kwargs):
    if not hasattr(SESSIONS, "private"):
        SESSIONS.private = requests.Session()
        for cookie in ModelScopeConfig.get_cookies() or ():
            if cookie.domain.lstrip(".") in {"www.modelscope.ai", "modelscope.ai"}:
                SESSIONS.private.cookies.set(cookie.name, cookie.value, domain="www.modelscope.ai",
                                             path=cookie.path or "/", secure=True)
        SESSIONS.public = requests.Session()
    sess = SESSIONS.private if urlparse(url).hostname == "www.modelscope.ai" else SESSIONS.public
    for attempt in range(5):
        try:
            with sess.get(url, timeout=(12, 45), **kwargs) as resp:
                resp.raise_for_status()
                data = resp.content
            if digest and sha(data) != digest:
                raise ValueError("SHA-256 mismatch")
            return data
        except (requests.RequestException, ValueError) as exc:
            if attempt == 4:
                raise
            logging.warning("Retry %s for %s (%s)", attempt + 1, urlparse(url).path, type(exc).__name__)
            time.sleep(2 ** attempt)


def asset(path, url, digest):
    if not path.exists() or sha(path.read_bytes()) != digest:
        atomic(path, get(url, digest))
    return path


def catalog(category):
    parent = f"final_images/people/{category}/segmented_image_1024px"
    path = CACHE / f"{REV}-{category}.json"
    if path.exists():
        return json.loads(path.read_bytes())
    rows = []
    page = 0
    total = None
    while total is None or len(rows) < total:
        page += 1
        payload = json.loads(get(TREE, params={"Revision": REV, "Root": parent,
                                              "PageNumber": page, "PageSize": 1000}))
        if payload["Code"] != 200:
            raise RuntimeError("Tree query failed: " + str(payload["Code"]))
        batch = payload["Data"]["Files"]
        total = payload["Data"]["TotalCount"]
        if not batch:
            raise RuntimeError("Incomplete tree response")
        rows.extend(batch)
    if len(rows) != total or len({r["Path"] for r in rows}) != total:
        raise RuntimeError("Tree pages overlap or are incomplete")
    records = []
    for r in rows:
        if (r["Type"] != "blob" or not re.fullmatch(r"[0-9a-f]{16}_[0-9a-f]{8}\.png", r["Name"])
                or r["Path"] != parent + "/" + r["Name"] or not re.fullmatch(r"[a-f0-9]{64}", r["Sha256"])):
            raise ValueError("Unexpected segmented file entry: " + r["Path"])
        records.append({"source_path": r["Path"], "category": category, "sha256": r["Sha256"],
                        "size": int(r["Size"])})
    put_json(path, records)
    return records


def candidates():
    info = {}
    path = asset(CACHE / "index.csv", RESOLVE + "metadata/index.csv", INDEX_SHA)
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if row["group"] != "person" or row["class_name"] not in CATEGORIES:
                continue
            key = row["class_name"], row["image_id"] + "_" + row["segmentation_id"]
            if key in info:
                raise ValueError(f"Ambiguous metadata key {key}")
            info[key] = row
    def ranking(record):
        # Prefer large subjects with portrait-like framing for the first batches.
        m = record["metadata"]
        if not m:
            return 99, record["source_path"]
        w = float(m["mask_bbox_w_frac"])
        h = float(m["mask_bbox_h_frac"])
        ratio = w * int(m["img_w"]) / max(1, h * int(m["img_h"]))
        return abs(ratio - 0.85) + 0.5 * (1 - h) + 0.22 * (1 - w), record["source_path"]
    with ThreadPoolExecutor(4) as pool:
        lists = list(pool.map(catalog, CATEGORIES))
    for cat, files in zip(CATEGORIES, lists):
        for rec in files:
            rec["metadata"] = info.get((cat, Path(rec["source_path"]).stem))
        files.sort(key=ranking)
    return [r for group in zip_longest(*lists) for r in group if r]


class Unsuitable(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Unsuitable(reason)


def provenance(m):
    return (m and m["sample_id"] and m["author"].strip() and
            urlparse(m["original_url"]).scheme in {"https", "http"} and
            m["license"].rstrip("/") in {"https://creativecommons.org/licenses/by/2.0",
                                        "http://creativecommons.org/licenses/by/2.0"})


def phash(rgb):
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    low = cv2.dct(small)[:8, :8].ravel()
    bits = np.packbits(low > np.median(low[1:]))
    return bits.tobytes().hex()


def face_exposure(face_rgb):
    gray = cv2.cvtColor(face_rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    lo, hi = np.percentile(gray[h//6:h*5//6, w//6:w*5//6], [10, 90])
    require(hi >= 45 or hi-lo >= 30, "severely_underexposed_face")
    return [round(float(lo),1),round(float(hi),1)]


class Screen:
    def __init__(self, yunet):
        cv2.setNumThreads(1)
        pose = asset(CACHE / "pose_landmarker_lite.task", POSE_URL, POSE_SHA)
        self.pose = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
            base_options=BaseOptions(model_asset_buffer=pose.read_bytes()),
            num_poses=1, min_pose_detection_confidence=0.45))
        if not yunet.exists() or sha(yunet.read_bytes()) != FACE_SHA:
            yunet = asset(CACHE / "face_detection_yunet_2023mar.onnx", FACE_URL, FACE_SHA)
        self.face = cv2.FaceDetectorYN.create("onnx", yunet.read_bytes(), b"", (640, 640), 0.78)

    def inspect(self, data, meta):
        try:
            with Image.open(io.BytesIO(data)) as image:
                require(image.format == "PNG" and "A" in image.getbands(), "invalid_segmentation")
                image.load()
                full_w, full_h = image.size
                alpha = image.getchannel("A")
                box = alpha.point(lambda v: 255 if v > 90 else 0).getbbox()
                require(box is not None, "empty_segmentation")
                left, top, right, bottom = box
                subject = image.crop(box).convert("RGBA")
                mask = np.asarray(subject.getchannel("A"))
                white = Image.new("RGB", subject.size, (250, 250, 250))
                white.paste(subject, mask=subject.getchannel("A"))
                rgb = np.asarray(white)
        except (UnidentifiedImageError, OSError) as exc:
            raise Unsuitable("invalid_png") from exc
        h, w = mask.shape
        scale = min(1., 640 / max(h, w))
        view = cv2.resize(rgb, (max(1, round(w*scale)), max(1, round(h*scale))), interpolation=cv2.INTER_AREA)
        # Leave context at the mask edges for heads that reach the frame boundary.
        view = cv2.copyMakeBorder(view, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=(250, 250, 250))
        self.face.setInputSize((view.shape[1], view.shape[0]))
        hits = self.face.detect(cv2.cvtColor(view, cv2.COLOR_RGB2BGR))[1]
        require(hits is not None and len(hits), "no_clear_face")
        require(len(hits) == 1, "multiple_faces")
        f = hits[0]
        confidence = float(f[-1])
        x, y = (f[:2] - 24) / scale
        fw, fh = f[2:4] / scale
        require(confidence >= .86, "low_face_confidence")
        require(min(fw, fh) * min(1, int(meta["img_w"])/full_w, int(meta["img_h"])/full_h) >= 55,
                "insufficient_native_face_pixels")
        require(y >= -.12*fh and x >= -.07*fw and x+fw <= w+.07*fw, "clipped_face")
        require(fh/h >= .215 and y/h < .47, "subject_framing")
        pts = (f[4:14].reshape(-1, 2)-24)/scale
        ex = float(np.linalg.norm(pts[0]-pts[1]))
        require(ex >= .26*fw and abs(pts[0,1]-pts[1,1]) <= .55*ex, "face_orientation")
        x0, y0, x1, y1 = max(0,int(x)), max(0,int(y)), min(w,math.ceil(x+fw)), min(h,math.ceil(y+fh))
        require(x1>x0 and y1>y0, "invalid_face_box")
        face = rgb[y0:y1, x0:x1]
        require(np.mean(mask[y0:y1, x0:x1]>90) >= .85, "face_mask_incomplete")
        exposure = face_exposure(face)
        gray = cv2.cvtColor(cv2.resize(face, (96, 96), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
        sharpness = float(cv2.Laplacian(gray[10:86,10:86],cv2.CV_32F).var())
        require(sharpness >= 28, "blurred_face")
        result = self.pose.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=view))
        require(result.pose_landmarks, "no_upper_body_pose")
        lm = result.pose_landmarks[0]
        def xy(i):
            return np.array([(lm[i].x*view.shape[1]-24)/scale, (lm[i].y*view.shape[0]-24)/scale])
        shoulders = sorted((xy(11), xy(12)), key=lambda p: p[0])
        a,b = shoulders
        require(min(lm[i].visibility for i in (11,12)) >= .70, "shoulder_occluded")
        require(np.linalg.norm(xy(0)-pts[2]) <= .4*fh, "pose_face_mismatch")
        span = float(b[0]-a[0])
        center = (a+b)*.5
        require(.85*fw < span < 4.3*fw and abs(a[1]-b[1]) < .52*span and
                .12*fh < center[1]-(y+fh*.5) < 1.9*fh and
                a[0]-.18*fw < x+.5*fw < b[0]+.18*fw, "upper_body_geometry")
        def coverage(cx, cy, rx, ry):
            x0, y0 = int(cx-rx), int(cy-ry)
            x1, y1 = math.ceil(cx+rx),math.ceil(cy+ry)
            if x0<0 or y0<0 or x1>w or y1>h or x1<=x0 or y1<=y0:
                return 0.
            return float(np.mean(mask[y0:y1,x0:x1]>90))
        shoulder_alpha = [coverage(*p, max(2,.04*span), max(2,.04*span)) for p in shoulders]
        require(min(shoulder_alpha) >= .55, "shoulder_outside_mask")
        chest_y = center[1]+max(.38*fh, .22*span)
        chest_alpha = coverage(center[0], chest_y, .28*span, .09*fh)
        require(chest_alpha >= .82, "chest_incomplete")
        crop = [int(max(0,min(x-.47*fw,a[0]-.23*span)))+left,
                int(max(0,min(y-.58*fh, y*.48)))+top,
                math.ceil(min(w,max(x+1.47*fw,b[0]+.23*span)))+left,
                math.ceil(min(h,chest_y+.27*fh))+top]
        cx0,cy0,cx1,cy1 = crop
        return {"image_size":[full_w,full_h], "mask_xyxy":list(box), "crop_xyxy":crop,
                "face_xyxy":[x0+left,y0+top,x1+left,y1+top],
                "face_confidence":round(confidence,4), "face_sharpness":round(sharpness,2),
                "face_luma_p10_p90":exposure,
                "face_height_fraction":round(float(fh/h),4),
                "shoulder_xy":[[round(float(v[0])+left,1),round(float(v[1])+top,1)] for v in shoulders],
                "shoulder_visibility":[round(float(lm[i].visibility),4) for i in (11,12)],
                "shoulder_mask_coverage":shoulder_alpha, "chest_mask_coverage":chest_alpha,
                "portrait_phash":phash(rgb[cy0-top:cy1-top,cx0-left:cx1-left]),
                "face_phash":phash(face)}


def run(args):
    for folder in (CACHE, WORK/"selected", WORK/"inputs", WORK/"logs"):
        folder.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=WORK/"logs"/"selection.log",level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    # OS releases this lock on exit, including crashes.
    from filelock import FileLock
    with FileLock(CACHE/"selector.lock",timeout=0):
        execute(args)


def qualify(ident, row, data, screen, images, hashes, fingerprints):
    m = row["metadata"]
    require(data is not None and provenance(m), "missing_provenance")
    require(row["sha256"] not in hashes and m["image_id"] not in images, "duplicate_source")
    measure = screen.inspect(data,m)
    ph,fh = (int(measure[k],16) for k in ("portrait_phash","face_phash"))
    require(not any((ph^p).bit_count()<=6 and (fh^f).bit_count()<=9
                    for p,f in fingerprints), "near_duplicate")
    out = {k:row[k] for k in ("category","sha256","source_path")}
    out.update({k:m[k] for k in ("author","original_url","license","image_id","segmentation_id")})
    out.update(id=ident,revision=REV,source_id=m["sample_id"],screening=measure)
    return out


def execute(args):
    items = candidates()
    by_path = {r["source_path"]:r for r in items}
    ledger = sqlite3.connect(CACHE/"decisions.sqlite")
    ledger.execute("CREATE TABLE IF NOT EXISTS decisions (path TEXT PRIMARY KEY, status TEXT, reason TEXT, id TEXT)")
    screened = {}
    images, hashes, fingerprints = set(), set(), []
    def register(rec):
        images.add(rec["image_id"])
        hashes.add(rec["sha256"])
        fingerprints.append(tuple(int(rec["screening"][k],16) for k in ("portrait_phash","face_phash")))
        screened[rec["source_path"]] = rec["id"]
    def decision(path,status,reason="",ident=""):
        with ledger:
            ledger.execute("INSERT OR REPLACE INTO decisions VALUES(?,?,?,?)",(path,status,reason,ident))
    for n,p in enumerate(sorted((WORK/"selected").glob("p*.json")),1):
        rec = json.loads(p.read_bytes())
        ident = f"p{n:04d}"
        upstream = by_path[rec["source_path"]]
        m = upstream["metadata"]
        if (rec["id"] != ident or p.stem != ident or rec["revision"] != REV or
                rec["sha256"] != upstream["sha256"] or rec["source_path"] in screened or
                not provenance(m) or rec["source_id"] != m["sample_id"] or
                rec["category"] != upstream["category"] or
                any(rec[k] != m[k] for k in ("author","license","original_url","image_id","segmentation_id"))):
            raise ValueError(f"Invalid selected record {p}")
        input_path = WORK/"inputs"/(ident+".png")
        if not input_path.exists() or sha(input_path.read_bytes()) != rec["sha256"]:
            atomic(input_path,get(RESOLVE+rec["source_path"],rec["sha256"]))
        register(rec)
        decision(rec["source_path"], "accepted", ident=ident)
    if [row[0] for row in ledger.execute("SELECT path FROM decisions WHERE status='accepted'") if row[0] not in screened]:
        raise RuntimeError("Accepted decision has no matching record")
    done = {row[0] for row in ledger.execute("SELECT path FROM decisions WHERE status IN ('accepted','rejected')")}
    items_left = [r for r in items if r["source_path"] not in done]
    logging.info("Catalog %s. Verified %s selected; %s candidates remaining.", len(items), len(screened), len(items_left))
    screen = Screen(args.yunet)

    def fetch(r):
        if not provenance(r["metadata"]):
            return None
        return get(RESOLVE+r["source_path"],r["sha256"])

    with contextlib.closing(screen.pose), ThreadPoolExecutor(args.downloads) as pool:
        while len(screened) < args.target and items_left:
            pending = deque()
            it = iter(items_left)
            failures = []
            while len(screened) < args.target:
                while len(pending) < args.downloads*2:
                    rec = next(it,None)
                    if rec is None:
                        break
                    pending.append((rec,pool.submit(fetch,rec)))
                if not pending:
                    break
                r, future = pending.popleft()
                path = r["source_path"]
                try:
                    data = future.result()
                except (requests.RequestException,ValueError) as exc:
                    decision(path,"retry",type(exc).__name__)
                    failures.append(r)
                    logging.error("Download deferred: %s (%s)",path,type(exc).__name__)
                    continue
                ident = f"p{len(screened)+1:04d}"
                try:
                    out = qualify(ident, r, data, screen, images, hashes, fingerprints)
                except Unsuitable as e:
                    decision(path,"rejected",str(e))
                    continue
                atomic(WORK/"inputs"/(ident+".png"),data)
                put_json(WORK/"selected"/(ident+".json"),out)
                register(out)
                decision(path,"accepted",ident=ident)
                logging.info("Accepted %s %s %s",ident,r["category"],path)
            for _,future in pending:
                future.cancel()
            items_left = failures
            if failures and len(screened) < args.target:
                logging.warning("Retrying %d unresolved candidates in 60 seconds",len(failures))
                time.sleep(60)
    counts = dict(ledger.execute("SELECT reason,count(*) FROM decisions WHERE status='rejected' GROUP BY reason"))
    unresolved = ledger.execute("SELECT count(*) FROM decisions WHERE status='retry'").fetchone()[0]
    if len(screened) < args.target and len(screened)+sum(counts.values())!=len(items):
        raise RuntimeError("Catalog not exhausted")
    report = {"accepted":len(screened),"target":args.target,"revision":REV,"eligible_files":len(items),
              "by_category":dict(Counter(by_path[p]["category"] for p in screened)),
              "rejected_by_reason":counts,"unresolved_downloads":unresolved,
              "stop_reason":"target_met" if len(screened)>=args.target else "catalog_exhausted"}
    put_json(WORK/"selection_complete.json",report)
    logging.info("Selection complete %s",report)
    ledger.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target",type=int,default=1000,choices=range(1,1001),metavar="1..1000")
    parser.add_argument("--downloads",type=int,default=8,choices=range(1,33),metavar="1..32")
    parser.add_argument("--yunet",type=Path,default=ROOT/"pipeline/renderer/assets/face_detection_yunet_2023mar.onnx")
    try:
        run(parser.parse_args())
    except Exception:
        logging.exception("Selection interrupted")
        raise
