import hashlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import artifact
import releases as r

class Catalog(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def manifest(self,branch,version,n):
        build='build-'+f'{n:08x}'+'abcd1234'
        data=r.encode(dict(format=2,created=1700000000000000000+n,artifact=f'{n:064x}',
                           shards=[{'sha':'a'*64,'size':1}],release=dict(build=build,branch=branch,cef=version)))
        p=self.root/f'{1700000000000000000+n}-{hashlib.sha256(data).hexdigest()}.json'
        p.write_bytes(data)
        return p

    def test_multiple_branches_and_collision(self):
        rows=[r.parse(self.manifest(b,v,n),b) for n,(b,v) in enumerate([
            ('8078','156.0.1'),('8078','156.0.2'),('8123','157.0.1')],1)]
        with ThreadPoolExecutor(3) as ex:
            list(ex.map(lambda row:r.merge([row],self.root),rows))
        indexed=r.read(self.root)
        self.assertEqual(len(indexed),3)
        for row in rows:
            for key in ['cef','sha256','build']:
                self.assertEqual(r.select(indexed,row[key]),row)
        self.assertIsNone(r.select(indexed,'157.0.1','8078'))
        with self.assertRaises(SystemExit): r.select(indexed,'#abcd1234')

    def test_failed_refresh_keeps_old(self):
        path=self.manifest('8078','156.0.2',1)
        old=r.merge([r.parse(path,'8078')],self.root)
        with patch('releases.subprocess.run',side_effect=OSError('interrupted')):
            with self.assertRaises(OSError): r.refresh(self.root)
        path.write_bytes(b'bad')
        with self.assertRaises(ValueError): r.parse(path,'8078')
        with self.assertRaises(ValueError): r.merge([dict(old[0],sha256='f'*64)],self.root)
        self.assertEqual(old,r.read(self.root))

    def test_atomic_update(self):
        row=r.parse(self.manifest('8078','156.0.2',1),'8078')
        old=r.merge([row],self.root)
        with patch.object(Path,'replace',side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                r.merge([r.parse(self.manifest('8123','157.0.1',2),'8123')],self.root)
        self.assertEqual(r.read(self.root),old)

    def test_retry_and_bad_data(self):
        archive=self.root/'sdk.tar.zst'
        sha=hashlib.sha256(b'abcdef').hexdigest()
        offsets=[]
        def run(args,stdout):
            self.assertIn('/8123/',args[2])
            offsets.append(int(args[4]))
            stdout.write(b'abc' if len(offsets)==1 else b'def')
            return SimpleNamespace(returncode=int(len(offsets)==1))
        with patch('artifact.subprocess.run',side_effect=run),patch('time.sleep'):
            artifact.download(archive,'8123',sha)
            self.assertEqual(offsets,[0,3])
            with self.assertRaises(SystemExit): artifact.download(archive,'8123','a'*64)
        self.assertEqual(archive.read_bytes(),b'abcdef')
