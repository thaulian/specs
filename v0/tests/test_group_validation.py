"""Check affected groups without walking every route at every event."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from directions import check_directions
from vocal_lines_match import check_vocal_lines
import package
import validate


def book(rows, length=16):
    return dict(format="thaulian.vocal-lines/v0.1", ticksPerQuarter=1,
                measures=[dict(source="m", visit=1, ticks=length)],
                vocalLines={r: dict(groups=[dict(at=t, group=g) for t, g in changes], notes=[], syllables=[])
                       for r, changes in rows.items()})


def sing(line, at, length, **fields):
    line["notes"].append(dict(at=at, pitch=60, ticks=length, **fields))
    line["syllables"].append(dict(text="la", lang="zxx", notes=1))


class GroupValidation(unittest.TestCase):
    def test_only_touched_groups_use_the_local_budget(self):
        n = 20
        # Every route changes its private label at a different tick.
        data = book({str(i): [(0, str(i)), (i + 1, "new" + str(i))] for i in range(n)}, n + 1)
        with patch.object(validate, "GROUP_VISITS", 2 * n):
            validate.validate(data)
            check_vocal_lines(data, deepcopy(data))
        with patch.object(validate, "GROUP_VISITS", 2 * n - 1):
            with self.assertRaisesRegex(ValueError, "group.*limit"):
                validate.validate(data)
            with self.assertRaisesRegex(ValueError, "group.*limit"):
                list(validate.group_changes(data["vocalLines"]))

    def test_a_new_member_rechecks_the_whole_group_and_the_previous_group(self):
        data = book(dict(a=[(0, "a")], b=[(0, "a"), (3, "b")], c=[(0, "b")]))
        # Three initial members, then one left behind and two together.
        with patch.object(validate, "GROUP_VISITS", 6):
            validate.validate(data)
        with patch.object(validate, "GROUP_VISITS", 5):
            with self.assertRaisesRegex(ValueError, "group.*limit"):
                validate.validate(data)
        sing(data["vocalLines"]["c"], 1, 6)
        with self.assertRaisesRegex(ValueError, "disagree at 3"):
            validate.validate(data)

    def test_a_note_end_or_a_single_mark_still_rechecks_the_other_singers(self):
        data = book(dict(a=[(0, "one")], b=[(0, "one")], quiet=[(0, "other")]))
        sing(data["vocalLines"]["a"], 0, 8)
        sing(data["vocalLines"]["b"], 0, 7)
        with self.assertRaisesRegex(ValueError, "disagree at 7"):
            validate.validate(data)
        data["vocalLines"]["b"]["notes"][0] = dict(at=0, pitch=60, heads=[dict(ticks=3), dict(ticks=5, marks=["scoop"])])
        with self.assertRaisesRegex(ValueError, "disagree at 3"):
            validate.validate(data)

    def test_release_is_checked_before_a_simultaneous_change_of_members(self):
        data = book(dict(a=[(0, "same")], b=[(0, "same"), (3, "other")], c=[(0, "third")]))
        for name in ("a", "b"):
            sing(data["vocalLines"][name], 0, 3)
        data["vocalLines"]["a"]["notes"][0]["fall"] = {}
        with self.assertRaisesRegex(ValueError, "disagree at 3"):
            validate.validate(data)
        data["vocalLines"]["b"]["notes"][0]["fall"] = {}
        validate.validate(data)

    def test_fall_onset_rechecks_singers_and_counts_releases_separately(self):
        data = book(dict(a=[(0, "same")], b=[(0, "same")]))
        for line in data["vocalLines"].values():
            sing(line, 0, 5, fall={})
        # Two singers at the start, at release, and after the note ends.
        with patch.object(validate, "GROUP_VISITS", 6):
            validate.validate(data)
        with patch.object(validate, "GROUP_VISITS", 5), self.assertRaisesRegex(ValueError, "group.*limit"):
            validate.validate(data)
        data["vocalLines"]["a"]["notes"][0]["fall"] = dict(ticks=1)
        with self.assertRaisesRegex(ValueError, "disagree at 4"):
            validate.validate(data)

    def test_members_can_swap_names_without_swapping_their_music(self):
        data = book(dict(a=[(0, "x"), (3, "y")], b=[(0, "x"), (3, "y")],
                         silent=[(0, "y"), (3, "x")]))
        for name in ("a", "b"):
            sing(data["vocalLines"][name], 0, 6)
        validate.validate(data)
        self.assertEqual(list(validate.group_changes(data["vocalLines"])), [(0, ("a", "b")), (0, ("silent",))])
        data["vocalLines"]["b"]["groups"].pop()
        with self.assertRaisesRegex(ValueError, "disagree at 3"):
            validate.validate(data)

    def test_borrow_does_not_expand_groups_after_the_last_borrow(self):
        data = book(dict(a=[(0, "same"), (6, "other")], b=[(0, "same")]))
        for line in data["vocalLines"].values():
            sing(line, 0, 4, fall={})
        validate.validate(data)
        directions = dict(format="thaulian.directions/v0.4",
                          falls=[dict(routes=["a"], at=0, ticks=1, borrow=2, basis="directive")])
        with patch.object(validate, "GROUP_VISITS", 2):
            check_directions(directions, data)

    def test_local_limit_prevents_export_without_changing_schema_validity(self):
        data = book(dict(a=[(0, "x")], b=[(0, "y")]))
        validate.validator.validate(data)
        with TemporaryDirectory() as folder:
            source, dest = Path(folder) / "vocalLines", Path(folder) / "song"
            source.write_bytes(json.dumps(data).encode())
            with patch.object(validate, "GROUP_VISITS", 1), self.assertRaisesRegex(ValueError, "group.*limit"):
                package.pack(source, dest, "358a20ca-b49f-4264-9ac4-b49c2bfa5d9a", "Test", [])
            self.assertFalse(dest.exists())
            package.pack(source, dest, "358a20ca-b49f-4264-9ac4-b49c2bfa5d9a", "Test", [])
            package.read_score(dest)
            with patch.object(validate, "GROUP_VISITS", 1), self.assertRaisesRegex(ValueError, "cannot verify.*limit"):
                package.read_score(dest)

    def test_sustained_notes_cross_sparse_practice_segments(self):
        data = book(dict(a=[(0, "x")], b=[(0, "y")], quiet=[(0, "other")]))
        sing(data["vocalLines"]["a"], 0, 9)
        sing(data["vocalLines"]["a"], 10, 2)
        sing(data["vocalLines"]["b"], 4, 4)
        sing(data["vocalLines"]["b"], 12, 4)
        active = [{"a": [0, 1]}, {"a": [0, 1], "b": [0, 1]}, {"a": [0, 2]}, {"b": [1, 2]}]
        data["practice"] = [dict(at=f"1-1-v{i + 1}", id=f"p{i}", section="", start=4 * i, cycle=1,
                                 parts=parts, times={"1": [i, i + 1]}) for i, parts in enumerate(active)]
        validate.validate(data)
        for index, parts in ((1, {"b": [0, 1]}), (2, {"a": [1, 2]}), (3, {"a": [1, 2], "b": [1, 2]})):
            changed = deepcopy(data)
            changed["practice"][index]["parts"] = parts
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "notes do not match"):
                validate.validate(changed)

    def test_source_comparison_checks_later_moves_even_when_borrow_ends_early(self):
        first = book(dict(a=[(0, "g")], b=[(0, "g")]))
        for line in first["vocalLines"].values():
            sing(line, 0, 4, fall={})
        second = deepcopy(first)
        second["vocalLines"]["b"]["groups"].append(dict(at=14, group="other"))
        directions = dict(format="thaulian.directions/v0.4",
                          falls=[dict(routes=["a"], at=0, ticks=1, borrow=1, basis="directive")])
        for data in (first, second):
            validate.validate(data)
            check_directions(directions, data)
        with self.assertRaisesRegex(ValueError, "vocal-lines.json/groups"):
            check_vocal_lines(first, second)

