from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from drive import digest, GIB, Window, Retry
from shards import buckets, pack, unpack, recommendation, verify, restore


class Shards(unittest.TestCase):
    def setUp(self):
        ctx = tempfile.TemporaryDirectory()
        self.addCleanup(ctx.cleanup)
        self.root = Path(ctx.name)
        self.cache = self.root/'cache'
        for i in range(16):
            p = self.cache / f'{i:x}/0' / ('a'*30+'R')
            p.parent.mkdir(parents=True)
            p.write_bytes(bytes([i])*3072)

    def packed(self):
        hashes = {}
        for prefix, rows in buckets(self.cache, 32768):
            out = self.root / prefix
            pack(self.cache, rows, out)
            self.assertLessEqual(out.stat().st_size, 32768)
            hashes[prefix] = digest(out)
        return hashes

    def test_stable(self):
        initial = self.packed()
        p = next(self.cache.rglob('*R'))
        p.touch()
        self.assertEqual(initial, self.packed())
        p.write_bytes(b'v'*3072)
        self.assertEqual(len(set(self.packed().values())-set(initial.values())), 1)
        for key in initial:
            unpack(self.root/key,self.root/'new')
        self.assertEqual(len(list((self.root/'new').rglob('*R'))), 16)

    def test_policy(self):
        self.assertEqual(recommendation({}, 100*GIB), 8*GIB)
        stats=dict(build_seconds=100, restore_seconds=20, hit_rate=.05, restore_bytes=8*GIB)
        self.assertEqual(recommendation(dict(stats=stats), 100*GIB),4*GIB)
        stats.update(restore_seconds=2, hit_rate=.8)
        self.assertEqual(recommendation(dict(stats=stats), 12*GIB),12*GIB)

    def test_measured_full_restore(self):
        import time,json
        from shards import measurement_path,record_measurement
        meta=dict(artifact='a'*64,stats=dict(build_seconds=1000,restore_seconds=30,
                  hit_rate=.6,restore_bytes=2*GIB),shards=[dict(size=5*GIB)])
        path=measurement_path(self.root,meta)
        record_measurement(self.root,meta,dict(restore_bytes=0,selected=0,restore_seconds=1))
        self.assertFalse(path.exists())
        record_measurement(self.root,meta,dict(restore_bytes=5*GIB,selected=1,restore_seconds=65))
        trial=json.loads(path.read_text())
        self.assertEqual(recommendation(meta,8*GIB,trial),5*GIB)
        self.assertEqual(recommendation(meta,3*GIB,trial),3*GIB)
        for change in [dict(time=time.time()-86401),dict(time=time.time()+3600),
                       dict(selected=0),dict(restore_bytes=4*GIB),dict(restore_seconds=100),
                       dict(manifest='f'*64)]:
            self.assertEqual(recommendation(meta,8*GIB,dict(trial,**change)),4*GIB)
        self.assertEqual(recommendation(dict(meta,artifact='b'*64),8*GIB,trial),4*GIB)

    def test_refuse_incomplete(self):
        key='a'*64
        with self.assertRaises(RuntimeError):
            verify(dict(shards=[dict(sha=key,size=1)]),{key:dict(sha='b'*64,size=1)},{})

    def test_reduce(self):
        import time
        w=Window()
        tries=[]
        def fn():
            if not tries:
                tries.append(1)
                raise Retry(429,'0')
            return 2
        with patch.object(time,'monotonic',side_effect=range(0,100,10)):
            self.assertEqual(w.call(fn),2)
        self.assertEqual(w.limit,4)

    def test_incremental_restore(self):
        object_dir=self.root/'objects'
        object_dir.mkdir()
        state=self.root/'state'
        state.mkdir()
        meta={'shards':[]}
        objects={}
        for prefix,rows in buckets(self.cache,32768):
            p=object_dir/prefix
            pack(self.cache,rows,p)
            sha=digest(p)
            meta['shards'].append(dict(sha=sha,size=p.stat().st_size,hot=0))
            objects[sha]=p
        root=self.root/'restored'
        import shutil
        with patch('shards.fetch',side_effect=lambda src,dest,*args:shutil.copyfile(src,dest)):
            def sync():
                return restore(meta,objects,root,state,None,Window(),GIB)[1]
            self.assertGreater(sync()['selected'],1)
            self.assertEqual(sync()['selected'],0)
            next(root.rglob('*R')).unlink()
            self.assertEqual(sync()['selected'],1)

    def test_production_ranges_without_allocating_payload(self):
        # 16 sparse records stand for roughly 3 GiB of results.
        for p in self.cache.rglob('*R'):
            with p.open('r+b') as f:
                f.truncate(192*1024*1024)
        sizes=[sum(row[2] for row in rows) for _,rows in buckets(self.cache)]
        self.assertEqual(len(sizes), 4)
        self.assertTrue(all(GIB//2<=n<GIB for n in sizes))
