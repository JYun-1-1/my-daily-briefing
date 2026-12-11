import unittest
from datetime import UTC, datetime

from scripts.regular_collection_recovery import latest_slot, needs_collection


class RegularCollectionRecoveryTest(unittest.TestCase):
    def test_missed_23_and_07_are_due(self):
        published = {"generated_at": "2026-12-10T10:07:23Z"}
        self.assertTrue(needs_collection(published, datetime(2026, 12, 10, 14, 37, tzinfo=UTC)))
        self.assertTrue(needs_collection(published, datetime(2026, 12, 10, 22, 37, tzinfo=UTC)))

    def test_publication_in_slot_prevents_duplicate_collection(self):
        now = datetime(2026, 12, 11, 0, 28, tzinfo=UTC)
        self.assertEqual(latest_slot(now), datetime(2026, 12, 10, 22, tzinfo=UTC))
        self.assertFalse(needs_collection({"generated_at": "2026-12-10T22:14:00Z"}, now))
        self.assertTrue(needs_collection({"generated_at": "2026-12-10T21:59:59Z"}, now))

    def test_invalid_or_future_public_data_fails_open(self):
        now = datetime(2026, 12, 11, 3, 37, tzinfo=UTC)
        for status in ({}, None, {"generated_at": None}, {"generated_at": "2026-12-11T03:30:00"},
                       {"generated_at": "2026-12-11T04:00:00Z"}, {"checked_at": "2026-12-11T03:22:00Z"}):
            with self.subTest(status=status):
                self.assertTrue(needs_collection(status, now))
        self.assertFalse(needs_collection({"generated_at": "2026-12-11T12:12:00+09:00"}, now))
