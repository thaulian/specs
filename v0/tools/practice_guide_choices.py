"""Bind rehearsal prompts to edited choices and validate the same plan for each selection."""
from copy import deepcopy
from fractions import Fraction

from jsonschema import ValidationError
from check_choices import DEFAULT_LIMIT, audit_with_default, schema_issue
from directions import check_directions, review_marks
from score_expansion import validator as expanded_validator
from vocal_assignments import selections, window
from practice_guide import check_practice_guide, require, validator
from validate import duration


def overlaps(measures, choice, words, ratio):
    """Use the actual sung notes on this visit. An intervening rest is not a witness."""
    at = 0
    for bar in measures:
        if choice["visits"] == "all" or bar["visit"] in choice["visits"]:
            a, b = window(choice, int(bar["source"]), bar["ticks"])
            if a < b and any(n["at"] < (at+b)*ratio and n["at"] + duration(n) > (at+a)*ratio
                             for _, notes in words for n in notes):
                return True
        at += bar["ticks"]
    return False


def on_grid(score, ticks):
    """Exact positions for checks only. A coarser package grid may omit unmarked tie heads."""
    if ticks is None or score["ticksPerQuarter"] == ticks:
        return score
    ratio = Fraction(int(ticks), int(score["ticksPerQuarter"]))
    other = deepcopy(score)
    other["ticksPerQuarter"] = ticks
    for bar in other["measures"]:
        bar["ticks"] *= ratio
    for line in other["vocalLines"].values():
        for group in line.get("groups", ()):
            group["at"] *= ratio
        for note in line["notes"]:
            note["at"] *= ratio
            for head in note.get("heads", [note]):
                head["ticks"] *= ratio
            if "ticks" in note.get("fall", {}):
                note["fall"]["ticks"] *= ratio
    return other


class PracticeGuideChoices:
    """Resolve one choice as a unit, even if several routes switch together."""

    def __init__(self, plan, expanded_score):
        validator.validate(plan)
        expanded_validator.validate(expanded_score)
        selections(expanded_score, None)
        self.plan = plan
        self.expanded_score = expanded_score
        self.menu = {}
        self.variants = {}
        rows = {route["id"]: {p["id"] for p in route["phrases"]} for route in plan["routes"]}
        prompts = plan.get("choices", {})
        choices = expanded_score.get("choices", {})
        require(prompts.keys() == choices.keys(), "H11", "choice IDs differ from score_expansion")
        for name, choice in choices.items():
            prompt, options = prompts[name], choice["options"]
            details = prompt.get("options", {})
            require(details.keys() <= options.keys(), "H11", name)
            labels = {}
            for key, option in options.items():
                require(bool(rows.keys() & option["routes"].keys()), "H11", name)
                detail = details.get(key, {})
                labels[key] = detail.get("label", option["label"])
                changes = self.variants[name, key] = {}
                for change in detail.get("phrases", ()):
                    route, phrase = pair = change["route"], change["id"]
                    require(route in option["routes"] and phrase in rows.get(route, ()) and pair not in changes,
                            "H12", (name, key, pair))
                    changes[pair] = {k: v for k, v in change.items() if k not in ("route", "id")}
            require(len(set(labels.values())) == len(labels), "H11", name)
            self.menu[name] = dict(text=prompt["text"], options=labels)

    def _apply(self, picks):
        _, selection = selections(self.expanded_score, picks)
        owners = {}
        patches = {}
        for name, item in selection.items():
            key = name, item["option"]
            for pair, changes in self.variants[key].items():
                for field in changes:
                    require((pair, field) not in owners, "H12", (pair, field))
                    owners[pair, field] = key
                patches.setdefault(pair, {}).update(changes)
        fixed = {k: v for k, v in self.plan.items() if k != "choices"}
        if patches:
            fixed = deepcopy(fixed)
            for route in fixed["routes"]:
                for row in route["phrases"]:
                    pair = route["id"], row["id"]
                    for field, value in patches.get(pair, {}).items():
                        if value is None:
                            row.pop(field, None)
                        else:
                            row[field] = deepcopy(value)
        return fixed, owners

    def select(self, picks):
        """Return a fixed rehearsal. Omitted picks use the expanded score's declared defaults."""
        return deepcopy(self._apply(picks)[0])


def check_text(fixed, sources, owners, seen):
    """A phrase ID and a matching syllable count do not license transferring edited text."""
    for route in fixed["routes"]:
        for row in route["phrases"]:
            name, key = pair = route["id"], row["id"]
            fields = [f for f in ("meaning", "annotation") if f in row]
            if any("written" in w or "reading" in w for w in row["words"]):
                fields.append("words")
            if fields:
                text = tuple((s["lang"], s["text"]) for group, _ in sources[name][key] for s in group)
                for field in fields:
                    owner = owners.get((pair, field))
                    prior = seen.setdefault((pair, field, owner), text)
                    require(prior == text, "H12", (name, key, field, "different lyrics"))


def review_selection(shared, picks, result, seen, directions=None, ticks_per_quarter=None):
    """Check one rendered selection, sharing text comparisons across the audit."""
    expanded_score = shared.expanded_score
    original, _, _, report = result
    lines = on_grid(original, ticks_per_quarter)
    fixed, owners = shared._apply(picks)
    try:
        sources = check_practice_guide(fixed, lines)
    except ValidationError as exc:
        raise ValueError("H12 " + schema_issue("樂句差異", exc)) from None
    ratio = Fraction(int(lines["ticksPerQuarter"]), int(original["ticksPerQuarter"]))
    for pair, name in {(pair, name) for (pair, _), (name, _) in owners.items()}:
        route, phrase = pair
        choice = expanded_score["choices"][name]
        require(overlaps(original["measures"], choice, sources[route][phrase], ratio), "H12", (name, pair))
    check_text(fixed, sources, owners, seen)
    marks = (check_directions(directions, lines, report=report) if directions is not None
             else review_marks([], lines, report))
    return marks


def audit_practice_guide(score, expanded_score, plan, *, directions=None, ticks_per_quarter=None,
                    limit=DEFAULT_LIMIT, expected_routes=None, instrument_scores=None):
    """Check the Cartesian product, retaining only the default rendering on success."""
    shared = PracticeGuideChoices(plan, expanded_score)
    seen, unresolved = {}, []

    def review(picks, result):
        marks = review_selection(shared, picks, result, seen, directions, ticks_per_quarter)
        if marks["unresolvedMarks"]:
            unresolved.append(dict(picks=picks, count=len(marks["unresolvedMarks"])))
        return bool(marks["pending"])

    summary, default = audit_with_default(score, expanded_score, expected_routes=expected_routes, limit=limit,
                                          instrument_scores=instrument_scores, review=review)
    if unresolved:
        summary["unresolvedMarks"] = unresolved
    return summary, default
