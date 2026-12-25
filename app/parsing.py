from __future__ import annotations

import io
import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

from .skills_dictionary import CURATED_SKILL_ALIASES, SKILL_CATEGORIES_MAP

DEFAULT_SKILL_ALIASES = CURATED_SKILL_ALIASES


@dataclass(frozen=True)
class ExperienceRequirement:
    scope: str
    minimum: float
    maximum: float | None
    raw: str


_DASH_TRANSLATION = str.maketrans({
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2015": "-",
    "\u2212": "-",
    "\u00a0": " ",
    "\u2007": " ",
    "\u202f": " ",
    "\u200b": "",
    "\u200c": "",
    "\u200d": "",
    "\ufeff": "",
})

_GLUE_BEFORE_NUMBER_RE = re.compile(
    r"(?<![a-zA-Z0-9-])"
    r"(with|With|over|Over|nearly|Nearly|almost|Almost|about|About|around|Around|"
    r"has|have|had|having|Having|and|or|of|in|for|by|to|from|at|on|than|"
    r"serving|handling|cutting|raising|reducing|saving|lifting)"
    r"(?=\d+(?:\.\d+|\+|%|\s*(?:years?|yrs?|months?|mos?|yoe)\b))"
)
_DIGIT_BEFORE_UNIT_RE = re.compile(
    r"(?<=\d)(\+?)(?=(?:years?|yrs?|months?|mos?|yoe)(?![a-zA-Z]))",
    re.IGNORECASE,
)
_UNIT_BEFORE_WORD_RE = re.compile(
    r"(?<![a-zA-Z])((?:years?|yrs?|months?|mos?|yoe)'?)"
    r"(?=(?:of|in|with|and|or|for|at|on|as|to|by|from|"
    r"building|designing|developing|leading|delivering|scaling|working|"
    r"managing|creating|architecting|experience|exp)(?:\b|[A-Z]))",
    re.IGNORECASE,
)
_MONTH_YEAR_GLUED_RE = re.compile(
    r"(?<=[a-zA-Z0-9)])"
    r"((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s*(?:19|20)\d{2})"
)
_YEAR_RANGE_GLUED_RE = re.compile(
    r"(?<=[a-zA-Z)])(?=(?:19|20)\d{2}\s*-\s*(?:(?:19|20)\d{2}|present|current|now|ongoing|till\s+date|to\s+date)\b)",
    re.IGNORECASE,
)
_COLON_NO_SPACE_RE = re.compile(
    r"(?<!http)(?<!https)(?<!ftp)(?<!mailto)(?<!file)(?<!tel)"
    r"(?<=[A-Za-z&)])(:)(?=[A-Za-z])"
)
_GLUED_SKILL_PREFIX_RE = re.compile(
    r"(?<![a-zA-Z0-9])(in|on|with|and|or|using|via|from|into|of|by|to|for|at)"
    r"(?=[A-Z][a-zA-Z0-9.+#]+)"
)
_PDF_GLITCH_RE = re.compile(
    r"(?:with|over|has|have|nearly|about|around)\d+(?:\.\d+|\+?)"
    r"|(?:\d\+?|\d\.\d\+?)\s*(?:years?|yrs?)[a-z]{2,}"
    r"|(?<![a-zA-Z0-9])(?:in|on|and|with)[A-Z][a-zA-Z]{2,}"
    r"|(?<=[A-Za-z0-9)])(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\s*(?:19|20)\d{2}"
)


def _normalize_chars(text: str) -> str:
    return text.translate(_DASH_TRANSLATION)


def repair_pdf_spacing(text: str) -> str:
    """
    Restore common dropped spaces produced by PDF extractors (e.g., around bold/styled spans)
    while preserving line breaks and avoiding corruption of URLs, emails, or tech identifiers.
    """
    cleaned = _normalize_chars(text)
    repaired_lines: list[str] = []
    for raw_line in cleaned.splitlines():
        line = _COLON_NO_SPACE_RE.sub(r"\1 ", raw_line)
        line = _GLUE_BEFORE_NUMBER_RE.sub(r"\1 ", line)
        line = _DIGIT_BEFORE_UNIT_RE.sub(r"\1 ", line)
        line = _UNIT_BEFORE_WORD_RE.sub(r"\1 ", line)
        line = _MONTH_YEAR_GLUED_RE.sub(r" \1", line)
        line = _YEAR_RANGE_GLUED_RE.sub(" ", line)
        line = re.sub(r"[ \t]+", " ", line).strip()
        repaired_lines.append(line)
    return "\n".join(repaired_lines)


def _looks_single_column_layout(plain_text: str, layout_text: str) -> bool:
    plain_lines = [ln for ln in plain_text.splitlines() if ln.strip()]
    layout_lines = [ln for ln in layout_text.splitlines() if ln.strip()]
    if not plain_lines or not layout_lines:
        return False
    # Layout mode merges multi-column content side-by-side, shrinking line count sharply.
    if len(layout_lines) < 0.72 * len(plain_lines):
        return False
    # True multi-column pages typically show many lines with 2+ wide interior gaps.
    multi_gap_lines = sum(1 for ln in layout_lines if len(re.findall(r" {6,}", ln.strip())) >= 2)
    if multi_gap_lines / len(layout_lines) > 0.25:
        return False
    return True


def _extract_pdf_page_text(page: Any) -> str:
    plain = page.extract_text() or ""
    if _PDF_GLITCH_RE.search(_normalize_chars(plain)):
        try:
            layout = page.extract_text(extraction_mode="layout") or ""
        except Exception:
            layout = ""
        if layout and _looks_single_column_layout(plain, layout):
            collapsed_layout = "\n".join(
                re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in layout.splitlines()
            )
            if len(collapsed_layout.split()) > len(plain.split()):
                return repair_pdf_spacing(collapsed_layout)
    return repair_pdf_spacing(plain)


def _extract_docx_text(content: bytes) -> str:
    doc = Document(io.BytesIO(content))
    lines: list[str] = []

    # Include non-empty section headers (many resume templates put contact info there)
    seen_header_texts: set[str] = set()
    for section in doc.sections:
        for hdr in (section.header, section.first_page_header):
            if hdr is None:
                continue
            for p in hdr.paragraphs:
                txt = p.text.strip()
                if txt and txt not in seen_header_texts:
                    seen_header_texts.add(txt)
                    lines.append(txt)

    # Walk body children in document order so paragraphs and table cells stay properly ordered
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            txt = Paragraph(child, doc).text.strip()
            if txt:
                lines.append(txt)
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            for row in tbl.rows:
                seen_cells: set[int] = set()
                row_parts: list[str] = []
                for cell in row.cells:
                    tc_id = id(cell._tc)
                    if tc_id in seen_cells:
                        continue
                    seen_cells.add(tc_id)
                    cell_text = " ".join(p.text.strip() for p in cell.paragraphs if p.text.strip())
                    if cell_text:
                        row_parts.append(cell_text)
                if row_parts:
                    lines.append(" | ".join(row_parts))

    return "\n".join(lines)


def normalize_text(text: str) -> str:
    text = _normalize_chars(text).lower()
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def extract_document_text(filename: str, content: bytes) -> str:
    lower = filename.lower()
    if lower.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(content))
        return "\n".join(_extract_pdf_page_text(page) for page in reader.pages)
    if lower.endswith(".docx"):
        return _extract_docx_text(content)
    if lower.endswith((".txt", ".md")):
        return content.decode("utf-8", errors="replace")
    raise ValueError("Unsupported file type. Use PDF, DOCX, TXT, or MD.")


def _has_term(text: str, term: str) -> bool:
    pattern = r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])"
    return bool(re.search(pattern, text, re.IGNORECASE))


def extract_skills(text: str, aliases: OrderedDict[str, list[str]] | None = None) -> list[str]:
    repaired = repair_pdf_spacing(text)
    normalized = normalize_text(repaired)
    # Secondary copy splits lowercase glue prepositions before capitalized tech names (e.g. inJava, andReact.js)
    split_normalized = normalize_text(_GLUED_SKILL_PREFIX_RE.sub(r"\1 ", repaired))
    mapping = aliases or DEFAULT_SKILL_ALIASES
    found: list[str] = []
    for canonical, terms in mapping.items():
        if any(
            _has_term(normalized, term.lower()) or _has_term(split_normalized, term.lower())
            for term in terms
        ):
            found.append(canonical)
    return found


def _parse_year_number(value: str) -> float:
    return float(value.replace(",", "."))


_SECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("summary", re.compile(
        r"^(?:professional\s+summary|executive\s+summary|career\s+summary|experience\s+summary|"
        r"summary|profile|career\s+objective|objective|about\s+me|about|overview)$",
        re.IGNORECASE,
    )),
    ("experience", re.compile(
        r"^(?:work\s+experience|professional\s+experience|relevant\s+experience|"
        r"industry\s+experience|career\s+experience|employment\s+history|employment|"
        r"work\s+history|career\s+history|positions?\s+held|experience)$",
        re.IGNORECASE,
    )),
    ("internship", re.compile(
        r"^(?:internships?|internship\s+experience|industrial\s+training)$",
        re.IGNORECASE,
    )),
    ("education", re.compile(
        r"^(?:education|academic\s+background|academics|academic\s+qualifications?|"
        r"educational\s+qualifications?|education\s+&\s+qualifications?)$",
        re.IGNORECASE,
    )),
    ("projects", re.compile(
        r"^(?:key\s+projects?|selected\s+projects?|personal\s+projects?|academic\s+projects?|"
        r"notable\s+projects?|technical\s+projects?|side\s+projects?|project\s+experience|projects?)$",
        re.IGNORECASE,
    )),
    ("skills", re.compile(
        r"^(?:technical\s+skills?|core\s+skills?|core\s+competencies|skills?\s+(?:&|and)\s+technologies|"
        r"tools?\s+(?:&|and)\s+technologies|technologies|tech\s+stack|key\s+skills?|skills?)$",
        re.IGNORECASE,
    )),
    ("certifications", re.compile(
        r"^(?:licenses?\s+(?:&|and)\s+certifications?|certifications?\s+(?:&|and)\s+licenses?|"
        r"certifications?|certificates?|courses?|training)$",
        re.IGNORECASE,
    )),
    ("awards", re.compile(
        r"^(?:honou?rs?\s+(?:&|and)\s+(?:recognition|awards?)|awards?\s+(?:&|and)\s+(?:honou?rs?|recognition)|"
        r"honou?rs?|awards?|recognition|achievements?|accomplishments?)$",
        re.IGNORECASE,
    )),
    ("other", re.compile(
        r"^(?:publications?|patents?|volunteer(?:ing|\s+experience)?|extracurricular(?:\s+activities)?|"
        r"leadership(?:\s+activities)?|interests?|hobbies|languages?|references?|declaration|"
        r"additional\s+information)$",
        re.IGNORECASE,
    )),
]

_EDU_INDICATORS = (
    "bachelor", "master", "b.tech", "btech", "m.tech", "mtech", "b.s.", "b.sc", "bsc",
    "m.s.", "m.sc", "msc", "b.e.", "m.e.", "b.a.", "m.a.", "bca", "mca", "bba", "mba",
    "b.com", "m.com", "phd", "ph.d", "doctorate", "associate degree", "diploma", "degree",
    "university", "college", "school", "institute", "academy", "polytechnic", "gpa", "cgpa",
    "graduation", "graduated", "coursework", "class of",
)

_EDU_DEGREE_KEYWORDS = (
    "bachelor", "master", "b.tech", "btech", "m.tech", "mtech", "b.s.", "b.sc", "bsc",
    "m.s.", "m.sc", "msc", "b.e.", "m.e.", "b.a.", "m.a.", "bca", "mca", "bba", "mba",
    "b.com", "m.com", "phd", "ph.d", "doctorate", "associate degree", "diploma", "degree",
)

_NON_EMP_CONTEXT_KEYWORDS = (
    "cohort", "archive", "dataset", "fiscal", "records", "award", "honour", "honor",
    "promoted", "gpa", "cgpa", "patent", "publication", "batch ", "class of",
)

_BULLET_PREFIX_RE = re.compile(r"^(?:[-*•▪▸◦·]|\d+[.)])\s+")


def _classify_resume_section(line: str) -> str | None:
    """Return canonical resume section name if `line` is a standalone section header."""
    stripped = line.strip()
    if not stripped or len(stripped) > 48:
        return None
    if stripped.endswith(".") or "|" in stripped or any(ch.isdigit() for ch in stripped):
        return None
    candidate = re.sub(r"^[#*_\-\s]+|[:*_\-\s]+$", "", stripped)
    candidate = re.sub(r"\s+", " ", candidate)
    if not candidate or len(candidate.split()) > 6:
        return None
    for section_name, pattern in _SECTION_PATTERNS:
        if pattern.fullmatch(candidate):
            return section_name
    return None


def _split_resume_sections(text: str) -> list[tuple[str | None, str]]:
    """Return list of (section_name, line) tuples preserving original line order."""
    result: list[tuple[str | None, str]] = []
    current_section: str | None = None
    for raw_line in text.splitlines():
        clean = raw_line.strip()
        if not clean:
            continue
        header = _classify_resume_section(clean)
        if header is not None:
            current_section = header
            continue
        result.append((current_section, clean))
    return result


def _is_education_line(line: str) -> bool:
    low = line.lower()
    has_edu = any(w in low for w in _EDU_INDICATORS)
    if not has_edu:
        return False
    # Allow explicit employment-like lines that merely mention a school/degree as context
    # only if they contain clear role titles and no degree/GPA tokens.
    has_role = any(w in low for w in ("engineer", "developer", "architect", "manager", "analyst", "consultant", "sde"))
    has_strong_edu = any(w in low for w in ("university", "college", "institute", "b.tech", "m.tech", "bachelor", "master", "phd", "ph.d", "gpa", "cgpa", "degree", "graduat"))
    if has_role and not has_strong_edu:
        return False
    return True


MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_PRESENT_TOKENS = {"present", "current", "now", "ongoing", "till date", "to date"}


def _normalize_year_token(year_str: str) -> int:
    clean = year_str.strip().lstrip("'’")
    y = int(clean)
    if y < 100:
        return 2000 + y if y <= 50 else 1900 + y
    return y


def _parse_date_endpoint(month_str: str | None, year_str: str, current_year: int | None = None, current_month: int | None = None) -> float:
    """Convert a month/year or 'present' into a fractional year value (e.g. 2021.50 for July 2021)."""
    clean_year = re.sub(r"\s+", " ", year_str.strip().lower())
    if clean_year in _PRESENT_TOKENS:
        if current_year is None or current_month is None:
            now = datetime.now(timezone.utc)
            current_year = now.year if current_year is None else current_year
            current_month = now.month if current_month is None else current_month
        return current_year + (current_month - 1) / 12.0

    y = _normalize_year_token(clean_year)
    m = 1
    if month_str:
        clean_m = month_str.strip().lower().rstrip(".,")
        m = MONTH_MAP.get(clean_m, 1)
        if clean_m.isdigit():
            val = int(clean_m)
            if 1 <= val <= 12:
                m = val
    return y + (m - 1) / 12.0


def calculate_merged_intervals_years(
    intervals: list[tuple[float, float]],
    inclusive_months: bool = False,
) -> float:
    """
    Merge overlapping date intervals and calculate total non-overlapping duration in years.
    Each interval is (start_year_fraction, end_year_fraction).
    When `inclusive_months=True`, treats each endpoint as inclusive of its calendar month
    (e.g., Jul 2022 - Dec 2023 covers 18 months = 1.5 years, and contiguous Dec 2023 -> Jan 2024 merges cleanly).
    """
    if not intervals:
        return 0.0

    month_step = 1.0 / 12.0
    valid_intervals: list[tuple[float, float]] = []
    for s, e in intervals:
        if e < s or (e - s) > 50.0:
            continue
        adj_e = e + month_step if inclusive_months else e
        valid_intervals.append((s, adj_e))

    if not valid_intervals:
        return 0.0

    valid_intervals.sort(key=lambda x: x[0])

    merged: list[tuple[float, float]] = []
    current_start, current_end = valid_intervals[0]
    for s, e in valid_intervals[1:]:
        if s <= current_end + 1e-6:
            current_end = max(current_end, e)
        else:
            merged.append((current_start, current_end))
            current_start, current_end = s, e
    merged.append((current_start, current_end))

    total_years = sum(e - s for s, e in merged)
    return round(total_years, 1)


def _calculate_detailed_intervals_years(intervals: list[tuple[float, float, bool]]) -> float:
    """
    Merge detailed intervals `(start_f, end_f, end_has_month)` without losing calendar months
    on month-precision ranges while keeping year-only ranges exact (e.g., 2020 - 2024 == 4.0 yrs).
    """
    if not intervals:
        return 0.0
    month_step = 1.0 / 12.0
    expanded: list[tuple[float, float]] = []
    for s, e, end_has_month in intervals:
        if e < s or (e - s) > 50.0:
            continue
        expanded.append((s, e + (month_step if end_has_month else 0.0)))
    return calculate_merged_intervals_years(expanded, inclusive_months=False)


_MONTH_NAME_REGEX = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_PRESENT_REGEX = r"(?:present|current|now|ongoing|till\s+date|to\s+date)"
_YEAR_4_REGEX = r"(?:20\d{2}|19\d{2})"
_YEAR_2_APOS_REGEX = r"['’]\d{2}"

_INTERVAL_PATTERNS: list[tuple[re.Pattern[str], bool]] = [
    # Month Year - Month Year / Year / Present e.g. "Jan 2020 - Dec 2023", "Jan '22 - Present"
    (re.compile(
        rf"(?<![a-zA-Z0-9])(?P<m1>{_MONTH_NAME_REGEX})\s*[\.,/]?\s*(?P<y1>{_YEAR_4_REGEX}|{_YEAR_2_APOS_REGEX})\s*(?:-|to|until)\s*"
        rf"(?:(?P<m2>{_MONTH_NAME_REGEX})\s*[\.,/]?\s*)?(?P<y2>{_YEAR_4_REGEX}|{_YEAR_2_APOS_REGEX}|{_PRESENT_REGEX})\b",
        re.IGNORECASE,
    ), True),
    # MM/YYYY - MM/YYYY / Present e.g. "01/2020 - 12/2023", "06/2021 - Present"
    (re.compile(
        rf"\b(?P<m1>0?[1-9]|1[0-2])\s*[/.-]\s*(?P<y1>{_YEAR_4_REGEX})\s*(?:-|to|until)\s*"
        rf"(?:(?P<m2>0?[1-9]|1[0-2])\s*[/.-]\s*)?(?P<y2>{_YEAR_4_REGEX}|{_PRESENT_REGEX})\b",
        re.IGNORECASE,
    ), True),
    # YYYY/MM - YYYY/MM / Present e.g. "2020.01 - 2023.12"
    (re.compile(
        rf"\b(?P<y1>{_YEAR_4_REGEX})\s*[/.-]\s*(?P<m1>0?[1-9]|1[0-2])\s*(?:-|to|until)\s*"
        rf"(?:(?P<y2>{_YEAR_4_REGEX})\s*[/.-]\s*(?P<m2>0?[1-9]|1[0-2])|(?P<y2_word>{_PRESENT_REGEX}))\b",
        re.IGNORECASE,
    ), True),
    # Year - Year / Present e.g. "2020 - 2024", "2021 - Present"
    (re.compile(
        rf"\b(?P<y1>{_YEAR_4_REGEX})\s*(?:-|to|until)\s*(?P<y2>{_YEAR_4_REGEX}|{_PRESENT_REGEX})\b",
        re.IGNORECASE,
    ), False),
]


def _spans_overlap(start: int, end: int, used: list[tuple[int, int]]) -> bool:
    return any(start < ue and end > us for us, ue in used)


def _extract_employment_intervals_detailed(
    text: str,
    current_year: int | None = None,
    current_month: int | None = None,
) -> list[tuple[float, float, bool]]:
    if current_year is None or current_month is None:
        now = datetime.now(timezone.utc)
        current_year = now.year if current_year is None else current_year
        current_month = now.month if current_month is None else current_month

    current_now = current_year + (current_month - 1) / 12.0
    repaired = repair_pdf_spacing(text)
    tagged_lines = _split_resume_sections(repaired)

    has_experience_section = any(sec == "experience" for sec, _ in tagged_lines)
    excluded_sections = {"education", "projects", "certifications", "awards", "skills", "other"}

    candidate_lines: list[str] = []
    if has_experience_section:
        candidate_lines = [ln for sec, ln in tagged_lines if sec == "experience"]
    else:
        has_internship_only = any(sec == "internship" for sec, _ in tagged_lines)
        for sec, ln in tagged_lines:
            if sec in excluded_sections:
                continue
            if sec == "internship" and not has_internship_only:
                continue
            candidate_lines.append(ln)

    intervals: list[tuple[float, float, bool]] = []
    for line_clean in candidate_lines:
        if _is_education_line(line_clean):
            continue
        low = line_clean.lower()
        is_bullet = bool(_BULLET_PREFIX_RE.match(line_clean))
        if is_bullet and any(k in low for k in _NON_EMP_CONTEXT_KEYWORDS):
            continue

        used_spans: list[tuple[int, int]] = []
        for pat, is_month_pat in _INTERVAL_PATTERNS:
            # Skip year-only ranges embedded inside achievement bullets to avoid matching historical datasets/logs
            if not is_month_pat and is_bullet:
                continue
            for match in pat.finditer(line_clean):
                ms, me = match.span()
                if _spans_overlap(ms, me, used_spans):
                    continue
                gd = match.groupdict()
                y1 = gd.get("y1")
                y2 = gd.get("y2") or gd.get("y2_word")
                m1 = gd.get("m1")
                m2 = gd.get("m2")
                if not (y1 and y2):
                    continue
                try:
                    y1_int = _normalize_year_token(y1)
                    if y1_int < 1960 or y1_int > current_year + 1:
                        continue
                    y2_clean = re.sub(r"\s+", " ", y2.strip().lower())
                    is_present = y2_clean in _PRESENT_TOKENS
                    if not is_present:
                        y2_int = _normalize_year_token(y2)
                        if y2_int < 1960 or y2_int > current_year + 5:
                            continue
                    start_f = _parse_date_endpoint(m1, y1, current_year, current_month)
                    end_f = _parse_date_endpoint(m2, y2, current_year, current_month)
                    if start_f > current_now + 1e-6:
                        continue
                    if end_f > current_now:
                        end_f = current_now
                        end_has_month = True
                    else:
                        end_has_month = bool(m2) or is_present
                    if end_f >= start_f:
                        intervals.append((start_f, end_f, end_has_month))
                        used_spans.append((ms, me))
                except Exception:
                    pass
    return intervals


def extract_employment_intervals(text: str, current_year: int | None = None, current_month: int | None = None) -> list[tuple[float, float]]:
    """
    Extract employment date ranges from resume text using section awareness and
    non-overlapping pattern priority. Handles:
    - 'Jan 2020 - Dec 2022', 'Jan \'22 - Present'
    - '03/2021 - Present'
    - '2019 - 2023'
    - 'July 2022 - Current', 'Jul 2022 - till date'
    - '2020.06 - 2024.01'
    Excludes Education, Awards, Projects, Certifications, and other non-employment sections.
    """
    detailed = _extract_employment_intervals_detailed(text, current_year=current_year, current_month=current_month)
    return [(s, e) for s, e, _ in detailed]


_EXP_MODIFIERS = (
    r"(?:(?:total|overall|relevant|combined|professional|industry|work|hands[- ]?on|"
    r"proven|practical|commercial|production|enterprise|technical|software|"
    r"backend|back[- ]?end|frontend|front[- ]?end|full[- ]?stack|fullstack|"
    r"web|application|it|engineering|development|programming|coding|"
    r"direct|prior|applicable|solid|strong)\s+)*"
)

_EXPLICIT_EXP_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ym", re.compile(
        rf"(?<!\d)(\d+)\s*(?:years?|yrs?)\s*(?:and\s+)?(\d+)\s*(?:months?|mos?)\s+(?:of\s+)?{_EXP_MODIFIERS}experience\b",
        re.IGNORECASE,
    )),
    ("ym", re.compile(
        r"(?:total|overall|relevant|combined|professional|work|industry)?\s*experience\s*[:\-]\s*(\d+)\s*(?:years?|yrs?)\s*(?:and\s+)?(\d+)\s*(?:months?|mos?)",
        re.IGNORECASE,
    )),
    ("y", re.compile(
        r"(?:total|overall|relevant|combined|professional|industry|work|hands[- ]?on)\s+experience\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)",
        re.IGNORECASE,
    )),
    ("y", re.compile(
        r"\bexperience\s*[:\-]\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)",
        re.IGNORECASE,
    )),
    ("y", re.compile(
        rf"(?<!\d)(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)'?\s+(?:of\s+)?{_EXP_MODIFIERS}experience\b",
        re.IGNORECASE,
    )),
    ("y", re.compile(
        r"(?<!\d)(\d+(?:\.\d+)?)\s*\+?\s*yoe\b",
        re.IGNORECASE,
    )),
]

_SUMMARY_CONCISE_EXP_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ym", re.compile(
        r"(?:with|over|nearly|about|around|almost|having|bringing|possessing)\s+"
        r"(?:over\s+|nearly\s+|about\s+|around\s+|almost\s+)?"
        r"(\d+)\s*(?:years?|yrs?)\s*(?:and\s+)?(\d+)\s*(?:months?|mos?)\b"
        r"(?!\s*(?:of\s+)?(?:b\.?tech|m\.?tech|b\.?e\.?|b\.?s\.?|m\.?s\.?|bachelor|master|degree|diploma|college|university|school|bond|gap|break))",
        re.IGNORECASE,
    )),
    ("y", re.compile(
        r"(?:with|over|nearly|about|around|almost|having|bringing|possessing)\s+"
        r"(?:over\s+|nearly\s+|about\s+|around\s+|almost\s+)?"
        r"(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b"
        r"(?!\s*(?:of\s+)?(?:b\.?tech|m\.?tech|b\.?e\.?|b\.?s\.?|m\.?s\.?|bachelor|master|degree|diploma|college|university|school|bond|gap|break|ago|old|history|warranty|vesting|cliff))",
        re.IGNORECASE,
    )),
]


def _match_experience_patterns(text: str, patterns: list[tuple[str, re.Pattern[str]]]) -> float | None:
    if not text.strip():
        return None
    normalized = normalize_text(text)
    for kind, pattern in patterns:
        match = pattern.search(normalized)
        if not match:
            continue
        if kind == "ym":
            yrs = _parse_year_number(match.group(1))
            mos = _parse_year_number(match.group(2))
            if mos >= 12:
                continue
            val = round(yrs + mos / 12.0, 1)
        else:
            val = _parse_year_number(match.group(1))
        if 0.0 < val <= 50.0:
            return val
    return None


def extract_total_experience(text: str) -> float:
    repaired = repair_pdf_spacing(text)
    tagged_lines = _split_resume_sections(repaired)

    summary_text = "\n".join(ln for sec, ln in tagged_lines if sec in (None, "summary"))
    non_noise_sections = {"education", "awards", "projects", "certifications", "other"}
    body_text = "\n".join(
        ln for sec, ln in tagged_lines
        if sec not in non_noise_sections and not (sec == "experience" and _BULLET_PREFIX_RE.match(ln))
    )

    # 1. Explicit experience statements in Summary/Header first
    hit = _match_experience_patterns(summary_text, _EXPLICIT_EXP_PATTERNS)
    if hit is not None:
        return hit

    # 2. Concise Summary wording e.g. "Senior backend engineer with 4.5 years in Java 17"
    hit = _match_experience_patterns(summary_text, _SUMMARY_CONCISE_EXP_PATTERNS)
    if hit is not None:
        return hit

    # 3. Explicit experience statements anywhere outside Education/Awards/Projects/Certifications
    hit = _match_experience_patterns(body_text, _EXPLICIT_EXP_PATTERNS)
    if hit is not None:
        return hit

    # 4. Work-experience date intervals (merged, non-overlapping, inclusive end months)
    detailed_intervals = _extract_employment_intervals_detailed(repaired)
    if detailed_intervals:
        calc_exp = _calculate_detailed_intervals_years(detailed_intervals)
        if calc_exp > 0:
            return calc_exp

    return 0.0


def extract_skill_experience(text: str, skills: list[str]) -> dict[str, float]:
    repaired = repair_pdf_spacing(text)
    normalized = normalize_text(repaired)
    split_normalized = normalize_text(_GLUED_SKILL_PREFIX_RE.sub(r"\1 ", repaired))
    search_texts = [normalized] if split_normalized == normalized else [normalized, split_normalized]

    values: dict[str, float] = {}
    for skill in skills:
        aliases = DEFAULT_SKILL_ALIASES.get(skill, [skill])
        for alias in aliases:
            escaped = re.escape(alias.lower())
            patterns = [
                rf"(?<![a-z0-9]){escaped}\s*(?:[:\-]|for)?\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b",
                rf"(?<!\d)(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:(?:hands[- ]?on|relevant|total|overall|work|professional|industry|practical|production)?\s*experience\s+(?:in|with)\s+|in\s+|with\s+)?{escaped}(?![a-z0-9])",
                rf"(?<![a-z0-9]){escaped}\s*(?:[:\-]\s*)?\(\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\s*\)",
            ]
            matched = False
            for st in search_texts:
                for pattern in patterns:
                    match = re.search(pattern, st)
                    if match:
                        val = _parse_year_number(match.group(1))
                        if 0.0 < val <= 50.0:
                            values[skill] = val
                            matched = True
                            break
                if matched:
                    break
            if matched:
                break
    return values


_NON_PORTFOLIO_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "outlook.com",
    "hotmail.com", "live.com", "msn.com", "icloud.com", "me.com", "proton.me",
    "protonmail.com", "mail.com", "aol.com", "zoho.com", "rediffmail.com",
    "example.com", "linkedin.com", "github.com",
}


def _extract_phone(text: str) -> str:
    # Prefer top header/contact lines first, then fall back to full document text
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    search_scopes = ["\n".join(lines[:8]), text]
    phone_re = re.compile(r"(?:\+\d{1,3}[-\s.]?)?(?:\(?\d{2,5}\)?[-\s.]?){1,3}\d{3,5}\b")
    for scope in search_scopes:
        for match in phone_re.finditer(scope):
            raw = match.group(0).strip(" .-,|")
            if re.search(r"(?:19|20)\d{2}\s*-\s*(?:19|20)\d{2}", raw):
                continue
            digits = re.sub(r"\D", "", raw)
            if 10 <= len(digits) <= 15:
                start, end = match.span()
                before = scope[start - 1] if start > 0 else " "
                after = scope[end] if end < len(scope) else " "
                if before.isalnum() or after.isalnum():
                    continue
                return raw
    return ""


def _extract_portfolio_url(text: str) -> str:
    # Mask email addresses first so email domains like gmail.com are never mistaken for portfolios
    masked = re.sub(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", " ", text, flags=re.IGNORECASE)
    # 1. Explicit scheme or www URLs anywhere in the resume
    explicit_pat = re.compile(
        r"(?:https?://|www\.)[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?:/[^\s|,)]*)?",
        re.IGNORECASE,
    )
    for m in explicit_pat.finditer(masked):
        url = m.group(0).rstrip(".,;)|")
        host_match = re.match(r"(?:https?://)?(?:www\.)?([^/\s:]+)", url, re.IGNORECASE)
        host = host_match.group(1).lower() if host_match else ""
        if host and host not in _NON_PORTFOLIO_DOMAINS and not any(host.endswith("." + d) for d in ("linkedin.com", "github.com")):
            return url

    # 2. Bare domain only inside top header/contact lines (first 5 non-empty lines)
    header_text = "\n".join([ln.strip() for ln in masked.splitlines() if ln.strip()][:5])
    bare_pat = re.compile(
        r"(?<![A-Za-z0-9@.-])([a-zA-Z0-9-]+\.(?:dev|io|me|com|net|org|in|co|ai|tech|app|site))(?:/[^\s|,)]*)?",
        re.IGNORECASE,
    )
    for m in bare_pat.finditer(header_text):
        url = m.group(0).rstrip(".,;)|")
        host = m.group(1).lower()
        if host not in _NON_PORTFOLIO_DOMAINS:
            return url
    return ""


def extract_contact_info(text: str) -> dict[str, str]:
    repaired = repair_pdf_spacing(text)
    email_match = re.search(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", repaired, re.IGNORECASE)
    phone = _extract_phone(repaired)
    linkedin_match = re.search(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[a-zA-Z0-9._-]+", repaired, re.IGNORECASE)
    github_match = re.search(r"(?:https?://)?(?:www\.)?github\.com/[a-zA-Z0-9._-]+", repaired, re.IGNORECASE)
    portfolio_url = _extract_portfolio_url(repaired)

    lines = [line.strip() for line in repaired.splitlines() if line.strip()]
    name = ""
    if lines:
        for candidate in lines[:3]:
            cand_clean = candidate.strip("#* ")
            low = cand_clean.lower()
            if (
                len(cand_clean.split()) <= 4
                and not any(ch.isdigit() for ch in cand_clean)
                and "@" not in cand_clean
                and "|" not in cand_clean
                and not any(k in low for k in ("resume", "curriculum", "cv", "http", "www.", "linkedin", "github"))
            ):
                name = cand_clean
                break
        if not name:
            name = lines[0].strip("#* ")

    return {
        "name": name,
        "email": email_match.group(0) if email_match else "",
        "phone": phone,
        "linkedin_url": linkedin_match.group(0).rstrip(".,;)|") if linkedin_match else "",
        "github_url": github_match.group(0).rstrip(".,;)|") if github_match else "",
        "portfolio_url": portfolio_url,
    }


_EDU_YEAR_RANGE_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*-\s*((?:19|20)\d{2}|present|expected)\b", re.IGNORECASE)
_EDU_SINGLE_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")


def _extract_edu_year(line: str) -> str:
    m_rng = _EDU_YEAR_RANGE_RE.search(line)
    if m_rng:
        return f"{m_rng.group(1)} - {m_rng.group(2)}"
    m_yr = _EDU_SINGLE_YEAR_RE.search(line)
    return m_yr.group(1) if m_yr else ""


def extract_education(text: str) -> list[dict[str, str]]:
    repaired = repair_pdf_spacing(text)
    tagged_lines = _split_resume_sections(repaired)
    edu_lines = [ln for sec, ln in tagged_lines if sec == "education"]

    education: list[dict[str, str]] = []
    if edu_lines:
        pending_inst = ""
        pending_year = ""
        for line_clean in edu_lines:
            low = line_clean.lower()
            is_degree = any(k in low for k in _EDU_DEGREE_KEYWORDS)
            year_val = _extract_edu_year(line_clean)
            if is_degree:
                inst = pending_inst
                yr = year_val or pending_year
                # If the degree line itself follows "University ... | B.Tech" or "B.Tech ... - University", keep clean degree
                education.append({
                    "degree": line_clean,
                    "institution": inst,
                    "year": yr,
                })
                pending_inst = ""
                pending_year = ""
            else:
                # Attach trailing year/institution line to the previous entry if it didn't have one yet
                if education and not education[-1]["year"] and year_val and any(k in low for k in ("university", "college", "institute", "school", "academy")):
                    education[-1]["year"] = year_val
                    if not education[-1]["institution"]:
                        education[-1]["institution"] = _EDU_YEAR_RANGE_RE.sub("", _EDU_SINGLE_YEAR_RE.sub("", line_clean)).strip(" ,|-")
                elif education and not education[-1]["institution"] and any(k in low for k in ("university", "college", "institute", "school", "academy")):
                    education[-1]["institution"] = _EDU_YEAR_RANGE_RE.sub("", _EDU_SINGLE_YEAR_RE.sub("", line_clean)).strip(" ,|-")
                    if year_val and not education[-1]["year"]:
                        education[-1]["year"] = year_val
                else:
                    if pending_inst:
                        education.append({
                            "degree": "",
                            "institution": pending_inst,
                            "year": pending_year,
                        })
                    pending_inst = _EDU_YEAR_RANGE_RE.sub("", line_clean).strip(" ,|-") if year_val else line_clean
                    pending_year = year_val
        if pending_inst and not education:
            education.append({
                "degree": "",
                "institution": pending_inst,
                "year": pending_year,
            })
        return education[:5]

    # Fallback when no Education heading exists: scan non-experience/non-summary lines for degree keywords
    for sec, line_clean in tagged_lines:
        if sec in {"experience", "summary", "projects", "awards", "skills"}:
            continue
        if any(k in line_clean.lower() for k in _EDU_DEGREE_KEYWORDS):
            education.append({
                "degree": line_clean,
                "institution": "",
                "year": _extract_edu_year(line_clean),
            })
    return education[:5]


def extract_projects(text: str) -> list[dict[str, Any]]:
    repaired = repair_pdf_spacing(text)
    tagged_lines = _split_resume_sections(repaired)
    project_lines = [ln for sec, ln in tagged_lines if sec == "projects"]

    projects: list[dict[str, Any]] = []
    current_proj: dict[str, Any] | None = None
    for clean in project_lines:
        if clean.startswith(("-", "*", "•", "▪", "▸")):
            if current_proj:
                current_proj["description"] = (current_proj["description"] + " " + clean.lstrip("-*•▪▸ ")).strip()
        else:
            if current_proj:
                projects.append(current_proj)
            proj_skills = extract_skills(clean)
            current_proj = {
                "title": clean,
                "technologies": proj_skills,
                "description": "",
            }
    if current_proj:
        projects.append(current_proj)
    return projects[:10]


def categorize_skills(skills: list[str]) -> dict[str, list[str]]:
    categories: dict[str, list[str]] = {
        "Languages": [],
        "Frameworks": [],
        "Cloud": [],
        "Databases": [],
        "Tools": [],
        "AI/Data": [],
        "Other": [],
    }
    for skill in skills:
        cat = SKILL_CATEGORIES_MAP.get(skill, "Other")
        categories[cat].append(skill)
    return {k: v for k, v in categories.items() if v}


def build_candidate_profile(text: str) -> dict[str, Any]:
    skills = extract_skills(text)
    skill_experience = extract_skill_experience(text, skills)
    contact = extract_contact_info(text)
    total_exp = extract_total_experience(text)
    education = extract_education(text)
    projects = extract_projects(text)
    categorized = categorize_skills(skills)
    
    # Infer basic target roles from skills
    target_roles = []
    if "java" in skills or "spring boot" in skills:
        target_roles.append("Java Developer")
        target_roles.append("Backend Engineer")
    if "python" in skills or "fastapi" in skills or "django" in skills:
        target_roles.append("Backend Engineer")
    if "react" in skills or "typescript" in skills or "javascript" in skills:
        target_roles.append("Frontend Engineer")
        target_roles.append("Full Stack Engineer")
    if not target_roles:
        target_roles = ["Software Engineer"]
    target_roles = list(dict.fromkeys(target_roles))

    return {
        "name": contact["name"],
        "email": contact["email"],
        "phone": contact["phone"],
        "linkedin_url": contact["linkedin_url"],
        "github_url": contact["github_url"],
        "portfolio_url": contact["portfolio_url"],
        "total_experience": total_exp,
        "skills": skills,
        "skill_categories": categorized,
        "skill_experience": skill_experience,
        "education": education,
        "projects": projects,
        "target_roles": sorted(set(target_roles)),
        "target_locations": ["Remote", "Bangalore", "Hyderabad"],
        "preferences": {"work_modes": ["any"], "employment_types": ["full-time"]},
        "source_text": text,
    }


_NON_SKILL_EXP_PREFIXES = {
    "of", "experience", "total", "relevant", "overall", "software", "development",
    "with", "in", "hands-on", "hands", "proven", "industry", "professional",
    "practical", "commercial", "production", "enterprise", "technical", "related",
    "prior", "work", "engineering", "full", "stack", "full-stack", "fullstack",
    "backend", "back-end", "frontend", "front-end", "web", "coding", "programming",
    "strong", "solid", "minimum", "direct", "applicable", "combined",
}

_REQUIRED_HEADING_RE = re.compile(
    r"^(?:#+\s*)?(?:required(?:\s+qualifications?)?|requirements?|minimum\s+qualifications?|"
    r"must\s+have|what\s+you\s+bring|who\s+you\s+are|basic\s+qualifications?|qualifications?)\b",
    re.IGNORECASE,
)
_PREFERRED_HEADING_RE = re.compile(
    r"^(?:#+\s*)?(?:preferred(?:\s+qualifications?)?|nice\s+to\s+have|good\s+to\s+have|"
    r"bonus(?:\s+points?)?|desirable|plus(?:es)?|optional)\b",
    re.IGNORECASE,
)
_OTHER_HEADING_RE = re.compile(
    r"^(?:#+\s*)?(?:responsibilities|what\s+you\s+will\s+do|about\s+(?:us|the\s+(?:role|team|company))|"
    r"benefits|perks|compensation|how\s+to\s+apply)\b",
    re.IGNORECASE,
)

# Noise years that describe company tenure, future horizons, or business history rather than candidate experience.
_NON_CANDIDATE_YEAR_PATTERNS = [
    re.compile(r"\b(?:our\s+(?:company|team|firm|organization)|we\s+have|in\s+business|founded|established|serving|operating\s+for)\b[^.\n]{0,40}\b\d+(?:\.\d+)?\+?\s*(?:years?|yrs?)\b", re.IGNORECASE),
    re.compile(r"\b\d+(?:\.\d+)?\+?\s*(?:years?|yrs?)\s+(?:ago|in\s+business|old|history|warranty|grant|cliff|vesting)\b", re.IGNORECASE),
    re.compile(r"\b(?:within|over\s+the\s+next|next|past)\s+\d+(?:\.\d+)?\s*(?:-|to)?\s*\d*\s*(?:years?|yrs?)\b", re.IGNORECASE),
]


def _strip_non_candidate_years(text: str) -> str:
    cleaned = text
    for pat in _NON_CANDIDATE_YEAR_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    return cleaned


def _split_jd_experience_sections(text: str) -> dict[str, str]:
    """
    Partition JD text into 'required', 'preferred', and 'unclear' buckets
    plus handle inline 'preferred' vs 'required' sentences cleanly (career-ops jd-years pattern).
    """
    required_lines: list[str] = []
    preferred_lines: list[str] = []
    unclear_lines: list[str] = []

    current_bucket = "unclear"
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        heading_candidate = line.rstrip(":").strip()
        if len(heading_candidate) <= 65:
            if _PREFERRED_HEADING_RE.search(heading_candidate):
                current_bucket = "preferred"
                continue
            if _REQUIRED_HEADING_RE.search(heading_candidate):
                current_bucket = "required"
                continue
            if _OTHER_HEADING_RE.search(heading_candidate):
                current_bucket = "unclear"
                continue

        # Sentence-level inspection so inline "Preferred: 8+ years" doesn't override required.
        low = line.lower()
        if ("preferred" in low or "nice to have" in low or "bonus" in low or "a plus" in low) and not any(
            w in low for w in ("required", "minimum", "must have", "at least")
        ):
            preferred_lines.append(line)
        elif current_bucket == "required":
            required_lines.append(line)
        elif current_bucket == "preferred":
            preferred_lines.append(line)
        else:
            unclear_lines.append(line)

    return {
        "required": "\n".join(required_lines),
        "unclear": "\n".join(unclear_lines),
        "preferred": "\n".join(preferred_lines),
    }


_EXP_UNIT_RE = r"(?:years?|yrs?|yr\.?|yoe|y(?![a-z0-9]))"


def _is_valid_exp_bounds(min_v: float, max_v: float | None) -> bool:
    if min_v < 0 or min_v > 35:
        return False
    if max_v is not None and (max_v < min_v or max_v > 40):
        return False
    return True


def format_experience_requirement(req: ExperienceRequirement | None) -> str:
    """Format an ExperienceRequirement into a canonical, lossless human-readable label."""
    if req is None:
        return ""
    if (
        req.minimum == 0
        and req.maximum is not None
        and req.raw
        and re.search(r"(?:less\s+than|under|up\s+to|at\s+most|maximum|<)", req.raw, re.IGNORECASE)
    ):
        base = f"Up to {req.maximum:g} years"
    elif req.maximum is not None:
        if req.minimum == req.maximum:
            base = f"{req.minimum:g} years"
        else:
            base = f"{req.minimum:g}-{req.maximum:g} years"
    else:
        base = f"{req.minimum:g}+ years"
    scope = (req.scope or "total").strip()
    if scope and scope.lower() != "total":
        return f"{base} ({scope})"
    return base


def parse_json_ld_experience(exp_reqs: Any) -> str:
    """Parse Schema.org JobPosting.experienceRequirements (including monthsOfExperience)."""
    if exp_reqs is None:
        return ""
    if isinstance(exp_reqs, str):
        req = extract_experience_requirement(exp_reqs)
        return format_experience_requirement(req)
    if isinstance(exp_reqs, list):
        for item in exp_reqs:
            parsed = parse_json_ld_experience(item)
            if parsed:
                return parsed
        return ""
    if isinstance(exp_reqs, dict):
        months = exp_reqs.get("monthsOfExperience")
        if months is not None:
            try:
                m_val = float(months)
                if m_val > 0:
                    years = round(m_val / 12.0, 1)
                    if _is_valid_exp_bounds(years, None):
                        return f"{years:g}+ years"
            except (TypeError, ValueError):
                pass
        min_m = exp_reqs.get("minMonthsOfExperience")
        max_m = exp_reqs.get("maxMonthsOfExperience")
        if min_m is not None:
            try:
                lo = round(float(min_m) / 12.0, 1)
                hi = round(float(max_m) / 12.0, 1) if max_m is not None else None
                if _is_valid_exp_bounds(lo, hi):
                    return format_experience_requirement(
                        ExperienceRequirement(scope="total", minimum=lo, maximum=hi, raw="json_ld")
                    )
            except (TypeError, ValueError):
                pass
        desc = exp_reqs.get("description") or exp_reqs.get("value")
        if isinstance(desc, str) and desc.strip():
            req = extract_experience_requirement(desc)
            return format_experience_requirement(req)
    return ""


def _extract_from_segment(segment_text: str) -> ExperienceRequirement | None:
    if not segment_text or not segment_text.strip():
        return None

    normalized = normalize_text(_strip_non_candidate_years(segment_text))
    known_skills = set(DEFAULT_SKILL_ALIASES.keys()) | {t.lower() for terms in DEFAULT_SKILL_ALIASES.values() for t in terms}

    # Degree substitute / OR-chain handling: choose lowest explicit alternative floor on total experience.
    # e.g. "Bachelor's with 5+ years OR Master's with 3+ years of experience"
    if re.search(r"\b(?:bachelor|master|phd|degree|equivalent)\b", normalized) and " or " in normalized:
        or_mins: list[tuple[float, float | None, str]] = []
        for clause in re.split(r"\bor\b", normalized):
            m_rng = re.search(rf"(?<!\d)(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*{_EXP_UNIT_RE}\b", clause)
            if m_rng:
                lo, hi = _parse_year_number(m_rng.group(1)), _parse_year_number(m_rng.group(2))
                if _is_valid_exp_bounds(lo, hi):
                    or_mins.append((lo, hi, m_rng.group(0)))
                continue
            m_plus = re.search(rf"(?<!\d)(\d+(?:\.\d+)?)\s*\+?\s*{_EXP_UNIT_RE}\b", clause)
            if m_plus and any(k in clause for k in ("experience", "bachelor", "master", "phd", "degree", "equivalent")):
                lo = _parse_year_number(m_plus.group(1))
                if _is_valid_exp_bounds(lo, None):
                    or_mins.append((lo, None, m_plus.group(0)))
        if len(or_mins) >= 2:
            best = min(or_mins, key=lambda x: x[0])
            return ExperienceRequirement(scope="total", minimum=best[0], maximum=best[1], raw=best[2])

    # 1. Explicit skill-specific phrase, e.g. "2-4 years of Spring Boot experience"
    for skill_specific in re.finditer(
        rf"(?P<min>\d+(?:\.\d+)?)\s*(?:-|to)\s*(?P<max>\d+(?:\.\d+)?)\s*{_EXP_UNIT_RE}\s+(?:of\s+)?(?P<skill>[a-z0-9.+#][a-z0-9.+# -]{{1,30}}?)\s+experience",
        normalized,
    ):
        skill_scope = skill_specific.group("skill").strip()
        lo, hi = _parse_year_number(skill_specific.group("min")), _parse_year_number(skill_specific.group("max"))
        if _is_valid_exp_bounds(lo, hi) and " and " not in skill_scope and skill_scope not in _NON_SKILL_EXP_PREFIXES:
            return ExperienceRequirement(scope=skill_scope, minimum=lo, maximum=hi, raw=skill_specific.group(0))

    for skill_specific_plus in re.finditer(
        rf"(?P<min>\d+(?:\.\d+)?)\s*\+\s*{_EXP_UNIT_RE}\s+(?:of\s+)?(?P<skill>[a-z0-9.+#][a-z0-9.+# -]{{1,30}}?)\s+experience",
        normalized,
    ):
        skill_scope = skill_specific_plus.group("skill").strip()
        lo = _parse_year_number(skill_specific_plus.group("min"))
        if _is_valid_exp_bounds(lo, None) and " and " not in skill_scope and skill_scope not in _NON_SKILL_EXP_PREFIXES:
            return ExperienceRequirement(scope=skill_scope, minimum=lo, maximum=None, raw=skill_specific_plus.group(0))

    # Skill name first: e.g. "AWS, 2+ years" or "Spring Boot: 2-4 years"
    for skill_first in re.finditer(
        rf"(?P<skill>[a-z0-9.+#][a-z0-9.+# -]{{1,20}}?)\s*[:\-,]\s*(?P<min>\d+(?:\.\d+)?)\s*(?:-|to)\s*(?P<max>\d+(?:\.\d+)?)\s*{_EXP_UNIT_RE}",
        normalized,
    ):
        cand_skill = skill_first.group("skill").strip()
        lo, hi = _parse_year_number(skill_first.group("min")), _parse_year_number(skill_first.group("max"))
        if _is_valid_exp_bounds(lo, hi) and cand_skill in known_skills:
            return ExperienceRequirement(scope=cand_skill, minimum=lo, maximum=hi, raw=skill_first.group(0))

    for skill_first_plus in re.finditer(
        rf"(?P<skill>[a-z0-9.+#][a-z0-9.+# -]{{1,20}}?)\s*[:\-,]\s*(?P<min>\d+(?:\.\d+)?)\s*\+\s*{_EXP_UNIT_RE}",
        normalized,
    ):
        cand_skill = skill_first_plus.group("skill").strip()
        lo = _parse_year_number(skill_first_plus.group("min"))
        if _is_valid_exp_bounds(lo, None) and cand_skill in known_skills:
            return ExperienceRequirement(scope=cand_skill, minimum=lo, maximum=None, raw=skill_first_plus.group(0))

    # 2. Total Experience Ranges e.g. "3-5 years experience", "8-12y", "8 to 12 yrs"
    for ranged in re.finditer(
        rf"(?<!\d)(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*{_EXP_UNIT_RE}\s*(?:of\s+)?(?:(?:total|relevant|overall|industry|work|hands-on|proven|practical|professional|software|engineering|technical)\s+)*experience",
        normalized,
    ):
        lo, hi = _parse_year_number(ranged.group(1)), _parse_year_number(ranged.group(2))
        if _is_valid_exp_bounds(lo, hi):
            return ExperienceRequirement(scope="total", minimum=lo, maximum=hi, raw=ranged.group(0))

    for short_range in re.finditer(
        rf"(?<![0-9a-z])(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*{_EXP_UNIT_RE}",
        normalized,
    ):
        lo, hi = _parse_year_number(short_range.group(1)), _parse_year_number(short_range.group(2))
        if _is_valid_exp_bounds(lo, hi):
            return ExperienceRequirement(scope="total", minimum=lo, maximum=hi, raw=short_range.group(0))

    # Labeled experience without explicit unit word, e.g. "Exp: 8-12", "Experience required: 8 to 12", "Work Experience: 8+"
    for labeled_rng in re.finditer(
        r"\b(?:work\s+|total\s+|relevant\s+)?(?:experience|exp\.?)(?:\s+required)?\s*[:\-]\s*(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)(?![0-9a-z])",
        normalized,
    ):
        lo, hi = _parse_year_number(labeled_rng.group(1)), _parse_year_number(labeled_rng.group(2))
        if _is_valid_exp_bounds(lo, hi):
            return ExperienceRequirement(scope="total", minimum=lo, maximum=hi, raw=labeled_rng.group(0))

    # 3. Total Experience Minimums
    for plus in re.finditer(
        rf"(?<!\d)(\d+(?:\.\d+)?)\s*\+\s*{_EXP_UNIT_RE}\s*(?:of\s+)?(?:(?:total|relevant|overall|industry|work|hands-on|proven|practical|professional|software|engineering|technical)\s+)*experience",
        normalized,
    ):
        lo = _parse_year_number(plus.group(1))
        if _is_valid_exp_bounds(lo, None):
            return ExperienceRequirement(scope="total", minimum=lo, maximum=None, raw=plus.group(0))

    for short_plus in re.finditer(
        rf"(?<![0-9a-z])(\d+(?:\.\d+)?)\s*\+\s*{_EXP_UNIT_RE}",
        normalized,
    ):
        lo = _parse_year_number(short_plus.group(1))
        if _is_valid_exp_bounds(lo, None):
            return ExperienceRequirement(scope="total", minimum=lo, maximum=None, raw=short_plus.group(0))

    for minimum in re.finditer(
        rf"(?:min(?:imum|\.)?(?:\s+of)?|at\s+least)\s*(\d+(?:\.\d+)?)\s*{_EXP_UNIT_RE}(?:\s+(?:of\s+)?(?:(?:total|relevant|overall|industry|work)\s+)*experience)?",
        normalized,
    ):
        lo = _parse_year_number(minimum.group(1))
        if _is_valid_exp_bounds(lo, None):
            return ExperienceRequirement(scope="total", minimum=lo, maximum=None, raw=minimum.group(0))

    for labeled_plus in re.finditer(
        r"\b(?:work\s+|total\s+|relevant\s+)?(?:experience|exp\.?)(?:\s+required)?\s*[:\-]\s*(\d+(?:\.\d+)?)\s*\+(?![0-9a-z])",
        normalized,
    ):
        lo = _parse_year_number(labeled_plus.group(1))
        if _is_valid_exp_bounds(lo, None):
            return ExperienceRequirement(scope="total", minimum=lo, maximum=None, raw=labeled_plus.group(0))

    # 4. Total Experience Maximums / Ceilings e.g. "less than 5 years", "up to 5 years"
    for maximum in re.finditer(
        rf"(?:less\s+than|under|up\s+to|at\s+most|maximum\s+(?:of)?|<\s*=?)\s*(\d+(?:\.\d+)?)\s*{_EXP_UNIT_RE}(?:\s+(?:of\s+)?(?:total\s+|relevant\s+)?experience)?",
        normalized,
    ):
        hi = _parse_year_number(maximum.group(1))
        if _is_valid_exp_bounds(0.0, hi):
            return ExperienceRequirement(scope="total", minimum=0.0, maximum=hi, raw=maximum.group(0))

    # 5. Plain single-number experience requirement (must explicitly reference experience/exp/yoe)
    for plain_exp in re.finditer(
        rf"(?<![0-9a-z])(\d+(?:\.\d+)?)\s*{_EXP_UNIT_RE}\s+(?:of\s+)?(?:(?:total|relevant|overall|industry|work|hands-on|proven|practical|professional|software|engineering|technical|prior)\s+)*(?:experience|exp\.?|yoe)\b",
        normalized,
    ):
        lo = _parse_year_number(plain_exp.group(1))
        if _is_valid_exp_bounds(lo, None):
            return ExperienceRequirement(scope="total", minimum=lo, maximum=None, raw=plain_exp.group(0))

    return None


def extract_experience_details(text: str) -> dict[str, Any]:
    """
    Section-aware experience extractor returning separate required, unclear, and preferred bounds
    plus the authoritative effective ExperienceRequirement.
    """
    if not text:
        return {"effective": None, "source_section": "none", "required": None, "preferred": None}

    sections = _split_jd_experience_sections(text)
    req_hit = _extract_from_segment(sections["required"])
    unclear_hit = _extract_from_segment(sections["unclear"])
    pref_hit = _extract_from_segment(sections["preferred"])

    if req_hit is not None:
        return {"effective": req_hit, "source_section": "required", "required": req_hit, "preferred": pref_hit}
    if unclear_hit is not None:
        return {"effective": unclear_hit, "source_section": "unclear", "required": unclear_hit, "preferred": pref_hit}
    if pref_hit is not None:
        return {"effective": pref_hit, "source_section": "preferred", "required": None, "preferred": pref_hit}
    return {"effective": None, "source_section": "none", "required": None, "preferred": None}


def extract_experience_requirement(text: str) -> ExperienceRequirement | None:
    """
    Extract deterministic experience requirements cleanly, prioritizing required/explicit
    qualifications over preferred/bonus mentions and stripping non-candidate tenure phrases.
    """
    return extract_experience_details(text)["effective"]
