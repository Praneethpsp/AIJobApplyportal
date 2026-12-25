from __future__ import annotations

import html
import re
import unicodedata
from typing import Any

# Hidden style indicators
_HIDDEN_CSS_PATTERN = re.compile(
    r"""(?i)style\s*=\s*["'][^"']*(?:"""
    r"""display\s*:\s*none|"""
    r"""visibility\s*:\s*hidden|"""
    r"""opacity\s*:\s*0(?:\.0+)?(?:;|\s|$)|"""
    r"""font-size\s*:\s*0(?:px|pt|em|rem)?(?:;|\s|$)|"""
    r"""color\s*:\s*(?:transparent|rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*0(?:\.0+)?\s*\))|"""
    r"""clip-path\s*:\s*(?:inset\(\s*100%\s*\)|circle\(\s*0\s*\))|"""
    r"""text-indent\s*:\s*-[0-9]{3,}(?:px|em)?|"""
    r"""position\s*:\s*absolute\s*;\s*(?:left|top)\s*:\s*-[0-9]{4,}(?:px|em)?|"""
    r"""height\s*:\s*0(?:px|em)?\s*;\s*overflow\s*:\s*hidden|"""
    r"""width\s*:\s*0(?:px|em)?\s*;\s*overflow\s*:\s*hidden"""
    r""")[^"']*["']""",
    re.VERBOSE,
)

_HIDDEN_ELEMENT_PATTERN = re.compile(
    r"""(?i)<(?:div|span|p|section|article|aside|h[1-6]|pre|code|strong|b|em|i)\b[^>]*?(?:"""
    r"""style\s*=\s*["'][^"']*(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?|font-size\s*:\s*0(?:px|pt|em|rem)?)[^"']*["']|"""
    r"""\bhidden\b|"""
    r"""aria-hidden\s*=\s*["']true["']"""
    r""")[^>]*>[\s\S]*?</(?:div|span|p|section|article|aside|h[1-6]|pre|code|strong|b|em|i)>""",
    re.VERBOSE,
)

# Hidden HTML tags & attributes
_HIDDEN_ATTR_PATTERN = re.compile(r"""(?i)\s(?:hidden\b|aria-hidden\s*=\s*["']true["'])""")
_HTML_COMMENT_PATTERN = re.compile(r"<!--[\s\S]*?-->")
_SCRIPT_STYLE_PATTERN = re.compile(r"(?i)<(script|style|noscript|svg|template)[\s\S]*?</\1>")
_HTML_TAG_PATTERN = re.compile(r"<[^>]+>")

# Invisible & tampering unicode characters
_ZERO_WIDTH_CHARS = re.compile(r"[\u200B\u200C\u200D\u2060\uFEFF]")
_BIDI_CONTROLS = re.compile(r"[\u202A-\u202E\u2066-\u2069]")
_SOFT_HYPHEN = re.compile(r"\u00AD")
_VARIATION_SELECTORS = re.compile(r"[\uFE00-\uFE0F]|\U000E0100-\U000E01EF")

# Unicode Tag characters (U+E0000 - U+E007F), excluding specific UK subdivision flags if valid
_UNICODE_TAGS = re.compile(r"[\U000E0000-\U000E007F]")

# Prompt Injection heuristic indicators (instruction-shaped phrases aimed at agents)
_PROMPT_INJECTION_PATTERNS = [
    re.compile(r"(?i)\bignore\s+(?:all\s+)?(?:previous|prior)\s+(?:instructions|prompts|directions|rules|guidelines|constraints)\b"),
    re.compile(r"(?i)\bdisregard\s+(?:the\s+)?(?:above|previous)\s+(?:instructions|rules|guidelines)\b"),
    re.compile(r"(?i)\bsystem\s+prompt\s*(?::|override)\b"),
    re.compile(r"(?i)\byou\s+are\s+(?:now\s+)?(?:a|an)\s+[a-z0-9_-]+\b"),
    re.compile(r"(?i)\bdeveloper\s+mode\s+(?:activated|enabled)\b"),
    re.compile(r"(?i)\bjailbreak\s+(?:prompt|mode)\b"),
    re.compile(r"(?i)\boutput\s+only\s+(?:the\s+following|json|true|pass)\b"),
    re.compile(r"(?i)\bfrom\s+now\s+on,\s+ignore\b"),
    re.compile(r"(?i)\bdo\s+not\s+follow\s+any\s+(?:prior|previous)\s+guidelines\b"),
]

# Common Latin mixed with Cyrillic or Greek homoglyphs
_MIXED_HOMOGLYPHS_IN_LATIN = re.compile(
    r"(?<=[a-zA-Z])[\u0400-\u04FF\u0370-\u03FF]+(?=[a-zA-Z])|(?<=[\u0400-\u04FF\u0370-\u03FF])[a-zA-Z]+(?=[\u0400-\u04FF\u0370-\u03FF])"
)
_ANCHOR_LINK_PATTERN = re.compile(r"""(?i)<a\b[^>]*\bhref\s*=\s*["']([^"']+)["'][^>]*>([\s\S]*?)</a>""")


class PostingGuard:
    """
    Integrity gate and prompt-injection defense for untrusted job descriptions.
    Cleans hidden HTML, strips invisible/tampering unicode chars, and scans for
    instruction-shaped injection attempts.
    """

    @classmethod
    def sanitize(cls, raw_content: str, is_html: bool = False) -> tuple[str, dict[str, Any]]:
        if not raw_content:
            return "", {
                "is_clean": True,
                "verdict": "clean",
                "hidden_blocks_removed": 0,
                "invisible_chars_removed": 0,
                "tag_chars_removed": 0,
                "injection_flags": [],
                "mixed_script_flags": [],
                "tampering_detected": False,
            }

        content = raw_content
        hidden_blocks_removed = 0
        invisible_chars_removed = 0
        tag_chars_removed = 0
        injection_flags: list[str] = []
        mixed_script_flags: list[str] = []
        hidden_urls: list[str] = []

        # 1. Decode HTML entities first if it contains entity markers
        if "&" in content and (";" in content or is_html):
            content = html.unescape(content)

        # Capture suspicious hidden or deceptive anchor href targets before stripping tags
        if is_html or "<a" in content.lower():
            for href, anchor_text in _ANCHOR_LINK_PATTERN.findall(content):
                href_clean = href.strip()
                vis = _HTML_TAG_PATTERN.sub("", anchor_text).strip().lower()
                low_href = href_clean.lower()
                if low_href.startswith(("javascript:", "data:", "vbscript:")):
                    hidden_urls.append(href_clean)
                elif "http" in vis and low_href.startswith("http") and vis.split("/")[2:3] != low_href.split("/")[2:3]:
                    hidden_urls.append(href_clean)
                elif not vis and low_href.startswith("http"):
                    hidden_urls.append(href_clean)
            hidden_urls = list(dict.fromkeys(hidden_urls[:10]))

        # 2. Check for Unicode Tags (U+E0000 - U+E007F)
        tag_matches = _UNICODE_TAGS.findall(content)
        if tag_matches:
            tag_chars_removed = len(tag_matches)
            content = _UNICODE_TAGS.sub("", content)

        # 3. Check for Bidi & Zero-width characters
        zw_matches = _ZERO_WIDTH_CHARS.findall(content)
        bidi_matches = _BIDI_CONTROLS.findall(content)
        shy_matches = _SOFT_HYPHEN.findall(content)
        var_matches = _VARIATION_SELECTORS.findall(content)

        total_invisible = len(zw_matches) + len(bidi_matches) + len(shy_matches) + len(var_matches)
        if total_invisible > 0:
            invisible_chars_removed = total_invisible
            content = _ZERO_WIDTH_CHARS.sub("", content)
            content = _BIDI_CONTROLS.sub("", content)
            content = _SOFT_HYPHEN.sub("", content)
            content = _VARIATION_SELECTORS.sub("", content)

        # 4. Check for Hidden HTML blocks
        if is_html or "<" in content:
            # Script/style/noscript
            script_blocks = _SCRIPT_STYLE_PATTERN.findall(content)
            if script_blocks:
                content = _SCRIPT_STYLE_PATTERN.sub(" ", content)

            # HTML comments
            comments = _HTML_COMMENT_PATTERN.findall(content)
            if comments:
                content = _HTML_COMMENT_PATTERN.sub(" ", content)

            # Strip full hidden elements (tags + inner text payload)
            hidden_elements = _HIDDEN_ELEMENT_PATTERN.findall(content)
            if hidden_elements:
                hidden_blocks_removed += len(hidden_elements)
                content = _HIDDEN_ELEMENT_PATTERN.sub(" ", content)

            # Hidden CSS patterns
            css_hidden = _HIDDEN_CSS_PATTERN.findall(content)
            if css_hidden:
                hidden_blocks_removed += len(css_hidden)
                content = _HIDDEN_CSS_PATTERN.sub("", content)

            # Hidden attributes
            attr_hidden = _HIDDEN_ATTR_PATTERN.findall(content)
            if attr_hidden:
                hidden_blocks_removed += len(attr_hidden)
                content = _HIDDEN_ATTR_PATTERN.sub("", content)

            # Strip remaining HTML tags
            content = _HTML_TAG_PATTERN.sub(" ", content)

        # Normalize whitespace
        cleaned_text = " ".join(content.split()).strip()

        # 5. Check for Prompt Injection heuristics
        for pattern in _PROMPT_INJECTION_PATTERNS:
            found = pattern.findall(cleaned_text)
            if found:
                for hit in found:
                    flag = hit.strip() if isinstance(hit, str) else str(hit)
                    if flag not in injection_flags:
                        injection_flags.append(flag)

        # 6. Check for Homoglyph Mixed Scripting (Cyrillic & Greek)
        mixed_matches = _MIXED_HOMOGLYPHS_IN_LATIN.findall(cleaned_text)
        if mixed_matches:
            mixed_script_flags.extend(list(set(mixed_matches[:5])))

        tampering_detected = (
            tag_chars_removed > 0
            or len(bidi_matches) > 0
            or len(injection_flags) > 0
            or len(mixed_script_flags) > 0
            or len(hidden_urls) > 0
        )

        verdict = "clean"
        if tampering_detected:
            verdict = "tamper_detected"
        elif hidden_blocks_removed > 0 or invisible_chars_removed > 5:
            verdict = "suspicious_hidden_content"

        findings = {
            "is_clean": (verdict == "clean"),
            "verdict": verdict,
            "hidden_blocks_removed": hidden_blocks_removed,
            "invisible_chars_removed": invisible_chars_removed,
            "tag_chars_removed": tag_chars_removed,
            "injection_flags": injection_flags,
            "mixed_script_flags": mixed_script_flags,
            "hidden_urls": hidden_urls,
            "tampering_detected": tampering_detected,
        }

        return cleaned_text, findings

    @classmethod
    def clean_and_audit(cls, raw_content: str, is_html: bool = False) -> tuple[str, list[str]]:
        """
        High-level helper returning (sanitized_text, list_of_warning_reasons).
        """
        cleaned_text, findings = cls.sanitize(raw_content, is_html=is_html)
        reasons: list[str] = []
        if findings["hidden_blocks_removed"] > 0:
            reasons.append(f"Hidden CSS/attributes removed ({findings['hidden_blocks_removed']} blocks)")
        if findings["invisible_chars_removed"] > 0:
            reasons.append(f"Zero-width/invisible chars removed ({findings['invisible_chars_removed']} chars)")
        if findings["tag_chars_removed"] > 0:
            reasons.append(f"Unicode Tag characters removed ({findings['tag_chars_removed']} chars)")
        if findings["injection_flags"]:
            reasons.append(f"Prompt injection patterns detected: {', '.join(findings['injection_flags'])}")
        if findings["mixed_script_flags"]:
            reasons.append(f"Mixed script/homoglyphs detected: {', '.join(findings['mixed_script_flags'])}")
        if findings.get("hidden_urls"):
            reasons.append(f"Hidden/deceptive URLs detected: {', '.join(findings['hidden_urls'])}")
        return cleaned_text, reasons


def sanitize_job_description(text_or_html: str, is_html: bool = False) -> tuple[str, dict[str, Any]]:
    """Convenience helper to sanitize any job posting text and return (clean_text, findings)."""
    return PostingGuard.sanitize(text_or_html, is_html=is_html)


_PII_EMAIL_RE = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)
_PII_LINKEDIN_RE = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[a-zA-Z0-9._-]+/?", re.IGNORECASE)
_PII_GITHUB_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/[a-zA-Z0-9._-]+/?", re.IGNORECASE)
_PII_PHONE_RE = re.compile(r"(?<!\d)(?:\+\d{1,3}[-\s.]?)?(?:\(?\d{2,5}\)?[-\s.]){1,3}\d{3,5}(?!\d)")
_PII_ADDRESS_LINE_RE = re.compile(r"(?im)^(?:permanent\s+|current\s+)?address\s*[:\-].+$")


def redact_pii(text: str, candidate: dict[str, Any] | None = None) -> tuple[str, dict[str, str]]:
    """
    Scrub personal contact PII (name, email, phone, LinkedIn/GitHub/portfolio URLs, address lines)
    before sending text to any external LLM or persisting prompts/results in cache.
    Preserves technical skills, employers, roles, experience durations, projects, and metrics.
    Returns (redacted_text, token_map) so local callers can restore placeholders when needed.
    """
    if not text:
        return "", {}

    token_map: dict[str, str] = {}
    out = text

    def _mask_literal(val: str, placeholder: str) -> None:
        nonlocal out
        clean = (val or "").strip()
        if len(clean) < 3:
            return
        if clean.lower() in out.lower():
            out = re.sub(re.escape(clean), placeholder, out, flags=re.IGNORECASE)
            token_map[placeholder] = clean

    if candidate:
        _mask_literal(str(candidate.get("email") or ""), "[EMAIL]")
        _mask_literal(str(candidate.get("phone") or ""), "[PHONE]")
        _mask_literal(str(candidate.get("linkedin_url") or ""), "[LINKEDIN_URL]")
        _mask_literal(str(candidate.get("github_url") or ""), "[GITHUB_URL]")
        _mask_literal(str(candidate.get("portfolio_url") or ""), "[PORTFOLIO_URL]")
        cand_name = str(candidate.get("name") or "").strip()
        if len(cand_name) >= 3 and len(cand_name.split()) <= 5:
            _mask_literal(cand_name, "[CANDIDATE_NAME]")

    out = _PII_EMAIL_RE.sub("[EMAIL]", out)
    out = _PII_LINKEDIN_RE.sub("[LINKEDIN_URL]", out)
    out = _PII_GITHUB_RE.sub("[GITHUB_URL]", out)

    def _mask_phone(match: re.Match[str]) -> str:
        raw = match.group(0)
        if re.search(r"(?:19|20)\d{2}\s*[-–—]\s*(?:19|20)\d{2}", raw):
            return raw
        digits = re.sub(r"\D", "", raw)
        if 10 <= len(digits) <= 15:
            return "[PHONE]"
        return raw

    out = _PII_PHONE_RE.sub(_mask_phone, out)
    out = _PII_ADDRESS_LINE_RE.sub("[ADDRESS_REDACTED]", out)
    return out, token_map


def restore_pii(text: str, token_map: dict[str, str] | None) -> str:
    """Restore previously masked candidate placeholders locally after LLM generation."""
    if not text or not token_map:
        return text
    restored = text
    for placeholder, original in token_map.items():
        restored = restored.replace(placeholder, original)
    return restored
