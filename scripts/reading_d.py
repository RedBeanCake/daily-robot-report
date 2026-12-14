"""Experimental Stage 2 request builder. Offline unless RUN_STUDY=yes."""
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
    ids = ['2612.12927', '2612.11841', '2612.13532']
    for pid in ids:
        title, book, digest = reading_c.notes(pid)
        request = messages(title, book)
        print(pid, digest, len(book), 'notes', len(request[1]['content']), 'input characters')
    reading_c.run(ids, messages, PROMPT, reading_c.Decimal('0.15'), 'review-d')
