"""Attic is local to the controller. Only the rclone mirror is persistent off-host."""
from pathlib import Path
import os,subprocess as sp,tempfile
from nix_inventory import PUB,URL
ATTIC='http://127.0.0.1:17892/forge'
KEY='forge:rZb17hNG3vU9972ZaInGonALfz1rgMzzU90fYFbis90='
def options():
    return ['--extra-substituters',ATTIC+' '+URL,'--extra-trusted-public-keys',KEY+' '+PUB]
def push(paths):
    root=Path.home()/'.local/state/gce-build/attic'
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        cfg=Path(tmp)/'attic'
        cfg.mkdir(mode=0o700)
        token=cfg/'token'
        with token.open('xb') as f:
            sp.run(['atticadm','-f',root/'server.toml','make-token','--sub','forge-publisher',
                    '--validity','30m','--pull','forge','--push','forge'],stdout=f,check=True)
        (cfg/'config.toml').write_text('[servers.forge]\nendpoint = "http://127.0.0.1:17892/"\ntoken-file = "'+str(token)+'"\n')
        sp.run(['attic','push','forge:forge','--ignore-upstream-cache-filter',*paths],
               env=dict(os.environ,XDG_CONFIG_HOME=tmp),check=True)
    sp.run(['nix','store','verify','--store',ATTIC,'--option','trusted-public-keys',KEY,
            '--sigs-needed','1',*paths],check=True)
