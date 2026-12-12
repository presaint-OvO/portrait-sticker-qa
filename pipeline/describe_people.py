"""Fill the historical anchor template's appearance slot from the actual input photo."""
import os
from pathlib import Path

from PIL import Image, ImageOps
from renderer.storage import WorkerBusy, lock, read, sha, write


ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".work"
MODEL = "Qwen/Qwen3-VL-2B-Instruct"
REVISION = "89644892e4d85e24eaac8bacfd4f463576704203"
REQUEST = (
    "Describe the visible person for an illustrator in two short factual English sentences. "
    "Include visible hairline, hair length, shape and color, facial hair or glasses if present, "
    "and the actual shirt color, pattern, collar or neckline. Mention visible headwear, jewelry or "
    "a held object only when clearly present. If skin is exposed at the neck say so. "
    "Omit uncertain details, mood, gestures, background and camera angle. Output the description only."
)


def describe():
    todo = []
    for path in sorted((WORK / "selected").glob("p*.json")):
        meta = read(path)
        dest = ROOT / "appearances" / (meta["sha256"] + ".json")
        if not dest.exists():
            todo.append((meta, dest))
    if todo:
        import torch
        from huggingface_hub import snapshot_download
        from transformers import AutoProcessor, Qwen3VLForConditionalGeneration

        torch.set_num_threads(min(8, os.cpu_count() or 1))
        cache = WORK / "models/qwen3-vl-2b"
        weights = cache / "model.safetensors"
        if not weights.is_file():
            snapshot_download(MODEL, revision=REVISION, local_dir=cache,
                              allow_patterns=["*.safetensors", "*.txt", "*.json"])
        if sha(weights) != "7de1838c87a5349b016c26a1c3f7d2bc400a3d485f95ef39a7059ffd734977a0":
            raise ValueError("Appearance model hash mismatch")
        model_dir = cache
        processor = AutoProcessor.from_pretrained(model_dir, local_files_only=True)
        model = Qwen3VLForConditionalGeneration.from_pretrained(
            model_dir, dtype=torch.float32, local_files_only=True).eval()
        for meta, dest in todo:
            source = WORK / "inputs" / (meta["id"] + ".png")
            if sha(source) != meta["sha256"]:
                raise ValueError(f"Source hash mismatch: {source}")
            with Image.open(source) as opened:
                rgba = ImageOps.exif_transpose(opened).convert("RGBA")
                photo = Image.new("RGB", rgba.size, "white")
                photo.paste(rgba, mask=rgba.getchannel("A"))
            photo.thumbnail((640, 640), Image.Resampling.LANCZOS)
            message = [{"role": "user", "content": [{"type": "image", "image": photo},
                                                     {"type": "text", "text": REQUEST}]}]
            inputs = processor.apply_chat_template(message, tokenize=True, add_generation_prompt=True,
                                                   return_dict=True, return_tensors="pt")
            with torch.inference_mode():
                out = model.generate(**inputs, max_new_tokens=125, do_sample=False)
            description = processor.decode(out[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()
            if len(description.split()) < 6:
                raise RuntimeError(f"Empty or incomplete description for {meta['id']}")
            write(dest, {"source_sha256": meta["sha256"], "description": description, "possessive": "their",
                         "method": MODEL + "@" + REVISION})
            print(meta["id"], description, flush=True)
    paths = sorted((WORK / "selected").glob("p*.json"))
    if (WORK / "selection_complete.json").exists() and len(paths) == read(WORK / "selection_complete.json")["accepted"]:
        if all((ROOT / "appearances" / (read(p)["sha256"] + ".json")).exists() for p in paths):
            write(WORK / "appearance-finished.json", {"count": len(paths)})


if __name__ == "__main__":
    try:
        with lock(WORK / "appearance.lock"):
            describe()
    except WorkerBusy:
        pass
