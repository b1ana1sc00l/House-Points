import tempfile
import unittest
from pathlib import Path

from storage import Storage


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "test.sqlite3")
        self.store = Storage(self.db_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_member_points_also_change_house_total(self):
        self.store.record_member_points(
            1, 10, 20, "Ravenclaw", 7, "Helpful answer", "award"
        )
        member = self.store.get_member(1, 20)
        self.assertEqual(member["member_points"], 7)
        self.assertEqual(member["house"], "Ravenclaw")
        self.assertEqual(self.store.get_house_points(1, "Ravenclaw"), 7)

    def test_direct_house_points_do_not_change_member_total(self):
        self.store.record_house_points(
            1, 10, "Hufflepuff", 12, "House event", "award"
        )
        self.assertEqual(self.store.get_house_points(1, "Hufflepuff"), 12)
        self.assertEqual(self.store.get_member(1, 20)["member_points"], 0)

    def test_negative_totals_are_allowed(self):
        self.store.record_house_points(
            1, 10, "Slytherin", -4, "Penalty", "deduction"
        )
        self.assertEqual(self.store.get_house_points(1, "Slytherin"), -4)

    def test_report_is_saved_and_retrieved(self):
        report = {"house": "Gryffindor", "house_scores": {"Gryffindor": 80}}
        self.store.save_report(1, 20, "Gryffindor", report)
        self.assertEqual(self.store.get_report(1, 20), report)

    def test_sorting_messages_can_exclude_channels(self):
        self.store.store_sorting_messages(1, 20, [
            (101, 1001, "2026-01-01T10:00:00+00:00", "keep this"),
            (102, 1002, "2026-01-01T10:01:00+00:00", "exclude this"),
            (103, 1003, "2026-01-01T10:02:00+00:00", "keep this too"),
        ])
        self.assertEqual(
            self.store.get_sorting_messages(1, 20, {1002}),
            ["keep this", "keep this too"],
        )

    def test_sorting_messages_without_exclusions_keep_all_channels(self):
        self.store.store_sorting_messages(1, 20, [
            (201, 2001, "2026-01-01T10:00:00+00:00", "first"),
            (202, 2002, "2026-01-01T10:01:00+00:00", "second"),
        ])
        self.assertEqual(
            self.store.get_sorting_messages(1, 20),
            ["first", "second"],
        )


if __name__ == "__main__":
    unittest.main()
