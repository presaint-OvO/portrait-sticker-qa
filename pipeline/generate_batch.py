"""Generate sheets with the approved 19:20 two-reference anchor and a per-photo description."""

import argparse
import logging
import os
import re
import shutil
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageFont, ImageOps

from batch_control import pause_at
from renderer import comfy, imaging
from renderer.storage import WorkerBusy, checkpoint, fingerprint, group_order, lock, now, png, read, sha, valid, write


ROOT = Path(__file__).resolve().parents[1]
ASSETS = imaging.ASSETS
ANCHOR_DIGEST = "8c62234bcfa66aeba60c3f9142f22a4c7024f64666a8d155d1f3f465d2447524"
ID = re.compile(r"p[0-9]{4,}")


def person_key(config, appearance):
    # Cache policy changes scheduling only. Preserve the original checkpoint keys
    # while saving the actual ComfyUI argv in each sheet's recipe.
    runtime = config["runtime"]
    argv = runtime["argv"]
    if argv[-len(comfy.CACHE_ARGS):] == comfy.CACHE_ARGS:
        runtime = dict(runtime, argv=argv[:-len(comfy.CACHE_ARGS)] + ["--cache-none"])
    return fingerprint([dict(config, runtime=runtime), appearance])


def recipe(model_root, font_path, runtime):
    assets = {p.relative_to(ASSETS).as_posix(): sha(p) for p in sorted(ASSETS.rglob("*"))
              if p.is_file() and p.suffix in {".txt", ".json", ".onnx", ".png"}}
    if assets["neutral_prompt.txt"] != ANCHOR_DIGEST or assets["style_reference.png"] != "fbb4127177c0bd89a73066d295c105931b89b79d891c7046964b893e366f1624":
        raise ValueError("The approved 19:20 anchor assets do not match")
    for model in read(ASSETS / "models.lock.json"):
        file = model_root / model["destination"]
        if file.stat().st_size != model["size"] or sha(file) != model["sha256"]:
            raise ValueError(f"Model checksum mismatch: {model['destination']}")
    return {"version": 2, "assets": assets, "font_sha256": sha(font_path),
            "imaging_sha256": sha(Path(imaging.__file__)), "runtime": runtime}


def stage_copy(source, dest):
    if valid(dest, sha(source)):
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_suffix(".copy")
    shutil.copyfile(source, temporary)
    temporary.replace(dest)


def draw_stage(comfy_path, folder, prefix, kind, reference, prompt, settings, recipe_key):
    evidence = folder / "evidence" / kind
    path = evidence / "tile.json"
    ref_hash = sha(reference)
    key = fingerprint([recipe_key, kind, ref_hash, prompt, settings])
    target = folder / (kind + ".png")
    if path.exists():
        record = checkpoint(path)
        if (record.get("fingerprint") == key and valid(target, record.get("output_sha256"))
                and valid(evidence / "generation.json", record.get("generation_evidence_sha256"))
                and valid(evidence / "cutout.json", record.get("cutout_evidence_sha256"))):
            return record
    logging.info("%s %s started", folder.name, kind)
    ref_file = comfy_path / "input" / prefix / reference.name
    stage_copy(reference, ref_file)
    workflow = "neutral" if kind == "neutral" else "expression"
    graph = read(ASSETS / "workflows" / (workflow + ".json"))
    if kind == "neutral":
        with Image.open(ASSETS / "style_reference.png") as guide:
            style = ImageOps.pad(guide.convert("RGB"), (768, 768), method=Image.Resampling.LANCZOS, color="white")
            style.save(ref_file.with_name("style.png"))
        graph["21"]["inputs"]["image"] = f"{prefix}/style.png"
    graph["1"]["inputs"]["image"] = f"{prefix}/{reference.name}"
    graph["5"]["inputs"]["text"] = prompt
    graph["17"]["inputs"]["filename_prefix"] = f"{prefix}/{kind}/generated"
    raw, generated = comfy.execute(comfy_path, graph, fingerprint([key, "generation"]),
                                   evidence / "generation.json", "17", "RGB")
    raw_input = ref_file.with_name(kind + "_raw.png")
    stage_copy(raw, raw_input)
    cut_graph = read(ASSETS / "workflows/cutout.json")
    cut_graph["1"]["inputs"]["image"] = f"{prefix}/{raw_input.name}"
    cut_graph["6"]["inputs"]["filename_prefix"] = f"{prefix}/{kind}/cutout"
    cut, cutout = comfy.execute(comfy_path, cut_graph, fingerprint([key, "cutout", generated["output_sha256"]]),
                                evidence / "cutout.json", "6", "RGBA")
    temporary = target.with_suffix(".part.png")
    imaging.present(raw, cut, temporary, settings, keep_symbols=kind != "neutral")
    digest = png(temporary, (768, 768), "RGB")
    temporary.replace(target)
    record = {"fingerprint": key, "reference_sha256": ref_hash, "output_sha256": digest,
              "generation_sha256": generated["output_sha256"], "cutout_sha256": cutout["output_sha256"],
              "generation_evidence_sha256": sha(evidence / "generation.json"),
              "cutout_evidence_sha256": sha(evidence / "cutout.json"), "finished_at": now()}
    write(path, record)
    logging.info("%s %s verified", folder.name, kind)
    return record


def remove_verified(path, digest, owned):
    path = path.resolve()
    if not path.is_relative_to(owned.resolve()):
        raise ValueError(f"Unexpected transient path: {path}")
    if path.exists():
        if not valid(path, digest):
            raise ValueError(f"Cleanup checksum mismatch: {path}")
        path.unlink()


def cleanup(comfy_path, folder, prefix, kinds):
    inputs = comfy_path / "input" / prefix
    outputs = comfy_path / "output" / prefix
    if not (inputs.exists() or outputs.exists()):
        return
    for kind in kinds:
        directory = folder / "evidence" / kind
        for stage in ("generation", "cutout"):
            job = read(directory / (stage + ".json"))
            result = comfy.output_path(comfy_path, job)
            remove_verified(result, job["output_sha256"], outputs)
            if stage == "generation":
                remove_verified(inputs / (kind + "_raw.png"), job["output_sha256"], inputs)
        subfolder = outputs / kind
        if subfolder.exists() and not any(subfolder.iterdir()):
            subfolder.rmdir()
    for name in ("anchor_input.png", "neutral.png"):
        remove_verified(inputs / name, sha(folder / name), inputs)
    (inputs / "style.png").unlink(missing_ok=True)
    for subfolder in (inputs, outputs):
        if subfolder.exists() and not any(subfolder.iterdir()):
            subfolder.rmdir()


def verified(folder, marker, source_hash, recipe_key, kinds):
    if not (marker.get("source_sha256") == source_hash and marker.get("recipe_fingerprint") == recipe_key
            and set(marker.get("stage_fingerprints", {})) == set(kinds)
            and set(marker.get("stage_evidence_sha256", {})) == set(kinds)):
        return False
    sheet = folder / (folder.name + "_4x4.png")
    for kind in kinds:
        directory = folder / "evidence" / kind
        proof = directory / "tile.json"
        if not valid(proof, marker["stage_evidence_sha256"][kind]):
            return False
        tile = checkpoint(proof)
        if not (tile.get("fingerprint") == marker["stage_fingerprints"][kind]
                and valid(folder / (kind + ".png"), tile.get("output_sha256"))
                and valid(directory / "generation.json", tile.get("generation_evidence_sha256"))
                and valid(directory / "cutout.json", tile.get("cutout_evidence_sha256"))):
            return False
    return (valid(sheet, marker.get("sheet_sha256")) and valid(folder / "input.png", marker.get("input_sha256"))
            and valid(folder / "anchor_input.png", marker.get("anchor_input_sha256")))


def generate(work, comfy_path, namespace, ident, config, font, appearance):
    source = work / "inputs" / (ident + ".png")
    metadata = read(work / "selected" / (ident + ".json"))
    source_hash = sha(source)
    if source_hash != metadata["sha256"]:
        raise ValueError(f"{ident}: selected source SHA-256 mismatch")
    if appearance["source_sha256"] != source_hash or not appearance["description"].strip():
        raise ValueError(f"{ident}: invalid appearance record")
    recipe_key = person_key(config, appearance)
    folder = work / "completed" / ident
    folder.mkdir(parents=True, exist_ok=True)
    prefix = f"psqa/{namespace}/{ident}"
    marker_path = folder / "complete.json"
    emotions = read(ASSETS / "emotions.json")
    kinds = ["neutral", *emotions]
    if marker_path.exists():
        if verified(folder, checkpoint(marker_path), source_hash, recipe_key, kinds):
            cleanup(comfy_path, folder, prefix, kinds)
            return
        marker_path.replace(folder / "invalidated.json")
    photo, reference, framing = imaging.prepare_photo(source, None, None)
    for image, name in ((photo, "input"), (reference, "anchor_input")):
        path = folder / (name + ".png")
        tmp = path.with_suffix(".part.png")
        image.save(tmp)
        tmp.replace(path)
    logging.info("%s photo crop %s", ident, framing)
    prompt = (ASSETS / "neutral_prompt.txt").read_text(encoding="utf-8").format(
        person=appearance["description"], possessive=appearance["possessive"])
    settings = read(ASSETS / "presentation.json")
    neutral = draw_stage(comfy_path, folder, prefix, "neutral", folder / "anchor_input.png",
                         prompt, settings, recipe_key)
    stage_keys = {"neutral": neutral["fingerprint"]}
    # All expressions share the same immutable anchor. Stage it before submitting
    # independent jobs so CPU compositing can overlap the serial GPU queue.
    anchor = folder / "neutral.png"
    stage_copy(anchor, comfy_path / "input" / prefix / anchor.name)
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {kind: pool.submit(draw_stage, comfy_path, folder, prefix, kind, anchor,
                                  spec["prompt"], settings, recipe_key)
                for kind, spec in emotions.items()}
        for kind, job in jobs.items():
            stage_keys[kind] = job.result()["fingerprint"]
    sheet = imaging.make_sheet(folder, emotions, font)
    digest = png(sheet, (2082, 2282), "RGB")
    marker = {"id": ident, "sheet": sheet.name, "sheet_sha256": digest, "source_sha256": source_hash,
              "input_sha256": sha(folder / "input.png"), "anchor_input_sha256": sha(folder / "anchor_input.png"),
              "anchor_sha256": neutral["output_sha256"], "anchor_template_sha256": ANCHOR_DIGEST, "framing": framing,
              "recipe_fingerprint": recipe_key, "recipe": config, "appearance": appearance, "stage_fingerprints": stage_keys,
              "stage_evidence_sha256": {k: sha(folder / "evidence" / k / "tile.json") for k in kinds},
              "finished_at": now()}
    if not verified(folder, marker, source_hash, recipe_key, kinds):
        raise RuntimeError(f"{ident}: assembled sheet or tile evidence changed during verification")
    # A crash during cleanup can be resumed from the verified tile checkpoints.
    cleanup(comfy_path, folder, prefix, kinds)
    write(marker_path, marker)
    logging.info("%s sheet ready %s", ident, digest)


def pause_if_ready(work, completed):
    limit = pause_at(work)
    if limit is None or len(completed) < limit:
        return False
    status = {"worker_pid": os.getpid(), "status": "paused", "pause_at": limit,
              "completed": len(completed), "updated_at": now()}
    write(work / "generation" / "status.json", status)
    logging.info("Paused after %s complete sheets", len(completed))
    return True


def run(work, runtime, font_path):
    comfy_path = runtime / ".runtime/ComfyUI"
    if not (comfy_path / "main.py").is_file():
        raise ValueError(f"Missing ComfyUI in {runtime}")
    state = work / "generation"
    state.mkdir(exist_ok=True, parents=True)
    with lock(comfy_path / "psqa-gpu.lock"):
        # This worker is the sole writer of complete.json while holding the GPU lock.
        # Count existing sheets even when checkpoint verification is still in progress.
        completed = {p.parent.name for p in (work / "completed").glob("*/complete.json")}
        if pause_if_ready(work, completed):
            return
        instance = state / "instance.json"
        if not instance.exists():
            write(instance, {"namespace": uuid.uuid4().hex[:12]})
        namespace = read(instance)["namespace"]
        if not re.fullmatch(r"[0-9a-f]{12}", namespace):
            raise ValueError("Invalid GPU work directory namespace")
        logging.info("Worker %s verifying model locks", os.getpid())
        config = recipe(comfy_path / "models", font_path, comfy.server(comfy_path, work / "logs"))
        logging.info("Verified CUDA runtime %s and frozen assets", config["runtime"])
        font = ImageFont.truetype(str(font_path), 27)
        kinds = ["neutral", *read(ASSETS / "emotions.json")]
        done, retry = {}, {}
        last_wait_status = 0
        while True:
            if pause_if_ready(work, completed):
                return
            selected = sorted((p for p in (work / "selected").glob("*.json") if ID.fullmatch(p.stem)),
                              key=group_order)
            for info in selected:
                ident = info.stem
                src = work / "inputs" / (ident + ".png")
                if not src.is_file() or retry.get(ident, 0) > time.monotonic():
                    continue
                appearance_path = ROOT / "appearances" / (read(info)["sha256"] + ".json")
                if not appearance_path.is_file():
                    continue
                signature = (src.stat().st_size, src.stat().st_mtime_ns, info.stat().st_mtime_ns,
                             appearance_path.stat().st_mtime_ns)
                if done.get(ident) == signature:
                    continue
                done.pop(ident, None)
                try:
                    comfy.server(comfy_path, work / "logs")
                    write(state / "status.json", {"worker_pid": os.getpid(), "status": "processing",
                                                  "id": ident, "completed": len(done), "updated_at": now()})
                    generate(work, comfy_path, namespace, ident, config, font, read(appearance_path))
                    completed.add(ident)
                    done[ident] = signature
                    retry.pop(ident, None)
                except Exception:
                    if not (work / "completed" / ident / "complete.json").is_file():
                        completed.discard(ident)
                    logging.exception("%s failed; checkpoint retry in 45 seconds", ident)
                    retry[ident] = time.monotonic() + 45
                break
            else:
                sentinel = work / "selection_complete.json"
                if sentinel.exists() and len(selected) == read(sentinel)["accepted"] and all(p.stem in done for p in selected):
                    # Recheck durable artifacts from the first person through the last.
                    # This also catches a file moved or edited during a multi-day run.
                    for info in selected:
                        folder = work / "completed" / info.stem
                        source = work / "inputs" / (info.stem + ".png")
                        source_hash = read(info)["sha256"]
                        recipe_key = person_key(config, read(ROOT / "appearances" / (source_hash + ".json")))
                        if not (valid(source, source_hash)
                                and verified(folder, checkpoint(folder / "complete.json"), source_hash, recipe_key, kinds)):
                            logging.error("%s failed final integrity check; queued for recovery", info.stem)
                            done.pop(info.stem)
                    if any(p.stem not in done for p in selected):
                        continue
                    logging.info("All %s selected sheets verified", len(selected))
                    write(state / "finished.json", {"completed": len(selected), "finished_at": now()})
                    write(state / "status.json", {"worker_pid": os.getpid(), "status": "finished",
                                                  "completed": len(done), "updated_at": now()})
                    return
                if time.monotonic() - last_wait_status > 30:
                    write(state / "status.json", {"worker_pid": os.getpid(), "status": "waiting",
                                                  "completed": len(done), "updated_at": now()})
                    last_wait_status = time.monotonic()
                time.sleep(3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=ROOT / ".work")
    parser.add_argument("--runtime", type=Path, default=os.environ.get("STICKER_RUNTIME"),
                        help="Existing project with .venv and .runtime/ComfyUI")
    parser.add_argument("--font", type=Path, default=Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc")
    args = parser.parse_args()
    if args.runtime is None:
        parser.error("Specify --runtime or STICKER_RUNTIME")
    work = args.work.resolve()
    (work / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=work / "logs/generation.log", encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    while True:
        try:
            run(work, args.runtime.resolve(), args.font.resolve())
            return
        except WorkerBusy:
            logging.info("A worker holds the GPU lock; this invocation exits")
            return
        except Exception:
            logging.exception("Worker interrupted; restarting in 30 seconds")
        time.sleep(30)


if __name__ == "__main__":
    main()
