"""Offline package reference CLI. See docs/package.md for format and installation semantics."""

import argparse
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
from types import MappingProxyType
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_STORED, ZIP_DEFLATED
import zlib

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from jsonschema import Draft202012Validator, ValidationError
import vocal_digest
from validate import encoded_result, load, parse, validate
from score_expansion import XML_LIMIT
from score_traversal import instrument_arguments
from directions import check_directions, require_resolved_marks, review_marks
from practice_guide import check_practice_guide
from performances import Coverage, inspect_performances, score_coverage

ERRORS = (OSError, ValueError, ValidationError, BadZipFile, EOFError,
          NotImplementedError, zlib.error, RecursionError)
LIMIT = 512 * 1024**2
JSON_LIMIT = 8 * 1024**2
schema = load(Path(__file__).resolve().parents[1] / "schemas" / "manifest.schema.json")
Draft202012Validator.check_schema(schema)
manifest_validator = Draft202012Validator(schema)
performance_schema = load(Path(__file__).resolve().parents[1] / "schemas" / "performance-package.schema.json")
Draft202012Validator.check_schema(performance_schema)
performance_validator = Draft202012Validator(performance_schema)
SCORE = schema["properties"]["format"]["const"]

PERFORMANCE = performance_schema["properties"]["format"]["const"]
LEGACY = "thaulian.performance-package/v0"


def _previous(current, version):
    old = deepcopy(current)
    old["properties"]["format"]["const"] = version
    return Draft202012Validator(old)


SCORES = {SCORE: manifest_validator}
PERFORMANCES = {PERFORMANCE: performance_validator}
V5 = "thaulian.package/v0.5"
V6 = "thaulian.package/v0.6"
V7 = "thaulian.package/v0.7"
for version in ("thaulian.package/v0.4", V5, V6, V7):
    SCORES[version] = _previous(schema, version)
for version in ("thaulian.performance-package/v0.1", LEGACY):
    PERFORMANCES[version] = _previous(performance_schema, version)


class _UnsupportedPackage(ValueError):
    """An unrecognized version is not evidence of physical damage."""


class _DamagedPackage(ValueError):
    """Known damage to a container or its contents."""


def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def _authoring_paths(doc):
    from check_authoring import validator, PREVIOUS, V5 as manuscript_v5
    tag = doc.get("format") if isinstance(doc, dict) else None
    validator("authoring.schema.json", previous=tag == PREVIOUS, old_marks=tag == manuscript_v5, no_curves=tag == "thaulian.authoring/v0.6").validate(doc)
    return {name: "scores/" + spec["sha256"] + ".musicxml"
            for name, spec in doc["singing"]["score"].get("instrumentScores", {}).items()}


def _authoring_files(files, version, *, reuse=None):
    """Derive only from the submitted bytes, never from sibling files or a saved score."""
    from authoring import expand_with_default
    xml = files["score.musicxml"]
    raw = files["authoring.json"]
    extra = {k: v for k, v in files.items() if k.startswith("scores/")}
    inputs = version, raw, xml, extra
    if reuse is not None and inputs == reuse[0]:
        return reuse
    doc = parse(raw)
    from check_authoring import PREVIOUS
    if version == V5:
        if not isinstance(doc, dict) or doc.get("format") != PREVIOUS:
            raise ValueError("Expected authoring v0.4 in a v0.5 score package")
    elif version == V6:
        if not isinstance(doc, dict) or doc.get("format") not in (PREVIOUS, "thaulian.authoring/v0.5"):
            raise ValueError("Expected authoring v0.4 or v0.5 in a v0.6 score package")
    elif version == V7:
        if not isinstance(doc, dict) or doc.get("format") not in (
                PREVIOUS, "thaulian.authoring/v0.5", "thaulian.authoring/v0.6"):
            raise ValueError("Unexpected authoring version in a v0.7 score package")
    elif version != SCORE:
        # Same grammar. Keep raw review evidence and the original file in the archive.
        if not isinstance(doc, dict) or doc.get("format") != "thaulian.authoring/v0.3":
            raise ValueError("Expected authoring v0.3 in a v0.4 score package")
        doc = dict(doc, format=PREVIOUS)
    names = _authoring_paths(doc)
    if set(names.values()) != set(extra):
        raise ValueError("scores/ must exactly match the authoring document")
    supplied = {key: extra[name] for key, name in names.items()}
    outputs, summary, default = expand_with_default(xml, doc, instrument_scores=supplied)
    title = outputs.pop("song")["title"]
    expected = {("practice-guide" if k == "practiceGuide" else k) + ".json": value for k, value in outputs.items()}
    expected["vocal-lines.json"] = default[0]
    return inputs, title, expected, default, summary


def _verify_authoring(manifest, files, reuse):
    _, title, expected, default, summary = _authoring_files(files, manifest["format"], reuse=reuse)
    if title != manifest["title"]:
        raise ValueError("Title differs from authoring.json")
    for name, value in expected.items():
        raw = encoded_result(value)
        if manifest["format"] in (SCORE, V5, V6, V7):
            raw = vocal_digest.canonical(raw)
        if len(raw) > JSON_LIMIT:
            raise ValueError(f"{name} exceeds local limits")
        files[name] = raw
    default[3]["authoring"] = summary
    return default


@dataclass(frozen=True, slots=True)
class _Checked:
    manifest: dict
    files: dict[str, bytes]
    derived: dict | None
    score: Coverage | None
    timing: Coverage | None
    mark_review: dict | None

    def binding(self):
        if self.score is None:
            raise ValueError("expected a score package")
        raw = self.files["vocal-lines.json"]
        try:
            canonical = vocal_digest.digest(raw)
        except ValueError:
            # A legacy pair can still be checked on the exact original bytes.
            canonical = None
        return _Binding(self.manifest["id"], self.score, hashlib.sha256(raw).hexdigest(), canonical)


def _read(path, *, reuse=None, early=None):
    """Check one archive in isolation. Never follow a reference outside it."""
    if path.stat().st_size > LIMIT:
        raise ValueError("archive too large")
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 128 or sum(i.file_size for i in entries) > LIMIT:
            raise ValueError("package exceeds local limits")
        names = set()
        for item in entries:
            name = item.filename
            if item.is_dir():
                raise ValueError(f"omit ZIP directory entry {name!r}; include only files")
            if (name in names or name != item.orig_filename or item.flag_bits & 1
                    or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                    or item.external_attr & 16):
                raise ValueError(f"invalid ZIP member {name!r}")
            if name.endswith(".json") and item.file_size > JSON_LIMIT:
                raise ValueError("JSON too large")
            if name.endswith(".musicxml") and item.file_size > XML_LIMIT:
                raise ValueError(f"{name} too large")
            names.add(name)
        if "manifest.json" not in names:
            raise ValueError("missing manifest")
        raw_manifest = archive.read("manifest.json")
        manifest = parse(raw_manifest)
        kind = manifest.get("format") if isinstance(manifest, dict) else None
        if early == "score":
            # Pre-rename drafts may only be imported in a matched pair.
            members = manifest.get("files") if isinstance(manifest, dict) else None
            if (kind not in ("thaulian.package/v0", "thaulian.package/v0.1", "thaulian.package/v0.2")
                    or not isinstance(members, dict) or set(members) != {"lines.json"}):
                raise ValueError("Expected an early lines-only score")
            SCORES["thaulian.package/v0.4"].validate(dict(manifest, format="thaulian.package/v0.4",
                                                         files={"vocal-lines.json":members["lines.json"]}))
        elif early == "performance":
            if kind != LEGACY or "linesSha256" not in manifest or "vocalLinesSha256" in manifest:
                raise ValueError("Expected only the early linesSha256 binding")
            manifest["vocalLinesSha256"] = manifest.pop("linesSha256")
        if kind in PERFORMANCES:
            PERFORMANCES[kind].validate(manifest)
            if manifest["id"] == manifest["scoreId"]:
                raise ValueError("performance package needs its own id")
        elif early == "score":
            pass
        elif kind in SCORES:
            SCORES[kind].validate(manifest)
        else:
            raise _UnsupportedPackage("unsupported package format")
        if names != {"manifest.json", *manifest["files"]}:
            raise _DamagedPackage("contents differ from manifest")
        # Check and parse the same bytes, even if the archive changes while open.
        files = {}
        for name, expected in manifest["files"].items():
            if name.startswith("assets/"):
                with archive.open(name) as stream:
                    actual = digest(stream)
            else:
                files[name] = archive.read(name)
                actual = hashlib.sha256(files[name]).hexdigest()
            if actual != expected:
                raise _DamagedPackage(f"digest mismatch for {name}")
        if early == "score":
            original = parse(files["lines.json"])
            if (not isinstance(original, dict) or original.get("format") != "thaulian.lines/v0"
                    or set(original) != {"format", "ticksPerQuarter", "measures", "lines"}):
                raise ValueError("Expected isolated lines without embedded practice or other data")
            original["format"] = "thaulian.vocal-lines/v0"
            original["vocalLines"] = original.pop("lines")
            validate(original)
            return _Checked(manifest, {"vocal-lines.json":encoded_result(original)}, None,
                            score_coverage(original), None, None)
        score = timing = derived = mark_review = None
        if kind in (SCORE, V5, V6, V7, PERFORMANCE):
            for name, raw in [("manifest.json", raw_manifest), *files.items()]:
                if name.endswith(".json") and raw != vocal_digest.canonical(raw):
                    raise ValueError(f"{name} must be canonical JSON (RFC 8785)")
        if kind in SCORES:
            if "authoring.json" in names:
                _, instruments, sources, report = _verify_authoring(manifest, files, reuse)
            score = parse(files["vocal-lines.json"])
            validate(score)
            extra = {k: v for k, v in files.items() if k.startswith("scores/")}
            if extra and "score.musicxml" not in names:
                raise ValueError("scores/ requires a main score")
            plan = parse(files["practice-guide.json"]) if "practice-guide.json" in files else None
            instructions = parse(files["directions.json"]) if "directions.json" in files else None
            if kind == V7 and isinstance(instructions, dict) and instructions.get("format") == "thaulian.directions/v0.5":
                raise ValueError("Unexpected directions in a v0.7 package")
            if kind not in (SCORE, V7) and (score["format"] != "thaulian.vocal-lines/v0" or
                                  "directions.json" in files and (not isinstance(instructions, dict) or
                                      instructions.get("format") != "thaulian.directions/v0.3")):
                raise ValueError("Unexpected member version in a legacy package")
            if "score.musicxml" in names:
                derived = dict(instruments=instruments, sources=sources, report=report)
            if "directions.json" in files:
                mark_review = check_directions(instructions, score, report=derived["report"] if derived else None)
            else:
                mark_review = review_marks([], score, derived["report"] if derived else None)
            if derived:
                report["pending"].extend(mark_review["pending"])
                if items := mark_review["unresolvedMarks"]:
                    report["unresolvedMarks"] = items
            if "practice-guide.json" in files and not (derived and isinstance(plan, dict) and "choices" in plan):
                check_practice_guide(plan, score)
            score = score_coverage(score)
        if "performances.json" in names:
            assets = {n.removeprefix("assets/") for n in names if n.startswith("assets/")}
            timing = parse(files["performances.json"])
            used, timing = inspect_performances(timing, assets)
            if score is not None:
                timing.check(score)
            if kind in PERFORMANCES and used != assets:
                raise ValueError("unreferenced audio in performance package")
        return _Checked(manifest, files, derived, score, timing, mark_review)


def _summary(path):
    """Drop original and derived files immediately, including during a library scan."""
    item = _read(path)
    return item.manifest, item.score, item.timing


def _score(path):
    return _read(path).binding()


@dataclass(frozen=True, slots=True)
class _Binding:
    identity: str
    coverage: Coverage
    raw: str
    canonical: str | None

    def digest(self, version=PERFORMANCE):
        if version == LEGACY:
            return self.raw
        if version not in PERFORMANCES or self.canonical is None:
            raise ValueError("Cannot compute canonical vocal lines digest")
        return self.canonical

    def matches(self, manifest):
        return (self.identity == manifest["scoreId"] and
                self.digest(manifest["format"]) == manifest["vocalLinesSha256"])


def _pair(manifest, timing, base):
    if not base.matches(manifest):
        raise ValueError("score id or vocal lines digest mismatch")
    timing.check(base.coverage)


@dataclass(frozen=True, slots=True)
class _Package:
    # Public fields are views of one verified read, never separate constructor inputs.
    _item: _Checked = field(repr=False)

    def __post_init__(self):
        if not isinstance(self._item, _Checked):
            raise TypeError("use read_score or read_performances")

    @property
    def manifest(self) -> dict:
        return deepcopy(self._item.manifest)


class ScorePackage(_Package):
    """A verified score. Use read_score to obtain one."""

    __slots__ = ()

    @property
    def files(self) -> Mapping[str, bytes]:
        """Original members only, excluding attachments and the manifest."""
        return MappingProxyType({k: v for k, v in self._item.files.items() if k in self._item.manifest["files"]})

    @property
    def expanded_files(self) -> Mapping[str, bytes]:
        """Original members plus the checked default projections, without changing the archive."""
        return MappingProxyType(self._item.files)

    @property
    def vocal_lines_sha256(self) -> str:
        return self._item.binding().digest()

    @property
    def mark_review(self) -> dict:
        """A checked archive may still be incomplete for singing."""
        return deepcopy(self._item.mark_review)

    def require_resolved_marks(self, *, include_notices=False, supported_effects=()) -> list:
        """Require assignments for 'other' and return notices that must accompany a practice rendition."""
        return require_resolved_marks(self.mark_review, include_notices=include_notices,
                                      supported_effects=supported_effects)

    @property
    def derived(self) -> dict | None:
        return deepcopy(self._item.derived)


class PerformancePackage(_Package):
    """A detached recording paired by read_performances."""

    __slots__ = ()

    @property
    def performances(self) -> bytes:
        return self._item.files["performances.json"]


def read_score(path: str | Path) -> ScorePackage:
    """Check a score once and return the original inputs without its attachments."""
    item = _read(Path(path))
    if item.score is None:
        raise ValueError("expected a score package")
    return ScorePackage(item)


def read_performances(path: str | Path, score: ScorePackage) -> PerformancePackage:
    """Check one detached recording against an already verified score."""
    if not isinstance(score, ScorePackage):
        raise TypeError("expected a score from read_score")
    item = _read(Path(path))
    if item.manifest["format"] not in PERFORMANCES:
        raise ValueError("expected a performance package")
    _pair(item.manifest, item.timing, score._item.binding())
    return PerformancePackage(item)


def check(path, *, score=None):
    """Full validation requires an explicit score for a detached recording."""
    manifest, _, timing = _summary(path)
    if manifest["format"] in PERFORMANCES:
        if score is None:
            raise ValueError("supply --score for pairing or use inspect for local checks only")
        _pair(manifest, timing, _score(score))
    elif score is not None:
        raise ValueError("--score is only for performance packages")
    return manifest


def derive_package(path, output):
    """Only return files from the same fully checked archive. Never extract arbitrary ZIP names."""
    item = _read(path)
    if item.derived is None:
        raise ValueError("expected a score package with score.musicxml and its editing source")
    files = {name: item.files[name] for name in ("score.musicxml", "vocal-lines.json")
             if name in item.files}
    files.update({name: data for name, data in item.files.items() if name.startswith("scores/")})
    if "authoring.json" in item.files:
        for name in ("authoring.json", "directions.json", "practice-guide.json"):
            if name in item.files:
                files[name] = item.files[name]
    files.update({name + ".json": data for name, data in item.derived.items()})
    if output.exists() or output.is_symlink():
        raise ValueError(f"choose a new output directory: {output}")
    report = files["report.json"]
    pending = report["pending"]
    summary = dict(manifest=item.manifest, instruments=list(files["instruments.json"]["parts"]),
                   pending=[p["id"] for p in pending if "id" in p], pendingCount=len(pending),
                   unassignedParts=report["unassignedParts"], notCarriedOver=report["notCarriedOver"])
    for subject, field in (("assignment", "pendingAssignments"), ("rule", "pendingRules"),
                           ("instrumentScore", "pendingInstrumentScores"), ("direction", "pendingDirections")):
        if items := [p for p in pending if subject in p]:
            summary[field] = items
    for key in ("tiesSkippedAtJumps", "crossLayerInstrumentTies", "unmatchedInstrumentTies",
                "pauseAndBreathMarks", "orderReview", "instrumentScores", "unresolvedMarks", "authoring"):
        if key in report:
            summary[key] = report[key]
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        new = Path(tmp) / "derived"
        new.mkdir()
        if "instrumentScores" in report:
            (new / "scores").mkdir()
        for name, value in files.items():
            (new / name).write_bytes(value if isinstance(value, bytes) else encoded_result(value))
        new.rename(output)
    return summary


def pack(source, output, identity, title, assets, *, performances=None, directions=None, practice_guide=None,
         musicxml=None, instrument_scores=None, authoring=None, version=None):
    """Accept exactly one source for the score."""
    if version is None:
        version = SCORE
    if version != SCORE:
        raise ValueError("unsupported package format")
    files = {}
    if authoring is not None:
        if musicxml is None or any(x is not None for x in (source, practice_guide, directions)):
            raise ValueError("supply --authoring with --musicxml, without separate projected inputs")
        files.update({"score.musicxml": musicxml, "authoring.json": authoring})
    elif source is None or musicxml is not None or instrument_scores:
        raise ValueError("supply vocal-lines.json or --authoring with --musicxml")
    if instrument_scores is not None and (not isinstance(instrument_scores, Mapping)
            or any(not isinstance(path, Path) for path in instrument_scores.values())):
        raise ValueError("instrumentScores requires a mapping from names to local Path objects")
    if instrument_scores:
        if authoring.stat().st_size > JSON_LIMIT:
            raise ValueError("authoring inputs exceed local limits")
        names = _authoring_paths(parse(authoring.read_bytes()))
        if names.keys() != instrument_scores.keys():
            raise ValueError("supply every instrumentScores file by its declared name")
        for name, path in instrument_scores.items():
            files[names[name]] = path
    if source is not None:
        files["vocal-lines.json"] = source
    if practice_guide is not None:
        files["practice-guide.json"] = practice_guide
    if directions is not None:
        files["directions.json"] = directions
    if performances is not None:
        files["performances.json"] = performances
    return _write(output, dict(format=version, id=identity, title=title), files, assets)


def pack_authoring(authoring, musicxml, output, identity, *, instrument_scores=None, performances=None, assets=()):
    """Write a new v0.8 package from the manuscript and all its scores. Take the title from the manuscript."""
    return pack(None, output, identity, None, assets, authoring=authoring, musicxml=musicxml,
                instrument_scores=instrument_scores, performances=performances, version=SCORE)


def pack_performances(score, source, output, identity, title, assets):
    base = _score(score)
    header = dict(format=PERFORMANCE, id=identity, title=title, scoreId=base.identity,
                  vocalLinesSha256=base.digest())
    return _write(output, header, {"performances.json": source}, assets, base=base)


def _upgrade_pair(old, new):
    """Require identical musical inputs, including controls and alternate scores."""
    if old.manifest["id"] != new.manifest["id"]:
        raise ValueError("Different score id")
    versions = {"vocal-lines.json": ("thaulian.vocal-lines/v0", "thaulian.vocal-lines/v0.1"),
                "directions.json": ("thaulian.directions/v0.3", "thaulian.directions/v0.4", "thaulian.directions/v0.5"),
                "authoring.json": ("thaulian.authoring/v0.5", "thaulian.authoring/v0.6", "thaulian.authoring/v0.7")}
    left, right = old.expanded_files, new.expanded_files
    if left.keys() != right.keys():
        raise ValueError("Different score inputs")
    for name, raw in left.items():
        if not name.endswith(".json"):
            same = raw == right[name]
        else:
            if name in versions and vocal_digest.canonical(raw) == vocal_digest.canonical(right[name]):
                continue
            if name in versions:
                allowed = versions[name]
                doc = parse(raw)
                after = parse(right[name])["format"]
                if doc["format"] not in allowed or after not in allowed or allowed.index(doc["format"]) > allowed.index(after):
                    raise ValueError("Expected earlier format for " + name)
                doc["format"] = after
                if name == "authoring.json":
                    # A review is not an instruction. Never copy a review to the other score.
                    doc.get("editorial", {}).get("review", {}).pop("reviewedVocalLinesSha256", None)
                    other = parse(right[name])
                    other.get("editorial", {}).get("review", {}).pop("reviewedVocalLinesSha256", None)
                    target = encoded_result(other)
                else:
                    target = right[name]
                raw = encoded_result(doc)
            else:
                target = right[name]
            same = vocal_digest.canonical(raw) == vocal_digest.canonical(target)
        if not same:
            raise ValueError("Changed score input: " + name)
    def attachments(score):
        return {k: v for k, v in score.manifest["files"].items() if k.startswith("assets/")}
    if attachments(old) != attachments(new):
        raise ValueError("Changed score attachments")


def upgrade_performances(old_score, new_score, source, output, *, early_lines=False):
    """Write a new detached package only for a verified format-only transition."""
    new = read_score(new_score)
    if early_lines:
        score = _read(Path(old_score), early="score")
        take = _read(Path(source), early="performance")
        original = score.manifest
        _pair(take.manifest, take.timing, _Binding(original["id"], score.score,
                                                   original["files"]["lines.json"], None))
        old, recording = ScorePackage(score), PerformancePackage(take)
    else:
        old = read_score(old_score)
        recording = read_performances(source, old)
    _upgrade_pair(old, new)
    header = recording.manifest
    members = header.pop("files")
    header.update(format=PERFORMANCE, vocalLinesSha256=new.vocal_lines_sha256)
    output = Path(output)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        files = {"performances.json": Path(temp) / "timing"}
        files["performances.json"].write_bytes(recording.performances)
        # Archive names never become filesystem paths. Recheck streamed audio
        # against the verified manifest even if the source has been replaced.
        remaining = LIMIT
        with ZipFile(source) as archive:
            for name, expected in members.items():
                if name == "performances.json":
                    continue
                target = Path(temp) / str(len(files))
                h = hashlib.sha256()
                if name not in archive.namelist():
                    raise ValueError("Recording missing during upgrade")
                with archive.open(name) as stream, target.open("xb") as dest:
                    while block := stream.read(1024**2):
                        remaining -= len(block)
                        if remaining < 0:
                            raise ValueError("Audio exceeds local limits")
                        h.update(block)
                        dest.write(block)
                if h.hexdigest() != expected:
                    raise ValueError("Recording changed during upgrade")
                files[name] = target
        return _write(output, header, files, [], base=new._item.binding())


def _write(output, header, files, assets, *, base=None):
    """Write a reproducible, verified new package. Never replace an existing output."""
    for path in assets:
        name = "assets/" + path.name
        if name in files:
            raise ValueError(f"duplicate attachment {name}")
        if path.suffix == ".json":
            raise ValueError("Use --performances, --directions, --practice-guide, --authoring for JSON")
        if path.suffix == ".musicxml":
            raise ValueError("use --musicxml with --authoring for a score")
        files[name] = path
    if len(files) >= 128 or sum(p.stat().st_size for p in files.values()) > LIMIT:
        raise ValueError("inputs exceed local limits")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp) / "new"
        hashes = {}
        reuse = None
        with ZipFile(staged, "w") as archive:
            for name, path in sorted(files.items()):
                sha = hashlib.sha256()
                with path.open("rb") as src, archive.open(ZipInfo(name), "w") as dst:
                    if name.endswith(".json"):
                        raw = src.read(JSON_LIMIT + 1)
                        if len(raw) > JSON_LIMIT:
                            raise ValueError(f"{name} exceeds local limits")
                        block = vocal_digest.canonical(raw)
                        sha.update(block)
                        dst.write(block)
                    else:
                        while block := src.read(1024**2):
                            sha.update(block)
                            dst.write(block)
                hashes[name] = sha.hexdigest()
            if "authoring.json" in files:
                inputs = {"score.musicxml", "authoring.json"} | {k for k in files if k.startswith("scores/")}
                if (any(archive.getinfo(k).file_size > XML_LIMIT for k in inputs if k.endswith(".musicxml"))
                        or archive.getinfo("authoring.json").file_size > JSON_LIMIT):
                    raise ValueError("authoring inputs exceed local limits")
                reuse = _authoring_files({name: archive.read(name) for name in inputs}, header["format"])
                _, title, _, _, _ = reuse
                if header["title"] is None:
                    header["title"] = title
            manifest = dict(header, files=hashes)
            archive.writestr(ZipInfo("manifest.json"), vocal_digest.canonical(json.dumps(manifest).encode()))
        if reuse is None:
            item, _, timing = _summary(staged)
        else:
            # Recheck all digests after closing the ZIP.
            # Reuse only this invocation's expansion when every source byte agrees.
            proof = _read(staged, reuse=reuse)
            item, timing = proof.manifest, proof.timing
        if base is not None:
            _pair(item, timing, base)
        os.link(staged, output)
    return manifest


class LibraryError(ValueError):
    """A local update cannot safely replace the installed entry."""

    def __init__(self, code, path, detail):
        self.code = code
        self.path = path
        super().__init__(f"[{code}] {path} was kept. {detail} "
                         "To install separately, use another library or move the original to a safe location first.")


def _existing_error(dest, exc):
    # Keep parser failures separate from known format and integrity errors.
    cause = exc.__cause__ if isinstance(exc.__cause__, ValidationError) else exc
    unknown = isinstance(cause, ValidationError) and (
        (cause.validator == "const" and list(cause.absolute_path)[-1:] == ["format"])
        or ("propertyNames" in cause.absolute_schema_path and list(cause.absolute_path) == ["files"]))
    if unknown or isinstance(exc, (_UnsupportedPackage, NotImplementedError)):
        return LibraryError("library_unsupported", dest, "This reader does not support its format or members.")
    if isinstance(exc, (_DamagedPackage, BadZipFile, EOFError, zlib.error)):
        return LibraryError("library_damaged", dest, "The archive failed an integrity check.")
    if isinstance(exc, OSError) and exc.strerror:
        return LibraryError("library_unverified", dest, f"Cannot read the existing package ({exc.strerror}).")
    return LibraryError("library_unverified", dest, "The existing package could not be verified.")


def _install_info(path):
    """Discard large documents once the complete package has been checked."""
    item = _read(path)
    extra = item.derived["instruments"].get("instrumentScores", {}) if item.derived else {}
    return item.manifest, item.timing, {name: entry["sha256"] for name, entry in extra.items()}


def _protect(dest, new, scores):
    try:
        old, _, previous = _install_info(dest)
    except ERRORS as exc:
        raise _existing_error(dest, exc) from exc
    if old["id"] != new["id"] or ((old["format"] in SCORES) != (new["format"] in SCORES)):
        raise LibraryError("library_identity", dest, "Package id or format conflict.")
    if old.get("scoreId") != new.get("scoreId"):
        raise LibraryError("library_identity", dest, "An update cannot reassign a performance package.")
    # A different version of the same named score has a new digest and archive path.
    missing = [name for name in ("score.musicxml", "authoring.json")
               if name in old["files"] and name not in new["files"]]
    missing.extend(f"{name!r} (scores/{previous[name]}.musicxml)" for name in sorted(previous.keys() - scores.keys()))
    if missing:
        raise LibraryError("library_source_loss", dest, "The update would remove " + ", ".join(missing) + ".")
    return sorted(name for name in old["files"].keys() - new["files"].keys() if not name.startswith("scores/"))


def install(source, library, replace=False, *, on_removed=None):
    """Verify both packages in a single-writer library. Report optional removals before replacing."""
    library.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=library) as tmp:
        staged = Path(tmp) / "new"
        if source.stat().st_size > LIMIT:
            raise ValueError("archive too large")
        shutil.copyfile(source, staged)
        manifest, timing, scores = _install_info(staged)
        if manifest["format"] in PERFORMANCES:
            parent = library / (manifest["scoreId"] + ".thaulian")
            if not parent.exists():
                raise ValueError(f"install score {manifest['scoreId']} first")
            _pair(manifest, timing, _score(parent))
        dest = library / (manifest["id"] + ".thaulian")
        try:
            existing = dest.lstat()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise _existing_error(dest, exc) from exc
        else:
            if not stat.S_ISREG(existing.st_mode):
                raise LibraryError("library_unverified", dest, "Expected a regular file.")
            if existing.st_size == staged.stat().st_size:
                try:
                    with dest.open("rb") as old:
                        installed_digest = digest(old)
                except OSError as exc:
                    raise _existing_error(dest, exc) from exc
                with staged.open("rb") as new:
                    if installed_digest == digest(new):
                        return manifest
            removed = _protect(dest, manifest, scores)
            if not replace:
                raise ValueError(f"different package installed at {dest}, use --replace to update")
            if removed and on_removed is not None:
                on_removed(dest, removed)
        staged.replace(dest)
    return manifest


def _status(scores, item, timing):
    identity = item["scoreId"]
    if identity not in scores:
        return "missing"
    base = scores[identity]
    if base is None:
        raise ValueError("invalid score package in library")
    if not base.matches(item):
        return "mismatch"
    _pair(item, timing, base)
    return "paired"


def _listing(library, kind):
    """Read each package once. Only summaries and output rows survive the scan."""
    scores = {}
    rows = {}
    pending = {}
    for path in sorted(library.iterdir()):
        if path.suffix != ".thaulian":
            continue
        scores[path.stem] = None
        try:
            checked = _read(path)
            item, score, timing = checked.manifest, checked.score, checked.timing
            if item["id"] != path.stem:
                raise ValueError(f"wrong library filename {path}")
            if score is not None:
                scores[path.stem] = checked.binding()
                if kind == SCORE:
                    rows[path.name] = item
            elif kind in PERFORMANCES:
                pending[path.name] = item, timing
        except ERRORS as exc:
            rows[path.name] = dict(status="invalid", file=path.name, reason=str(exc) or type(exc).__name__)
    for name, (item, timing) in pending.items():
        try:
            rows[name] = dict(status=_status(scores, item, timing), manifest=item)
        except ValueError as exc:
            rows[name] = dict(status="invalid", file=name, reason=str(exc))
    for name in sorted(rows):
        yield rows[name]


def recordings(library):
    return _listing(library, PERFORMANCE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("pack", allow_abbrev=False)
    create.add_argument("source", type=Path, nargs="?", help="existing vocal-lines.json; omit to derive from the score")
    create.add_argument("output", type=Path)
    create.add_argument("--id", required=True)
    create.add_argument("--title", help="required unless --authoring supplies the title")
    create.add_argument("--format", action="append", choices=(SCORE,), default=[],
                        help=f"default {SCORE}")
    create.add_argument("--authoring", action="append", type=Path, default=[])
    create.add_argument("--practice-guide", action="append", type=Path, default=[])
    create.add_argument("--directions", action="append", type=Path, default=[])
    create.add_argument("--performances", action="append", type=Path, default=[])
    create.add_argument("--musicxml", action="append", type=Path, default=[])
    instrument_arguments(create)
    create.add_argument("--asset", action="append", type=Path, default=[])
    rebuild = commands.add_parser("derive", allow_abbrev=False)
    rebuild.add_argument("source", type=Path)
    rebuild.add_argument("output", type=Path, help="new directory for sources and derived files")
    detached = commands.add_parser("pack-performances", allow_abbrev=False)
    detached.add_argument("score", type=Path)
    detached.add_argument("source", type=Path)
    detached.add_argument("output", type=Path)
    detached.add_argument("--id", required=True)
    detached.add_argument("--title", required=True)
    detached.add_argument("--asset", action="append", type=Path, default=[])
    upgrade = commands.add_parser("upgrade-performances", allow_abbrev=False)
    upgrade.add_argument("--early-lines", action="store_true",
                         help="require a pre-rename lines.json and linesSha256 pair")
    for name in ("old_score", "new_score", "source", "output"):
        upgrade.add_argument(name, type=Path)
    verify = commands.add_parser("check", allow_abbrev=False)
    verify.add_argument("source", type=Path)
    verify.add_argument("--score", type=Path)
    commands.add_parser("inspect").add_argument("source", type=Path)
    commands.add_parser("recordings").add_argument("library", type=Path)
    add = commands.add_parser("install", allow_abbrev=False)
    add.add_argument("source", type=Path)
    add.add_argument("library", type=Path)
    add.add_argument("--replace", action="count", default=0)
    commands.add_parser("list").add_argument("library", type=Path)
    args = parser.parse_args()
    if args.action == "pack":
        options = {}
        if len(args.format) > 1:
            create.error("--format may be specified only once")
        if args.format:
            options["version"] = args.format[0]
        if not args.authoring and args.title is None:
            create.error("--title is required without --authoring")
        for key in ("practice_guide", "directions", "performances", "musicxml", "authoring"):
            values = getattr(args, key)
            if len(values) > 1:
                create.error(f"--{key} may be specified only once")
            if values:
                options[key] = values[0]
        scores = {name: Path(path) for name, path in args.instrument_score}
        if len(scores) != len(args.instrument_score):
            create.error("specify each --instrument-score name only once")
        result = pack(args.source, args.output, args.id, args.title, args.asset, instrument_scores=scores, **options)
    elif args.action == "upgrade-performances":
        result = upgrade_performances(args.old_score, args.new_score, args.source, args.output,
                                      early_lines=args.early_lines)
    elif args.action == "derive":
        result = derive_package(args.source, args.output)
    elif args.action == "pack-performances":
        result = pack_performances(args.score, args.source, args.output, args.id, args.title, args.asset)
    elif args.action == "inspect":
        item, _, _ = _summary(args.source)
        result = dict(status="unpaired" if item["format"] in PERFORMANCES else "complete", manifest=item)
    elif args.action == "recordings":
        result = list(recordings(args.library))
    elif args.action == "install":
        if args.replace > 1:
            add.error("--replace may be specified only once")
        def notice(path, files):
            print(f"Updating {path} will remove " + ", ".join(files), file=sys.stderr)
        result = install(args.source, args.library, args.replace == 1, on_removed=notice)
    elif args.action == "list":
        result = list(_listing(args.library, SCORE))
    else:
        result = check(args.source, score=args.score)
        if args.score is not None:
            result = dict(status="paired", manifest=result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except ERRORS as exc:
        raise SystemExit(str(exc)) from exc
