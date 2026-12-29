"""Expand one authoring document to typed musical inputs. No private files or audio."""

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from argparse import ArgumentParser
import json
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import authoring_score as source
from authoring_score import require, fields, exact
from authoring_rows import expand_practice_guide
from authoring_marks import resolve
from authoring_controls import controls
from check_authoring import CURRENT as FORMAT, V6, V5, PREVIOUS, check
from check_choices import audit_selected, DEFAULT_LIMIT
from directions import check_directions, review_marks
import score_expansion
from vocal_assignments import selections
import validate
from jsonschema import ValidationError
from practice_guide_choices import PracticeGuideChoices, review_selection
from score_traversal import instrument_arguments, read_instrument_files

def changes(doc, *, route=None, visit=None, active=False, date=None):
    """Query the original log, including global entries. Never infer a performance."""
    rows = doc.get("changes", ())
    retired = {key for row in rows for key in row.get("supersedes", ())}
    return [row for row in rows
            if (not active or row["id"] not in retired)
            and (date is None or row.get("date") == date)
            and (route is None or "routes" not in row or route in row["routes"])
            and (visit is None or "visits" not in row or visit in row["visits"])]


def upgrade(doc):
    """Convert a validated v0.4 source without changing the stored review evidence."""
    check(doc)
    require(doc["format"] == PREVIOUS, "Expected authoring v0.4")
    out = deepcopy(doc)
    out["format"] = V5
    for part in out["singing"]["score"]["vocalParts"].values():
        for row in (part, *part.get("passages", ())):
            source = row.get("notesFrom", {})
            if "chord" in source:
                rank = source["chord"]
                source["chord"] = {"highest": 1, "lowest": -1}.get(rank, rank)
    for section in out.get("practiceGuide", {}).get("sections", ()):
        for row in section["rows"]:
            if "displayMeasure" in row:
                row["displayMeasure"] = str(row["displayMeasure"])
            for item in row.get("entries", ()):
                for key in ("entryMeasure", "endMeasure"):
                    if key in item:
                        item[key] = str(item[key])
    check(out)
    return out



def migrate_guide_review(doc, original, expanded):
    """Explicitly migrate a v0.4 review after proving the sole label-type change."""
    from vocal_digest import canonical, digest
    out = upgrade(doc)
    key = "reviewedPracticeGuideSha256"
    review = out.get("editorial", {}).get("review", {})
    require(key in review and digest(original) == review[key], "Missing or different reviewed guide")
    from check_authoring import validator
    guide = validate.parse(original)
    validator("practice-guide.schema.json").validate(guide)
    for row in guide["locations"]:
        row["measure"] = str(row["measure"])
    for route in guide["routes"]:
        for phrase in route["phrases"]:
            for field in ("entryMeasure", "endMeasure"):
                if field in phrase:
                    phrase[field] = str(phrase[field])
    require(canonical(validate.encoded_result(guide)) == canonical(expanded),
            "Guide differs beyond measure labels")
    review[key] = digest(expanded)
    return out


def route_names(doc):
    """Derive the optional names file only from explicit order, names and abbreviations."""
    plan = doc.get("practiceGuide")
    require(plan is not None, "Route display order requires practiceGuide")
    routes = doc["singing"]["routes"]
    require(set(plan["order"]) == routes.keys(), "Need the full display order")
    names = []
    for key in plan["order"]:
        fields = routes[key].get("name", {})
        require("label" in fields, "Missing route label: " + key)
        names.append(dict(id=key, **{k: fields[k] for k in ("label", "section") if k in fields}))
    result = dict(format="thaulian.route-names/v0", routes=names,
                  abbreviations=deepcopy(plan.get("abbreviations", {})))
    check(result)
    return result


def score_sha256(doc):
    """Identify the expected export without resolving any file."""
    import re

    try:
        digest = doc["singing"]["score"]["scoreSha256"]
        require(
            doc["format"] in (FORMAT, V6, V5, PREVIOUS) and isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest),
            "Invalid main score identity",
        )
        return digest
    except (KeyError, TypeError):
        raise ValueError("Missing main score identity") from None


def timeline(doc, grid):
    if doc is None:
        return None
    out = deepcopy(doc)

    def ticks(value):
        n = exact(value) * grid.bars.resolution
        require(n.denominator == 1, "duration off the score grid")
        return int(n)

    def translate(row):
        for key in ("at", "until"):
            if key in row:
                row[key] = grid.read(row[key])
        for field, target in (
            ("frameQuarters", "frameLength"),
            ("quarters", "ticks"),
            ("borrowQuarters", "borrow"),
            ("stretchQuarters", "spans"),
        ):
            require(target not in row, "use quarter notes in singing directions")
            if field not in row:
                continue
            value = row.pop(field)
            row[target] = [[ticks(a), ticks(b)] for a, b in value] if target == "spans" else ticks(value)

    fields(
        out,
        set(),
        {"rubato", "tempoHints", "stretches", "tempos", "marks", "falls", "releases", "endings", "dynamics", "connections"},
    )
    for group in out.values():
        for row in group:
            translate(row)
            if "transition" in row:
                translate(row["transition"])
            for point in row.get("where", []):
                translate(point)
    return dict(format=grid.direction_version, **out)


@dataclass(frozen=True)
class Reading:
    """One selected performance of the score, with the audit of all options."""
    song: dict
    picks: dict
    vocal_lines: dict
    instruments: dict
    sources: dict
    report: dict
    marks: dict
    directions: dict | None
    practice_guide: dict | None
    menu: dict | None
    audit: dict
    editorial: dict | None = None
    changes: tuple = ()

    def structured_lines(self):
        """Attach structural identities for a separate, explicitly requested export."""
        return with_notation(self.vocal_lines, self.report)


def with_notation(vocal_lines, report):
    """Resolve printed marks for one checked selection."""
    from collections import defaultdict, deque
    from directions import written_positions

    lines = deepcopy(vocal_lines)
    require(lines["format"] == "thaulian.vocal-lines/v0.1", "Need occurrence-preserving lines")
    pending = defaultdict(deque)
    for key, source in written_positions(report, "sourceMarks", lines):
        if "other" in source:
            pending[key].append(source)
    for route, line in lines["vocalLines"].items():
        for note in line["notes"]:
            at = note["at"]
            for head in note.get("heads", ()):
                for symbol in head.get("marks", ()):
                    if isinstance(symbol, str):
                        continue
                    queue = pending[route, at]
                    require(queue and queue[0]["other"] == symbol["other"],
                            f"Different source mark at {route} {at}")
                    source = queue.popleft()
                    symbol["notation"] = {k: source[k] for k in ("category", "mark")}
                at += head["ticks"]
    require(not any(pending.values()), "Extra source mark in report")
    validate.validate(lines)
    return lines


def read(xml, doc, *, picks=None, instrument_scores=None, limit=DEFAULT_LIMIT):
    """Read MusicXML bytes and a draft (UTF-8 bytes or parsed object). Omitted picks use defaults."""
    if isinstance(doc, bytes):
        doc = validate.parse(doc)
    outputs, summary, documents, selected, marks, shared = _checked(xml, doc, instrument_scores, limit, picks)
    fixed = shared.select(selected) if shared is not None else None
    menu = shared.menu if shared is not None else None
    return Reading(outputs["song"], selected, *documents, marks, outputs.get("directions"), fixed, menu, summary, doc.get("editorial"), tuple(changes(doc)))


def expand(xml, doc, *, instrument_scores=None, limit=DEFAULT_LIMIT):
    """Expand all explicitly supplied material and return an audit of each selection."""
    outputs, summary, _ = expand_with_default(xml, doc, instrument_scores=instrument_scores, limit=limit)
    return outputs, summary


def expand_with_default(xml, doc, *, instrument_scores=None, limit=DEFAULT_LIMIT):
    """Also retain the verified default lines, instruments, source map and reading report."""
    outputs, summary, documents, *_ = _checked(xml, doc, instrument_scores, limit, None)
    return {k: v for k, v in outputs.items() if k != "expandedScore"}, summary, documents


def _checked(xml, doc, instrument_scores, limit, picks, *, capture=None):
    # Private consumers may collect a compact projection during review. Use it only on success.
    try:
        if isinstance(doc, bytes):
            doc = validate.parse(doc)
        return _expand(xml, doc, {} if instrument_scores is None else instrument_scores, limit, picks, capture)
    except (
        ValidationError,
        IndexError,
        TypeError,
        KeyError,
        AttributeError,
        ZeroDivisionError,
        OverflowError,
    ) as exc:
        if isinstance(exc, ValidationError):
            raise ValueError(f"{exc.json_path}: {exc.message}") from None
        raise ValueError(f"Invalid authoring input: {exc}") from None


def _expand(xml, doc, extra, limit, picks, capture):
    check(doc)
    fields(doc, {"format", "song", "singing"}, {"practiceGuide", "editorial", "changes"})
    require(doc["format"] in (FORMAT, V6, V5, PREVIOUS), "unknown authoring format")
    card = doc["song"]
    fields(card, {"title", "languages"})
    song = dict(format="thaulian.song/v0", **card)
    check(song)
    sing = doc["singing"]
    book, grid = source.expand_score(xml, sing, extra)
    grid.legacy_labels = doc["format"] == PREVIOUS
    grid.legacy_marks = doc["format"] in (V5, PREVIOUS)
    grid.direction_version = ("thaulian.directions/v0.3" if grid.legacy_marks else
                              "thaulian.directions/v0.4" if doc["format"] == V6 else
                              "thaulian.directions/v0.5")
    outputs = {"song": song, "expandedScore": book}
    _, chosen = selections(book, picks)
    wanted = {key: row["option"] for key, row in chosen.items()}
    selected_marks = None
    points = sing.get("staffInstructions")
    requested = sing.get("fromScore")
    explicit = timeline(sing.get("directions"), grid)
    lesson = doc.get("practiceGuide")
    shared = None
    seen = {}
    detail = []
    tree = score_expansion._document(xml) if points is not None or requested is not None else None

    def review(picks, result):
        nonlocal shared, selected_marks
        lines, _, _, report = result
        source.classify(sing, lines["vocalLines"])
        item = dict(picks=picks, pendingDecisions=len(report["pending"]))
        if points is not None:
            owners, rest = resolve(
                tree,
                book["ticksPerQuarter"],
                book.get("instruments", []),
                book["vocalParts"],
                lines["measures"],
                {k: v["groups"] for k, v in lines["vocalLines"].items()},
                points,
            )
            require(not any(type(x) is tuple for x in rest), "A direction has no responsible vocal part")
            item["staffInstructions"] = owners
            item["notApplied"] = [m._asdict() for m in rest]
        directions = controls(tree, book, grid, lines, requested, item, explicit) if requested else explicit
        if directions is not None:
            require(
                outputs.setdefault("directions", directions) == directions,
                "Written controls depend on the selection. Provide explicit route instructions.",
            )
        if lesson is not None:
            if shared is None:
                defaults = {k: v["default"] for k, v in book.get("choices", {}).items()}
                require(picks == defaults, "Default selection required for the rehearsal")
                plan = expand_practice_guide(lesson, grid, lines, sing)
                outputs["practiceGuide"] = plan
                shared = PracticeGuideChoices(plan, book)
            marks = review_selection(shared, picks, result, seen, directions)
        else:
            marks = (
                check_directions(directions, lines, report=report)
                if directions is not None
                else review_marks([], lines, report)
            )
        for k in ("pending", "unresolvedMarks", "unverifiedMarks"):
            if marks.get(k):
                item[k] = len(marks[k])
        if "effects" in marks:
            item["effects"] = marks["effects"]
        if picks == wanted:
            selected_marks = marks
        if capture is not None:
            capture(outputs, picks, result, marks)
        detail.append(item)
        return bool(marks["pending"])

    summary, documents = audit_selected(
        xml,
        book,
        wanted,
        limit=limit,
        expected_routes=list(sing["routes"]),
        instrument_scores=extra,
        review=review,
        legacy_marks=grid.legacy_marks,
    )
    if summary["status"] != "passed":
        raise ValueError("Authoring review failed: " + str(summary.get("failures", [summary])[:2]))
    require(documents is not None and selected_marks is not None, "Requested selection not reviewed")
    summary["selections"] = detail
    return outputs, summary, documents, wanted, selected_marks, shared


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("authoring", type=Path)
    parser.add_argument("score", type=Path)
    instrument_arguments(parser)
    score_expansion.selection_arguments(parser)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument(
        "--emit",
        choices=("song", "vocal-lines", "directions", "practice-guide", "report"),
        default="report",
        help="emit one result or the selection report. Only vocal-lines accepts --pick or --picks-file.",
    )
    parser.add_argument("--with-notation", action="store_true",
                        help="include MusicXML category and element in a separate vocal-lines export")
    args = parser.parse_args(argv)
    if args.with_notation and args.emit != "vocal-lines":
        parser.error("--with-notation requires --emit vocal-lines")
    if args.emit != "vocal-lines" and (args.pick or args.picks_file):
        parser.error("--pick and --picks-file require --emit vocal-lines")
    try:
        picks = score_expansion.read_selection(args, parser) if args.emit == "vocal-lines" else None
        extra = read_instrument_files(args.instrument_score)
        xml, doc = args.score.read_bytes(), validate.load(args.authoring)
        if args.emit == "vocal-lines":
            selected = read(xml, doc, picks=picks, instrument_scores=extra, limit=args.limit)
            outputs, summary = {"vocal-lines": selected.structured_lines() if args.with_notation else selected.vocal_lines}, selected.audit
        else:
            outputs, summary = expand(xml, doc, instrument_scores=extra, limit=args.limit)
        outputs["report"] = summary
        if "practiceGuide" in outputs:
            outputs["practice-guide"] = outputs.pop("practiceGuide")
        if args.emit not in outputs:
            raise ValueError("Not present in this document: " + args.emit)
        if args.emit != "report":
            if summary["withPending"]:
                print("Pending decisions remain. See --emit report.", file=sys.stderr)
            if any(x.get("skippedEnds") for x in summary["selections"]):
                print("A repeat skips a printed endpoint. See --emit report.", file=sys.stderr)
            if any("staffInstructions" in x for x in summary["selections"]):
                print("Keep the source and see --emit report for staff assignments.", file=sys.stderr)
        if args.emit == "vocal-lines":
            data = validate.encoded_result(outputs["vocal-lines"])
            if hasattr(sys.stdout, "buffer"):
                sys.stdout.buffer.write(data)
            else:
                sys.stdout.write(data.decode("utf-8"))
        else:
            print(json.dumps(outputs[args.emit], ensure_ascii=False, allow_nan=False, indent=2))
    except (ValueError, OSError, ValidationError) as exc:
        parser.exit(1, f"{args.authoring}: {exc}\n")


if __name__ == "__main__":
    main()
