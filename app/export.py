from __future__ import annotations

import html
import io
import re
from typing import Any
from docx import Document

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer


def export_markdown_to_docx(text: str) -> bytes:
    """Convert formatted text/markdown into a clean Word DOCX binary."""
    doc = Document()
    for line in text.splitlines():
        line_clean = line.strip()
        if not line_clean:
            doc.add_paragraph()
            continue
        if line_clean.startswith("# "):
            doc.add_heading(line_clean[2:], level=1)
        elif line_clean.startswith("## "):
            doc.add_heading(line_clean[3:], level=2)
        elif line_clean.startswith("### "):
            doc.add_heading(line_clean[4:], level=3)
        elif line_clean.startswith(("- ", "* ", "• ")):
            doc.add_paragraph(line_clean[2:], style="List Bullet")
        else:
            doc.add_paragraph(line_clean)
            
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def export_markdown_to_pdf(text: str) -> bytes:
    """Convert formatted text/markdown into a high-quality PDF document."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
    )
    styles = getSampleStyleSheet()

    # Custom styles
    title_style = ParagraphStyle(
        "ResumeTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=6,
    )
    h2_style = ParagraphStyle(
        "ResumeH2",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#1e40af"),
        spaceBefore=10,
        spaceAfter=4,
    )
    h3_style = ParagraphStyle(
        "ResumeH3",
        parent=styles["Heading3"],
        fontName="Helvetica-Bold",
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#334155"),
        spaceBefore=6,
        spaceAfter=2,
    )
    body_style = ParagraphStyle(
        "ResumeBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        leading=13.5,
        textColor=colors.HexColor("#1e293b"),
        spaceAfter=3,
    )
    bullet_style = ParagraphStyle(
        "ResumeBullet",
        parent=body_style,
        leftIndent=14,
        bulletIndent=4,
        spaceAfter=2,
    )

    story = []
    for line in text.splitlines():
        line_clean = line.strip()
        if not line_clean:
            story.append(Spacer(1, 4))
            continue

        # Convert markdown bold to <b>...</b>
        escaped = html.escape(line_clean)
        escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)

        if line_clean.startswith("# "):
            raw_title = html.escape(line_clean[2:])
            story.append(Paragraph(raw_title, title_style))
        elif line_clean.startswith("## "):
            raw_h2 = html.escape(line_clean[3:])
            story.append(Paragraph(raw_h2, h2_style))
        elif line_clean.startswith("### "):
            raw_h3 = html.escape(line_clean[4:])
            story.append(Paragraph(raw_h3, h3_style))
        elif line_clean.startswith(("- ", "* ", "• ")):
            bullet_text = re.sub(r"^[-*•]\s*", "", escaped)
            story.append(Paragraph(f"&bull; {bullet_text}", bullet_style))
        else:
            story.append(Paragraph(escaped, body_style))

    doc.build(story)
    return buf.getvalue()

