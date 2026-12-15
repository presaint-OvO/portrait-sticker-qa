"""Optional local stop point, independent of the size of the input collection."""
import json


def pause_at(work):
    path = work / "generation" / "pause_at.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))["sheets"]
    except FileNotFoundError:
        return None
    if type(value) is not int or value < 1:
        raise ValueError(f"{path} must specify a positive integer sheet count")
    return value
