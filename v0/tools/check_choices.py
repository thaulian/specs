"""Check every combination in an expanded score without changing the one-selection reader."""
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

from jsonschema import ValidationError
from score_expansion import Unresolved, check_roster, finish_selection, render_selection, roster_ids, validator
from score_traversal import check_sources
from validate import load

DEFAULT_LIMIT = 256


def target(key):
    decision, index, route, visit = key
    item = dict(decision=decision, target=index)
    if route:
        item["route"] = route
    if visit:
        item["visit"] = visit
    return item


def diagnose(claims, used, blocked, completed):
    """Separate the global evidence from the first failure reported for each selection."""
    # Decisions can be scoped to multiple routes or visits. Do not collapse them by ID.
    unused = [target(key) for key in claims if key not in used]
    if not unused:
        kind = "singleChange"
        summary = "這組能展開，逐組核對也找到每項決定的用途。一次只換一段，會漏掉必須同時換多段才會用到的決定。"
    elif blocked:
        kind = "unverified"
        summary = "還有組合無法展開，部分決定的用途尚未證實。"
    else:
        kind = "unused"
        summary = "所有組合都能展開。確實用不到的決定和適用範圍列在 unused。"
    for failure in completed:
        failure.update(kind=kind, readerMessage=failure["message"], message=summary)
    return {} if blocked else {"unused": unused}


def schema_issue(name, error):
    path = "/".join(map(str, error.absolute_path))
    detail = "有重複的項目" if error.validator == "uniqueItems" else f"不符合 {error.validator} 規則"
    return f"{name} /{path} {detail}"


def read_names(path):
    try:
        return roster_ids(load(path))
    except ValueError as exc:
        if isinstance(exc.__cause__, ValidationError):
            raise ValueError(schema_issue("路線名冊", exc.__cause__)) from None
        raise


def audit(score, data, *, expected_routes=None, limit=DEFAULT_LIMIT, instrument_scores=None, legacy_marks=False):
    """Attempt each declared selection exactly once. A failure can include reader limitations."""
    return _audit(score, data, expected_routes, limit, instrument_scores, keep_result=False,
                  locate_instruments=False, legacy_marks=legacy_marks)[0]


def audit_with_default(score, data, *, expected_routes=None, limit=DEFAULT_LIMIT, locate_instruments=True,
                       instrument_scores=None, review=None, default_first=False, legacy_marks=False):
    """Return the audit and, only on success, the default derive result with pending items intact."""
    return _audit(score, data, expected_routes, limit, instrument_scores, keep_result=True,
                  locate_instruments=locate_instruments, review=review, default_first=default_first,
                  legacy_marks=legacy_marks)


def audit_selected(score, data, picks, *, expected_routes=None, limit=DEFAULT_LIMIT, instrument_scores=None,
                   review=None, legacy_marks=False):
    """Prepare the default rehearsal first and retain only the requested complete reading."""
    return _audit(score, data, expected_routes, limit, instrument_scores, keep_result=True,
                  locate_instruments=True, review=review, default_first=True, retain=picks, legacy_marks=legacy_marks)


def _audit(score, data, expected_routes, limit, instrument_scores, *, keep_result, locate_instruments,
           review=None, default_first=False, retain=None, legacy_marks=False):
    if type(limit) is not int or limit < 1:
        raise ValueError("--limit 須為正整數")
    if error := next(validator.iter_errors(data), None):
        raise ValueError(schema_issue("編訂檔", error))
    if data["scoreSha256"] != sha256(score).hexdigest():
        raise ValueError("編訂檔的 scoreSha256 與所給譜檔不符")
    check_sources(data, {} if instrument_scores is None else instrument_scores)
    check_roster(data["routes"], expected_routes)
    choices = data.get("choices", {})
    keys = sorted(choices)
    count = 1
    for key in keys:
        count *= len(choices[key]["options"])
        if count > limit:
            return dict(status="notChecked", checked=0, atLeast=count, limit=limit), None

    # Preserve deterministic order across different JSON serializations. With
    # zero choice blocks the Cartesian product contains one empty selection.
    alternatives = [sorted(choices[k]["options"]) for k in keys]

    # A claim is determined by the expanded score, the printed heads and the
    # performance order, independently of the selected options.
    defaults = tuple(choices[k]["default"] for k in keys) if keep_result else None
    wanted = defaults
    if retain is not None:
        if (not isinstance(retain, dict) or retain.keys() != choices.keys()
                or any(not isinstance(v, str) or v not in choices[k]["options"] for k, v in retain.items())):
            raise ValueError("Expected one valid option for each declared choice")
        wanted = tuple(retain[k] for k in keys)
    if default_first:
        # Derive the base rehearsal once from its own default. Keep all other
        # options in stable lexical order, regardless of JSON key order.
        for items, first in zip(alternatives, defaults, strict=True):
            items.remove(first)
            items.insert(0, first)
    kept = None
    claims = None
    used, pending = set(), set()
    evidence, errors, review_errors = {}, {}, {}
    for combination in product(*alternatives):
        picks = dict(zip(keys, combination, strict=True))
        try:
            result, _, targets, applied = render_selection(
                score, data, picks=picks, expected_routes=expected_routes,
                legacy_marks=legacy_marks, locate_instruments=locate_instruments and combination == wanted, instrument_scores=instrument_scores)
        except ValueError as error:
            kind = "unresolved" if isinstance(error, Unresolved) else "error"
            errors[combination] = dict(picks=picks, kind=kind, message=str(error))
            evidence[combination] = None
            continue
        if claims is None:
            claims = targets
        elif claims != targets:
            raise RuntimeError("the set of decision targets changed with the selection")
        evidence[combination] = applied
        used.update(applied)
        if result[3]["pending"]:
            pending.add(combination)
        if review is not None:
            try:
                if review(picks, result):
                    pending.add(combination)
            except ValueError as error:
                # The score was rendered, so its assignments still count as evidence.
                review_errors[combination] = dict(picks=picks, kind="practiceGuide", message=str(error))
        if combination == wanted:
            kept = result
        del result  # Do not retain a second full score across iterations.

    def lookup(picks):
        return evidence[tuple(picks[k] for k in keys)]

    failures, rendered_failures = [], []
    with_pending = 0
    for combination, applied in evidence.items():
        if applied is None:
            failures.append(errors[combination])
            continue
        picks = dict(zip(keys, combination, strict=True))
        try:
            finish_selection(data, picks, claims, applied, lookup, kept if combination == wanted else None)
        except ValueError as error:
            row = dict(picks=picks, kind="error", message=str(error))
            rendered_failures.append(row)
            failures.append(row)
        else:
            if combination in review_errors:
                failures.append(review_errors[combination])
            elif combination in pending:
                with_pending += 1
    detail = diagnose(claims or {}, used, bool(errors), rendered_failures) if failures else {}
    summary = dict(status="failed" if failures else "passed", checked=len(evidence),
                   withPending=with_pending, failures=failures, **detail)
    return summary, None if failures else kept
