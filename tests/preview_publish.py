"""Offline rehearsal. Pass a clean Pages export as the only argument."""
import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

source = Path(__file__).resolve().parents[1]
site = Path(sys.argv[1]).resolve()
env = dict(os.environ, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
for name in ('GH_TOKEN','GITHUB_TOKEN','GIT_DIR','GIT_WORK_TREE','RESTORE'):
    env.pop(name,None)


def run(*args,cwd=None):
    return subprocess.check_output(args,cwd=cwd,env=env,text=True).strip()


def git(*args,cwd=None):
    return run('git','-c','user.name=test','-c','user.email=test@example.org',*args,cwd=cwd)


def launch(folder, mode, restore='', race=False):
    stub = '''
import time,sys
from pathlib import Path
sys.path.insert(0,"scripts")
import publish_pages as p
old=p.latest
calls=0
def barrier():
    global calls
    value=old()
    calls+=1
    # Preview first reads a pinned public-data revision and builds its
    # subtree; synchronize only the first compare-and-push head read, not
    # that earlier source read. The approved deep surveys increase build time.
    target=1 if sys.argv[1]=="production" else 2
    if calls==target:
        Path("sync-"+sys.argv[1]).touch()
        for _ in range(1000):
            if Path("../a/sync-production").is_file() and Path("../b/sync-preview").is_file():break
            time.sleep(.03)
        else:raise RuntimeError("local race barrier timed out")
    return value
p.latest=barrier
p.publish(sys.argv[1], Path("_site"), sys.argv[2] or None)
'''
    args = ['-c',stub,mode,restore] if race else ['scripts/publish_pages.py',mode]
    return subprocess.Popen([sys.executable,*args],cwd=folder,env=dict(env,RESTORE=restore),
                            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)


def result(p,ok=True):
    output=p.communicate(timeout=80)[0]
    if ok!=(p.returncode==0):
        raise RuntimeError(output)
    return output


def change(b):
    path=b/'preview/web.css'
    path.write_text(path.read_text()+'\n/* next */\n')
    lock=b/'scripts/preview-review.json'
    data=json.loads(lock.read_text())
    data[path.name]=hashlib.sha256(path.read_bytes()).hexdigest()
    lock.write_text(json.dumps(data))


with TemporaryDirectory() as temp:
    t=Path(temp)
    remote=t/'bare'
    git('init','--bare','-q','-b','gh-pages',str(remote))
    def head():
        return git('rev-parse','gh-pages',cwd=remote)
    def split():
        lines=git('ls-tree','gh-pages',cwd=remote).splitlines()
        return ([x for x in lines if not x.endswith('\tpreview')],
                [x for x in lines if x.endswith('\tpreview')])
    a,b=t/'a',t/'b'
    shutil.copytree(site,a,ignore=shutil.ignore_patterns('.git','preview'))
    git('init','-q','-b','gh-pages',cwd=a)
    git('add','-f','.',cwd=a)
    git('commit','-qm','baseline',cwd=a)
    git('remote','add','origin',remote.as_uri(),cwd=a)
    git('push','-q','origin','gh-pages',cwd=a)
    git('clone','--depth=1','-q',remote.as_uri(),str(b))
    for repo in (a,b):
        (repo/'scripts').mkdir()
        shutil.copyfile(source/'scripts/publish_pages.py',repo/'scripts/publish_pages.py')
    shutil.copytree(source/'preview',b/'preview')
    for name in ('build_preview.py','preview-review.json','survey_release.py','preview-surveys-review.json','map_snapshot.py'):
        shutil.copyfile(source/'scripts'/name,b/'scripts'/name)
    for name in ('library.css','library.js','index.html'):
        shutil.copyfile(source/name,b/name)
    prod=a/'_site'
    shutil.copytree(site,prod,ignore=shutil.ignore_patterns('.git','preview'))
    initial=split()[0]
    (prod/'expired.html').write_text('expired')
    result(launch(a,'production'))
    first=split()[0]
    assert first!=initial
    result(launch(b,'preview'))
    previous=head()
    old=split()[1]
    assert old and split()[0]==first
    (prod/'expired.html').unlink()
    result(launch(a,'production'))
    assert split()==(initial,old)
    change(b)
    result(launch(b,'preview'))
    new=split()[1]
    assert split()[0]==initial and new!=old
    result(launch(b,'preview',previous))
    assert split()==(initial,old)
    change(b)
    (prod/'update.txt').write_text('next')
    jobs=[launch(a,'production',race=True),launch(b,'preview',race=True)]
    logs=''.join(result(p) for p in jobs)
    assert 'rejected' in logs or 'failed to push' in logs,logs
    assert split()[1] not in (new,old,[]) and split()[0]!=initial
    state=head()
    result(launch(a,'production'))
    assert head()==state
    file=b/'preview/bench.json'
    file.write_text('{')
    result(launch(b,'preview'),False)
    file.unlink()
    result(launch(b,'preview'),False)
    result(launch(b,'preview','0'*40),False)
    (prod/'index.html').write_text('')
    result(launch(a,'production'),False)
    assert head()==state
    print('PASS production, removal, first preview, refresh both, rollback, racing pushes, idempotence, corrupt/missing assets, invalid rollback, broken root')
