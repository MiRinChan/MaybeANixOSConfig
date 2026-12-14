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

    def test_mapped_paths_only(self):
        from provenance import mapping
        cc=dict(base_dir='/home/builder/work',compiler_check='content',hash_dir='true',**mapping())
        env=dict(compiler_sha256='clang',gn_sha256='args',revision='rev',ccache=cc,
                 output='out/Release_GN_x64',source='/home/builder/work/src/chromium/src')
        old=dict(env,branch='8200',source='/tmp/work/src/chromium/src',output='out/Other',
                 ccache=dict(cc,base_dir='/tmp/work'))
        self.assertTrue(compatible('8200',old,env))
        for changes in [dict(source='/different'),dict(output='out/../x'),dict(gn_sha256='changed'),
                        dict(compiler_sha256='changed'),dict(ccache=dict(old['ccache'],wrapper_sha256='other'))]:
            self.assertFalse(compatible('8200',dict(old,**changes),env))
        self.assertFalse(compatible('8127',dict(old,branch='8127'),env))

    def test_profile_selection(self):
        import subprocess
        for branch in ('8078','8127','8200'):
            result=subprocess.check_output(['bash','-c','source ./env.sh; forge_cef_profile "$1"; echo "$GN_DEFINES"','bash',branch],text=True)
            self.assertIn('cc_wrapper="ccache"' if branch!='8200' else 'cc_wrapper="/home/builder/scripts/cef-ccache.sh"',result)
