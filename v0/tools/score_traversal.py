"""Follow each printed score independently on a single sequence of beats."""
from collections import defaultdict
from collections.abc import Mapping
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path

from vocal_assignments import fail

MEASURE_LIMIT = 10000


def play_order(shape, written, agreed=True):
    """Return (measure index, lyric pass). Plain repeats are derived, jumps must be written.

    The lyric pass counts turns through the enclosing repeat. It selects the lyric line, and
    differs from the visit in a second ending, which is sung once on the second pass.
    """
    if written is not None:
        order = []
        for item in written:
            first, last, turn = (int(item[k]) for k in ("first", "last", "lyricPass"))
            if not first <= last <= len(shape):
                fail("order", f"no such range {first}-{last}")
            if len(order) + last - first + 1 > MEASURE_LIMIT:
                fail("order", "too many measures after expansion")
            order += [(i, turn) for i in range(first, last + 1)]
        return order
    if any(row["jump"] for row in shape):
        fail("order", "the score has jumps, write the order in the manuscript")
    if not agreed:
        fail("order", "the parts disagree on repeats, write the order in the manuscript")
    def unclear(index, message):
        fail("order", f"measure {index + 1}: {message}, write the order in the manuscript")

    def sing_through(rows, turn):
        order.extend((index + 1, turn) for index in rows)
        if len(order) > MEASURE_LIMIT:
            fail("order", "repeats do not end")

    # Accept only what has one reading: plain measures, a repeated stretch, or a stretch with endings.
    order, i, turn, size = [], 0, 1, len(shape)
    implied = True      # at the beginning and after a repeat, the next repeat needs no start sign
    while i < size:
        first, started = i, shape[i]["forward"]
        while i < size and not shape[i]["ending"] and not (i > first and shape[i]["forward"]):
            i += 1
            if shape[i - 1]["backward"]:
                break
        body, back = range(first, i), shape[i - 1]["backward"] if i > first else 0
        endings = [] if back else read_endings(shape, i)
        if (back or endings) and not (started or implied):
            unclear(i - 1, "this repeat has no start")
        if not body:
            unclear(first, "an ending has nothing before it to repeat")
        if back:
            for turn in range(1, back + 1):
                sing_through(body, turn)
            turn, implied = 1, True
        elif endings:
            i = endings[-1][1][-1] + 1
            numbers = [n for group, _, _ in endings for n in group]
            open_end = bool(endings[-1][2])      # the last time through carries no bracket
            total = len(numbers) + open_end
            if numbers != list(range(1, len(numbers) + 1)) or len(endings) + open_end < 2 or not (
                    open_end or len(endings[-1][0]) == 1) or any(
                    not times or times > 2 and not group[-1] < times <= total for group, _, times in endings[:None if open_end else -1]):
                unclear(first + len(body), "the endings do not match the number of turns")
            if open_end and i == size:
                unclear(i - 1, "nothing follows the last repeat")
            for group, rows, _ in endings:
                for turn in group:
                    sing_through(body, turn)
                    sing_through(rows, turn)
            if open_end:
                turn = total
                sing_through(body, turn)
            implied = False
        else:
            if started:
                unclear(first, "nothing goes back to this repeat start")
            sing_through(body, turn)
    return order


def read_endings(shape, i):
    """Collect the endings that follow each other from here: (numbers, measure indexes, times).

    MusicXML counts the turns by the ending numbers and leaves times out, so 2 stands for no count.
    Some exporters write a larger count anyway. It then has to agree with the numbers.
    """
    endings = []
    while i < len(shape) and shape[i]["ending"] and not shape[i]["forward"]:
        first, numbers = i, shape[i]["ending"]
        while i < len(shape) and shape[i]["ending"] == numbers and not (i > first and shape[i]["forward"]):
            i += 1
            if shape[i - 1]["backward"]:
                break
        endings.append((numbers, range(first, i), shape[i - 1]["backward"]))
    return endings


def instrument_arguments(parser):
    parser.add_argument("--instrument-score", nargs=2, metavar=("NAME", "FILE"), action="append", default=[],
                        help="supply one additional MusicXML file by its name in the manuscript, repeat as needed")


def read_instrument_files(pairs):
    result = {}
    for name, path in pairs:
        if name in result:
            fail("instrumentScores", f"duplicate source {name}")
        result[name] = Path(path).read_bytes()
    return result


def check_sources(data, files):
    """Only explicitly supplied bytes count. Never resolve a path from an expanded score."""
    if not isinstance(files, Mapping) or any(not isinstance(k, str) for k in files):
        fail("instrumentScores", "supply a mapping from names to MusicXML bytes")
    expected = data.get("instrumentScores", {})
    if set(files) != set(expected):
        fail("instrumentScores", f"missing {sorted(expected.keys()-files.keys())}, "
                                 f"unexpected {sorted(files.keys()-expected.keys())}")
    digests = {data["scoreSha256"]}
    for name, entry in expected.items():
        digest = entry["sha256"]
        if digest in digests:
            fail(f"instrumentScores {name}", "list each score only once")
        digests.add(digest)
        if not isinstance(files[name], bytes) or sha256(files[name]).hexdigest() != digest:
            fail(f"instrumentScores {name}", "sha256 does not match the supplied file")
    if expected and "order" not in data:
        fail("order", "supply an alignment for every additional score")
    for i, row in enumerate(data.get("order", []), 1):
        if row.get("instrumentScores", {}).keys() != expected.keys():
            fail(f"order {i} instrumentScores", "name every additional score exactly once")


def compare_walk(score, selected, rows, basis, name):
    """Compare bar numbers, never lyric passes, total time or sounding events."""
    try:
        printed = [i for i, _ in play_order(score["shape"], None, score["agreed"])]
    except ValueError as exc:
        review = dict(status="unverified", selected=selected, reason=str(exc))
        if basis is not None:
            review["basis"] = basis
        return review
    if printed == selected:
        if basis is not None:
            fail(name, "orderBasis is only for a changed measure order")
        return None
    index = next(k for k, (a, b) in enumerate(zip_longest(printed, selected)) if a != b)
    if index == len(rows):
        where = "after the last entry"
    else:
        row, within = rows[index]
        where = f"entry {row}, measure {within}"
    if basis is None:
        fail(f"{name} order {where}", "differs from printed repeats, check the walk or supply orderBasis")
    return dict(status="changed", printed=printed, selected=selected, basis=basis)


def main_order(score, data):
    order = play_order(score["shape"], data.get("order"), score["agreed"])
    for index, _ in order:
        if not score["shape"][index - 1]["ticks"]:
            fail(f"measure {index}", "cannot determine a positive measure length")
    if "order" in data:
        rows = [(i, j + 1) for i, row in enumerate(data["order"], 1)
                for j in range(row["last"] - row["first"] + 1)]
        score["orderReview"] = compare_walk(score, [i for i, _ in order], rows, data.get("orderBasis"), "score")
    elif "orderBasis" in data:
        fail("orderBasis", "a different order must be written")
    return order


def align(name, spec, score, main, sections):
    """Omit silent sections for counting visits only. Keep their time on the shared clock."""
    path = f"instrumentScores {name}"
    slots, rows = [], []
    for i, row in enumerate(sections, 1):
        span = row["instrumentScores"][name]
        size = row["last"] - row["first"] + 1
        if span == "rest":
            slots.extend([None] * size)
            continue
        a, b = span["first"], span["last"]
        if not a <= b <= len(score["shape"]):
            fail(f"{path} order {i}", f"no such range {a}-{b}")
        if b - a + 1 != size:
            fail(f"{path} order {i}", "different measure count")
        slots.extend(range(a, b + 1))
        rows.extend((i, j + 1) for j in range(size))

    selected = [i for i in slots if i is not None]
    if not selected:
        fail(path, "unused instrument score")
    score["orderReview"] = compare_walk(score, selected, rows, spec.get("orderBasis"), path)
    counts, starts, active, alignment = defaultdict(int), [], [], []
    for k, (index, measure, start) in enumerate(zip(slots, main["measures"], main["starts"], strict=True), 1):
        if index is None:
            alignment.append("rest")
            continue
        # The reader has converted both sets of divisions exactly to ticksPerQuarter.
        if score["shape"][index - 1]["ticks"] != measure["ticks"]:
            fail(f"{path} measure {index}", f"different ticks at expanded measure {k}")
        counts[index] += 1
        starts.append(start)
        active.append((index, counts[index]))
        alignment.append(dict(measure=index, visit=counts[index]))
    score.update(order=active, counts=counts, starts=starts, length=main["length"], alignment=alignment)
