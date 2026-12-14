from pathlib import Path
import subprocess as sp
import io
import os
import tempfile
import time
import unittest
from unittest.mock import Mock,patch
from detached import launch,poll,follow

class Detached(unittest.TestCase):
    def test_real_log_offset_and_single_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            (home/'scripts').mkdir()
            (home/'scripts/cef.sh').write_text('echo start >> ~/starts; echo first; echo second; exit 7')
            def run(cmd):
                return sp.check_output(['bash','-c',cmd],env=dict(os.environ,HOME=tmp))
            run(launch('8127','cef-e2-cold'))
            run(launch('8127','cef-e2-cold'))
            for _ in range(100):
                if (home/'forge-build/exit').exists(): break
                time.sleep(.02)
            self.assertEqual(run(poll(6)),b'7\nsecond\n')
            self.assertEqual((home/'starts').read_text(),'start\n')

    def test_reconnect_does_not_restart(self):
        with tempfile.TemporaryDirectory() as tmp,patch('detached.sp.run') as run, \
                patch('detached.sp.check_output',side_effect=[b'active\nabc',sp.CalledProcessError(255,'ssh'),b'0\ndef']) as output, \
                patch('time.sleep'),patch('sys.stdout') as stream:
            stream.buffer=io.BytesIO()
            reconnect=Mock()
            follow(['ssh'],Path(tmp),'8127','cef-e2-cold',reconnect,time.time()+100)
            run.assert_called_once()
            reconnect.assert_called_once()
            self.assertIn('tail -c +4',output.call_args.args[0][-1])
            self.assertEqual((Path(tmp)/'progress.log').read_bytes(),b'abcdef')
