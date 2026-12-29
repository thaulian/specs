"""Small, independent references. No catalogue, rendered example or sound engine required."""
from copy import deepcopy
from hashlib import sha256
import unittest
import xml.etree.ElementTree as ET

from score_expansion import Unresolved, derive


def point(measure, at=0):
    return dict(measure=measure, at=at)


def across(first, end, visits, **assignment):
    return {"from": first, "until": end, "visits": visits, **assignment}


def layer(number):
    return dict(part="P1", staff=1, layer=number)


def written(staves, *, repeat=True, silent=(), no_words=()):
    """An invented score. Onsets in each voice are aligned, pitches need not be."""
    doc = ET.fromstring('<score-partwise><part-list><score-part id="P1"><part-name>Test</part-name>'
                        '</score-part></part-list><part id="P1"/></score-partwise>')
    def tag(parent, name, value):
        ET.SubElement(parent, name).text = str(value)
    for m, rows in enumerate(staves, 1):
        bar = ET.SubElement(doc.find("part"), "measure", number=str(m))
        if m == 1:
            tag(ET.SubElement(bar, "attributes"), "divisions", 1)
            if repeat:
                ET.SubElement(ET.SubElement(bar, "barline", location="left"), "repeat", direction="forward")
        for i, v in enumerate(rows):
            if i:
                tag(ET.SubElement(bar, "backup"), "duration", 4)
            if (m, v) in silent:
                n = ET.SubElement(bar, "note")
                ET.SubElement(n, "rest")
                tag(n, "duration", 4)
                tag(n, "voice", v)
                continue
            for k in range(4):
                n = ET.SubElement(bar, "note")
                pitch = ET.SubElement(n, "pitch")
                tag(pitch, "step", "C" if v == 4 and k == 1 else "D")
                tag(pitch, "octave", 4)
                tag(n, "duration", 1)
                tag(n, "voice", v)
                if (m, v) not in no_words:
                    tag(ET.SubElement(n, "lyric"), "text", "行")
        if m == len(staves) and repeat:
            ET.SubElement(ET.SubElement(bar, "barline", location="right"), "repeat", direction="backward")
    return ET.tostring(doc)


def book(xml, names, routes):
    return dict(language="cmn", ticksPerQuarter=1,
                scoreSha256=sha256(xml).hexdigest(),
                vocalParts={n: dict(notesFrom=layer(i), basis="score") for i, n in enumerate(names, 1)},
                routes={r: dict(vocalPart=n, basis="directive") for r, n in routes.items()})


def first():
    xml = written([[1, 2, 3], [1, 3, 4, 5], [1, 2, 3]])
    data = book(xml, "XYZUV", dict(a="X", b="Y", c="Y", d="Z"))
    start, mid, stop = point(2), point(2, 2), point(3)
    data["routes"]["b"]["passages"] = [across(start, stop, [1], vocalPart="U"), across(start, stop, [2], vocalPart="V")]
    data["routes"]["c"]["passages"] = [
        across(start, stop, [1], vocalPart="V"), across(start, mid, [2], vocalPart="U"),
        across(mid, stop, [2], vocalPart="V"), across(stop, point(3, 1), [2], tacet=True)]
    return xml, data


def every_tick(data, name):
    runs = data["vocalLines"][name]["groups"]
    stops = [row["at"] for row in runs[1:]] + [sum(m["ticks"] for m in data["measures"])]
    return [row["group"] for row, end in zip(runs, stops) for _ in range(row["at"], end)]


class Assignments(unittest.TestCase):
    def test_different_visits_and_return_to_the_original_group(self):
        xml, data = first()
        result, _, sources, report = derive(xml, data)
        expected = {"a": ["X"] * 24, "d": ["Z"] * 24,
                    "b": list("YYYYUUUUYYYYYYYYVVVVYYYY"),
                    "c": list("YYYYVVVVYYYYYYYYUUVV") + ["tacet:c"] + list("YYY")}
        for name, groups in expected.items():
            self.assertEqual(every_tick(result, name), groups)
            picked = [(h["measure"], h["visit"], h["at"], h["layer"]) for heads in sources[name] for h in heads]
            self.assertEqual(picked, [(i//4 % 3 + 1, i//12 + 1, i % 4, "XYZUV".index(g) + 1)
                                      for i, g in enumerate(groups) if g != "tacet:c"])
        self.assertEqual(report["unsungNotes"], [dict(layer(4), measure=2, visit=2)])
        self.assertEqual(report["pending"], [])
        # A change to an explicit exception is a change to the music.
        del data["routes"]["c"]["passages"][-1]
        expected["c"][20] = "Y"
        self.assertEqual(every_tick(derive(xml, data)[0], "c"), expected["c"])

    def test_cover_without_default_or_an_unexplained_gap(self):
        xml, data = first()
        route = data["routes"]["c"]
        del route["vocalPart"]
        route["passages"] += [across(point(1), point(2), "all", vocalPart="Y"),
                              across(point(3), "end", [1], vocalPart="Y"),
                              across(point(3, 1), "end", [2], vocalPart="Y")]
        self.assertEqual(derive(xml, data), derive(*first()))
        del route["passages"][3]
        with self.assertRaisesRegex(ValueError, "route c.*measure 3.*visit 2.*0"):
            derive(xml, data)

    def test_spelling_or_scope_error_is_not_silence(self):
        xml, data = first()
        for bad in [dict(vocalPart="Q"), dict(visits=[1, 9]), dict(tacet=True), dict(visits=[]),
                    dict(until=point(2)), dict(until=point(2, 6))]:
            amended = deepcopy(data)
            amended["routes"]["b"]["passages"][0].update(bad)
            with self.subTest(bad), self.assertRaises(ValueError):
                derive(xml, amended)
        for required in ["from", "until", "visits", "vocalPart"]:
            amended = deepcopy(data)
            del amended["routes"]["b"]["passages"][0][required]
            with self.subTest(required), self.assertRaises(ValueError):
                derive(xml, amended)
        data["routes"]["b"]["passages"].append(across(point(2, 1), point(3), [2], vocalPart="U"))
        with self.assertRaisesRegex(ValueError, "route b.*assigned twice"):
            derive(xml, data)

    def test_nothing_printed_is_different_from_a_written_rest(self):
        xml, data = first()
        del data["routes"]["b"]["passages"][1]
        with self.assertRaisesRegex(ValueError, "route b.*measure 2.*visit 2"):
            derive(xml, data)
        xml = written([[1, 2, 3], [1, 2, 3, 4, 5], [1, 2, 3]], silent={(2, 2)})
        data["scoreSha256"] = sha256(xml).hexdigest()
        result = derive(xml, data)[0]
        self.assertEqual(every_tick(result, "b")[16:20], ["Y"] * 4)
        self.assertFalse([n for n in result["vocalLines"]["b"]["notes"] if 16 <= n["at"] < 20])

    def test_two_independent_parts_using_the_same_head(self):
        xml = written([[1], [1], [1]], repeat=False)
        data = book(xml, "L", dict(p="L", q="L", r="R"))
        data["vocalParts"]["R"] = dict(notesFrom=layer(1), basis="directive")
        data["vocalParts"]["M"] = dict(notesFrom=layer(1), basis="directive")
        for row in data["routes"].values():
            row["passages"] = [across(point(2), point(3), "all", vocalPart="M")]
        data["routes"]["q"]["passages"].append(across(point(3), "end", "all", vocalPart="R"))
        result, _, source, _ = derive(xml, data)
        self.assertEqual(source["p"], source["r"])
        for name, expected in zip("pqr", ("LML", "LMR", "RMR")):
            self.assertEqual(every_tick(result, name)[::4], list(expected))
        row = data["routes"]["p"]
        row["passages"] = [across(point(2), point(2, 1), "all", vocalPart="M"),
                           across(point(2, 1), point(2, 2), "all", tacet=True),
                           across(point(2, 2), point(3), "all", vocalPart="M")]
        other = derive(xml, data)[0]
        self.assertEqual(every_tick(other, "p")[4:8], ["M", "tacet:p", "M", "M"])
        for r in "qr":
            self.assertEqual(other["vocalLines"][r], result["vocalLines"][r])

    def test_group_selection_has_its_own_scope(self):
        xml = written([[1, 2], [1, 2]])
        data = book(xml, "A", dict(x="A"))
        group = data["vocalParts"]["A"]
        group["passages"] = [across(point(1, 2), point(2), [1], notesFrom=layer(2))]
        lines, _, sources, _ = derive(xml, data)
        self.assertEqual([h[0]["layer"] for h in sources["x"]], [1, 1, 2, 2] + [1] * 12)
        self.assertEqual(every_tick(lines, "x"), ["A"] * 16)
        del group["notesFrom"]
        with self.assertRaisesRegex(ValueError, "vocal part A.*measure 1.*visit 1"):
            derive(xml, data)

    def test_editorial_basis_and_questions(self):
        for owner, key, field in [("routes", "b", "vocalPart"), ("vocalParts", "Y", "notesFrom")]:
            xml, data = first()
            item = data[owner][key]
            item["basis"] = "reference"
            with self.assertRaises(ValueError):
                derive(xml, data)
            item["question"] = "Which row?"
            pending = derive(xml, data)[3]["pending"]
            self.assertTrue(any(x.get("question") == item["question"] for x in pending))
            del item[field]
            with self.assertRaisesRegex(Unresolved, "Which row"):
                derive(xml, data)

    def test_changing_an_assignment_requires_intent(self):
        xml, data = first()
        p = data["routes"]["b"]["passages"][1]
        del p["vocalPart"]
        p["question"] = "Change or wait?"
        with self.assertRaisesRegex(Unresolved, "Change or wait"):
            derive(xml, data)
        p.update(tacet=True, basis="reference")
        self.assertTrue(derive(xml, data)[3]["pending"])
        del p["question"]
        with self.assertRaises(ValueError):
            derive(xml, data)
        del p["basis"]
        data["vocalParts"]["tacet:b"] = data["vocalParts"]["Y"]
        with self.assertRaises(ValueError):
            derive(xml, data)

    def test_lyric_source_and_selected_reading_are_not_deduced_from_text(self):
        xml = written([[1, 2]], no_words={(1, 2)})
        data = book(xml, "AB", dict(x="A", y="B"))
        data["vocalParts"]["B"]["wordsFrom"] = layer(1)
        data["decisions"] = [dict(id=str(v), about="reading", status="confirmed", basis="directive",
                                  value=value, routes=["y"], where=[dict(layer(1), measure=1, at=0, visits=[v])])
                             for v, value in enumerate(("xíng", "háng"), 1)]
        lines, _, source, report = derive(xml, data)
        self.assertEqual([w.get("reading") for w in lines["vocalLines"]["y"]["syllables"]][::4], ["xíng", "háng"])
        self.assertTrue(all("reading" not in w for w in lines["vocalLines"]["x"]["syllables"]))
        self.assertEqual(source["y"][0][0]["layer"], 2)
        self.assertEqual(report["borrowedLyrics"][0]["from"]["layer"], 1)
        self.assertEqual(report["borrowedLyrics"][0]["route"], "y")
        with self.assertRaisesRegex(ValueError, "another score"):
            derive(xml + b" ", data)
        del data["language"]
        with self.assertRaises(ValueError):
            derive(xml, data)
        data["language"] = "cmn"
        data["decisions"] = []
        del data["vocalParts"]["B"]["wordsFrom"]
        with self.assertRaises(Unresolved):
            derive(xml, data)

    def test_a_forward_is_not_an_explicit_rest(self):
        raw = written([[1, 2]], repeat=False)
        doc = ET.fromstring(raw)
        bar = doc.find("part/measure")
        first_low = bar.findall("note")[4]
        skip = ET.Element("forward")
        ET.SubElement(skip, "duration").text = "1"
        bar.insert(list(bar).index(first_low), skip)
        bar.remove(first_low)
        raw = ET.tostring(doc)
        data = book(raw, "XY", dict(a="X", b="Y"))
        with self.assertRaisesRegex(ValueError, "route b.*measure 1.*visit 1.*0"):
            derive(raw, data)
        data["routes"]["b"]["passages"] = [across(point(1), point(1, 1), "all", tacet=True)]
        self.assertEqual(derive(raw, data)[0]["vocalLines"]["b"]["notes"][0]["at"], 1)
        data["routes"]["b"]["passages"] = [across(point(1), point(1, 1), "all", vocalPart="X")]
        self.assertEqual(derive(raw, data)[2]["b"][0][0]["layer"], 1)

    def test_a_middle_repeat_does_not_inherit_the_previous_exit(self):
        raw = written([[1, 2]] * 3, repeat=False)
        data = book(raw, "XY", dict(a="X", b="Y"))
        data["orderBasis"] = "editor"
        data["order"] = [dict(first=a, last=b, **{"lyricPass": c}) for a, b, c in [(1, 3, 1), (2, 3, 1)]]
        data["routes"]["a"]["passages"] = [across(point(3), "end", [1], vocalPart="Y")]
        line = derive(raw, data)[0]
        self.assertEqual(every_tick(line, "a")[::4], list("XXYXX"))
        self.assertEqual(every_tick(line, "b")[::4], list("YYYYY"))

    def test_references_need_an_effective_question(self):
        xml, data = first()
        row = data["routes"]["b"]
        row.update(basis="reference", question="Is the baseline right?")
        row["passages"][0]["basis"] = "score"
        questions = derive(xml, data)[3]["pending"]
        self.assertTrue(any(q.get("visits") == [2] for q in questions))
        self.assertFalse(any(q.get("visits") == [1] for q in questions))
        row["passages"][0]["basis"] = "reference"
        with self.assertRaises(ValueError):
            derive(xml, data)

    def test_printed_label_score_layer_singing_part_and_route_are_independent(self):
        from score_expansion import read_assignments
        raw = written([[1, 2]], repeat=False)
        raw = raw.replace(b"</attributes>", b"</attributes><direction><direction-type>"
                          b"<words>Printed heading</words></direction-type></direction>")
        data = book(raw, ["vocal-a", "vocal-b"], {"route-east": "vocal-a", "route-west": "vocal-b"})
        # Different roles on the same source, then one role moves to a different source.
        second = data["vocalParts"]["vocal-b"]
        second.update(notesFrom=layer(1), basis="directive",
                      passages=[across(point(1, 2), "end", "all", notesFrom=layer(2))])
        data["routes"]["route-east"]["passages"] = [across(point(1, 1), "end", "all", vocalPart="vocal-b")]
        result, _, sources, report = derive(raw, data)
        self.assertEqual(every_tick(result, "route-east"), ["vocal-a", "vocal-b", "vocal-b", "vocal-b"])
        self.assertEqual([s[0]["layer"] for s in sources["route-east"]], [1, 1, 2, 2])
        self.assertEqual(report["notCarriedOver"]["words"], [1])

        # Renaming a route must not rename its part or move any source.
        changed = deepcopy(data)
        changed["routes"]["renamed"] = changed["routes"].pop("route-east")
        changed_result, _, changed_sources, _ = derive(raw, changed)
        self.assertEqual(changed_result["vocalLines"]["renamed"], result["vocalLines"]["route-east"])
        self.assertEqual(changed_sources["renamed"], sources["route-east"])
        # Even if the spelling coincides, a missing link is never inferred.
        changed["routes"]["vocal-a"] = changed["routes"].pop("renamed")
        del changed["routes"]["vocal-a"]["vocalPart"]
        with self.assertRaisesRegex(ValueError, "route vocal-a.*neither a vocal part nor a tacet"):
            read_assignments(raw, changed)

    def test_examples_do_not_use_route_ids_as_part_ids(self):
        import json
        from pathlib import Path
        for path in (Path(__file__).resolve().parents[1] / "examples").glob("authoring*.json"):
            with self.subTest(example=path.stem):
                data = json.loads(path.read_bytes())
                singing = data["singing"]
                self.assertTrue(singing["routes"].keys().isdisjoint(singing["score"]["vocalParts"]))

    def test_rest_for_the_whole_part_keeps_its_identity(self):
        raw = written([[1]])
        data = book(raw, ["vocal-a"], {"route-east": "vocal-a", "route-west": "vocal-a"})
        pause = across(point(1, 2), point(1, 3), [1], rest=True, basis="directive")
        data["vocalParts"]["vocal-a"]["passages"] = [pause]
        together = derive(raw, data)[0]
        for who in data["routes"]:
            self.assertEqual(every_tick(together, who), ["vocal-a"] * 8)
            self.assertEqual([h["at"] for h in together["vocalLines"][who]["notes"]], [0, 1, 3, 4, 5, 6, 7])
        del data["vocalParts"]["vocal-a"]["passages"]
        for row in data["routes"].values():
            row["passages"] = [across(point(1, 2), point(1, 3), [1], tacet=True, basis="directive")]
        separate = derive(raw, data)[0]
        for who in data["routes"]:
            self.assertEqual(together["vocalLines"][who]["notes"], separate["vocalLines"][who]["notes"])
            self.assertEqual(every_tick(separate, who)[2], "tacet:" + who)
        data["vocalParts"]["vocal-a"]["passages"] = [dict(pause, notesFrom=layer(1))]
        with self.assertRaises(ValueError):
            derive(raw, data)

    def test_timing_labels_prompt_and_muting_do_not_assign_parts(self):
        from project import project
        xml = written([[1]])
        data = book(xml, ["choir"], {"east": "choir", "west": "choir"})
        data["vocalParts"]["choir"]["passages"] = [across(point(1, 1), point(1, 2), [1], rest=True)]
        score, _, sources, _ = derive(xml, data)
        original = deepcopy((score, sources))
        names = list(data["routes"])
        plan = dict(format="thaulian.practice-guide/v0.3", routes=[], locations=[])
        times = dict(rates=[1], locations={}, notes={}, phrases={}, counts={}, prompts={}, interludes={})
        for i, key in enumerate(["early", "late"]):
            at = f"{i+1}-1-v1"
            plan["locations"].append(dict(at=at, tick=i*4, id=key, measure=1, cycle=i+1, section="A",
                                          singingGroups=[names]))
            times["locations"][at] = {"1": 4*i}
        for name, count in zip(names, (1, 2)):
            phrases = [dict(id=row["id"], tick=row["tick"], cue="both",
                            words=[dict(syllables=1, vocalise=False) for _ in range(3+i)])
                       for i, row in enumerate(plan["locations"])]
            plan["routes"].append(dict(id=name, label=f"Seat {count}", phrases=phrases))
            times["notes"][name] = {i: {"1": [i, i+1]} for i in (0, 2, 3, 4, 5, 6, 7)}
            times["phrases"][name] = {"early": {"1": [0, 4]}, "late": {"1": [4, 8]}}
        before, _ = project(score, plan, inseparable=set(), **times)
        plan["locations"][1]["singingGroups"] = [[n] for n in names]
        for route in plan["routes"]:
            del route["phrases"][1]["cue"]
        plan["routes"][1]["phrases"][1]["performer"] = "Section lead"
        after, _ = project(score, plan, inseparable=set(), **times)
        for i in range(2):
            self.assertEqual(before["routes"][i]["phrases"][0], after["routes"][i]["phrases"][0])
            first = before["routes"][i]["phrases"][1]
            second = after["routes"][i]["phrases"][1]
            self.assertEqual(first["together"], [names[1-i]])
            self.assertEqual(second["together"], [])
            self.assertEqual(first["cue"], "both")
            self.assertNotIn("cue", second)
            for key in ("id", "words", "times", "at"):
                self.assertEqual(first[key], second[key])
        self.assertEqual(after["routes"][1]["phrases"][1]["performer"], "Section lead")
        self.assertEqual(original, (score, sources))

    def test_xml_voice_home_rank_and_singing_part_are_distinct(self):
        from score_expansion import read_assignments
        raw = written([[9, 12]], repeat=False)
        tree = ET.fromstring(raw)
        for n, note in enumerate(tree.findall(".//note")):
            staff = ET.Element("staff")
            staff.text = "2" if n == 6 else "1"
            note.insert(3, staff)
        raw = ET.tostring(tree)
        expanded_score = book(raw, ["part-a", "part-b"], {"route-1": "part-b", "route-2": "part-a"})
        taken = read_assignments(raw, expanded_score)
        self.assertEqual(taken.groups["route-1"], [dict(at=0, group="part-b")])
        selected = [e.selected_head for e in taken.events["route-1"]]
        self.assertEqual([(h["xmlVoice"], h["printedStaff"], h["staff"], h["layer"]) for h in selected],
                         [("12", i, 1, 2) for i in (1, 1, 2, 1)])
        self.assertEqual([h["note"] for h in selected], [5, 6, 7, 8])
        rewritten = raw.replace(b"<voice>12</voice>", b"<voice>34</voice>")
        new = dict(expanded_score, scoreSha256=sha256(rewritten).hexdigest())
        second = read_assignments(rewritten, new)
        self.assertEqual(second.events["route-1"][0].selected_head["xmlVoice"], "34")
        self.assertEqual(derive(raw, expanded_score)[:3], derive(rewritten, new)[:3])

    def test_missing_voice_is_not_a_printed_number_one(self):
        from score_expansion import read_assignments
        raw = written([[1]], repeat=False).replace(b"<voice>1</voice>", b"")
        expanded_score = book(raw, ["part-only"], {"route-1": "part-only"})
        first = read_assignments(raw, expanded_score).events["route-1"][0].selected_head
        self.assertIsNone(first["xmlVoice"])
        self.assertEqual(first["layer"], 1)

    def test_pitch_only_handoff_can_report_unresolved_lyrics_separately(self):
        from score_expansion import read_assignments
        tree = ET.fromstring(written([[1]], repeat=False))
        bar = tree.find("part/measure")
        second = deepcopy(bar.find("note"))
        second.insert(0, ET.Element("chord"))
        second.find("pitch/step").text = "F"
        second.find("lyric/text").text = "B"
        bar.insert(2, second)
        raw = ET.tostring(tree)
        expanded_score = book(raw, ["singing-part"], {"route": "singing-part"})
        expanded_score["vocalParts"]["singing-part"]["notesFrom"]["chord"] = "highest"
        assigned = read_assignments(raw, expanded_score)
        self.assertEqual(assigned.events["route"][0].selected_head["note"], 2)
        self.assertTrue(assigned.word_issues)
        with self.assertRaisesRegex(ValueError, "several notes of one chord"):
            derive(raw, expanded_score)

    def test_a_duplicate_head_is_not_disambiguated_by_xml_order(self):
        from score_expansion import read_assignments
        tree = ET.fromstring(written([[1]], repeat=False))
        bar = tree.find("part/measure")
        second = deepcopy(bar.find("note"))
        second.insert(0, ET.Element("chord"))
        second.remove(second.find("lyric"))
        bar.insert(2, second)
        raw = ET.tostring(tree)
        expanded_score = book(raw, ["singing-part"], {"route": "singing-part"})
        for pos in ("highest", 2, "lowest"):
            expanded_score["vocalParts"]["singing-part"]["notesFrom"]["chord"] = pos
            with self.subTest(pos=pos), self.assertRaisesRegex(ValueError, "same pitch"):
                read_assignments(raw, expanded_score)

    def test_an_overlapping_rest_is_not_a_second_way_to_cover_a_gap(self):
        from score_expansion import read_assignments
        raw = written([[1]], repeat=False).replace(
            b"</measure>", b"<backup><duration>2</duration></backup>"
            b"<note><rest/><duration>2</duration><voice>1</voice></note></measure>")
        expanded_score = book(raw, ["singing-part"], {"route": "singing-part"})
        with self.assertRaisesRegex(ValueError, "note and rest overlap"):
            read_assignments(raw, expanded_score)

    def test_passage_visits_intersect_the_reached_measures(self):
        from score_expansion import read_assignments
        raw = written([[1], [1, 2]], repeat=False)
        data = book(raw, ["part-a", "part-b"], {"route": "part-a"})
        data["orderBasis"] = "editor"
        data["order"] = [{"first": 1, "last": 2, "lyricPass": 1}, {"first": 2, "last": 2, "lyricPass": 1}]
        rule = across(point(1), "end", [2], vocalPart="part-b")
        data["routes"]["route"]["passages"] = [rule]
        self.assertEqual(every_tick(derive(raw, data)[0], "route"), ["part-a"] * 8 + ["part-b"] * 4)
        rule["visits"].append(3)
        with self.assertRaisesRegex(ValueError, "never sung on visit"):
            read_assignments(raw, data)

    def test_full_roster_is_separate_from_the_assignments_and_from_display_labels(self):
        from score_expansion import read_assignments
        raw = written([[1]], repeat=False)
        data = book(raw, ["one-part"], {"first": "one-part"})
        first = derive(raw, data)
        self.assertEqual(first, derive(raw, data, expected_routes=["first"]))
        self.assertEqual(first, derive(raw, data, expected_routes={"first"}))
        for names in ([], ["first", "second"], ["second"], ["first", "first"], ["one-part"], "first"):
            with self.subTest(names=names), self.assertRaisesRegex(ValueError, "route roster"):
                read_assignments(raw, data, expected_routes=names)
        data["routes"]["second"] = dict(vocalPart="one-part", basis="score")
        both = derive(raw, data, expected_routes=["second", "first"])
        self.assertEqual(both[0]["vocalLines"]["first"], both[0]["vocalLines"]["second"])
        with self.assertRaisesRegex(ValueError, "unexpected.*second"):
            derive(raw, data, expected_routes=["first"])

    def test_independent_names_must_match_all_routes(self):
        from score_expansion import roster_ids
        score = written([[1]], repeat=False)
        data = book(score, ["one-part"], {"singer": "one-part"})
        names = dict(format="thaulian.route-names/v0", routes=[
            dict(id="singer", label="A"), dict(id="other", label="B")], abbreviations={})
        with self.assertRaisesRegex(ValueError, "missing"):
            derive(score, data, expected_routes=roster_ids(names))
        names["routes"].pop()
        names["routes"][0]["label"] = "one-part"
        self.assertEqual(set(derive(score, data, expected_routes=roster_ids(names))[0]["vocalLines"]), {"singer"})

    def test_an_event_keeps_both_coordinate_systems_and_separate_origins(self):
        from score_expansion import read_assignments
        raw = written([[9, 12]], repeat=False, no_words={(1, 12)})
        data = book(raw, ["vocal-a", "vocal-b"], {"route": "vocal-b", "other": "vocal-a"})
        data["vocalParts"]["vocal-b"]["wordsFrom"] = layer(1)
        first = read_assignments(raw, data).events["route"][0]
        self.assertEqual((first.route_id, first.vocal_part_id), ("route", "vocal-b"))
        self.assertEqual(first.layer_ordinal, 2)
        self.assertEqual(first.selected_head["xmlVoice"], "12")
        self.assertEqual(first.selected_head["lyrics_by_number"], {})
        self.assertEqual(first.lyric_head["xmlVoice"], "9")
        self.assertEqual(first.lyric_head["lyrics_by_number"]["1"]["text"], "行")
        self.assertFalse(first.chord_has_lyrics)
        self.assertEqual((first.visit, first.lyric_pass), (1, 1))

    def test_diagnostic_separates_printed_voice_and_its_ordinal(self):
        raw = written([[9, 12]], repeat=False, no_words={(1, 12)})
        data = book(raw, ["vocal-a", "vocal-b"], {"route": "vocal-b", "other": "vocal-a"})
        with self.assertRaisesRegex(Unresolved, "layerOrdinal 2.*xmlVoice 12"):
            derive(raw, data)
