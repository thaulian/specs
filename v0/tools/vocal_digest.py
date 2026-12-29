"""RFC 8785 for exchange members and reviewed JSON documents."""

from hashlib import sha256
import json
import math

from validate import parse


def _number(value):
    if abs(value) > 2**53 - 1 or not math.isfinite(value):
        raise ValueError("JSON requires finite numbers within the safe integer range")
    if isinstance(value, int):
        return str(value)
    if float.is_integer(value):
        raise ValueError("Fractional value rounds to an integer")
    # repr supplies shortest round-trip digits. ECMAScript writes ordinary
    # decimal notation down to 1e-6, and never pads the exponent.
    mantissa, sep, exponent = repr(float(value)).partition("e")
    if not sep:
        return mantissa
    exp = int(exponent)
    if exp < -6:
        return f"{mantissa}e{exp}"
    sign = "-" if value < 0 else ""
    return sign + "0." + "0" * (-exp - 1) + mantissa.lstrip("-").replace(".", "")


def _emit(value):
    if isinstance(value, dict):
        keys = sorted(value, key=lambda key: key.encode("utf-16-be"))
        return "{" + ",".join(_emit(k) + ":" + _emit(value[k]) for k in keys) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(_emit, value)) + "]"
    if type(value) is bool or value is None or isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return _number(value)


def canonical(raw):
    return _emit(parse(raw)).encode("utf-8")


def digest(raw):
    return sha256(canonical(raw)).hexdigest()


REVIEW = {"reviewedVocalLinesSha256": "vocal-lines.json",
          "reviewedPracticeGuideSha256": "practice-guide.json"}


def migrate_authoring(doc, originals):
    """Migrate v0.3 without attesting to any new content. Never modify the original."""
    from authoring import PREVIOUS
    if doc.get("format") != "thaulian.authoring/v0.3":
        raise ValueError("Expected authoring v0.3")
    result = dict(doc, format=PREVIOUS)
    review = doc.get("editorial", {}).get("review", {})
    if review.keys() & REVIEW.keys():
        updated = review.copy()
        for key, name in REVIEW.items():
            if key in review:
                if name not in originals or sha256(originals[name]).hexdigest() != review[key]:
                    raise ValueError(f"Missing or different original {name}")
                updated[key] = digest(originals[name])
        result["editorial"] = dict(doc["editorial"], review=updated)
    return result
