from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

from pypdf import PdfReader


def audit_pdf(
    pdf_source: bytes | str | Path,
    candidate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Audits a generated or uploaded resume PDF for ATS parseability, embedded text layer
    integrity, font corruption, literal contact information, and date format compliance.
    """
    if isinstance(pdf_source, (str, Path)):
        reader = PdfReader(str(pdf_source))
    elif isinstance(pdf_source, bytes):
        reader = PdfReader(io.BytesIO(pdf_source))
    else:
        raise ValueError("pdf_source must be file path or bytes")

    num_pages = len(reader.pages)
    page_texts: list[str] = []
    
    for idx, page in enumerate(reader.pages, start=1):
        try:
            txt = page.extract_text() or ""
            page_texts.append(txt)
        except Exception as e:
            page_texts.append("")

    full_text = "\n".join(page_texts)
    total_chars = len(full_text)
    total_words = len(full_text.split())

    checklist: list[dict[str, str]] = []
    score = 100

    # 1. Text Layer Extractability
    if total_chars < 50:
        checklist.append({
            "rule": "Extractable Text Layer",
            "status": "FAIL",
            "message": "Fewer than 50 characters extracted. Document may be a flat image or rasterized scan, invisible to ATS.",
        })
        score -= 40
    elif total_chars < 300:
        checklist.append({
            "rule": "Extractable Text Layer",
            "status": "WARN",
            "message": f"Only {total_chars} characters extracted. Resume content appears sparse.",
        })
        score -= 15
    else:
        checklist.append({
            "rule": "Extractable Text Layer",
            "status": "PASS",
            "message": f"Clean text layer verified ({total_chars} characters, {total_words} words across {num_pages} page(s)).",
        })

    # 2. Font Encoding & CID Corruption
    cid_matches = re.findall(r"\(cid:\d+\)", full_text)
    replacement_chars = full_text.count("\ufffd")
    
    if cid_matches or replacement_chars > 0:
        checklist.append({
            "rule": "Font Encoding & Glyph Integrity",
            "status": "FAIL",
            "message": f"Detected font corruption ({len(cid_matches)} CID glyph errors, {replacement_chars} replacement characters).",
        })
        score -= 25
    else:
        checklist.append({
            "rule": "Font Encoding & Glyph Integrity",
            "status": "PASS",
            "message": "No CID font corruption or replacement glyphs detected.",
        })

    # 3. Literal Contact Information Check
    cand_email = (candidate.get("email") or "").strip().lower() if candidate else ""
    cand_phone = (candidate.get("phone") or "").strip() if candidate else ""
    
    email_found = bool(re.search(r"[\w\.-]+@[\w\.-]+\.\w+", full_text))
    phone_found = bool(re.search(r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}", full_text))

    if cand_email:
        if cand_email in full_text.lower():
            checklist.append({
                "rule": "Literal Email Extraction",
                "status": "PASS",
                "message": f"Candidate email '{cand_email}' is extractable as literal text.",
            })
        else:
            checklist.append({
                "rule": "Literal Email Extraction",
                "status": "FAIL",
                "message": f"Candidate email '{cand_email}' was not found in the extracted text layer.",
            })
            score -= 15
    elif email_found:
        checklist.append({
            "rule": "Literal Email Extraction",
            "status": "PASS",
            "message": "Valid email address pattern found in text layer.",
        })
    else:
        checklist.append({
            "rule": "Literal Email Extraction",
            "status": "WARN",
            "message": "No extractable email address found in the text layer.",
        })
        score -= 10

    if cand_phone:
        clean_phone_digits = re.sub(r"\D", "", cand_phone)
        full_digits = re.sub(r"\D", "", full_text)
        if clean_phone_digits and clean_phone_digits in full_digits:
            checklist.append({
                "rule": "Literal Phone Extraction",
                "status": "PASS",
                "message": "Phone number is extractable as literal text.",
            })
        else:
            checklist.append({
                "rule": "Literal Phone Extraction",
                "status": "WARN",
                "message": "Phone number digits not clearly identified in extracted text.",
            })
            score -= 5
    elif phone_found:
        checklist.append({
            "rule": "Literal Phone Extraction",
            "status": "PASS",
            "message": "Phone number pattern found in text layer.",
        })

    # 4. ASCII Date-Range Hyphens Check
    # Workday and Taleo drop dates joined by Unicode en-dash (\u2013 or \u2014)
    unicode_dashes = re.findall(r"\d{4}\s*[\u2013\u2014]\s*(?:\d{4}|present|current)", full_text, re.IGNORECASE)
    if unicode_dashes:
        checklist.append({
            "rule": "Date Range ASCII Hyphens",
            "status": "WARN",
            "message": f"Found {len(unicode_dashes)} date range(s) using Unicode en-dash (e.g., '{unicode_dashes[0]}'). Workday/Taleo ATS parsers may drop these dates; use standard ASCII '-' instead.",
        })
        score -= 10
    else:
        checklist.append({
            "rule": "Date Range ASCII Hyphens",
            "status": "PASS",
            "message": "Date ranges use standard ASCII hyphens.",
        })

    # 5. Page Count Standard
    if num_pages <= 2:
        checklist.append({
            "rule": "Page Count Standard",
            "status": "PASS",
            "message": f"Optimal page count ({num_pages} page(s)).",
        })
    else:
        checklist.append({
            "rule": "Page Count Standard",
            "status": "WARN",
            "message": f"Resume is {num_pages} pages long. Aim for 1 to 2 pages to prevent recruiter fatigue and ATS truncation.",
        })
        score -= 10

    score = max(0, min(100, score))

    verdict = "ATS Ready" if score >= 85 else ("Acceptable with Warnings" if score >= 70 else "High Risk of Rejection")

    return {
        "score": score,
        "verdict": verdict,
        "num_pages": num_pages,
        "page_count": num_pages,
        "total_chars": total_chars,
        "character_count": total_chars,
        "total_words": total_words,
        "checklist": checklist,
        "extracted_sample": full_text[:800] + ("..." if len(full_text) > 800 else ""),
        "extracted_text": full_text,
    }
