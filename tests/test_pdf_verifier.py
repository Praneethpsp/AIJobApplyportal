import io
import pytest
from pypdf import PdfWriter
from app.pdf_verifier import audit_pdf


def create_sample_pdf_bytes(text_lines: list[str]) -> bytes:
    """Helper to synthesize a test PDF in-memory using pypdf"""
    writer = PdfWriter()
    # Add a blank page with annotations or text
    page = writer.add_blank_page(width=612, height=792)
    
    # We can write text onto the page or test using a minimal valid PDF
    # In pypdf, creating text requires drawing or extracting; let's create a stream
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_audit_pdf_on_empty_or_sparse_pdf():
    pdf_bytes = create_sample_pdf_bytes([])
    report = audit_pdf(pdf_bytes, candidate={"email": "alex@example.com", "phone": "9876543210"})

    assert "score" in report
    assert report["score"] < 60  # Fails extractable text layer check
    assert "checklist" in report
    assert any(item["rule"] == "Extractable Text Layer" and item["status"] == "FAIL" for item in report["checklist"])


def test_audit_pdf_with_text():
    from reportlab.pdfgen import canvas
    
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 750, "Alex Developer")
    c.drawString(100, 730, "Email: alex.developer@example.com")
    c.drawString(100, 710, "Phone: +91 98765 43210")
    c.drawString(100, 690, "Summary: Experienced Python and Java backend software engineer with 5 years experience.")
    c.drawString(100, 670, "Skills: Python, FastAPI, Docker, PostgreSQL, AWS, Microservices Architecture.")
    c.drawString(100, 650, "Experience: Led backend services development at CloudCorp from Jan 2021 to Present.")
    c.drawString(100, 630, "Education: B.Tech Computer Science, 2017 - 2021.")
    # Add filler text to exceed 300 characters
    c.drawString(100, 600, "Designed and deployed resilient event-driven systems processing 10 million transactions daily.")
    c.drawString(100, 580, "Optimized database queries and automated CI/CD pipelines using GitHub Actions and Kubernetes.")
    c.save()
    
    pdf_bytes = buf.getvalue()
    candidate = {"name": "Alex Developer", "email": "alex.developer@example.com", "phone": "9876543210"}
    
    report = audit_pdf(pdf_bytes, candidate=candidate)
    
    assert report["score"] >= 80
    assert report["page_count"] == 1
    assert report["character_count"] > 300
    
    rules = {item["rule"]: item["status"] for item in report["checklist"]}
    assert rules.get("Extractable Text Layer") == "PASS"
    assert rules.get("Font Encoding & Glyph Integrity") == "PASS"
    assert rules.get("Literal Email Extraction") == "PASS"
    assert rules.get("Date Range ASCII Hyphens") == "PASS"
