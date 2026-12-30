"""Read public JSON only. Use the same reviewed membership code as the reader."""
from hashlib import sha256
import json
import re
import subprocess

PACK = """
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const pid=p=>p.id+'v'+p.version;
const rules=topicRules(input.topics,input.atlas);
for(const [day,page] of Object.entries(input.pages)){
  page.rows=packDay(day,page.rows,rules);
}
process.stdout.write(JSON.stringify({release:input.release,patterns:input.topics.map(t=>[t[0],t[4]]),
                                    pages:input.pages}));
"""


def snapshot(read, files, catalog):
    # Older standalone fixtures may not include an export. Missing or malformed
    # input is never grounds for emitting a partial, apparently complete map.
    try:
        days = json.loads(read('library/index.json'))['days']
        release = json.loads(read('release.json'))['sha256']
        if not re.fullmatch('[a-f0-9]{64}', release) or not days:
            return
        pages = {}
        for entry in days:
            day = entry['date']
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) or day in pages:
                return
            payload = read('library/days/' + day + '.json')
            rows = json.loads(payload)
            sha = sha256(payload).hexdigest()
            if len(rows) != entry['count'] or entry.get('day_sha256', sha) != sha:
                return
            pages[day] = dict(sha=sha, rows=rows)
        data = dict(pages=pages, release=release, topics=json.loads(files['topics.json'])['topics'],
                    atlas=catalog['topics'])
        return subprocess.run(['node', '-e', files['membership.js']+PACK],
                              input=json.dumps(data).encode(), check=True, stdout=subprocess.PIPE).stdout
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError):
        print('No verified map snapshot. Reader will use the full index.')
