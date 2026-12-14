"""Experimental Stage 2 request builder. Running this module only checks frozen inputs."""
import hashlib
from pathlib import Path

from scripts import reading_c

PROMPT = (Path(__file__).resolve().parents[1] / 'prompts/paper-l2-editor-v5d.md').read_text(encoding='utf-8')
PROMPT_SHA256 = hashlib.sha256(PROMPT.encode()).hexdigest()


def messages(title, book):
    request = reading_c.messages(title, book)
    request[0] = dict(role='system', content=PROMPT)
    return request


if __name__ == '__main__':
    print('V5-D', PROMPT_SHA256)
    for pid in reading_c.papers:
        title, book, digest = reading_c.notes(pid)
        request = messages(title, book)
        print(pid, digest, len(book), 'notes', len(request[1]['content']), 'input characters')
