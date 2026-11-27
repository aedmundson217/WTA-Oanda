#!/usr/bin/env python3
"""Rebuild the WTA-Bot OANDA PDFs from their HTML sources with Edge headless.

    python build_docs.py            (any Python 3; no packages needed)

Writes, next to this script:
    WTA-Bot-OANDA_User_Manual.pdf   <- manual.html
    WTA-Bot-OANDA_Quick_Start.pdf   <- quickstart.html
Edit the HTML (and docs.css), then re-run.
"""

import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EDGE_PATHS = [
    r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
    r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
]
DOCS = [('manual.html', 'WTA-Bot-OANDA_User_Manual.pdf'),
        ('quickstart.html', 'WTA-Bot-OANDA_Quick_Start.pdf')]


def main():
    edge = next((p for p in EDGE_PATHS if os.path.exists(p)), None)
    if not edge:
        sys.exit('Microsoft Edge not found')
    profile = tempfile.mkdtemp(prefix='wta-docs-edge-')     # isolated, so a running Edge is untouched
    for src, out in DOCS:
        src_path = os.path.join(HERE, src)
        out_path = os.path.join(HERE, out)
        tmp = out_path + '.tmp.pdf'
        if os.path.exists(tmp):
            os.remove(tmp)
        subprocess.run([edge, '--headless', '--disable-gpu', f'--user-data-dir={profile}',
                        '--no-pdf-header-footer', f'--print-to-pdf={tmp}',
                        'file:///' + src_path.replace('\\', '/')], timeout=120,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # msedge.exe hands off to a child process and returns before the PDF exists:
        # wait until the file appears and its size stops changing.
        last, stable, deadline = -1, 0, time.time() + 90
        while time.time() < deadline and stable < 3:
            size = os.path.getsize(tmp) if os.path.exists(tmp) else -1
            stable = stable + 1 if size == last and size > 1000 else 0
            last = size
            time.sleep(0.5)
        if stable < 3:
            sys.exit(f'Edge produced no PDF for {src}')
        os.replace(tmp, out_path)
        print(f'{out}  ({os.path.getsize(out_path) // 1024} KB)')


if __name__ == '__main__':
    main()
