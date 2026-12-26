"""Exports a .docx to PDF with Microsoft Word (COM) and rasterises the pages for inspection.

Run:  python render.py <file.docx> [out_dir_for_pngs]
"""
import os
import subprocess
import sys

import pymupdf as fitz

docx = os.path.abspath(sys.argv[1])
pdf = os.path.splitext(docx)[0] + ".pdf"
png_dir = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else None

ps = f"""
$w = New-Object -ComObject Word.Application
$w.Visible = $false
try {{
  $d = $w.Documents.Open('{docx}', $false, $true)
  $d.ExportAsFixedFormat('{pdf}', 17)
  $pages = $d.ComputeStatistics(2)
  $words = $d.ComputeStatistics(0)
  $d.Close($false)
  Write-Output "pages=$pages words=$words"
}} finally {{ $w.Quit() }}
"""
out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
print(out.stdout.strip() or out.stderr.strip())

doc = fitz.open(pdf)
print(f"pdf pages={doc.page_count} size={doc[0].rect.width:.0f}x{doc[0].rect.height:.0f}pt")
fonts = sorted({f[3] for p in doc for f in p.get_fonts()})
print("fonts:", ", ".join(fonts))
if png_dir:
    os.makedirs(png_dir, exist_ok=True)
    for i, page in enumerate(doc):
        page.get_pixmap(dpi=110).save(os.path.join(png_dir, f"page-{i + 1}.png"))
    print("pngs in", png_dir)
