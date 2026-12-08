#!/usr/bin/env python3
"""docx2pdf.py - convert a .docx to PDF for layout QA.

    python3 tools/docx2pdf.py Notes.docx --outdir out/

Engine order: Microsoft Word if it is installed, LibreOffice only when Word is not.
Word is the renderer the reader will actually use, and it renders OMML math and
Calibri faithfully; LibreOffice substitutes fonts and drops OMML.

Works natively on Windows and from inside WSL. Under WSL, Word is driven through
the Windows powershell.exe and paths are translated with `wslpath -w`.
"""
import argparse
import base64
import os
import shutil
import subprocess
import sys

# Windows consoles and pipes default to cp1252; every tool prints chemistry and
# maths symbols, so force UTF-8 on the standard streams.
for _st in (sys.stdout, sys.stderr):
    if hasattr(_st, 'reconfigure'):
        _st.reconfigure(encoding='utf-8')

TIMEOUT = 600

_PS_DETECT = "if ([type]::GetTypeFromProgID('Word.Application')) { 'yes' } else { 'no' }"

# Paths arrive through environment variables, so no quoting of user paths is needed.
_PS_CONVERT = r"""
$ErrorActionPreference = 'Stop'
$w = New-Object -ComObject Word.Application
try {
  $w.Visible = $false
  $w.DisplayAlerts = 0
  $d = $w.Documents.Open($env:SN_DOCX, $false, $true, $false)
  try { $d.SaveAs2($env:SN_PDF, 17) } finally { $d.Close(0) }
} finally {
  $w.Quit()
  [void][Runtime.InteropServices.Marshal]::ReleaseComObject($w)
}
"""

_SOFFICE_WINDOWS = [
    r'C:\Program Files\LibreOffice\program\soffice.exe',
    r'C:\Program Files (x86)\LibreOffice\program\soffice.exe',
]


def is_wsl():
    if not sys.platform.startswith('linux'):
        return False
    try:
        with open('/proc/version', encoding='utf-8') as f:
            return 'microsoft' in f.read().lower()
    except OSError:
        return False


def _powershell():
    if os.name == 'nt':
        return shutil.which('powershell.exe') or shutil.which('powershell')
    if is_wsl():
        p = shutil.which('powershell.exe')
        if p:
            return p
        p = '/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe'
        return p if os.path.exists(p) else None
    return None


def _winpath(path):
    path = os.path.abspath(path)
    if os.name == 'nt':
        return path
    return subprocess.run(['wslpath', '-w', path], capture_output=True, text=True,
                          check=True).stdout.strip()


def _run_ps(script, env_extra=None):
    ps = _powershell()
    enc = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
        if is_wsl():   # forward these variables to the Windows process
            names = ':'.join(env_extra)
            env['WSLENV'] = (env.get('WSLENV', '') + ':' + names).strip(':')
    return subprocess.run([ps, '-NoProfile', '-NonInteractive', '-EncodedCommand', enc],
                          capture_output=True, text=True, env=env, timeout=TIMEOUT)


def word_available():
    if not _powershell():
        return False
    r = _run_ps(_PS_DETECT)
    return r.returncode == 0 and r.stdout.strip().endswith('yes')


def find_soffice():
    p = shutil.which('soffice')
    if p:
        return p
    if os.name == 'nt':
        for c in _SOFFICE_WINDOWS:
            if os.path.exists(c):
                return c
    return None


def _convert_word(docx, pdf):
    r = _run_ps(_PS_CONVERT, {'SN_DOCX': _winpath(docx), 'SN_PDF': _winpath(pdf)})
    if r.returncode != 0 or not os.path.exists(pdf):
        raise RuntimeError('Word PDF conversion failed: %s'
                           % (r.stderr or r.stdout).strip()[:400])


def _convert_soffice(soffice, docx, outdir, pdf):
    r = subprocess.run([soffice, '--headless', '--convert-to', 'pdf', '--outdir', outdir,
                        docx], capture_output=True, timeout=TIMEOUT)
    if not os.path.exists(pdf):
        raise RuntimeError('LibreOffice PDF conversion failed: %s'
                           % r.stderr.decode(errors='replace')[:400])


def convert(docx, outdir):
    """Convert docx into outdir. Returns (pdf_path, engine). Raises RuntimeError."""
    os.makedirs(outdir, exist_ok=True)
    pdf = os.path.join(os.path.abspath(outdir),
                       os.path.splitext(os.path.basename(docx))[0] + '.pdf')
    if word_available():
        _convert_word(docx, pdf)
        return pdf, 'Microsoft Word'
    soffice = find_soffice()
    if soffice:
        _convert_soffice(soffice, docx, outdir, pdf)
        return pdf, 'LibreOffice'
    raise RuntimeError('no PDF engine: neither Microsoft Word nor LibreOffice (soffice) '
                       'is installed')


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('docx')
    ap.add_argument('--outdir', default='.')
    a = ap.parse_args()
    pdf, engine = convert(a.docx, a.outdir)
    print('%s -> %s (%s)' % (a.docx, pdf, engine))


if __name__ == '__main__':
    main()
