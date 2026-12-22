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

    def test_member_aliases_are_saved_and_found(self):
        self.assertTrue(self.store.add_member_alias(1, 20, "Taco"))
        self.assertTrue(self.store.add_member_alias(1, 20, "👑"))
        self.assertEqual(self.store.get_member_aliases(1, 20), ["Taco", "👑"])
        self.assertEqual(self.store.find_alias_user_ids(1, "taco"), [20])

    def test_alias_cannot_be_claimed_by_two_members(self):
        self.assertTrue(self.store.add_member_alias(1, 20, "King"))
        self.assertFalse(self.store.add_member_alias(1, 30, "king"))
        self.assertEqual(self.store.find_alias_user_ids(1, "King"), [20])

    def test_report_is_saved_and_retrieved(self):
        report = {"house": "Gryffindor", "house_scores": {"Gryffindor": 80}}
        self.store.save_report(1, 20, "Gryffindor", report)
        self.assertEqual(self.store.get_report(1, 20), report)


if __name__ == "__main__":
    unittest.main()
