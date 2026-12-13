import unittest
from types import SimpleNamespace
from builder import budget, quota


class Guard(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(project="p", billing="b", zone="z", profile="small")
        self.data = dict(vars(self.args), trial_confirmed=True, checked=900, expires=50000,
                         credit=1000, hourly=100, transfer=50, cap=200, minutes=60)

    def test_allow(self):
        self.assertEqual(budget(self.data, self.args, 1000), 60)

    def test_block(self):
        for key, value in dict(trial_confirmed=False, checked=0, expires=2000, cap=166,
                               credit=399, hourly=-1, minutes=361, billing="other",
                               transfer=0, profile="c4", zone="other").items():
            with self.subTest(key=key), self.assertRaises(SystemExit):
                budget(dict(self.data, **{key: value}), self.args, 1000)

    def test_quota(self):
        q = {"quotas": [dict(metric="HDB-TOTAL-GB", limit=500, usage=1)]}
        quota(q, ["HDB_TOTAL_GB"], 499)
        for metric in ["HDB_TOTAL_GB", "CPUS"]:
            with self.assertRaises(SystemExit):
                quota(q, [metric], 500)
