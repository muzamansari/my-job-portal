"""ATS audit: inspect the actual resume file (PDF or DOCX) for problems that make text extraction unreliable,
build a plain DOCX from the final Markdown CV, and re-read that exported file to check nothing got lost.

This measures what a text extractor can read. It does not claim a pass in any specific commercial ATS
(Workday, Greenhouse, SAP SuccessFactors, Personio, ...): none of those were tested.
Statuses: good, caution, issue, not_assessed."""
import html
import io
import re
import zipfile
from xml.sax.saxutils import escape

RANK = {"not_assessed": -1, "good": 0, "caution": 1, "issue": 2}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}")
PHONE_RE = re.compile(r"(?:\+|00)\d[\d ()/.-]{7,18}\d|\b0\d{2,5}[ /-]?\d[\d -]{4,12}\d\b")
MONTH = (r"(?:jan(?:uary|uar)?|feb(?:ruary|ruar)?|m[aä]r(?:ch|z)?|apr(?:il)?|ma[iy]|jun[ei]?|jul[iy]?|aug(?:ust)?|"
         r"sep(?:t(?:ember)?)?|o[ck]t(?:ober)?|nov(?:ember)?|de[cz](?:ember)?)\.?")
DATE = rf"(?:{MONTH}\s*\d{{4}}|\d{{1,2}}[./]\d{{4}}|\d{{4}})"
DATE_RANGE_RE = re.compile(rf"(?i){DATE}\s*(?:-|–|—|to|bis)\s*(?:{DATE}|present|current|now|today|heute|aktuell|laufend)")
CITIES = ("berlin", "munich", "münchen", "hamburg", "frankfurt", "köln", "cologne", "stuttgart", "düsseldorf", "leipzig",
          "dresden", "hannover", "nürnberg", "nuremberg", "bremen", "essen", "dortmund", "bonn", "mannheim", "karlsruhe",
          "germany", "deutschland", "remote")
TITLE_WORDS = re.compile(r"(?i)\b(analyst|engineer|developer|manager|scientist|consultant|specialist|designer|architect|"
                         r"student|werkstudent|berater|entwickler|administrator|coordinator|associate|intern|praktikant)\b")
SECTIONS = {
    "experience": r"(work\s+)?experience|employment|work history|professional experience|berufserfahrung|praxiserfahrung|berufliche erfahrung",
    "education": r"education|academic|ausbildung|studium|bildungsweg",
    "skills": r"skills|kenntnisse|technical skills|competencies|kompetenzen|fähigkeiten|tools",
    "certifications": r"certifications?|certificates?|licen[cs]es|zertifikate|weiterbildung(en)?",
    "languages": r"languages?|sprachen|sprachkenntnisse",
    "projects": r"projects?|projekte|portfolio",
}
REQUIRED_SECTIONS = ("experience", "education", "skills")


def _heading_re(pattern):
    return re.compile(rf"(?im)^\s*(?:#+\s*)?(?:\*\*)?(?:{pattern})(?:\*\*)?\s*:?\s*$")


SECTION_RES = {name: _heading_re(p) for name, p in SECTIONS.items()}


def _worst(*statuses):
    return max(statuses, key=lambda s: RANK[s])


# ---------------- what can be found in the text ----------------

def extract_fields(text):
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    top = lines[:8]
    first = re.sub(r"[#*]", "", lines[0]).strip() if lines else ""
    name = re.split(r"[|·,•–]| - ", first)[0].strip() if first else ""
    name_ok = bool(name) and not re.search(r"\d|@", name) and 1 < len(name.split()) <= 4 and len(name) <= 40
    lower_top = " ".join(top).lower()
    sections = {key: bool(regex.search(text or "")) for key, regex in SECTION_RES.items()}
    ranges = DATE_RANGE_RE.findall(text or "")
    languages = bool(re.search(r"\b(A1|A2|B1|B2|C1|C2)\b", text or "")
                     or re.search(r"(?i)\b(native|muttersprache|fluent|fließend|verhandlungssicher)\b", text or ""))
    email = EMAIL_RE.search(text or "")
    return {
        "name": name if name_ok else "",
        "email": bool(email),
        "email_position": (email.start() / max(len(text), 1)) if email else None,
        "phone": bool(PHONE_RE.search(text or "")),
        "location": any(city in lower_top for city in CITIES) or bool(re.search(r"\b\d{5}\s+[A-ZÄÖÜ][a-zäöüß]+", " ".join(top))),
        "professional_title": any(TITLE_WORDS.search(l) for l in top[1:5]),
        "employment_date_ranges": len(ranges),
        "sections": sections,
        "languages": sections["languages"] or languages,
    }


def _field_issues(fields):
    issues, missing = [], []
    if not fields["name"]:
        issues.append("Your name isn't the first readable line, so a parser may not pick it up as the candidate name.")
    if not fields["email"]:
        issues.append("No email address could be extracted.")
    if not fields["phone"]:
        issues.append("No phone number could be extracted (or it lacks a country code such as +49).")
    if not fields["location"]:
        issues.append("No city or location found near the top of the CV.")
    if not fields["professional_title"]:
        issues.append("No professional title found under your name (e.g. “Data Analyst”).")
    if fields["employment_date_ranges"] == 0:
        issues.append("No employment date ranges (e.g. 03/2022 – 05/2024) could be extracted.")
    for key in REQUIRED_SECTIONS:
        if not fields["sections"][key]:
            missing.append(key)
    for key in ("certifications", "languages", "projects"):
        if not (fields["languages"] if key == "languages" else fields["sections"][key]):
            missing.append(key)
    return issues, missing


# ---------------- PDF ----------------

def audit_pdf(data):
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        pages = list(reader.pages)
    except Exception:
        return _result("issue", "issue", ["The PDF couldn't be opened."], [], [], ["Export the CV again as a text-based PDF from Word or Google Docs."], {}, {})
    formatting, extraction, texts, image_only, column_pages = [], [], [], 0, 0
    for page in pages:
        positions = []

        def visit(text, cm, tm, font, size, positions=positions):
            if text and text.strip():
                x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                positions.append(x)
        try:
            text = page.extract_text(visitor_text=visit) or ""
        except Exception:
            text = ""
        texts.append(text)
        try:
            has_images = bool(page.images)
        except Exception:
            has_images = False
        if len(text.strip()) < 30 and has_images:
            image_only += 1
        width = float(page.mediabox.width or 595)
        if len(positions) >= 20:
            right = sum(1 for x in positions if x > width * 0.42)
            left = sum(1 for x in positions if x < width * 0.30)
            if right / len(positions) > 0.25 and left / len(positions) > 0.25:
                column_pages += 1
    text = "\n".join(texts)
    chars = len(text.strip())
    stats = {"pages": len(pages), "characters": chars, "characters_per_page": round(chars / max(len(pages), 1)),
             "image_only_pages": image_only, "pages_with_possible_columns": column_pages}
    parse = "good"
    if chars < 200 or image_only >= max(1, len(pages) // 2 + (len(pages) % 2)):
        parse = "issue"
        extraction.append("Little or no text can be extracted. This looks like a scanned or image-only PDF, which many ATS can't read.")
    elif image_only:
        parse = "caution"
        extraction.append(f"{image_only} page(s) contain images but almost no text.")
    if column_pages:
        parse = _worst(parse, "caution")
        formatting.append(f"{column_pages} page(s) seem to use two columns. Some parsers read across columns and mix sections. This is a risk, not a certain failure.")
    if len(pages) > 3:
        formatting.append(f"The CV has {len(pages)} pages. About two pages is usual in Germany.")
    elif chars and stats["characters_per_page"] > 6000:
        formatting.append("Pages are very dense; recruiters may skim past important points.")
    return _finish(text, parse, formatting, extraction, stats)


# ---------------- DOCX ----------------

def docx_text(data):
    """Paragraph text from document.xml in reading order (tables and text boxes included)."""
    with zipfile.ZipFile(io.BytesIO(data)) as docx:
        xml = docx.read("word/document.xml").decode("utf-8", errors="replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    xml = re.sub(r"<w:br/>", "\n", xml)
    text = html.unescape(re.sub(r"<[^>]+>", "", xml))
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def audit_docx(data):
    try:
        docx = zipfile.ZipFile(io.BytesIO(data))
        xml = docx.read("word/document.xml").decode("utf-8", errors="replace")
        names = docx.namelist()
    except (zipfile.BadZipFile, KeyError):
        return _result("issue", "issue", ["The Word file couldn't be opened."], [], [], ["Save it again as .docx."], {}, {})
    formatting, extraction = [], []
    tables = len(re.findall(r"<w:tbl>", xml))
    text_boxes = len(re.findall(r"<w:txbxContent", xml))
    columns = re.findall(r'<w:cols [^>]*w:num="(\d+)"', xml)
    multi_col = any(int(n) > 1 for n in columns)
    paragraphs = len(re.findall(r"<w:p[ >]", xml))
    headings = len(re.findall(r'<w:pStyle w:val="(?:Heading|berschrift)\d', xml))
    header_text = " ".join(docx_text_part(docx, n) for n in names if re.match(r"word/header\d*\.xml", n))
    footer_text = " ".join(docx_text_part(docx, n) for n in names if re.match(r"word/footer\d*\.xml", n))
    body = docx_text(data)
    stats = {"paragraphs": paragraphs, "tables": tables, "text_boxes": text_boxes, "multi_column_sections": multi_col,
             "heading_styles": headings, "header_text": bool(header_text.strip()), "footer_text": bool(footer_text.strip())}
    parse = "good"
    if tables:
        parse = "caution"
        formatting.append(f"{tables} table(s) found. Tables are a compatibility risk: some parsers read cells out of order.")
    if text_boxes:
        parse = "caution"
        formatting.append(f"{text_boxes} text box(es) found. Text in boxes is often skipped by parsers.")
    if multi_col:
        parse = "caution"
        formatting.append("The document uses multiple columns. Some parsers mix the columns' text.")
    contact_in_body = bool(EMAIL_RE.search(body)) or bool(PHONE_RE.search(body))
    contact_outside = EMAIL_RE.search(header_text + footer_text) or PHONE_RE.search(header_text + footer_text)
    if contact_outside and not contact_in_body:
        parse = "caution"
        extraction.append("Your contact details are only in the page header/footer, which many ATS ignore. Put them in the body too.")
    if not headings:
        formatting.append("No Word heading styles are used. Clear section headings (Heading 1/2) help parsers find sections.")
    if len(body) < 200:
        parse = "issue"
        extraction.append("Very little text is in the document body.")
    return _finish(body + ("\n" + header_text if not contact_in_body else ""), parse, formatting, extraction, stats)


def docx_text_part(docx, name):
    xml = docx.read(name).decode("utf-8", errors="replace")
    return html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"</w:p>", "\n", xml)))


# ---------------- shared ----------------

def _finish(text, parse, formatting, extraction, stats):
    fields = extract_fields(text)
    field_issues, missing = _field_issues(fields)
    extraction += field_issues
    if fields["email_position"] is not None and fields["email_position"] > 0.4:
        parse = _worst(parse, "caution")
        extraction.append("The contact details are extracted far down the text, so the reading order may be wrong (often caused by a sidebar).")
    status = parse
    if not fields["email"] and not fields["phone"]:
        status = _worst(status, "issue")
    elif field_issues or any(m in REQUIRED_SECTIONS for m in missing):
        status = _worst(status, "caution")
    recommendations = []
    if parse != "good":
        recommendations.append("Use a single-column layout with plain section headings and no tables, text boxes or images for text.")
    if any("scanned" in e for e in extraction):
        recommendations.append("Export a text-based PDF from Word/Google Docs instead of scanning or printing to image.")
    if not fields["email"] or not fields["phone"]:
        recommendations.append("Put your email and phone (with +49 or your country code) in the first lines of the body.")
    if fields["employment_date_ranges"] == 0:
        recommendations.append("Write employment dates as MM/YYYY – MM/YYYY next to each job.")
    for key in missing:
        if key in REQUIRED_SECTIONS:
            recommendations.append(f"Add a clearly named “{key.title()}” section.")
    if not recommendations:
        recommendations.append("No extraction problems found. Keep the same simple structure for tailored versions.")
    return _result(status, parse, formatting, extraction, missing, recommendations, stats, fields)


def _result(status, parse, formatting, extraction, missing, recommendations, stats, fields):
    return {"ats_document_status": status, "parseability_status": parse, "formatting_issues": formatting,
            "extraction_issues": extraction, "missing_sections": missing, "recommendations": recommendations,
            "stats": stats, "extracted_fields": fields,
            "note": "Checks what a text extractor can read from the file. Not a test in any specific commercial ATS."}


def not_assessed(reason="No original resume file is stored. Upload your PDF or Word resume to audit it."):
    return _result("not_assessed", "not_assessed", [], [], [], [reason], {}, {})


def audit_file(name, data):
    lower = (name or "").lower()
    if lower.endswith(".pdf"):
        return audit_pdf(data)
    if lower.endswith(".docx"):
        return audit_docx(data)
    return not_assessed("Plain text and Markdown files have no layout to audit. Upload the PDF or Word file you send to employers.")


# ---------------- export the final CV as DOCX and re-check it ----------------

def _runs(text):
    """Markdown **bold** to Word runs."""
    out = []
    for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        if part:
            bold = "<w:rPr><w:b/></w:rPr>" if i % 2 else ""
            out.append(f'<w:r>{bold}<w:t xml:space="preserve">{escape(part)}</w:t></w:r>')
    return "".join(out)


def plain_lines(markdown):
    """The text a reader should see, line by line, without Markdown symbols."""
    lines = []
    for line in (markdown or "").splitlines():
        line = re.sub(r"^\s*#{1,6}\s*", "", line)
        line = re.sub(r"^\s*[-*•]\s+", "", line)
        line = line.replace("**", "").strip()
        if line:
            lines.append(line)
    return lines


def markdown_to_docx(markdown, title="CV"):
    """A single-column DOCX with real heading styles and bullet characters. No tables, columns or text boxes."""
    body = []
    for line in (markdown or "").splitlines():
        h = re.match(r"^\s*(#{1,3})\s+(.*)", line)
        b = re.match(r"^\s*[-*•]\s+(.*)", line)
        if h:
            level = len(h.group(1))
            body.append(f'<w:p><w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr>{_runs(h.group(2).strip())}</w:p>')
        elif b:
            body.append(f'<w:p><w:pPr><w:pStyle w:val="ListBullet"/></w:pPr>{_runs("• " + b.group(1).strip())}</w:p>')
        elif line.strip():
            body.append(f"<w:p>{_runs(line.strip())}</w:p>")
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {ns}><w:body>{"".join(body)}'
                '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" '
                'w:header="709" w:footer="709" w:gutter="0"/></w:sectPr></w:body></w:document>')

    def style(sid, name, size, color="1F3A5F", extra=""):
        return (f'<w:style w:type="paragraph" w:styleId="{sid}"><w:name w:val="{name}"/><w:basedOn w:val="Normal"/>'
                f'<w:pPr><w:spacing w:before="160" w:after="60"/>{extra}</w:pPr><w:rPr><w:b/><w:color w:val="{color}"/><w:sz w:val="{size}"/></w:rPr></w:style>')
    styles = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {ns}>'
              '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:pPr><w:spacing w:after="40"/></w:pPr>'
              '<w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="21"/></w:rPr></w:style>'
              + style("Heading1", "heading 1", 36) + style("Heading2", "heading 2", 24, extra='<w:pBdr><w:bottom w:val="single" w:sz="4" w:space="1" w:color="A6D8F7"/></w:pBdr>')
              + style("Heading3", "heading 3", 22)
              + '<w:style w:type="paragraph" w:styleId="ListBullet"><w:name w:val="List Bullet"/><w:basedOn w:val="Normal"/><w:pPr><w:ind w:left="284" w:hanging="284"/></w:pPr></w:style>'
              '</w:styles>')
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                     '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                     '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
                     '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            '</Relationships>')
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{escape(title)}</dc:title></cp:coreProperties>')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        z.writestr("word/styles.xml", styles)
        z.writestr("docProps/core.xml", core)
    return buffer.getvalue()


def _norm(text):
    return re.sub(r"\s+", " ", text.replace("–", "-").replace("—", "-")).strip().lower()


def recheck_export(markdown, title="CV"):
    """Export the CV to DOCX, extract the text again, and compare it with what was intended."""
    data = markdown_to_docx(markdown, title)
    extracted = docx_text(data)
    intended = plain_lines(markdown)
    got = _norm(extracted)
    lost = [line for line in intended if _norm(line) not in got]
    headings = [re.sub(r"^\s*#+\s*", "", l).replace("**", "").strip() for l in (markdown or "").splitlines() if re.match(r"^\s*#{1,3}\s", l)]
    lost_headings = [h for h in headings if _norm(h) not in got]
    intended_text = "\n".join(intended)
    checks = {
        "lines_intended": len(intended),
        "lines_found": len(intended) - len(lost),
        "headings_found": f"{len(headings) - len(lost_headings)}/{len(headings)}",
        "date_ranges_intended": len(DATE_RANGE_RE.findall(intended_text)),
        "date_ranges_found": len(DATE_RANGE_RE.findall(extracted)),
        "email_found": bool(EMAIL_RE.search(extracted)) or not EMAIL_RE.search(intended_text),
        "phone_found": bool(PHONE_RE.search(extracted)) or not PHONE_RE.search(intended_text),
    }
    fields = extract_fields(extracted)
    problems = []
    if lost:
        problems.append(f"{len(lost)} line(s) were not found in the exported file: " + "; ".join(lost[:3]))
    if lost_headings:
        problems.append("Missing headings: " + ", ".join(lost_headings))
    if checks["date_ranges_found"] < checks["date_ranges_intended"]:
        problems.append("Some employment dates were not readable after export.")
    if not checks["email_found"] or not checks["phone_found"]:
        problems.append("Contact details were not readable after export.")
    if not EMAIL_RE.search(intended_text):
        problems.append("The CV itself has no email address.")
    status = "good" if not problems else ("issue" if lost or not checks["email_found"] else "caution")
    return {"status": status, "format": "docx", "checks": checks, "problems": problems, "extracted_fields": fields}, data


def _squash(text):
    return re.sub(r"[^a-z0-9+#äöüß]", "", (text or "").lower())


def keyword_coverage(text, keywords):
    """Plain, repeatable check (no AI): which job keywords appear in `text`, ignoring case, spaces and hyphens."""
    squashed = _squash(text)
    keywords = [k for k in dict.fromkeys(k.strip() for k in keywords or []) if k]
    found = [k for k in keywords if _squash(k) and _squash(k) in squashed]
    return {"found": found, "missing": [k for k in keywords if k not in found],
            "score": round(100 * len(found) / len(keywords)) if keywords else None}
