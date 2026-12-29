"""Check standalone authoring files without fetching any remote schemas."""

from argparse import ArgumentParser
from datetime import date
from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin

from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource

import routes
from validate import load, legacy_schema, before_curves

CURRENT = "thaulian.authoring/v0.7"
V6 = "thaulian.authoring/v0.6"
V5 = "thaulian.authoring/v0.5"
PREVIOUS = "thaulian.authoring/v0.4"
OLD_ROUTES = "thaulian.routes/v0"


@lru_cache(maxsize=None)
def validator(filename, *, previous=False, old_marks=False, no_curves=False):
    schema = load(Path(__file__).resolve().parents[1] / "schemas" / filename)
    if filename == "authoring.schema.json" and (old_marks or previous or no_curves):
        schema = before_curves(schema, V6)
        schema["$id"] = schema["$id"].replace("v0.7", "v0.6")
    if old_marks or previous:
        version = OLD_ROUTES if filename == "routes.schema.json" else V5
        schema = legacy_schema(schema, version)
        schema["$id"] = schema["$id"].replace("v0.6", "v0.5")
    if previous:
        if filename != "authoring.schema.json":
            raise ValueError("Unknown legacy schema")
        schema["$id"] = schema["$id"].replace("v0.5", "v0.4")
        schema["properties"]["format"]["const"] = PREVIOUS
        del schema["properties"]["changes"]
        defs = schema["$defs"]
        defs["noteSelector"]["properties"]["chord"] = {
            "oneOf": [{"enum": ["highest", "lowest"]}, {"$ref": "#/$defs/positive"}]}
        for name, field in (("row", "displayMeasure"), ("blank", "displayMeasure"),
                            ("activity", "entryMeasure"), ("activity", "endMeasure")):
            defs[name]["properties"][field] = {"$ref": "practice-guide.schema.json#/$defs/bar"}
    Draft202012Validator.check_schema(schema)
    registry = Registry()
    links = {
        "routes.schema.json": ("vocal-lines",),
        "authoring.schema.json": ("directions", "practice-guide", "song"),
    }
    for target in links.get(filename, ()):
        name = f"{target}.schema.json"
        other = load(Path(__file__).resolve().parents[1] / "schemas" / name)
        if old_marks and target == "vocal-lines":
            other = legacy_schema(other, "thaulian.vocal-lines/v0")
        registry = registry.with_resource(urljoin(schema["$id"], name), Resource.from_contents(other))
    return Draft202012Validator(schema, registry=registry)


FORMATS = {
    v.schema["properties"]["format"]["const"]: v
    for v in map(
        validator,
        ("song.schema.json", "route-names.schema.json", "route-defaults.schema.json", "routes.schema.json"),
    )
}


def check_editorial(editorial):
    docs = editorial["documents"]
    for section in ("staffMap", "printed"):
        if section in editorial and editorial[section]["document"] not in docs:
            raise ValueError(f"Unknown editorial document in {section}")
    printed = editorial.get("printed", {})
    previous = (0, 0)
    for system in printed.get("systems", []):
        here = system["page"], system["firstBar"]
        if here[0] < previous[0] or here[1] <= previous[1]:
            raise ValueError("Expected printed systems in score order")
        previous = here


FORMATS[OLD_ROUTES] = validator("routes.schema.json", old_marks=True)


def check_changes(rows):
    earlier, retired = set(), set()
    for row in rows:
        if "date" in row:
            date.fromisoformat(row["date"])
        targets = set(row.get("supersedes", ()))
        if row["id"] in earlier or not targets <= earlier - retired:
            raise ValueError("Expected a new change id and active earlier changes")
        earlier.add(row["id"])
        retired.update(targets)


def check(data):
    kind = data.get("format") if isinstance(data, dict) else None
    if kind in (CURRENT, V6, V5, PREVIOUS):
        # The paired score and selection audit are checked by authoring.py.
        validator("authoring.schema.json", previous=kind == PREVIOUS, old_marks=kind == V5, no_curves=kind == V6).validate(data)
        check_changes(data.get("changes", ()))
        if "editorial" in data:
            check_editorial(data["editorial"])
        return
    if not isinstance(kind, str) or kind not in FORMATS:
        raise ValueError("A0 /format: unknown authoring format")
    FORMATS[kind].validate(data)
    if kind in (OLD_ROUTES, "thaulian.routes/v0.1"):
        routes.check(data)
    elif kind == "thaulian.route-names/v0":
        ids = {r["id"] for r in data["routes"]}
        if len(ids) != len(data["routes"]):
            raise ValueError("A1 /routes: duplicate id")
        labels = {r["label"] for r in data["routes"]}
        seen = set()
        for label, members in data["abbreviations"].items():
            group = frozenset(members)
            if label in labels or not group <= ids:
                raise ValueError(f"A1 /abbreviations/{label}: conflicting name or unknown route")
            if group in seen:
                raise ValueError(f"A1 /abbreviations/{label}: group already named")
            seen.add(group)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    for filename in args.files:
        try:
            check(load(filename))
        except (OSError, ValueError, ValidationError) as error:
            parser.exit(1, f"{filename}: {error}\n")
        print(f"{filename}: OK")
