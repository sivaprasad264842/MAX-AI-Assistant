"""Render MAX's README.md into a printable setup-guide PDF (headings, lists, tables, command blocks).

Rebuild after editing the README (reportlab isn't a MAX dependency; use any Python with it installed):
    python -m pip install reportlab
    python setup\\make_guide_pdf.py README.md docs\\MAX-Setup-Guide.pdf
"""
import re
import sys
import time
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (ListFlowable, ListItem, Paragraph, Preformatted, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

src, out = Path(sys.argv[1]), Path(sys.argv[2])
F = "C:/Windows/Fonts/"
pdfmetrics.registerFont(TTFont("UI", F + "segoeui.ttf"))
pdfmetrics.registerFont(TTFont("UIB", F + "segoeuib.ttf"))
pdfmetrics.registerFont(TTFont("Mono", F + "consola.ttf"))
pdfmetrics.registerFontFamily("UI", normal="UI", bold="UIB", italic="UI", boldItalic="UIB")

INK, MUTED, ACCENT, RULE, CODEBG = (colors.HexColor(c) for c in ("#1d1d1f", "#5f6368", "#2f5fd0", "#d9dce1", "#f3f4f6"))
body = ParagraphStyle("body", fontName="UI", fontSize=10.5, leading=15.5, textColor=INK, alignment=TA_LEFT,
                      spaceAfter=6)
h1 = ParagraphStyle("h1", parent=body, fontName="UIB", fontSize=24, leading=29, spaceAfter=6)
h2 = ParagraphStyle("h2", parent=body, fontName="UIB", fontSize=15, leading=20, spaceBefore=14, spaceAfter=6,
                    textColor=INK)
cell = ParagraphStyle("cell", parent=body, fontSize=9.5, leading=13, spaceAfter=0)
cellb = ParagraphStyle("cellb", parent=cell, fontName="UIB")
code = ParagraphStyle("code", fontName="Mono", fontSize=9, leading=12.5, textColor=INK)
small = ParagraphStyle("small", parent=body, fontSize=9, textColor=MUTED)


def inline(s: str) -> str:
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = re.sub(r"`([^`]+)`", r'<font face="Mono" size="9" backColor="#f3f4f6">\1</font>', s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*([^*\s][^*]*?)\*(?![\w*])", r"<i>\1</i>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", rf'<link href="\2" color="{ACCENT.hexval()[2:] and "#2f5fd0"}">\1</link>', s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<font face="Mono" size="9">\2</font> in the MAX folder', s)  # local doc links
    return s


def code_block(lines):
    t = Table([[Preformatted("\n".join(lines), code)]], colWidths=[170 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), CODEBG), ("BOX", (0, 0), (-1, -1), 0.5, RULE),
                           ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                           ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return t


def table(rows):
    data = [[Paragraph(inline(c), cellb if i == 0 else cell) for c in r] for i, r in enumerate(rows)]
    n = len(rows[0])
    widths = [170 * mm / n] * n if n != 2 else [80 * mm, 90 * mm]
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 0.8, INK), ("LINEBELOW", (0, 1), (-1, -1), 0.3, RULE),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("LEFTPADDING", (0, 0), (-1, -1), 3)]))
    return t


def bullets(items, ordered):
    return ListFlowable([ListItem(Paragraph(inline(t), body), leftIndent=14) for t in items],
                        bulletType="1" if ordered else "bullet", start="1" if ordered else None,
                        bulletFontName="UI", bulletFontSize=10, leftIndent=14, bulletColor=MUTED)


lines = src.read_text(encoding="utf-8").splitlines()
story, i = [], 0
para: list[str] = []


def flush():
    global para
    if para:
        story.append(Paragraph(inline(" ".join(x.strip() for x in para)), body))
        para = []


while i < len(lines):
    ln = lines[i]
    s = ln.strip()
    if s.startswith("```"):
        flush()
        j = i + 1
        block = []
        while j < len(lines) and not lines[j].strip().startswith("```"):
            block.append(lines[j].rstrip())
            j += 1
        # strip common indent (fences inside list items are indented)
        ind = min((len(b) - len(b.lstrip()) for b in block if b.strip()), default=0)
        story.append(code_block([b[ind:] for b in block]))
        story.append(Spacer(1, 6))
        i = j + 1
        continue
    if s.startswith("# "):
        flush()
        story += [Paragraph(inline(s[2:]), h1),
                  Paragraph(f"Setup and run guide · generated from README.md on {time.strftime('%d %B %Y')}", small),
                  Spacer(1, 4)]
    elif s.startswith("## "):
        flush()
        story.append(Paragraph(inline(s[3:]), h2))
    elif s == "---":
        flush()
    elif s.startswith("|"):
        flush()
        rows = []
        while i < len(lines) and lines[i].strip().startswith("|"):
            r = [c.strip() for c in lines[i].strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in r):
                rows.append(r)
            i += 1
        story += [table(rows), Spacer(1, 8)]
        continue
    elif re.match(r"^(\d+\.|-)\s", s):
        flush()
        ordered = s[0].isdigit()
        items = []
        while i < len(lines):
            t = lines[i].strip()
            m = re.match(r"^(\d+\.|-)\s+(.*)$", t)
            if m and m.group(1)[0].isdigit() == ordered:
                items.append(m.group(2))
                i += 1
            elif t and not t.startswith("```") and items and lines[i].startswith("  "):
                items[-1] += " " + t
                i += 1
            else:
                break
        story.append(bullets(items, ordered))
        story.append(Spacer(1, 4))
        continue
    elif not s:
        flush()
    else:
        para.append(s)
    i += 1
flush()


def footer(c, doc):
    c.saveState()
    c.setFont("UI", 8)
    c.setFillColor(MUTED)
    c.drawString(20 * mm, 12 * mm, "MAX · private AI assistant for Windows")
    c.drawRightString(190 * mm, 12 * mm, f"Page {doc.page}")
    c.restoreState()


doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                        bottomMargin=20 * mm, title="MAX setup and run guide", author="MAX",
                        subject="How to install, run and use MAX on Windows")
doc.build(story, onFirstPage=footer, onLaterPages=footer)
print(out)
