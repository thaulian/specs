"""Invented notation for repeated syllables and entries after a rest."""
from copy import deepcopy
from hashlib import sha256
import unittest
import xml.etree.ElementTree as ET

from score_expansion import Unresolved, derive
from test_assignments import across, book, point, layer


def figure(*rows, twice=False):
    """One measure. A dash is a rest; a dot has an attack and no printed word."""
    doc = ET.fromstring('<score-partwise><part id="P1"><measure number="1">'
                        '<attributes><divisions>1</divisions></attributes></measure></part></score-partwise>')
    m = doc.find("part/measure")
    for i, row in enumerate(rows, 1):
        if i > 1:
            ET.SubElement(ET.SubElement(m, "backup"), "duration").text = str(len(rows[0]))
        for cell in row:
            if cell == "_":
                continue
            n = ET.SubElement(m, "note")
            if cell == "-":
                ET.SubElement(n, "rest")
            else:
                n.append(ET.fromstring("<pitch><step>A</step><octave>3</octave></pitch>"))
            ET.SubElement(n, "duration").text = "1"
            ET.SubElement(n, "voice").text = str(i)
            if cell not in ".-":
                ET.SubElement(ET.SubElement(n, "lyric"), "text").text = cell
    if twice:
        ET.SubElement(ET.SubElement(m, "barline", location="right"), "repeat", direction="backward")
    xml = ET.tostring(doc)
    names = "XYZ"[:len(rows)]
    data = book(xml, names, dict(zip("abc", names)))
    data["language"] = "zxx"
    return xml, data


def repeat(data, v=1, visits="all", first=0, until="end"):
    item = across(point(1, first), until, visits, wordsFrom=layer(v), basis="directive")
    data.setdefault("repeats", []).append(item)
    return item


def decide(data, v, at, about="text", **fields):
    entries = data.setdefault("decisions", [])
    item = dict(id=str(len(entries)), basis="directive", status="confirmed", about=about,
                where=[dict(layer(v), measure=1, at=at, visits=[1])], **fields)
    entries.append(item)
    return item


def ref(route="a", v=1, at=0):
    return dict(layer(v), route=route, measure=1, at=at, visit=1)


def words(result, route="a"):
    return [(x["text"], x["notes"]) for x in result[0]["vocalLines"][route]["syllables"]]


def change(xml, data, fn):
    doc = ET.fromstring(xml)
    fn(doc.findall("part/measure/note"))
    xml = ET.tostring(doc)
    data["scoreSha256"] = sha256(xml).hexdigest()
    return xml


class Extensions(unittest.TestCase):
    def test_a_missing_endpoint_does_not_silently_cover_the_entire_run(self):
        for attrs in ({}, {"type": "start"}):
            xml, data = figure("A...B..")
            def mark(notes):
                ET.SubElement(notes[0].find("lyric"), "extend", attrs)
                ET.SubElement(ET.SubElement(notes[1], "lyric"), "extend", type="continue")
                ET.SubElement(notes[4].find("lyric"), "extend", type="start")
                ET.SubElement(ET.SubElement(notes[6], "lyric"), "extend", type="stop")
            result = derive(change(xml, data, mark), data)
            self.assertEqual(words(result), [("A", 4), ("B", 3)])
            self.assertEqual([(h["at"], h["reason"]) for h in result[3]["assumedMelismas"]],
                             [(2, "missingExtensionStop"), (3, "missingExtensionStop")])

    def test_an_editors_language_survives_an_export_without_xml_lang(self):
        xml, data = figure("A..", twice=True)
        decide(data, 1, 0, about="lang", value="fr")["where"][0]["visits"] = "all"
        def printed(notes):
            lyric = notes[0].find("lyric")
            lyric.find("text").set("{http://www.w3.org/XML/1998/namespace}lang", "fr")
            ET.SubElement(lyric, "extend", type="start")
            ET.SubElement(ET.SubElement(notes[1], "lyric"), "extend", type="stop")
        result = derive(change(xml, data, printed), data)
        def returned(notes):
            ET.SubElement(notes[0].find("lyric"), "extend")
        check = derive(change(xml, data, returned), data)
        self.assertEqual(check[:3], result[:3])
        self.assertEqual([x["lang"] for x in check[0]["vocalLines"]["a"]["syllables"]], ["fr", "fr"])
        self.assertEqual(len(result[3]["assumedMelismas"]), 2)
        self.assertEqual(len(check[3]["assumedMelismas"]), 4)

    def test_extension_ends_before_editorial_melisma(self):
        xml, data = figure("A...", twice=True)
        def marked(notes):
            ET.SubElement(notes[0].find("lyric"), "extend", type="start")
            ET.SubElement(ET.SubElement(notes[1], "lyric"), "extend", type="stop")
        result = derive(change(xml, data, marked), data)
        self.assertEqual(words(result), [("A", 4)] * 2)
        self.assertEqual([(h["visit"], h["at"]) for h in result[3]["assumedMelismas"]],
                         [(1, 2), (1, 3), (2, 2), (2, 3)])

    def test_borrowed_extension_and_different_lyric_on_repeat(self):
        xml, data = figure("A...", "....", twice=True)
        data["vocalParts"]["Y"]["wordsFrom"] = layer(1)
        decide(data, 1, 0, printed="A", value="C")
        def alternate(notes):
            ET.SubElement(notes[0].find("lyric"), "extend", type="start")
            other = ET.SubElement(notes[0], "lyric", number="2")
            ET.SubElement(other, "text").text = "B"
            ET.SubElement(other, "extend", type="start")
            for index, number in ((1, "1"), (2, "2")):
                ET.SubElement(ET.SubElement(notes[index], "lyric", number=number), "extend", type="stop")
        result = derive(change(xml, data, alternate), data)
        self.assertEqual(words(result, "b"), [("C", 4), ("B", 4)])
        self.assertCountEqual([(h["route"], h["visit"], h["at"]) for h in result[3]["assumedMelismas"]],
                              [(r, visit, pos) for r in "ab" for visit, pos in ((1, 2), (1, 3), (2, 3))])

    def test_stop_on_a_tied_head_in_the_following_bar(self):
        xml, data = figure("A..")
        doc = ET.fromstring(xml)
        m = doc.find("part/measure")
        start, end, fresh = m.findall("note")
        ET.SubElement(start.find("lyric"), "extend", type="start")
        start.insert(2, ET.Element("tie", type="start"))
        end.insert(2, ET.Element("tie", type="stop"))
        ET.SubElement(ET.SubElement(end, "lyric"), "extend", type="stop")
        following = ET.SubElement(doc.find("part"), "measure", number="2")
        for note in (end, fresh):
            m.remove(note)
            following.append(note)
        xml = ET.tostring(doc)
        data["scoreSha256"] = sha256(xml).hexdigest()
        result = derive(xml, data)
        self.assertEqual(words(result), [("A", 2)])
        self.assertEqual([(h["measure"], h["at"]) for h in result[3]["assumedMelismas"]], [(2, 1)])

    def test_endpoints_are_specific_to_a_lyric_pass(self):
        xml, data = figure("A...", twice=True)
        def stops(notes):
            ET.SubElement(notes[0].find("lyric"), "extend", type="start")
            for pos, turn in ((1, "1"), (2, "2")):
                tail = ET.SubElement(notes[pos], "lyric", {"time-only": turn})
                ET.SubElement(tail, "extend", type="stop")
        result = derive(change(xml, data, stops), data)
        self.assertEqual([(h["visit"], h["at"]) for h in result[3]["assumedMelismas"]],
                         [(1, 2), (1, 3), (2, 3)])



class Repetition(unittest.TestCase):
    def test_repeated_attacks_and_a_melisma_are_different(self):
        xml, data = figure("A...")
        original = derive(xml, data)
        self.assertEqual(words(original), [("A", 4)])
        self.assertEqual(len(original[3]["assumedMelismas"]), 3)
        repeat(data)
        result = derive(xml, data)
        self.assertEqual(words(result), [("A", 1)] * 4)
        self.assertEqual(result[3]["assumedMelismas"], [])
        self.assertEqual([h for h in result[2]["a"]], original[2]["a"])

    def test_stop_extension_then_reattack_and_require_an_explicit_stop(self):
        xml, data = figure("A...")
        repeat(data)
        def start(notes):
            ET.SubElement(notes[0].find("lyric"), "extend", type="start")
        def stop(notes):
            ET.SubElement(ET.SubElement(notes[1], "lyric"), "extend", type="continue")
            ET.SubElement(ET.SubElement(notes[2], "lyric"), "extend", type="stop")
        xml = change(xml, data, start)
        with self.assertRaisesRegex(Unresolved, "extension"):
            derive(xml, data)
        xml = change(xml, data, stop)
        self.assertEqual(words(derive(xml, data)), [("A", 3), ("A", 1)])

    def test_no_repetition_on_a_tie(self):
        xml, data = figure("A...")
        repeat(data)
        def tie(notes):
            for n, kind in zip(notes, ("start", "stop")):
                n.insert(2, ET.Element("tie", type=kind))
        xml = change(xml, data, tie)
        out = derive(xml, data)
        self.assertEqual(words(out), [("A", 1)] * 3)
        self.assertEqual(len(out[2]["a"][0]), 2)

    def test_no_guess_after_silence_or_at_start(self):
        for row in ("A-..", ".A.."):
            xml, data = figure(row)
            repeat(data)
            with self.subTest(row), self.assertRaises(Unresolved):
                derive(xml, data)

    def test_repeat_the_effective_word_on_the_specified_pass(self):
        xml, data = figure("A.U.", twice=True)
        repeat(data, visits=[2])
        self.assertEqual(words(derive(xml, data)), [("A", 2), ("U", 2), ("A", 1), ("A", 1), ("U", 1), ("U", 1)])
        xml, data = figure("A...")
        repeat(data)
        decide(data, 1, 1, value="B")
        decide(data, 1, 1, about="reading", value="spoken")
        decide(data, 1, 1, about="lang", value="en")
        result = derive(xml, data)
        self.assertEqual(words(result), [("A", 1)] + [("B", 1)] * 3)
        self.assertEqual(result[0]["vocalLines"]["a"]["syllables"][3], dict(text="B", notes=1, lang="en", reading="spoken"))

    def test_switch_into_a_layer_with_a_written_repetition_rule(self):
        xml, data = figure("A...", "EEEE")
        repeat(data)
        data["routes"]["b"]["passages"] = [across(point(1, 2), "end", "all", vocalPart="X")]
        result = derive(xml, data)
        self.assertEqual(words(result, "b"), [("E", 1)] * 2 + [("A", 1)] * 2)
        data["vocalParts"]["Z"] = deepcopy(data["vocalParts"]["X"])
        data["routes"]["b"]["passages"][0]["vocalPart"] = "Z"
        decide(data, 1, 0, printed="A", value="U", routes=["a"])
        result = derive(xml, data)
        self.assertEqual(words(result), [("U", 1)] * 4)
        self.assertEqual(words(result, "b")[-2:], [("A", 1)] * 2)

    def test_borrow_a_repeated_word_but_not_someone_elses_correction(self):
        xml, data = figure("A...", "--..")
        repeat(data)
        data["vocalParts"]["Y"]["wordsFrom"] = layer(1)
        change_a = decide(data, 1, 0, printed="A", value="B", routes=["a"])
        result = derive(xml, data)
        self.assertEqual(words(result), [("B", 1)] * 4)
        self.assertEqual(words(result, "b"), [("A", 1)] * 2)
        change_a["routes"].append("b")
        result = derive(xml, data)
        self.assertEqual(words(result, "b"), [("B", 1)] * 2)
        self.assertEqual([x["from"]["at"] for x in result[3]["borrowedLyrics"]], [0, 0])
        def held(notes):
            ET.SubElement(notes[0].find("lyric"), "extend", type="start")
            ET.SubElement(ET.SubElement(notes[3], "lyric"), "extend", type="stop")
        held_xml = change(xml, data, held)
        with self.assertRaises(Unresolved):
            derive(held_xml, data)

    def test_missing_or_conflicting_scope(self):
        for change in (dict(visits=[1, 2]), dict(wordsFrom=layer(8)), dict(basis="reference"), dict(until=point(1))):
            xml, data = figure("A...")
            repeat(data).update(change)
            with self.subTest(change), self.assertRaises(ValueError):
                derive(xml, data)
        xml, data = figure("A...")
        repeat(data)
        repeat(data, first=2)
        with self.assertRaisesRegex(ValueError, "overlap"):
            derive(xml, data)


class Continuing(unittest.TestCase):
    def test_reference_to_an_actual_syllable_in_another_route(self):
        xml, data = figure("A...", "---.")
        with self.assertRaises(Unresolved):
            derive(xml, data)
        decide(data, 2, 3, continues=ref())
        decide(data, 1, 0, about="reading", value="spoken")
        first = derive(xml, data)
        self.assertEqual(words(first, "b"), [("A", 1)])
        self.assertNotIn("reading", first[0]["vocalLines"]["b"]["syllables"][0])
        decide(data, 1, 0, printed="A", value="B")
        decide(data, 1, 0, about="lang", value="eo")
        second = derive(xml, data)
        self.assertEqual(second[0]["vocalLines"]["b"]["syllables"], [dict(text="B", lang="eo", notes=1)])
        self.assertEqual(second[3]["continued"][0]["from"], ref())
        self.assertEqual(second[3]["continued"][0]["to"]["route"], "b")
        data["routes"] = dict(reversed(data["routes"].items()))
        self.assertEqual(derive(xml, data), second)

    def test_the_source_can_still_be_holding_one_long_note(self):
        xml, data = figure("A___", "--.Z")
        xml = change(xml, data, lambda notes: setattr(notes[0].find("duration"), "text", "4"))
        decide(data, 2, 2, continues=ref())
        result = derive(xml, data)
        self.assertEqual(words(result, "b"), [("A", 1), ("Z", 1)])
        self.assertEqual(words(result), [("A", 1)])

    def test_an_identical_printed_word_is_a_new_source(self):
        for source in ("A--B", "A.B.", "A.A."):
            xml, data = figure(source, "---.")
            decide(data, 2, 3, continues=ref())
            with self.subTest(source), self.assertRaisesRegex(ValueError, "continu"):
                derive(xml, data)
        xml, data = figure("A...", "---.")
        repeat(data)
        decide(data, 2, 3, continues=ref())
        self.assertEqual(words(derive(xml, data), "b"), [("A", 1)])

    def test_two_entrances_on_one_head_and_repeat_after_the_transfer(self):
        xml, data = figure("A..-", "--..")
        # Both layers change at the third onset. The transferable source is before that onset.
        data["routes"]["a"]["passages"] = [across(point(1, 2), "end", "all", vocalPart="Y")]
        repeat(data, v=2, first=2)
        decide(data, 2, 2, continues=ref())
        result = derive(xml, data)
        self.assertEqual(words(result, "b"), [("A", 1), ("A", 1)])
        self.assertEqual(words(result), [("A", 2), ("A", 1), ("A", 1)])
        self.assertEqual(len(result[3]["continued"]), 2)

    def test_another_reference_cannot_lend_and_a_silent_position_cannot_lend(self):
        xml, data = figure("A...", "-...", "--..")
        decide(data, 2, 1, continues=ref())
        q = decide(data, 3, 2, continues=ref("b", 2, 1))
        for origin in (ref("b", 2, 1), ref("a", 1, 1), ref("b", 2, 0), ref("missing"), ref("c", 3, 2)):
            q["continues"] = origin
            with self.subTest(origin), self.assertRaisesRegex(ValueError, "continu"):
                derive(xml, data)

    def test_a_target_cannot_borrow_from_the_future_or_the_wrong_visit(self):
        xml, data = figure("A.B.", "Z...")
        q = decide(data, 2, 1, continues=ref(at=2))
        for origin in (ref(at=2), dict(ref(), visit=2), ref(at=1)):
            q["continues"] = origin
            with self.subTest(origin), self.assertRaisesRegex(ValueError, "continu"):
                derive(xml, data)

    def test_chord_with_two_different_lyric_sources_is_ambiguous(self):
        xml, data = figure("A...", "....")
        del data["routes"]["a"]
        del data["vocalParts"]["X"]
        data["vocalParts"]["Y"]["wordsFrom"] = layer(1)
        doc = ET.fromstring(xml)
        bar = doc.find("part/measure")
        another = deepcopy(bar.find("note"))
        another.find("pitch/step").text = "F"
        another.insert(0, ET.Element("chord"))
        bar.insert(2, another)
        xml = ET.tostring(doc)
        data["scoreSha256"] = sha256(xml).hexdigest()
        with self.assertRaisesRegex(ValueError, "several sources"):
            derive(xml, data)

    def test_repeated_switches_keep_one_singers_first_actual_source(self):
        raw, edit = figure("--..-", "A.--.")
        edit["routes"]["b"]["passages"] = [across(point(1, 2), point(1, 4), [1], vocalPart="X")]
        repeat(edit, 2, until=point(1, 2))
        repeat(edit, 1, first=2, until=point(1, 4))
        decide(edit, 1, 2, continues=ref("b", 2))
        final = decide(edit, 2, 4, continues=ref("b", 2))
        result = derive(raw, edit)
        self.assertEqual(words(result, "b"), [("A", 1)] * 5)
        self.assertEqual({x["from"]["at"] for x in result[3]["continued"]}, {0})
        final["continues"] = ref("b", 1, 2)
        with self.assertRaisesRegex(ValueError, "continu"):
            derive(raw, edit)

    def test_a_supplied_word_can_be_borrowed_at_the_actual_onset(self):
        raw, edit = figure("A...", "....")
        edit["vocalParts"]["Y"]["wordsFrom"] = layer(1)
        decide(edit, 1, 1, value="B")
        result = derive(raw, edit)
        self.assertEqual(words(result, "b"), [("A", 1), ("B", 3)])
        repeat(edit)
        self.assertEqual(words(derive(raw, edit), "b"), [("A", 1)] + [("B", 1)] * 3)

    def test_a_tied_continuation_has_no_new_word_to_lend(self):
        raw, edit = figure("A...", "-...")
        def tie(notes):
            for n, kind in zip(notes, ("start", "stop")):
                n.insert(2, ET.Element("tie", type=kind))
        raw = change(raw, edit, tie)
        repeat(edit)
        edit["vocalParts"]["Y"]["wordsFrom"] = layer(1)
        with self.assertRaisesRegex(Unresolved, "no word after a rest"):
            derive(raw, edit)

    def test_open_language_or_reading_is_retained_for_a_repetition(self):
        raw, edit = figure("A...")
        repeat(edit)
        for field in ("lang", "reading"):
            item = decide(edit, 1, 0, about=field)
            item.update(status="open", question="Which?")
        result = derive(raw, edit)
        self.assertEqual(result[0]["vocalLines"]["a"]["syllables"], [dict(text="A", lang="und", notes=1)] * 4)
        self.assertEqual(result[3]["pending"], edit["decisions"])

    def test_borrowed_repetition_retains_the_source_when_changing_layer(self):
        raw, edit = figure("A...", "....", "....")
        del edit["routes"]["c"]
        repeat(edit, until=point(1, 2))
        edit["vocalParts"]["Y"]["wordsFrom"] = layer(1)
        edit["vocalParts"]["Z"]["wordsFrom"] = layer(1)
        edit["routes"]["b"]["passages"] = [across(point(1, 2), "end", "all", vocalPart="Z")]
        self.assertEqual(words(derive(raw, edit), "b"), [("A", 1), ("A", 3)])
        edit["vocalParts"]["Z"]["notesFrom"] = layer(2)
        del edit["vocalParts"]["Z"]["wordsFrom"]
        with self.assertRaisesRegex(Unresolved, "middle of a word"):
            derive(raw, edit)

    def test_repetition_respects_the_selected_chord_head_in_both_xml_orders(self):
        base, edit = figure("A...")
        edit["vocalParts"]["X"]["notesFrom"]["chord"] = "highest"
        repeat(edit)
        decide(edit, 1, 1, value="Z")["where"][0]["pitch"] = 59
        for order in ((1, 2), (2, 1)):
            doc = ET.fromstring(base)
            bar = doc.find("part/measure")
            n = bar.findall("note")[1]
            extra = deepcopy(n)
            extra.insert(0, ET.Element("chord"))
            bar.insert(list(bar).index(n)+1, extra)
            for x, i in zip((n, extra), order):
                x.find("pitch/step").text = "A" if i == 1 else "B"
            raw = ET.tostring(doc)
            edit["scoreSha256"] = sha256(raw).hexdigest()
            self.assertEqual(words(derive(raw, edit)), [("A", 1)] + [("Z", 1)] * 3)

    def test_a_replacement_inherits_the_sources_language_and_not_the_overridden_language(self):
        raw, edit = figure("A...", "-B..")
        def langs(notes):
            for index, lang in ((0, "ca"), (5, "ja")):
                notes[index].find("lyric/text").set("{http://www.w3.org/XML/1998/namespace}lang", lang)
        raw = change(raw, edit, langs)
        decide(edit, 2, 1, printed="B", continues=ref())
        repeat(edit, 2)
        self.assertEqual([s["lang"] for s in derive(raw, edit)[0]["vocalLines"]["b"]["syllables"]], ["ca"] * 3)

    def test_a_corrected_loan_keeps_its_provenance_and_written_extension(self):
        raw, edit = figure("A...", "....")
        edit["vocalParts"]["Y"]["wordsFrom"] = layer(1)
        decide(edit, 1, 0, printed="A", value="B")
        def mark(notes):
            ET.SubElement(notes[0].find("lyric"), "extend", type="start")
            ET.SubElement(ET.SubElement(notes[3], "lyric"), "extend", type="stop")
        raw = change(raw, edit, mark)
        repeat(edit)
        result = derive(raw, edit)
        self.assertEqual(words(result, "b"), [("B", 4)])
        self.assertEqual(result[3]["assumedMelismas"], [])
        self.assertEqual(result[3]["borrowedLyrics"][0]["route"], "b")

    def test_a_supplied_intervening_word_is_as_real_as_a_printed_one(self):
        for row in ("AB..", "A..."):
            raw, edit = figure(row, "....")
            tree = ET.fromstring(raw)
            bar = tree.find("part/measure")
            notes = bar.findall("note")
            # Route b holds its first word through an attack on the source layer.
            # At its next attack, it must not silently skip a new word in between.
            notes[4].find("duration").text = "2"
            bar.remove(notes[5])
            raw = ET.tostring(tree)
            edit["scoreSha256"] = sha256(raw).hexdigest()
            edit["vocalParts"]["Y"]["wordsFrom"] = layer(1)
            if row[1] == ".":
                change_word = decide(edit, 1, 1, value="B")
            with self.subTest(row=row), self.assertRaisesRegex(Unresolved, "began in between"):
                derive(raw, edit)
            if row[1] == ".":
                # A correction for a alone cannot change b's reading of that layer.
                change_word["routes"] = ["a"]
                result = derive(raw, edit)
                self.assertEqual(words(result, "a"), [("A", 1), ("B", 3)])
                self.assertEqual(words(result, "b"), [("A", 3)])
