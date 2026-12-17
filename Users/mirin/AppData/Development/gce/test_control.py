import unittest
from unittest.mock import patch
from control import validate,check_vm
class TestControl(unittest.TestCase):
    def test_fresh_and_scoped(self):
        name='build-'+'a'*16
        msg=dict(id='b'*24,created=100,job=name,action='start',profile='cef-e2',branch='8078')
        validate(msg,name,110)
        for change in [dict(profile='c4'),dict(branch='invalid'),dict(action='arbitrary'),dict(job='build-'+'c'*16),dict(created=1),dict(script='run'),dict(id='../')]:
            with self.assertRaises(ValueError): validate(dict(msg,**change),name,110)
    def test_deletion_identity(self):
        vm=dict(name='build-a',id='123',labels={'temporary-builder':'build-a'},
                machineType='m/e2-standard-8',zone='z/us-central1-a',
                disks=[dict(autoDelete=True,boot=True,source='z/disks/build-a')],
                scheduling=dict(instanceTerminationAction='DELETE'))
        check_vm(vm,'build-a','123')
        for edit in [dict(id='999'),dict(zone='z/asia'),dict(machineType='m/c4-standard-48'),dict(disks=[])]:
            with self.assertRaises(ValueError): check_vm(dict(vm,**edit),'build-a','123')

    def test_selected_plan_reaches_local_builder(self):
        import tempfile,json,time,os
        from pathlib import Path
        import control
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            job='build-'+'1'*16
            (root/job).mkdir()
            (root/job/'finished.json').write_text('{}')
            (root/'latest-job').write_text(job)
            config=dict(project='p',billing='b')
            (root/'project.json').write_text(json.dumps(config))
            now=int(time.time())
            plan=dict(branch='8127',profile='cef-e2-cold')
            b=dict(**config,**plan,zone=control.ZONE,web=True,minutes=360,currency='JPY',
                   credit=1200,cap=500,hourly=70,transfer=60,checked=now,expires=now+50000,trial_confirmed=True)
            msg=dict(**plan,job=job,action='start',id='a'*24,created=now)
            with patch.object(control,'ROOT',root),patch.object(control,'board',return_value=json.dumps(msg)),patch.object(control,'cloud',return_value=[]),patch.object(control.sp,'run') as run:
                (root/'budget.json').write_text(json.dumps(dict(b,web=False)))
                with self.assertRaises(ValueError): control.tick()
                run.assert_not_called()
                msg['id']='b'*24
                control.board.return_value=json.dumps(msg)
                (root/'budget.json').write_text(json.dumps(b))
                control.tick()
                args=run.call_args.args[0]
                self.assertEqual(args[args.index('cef')+1:args.index('--create')],['8127','--profile','cef-e2-cold'])
                self.assertIn('--budget-digest',args)
                self.assertNotIn('--web-id',args)

    def test_dynamic_minutes_stop_and_trial_reset(self):
        import tempfile,json,time
        from pathlib import Path
        import control
        from nix_prewarm import calc_lock_jpy
        self.assertEqual((calc_lock_jpy(60),calc_lock_jpy(180),calc_lock_jpy(360)),(150,300,525))
        job='build-'+'1'*16
        validate(dict(id='b'*24,created=100,job=job,action='start',profile='cef-e2-cold',branch='8200',minutes=240),job,110)
        validate(dict(id='b'*24,created=100,job=job,action='start',profile='cef-e2-cold',branch='158.0.7',minutes=180),job,110)
        validate(dict(id='b'*24,created=100,job=job,action='stop',target='nix'),job,110)
        validate(dict(id='b'*24,created=100,job=job,action='reset_quota'),job,110)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            cfg=dict(project='p',billing='b')
            now=1797300000
            (root/'board-policy.json').write_text(json.dumps(dict(cfg,trial_confirmed=True,verified=now-500,expires=now+90*86400,limit=900,credit=1200)))
            pool=root/'prewarm/nix-gce'; pool.mkdir(parents=True)
            (pool/'policy.json').write_text(json.dumps(dict(cfg,trial_confirmed=True,currency='JPY',verified=now-500,expires=now+90*86400,limit=3000,credit=15000)))
            (root/'web-aaa.reserved').write_text('{"cap":300}')
            (pool/'2026-12-0.reserved').write_text('{"cap":750}')
            with patch.object(control,'ROOT',root),patch.object(control.sp,'run',return_value=type('R',(),{'returncode':1})()):
                self.assertEqual(control.reset_trial_quota(cfg,now),2)
                self.assertEqual(control.cef_spent_jpy(root),0)
                self.assertEqual(list(pool.glob('*.reserved')),[])


class ParallelBuilders(unittest.TestCase):
    def test_opposite_only(self):
        from builder import builder_available
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            name='build-'+'a'*16
            labels={'temporary-builder':name}
            vm=dict(name=name,id='42',labels=labels)
            self.assertFalse(builder_available(root,[vm],'nix'))
            work=root/name
            work.mkdir()
            (work/'branch').write_text('8078')
            (work/'instance-id').write_text('42')
            self.assertTrue(builder_available(root,[vm],'nix'))
            for job in ('cef','nix'):
                labels['forge-kind']=job
                self.assertTrue(builder_available(root,[],job))
                self.assertFalse(builder_available(root,[vm],job))
                opposite='cef' if job=='nix' else 'nix'
                self.assertTrue(builder_available(root,[vm],opposite))
                self.assertFalse(builder_available(root,[vm,vm],opposite))
