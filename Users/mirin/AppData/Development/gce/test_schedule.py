import fcntl
import json
import subprocess as sp
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
import builder
import nix_remote as remote
import nix_schedule as scheduler

DRV='/nix/store/'+'a'*32+'-test.drv'
TARGET=DRV+'^out'
class Scheduler(unittest.TestCase):
    def test_decision(self):
        for route,optin in [('local',True),('substitute-or-local',True),('build',False),('build',True)]:
            args=SimpleNamespace(gce=optin,target='.#pkg',plan=False)
            with patch('nix_schedule.inspect',return_value=dict(route=route,installable=TARGET)),patch('subprocess.run') as run:
                remote_build=scheduler.dispatch(args)
                self.assertEqual(remote_build,route=='build' and optin)
                if remote_build:
                    self.assertEqual((args.profile,args.target),('small',TARGET))
                    run.assert_not_called()
                else:
                    cmd=run.call_args.args[0]
                    self.assertEqual(cmd[cmd.index('--builders')+1],'')
    def test_cache_failure(self):
        data=json.dumps([dict(drvPath=DRV,outputs=dict(out='/nonexistent/forge-test'))])
        for warn in [False,True]:
            lines=[DRV]+(['warning: unable to download'] if warn else [])
            log='\n'.join('@nix '+json.dumps(dict(action='msg',level=0,msg=x)) for x in lines)
            with patch('subprocess.run',return_value=sp.CompletedProcess([],0,data,log)):
                self.assertEqual(scheduler.inspect('.#pkg')['route']=='build',not warn)
    def test_lock(self):
        with tempfile.TemporaryDirectory() as d,patch.object(builder,'ROOT',Path(d)),patch.object(sys,'argv',['builder','check']):
            with (Path(d)/'lock').open('a') as f:
                fcntl.flock(f,fcntl.LOCK_EX)
                with self.assertRaisesRegex(SystemExit,'build lock'): builder.main()
    def test_tunnel_recovery(self):
        reconnect=Mock()
        ok=sp.CompletedProcess([],0,stdout='/nix/store/example\n')
        with patch('subprocess.run',side_effect=[ok,ok,sp.CalledProcessError(1,'nix'),ok]) as run,patch.object(remote,'connected',return_value=False):
            self.assertEqual(remote.execute(['ssh'],['build'],reconnect,time.monotonic()+300),['/nix/store/example'])
            self.assertIn('usermod -aG nix-users',run.call_args_list[0].args[0][-1])
            self.assertIn('id -nG',run.call_args_list[1].args[0][-1])
            reconnect.assert_called_once()
    def test_deadline(self):
        with self.assertRaises(TimeoutError):remote.execute([],[],Mock(),time.monotonic()-1)
    def test_abort(self):
        for exc in (KeyboardInterrupt(),sp.TimeoutExpired('nix',1)):
            with self.subTest(exc=exc),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                (root/'cache.key').touch()
                (root/'project.json').write_text('{"project":"p","billing":"b"}')
                b=dict(project='p',billing='b',zone='us-central1-a',profile='small',
                       checked=time.time(),expires=time.time()+40000,credit=1000,minutes=60,
                       hourly=100,transfer=50,cap=200,trial_confirmed=True)
                (root/'budget.json').write_text(json.dumps(b))
                name='build-'+'a'*16
                calls=[]
                def read(*args,**kw):
                    if args[0]=='rclone':return json.dumps(dict(free=200*2**30))
                    if 'billing' in args:return '{"billingEnabled":true,"billingAccountName":"billingAccounts/b"}'
                    if 'get-guest-attributes' in args:return '[{"key":"ssh-ed25519","value":"example"}]'
                    if 'list' in args:return '[]'
                    if 'instances' in args:
                        return json.dumps(dict(name=name,id='1',labels={'temporary-builder':name},zone='z/us-central1-a',
                            disks=[dict(boot=True,autoDelete=True,source='z/disks/'+name)],networkInterfaces=[dict(accessConfigs=[dict(natIP='192.0.2.1')])],
                            creationTimestamp='2026-01-01T00:00:00Z'))
                    return json.dumps(dict(quotas=[dict(metric=m,limit=500,usage=0) for m in
                                    ['CPUS_ALL_REGIONS','CPUS','SSD_TOTAL_GB','IN_USE_ADDRESSES']]))
                def run(*args,**kw):
                    calls.append(args)
                    if args[0]=='ssh-keygen': (root/name/'id.pub').write_text('test')
                with patch.object(builder,'ROOT',root),patch.object(sys,'argv',['builder','auto','--gce','.#pkg']),patch.object(scheduler,'inspect',return_value=dict(route='build',installable=TARGET)),patch.object(builder,'read',side_effect=read),patch.object(builder,'run',side_effect=run),patch.object(builder.secrets,'token_hex',return_value='a'*16),patch('subprocess.Popen'),patch('time.sleep'),patch.object(remote,'connected',return_value=True),patch.object(remote,'execute',side_effect=exc),patch('atexit.register'):
                    with self.assertRaises(type(exc)): builder.main()
                self.assertEqual(sum('create' in c for c in calls),1)
                self.assertEqual(sum('delete' in c for c in calls),1)
                self.assertTrue(json.loads((root/name/'finished.json').read_text())['stopped'])
                self.assertFalse((root/'budget.json').exists())
    def test_no_budget_or_wrong_profile(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(builder,'ROOT',Path(tmp)), \
                patch.object(scheduler,'inspect',return_value=dict(route='build',installable=TARGET)), \
                patch.object(builder,'provision') as provision:
            for extra,error in [([], 'No budget'),(['--profile','c4'],'only the small')]:
                with patch.object(sys,'argv',['builder','auto','.#pkg','--gce',*extra]):
                    with self.assertRaisesRegex(SystemExit,error): builder.main()
            provision.assert_not_called()

    def test_second_check(self):
        args=SimpleNamespace(gce=True,target=TARGET,plan=False)
        with self.assertRaisesRegex(SystemExit,'Another temporary'):
            scheduler.confirm(args,Mock(return_value=[{'name':'other'}]),['compute'])
        with patch.object(scheduler,'inspect',return_value=dict(route='local',installable=TARGET)), \
                patch('subprocess.run') as run:
            self.assertFalse(scheduler.confirm(args,Mock(return_value=[]),['compute']))
            run.assert_called_once()

    def test_changed_identity(self):
        run=Mock()
        with self.assertRaisesRegex(SystemExit,'identity'):
            remote.delete_owned(Mock(return_value={'id':'new'}),run,['compute'],'build','--zone=z','old')
        run.assert_not_called()
