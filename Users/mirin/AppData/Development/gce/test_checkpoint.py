import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from checkpoint import acknowledge, snapshot, previous
from drive import Window,digest
from shards import encode,verify
from worker import publish_delta

class Checkpoint(unittest.TestCase):
    def test_checkpoint_then_final(self):
        with tempfile.TemporaryDirectory() as tmp, patch('pathlib.Path.home',return_value=Path(tmp)), \
                patch('checkpoint.shutil.disk_usage') as space:
            space.return_value.free=100*2**30
            state=Path(tmp)
            (state/'environment.json').write_text('{}')
            root=state/'ccache'
            obj=root/'0'/'1'/('a'*32+'R')
            obj.parent.mkdir(parents=True)
            obj.write_text('first')
            job=dict(objects={},branch='8127',build='test')
            uploaded={}
            def upload(p,sha,kind,name):
                self.assertEqual(sha,digest(p))
                self.assertNotIn(sha,uploaded)
                uploaded[sha]=dict(sha=sha,size=p.stat().st_size)
            self.assertIsNone(snapshot(root,state,job,upload,Window(3)))
            clock=time.time_ns()
            with patch('time.time_ns',return_value=clock+180*10**9):
                first=snapshot(root,state,job,upload,Window(3))
                self.assertEqual(first['kind'],'snapshot')
                self.assertEqual(previous(state)['entries'],{})
                with self.assertRaises(RuntimeError):
                    acknowledge(state,str(first['created'])+'-'+'0'*64+'.json')
                acknowledge(state,str(first['created'])+'-'+hashlib.sha256(encode(first)).hexdigest()+'.json')
                obj.write_text('second')
                self.assertIsNone(snapshot(root,state,job,upload,Window(3)))
                with patch('time.time',return_value=time.time()+1801):
                    second=snapshot(root,state,job,upload,Window(3))
                acknowledge(state,str(second['created'])+'-'+hashlib.sha256(encode(second)).hexdigest()+'.json')
            self.assertEqual(len(second['shards']),2)
            (obj.parent/('b'*32+'M')).write_text('third')
            sdk=state/'sdk'
            sdk.write_text('artifact')
            result=publish_delta(root,state,dict(meta=None,chosen=[],objects={},stats={},artifacts={}),upload,Window(),sdk)
            self.assertEqual(result['stats']['delta_files'],1)
            self.assertEqual(result['shards'][:2],second['shards'])
            self.assertEqual(len(uploaded),4)
            verify(result,uploaded,uploaded)

    def test_pinned_resume(self):
        from controller import resume_meta,compatible
        from cef_profiles import profile
        from types import SimpleNamespace
        import cold
        p=profile('8127')
        env=dict(revision=p['cef'],chromium_revision=p['commit'],depot_tools=p['depot'],
                 source='/home/builder/work/src/chromium/src',output='out/Release_GN_x64',
                 compiler_sha256='a'*64,gn_sha256='b'*64,
                 ccache=dict(hash_dir='true',compiler_check='content',base_dir='/home/builder/work'))
        snap=dict(format=2,branch='8127',build='build-'+'c'*16,kind='snapshot',created=10**18,
                  environment=env,shards=[dict(sha='1'*64,size=1024)])
        drive=SimpleNamespace(base='test')
        objects={'1'*64:dict(sha='1'*64,size=1024)}
        def pinned(data,available=objects):
            version=str(data['created'])+'-'+hashlib.sha256(encode(data)).hexdigest()+'.json'
            with patch('shards.command',return_value=json.dumps(data)):
                return resume_meta(drive,'8127',version,available,{})
        valid=pinned(snap)
        self.assertTrue(cold.warm_cache(valid,'8127',8))
        self.assertTrue(compatible('8127',valid['release'],env))
        self.assertFalse(compatible('8127',valid['release'],dict(env,gn_sha256='c'*64)))
        for invalid in (dict(snap,kind='complete'),dict(snap,branch='8078'),
                        dict(snap,environment=dict(env,output='out/CacheTest')),
                        dict(snap,environment=dict(env,revision='bad'))):
            with self.assertRaises(RuntimeError): pinned(invalid)
        with self.assertRaises(KeyError): pinned(snap,{})
