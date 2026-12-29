"""Independent combinations, invalid declarations of independence and joint options."""
from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from score_expansion import derive, read_assignments, render
from test_assignments import across, book, point, layer, written
from test_choices import options
import check_choices
import score_expansion




def crossing(*, joint=False):
    """Either singer may take this printed head. They cannot sing different words in one part."""
    doc = ET.fromstring(written([[1]], repeat=False))
    measure = doc.find("part/measure")
    for head in measure.findall("note")[1:]:
        measure.remove(head)
    measure.find("note/duration").text = "4"
    score = ET.tostring(doc)
    data = book(score, "P", dict(x="P", y="P"))

    def block(routes, labels):
        ways = {}
        for label in labels:
            members = {r: dict(tacet=True) if flag == "0" else dict(vocalPart="P")
                       for r, flag in zip(routes, label, strict=True)}
            ways[label] = dict(label=label, routes=members)
        return across(point(1), "end", "all", basis="directive", options=ways, default=labels[0])

    if joint:
        data["choices"] = {"both": block("xy", ["00", "01", "10"])}
    else:
        data["choices"] = {r: block(r, ["0", "1"]) for r in "yx"}
    data["decisions"] = [
        dict(id=r, about="text", status="confirmed", basis="directive", routes=[r], printed="行",
             where=[dict(layer(1), measure=1, at=0, visits=[1])], value=word)
        for r, word in zip("xy", "來去", strict=True)]
    return score, data


def independent():
    score = written([[1, 2, 3]] * 3, repeat=False)
    data = book(score, "ABC", dict(x="A"))
    data["choices"] = {
        str(n): across(point(n, 1), point(n, 2), "all", basis="score", default="A",
                       options=options("x", "AB" if n < 3 else "ABC"))
        for n in range(1, 4)}
    data["decisions"] = [
        dict(id=f"d{n}", about="text", status="confirmed", basis="editor", routes=["x"],
             where=[dict(layer(2), measure=n, at=1, visits=[1])], printed="行", value="停")
        for n in range(1, 4)]
    return score, data


def handover():
    """A third route holds the tie. Only a change of singer needs a new attack."""
    doc = ET.fromstring(written([[1]], repeat=False))
    measure = doc.find("part/measure")
    a, b, *extra = measure.findall("note")
    for head in extra:
        measure.remove(head)
    b.remove(b.find("lyric"))
    b.find("pitch/step").text = a.findtext("pitch/step")
    for head, mark in ((a, "start"), (b, "stop")):
        head.find("duration").text = "2"
        ET.SubElement(head, "tie", type=mark)
    score = ET.tostring(doc)
    data = book(score, "P", dict(held="P", x="X", y="Y"))
    for part in ("X", "Y"):
        data["vocalParts"][part] = deepcopy(data["vocalParts"]["P"])
    ways = {s: dict(label=s, routes={r: dict(vocalPart=r.upper()) if r == s else dict(tacet=True)
                                     for r in "xy"}) for s in "xy"}
    data["choices"] = {
        key: across(point(1, tick), end, "all", default="x", options=ways, basis="directive")
        for key, tick, end in (("start", 0, point(1, 2)), ("finish", 2, "end"))}
    data["decisions"] = [
        dict(id="attack", about="text", status="confirmed", basis="directive", routes=["x", "y"],
             where=[dict(layer(1), measure=1, at=2, visits=[1])], value="行")]
    return score, data


class AllChoices(unittest.TestCase):
    def test_keep_selected_evidence_even_when_the_default_must_be_read_first(self):
        raw, data = independent()
        picks = {"1": "B", "2": "A", "3": "C"}
        calls = []
        summary, documents = check_choices.audit_selected(
            raw, data, picks, review=lambda selected, _: calls.append(selected)
        )
        self.assertEqual(summary["status"], "passed")
        self.assertEqual(calls[0], {"1": "A", "2": "A", "3": "A"})
        self.assertEqual(len(calls), 12)
        self.assertEqual(calls.count(picks), 1)
        self.assertEqual(documents, derive(raw, data, picks=picks, locate_instruments=True))
        self.assertTrue(documents[3]["otherChoices"])
        for bad in ({"1": "B"}, {**picks, "3": "D"}, {**picks, "4": "B"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_choices.audit_selected(raw, data, bad)

    def test_retained_default_includes_sources_and_ordered_evidence(self):
        raw, data = independent()
        data["choices"] = dict(reversed(data["choices"].items()))
        data["choices"]["1"]["default"] = "B"
        data["choices"]["3"]["default"] = "C"
        data["routes"]["x"]["question"] = "Confirm"

        doc = ET.fromstring(raw)
        piano = deepcopy(doc.find("part"))
        piano.set("id", "K")
        doc.append(piano)
        entry = ET.SubElement(doc.find("part-list"), "score-part", id="K")
        ET.SubElement(entry, "part-name").text = "Keys"
        raw = ET.tostring(doc)
        data.update(instruments=["K"], scoreSha256=sha256(raw).hexdigest())

        def encode(result):
            return json.dumps(result, ensure_ascii=False, allow_nan=False, indent=1).encode()

        for locate in (True, False):
            with self.subTest(locate=locate):
                kwargs = dict(expected_routes=["x"], locate_instruments=locate)
                expected = derive(raw, data, **kwargs)
                with patch.object(score_expansion, "render", wraps=render) as count:
                    summary, result = check_choices.audit_with_default(raw, data, **kwargs)
                self.assertEqual(count.call_count, 12)
                self.assertEqual(summary["status"], "passed")
                self.assertEqual(summary["withPending"], 12)
                self.assertTrue(result[3]["pending"])
                self.assertEqual(len(result[3]["otherChoices"]), 2)
                self.assertEqual("source" in result[1]["parts"]["K"]["notes"][0], locate)
                self.assertEqual(encode(result), encode(expected))

    def test_fixed_score_also_returns_its_only_render(self):
        raw = written([[1]], repeat=False)
        data = book(raw, "A", dict(x="A"))
        with patch.object(score_expansion, "render", wraps=render) as count:
            summary, result = check_choices.audit_with_default(raw, data)
        self.assertEqual(count.call_count, 1)
        self.assertEqual(summary, check_choices.audit(raw, data))
        self.assertEqual(result, derive(raw, data, locate_instruments=True))
        with self.assertRaises(ValueError):
            check_choices.audit_with_default(raw, data, expected_routes=["x", "y"])

    def test_no_result_escapes_a_failed_or_incomplete_check(self):
        raw, data = crossing()
        derive(raw, data)  # The default alone works.
        for make in (crossing, handover):
            with self.subTest(case=make.__name__):
                raw, data = make()
                summary, result = check_choices.audit_with_default(raw, data)
                self.assertEqual(summary, check_choices.audit(raw, data))
                self.assertEqual(summary["status"], "failed")
                self.assertIsNone(result)
        raw, data = independent()
        with patch.object(score_expansion, "read_assignments") as count:
            summary, result = check_choices.audit_with_default(raw, data, limit=11)
        count.assert_not_called()
        self.assertEqual(summary["status"], "notChecked")
        self.assertIsNone(result)

    def test_each_selection_is_rendered_at_most_once_including_failed_families(self):
        for make, total in ((crossing,4), (handover,4), (independent,12)):
            raw, data = make()
            seen = []
            def observe(prepared, locate, *, legacy_marks=False):
                seen.append(tuple(sorted((k,v["option"]) for k,v in prepared.picks.items())))
                return render(prepared, locate, legacy_marks=legacy_marks)
            with self.subTest(case=make.__name__), \
                 patch.object(score_expansion, "render", observe):
                report = check_choices.audit(raw, data)
                self.assertEqual(report["checked"], total)
                self.assertEqual(len(set(seen)), total)
                self.assertEqual(len(seen), total)

    def test_picks_file_replays_opaque_ids_without_writing_on_error(self):
        raw, data = crossing(joint=True)
        group = data["choices"].pop("both")
        group["options"]["--"] = group["options"].pop("10")
        data["choices"]["a b:=長"] = group
        picks = derive(raw,data,picks={"a b:=長":"01"})[3]["otherChoices"][0]["picks"]
        self.assertEqual(picks, {"a b:=長":"--"})
        from argparse import ArgumentParser
        parser = ArgumentParser()
        score_expansion.selection_arguments(parser)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/"picks.json"
            for bad in ('{"a":"x","a":"y"}', '["--"]', '{"x":1}', '{"x":{}}'):
                target.write_text(bad)
                with self.assertRaises((ValueError, SystemExit)):
                    score_expansion.read_selection(parser.parse_args(["--picks-file", str(target)]), parser)
            target.write_text(json.dumps(picks))
            replay = score_expansion.read_selection(parser.parse_args(["--picks-file", str(target)]), parser)
            self.assertEqual(derive(raw, data, picks=replay), derive(raw, data, picks=picks))

    def test_independent_handover_is_a_reader_limitation(self):
        raw, data = handover()
        claims, applied, accepted = set(), set(), []
        for first, last in product("xy", repeat=2):
            picks = dict(start=first, finish=last)
            _, targets, used = render(read_assignments(raw, data, picks=picks), False)
            claims.update(targets)
            applied.update(used)
            self.assertEqual({key[2] for key in used}, {last} if first != last else set())
            try:
                derive(raw, data, picks=picks)
            except ValueError:
                continue
            accepted.append(first + last)
        self.assertEqual(applied, claims)
        self.assertEqual(accepted, ["xx", "yy"])
        report = check_choices.audit(raw, data)
        self.assertEqual((report["status"], report["checked"]), ("failed", 4))
        self.assertEqual([row["kind"] for row in report["failures"]], ["singleChange"] * 2)
        self.assertEqual(report["unused"], [])
        self.assertEqual({p["picks"]["start"] + p["picks"]["finish"] for p in report["failures"]},
                         {"xy", "yx"})

    def test_unreachable_location_requires_every_combination(self):
        raw, data = independent()
        data["decisions"][0]["where"][0]["at"] = 3
        skipped = check_choices.audit(raw, data, limit=2)
        self.assertEqual(skipped["status"], "notChecked")
        self.assertNotIn("unused", skipped)
        result = check_choices.audit(raw, data)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["unused"], [dict(decision="d1", target=0, route="x", visit=1)])
        self.assertEqual([row["kind"] for row in result["failures"]], ["unused"] * 12)

    def test_a_separate_conflict_does_not_invalidate_existing_evidence(self):
        raw, data = crossing()
        result = check_choices.audit(raw, data)
        self.assertNotIn("unused", result)
        self.assertEqual([f["kind"] for f in result["failures"]], ["singleChange", "singleChange", "error"])

    def test_unproven_and_unused_are_distinct(self):
        raw, data = crossing()
        data["routes"]["z"] = deepcopy(data["routes"]["x"])
        for way in data["choices"]["x"]["options"].values():
            way["routes"]["z"] = dict(tacet=True)
        data["decisions"][0]["routes"].append("z")
        result = check_choices.audit(raw, data)
        self.assertNotIn("unused", result)
        self.assertEqual([f["kind"] for f in result["failures"]],
                         ["unverified", "unverified", "unverified", "error"])

    def test_scope_not_the_first_failure_identifies_unused_claims(self):
        raw, data = handover()
        data["decisions"][0]["routes"].append("held")
        result = check_choices.audit(raw, data)
        self.assertEqual(result["unused"], [dict(decision="attack", route="held", target=0, visit=1)])
        for row in result["failures"]:
            self.assertEqual(row["kind"], "unused")
            self.assertTrue(row["readerMessage"])
            self.assertNotEqual(row["readerMessage"], row["message"])

    def test_api_ids_are_not_limited_to_cli_flags(self):
        raw, data = crossing(joint=True)
        ways = data["choices"]["both"]["options"]
        ways["--"] = ways.pop("10")
        self.assertEqual(check_choices.audit(raw, data)["status"], "passed")

    def test_independent_ways_do_replay(self):
        raw, data = independent()
        original = deepcopy(data)
        selection = [dict(zip("123", p, strict=True)) for p in product("AB", "AB", "ABC")]
        witnessed = set()
        for picks in selection:
            report = derive(raw, data, picks=picks)[3]
            for claim in report.get("otherChoices", []):
                alternative = claim["picks"]
                self.assertEqual(sum(picks[k] != alternative[k] for k in picks), 1)
                _, _, _, replay = derive(raw, data, picks=alternative)
                self.assertEqual({k: v["option"] for k, v in replay["picks"].items()}, alternative)
                witnessed.add(claim["decision"])
        self.assertEqual(witnessed, {row["id"] for row in data["decisions"]})
        with patch.object(score_expansion, "read_assignments", wraps=read_assignments) as invoke:
            result = check_choices.audit(raw, data, limit=len(selection), expected_routes=["x"])
        self.assertEqual([c.kwargs["picks"] for c in invoke.call_args_list], selection)
        self.assertTrue(all(c.kwargs["expected_routes"] == ["x"] for c in invoke.call_args_list))
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["checked"], len(selection))
        self.assertEqual(result["failures"], [])
        self.assertEqual(data, original)

    def test_a_single_active_decision_does_not_prove_other_combinations(self):
        raw, data = crossing()
        picks = [e["picks"] for e in derive(raw, data)[3]["otherChoices"]]
        self.assertEqual(len(picks), 2)
        for row in picks:
            with self.assertRaisesRegex(ValueError, "nothing it could apply"):
                derive(raw, data, picks=row)
        result = check_choices.audit(raw, data)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["checked"], 4)
        self.assertEqual([row["picks"] for row in result["failures"]],
                         [dict(x="0", y="1"), dict(x="1", y="0"), dict(x="1", y="1")])
        self.assertTrue(all(row["message"] for row in result["failures"]))
        self.assertIn("disagree", result["failures"][-1]["message"])

    def test_joint_options_can_refer_to_one_another(self):
        raw, data = crossing(joint=True)
        verdict = check_choices.audit(raw, data)
        self.assertEqual(verdict["status"], "passed")
        self.assertEqual(verdict["checked"], 3)
        for source, other in (("01", "10"), ("10", "01")):
            result = derive(raw, data, picks=dict(both=source))
            self.assertEqual(result[3]["otherChoices"][0]["picks"], dict(both=other))

    def test_no_choices_still_derives_once_and_reports_pending(self):
        score = written([[1]], repeat=False)
        data = book(score, "A", dict(x="A"))
        data["routes"]["x"]["question"] = "Confirm"
        result = check_choices.audit(score, data)
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["withPending"], 1)
        self.assertEqual(result["status"], "passed")
        data["routes"]["x"].pop("vocalPart")
        result = check_choices.audit(score, data)
        self.assertEqual(result["failures"][0]["picks"], {})
        self.assertEqual(result["failures"][0]["kind"], "unresolved")

    def test_limit_checks_before_any_render_and_rejects_a_malformed_input(self):
        raw, data = independent()
        with patch.object(score_expansion, "read_assignments") as invoke:
            result = check_choices.audit(raw, data, limit=11)
            self.assertEqual(result["status"], "notChecked")
            self.assertEqual(result["checked"], 0)
            self.assertGreaterEqual(result["atLeast"], 12)
            with self.assertRaises(ValueError):
                check_choices.audit(raw, data, limit=0)
            with self.assertRaises(ValueError):
                check_choices.audit(raw, dict(data, format="unexpected"), limit=1)
            with self.assertRaises(ValueError):
                check_choices.audit(raw + b" ", data, limit=1)
            invoke.assert_not_called()

    def test_selection_outcomes_remain_distinct(self):
        self.assertEqual(check_choices.audit(*crossing(joint=True))["status"], "passed")
        self.assertEqual(check_choices.audit(*independent(), limit=2)["status"], "notChecked")
        self.assertEqual(check_choices.audit(*crossing())["status"], "failed")
