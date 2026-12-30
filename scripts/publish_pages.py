"""Publish disjoint Pages trees without checking out or executing the other side."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

REF = 'refs/heads/gh-pages'
BOT = 'github-actions[bot]'


def git(*args, data=None, env=None):
    cmd = ['git', '-c', 'user.name='+BOT, '-c', 'user.email=41898282+'+BOT+'@users.noreply.github.com']
    if os.environ.get('GH_TOKEN'):
        cmd += ['-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential']
    return subprocess.run(cmd+list(args), input=data, stdout=subprocess.PIPE,
                          env=env, check=True).stdout


def oid(*args, **kwargs):
    return git(*args, **kwargs).decode().strip()


def tree(folder):
    if not folder.is_dir() or folder.is_symlink() or not (folder/'index.html').stat().st_size:
        raise ValueError('Incomplete static build')
    if any(p.is_symlink() or p.name=='.git' for p in folder.rglob('*')):
        raise ValueError('Unexpected link or repository')
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, GIT_INDEX_FILE=d+'/index',
                   GIT_DIR=oid('rev-parse','--absolute-git-dir'),
                   GIT_WORK_TREE=str(folder.resolve()))
        git('read-tree','--empty',env=env)
        git('add','-f','--all','--',str(folder.resolve()),env=env)
        return oid('write-tree',env=env)


def split(ref):
    entries = git('ls-tree','-z',ref).split(b'\0')
    other = [e for e in entries if e and not e.endswith(b'\tpreview')]
    preview = next((e for e in entries if e.endswith(b'\tpreview')),None)
    return other, preview


def latest():
    git('fetch','--quiet','--no-tags','--depth=1','origin',REF)
    return oid('rev-parse','FETCH_HEAD')


def publish(mode, path=None, restore=None):
    if mode not in ('production','preview'):
        raise ValueError('Unknown mode')
    public = mode=='production'
    if public:
        if restore or (path/'preview').exists() or not (path/'library/index.json').is_file():
            raise ValueError('Production must only contain the prepared site')
        (path/'.nojekyll').touch()
        incoming = split(tree(path))[0]
    elif restore:
        if not re.fullmatch('[0-9a-f]{40}',restore):
            raise ValueError('Use a full previous Pages SHA')
        git('fetch','--quiet','--no-tags','--depth=100','origin',REF)
        git('merge-base','--is-ancestor',restore,'FETCH_HEAD')
        if not oid('show','-s','--format=%s',restore).startswith('preview: '):
            raise ValueError('Select a previous preview release from Pages history')
        incoming = split(restore)[1]
        if not incoming or not incoming.startswith(b'040000 tree ') or not oid('ls-tree',restore+':preview','index.html'):
            raise ValueError('No previous preview')
    else:
        from build_preview import build
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/'preview'
            # Read only the public JSON at a single committed revision. No
            # checkout or code execution from Pages. Concurrent root updates
            # are handled by the reader's per-day validators.
            source = latest()
            build(target, lambda name: git('show', source+':'+name))
            incoming = b'040000 tree '+tree(target).encode()+b'\tpreview'
    previous = None
    for attempt in range(5):
        head = latest()
        root, preview = split(head)
        if not any(e.endswith(b'\tindex.html') for e in root):
            raise ValueError('Missing root')
        owned = root if public else preview
        if incoming == owned:
            print('Already current',head)
            return head
        if attempt and previous!=owned:
            raise RuntimeError('Another writer updated the same site')
        previous = owned
        root,preview = (incoming,preview) if public else (root,incoming)
        merged = oid('mktree','-z',data=b'\0'.join(root+([preview] if preview else []))+b'\0')
        if split(merged)!=(root,preview):
            raise RuntimeError('Tree mismatch')
        revision = oid('commit-tree',merged,'-p',head,'-m',mode+': '+(restore or oid('rev-parse','HEAD')))
        try:
            git('push','origin',revision+':'+REF)
            print('Pages',head,'->',revision)
            return revision
        except subprocess.CalledProcessError:
            if latest()==head:
                raise
            time.sleep(1)
    raise RuntimeError('Busy Pages branch')


if __name__=='__main__':
    if sys.argv[1:]==['production']:
        publish('production',Path('_site'))
    elif sys.argv[1:]==['preview']:
        publish('preview',restore=os.getenv('RESTORE'))
    else:
        sys.exit('Choose production or preview')
