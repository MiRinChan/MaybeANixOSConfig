import json
import subprocess as sp
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import nix_publish as pub

OUTPUT='/nix/store/'+'a'*32+'-probe'

class Publication(unittest.TestCase):
    def test_upload_and_restore_failures(self):
        for failure in ('nar','metadata','drive-restore',None):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                key=root/'cache.key'
                key.touch(mode=0o600)
                work=root/'build-test'
                work.mkdir()
                index=root/'nix-outputs'
                index.mkdir()
                entry=index/(Path(OUTPUT).name+'.json')
                entry.write_text('previous')
                steps=[]
                def copy(cmd, **kw):
                    cache=Path(cmd[3].split('?')[0].removeprefix('file://'))
                    cache.mkdir()
                    (cache/'test.narinfo').write_text('Sig: mirin-gce-1:example')
                def step(label):
                    steps.append(label)
                    if label==failure: raise sp.CalledProcessError(1,label)
                    return label
                def publish():
                    return pub.publish(root,work,[OUTPUT],'drive:',{'kind':'test'})
                with patch.object(pub,'push'),patch.object(pub.sp,'run',side_effect=copy), \
                     patch.object(pub.shutil,'disk_usage') as usage, \
                     patch.object(pub.sp,'check_output',side_effect=['{"output":{"narSize":12}}','hash\n']), \
                     patch.object(pub,'mirror',side_effect=lambda src,*a:step('nar' if src.name=='nar' else 'metadata')), \
                     patch.object(pub,'restore',side_effect=lambda h,url,*a:step('drive-restore' if url==pub.URL else 'attic')):
                    usage.return_value.free=20*2**30
                    if failure:
                        with self.assertRaises(sp.CalledProcessError):publish()
                        self.assertEqual(entry.read_text(),'previous')
                        self.assertEqual(list(work.iterdir()),[])
                    else:
                        result=publish()
                        self.assertEqual(result,json.loads(entry.read_text()))
                        self.assertEqual(result,json.loads((work/'verified-cache.json').read_text()))
                        self.assertEqual(steps,['attic','nar','metadata','drive-restore'])
    def test_wrong_hash(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(pub.sp,'run'), \
                patch.object(pub.sp,'check_output',return_value='changed'):
            with self.assertRaisesRegex(ValueError,'hash mismatch'):
                pub.restore({OUTPUT:'expected'},pub.URL,pub.PUB,tmp)
            self.assertEqual(list(Path(tmp).iterdir()),[])
