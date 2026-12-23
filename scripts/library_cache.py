"""Optional, bounded, encrypted private cache. No unencrypted file enters Actions cache."""
from pathlib import Path
import os
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

from paper_fulltext_fetch import private_cache

ALLOWED = re.compile(r"(?:signals\.json|[a-f0-9]{64}\.(?:parse|(?:html|pdf)(?:\.json)?))")
LIMIT = 256 * 1024**2


def transfer(temp, mode, secret):
    if not secret:
        return
    if len(secret) < 32 or "\n" in secret or "\r" in secret:
        raise ValueError("Use an independent high entropy single-line cache key")
    private = private_cache(temp / "library-private")
    encrypted = temp / "library.gpg"
    with TemporaryDirectory(dir=private) as tmp:
        archive = Path(tmp) / "private.zip"
        def crypt(source, dest, action):
            subprocess.run(["gpg", "--batch", "--yes", "--pinentry-mode", "loopback", "--passphrase-fd", "0",
                            "--no-symkey-cache", "--cipher-algo", "AES256", "--compress-algo", "none",
                            "--output", str(dest), action, str(source)], input=secret.encode(), check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if mode == "save":
            total = 0
            paths = [p for p in private.iterdir() if ALLOWED.fullmatch(p.name) and p.is_file() and not p.is_symlink()]
            with ZipFile(archive, "w", ZIP_DEFLATED) as z:
                for p in sorted(paths, key=lambda f: (f.name == "signals.json", f.stat().st_mtime), reverse=True):
                    if total + p.stat().st_size <= LIMIT:
                        z.write(p, p.name)
                        total += p.stat().st_size
            crypt(archive, encrypted, "--symmetric")
        elif mode == "restore" and encrypted.is_file():
            crypt(encrypted, archive, "--decrypt")
            with ZipFile(archive) as z:
                if sum(i.file_size for i in z.infolist()) > LIMIT:
                    raise ValueError("Oversize cache")
                for name in z.namelist():
                    if not ALLOWED.fullmatch(name):
                        raise ValueError("Unexpected cache entry")
                    (private / name).write_bytes(z.read(name))


if __name__ == "__main__":
    transfer(Path(os.environ["RUNNER_TEMP"]), sys.argv[1], os.getenv("LIBRARY_CACHE_KEY"))
