import io
from docx import Document
from app.parsing import extract_document_text, build_candidate_profile


def test_docx_parsing_and_profile_extraction():
    doc = Document()
    doc.add_heading("Sarah Connor", level=1)
    doc.add_paragraph("sarah@skynet.com | 555-019-2834 | linkedin.com/in/sarah-connor")
    doc.add_paragraph("Total experience: 5 years in backend software engineering.")
    doc.add_paragraph("Skills: Python, FastAPI, Docker, PostgreSQL, AWS")
    doc.add_paragraph("Python - 5 years, Docker - 3 years, AWS - 2 years.")
    
    doc.add_heading("Education", level=2)
    doc.add_paragraph("Bachelor of Science in Computer Science, 2019")
    
    doc.add_heading("Key Projects", level=2)
    doc.add_paragraph("Cloud Ingestion Engine - Built with Python and FastAPI")
    doc.add_paragraph("- Designed streaming ingestion pipelines with Redis.")
    
    buf = io.BytesIO()
    doc.save(buf)
    docx_bytes = buf.getvalue()
    
    text = extract_document_text("sarah_resume.docx", docx_bytes)
    assert "Sarah Connor" in text
    assert "FastAPI" in text
    
    profile = build_candidate_profile(text)
    assert profile["name"] == "Sarah Connor"
    assert profile["email"] == "sarah@skynet.com"
    assert profile["total_experience"] == 5.0
    assert "python" in profile["skills"]
    assert "fastapi" in profile["skills"]
    assert "docker" in profile["skills"]
    assert profile["skill_experience"]["python"] == 5.0
    assert len(profile["education"]) >= 1


def test_docx_extracts_header_and_table_content():
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "Priya Sharma | +91 98765 43210 | priya@example.com"
    doc.add_heading("Summary", level=1)
    doc.add_paragraph("Backend engineer with 4.5 years in Java and Spring Boot.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Skills"
    table.cell(0, 1).text = "Java, Spring Boot, Kafka, Kubernetes"
    table.cell(1, 0).text = "Education"
    table.cell(1, 1).text = "IIT Madras 2018 - 2022"

    buf = io.BytesIO()
    doc.save(buf)
    text = extract_document_text("priya_resume.docx", buf.getvalue())
    profile = build_candidate_profile(text)
    assert profile["phone"] == "+91 98765 43210"
    assert profile["email"] == "priya@example.com"
    assert profile["total_experience"] == 4.5
    assert {"java", "spring boot", "kafka", "kubernetes"}.issubset(profile["skills"])


def test_update_candidate_persists_new_source_text(tmp_path, monkeypatch):
    from app.database import init_db, create_candidate, update_candidate, get_candidate

    monkeypatch.setenv("JOB_AGENT_DB", str(tmp_path / "test_update_source.db"))
    init_db()
    cid = create_candidate({
        "name": "Alice",
        "email": "alice@example.com",
        "total_experience": 3.0,
        "skills": ["java"],
        "source_text": "OLD RESUME TEXT",
    })
    update_candidate({
        "total_experience": 4.5,
        "source_text": "NEW RESUME TEXT WITH 4.5 YEARS",
    }, candidate_id=cid)
    updated = get_candidate(cid)
    assert updated["total_experience"] == 4.5
    assert updated["source_text"] == "NEW RESUME TEXT WITH 4.5 YEARS"


def test_pdf_extraction_handles_font_gap_spacing():
    from reportlab.pdfgen import canvas
    from app.parsing import extract_document_text, build_candidate_profile

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica", 10)
    w1 = c.stringWidth("Senior engineer with", "Helvetica", 10) + 2.2
    c.drawString(50, 750, "Senior engineer with")
    c.setFont("Helvetica-Bold", 10)
    w2 = c.stringWidth("4.5 years", "Helvetica-Bold", 10) + 2.2
    c.drawString(50 + w1, 750, "4.5 years")
    c.setFont("Helvetica", 10)
    c.drawString(50 + w1 + w2, 750, "in Java 17 and Spring Boot 3")
    c.drawString(50, 730, "Education")
    c.drawString(50, 715, "VIT Vellore 2018 - 2022")
    c.drawString(50, 700, "B.Tech in Information Technology")
    c.save()

    text = extract_document_text("resume.pdf", buf.getvalue())
    profile = build_candidate_profile(text)
    assert profile["total_experience"] == 4.5
    assert "java" in profile["skills"]
