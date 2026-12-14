import json
from pathlib import Path
import tempfile
import unittest
from drive import Window, digest
from timing import summarize, sequential
from worker import publish_delta

class Timing(unittest.TestCase):
    def test_intervals(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'metrics'
            with p.open('w') as f:
                for action,start in [('cc',0),('cc',1),('link',2)]:
                    span=dict(name='exec-local-run',start_ns=start*10**9,duration_ns=2*10**9)
                    print(json.dumps(dict(is_local=True,action=action,outputs=['cefclient'],
                                          spans=[span],duration_nanos=99*10**9)),file=f)
            m=summarize(p)
            self.assertEqual((m['compile_wall'],m['link_wall'],m['overlap']),(3,2,1))

            combined=sequential([p,p])
            self.assertEqual((combined['compile_wall'],combined['link_wall'],combined['overlap']),(6,4,2))
            self.assertEqual(combined['main_links'],{'cefclient':2})

    def test_remote_delta(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            root=state/'cache'
            key='0/0/'+'a'*32+'R'
            obj=root/key
            obj.parent.mkdir(parents=True)
            obj.write_bytes(b'original')
            sha='a'*64
            (state/(sha+'.installed')).write_text(json.dumps({key:digest(obj)}))
            artifact=state/'artifact'
            artifact.write_bytes(b'test')
            job=dict(meta=dict(shards=[dict(sha=sha)]),chosen=[sha],stats={},
                     objects={},artifacts={digest(artifact):{}})
            uploads=[]
            def upload(path,sha,kind,name):
                uploads.append(kind)
            def publish():
                return publish_delta(root,state,job,upload,Window(1),artifact)
            self.assertEqual(publish()['stats']['delta_files'],0)
            self.assertEqual(uploads,[])
            obj.write_bytes(b'changed')
            self.assertEqual(len(publish()['shards']),2)
            self.assertEqual(uploads,['objects'])
