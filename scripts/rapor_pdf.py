"""README.md dosyasını docs/rapor.pdf olarak basar (Chrome veya Edge gerekir)."""
import shutil
import subprocess
import tempfile
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
CSS = """@page{size:A4;margin:17mm 16mm}body{font:10.2pt/1.45 "Segoe UI",sans-serif;color:#14213d}
h1{font-size:20pt}h2{font-size:14pt;margin-top:18pt;border-bottom:1px solid #d9dfea}h3{font-size:11.5pt}
h1,h2,h3{break-after:avoid}table{border-collapse:collapse;width:100%;font-size:9pt;margin:8pt 0}
td,th{border:1px solid #cfd6e3;padding:3.5pt 6pt;text-align:left}tr,img,pre{break-inside:avoid}
img{max-width:100%;max-height:105mm;display:block;margin:auto}code{font-family:Consolas,monospace}
pre{background:#f4f6fa;padding:8pt;font-size:8.3pt;white-space:pre-wrap}
blockquote{border-left:3px solid #0b6e5f;margin-left:0;padding-left:10pt}"""
CANDIDATES = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              shutil.which("google-chrome"), shutil.which("chromium")]

browser = next(c for c in CANDIDATES if c and Path(c).exists())
body = markdown.markdown((ROOT / "README.md").read_text(encoding="utf-8"), extensions=["tables", "fenced_code", "toc"])
page = ROOT / "rapor.tmp.html"  # görsellerin göreli yolları çalışsın diye kök dizinde
page.write_text(f'<!doctype html><html lang="tr"><meta charset="utf-8"><title>AnketBulut Proje Raporu</title>'
                f"<style>{CSS}</style>{body}", encoding="utf-8")
try:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        subprocess.run([browser, "--headless=new", f"--user-data-dir={profile}", "--no-pdf-header-footer",
                        f"--print-to-pdf={ROOT / 'docs' / 'rapor.pdf'}", page.as_uri()],
                       check=True, capture_output=True, timeout=60)
finally:
    page.unlink()
print("docs/rapor.pdf yazıldı")
