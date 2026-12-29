"""K3a. Compare validated lines to the music derived from an expanded score, without rewriting either."""
from itertools import zip_longest

from validate import duration, group_changes


def _compare(expected, actual, path):
    """Identify a difference without logging the score or the editor's notes."""
    if expected == actual:
        return
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(expected.keys() | actual.keys()):
            here = f"{path}/{key}"
            if key not in expected or key not in actual:
                path = here
                break
            _compare(expected[key], actual[key], here)
    elif isinstance(expected, list) and isinstance(actual, list):
        for i, (left, right) in enumerate(zip(expected, actual)):
            _compare(left, right, f"{path}/{i}")
    raise ValueError(f"{path} differs from the expanded score; check the inputs and specification version")


def _groups(lines, scale):
    """Compare one change at a time, including during rests."""
    for at, members in group_changes(lines):
        yield at * scale, members


def _note(note, scale, explicit):
    # The recipient may only have the total for an unmarked tie. If it supplies
    # heads, their boundaries are claims about the original notation as well.
    result = dict(note, at=note["at"] * scale, ticks=duration(note) * scale)
    if "ticks" in note.get("fall", {}):
        result["fall"] = dict(note["fall"], ticks=note["fall"]["ticks"] * scale)
    heads = result.pop("heads", [])
    if heads and (explicit or any("marks" in h for h in heads)):
        def mark_key(mark):
            if isinstance(mark, str):
                return (0, mark)
            info = mark.get("notation", {})
            return (1, mark["other"], info.get("category", ""), info.get("mark", ""))
        result["heads"] = [dict(h, ticks=h["ticks"] * scale, marks=sorted(h.get("marks", []), key=mark_key))
                           for h in heads]
    return result


def check_vocal_lines(rebuilt, supplied):
    """Cross-multiply all tick counts as integers. Practice rows are checked separately by validate."""
    left, right = rebuilt["vocalLines"], supplied["vocalLines"]
    a, b = supplied["ticksPerQuarter"], rebuilt["ticksPerQuarter"]
    _compare(set(left), set(right), "vocal-lines.json/vocalLines")
    _compare([dict(m, ticks=m["ticks"] * a) for m in rebuilt["measures"]],
             [dict(m, ticks=m["ticks"] * b) for m in supplied["measures"]], "vocal-lines.json/measures")
    for first, second in zip_longest(_groups(left, a), _groups(right, b)):
        _compare(first, second, "vocal-lines.json/groups")
    for route, line in left.items():
        other = right[route]
        path = f"vocal-lines.json/vocalLines/{route}"
        _compare(line["syllables"], other["syllables"], f"{path}/syllables")
        _compare(len(line["notes"]), len(other["notes"]), f"{path}/notes")
        for i, (note, saved) in enumerate(zip(line["notes"], other["notes"], strict=True)):
            _compare(_note(note, a, "heads" in saved), _note(saved, b, True), f"{path}/notes/{i}")
