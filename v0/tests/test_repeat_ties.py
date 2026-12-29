"""Fictional repeat paths. Singing order, lyric rows and ties are independent."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from score_expansion import derive
import package
from manuscript_fixture import manuscript


def note(word="", *, step="D", start=None, stop=None, chord=False, marks="", extra="", staff=1, voice=1):
    signs = ""
    for kind, times in (("stop", stop), ("start", start)):
        if times is not None:
            only = "" if times is True else f' time-only="{times}"'
            signs += f'<tie type="{kind}"{only}/>'
    words = f"<lyric><text>{word}</text></lyric>" if word else ""
    return (f"<note>{'<chord/>' if chord else ''}<pitch><step>{step}</step><octave>4</octave></pitch>"
            f"<duration>1</duration>{signs}{extra}<voice>{voice}</voice><staff>{staff}</staff>{marks}{words}</note>")


def bar(notes, *, first=False, back=0, ending=""):
    left = '<repeat direction="forward"/>' if first else ""
    right = f'<repeat direction="backward" times="{back}"/>' if back else ""
    if ending:
        left = f'<ending number="{ending}" type="start"/>' + left
        right = f'<ending number="{ending}" type="stop"/>' + right
    return (f'<barline location="left">{left}</barline>' if left else "") + notes + (
        f'<barline location="right">{right}</barline>' if right else "")


def score(voices, piano=None, *, order=None, order_basis=None, decisions=()):
    names = {"V": voices}
    if piano:
        names["K"] = piano
    parts = "".join(f'<score-part id="{p}"><part-name>{p}</part-name></score-part>' for p in names)
    xml = f'<score-partwise version="4.0"><part-list>{parts}</part-list>'
    for part, measures in names.items():
        xml += f'<part id="{part}">'
        for i, content in enumerate(measures, 1):
            xml += f'<measure number="{i}"><attributes><divisions>1</divisions></attributes>{content}</measure>'
        xml += "</part>"
    raw = (xml + "</score-partwise>").encode()
    edit = dict(language="zxx", ticksPerQuarter=1,
                scoreSha256=sha256(raw).hexdigest(), routes={"x": dict(vocalPart="base", basis="score")},
                vocalParts={"base": dict(notesFrom=dict(part="V", staff=1, layer=1), basis="score")},
                decisions=list(decisions))
    if piano:
        edit["instruments"] = ["K"]
    if order:
        edit["order"] = [{"first": i, "last": i, "lyricPass": p} for i, p in order]
    if order_basis:
        edit["orderBasis"] = order_basis
    return raw, edit


def lengths(lines):
    return [sum(h["ticks"] for h in note.get("heads", [note])) for note in lines["vocalLines"]["x"]["notes"]]


def ends(piano):
    return [(n["at"], n["pitch"], bool(n.get("tie")), bool(n.get("tieStart")))
            for n in piano["parts"]["K"]["notes"]]


def add_word(measure, visit):
    return dict(id="entry", about="text", basis="directive", status="confirmed", value="la",
                where=[dict(part="V", staff=1, layer=1, at=0, measure=measure, visits=[visit])])
from vocal_digest import canonical as jcs


class RepeatTies(unittest.TestCase):
    def exit(self, times, **kwargs):
        return score([bar(note("la", start=times), first=True, back=2),
                      note(stop=True, marks="<notations><articulations><staccato/></articulations></notations>")],
                     [note(start=times) + note(step="G", chord=True), note(stop=True, staff=2)], **kwargs)

    def test_only_last_visit_holds_even_when_always_singing_the_first_row(self):
        for order in (None, [(1, 1), (1, 1), (2, 1)]):
            args = self.exit("2", order=order)
            lines, piano, sources, report = derive(*args, locate_instruments=True)
            self.assertEqual(lengths(lines), [1, 2])
            self.assertEqual(lines["vocalLines"]["x"]["notes"][1]["heads"], [
                dict(ticks=1), dict(ticks=1, marks=["staccato"])])
            self.assertEqual([[(h["measure"], h["visit"]) for h in group] for group in sources["x"]],
                             [[(1, 1)], [(1, 2), (2, 1)]])
            self.assertEqual(ends(piano), [(0, 62, False, False), (0, 67, False, False),
                                           (1, 62, False, True), (1, 67, False, False), (2, 62, True, False)])
            self.assertEqual(piano["parts"]["K"]["notes"][-1]["crossStaff"], 2)
            self.assertNotIn("tiesSkippedAtJumps", report)
            self.assertFalse(report["tiesHeldByOthers"])
            plain = derive(*args)[1]["parts"]["K"]["notes"]
            self.assertTrue(plain[-1]["tie"])
            self.assertFalse(any("tieStart" in n or "source" in n for n in plain))

    def test_a_head_can_receive_on_entry_and_start_on_exit(self):
        args = score([note("li", start=True), bar(note(stop="1", start="2"), first=True, back=2), note(stop=True)],
                     [note(start=True), note(stop="1", start="2"), note(stop=True)],
                     order=[(1, 1), (2, 1), (2, 1), (3, 1)], decisions=[add_word(2, 2)])
        lines, piano, _, _ = derive(*args, locate_instruments=True)
        self.assertEqual(lengths(lines), [2, 2])
        self.assertEqual([s["text"] for s in lines["vocalLines"]["x"]["syllables"]], ["li", "la"])
        self.assertEqual(ends(piano), [(0, 62, False, True), (1, 62, True, False),
                                       (2, 62, False, True), (3, 62, True, False)])

    def test_lists_count_real_visits_through_written_returns(self):
        order = [(i, 1) for i in (1, 2, 1, 1, 2)]
        for times in ("1,3", "1, 3", "  1,   3  "):
            args = score([note("la", start=times), note(stop=True)], order=order, order_basis="directive")
            self.assertEqual(lengths(derive(*args)[0]), [2, 1, 2])

    def test_instrument_endpoints_are_filtered_per_chord_member(self):
        args = score([bar(note("la"), first=True, back=2), note("lo")],
                     [note(start="2") + note(step="G", chord=True), note(stop=True)])
        _, piano, _, _ = derive(*args, locate_instruments=True)
        self.assertEqual([(n["pitch"], n["source"]["visit"]) for n in piano["parts"]["K"]["notes"]
                          if n.get("tieStart")], [(62, 2)])

    def test_bad_selectors_are_never_silently_ignored(self):
        for times in ("", "0", "-1", "+1", "01", "1.0", "1,", "1 2", "1,1", "2,1", "1,0", "1 ,2", "２", "9" * 80):
            with self.subTest(times=times), self.assertRaisesRegex(ValueError, "tie.*time-only"):
                derive(*score([note("la", start=times), note(stop=True)]))
        with self.assertRaisesRegex(ValueError, "tie.*time-only"):
            derive(*score([note("la", start="1,2"), note(stop=True)]))
        with self.assertRaisesRegex(ValueError, "tie.*time-only"):
            derive(*score([note("la"), note("lo")], [note(start="2"), note(stop=True)]))

    def test_marked_vocal_endpoints_must_have_partners_on_the_selected_visits(self):
        for times in ("1", "1,2"):
            with self.assertRaisesRegex(ValueError, "tie"):
                derive(*self.exit(times))
        with self.assertRaisesRegex(ValueError, "hold over|tie"):
            derive(*score([bar(note("la", start="2"), first=True), bar(note(stop=True), back=2)]))

    def test_new_word_at_a_jump_but_the_tie_is_real_on_exit(self):
        lines, piano, _, report = derive(*self.exit(True), locate_instruments=True)
        self.assertEqual(lengths(lines), [1, 2])
        self.assertEqual([n[0] for n in ends(piano) if n[-1]], [1])
        self.assertFalse(report["tiesHeldByOthers"])
        self.assertEqual(sorted((r["part"], r["measure"], r["visit"], r["end"])
                                for r in report["tiesSkippedAtJumps"]),
                         [("K", 1, 1, "start"), ("V", 1, 1, "start")])

    def test_final_stop_after_an_earlier_complete_tie(self):
        lines, _, _, report = derive(*score([note("la", start=True), note(stop=True)],
                                           order=[(1, 1), (2, 1), (1, 1)], order_basis="directive"))
        self.assertEqual(lengths(lines), [2, 1])
        self.assertEqual(report["tiesSkippedAtJumps"][0]["visit"], 2)

    def test_ordinary_repeats_still_require_both_ends(self):
        for damaged in ([bar(note("la", start=True), first=True), bar(note("lo"), back=2)],
                        [bar(note("la", start=True), first=True, back=2), note("lo")]):
            with self.assertRaisesRegex(ValueError, "tie"):
                derive(*score(damaged))
        lines, _, _, report = derive(*score([bar(note("la", start=True), first=True),
                                              bar(note(stop=True), back=2)]))
        self.assertEqual(lengths(lines), [2, 2])
        self.assertNotIn("tiesSkippedAtJumps", report)

    def test_shared_ending_uses_the_written_turn_not_its_visit_or_lyric_number(self):
        # Ending 2/3 is heard twice. Only its first visit is on turn two.
        voices = [bar(note("la", start="2"), first=True),
                  bar(note("li"), ending="1", back=2),
                  bar(note(stop="2"), ending="2,3", back=2), bar(note("lu"), ending="4")]
        piano = [note(start="2"), note(), note(stop="2"), note()]
        order = [(i, 1) for i in (1, 2, 1, 3, 1, 3, 1, 4)]
        for path in (None, order):
            args = score(voices, piano, order=path, decisions=[add_word(3, 2)])
            lines, keys, sources, report = derive(*args, locate_instruments=True)
            self.assertEqual(lengths(lines), [1, 1, 2, 1, 1, 1, 1])
            self.assertEqual([(h["measure"], h["visit"]) for h in sources["x"][2]], [(1, 2), (3, 1)])
            self.assertEqual([n[0] for n in ends(keys) if n[2]], [3])
            self.assertNotIn("tiesSkippedAtJumps", report)
        with self.assertRaisesRegex(ValueError, "tie time-only.*ending"):
            derive(*score(voices, order=order[:-1], order_basis="directive"))
        voices[2] = bar(note(stop="1"), ending="2,3", back=2)
        with self.assertRaisesRegex(ValueError, "tie time-only.*turn"):
            derive(*score(voices))

    def test_both_endings_can_hold_the_same_note(self):
        voices = [bar(note("la", start=True), first=True),
                  bar(note(stop=True), ending="1", back=2), bar(note(stop=True), ending="2")]
        lines, _, sources, report = derive(*score(voices))
        self.assertEqual(lengths(lines), [2, 2])
        self.assertEqual([[h["measure"] for h in seq] for seq in sources["x"]], [[1, 2], [1, 3]])
        self.assertNotIn("tiesSkippedAtJumps", report)

    def test_same_pitch_without_a_new_word_at_a_jump_needs_a_decision(self):
        def endings(first, step):
            return score([bar(note("la", start=first), first=True),
                          bar(note(stop=True), ending="1", back=2), bar(note(step=step), ending="2")])
        with self.assertRaisesRegex(ValueError, "same pitch.*tie time-only"):
            derive(*endings(True, "D"))
        self.assertEqual(lengths(derive(*endings("1", "D"))[0]), [2, 1, 1])
        lines, _, _, report = derive(*endings(True, "E"))
        self.assertEqual(lengths(lines), [2, 1, 1])
        self.assertEqual([(r["route"], r["visit"]) for r in report["tiesSkippedAtJumps"]], [("x", 2)])

    def test_a_jump_to_a_rest_does_not_carry_a_note_over_the_rest(self):
        rest = "<note><rest/><duration>1</duration></note>"
        lines, _, _, report = derive(*score([bar(rest + note("na", start=True), first=True, back=2),
                                             note(stop=True)]))
        self.assertEqual(lengths(lines), [1, 2])
        self.assertEqual(report["tiesSkippedAtJumps"][0]["end"], "start")

    def test_an_incoming_tie_on_the_first_entry_only(self):
        # On re-entry the jump comes from E, and the editor supplied the new word.
        args = score([note("la", start=True), bar(note(stop=True) + note("lo", step="E"), first=True, back=2)],
                     [note(start=True), note(stop=True) + note(step="E")], decisions=[add_word(2, 2)])
        lines, piano, _, report = derive(*args, locate_instruments=True)
        self.assertEqual(lengths(lines), [2, 1, 1, 1])
        self.assertEqual([n[0] for n in ends(piano) if n[2]], [1])
        self.assertEqual([(r["end"], r["measure"], r["visit"]) for r in report["tiesSkippedAtJumps"]],
                         [("stop", 2, 2), ("stop", 2, 2)])

    def test_a_tie_can_follow_the_return_itself(self):
        # Only the first entry starts a word. Only the jump connects the two bars.
        duration = '<note><rest/><duration>1</duration></note>'
        args = score([bar(note(stop="2"), first=True), bar(note("la", start="1"), back=2), duration],
                     [note(stop="2"), note(start="1"), duration], decisions=[add_word(1, 1)])
        lines, piano, sources, _ = derive(*args, locate_instruments=True)
        self.assertEqual(lengths(lines), [1, 2, 1])
        self.assertEqual([(h["measure"], h["visit"]) for h in sources["x"][1]], [(2, 1), (1, 2)])
        self.assertEqual([t for t, _, stop, _ in ends(piano) if stop], [2])

    def test_two_timed_starts_and_a_drawn_line_are_distinct(self):
        extra = '<tie type="start" time-only="3"/>'
        args = score([note("la", start="1", extra=extra), note(stop=True)],
                     order=[(i, 1) for i in (1, 2, 1, 1, 2)], order_basis="directive")
        self.assertEqual(lengths(derive(*args)[0]), [2, 1, 2])
        drawn = '<notations><tied type="start"/><tied type="stop"/></notations>'
        lines, _, _, report = derive(*score([bar(note("la", marks=drawn), first=True, back=2)]))
        self.assertEqual(lengths(lines), [1, 1])
        self.assertEqual(report["notCarriedOver"], {"tied start": [1], "tied stop": [1]})

    def test_checked_archive_keeps_the_original_and_refuses_a_false_cut(self):
        xml, edit = self.exit("2")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            paper, book, song = root / "score.musicxml", root / "authoring.json", root / "song"
            paper.write_bytes(xml)
            book.write_bytes(json.dumps(manuscript(edit, 2, "Sample")).encode())
            identity = "4806c78e-3372-48fd-b208-a6f0de487cc7"
            package.pack(None, song, identity, "Sample", [], musicxml=paper, authoring=book)
            checked = package.read_score(song)
            self.assertEqual(checked.files["score.musicxml"], xml)
            self.assertEqual(checked.files["authoring.json"], jcs(book.read_bytes()))
            self.assertEqual([row[0] for row in ends(checked.derived["instruments"]) if row[-1]], [1])
            lines = json.loads(checked.expanded_files["vocal-lines.json"])
            self.assertEqual(lengths(lines), [1, 2])
            line = lines["vocalLines"]["x"]
            line["notes"] = [dict(at=i, ticks=1, pitch=62) for i in range(3)]
            line["syllables"][-1]["notes"] = 2
            altered = root / "altered"
            altered.write_bytes(json.dumps(lines).encode())
            with self.assertRaisesRegex(ValueError, "without separate"):
                package.pack(altered, root / "invalid", identity, "Sample", [], musicxml=paper, authoring=book)
            self.assertFalse((root / "invalid").exists())

    def test_no_selector_can_be_hidden_behind_an_unrestricted_mark(self):
        for first, second in ((True, "2"), ("2", True)):
            extra = '<tie type="start"' + (f' time-only="{second}"' if second is not True else "") + '/>'
            with self.assertRaisesRegex(ValueError, "tie.*time-only"):
                derive(*score([note("la", start=first, extra=extra), note(stop=True)]))
        with self.assertRaisesRegex(ValueError, "tie type"):
            derive(*score([note("la", extra='<tie type="continue"/>')]))

    def test_instrument_grace_tie_must_lead_to_a_distinct_head(self):
        grace = note(start=True).replace("<pitch>", "<grace/><pitch>").replace("<duration>1</duration>", "")
        _, keys, _, _ = derive(*score([note("la")], [grace + note(stop=True)]), locate_instruments=True)
        self.assertEqual(ends(keys), [(0, 62, False, True), (0, 62, True, False)])
        self_tie = grace.replace("<tie ", '<tie type="stop"/><tie ')
        _, keys, _, report = derive(*score([note("la")], [self_tie + note()]), locate_instruments=True)
        self.assertFalse(any(a or b for _, _, a, b in ends(keys)))
        self.assertEqual(len(report["unmatchedInstrumentTies"]), 2)

    def test_piano_tie_can_change_voices_when_both_ends_are_unique(self):
        for staff in (1, 2):
            args = score([note("la"), note("li")], [note(start=True), note(stop=True, voice=2, staff=staff)])
            for locate in (True, False):
                _, keys, _, report = derive(*args, locate_instruments=locate)
                self.assertEqual(ends(keys), [(0, 62, False, locate), (1, 62, True, False)])
                common = dict(part="K", pitch=62, at=0, note=1, visit=1)
                self.assertEqual(report["crossLayerInstrumentTies"], [
                    dict(start=dict(common, measure=1, staff=1, layer=1),
                         stop=dict(common, measure=2, staff=staff, layer=2 if staff == 1 else 1))])
                self.assertNotIn("unmatchedInstrumentTies", report)

    def test_match_home_voices_before_considering_a_change_of_voice(self):
        rewind = "<backup><duration>1</duration></backup>"
        start = note(start=True) + rewind + note(start=True, voice=2)
        stop = note(stop=True, voice=3) + rewind + note(stop=True, voice=2)
        _, keys, _, report = derive(*score([note("la"), note("li")], [start, stop]), locate_instruments=True)
        self.assertEqual(sum(n[2] for n in ends(keys)), 2)
        self.assertEqual([(p["start"]["layer"], p["stop"]["layer"])
                          for p in report["crossLayerInstrumentTies"]], [(1, 3)])
        self.assertNotIn("unmatchedInstrumentTies", report)

    def test_ambiguous_instrument_ties_do_not_silence_any_head(self):
        rewind = "<backup><duration>1</duration></backup>"
        for v in (1, 2):
            start = note(start=True) + rewind + note(start=True, voice=v)
            stop = note(stop=True, voice=3)
            _, keys, _, report = derive(*score([note("la"), note("li")], [start, stop]), locate_instruments=True)
            self.assertEqual(len(ends(keys)), 3)
            self.assertFalse(any(a or b for _, _, a, b in ends(keys)))
            self.assertNotIn("crossLayerInstrumentTies", report)
            self.assertCountEqual([(i["measure"], i["note"], i["end"]) for i in report["unmatchedInstrumentTies"]],
                                  [(1, 1, "start"), (1, 2, "start"), (2, 1, "stop")])

    def test_missing_instrument_endpoints_are_reported_even_when_timed(self):
        for bars, sides in (([note(start=True), note()], ["start"]),
                            ([note(start="1"), note(step="G", stop=True)], ["start", "stop"]),
                            ([note(start=True), note(step="G"), note(stop=True)], ["start", "stop"])):
            args = score([note("la")] * len(bars), bars)
            for locate in (False, True):
                lines, keys, _, report = derive(*args, locate_instruments=locate)
                self.assertEqual(lengths(lines), [1] * len(bars))
                self.assertFalse(any(a or b for _, _, a, b in ends(keys)))
                self.assertCountEqual([i["end"] for i in report["unmatchedInstrumentTies"]], sides)
                self.assertNotIn("tiesSkippedAtJumps", report)

    def test_only_the_unmatched_side_of_an_instrument_head_is_removed(self):
        args = score([note("la"), note("li")], [note(start=True, stop=True), note(stop=True, start=True)])
        _, keys, _, report = derive(*args, locate_instruments=True)
        self.assertEqual(ends(keys), [(0, 62, False, True), (1, 62, True, False)])
        self.assertCountEqual([(i["measure"], i["end"]) for i in report["unmatchedInstrumentTies"]],
                              [(1, "stop"), (2, "start")])

    def test_skipped_and_unassigned_heads_do_not_impose_turns_on_the_singers(self):
        raw, edit = score([note("la"), bar(note("li", start="2"), ending="1", back=2), note("lu")],
                          order=[(1, 1), (3, 1)], order_basis="directive")
        self.assertEqual(derive(raw, edit)[3]["unsungMeasures"], [2])
        raw, edit = score([note("la")], [note(start="2")])
        del edit["instruments"]
        self.assertIn("K", derive(raw, edit)[3]["unassignedParts"])
        raw, edit = score([note("la") + note(step="E", start="2", chord=True)])
        edit["vocalParts"]["base"]["notesFrom"]["chord"] = "lowest"
        self.assertEqual(lengths(derive(raw, edit)[0]), [1])
        edit["vocalParts"]["base"]["notesFrom"]["chord"] = "highest"
        with self.assertRaisesRegex(ValueError, "tie time-only.*turn"):
            derive(raw, edit)

    def test_a_decision_can_supply_the_new_word_at_a_jump(self):
        bars = [bar(note("li", start=True), first=True), bar(note(stop=True), ending="1", back=2),
                bar(note(), ending="2")]
        for status in ("confirmed", "provisional", "open"):
            item = dict(add_word(3, 1), status=status)
            if status != "confirmed":
                item["question"] = "New word?"
            if status == "open":
                del item["value"]
                with self.assertRaisesRegex(ValueError, "same pitch|open decision"):
                    derive(*score(bars, decisions=[item]))
                continue
            lines, _, _, report = derive(*score(bars, decisions=[item]))
            self.assertEqual([s["text"] for s in lines["vocalLines"]["x"]["syllables"]], ["li", "li", "la"])
            self.assertEqual(report["tiesSkippedAtJumps"][0]["visit"], 2)
            self.assertEqual(bool(report["pending"]), status == "provisional")

    def test_a_held_chord_cannot_hide_a_new_word_on_any_member(self):
        for high, low in (("li", ""), ("", "li")):
            for printed in (True, False):
                mark = True if printed else None
                join = add_word(2, 1)
                join.update(about="join", value=True)
                join["where"][0]["pitch"] = 62
                raw, edit = score([note("la", start=mark), note(low, step="C") + note(high, chord=True, stop=mark)],
                                  decisions=[] if printed else [join])
                edit["vocalParts"]["base"]["notesFrom"]["chord"] = "highest"
                with self.subTest(high=high, printed=printed), self.assertRaisesRegex(ValueError, "new word"):
                    derive(raw, edit)

    def test_a_held_voice_does_not_take_or_hide_a_word_from_another_voice(self):
        rewind = "<backup><duration>1</duration></backup>"
        raw, edit = score([note("la", start=True), note(stop=True) + rewind + note("li", voice=2)])
        other = dict(part="V", staff=1, layer=2)
        edit["vocalParts"]["base"]["wordsFrom"] = other
        lines, _, _, report = derive(raw, edit)
        self.assertEqual(lengths(lines), [2])
        self.assertEqual(report["unsungLyrics"], {"1": [2]})
        edit["vocalParts"]["second"] = dict(notesFrom=other, basis="score")
        edit["routes"]["y"] = dict(vocalPart="second", basis="score", passages=[
            {"from": {"measure": 1}, "until": {"measure": 2}, "visits": "all", "tacet": True}])
        lines, _, _, report = derive(raw, edit)
        self.assertEqual(lines["vocalLines"]["y"]["syllables"][0]["text"], "li")
        self.assertFalse(report["unsungLyrics"])

    def test_a_singer_can_follow_an_explicit_tie_across_printed_voices(self):
        raw, edit = score([note("la", start=True), note(stop=True, voice=2)])
        edit["vocalParts"]["base"]["passages"] = [
            {"from": {"measure": 2}, "until": "end", "visits": "all", "notesFrom": dict(part="V", staff=1, layer=2)}]
        lines, _, sources, _ = derive(raw, edit)
        self.assertEqual(lengths(lines), [2])
        self.assertEqual([h["layer"] for h in sources["x"][0]], [1, 2])

    def test_cross_voice_and_unmatched_instrument_ends_reach_the_package_summary(self):
        xml, edit = score([note("la"), note("li")], [note(start=True), note(stop=True, start=True, voice=2)])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            paper, book, song = root / "score.musicxml", root / "authoring.json", root / "song"
            paper.write_bytes(xml)
            book.write_bytes(json.dumps(manuscript(edit, 2, "Test")).encode())
            package.pack(None, song, "36539261-7c92-43be-bee6-e39a70899c08", "Test", [], musicxml=paper, authoring=book)
            summary = package.derive_package(song, root / "out")
            report = json.loads((root / "out/report.json").read_bytes())
            for key in ("crossLayerInstrumentTies", "unmatchedInstrumentTies"):
                self.assertEqual(len(summary[key]), 1)
                self.assertEqual(summary[key], report[key])
            self.assertNotIn("tiesSkippedAtJumps", summary)

    def test_derive_summary_names_unmarked_ties_skipped_at_a_jump(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for i, times in enumerate((True, "2")):
                xml, edit = self.exit(times)
                paper, book, song = root / "score.musicxml", root / "authoring.json", root / f"song-{i}"
                paper.write_bytes(xml)
                book.write_bytes(json.dumps(manuscript(edit, 2, "Test")).encode())
                package.pack(None, song, "29b5dc56-7057-43ec-8215-1f0894fc3ef4", "Test", [], musicxml=paper, authoring=book)
                directory = root / f"out-{i}"
                summary = package.derive_package(song, directory)
                report = json.loads((directory / "report.json").read_bytes())
                self.assertEqual("tiesSkippedAtJumps" in summary, times is True)
                self.assertEqual(summary.get("tiesSkippedAtJumps"), report.get("tiesSkippedAtJumps"))

    def test_report_order_is_independent_of_route_key_order(self):
        # Two singers leave a third to hold the final tie. All three skip
        # it at the jump. Each also has a word set to two notes.
        raw, book = score([bar(note("la") + note(start=True), first=True, back=2), note(stop=True)],
                          [note() + note(start=True), note(stop=True)])
        part = book["routes"]["x"]
        short = dict(part, passages=[{"from": {"measure": 2}, "until": "end", "visits": "all", "tacet": True}])
        book["routes"] = {"z": short, "b": part, "a": short}
        where = [dict(part="V", staff=1, layer=1, measure=1, at=0, visits="all")]
        book["decisions"] = [
            dict(id=name, about="lang", value="zxx", basis="editor", status="provisional",
                 routes=[name], where=where, question="Language?") for name in ("z", "a")]
        first = derive(raw, book)
        book["routes"] = dict(reversed(book["routes"].items()))
        second = derive(raw, book)
        self.assertEqual(first, second)
        for result, order in ((first, ["z", "b", "a"]), (second, ["a", "b", "z"])):
            lines, _, sources, report = result
            self.assertEqual(list(lines["vocalLines"]), order)
            self.assertEqual(list(sources), order)
            self.assertEqual([d["id"] for d in report["pending"]], ["z", "a"])
            self.assertEqual([(r["visit"], r["route"]) for r in report["assumedMelismas"]],
                             [(i, name) for i in (1, 2) for name in ("a", "b", "z")])
            self.assertEqual([r["route"] for r in report["tiesHeldByOthers"]], ["a", "z"])
            self.assertEqual([(r["part"], r.get("route")) for r in report["tiesSkippedAtJumps"]],
                             [("K", None), ("V", "a"), ("V", "b"), ("V", "z")])

    def test_problem_order_is_independent_of_route_key_order(self):
        raw, book = score([note()])
        part = book["routes"]["x"]
        messages = []
        for order in (("a", "b"), ("b", "a")):
            book["routes"] = dict.fromkeys(order, part)
            with self.assertRaisesRegex(ValueError, "no word after a rest") as error:
                derive(raw, book)
            messages.append(str(error.exception))
        self.assertEqual(messages[0], messages[1])
        self.assertEqual(len(messages[0].splitlines()), 2)

    def test_shared_start_distinguishes_another_singer_from_another_visit(self):
        raw, edit = self.exit(True)
        edit["routes"]["y"] = dict(vocalPart="base", basis="editor",
                                  passages=[{"from": {"measure": 2}, "until": "end", "visits": "all", "tacet": True}])
        _, _, _, report = derive(raw, edit)
        others = report["tiesHeldByOthers"]
        self.assertEqual([(r["route"], r["end"], r["visit"]) for r in others], [("y", "start", 2)])
        self.assertEqual(sorted((r["route"], r["visit"]) for r in report["tiesSkippedAtJumps"] if "route" in r),
                         [("x", 1), ("y", 1)])

    def test_printed_continuation_and_note_time_only_do_not_set_a_playback_tie(self):
        sign = '<notations><tied type="start"/></notations>'
        head = note("la", marks=sign).replace("<note>", '<note time-only="2">')
        lines, _, _, report = derive(*score([bar(head, first=True, back=2)]))
        self.assertEqual(lengths(lines), [1, 1])
        self.assertEqual(report["notCarriedOver"], {"note time-only": [1], "tied start": [1]})
