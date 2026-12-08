"""Resume PDF extraction and structured information parser using PyMuPDF.

Strictly extracts factual text from PDFs using regex, keyword dictionaries,
and section segmentation. Never invents missing candidate data and flags
uncertain fields for human manual review.
"""
from dataclasses import asdict, dataclass, field
from datetime import datetime
import re
from typing import Iterable, Optional


class ResumeParseError(Exception):
    code = 'PARSE_ERROR'


class EmptyPDFError(ResumeParseError):
    code = 'EMPTY_PDF'


class CorruptPDFError(ResumeParseError):
    code = 'CORRUPT_PDF'


class EncryptedPDFError(ResumeParseError):
    code = 'ENCRYPTED_PDF'


class ScannedPDFError(ResumeParseError):
    code = 'SCANNED_PDF'


# Curated skill dictionary with canonical display names and lowercase aliases
DEFAULT_SKILL_TAXONOMY: dict[str, list[str]] = {
    'Python': ['python', 'python3'],
    'Django': ['django', 'django rest framework', 'drf'],
    'FastAPI': ['fastapi'],
    'Flask': ['flask'],
    'JavaScript': ['javascript', 'js', 'es6'],
    'TypeScript': ['typescript', 'ts'],
    'React': ['react', 'reactjs', 'react.js'],
    'Next.js': ['next.js', 'nextjs'],
    'Vue.js': ['vue', 'vue.js', 'vuejs'],
    'Alpine.js': ['alpine.js', 'alpinejs'],
    'HTML5': ['html', 'html5'],
    'CSS3': ['css', 'css3'],
    'Tailwind CSS': ['tailwind', 'tailwindcss', 'tailwind css'],
    'Node.js': ['node.js', 'nodejs'],
    'Express.js': ['express', 'express.js', 'expressjs'],
    'Java': ['java'],
    'Spring Boot': ['spring boot', 'spring'],
    'C#': ['c#', 'csharp', '.net', 'asp.net'],
    'C++': ['c++', 'cpp'],
    'Go': ['golang', 'go language'],
    'Rust': ['rust'],
    'SQL': ['sql', 't-sql', 'pl/sql'],
    'MySQL': ['mysql'],
    'PostgreSQL': ['postgresql', 'postgres'],
    'Redis': ['redis'],
    'MongoDB': ['mongodb', 'mongo'],
    'Celery': ['celery'],
    'Docker': ['docker', 'docker compose', 'docker-compose'],
    'Kubernetes': ['kubernetes', 'k8s'],
    'AWS': ['aws', 'amazon web services', 'ec2', 's3', 'rds'],
    'Azure': ['azure', 'microsoft azure'],
    'Google Cloud': ['gcp', 'google cloud'],
    'Git': ['git', 'github', 'gitlab'],
    'CI/CD': ['ci/cd', 'github actions', 'jenkins'],
    'Linux': ['linux', 'ubuntu', 'bash', 'shell scripting'],
    'REST APIs': ['rest api', 'restful', 'rest apis'],
    'GraphQL': ['graphql'],
    'Pytest': ['pytest', 'unittest'],
    'PyMuPDF': ['pymupdf', 'fitz'],
    'Pandas': ['pandas'],
    'NumPy': ['numpy'],
    'scikit-learn': ['scikit-learn', 'sklearn'],
    'TensorFlow': ['tensorflow'],
    'PyTorch': ['pytorch'],
    'Machine Learning': ['machine learning', 'ml'],
    'NLP': ['nlp', 'natural language processing'],
    'Data Analysis': ['data analysis', 'data analytics'],
    'Power BI': ['power bi', 'powerbi'],
    'Tableau': ['tableau'],
    'Excel': ['microsoft excel', 'excel'],
    'Figma': ['figma'],
    'UI/UX Design': ['ui/ux', 'ux design', 'ui design'],
    'Agile': ['agile', 'scrum', 'kanban'],
    'Project Management': ['project management', 'jira'],
    'Cybersecurity': ['cybersecurity', 'owasp', 'penetration testing'],
    'Unit Testing': ['unit testing', 'tdd', 'test-driven development'],
}

EMAIL_RE = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
PHONE_RE = re.compile(
    r'(?:(?:\+?\d{1,3}[\s\-.]?)?(?:\(?\d{2,4}\)?[\s\-.]?)\d{3,4}[\s\-.]?\d{3,4})'
)
EXPLICIT_YEARS_RE = re.compile(
    r'(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:experience|work|industry|professional)',
    re.IGNORECASE,
)
YEAR_RANGE_RE = re.compile(
    r'\b(19\d{2}|20[0-2]\d)\s*(?:-|–|—|to)\s*(present|current|now|19\d{2}|20[0-2]\d)\b',
    re.IGNORECASE,
)

EDUCATION_PATTERNS = [
    (5, re.compile(r'\b(ph\.?d\.?|doctorate|doctor of philosophy)\b', re.IGNORECASE)),
    (4, re.compile(r'\b(m\.?sc\.?|m\.?s\.?|m\.?a\.?|mba|master(?:\'?s)?(?:\s+of\s+[a-z\s]+)?)\b', re.IGNORECASE)),
    (3, re.compile(r'\b(b\.?sc\.?|b\.?s\.?|b\.?a\.?|b\.?eng\.?|b\.?tech\.?|bachelor(?:\'?s)?(?:\s+of\s+[a-z\s]+)?)\b', re.IGNORECASE)),
    (2, re.compile(r'\b(associate(?:\'?s)?\s+degree|a\.?s\.?|a\.?a\.?)\b', re.IGNORECASE)),
    (1, re.compile(r'\b(high school|diploma|secondary school|ged)\b', re.IGNORECASE)),
]

SECTION_HEADERS_RE = re.compile(
    r'^(summary|objective|profile|experience|work experience|employment|education|skills|technical skills|projects|key projects|certifications|awards)\b[:\s]*$',
    re.IGNORECASE,
)


@dataclass
class ParsedResumeData:
    full_name: str = ''
    email: str = ''
    phone: str = ''
    education_level: Optional[int] = None
    education_summary: str = ''
    years_experience: Optional[float] = None
    experience_summary: str = ''
    skills: list[str] = field(default_factory=list)
    projects_summary: str = ''
    raw_text_length: int = 0
    page_count: int = 0
    needs_manual_review: bool = False
    review_flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def extract_text_from_pdf_bytes(pdf_bytes: bytes) -> tuple[str, int]:
    """Extract selectable text from PDF bytes using PyMuPDF (fitz)."""
    if not pdf_bytes or len(pdf_bytes.strip()) == 0:
        raise EmptyPDFError('Uploaded PDF file is empty (0 bytes).')

    try:
        import fitz  # PyMuPDF
    except ImportError as exc:
        raise ResumeParseError('PyMuPDF (fitz) is not installed in the runtime environment.') from exc

    try:
        doc = fitz.open(stream=pdf_bytes, filetype='pdf')
    except Exception as exc:
        raise CorruptPDFError(f'Unable to open PDF stream: {exc}') from exc

    try:
        if doc.page_count == 0:
            raise EmptyPDFError('PDF contains zero pages.')

        if getattr(doc, 'needs_pass', False) or getattr(doc, 'is_encrypted', False):
            # Some PDFs report is_encrypted=True even with empty password; test authenticate('')
            if doc.needs_pass and not doc.authenticate(''):
                raise EncryptedPDFError('PDF is password-protected and cannot be parsed without decryption.')

        pages_text = []
        for page in doc:
            pages_text.append(page.get_text('text') or '')

        full_text = '\n'.join(pages_text).strip()
        non_ws_len = len(re.sub(r'\s+', '', full_text))
        if non_ws_len < 30:
            raise ScannedPDFError(
                'PDF contains no selectable text (likely a scanned image PDF). OCR is outside MVP; manual review required.'
            )
        return full_text, doc.page_count
    finally:
        doc.close()


def _split_sections(lines: list[str]) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {'header': []}
    current = 'header'
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        cleaned = re.sub(r'[:\-_]+$', '', line).strip().lower()
        if cleaned in (
            'experience', 'work experience', 'employment', 'professional experience',
            'education', 'academic background',
            'skills', 'technical skills', 'core competencies',
            'projects', 'key projects', 'personal projects',
            'summary', 'profile', 'objective', 'certifications',
        ) or SECTION_HEADERS_RE.match(line):
            if 'experience' in cleaned or 'employment' in cleaned:
                current = 'experience'
            elif 'education' in cleaned or 'academic' in cleaned:
                current = 'education'
            elif 'skill' in cleaned or 'competenc' in cleaned:
                current = 'skills'
            elif 'project' in cleaned:
                current = 'projects'
            else:
                current = 'other'
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)
    return sections


def _extract_name_heuristic(header_lines: list[str]) -> tuple[str, bool]:
    """Conservative name extraction from top header lines; returns (name, uncertain)."""
    bad_tokens = ('@', 'http', 'www', 'resume', 'curriculum', 'vitae', 'phone', 'email', 'linkedin', 'github')
    for line in header_lines[:5]:
        low = line.lower()
        if any(tok in low for tok in bad_tokens):
            continue
        if any(ch.isdigit() for ch in line):
            continue
        words = [w for w in re.split(r'\s+', line.strip()) if w]
        if 2 <= len(words) <= 4 and all(re.match(r"^[A-Za-z][A-Za-z\-'.]*$", w) for w in words):
            return ' '.join(words), False
    return '', True


def _extract_experience_years(text: str, experience_lines: list[str]) -> tuple[Optional[float], bool]:
    explicit_matches = [float(m.group(1)) for m in EXPLICIT_YEARS_RE.finditer(text)]
    if explicit_matches:
        return round(max(explicit_matches), 1), False

    scope_text = '\n'.join(experience_lines) if experience_lines else text
    current_year = datetime.utcnow().year
    ranges: list[tuple[int, int]] = []
    for start_str, end_str in YEAR_RANGE_RE.findall(scope_text):
        start_yr = int(start_str)
        end_yr = current_year if end_str.lower() in ('present', 'current', 'now') else int(end_str)
        if 1970 <= start_yr <= end_yr <= current_year + 1:
            ranges.append((start_yr, end_yr))

    if not ranges:
        return None, True

    # Merge overlapping year intervals so concurrent roles aren't double-counted
    ranges.sort()
    merged: list[list[int]] = []
    for s, e in ranges:
        if not merged or s > merged[-1][1]:
            merged.append([s, e])
        else:
            merged[-1][1] = max(merged[-1][1], e)

    total_years = sum(max(0, e - s) for s, e in merged)
    return (float(total_years), False) if total_years > 0 else (None, True)


def _extract_skills(text: str, extra_skill_names: Optional[Iterable[str]] = None) -> list[str]:
    found: list[str] = []
    seen_lower: set[str] = set()
    lower_text = text.lower()

    def _matches_token(alias: str) -> bool:
        escaped = re.escape(alias.lower())
        # Word-boundary tolerant for symbols like C++, C#, .NET, Node.js
        pattern = rf'(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])'
        return bool(re.search(pattern, lower_text))

    for canonical, aliases in DEFAULT_SKILL_TAXONOMY.items():
        if any(_matches_token(a) for a in aliases):
            if canonical.lower() not in seen_lower:
                found.append(canonical)
                seen_lower.add(canonical.lower())

    for custom in extra_skill_names or []:
        clean = ' '.join(str(custom).strip().split())
        if clean and clean.lower() not in seen_lower and _matches_token(clean):
            found.append(clean)
            seen_lower.add(clean.lower())

    return sorted(found)


def parse_resume_text(
    text: str,
    *,
    page_count: int = 1,
    extra_skill_names: Optional[Iterable[str]] = None,
) -> ParsedResumeData:
    """Parse preprocessed resume text into structured fields without fabricating data."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    sections = _split_sections(lines)
    flags: list[str] = []

    emails = EMAIL_RE.findall(text)
    email = emails[0].lower() if emails else ''
    if not email:
        flags.append('missing_email')

    phone_matches = [p.strip() for p in PHONE_RE.findall(text) if len(re.sub(r'\D', '', p)) >= 7]
    phone = phone_matches[0] if phone_matches else ''

    full_name, name_uncertain = _extract_name_heuristic(sections.get('header', lines))
    if name_uncertain:
        flags.append('uncertain_name')

    edu_scope = '\n'.join(sections.get('education', [])) or text
    education_level: Optional[int] = None
    for lvl, pattern in EDUCATION_PATTERNS:
        if pattern.search(edu_scope):
            education_level = lvl
            break
    if education_level is None:
        for lvl, pattern in EDUCATION_PATTERNS:
            if pattern.search(text):
                education_level = lvl
                break
    if education_level is None:
        flags.append('uncertain_education')

    education_summary = '\n'.join(sections.get('education', [])[:6])
    experience_lines = sections.get('experience', [])
    experience_summary = '\n'.join(experience_lines[:10])
    projects_summary = '\n'.join(sections.get('projects', [])[:8])

    years_experience, exp_uncertain = _extract_experience_years(text, experience_lines)
    if exp_uncertain:
        flags.append('uncertain_experience')

    skills = _extract_skills(text, extra_skill_names=extra_skill_names)
    if not skills:
        flags.append('no_recognized_skills')

    return ParsedResumeData(
        full_name=full_name,
        email=email,
        phone=phone,
        education_level=education_level,
        education_summary=education_summary,
        years_experience=years_experience,
        experience_summary=experience_summary,
        skills=skills,
        projects_summary=projects_summary,
        raw_text_length=len(text),
        page_count=page_count,
        needs_manual_review=bool(flags),
        review_flags=flags,
    )


def parse_resume_pdf_bytes(
    pdf_bytes: bytes,
    extra_skill_names: Optional[Iterable[str]] = None,
) -> ParsedResumeData:
    text, page_count = extract_text_from_pdf_bytes(pdf_bytes)
    return parse_resume_text(text, page_count=page_count, extra_skill_names=extra_skill_names)
