import unittest
from unittest.mock import patch
import cef_profiles as profiles
from controller import compatible

class Profiles(unittest.TestCase):
    def test_gate(self):
        self.assertEqual(profiles.profile('8078','cef-e2')['chromium'],'156.0.8078.129')
        self.assertEqual(profiles.profile('8127','c4')['chromium'],'158.0.8127.108')
        for branch,machine in [('8127','small'),('8078','small'),('unknown','c4'),('../8078','c4')]:
            with self.assertRaises(SystemExit): profiles.profile(branch,machine)

    def test_upstream_mismatch(self):
        with patch('cef_profiles.fetch',return_value=b'{}'):
            with self.assertRaises(SystemExit): profiles.verify_upstream(profiles.profile('8127'))

    def test_cache(self):
        current=dict(compiler_sha256='clang',gn_sha256='args',revision='rev',ccache={},output='out')
        old=dict(current,branch='8127')
        self.assertTrue(compatible('8127',old,current))
        self.assertFalse(compatible('8078',old,current))
        self.assertFalse(compatible('8127',None,current))
        self.assertTrue(compatible('8078',None,current))
        for key in current:
            with self.subTest(key=key):
                self.assertFalse(compatible('8127',old,{**current,key:'different'}))
