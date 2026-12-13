import unittest
from types import SimpleNamespace
from unittest.mock import patch
import cold
from builder import budget
from controller import prepare
from cef_profiles import profile

class Cold(unittest.TestCase):
    def setUp(self):
        self.args=SimpleNamespace(job='cef',target='8127',profile=cold.COLD,web_id=None,
                                  restore_gib=0,zone=cold.ZONE,project='p',billing='b')
        self.b=dict(branch='8127',profile=cold.COLD,minutes=360,currency='JPY',
                    project='p',billing='b',zone=cold.ZONE,trial_confirmed=True,
                    checked=995,expires=50000,hourly=70,transfer=60,cap=500,credit=1200)

    def test_budget(self):
        cold.validate(self.args,self.b)
        self.assertEqual(budget(self.b,self.args,1000),360)
        for change in [dict(currency='USD'),dict(authorized_pool=True),dict(minutes=180),
                       dict(profile='cef-e2'),dict(branch='8078'),dict(hourly=69),dict(transfer=59),
                       dict(cap=300),dict(credit=900),dict(expires=2000)]:
            b=dict(self.b,**change)
            with self.subTest(change=change), self.assertRaises(SystemExit):
                cold.validate(self.args,b)
                budget(b,self.args,1000)
        for change in [dict(restore_gib=1),dict(web_id='abc'),dict(zone='another')]:
            with self.assertRaises(SystemExit):
                cold.validate(SimpleNamespace(**{**vars(self.args),**change}),self.b)

    def test_cold_ignores_parent(self):
        with patch('controller.Drive') as drive,patch('controller.latest') as latest:
            _,job=prepare('8127','project',cold_start=True)
            latest.assert_not_called()
            self.assertIsNone(job['meta'])
            drive.assert_called_once_with('gdrive:gce-build/cef/8127/v2')

    def test_warm_gate(self):
        p=profile('8127',cold.WARM)
        m=dict(shards=[dict(size=5*2**30)])
        self.assertFalse(cold.warm_cache(None,'8127',8))
        self.assertFalse(cold.warm_cache(m,'8127',8))
        m['release']=dict(branch='8127',revision=p['cef'],chromium_revision=p['commit'],depot_tools=p['depot'])
        self.assertTrue(cold.warm_cache(m,'8127',8))
        self.assertFalse(cold.warm_cache(m,'8127',4))
        self.assertFalse(cold.warm_cache(m,'8078',8))
        m['stats']=dict(build_seconds=100,restore_bytes=5*2**30,restore_seconds=80,hit_rate=.05)
        self.assertFalse(cold.warm_cache(m,'8127',8))

    def test_deadline(self):
        self.assertEqual([r['within_deadline'] for r in cold.estimate(13737)],[True,True,False,False])

    def test_cold_then_warm_delta(self):
        import shutil
        import tempfile
        from pathlib import Path
        from worker import publish_delta
        from drive import Window,digest,GIB
        from shards import restore,verify
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            state=root/'state'
            state.mkdir()
            source=root/'source'
            entry=source/'a/b'/('a'*30+'R')
            entry.parent.mkdir(parents=True)
            entry.write_bytes(b'object-one')
            sdk=root/'sdk'
            sdk.write_bytes(b'sdk')
            job=dict(meta=None,chosen=[],stats={},objects={},artifacts={})
            def send(path,sha,kind,name):
                self.assertEqual(digest(path),sha)
                dest=root/sha
                shutil.copyfile(path,dest)
                job[kind][name]=dict(sha=sha,size=dest.stat().st_size,path=dest)
            w=Window(1)
            cold_manifest=publish_delta(source,state,job,send,w,sdk)
            verify(cold_manifest,job['objects'],job['artifacts'])
            self.assertEqual(cold_manifest['stats']['delta_files'],1)
            restored=root/'warm'
            with patch('shards.fetch',side_effect=lambda item,path,*a:shutil.copyfile(item['path'],path)):
                chosen,_=restore(cold_manifest,job['objects'],restored,state,None,w,GIB)
            job.update(meta=cold_manifest,chosen=list(chosen))
            unchanged=publish_delta(restored,state,job,send,w,sdk)
            self.assertEqual(unchanged['stats']['delta_files'],0)
            (restored/entry.relative_to(source)).write_bytes(b'object-two')
            changed=publish_delta(restored,state,job,send,w,sdk)
            self.assertEqual(changed['stats']['delta_files'],1)
            self.assertEqual(len(changed['shards']),2)
            verify(cold_manifest,job['objects'],job['artifacts'])
            verify(changed,job['objects'],job['artifacts'])
