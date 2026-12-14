import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from live import stage

class Live(unittest.TestCase):
    def test_stability_and_delta(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/'cache'
            key='a/b/'+'a'*30+'R'
            p=root/key
            p.parent.mkdir(parents=True)
            p.write_bytes(b'one')
            dest=Path(t)/'stage'
            self.assertEqual(stage(root,dest,{},False),{})
            with patch('live.time.time_ns',return_value=time.time_ns()+130_000_000_000):
                old=stage(root,dest,{},False)
                self.assertEqual(set(old),{key})
                p.write_bytes(b'one')
                self.assertEqual(stage(root,dest,old,False),{})
                p.write_bytes(b'two')
                self.assertEqual(set(stage(root,dest,old,False)),{key})
            self.assertEqual(set(stage(root,dest,old,True)),{key})

    def test_branch_isolation(self):
        from live import run
        other='gdrive:gce-build/cef/8127/v2'
        with self.assertRaisesRegex(RuntimeError,'shared'):
            run(base=other)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError,'metadata'):
                run(Path(tmp)/'root',Path(tmp)/'state',Path(tmp)/'artifact',base=other,
                    release=dict(branch='8078'))
