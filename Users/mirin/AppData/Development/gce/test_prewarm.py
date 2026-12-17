from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import prewarm as n
hm='/nix/store/'+'c'*32+'-home-manager-generation'
import cef_watch as c

class Prewarm(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        self.rev='a'*40
        p=patch.object(n,'STATE',self.root)
        p.start()
        self.addCleanup(p.stop)

    def test_signal_alone_never_builds(self):
        with patch.object(n,'head',return_value=self.rev),patch.object(n,'check_signal',return_value=123),patch('prewarm.sp.check_output') as call:
            self.assertEqual(n.sync()['run_id'],123)
            call.assert_not_called()
            self.assertFalse((self.root/'roots').exists())

    def test_stale_or_missing_signal(self):
        with patch.object(n,'head',return_value=self.rev),patch.object(n,'check_signal',return_value=None),patch('prewarm.sp.check_output') as call:
            for rev in [self.rev,'b'*40,'../../fake']:
                with self.assertRaises(SystemExit): n.run(rev)
            call.assert_not_called()
        with patch.object(n,'head',side_effect=[self.rev,'b'*40]),patch.object(n,'check_signal',return_value=123),patch('prewarm.sp.check_output') as call:
            with self.assertRaises(SystemExit): n.run(self.rev)
            call.assert_not_called()

    def test_explicit_build_is_pinned_and_never_switches(self):
        import nix_prewarm as gce
        with patch.object(n,'head',return_value=self.rev),patch.object(n,'check_signal',return_value=123), \
                patch.object(gce,'allowance'),patch('prewarm.sp.check_output',side_effect=RuntimeError('simulated')) as call, \
                patch('prewarm.shutil.disk_usage') as usage:
            usage.return_value.free=100*2**30
            with self.assertRaisesRegex(RuntimeError,'simulated'): n.run(self.rev)
            cmd=call.call_args.args[0]
            self.assertEqual(cmd[:2],['nix','eval'])
            self.assertIn('--no-update-lock-file',cmd)
            self.assertEqual(cmd[cmd.index('--max-jobs')+1],'0')
            self.assertIn('rev='+self.rev+'#'+n.TARGET,cmd[-1])
            self.assertEqual(n.read(self.root/'runs'/(self.rev+'.json'))['status'],'failed')

    def test_nix_monthly_pool(self):
        import nix_prewarm as g
        cfg=dict(project='p',billing='b')
        now=1797248000
        pool=self.root/'prewarm/nix-gce'
        n.save(pool/'policy.json',dict(cfg,credit=15000,verified=now-60,expires=now+90*86400,
                                       trial_confirmed=True,limit=3000,currency='JPY'))
        n.save(pool.parent/'pending.json',dict(rev=self.rev,run_id=123))
        with patch.object(g,'head',return_value='b'*40),self.assertRaises(ValueError):
            g.reserve(self.root,cfg,self.rev,'stale',now)
        with patch.object(g,'head',return_value=self.rev):
            for i in range(4):
                b=g.reserve(self.root,cfg,self.rev,str(i),now)
                self.assertEqual((b['remaining'],b['cap'],b['minutes']),(4-i,750,180))
            with self.assertRaises(ValueError):g.reserve(self.root,cfg,self.rev,'five',now)
            self.assertEqual(g.allowance(self.root,cfg,now+31*86400)['remaining'],4)
            for changed,when in [(dict(cfg,billing='other'),now+31*86400),(cfg,now+91*86400)]:
                with self.assertRaises(ValueError):g.allowance(self.root,changed,when)

    def test_cloud_command_is_not_local(self):
        import nix_prewarm as g
        import subprocess
        path='/nix/store/'+'a'*32+'-nixos-system-rins-test'
        with patch.object(g.sp,'run') as call,patch.object(g.sp,'check_output',
                 side_effect=[b'archive','EXIT=0\n---LOG---\n',hm+'\n'+path,'{}']),patch.object(g.nar_drive,'prepare',return_value={'new':1}):
            self.assertEqual(g.build(['ssh','guest'],'builder@127.0.0.1:1234','key','pin',self.rev,
                         [path,hm],self.root,None,g.time.monotonic()+60),[path,hm])
            cmds=[item.args[0] for item in call.call_args_list]
            self.assertTrue(all(cmd[0]=='ssh' or cmd[:2]==['nix','copy'] for cmd in cmds))
            self.assertIn('rev='+self.rev,cmds[-1][-1])
            self.assertIn(' build ',cmds[-1][-1])
            self.assertIn('#homeConfigurations.mirin.activationPackage',cmds[-1][-1])
            with self.assertRaises(ValueError): g.verify_outputs(path,[path,hm])
            subprocess.run(['bash','-n','-c',cmds[-1][-1]],check=True)

    def test_stable_selection_and_duplicate(self):
        def row(version,channel='stable'):
            return dict(cef_version=version,chromium_version=version.split('chromium-')[1],
                        channel=channel,files=[dict(type='minimal')])
        v='158.0.7+g8900448+chromium-158.0.8127.108'
        versions=c.candidates(dict(linux64=dict(versions=[
            row('159.0.1+g1111111+chromium-159.0.8150.2','beta'),row(v),
            row('156.0.35+gee5e2fa+chromium-156.0.8078.149')])))
        self.assertEqual(versions[max(versions)],v)
        with patch.object(c,'STATE',self.root),patch.object(c,'versions',return_value=versions),patch.object(c.releases,'read',return_value=[dict(chromium='158.0.8127.100')]),patch.object(c,'resolve') as resolver:
            c.scan(True)
            resolver.assert_not_called()

    def test_budget_and_month(self):
        now=1797248000
        c.reserve(self.root,159,now,'one')
        self.assertFalse(c.allowed(self.root,159,now))
        c.reserve(self.root,160,now,'two')
        self.assertFalse(c.allowed(self.root,161,now))
        self.assertTrue(c.allowed(self.root,161,now+31*86400))
        self.assertFalse(c.allowed(self.root,159,now+31*86400))
        pin=dict(chromium='158.0.8127.108',version='example')
        b=dict(branch='8127',prewarm='example',profile='cef-e2-cold',zone='us-central1-a',
               currency='JPY',cap=750,hourly=80,transfer=250,minutes=360)
        c.check_budget(b,pin)
        for change in [dict(web=True),dict(cap=751),dict(branch='8078'),dict(prewarm='other'),dict(profile='c4')]:
            with self.assertRaises(ValueError):c.check_budget(dict(b,**change),pin)

class NarIntegrity(unittest.TestCase):
    def test_metadata_rejects_substitution(self):
        from nar_drive import validate
        name='a'*32
        path='/nix/store/'+name+'-probe'
        h='0'*52
        meta=f'StorePath: {path}\nURL: nar/{h}.nar.zst\nCompression: zstd\nFileHash: sha256:{h}\nFileSize: 1\nNarHash: sha256:{h}\nNarSize: 3\nReferences: \n'
        item=dict(narHash='sha256-'+'A'*43+'=',narSize=3,references=[])
        def check(text,closure):
            return validate({name+'.narinfo':text},closure,path)
        self.assertIn(path,check(meta,{path:item})[0])
        for bad in [meta.replace('nar/','../'),meta.replace('NarSize: 3','NarSize: 4'),
                    meta.replace('References: ','References: unrelated'),
                    meta.replace('NarHash: sha256:0','NarHash: sha256:1')]:
            with self.assertRaises(RuntimeError): check(bad,{path:item})
        with self.assertRaises(RuntimeError): check(meta,{path:item,path+'-extra':item})

    def test_repeat_publication_without_instance(self):
        import builder,nix_prewarm,nar_drive
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            state=root/'prewarm'
            rev='a'*40
            work=root/('build-'+'1'*16)
            output='/nix/store/'+'a'*32+'-nixos-system-rins-test'
            n.save(work/'spent.json',dict(revision=rev))
            n.save(work/'cleaned.json',dict(instance_id='1'))
            n.save(work/'nar-plan.json',dict(output=output,outputs=[output,hm]))
            record=state/'runs'/(rev+'.json')
            n.save(record,dict(status='failed',cloud_job=work.name))
            with patch.object(n,'STATE',state),patch.object(n,'head',return_value=rev),patch.object(n,'check_signal',return_value=1),patch.object(nix_prewarm,'expected_paths',return_value=[output,hm]),patch.object(builder,'provision') as create,patch.object(nar_drive,'publish',return_value=dict(outputs={output:1,hm:1},caches=[dict(mode='metadata')])):
                n.run(rev)
                create.assert_not_called()
                self.assertEqual(n.read(record)['status'],'ready')

    def test_parse_nix_log_and_reset_date(self):
        import datetime as dt
        import nix_prewarm as n
        dec=int(dt.datetime(2026,12,14,22,0,tzinfo=n.TZ).timestamp())
        self.assertEqual(n.next_reset_date(dec),'2027-01-01')
        jan=int(dt.datetime(2027,1,5,10,0,tzinfo=n.TZ).timestamp())
        self.assertEqual(n.next_reset_date(jan),'2027-02-01')
        sample="\n".join([
            "these 2 derivations will be built:",
            "these 2 paths will be fetched (10 MiB download):",
            "copying path '/nix/store/"+"a"*32+"-foo-1.0' from 'https://cache.nixos.org'...",
            "building '/nix/store/"+"b"*32+"-bar-2.0.drv'...",
            "copying path '/nix/store/"+"c"*32+"-baz-3.0' to 'file:///home/builder/forge-nar/cache'...",
        ])
        prog=n.parse_nix_log(sample,started=dec-600,now=dec,total_closure=10)
        self.assertEqual(prog['phase'],'exporting')
        self.assertEqual(prog['built'],1)
        self.assertEqual(prog['fetched'],1)
        self.assertEqual(prog['exported'],1)
        self.assertEqual([row[2] for row in prog['log']],['FETCH','BUILD','EXPORT'])
        self.assertGreater(prog['percent'],80.0)
        self.assertIsNotNone(prog['eta_seconds'])

    def test_lightweight_skips_gce_and_partial_closure(self):
        import builder,nix_prewarm,nar_drive
        self.assertFalse(nix_prewarm.is_heavy(dict(structuredAttrs=dict(preferLocalBuild=True))))
        self.assertFalse(nix_prewarm.is_heavy(dict(env=dict(dontBuild='1'))))
        self.assertFalse(nix_prewarm.is_heavy(dict(env=dict(stdenv='/nix/store/x-stdenv-linux-no-cc'))))
        self.assertTrue(nix_prewarm.is_heavy(dict(env=dict(stdenv='/nix/store/x-stdenv-linux'))))
        raw=b'\x12\x34'*16
        self.assertEqual(nar_drive.decode('sha256:'+nar_drive.encode(raw)),raw)
        top='/nix/store/'+'a'*32+'-nixos-system-rins-test'
        dep='/nix/store/'+'b'*32+'-glibc'
        h=nar_drive.encode(b'\0'*32)
        meta=f'StorePath: {top}\nURL: nar/{h}.nar.zst\nCompression: zstd\nFileHash: sha256:{h}\nFileSize: 1\nNarHash: sha256:{h}\nNarSize: 3\nReferences: {Path(dep).name}\n'
        closure={top:dict(narHash='sha256-'+'A'*43+'=',narSize=3,references=[dep]),
                 dep:dict(narHash='sha256-'+'A'*43+'=',narSize=3,references=[])}
        paths,_=nar_drive.validate({Path(top).name[:32]+'.narinfo':meta},closure,top,skipped={dep})
        self.assertEqual(set(paths),{top})
        with tempfile.TemporaryDirectory() as tmp:
            rev='a'*40
            root=Path(tmp); state=root/'prewarm'; state.mkdir(); work=root/('local-'+'2'*16); work.mkdir()
            n.save(work/'cleaned.json',dict(mode='local',revision=rev))
            with patch.object(n,'STATE',state),patch.object(n,'head',return_value=rev), \
                 patch.object(n,'check_signal',return_value=9), \
                 patch.object(nix_prewarm,'expected_paths',return_value=[top,hm]), \
                 patch.object(nix_prewarm,'heavy_derivations',return_value=[]), \
                 patch.object(nix_prewarm,'allowance') as allow, \
                 patch.object(builder,'provision') as prov, \
                 patch.object(nix_prewarm,'build_local',return_value=work), \
                 patch.object(nar_drive,'publish',return_value=dict(outputs={top:1,hm:1},caches=[dict(mode='metadata')])):
                n.run(rev)
                allow.assert_not_called()
                prov.assert_not_called()
                rec=n.read(state/'runs'/(rev+'.json'))
                self.assertEqual((rec['status'],rec['mode'],rec['local_job']),('ready','local',work.name))

    def test_rich_log_extraction_and_categorization(self):
        import log_extract as le
        sample="\n".join([
            "evaluation warning: deprecated option",
            "copying path '/nix/store/"+"a"*32+"-pkg-1.0' from 'https://cache.nixos.org'...",
            "building '/nix/store/"+"b"*32+"-drv-2.0.drv'...",
            "drv-2.0> [1/4] Compiling src/main.c",
            "drv-2.0> src/main.c:9:2: error: fatal failure",
        ])
        rows=le.parse_nix_lines(sample)
        self.assertEqual([r[2] for r in rows],['WARN','FETCH','BUILD','LOG','ERROR'])
        counts=le.summarize_counts(rows)
        self.assertEqual((counts['issue'],counts['cache'],counts['build'],counts['log']),(2,1,1,1))
