"""ATS audit on real (generated) PDF and DOCX files, export re-check, and candidate memory."""
import base64
import copy
import io
import zipfile

import pytest
from fastapi.testclient import TestClient

import ats_audit
import memory
import openai_agent
import server

CV_LINES = ["Jane Doe", "Data Analyst", "Berlin, Germany | jane.doe@example.com | +49 151 2345678", "Experience",
            "Data Analyst, Acme GmbH, 03/2022 - 05/2024", "Built Power BI dashboards with SQL", "Education",
            "MSc Data Science, TU Berlin, 2019 - 2021", "Skills", "SQL, Python, Power BI", "Languages", "German B2, English C1"]


def make_pdf(items, image=False):
    """A minimal real PDF. items = [(x, y, text)] drawn in that order."""
    def esc(t):
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    ops = "".join(f"BT /F1 11 Tf {x} {y} Td ({esc(t)}) Tj ET\n" for x, y, t in items)
    if image:
        ops += "q 500 0 0 700 50 50 cm /Im1 Do Q\n"
    stream = ops.encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >>"
        + (b" /XObject << /Im1 6 0 R >>" if image else b"") + b" >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    if image:
        objects.append(b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8 /Length 1 >>\nstream\n\x80\nendstream")
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, obj in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, xref))
    return out.getvalue()


def single_column():
    return [(50, 800 - 20 * i, line) for i, line in enumerate(CV_LINES)]


def make_docx(body_xml, header_xml=None, footer_xml=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="w"><w:body>{body_xml}</w:body></w:document>')
        if header_xml:
            z.writestr("word/header1.xml", f"<w:hdr>{header_xml}</w:hdr>")
        if footer_xml:
            z.writestr("word/footer1.xml", f"<w:ftr>{footer_xml}</w:ftr>")
    return buf.getvalue()


def para(text, style=None):
    s = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{s}<w:r><w:t>{text}</w:t></w:r></w:p>"


def docx_cv(skip=()):
    heads = {"Experience", "Education", "Skills", "Languages"}
    return "".join(para(l, "Heading2" if l in heads else None) for l in CV_LINES if l not in skip)


# ---------------- D. ATS ----------------

def test_text_pdf_single_column_is_good():
    r = ats_audit.audit_file("cv.pdf", make_pdf(single_column()))
    assert r["parseability_status"] == "good", r
    f = r["extracted_fields"]
    assert f["name"] == "Jane Doe" and f["email"] and f["phone"] and f["location"] and f["professional_title"]
    assert f["employment_date_ranges"] >= 1 and f["sections"]["experience"] and f["sections"]["education"]
    assert r["stats"]["pages"] == 1 and r["stats"]["image_only_pages"] == 0


def test_scanned_pdf_is_an_issue():
    r = ats_audit.audit_file("scan.pdf", make_pdf([], image=True))
    assert r["parseability_status"] == "issue" and r["ats_document_status"] == "issue"
    assert r["stats"]["image_only_pages"] == 1 and any("scanned" in e for e in r["extraction_issues"])


def test_multi_column_pdf_is_caution_not_failure():
    left = [(40, 800 - 20 * i, l) for i, l in enumerate(CV_LINES[:6])] + [(40, 680 - 20 * i, f"Left detail line {i}") for i in range(8)]
    right = [(330, 800 - 20 * i, l) for i, l in enumerate(CV_LINES[6:])] + [(330, 680 - 20 * i, f"Right detail line {i}") for i in range(8)]
    r = ats_audit.audit_file("cv.pdf", make_pdf(left + right))
    assert r["parseability_status"] == "caution" and r["stats"]["pages_with_possible_columns"] == 1
    assert any("risk, not a certain failure" in f for f in r["formatting_issues"])


def test_wrong_reading_order_is_flagged():
    body = [(50, 800 - 20 * i, l) for i, l in enumerate(CV_LINES) if "@" not in l]
    filler = [(50, 500 - 14 * i, f"Responsible for reporting and analysis task number {i}") for i in range(20)]
    sidebar_last = [(50, 100, "jane.doe@example.com | +49 151 2345678")]
    r = ats_audit.audit_file("cv.pdf", make_pdf(body + filler + sidebar_last))
    assert any("reading order" in e for e in r["extraction_issues"]) and r["parseability_status"] == "caution"


def test_missing_contact_information():
    lines = [(50, 800 - 20 * i, l) for i, l in enumerate(CV_LINES) if "@" not in l]
    r = ats_audit.audit_file("cv.pdf", make_pdf(lines))
    assert r["ats_document_status"] == "issue"
    assert any("email" in e for e in r["extraction_issues"]) and any("phone" in e for e in r["extraction_issues"])


def test_docx_single_column_good_and_with_tables():
    good = ats_audit.audit_file("cv.docx", make_docx(docx_cv()))
    assert good["parseability_status"] == "good" and good["stats"]["heading_styles"] == 4
    table = make_docx(docx_cv() + "<w:tbl><w:tr><w:tc>" + para("SQL") + "</w:tc></w:tr></w:tbl>")
    r = ats_audit.audit_file("cv.docx", table)
    assert r["parseability_status"] == "caution" and r["stats"]["tables"] == 1


def test_docx_contact_only_in_header_and_text_box_and_columns():
    body = docx_cv(skip=("Berlin, Germany | jane.doe@example.com | +49 151 2345678",))
    r = ats_audit.audit_file("cv.docx", make_docx(body, header_xml=para("jane.doe@example.com +49 151 2345678"), footer_xml=para("Page 1")))
    assert r["stats"]["header_text"] and r["stats"]["footer_text"]
    assert any("header/footer" in e for e in r["extraction_issues"]) and r["parseability_status"] == "caution"
    boxed = make_docx(docx_cv() + "<w:txbxContent>" + para("Skills box") + "</w:txbxContent>" + '<w:sectPr><w:cols w:num="2"/></w:sectPr>')
    r = ats_audit.audit_file("cv.docx", boxed)
    assert r["stats"]["text_boxes"] == 1 and r["stats"]["multi_column_sections"] is True


def test_not_assessed_without_file(fresh_db):
    r = TestClient(server.app).get("/api/resume/ats").json()
    assert r["ats_document_status"] == "not_assessed" and r["parseability_status"] == "not_assessed"


def test_upload_stores_original_file_and_audits(fresh_db):
    c = TestClient(server.app)
    data = base64.b64encode(make_pdf(single_column())).decode()
    up = c.post("/api/resume/file", json={"name": "cv.pdf", "data": data}).json()
    assert "Jane Doe" in up["text"] and up["ats"]["parseability_status"] == "good"
    assert c.get("/api/resume/ats").json()["file_name"] == "cv.pdf"
    c.delete("/api/resume/file")
    assert c.get("/api/resume/ats").json()["ats_document_status"] == "not_assessed"


def test_final_export_recheck():
    md = ("# Jane Doe\nData Analyst\nBerlin | jane.doe@example.com | +49 151 2345678\n## Experience\n"
          "**Data Analyst**, Acme GmbH, 03/2022 – 05/2024\n- Built Power BI dashboards with SQL & Python\n## Education\nMSc, TU Berlin, 2019 – 2021")
    check, data = ats_audit.recheck_export(md)
    assert check["status"] == "good", check
    assert check["checks"]["lines_found"] == check["checks"]["lines_intended"] and check["checks"]["headings_found"] == "3/3"
    assert check["checks"]["date_ranges_found"] == check["checks"]["date_ranges_intended"] == 2
    z = zipfile.ZipFile(io.BytesIO(data))
    assert {"word/document.xml", "word/styles.xml", "[Content_Types].xml"} <= set(z.namelist())
    assert "<w:tbl>" not in z.read("word/document.xml").decode()
    audit = ats_audit.audit_file("export.docx", data)
    assert audit["parseability_status"] == "good"
    no_contact, _ = ats_audit.recheck_export("# Jane Doe\n## Experience\n- Did things")
    assert no_contact["status"] != "good" and any("no email" in p for p in no_contact["problems"])


# ---------------- E. Memory ----------------

JD_DATA = "Data Analyst: you write SQL, build Power BI dashboards and do reporting for stakeholders in Berlin. " * 3
RESUME = "Jane Doe | Data Analyst | jane@example.com\nSkills: SQL, Power BI, Figma. German B2, English C1.\n" * 2
ANALYSIS = {"is_job_posting": True, "job_title": "Data Analyst", "company": "Acme", "location": "Berlin", "fit_score": 70,
            "interview_chance": 40, "chance_label": "Moderate", "verdict": "v", "skill_match": 70, "experience_match": 70,
            "education_match": 70, "keyword_match": 70, "matched_skills": ["SQL", "Power BI"], "missing_skills": ["dbt"],
            "strengths": [], "gaps": [], "improvements": [], "ats_keywords": []}


@pytest.fixture
def mem_client(fresh_db, monkeypatch):
    # The job analysis comes from the OpenAI agent (mocked); `prompts` records what it was sent.
    def fake_ask(instructions, prompt, schema, name, max_output_tokens=None):
        fake_ask.prompts.append(prompt)
        return copy.deepcopy(ANALYSIS)
    fake_ask.prompts = []
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.setattr(openai_agent, "ask", fake_ask)
    server.set_setting("openai_consent", "1")
    c = TestClient(server.app)
    c.fake_ask = fake_ask
    c.put("/api/resume", json={"text": RESUME})
    return c


def facts(c, status=None):
    return [f for f in c.get("/api/memory").json()["facts"] if status is None or f["status"] == status]


def test_analysis_suggests_pending_facts_never_missing_skills(mem_client):
    app = mem_client.post("/api/analyze", json={"job_description": JD_DATA}).json()
    assert app["suggested_facts"] >= 3
    pending = facts(mem_client, "pending")
    values = {f["value"] for f in pending}
    assert {"SQL", "Power BI", "German B2", "English C1"} <= values and "dbt" not in values
    assert all(f["source"] == "document_supported" for f in pending)
    assert facts(mem_client, "approved") == [], "nothing is approved automatically"
    assert "<candidate_profile>" not in mem_client.fake_ask.prompts[0], "pending facts are not sent"


def test_approve_reject_and_retrieval(mem_client):
    mem_client.post("/api/analyze", json={"job_description": JD_DATA})
    by_value = {f["value"]: f for f in facts(mem_client)}
    mem_client.patch(f"/api/memory/facts/{by_value['SQL']['id']}", json={"status": "approved"})
    mem_client.patch(f"/api/memory/facts/{by_value['Power BI']['id']}", json={"status": "rejected"})
    mem_client.post("/api/memory/facts", json={"category": "skill", "value": "Figma", "evidence": "design course"})
    mem_client.post("/api/memory/facts", json={"category": "language", "value": "German B2 (Goethe)"})
    # A rejected fact is not suggested again; an approved one is used for a related job only.
    mem_client.post("/api/analyze", json={"job_description": JD_DATA})
    assert next(f for f in facts(mem_client) if f["value"] == "Power BI")["status"] == "rejected"
    prompt = mem_client.fake_ask.prompts[-1]
    assert "<candidate_profile>" in prompt and "skill: SQL" in prompt and "German B2 (Goethe)" in prompt
    assert "Figma" not in prompt.split("<candidate_profile>")[1], "unrelated facts must stay out"
    assert "Power BI (evidence" not in prompt.split("<candidate_profile>")[1], "rejected facts must stay out"
    app = mem_client.get("/api/applications").json()[0]
    full = mem_client.get(f"/api/applications/{app['id']}").json()
    assert {m["value"] for m in full["memory_used"]} >= {"SQL", "German B2 (Goethe)"}


def test_update_without_duplicates_and_delete(mem_client):
    a = mem_client.post("/api/memory/facts", json={"category": "skill", "value": "Power BI"}).json()
    again = mem_client.post("/api/memory/facts", json={"category": "skill", "value": "power bi"}).json()
    assert again["id"] == a["id"] and len(facts(mem_client)) == 1
    b = mem_client.post("/api/memory/facts", json={"category": "skill", "value": "PowerBI"}).json()
    fixed = mem_client.patch(f"/api/memory/facts/{b['id']}", json={"value": "Power BI"}).json()
    assert len(facts(mem_client)) == 1 and fixed["source"] == "candidate_provided"
    assert mem_client.delete(f"/api/memory/facts/{fixed['id']}").status_code == 200
    assert facts(mem_client) == []
    assert mem_client.post("/api/memory/facts", json={"category": "nonsense", "value": "x"}).status_code == 400


def test_delete_all_and_disable_memory(mem_client):
    mem_client.post("/api/memory/facts", json={"category": "skill", "value": "SQL"})
    app = mem_client.post("/api/analyze", json={"job_description": JD_DATA}).json()
    mem_client.post(f"/api/applications/{app['id']}/outcomes", json={"outcome": "applied", "date": "2026-12-01"})
    assert mem_client.delete("/api/memory").status_code == 200
    m = mem_client.get("/api/memory").json()
    assert m["facts"] == [] and m["feedback"] == [] and m["insights"]["applications_with_outcomes"] == 0
    assert mem_client.get(f"/api/applications/{app['id']}").status_code == 200, "applications stay"

    mem_client.post("/api/memory/facts", json={"category": "skill", "value": "SQL"})
    mem_client.put("/api/settings/agents", json={"memory_enabled": False})
    out = mem_client.post("/api/analyze", json={"job_description": JD_DATA}).json()
    assert out["suggested_facts"] == 0 and "<candidate_profile>" not in mem_client.fake_ask.prompts[-1]


def test_outcomes_and_insights_show_sample_sizes(mem_client):
    app = mem_client.post("/api/analyze", json={"job_description": JD_DATA}).json()
    out = mem_client.post(f"/api/applications/{app['id']}/outcomes", json={"outcome": "applied", "date": "2026-12-01"}).json()
    assert out["status"] == "Applied" and out["applied_on"] == "2026-12-01"
    out = mem_client.post(f"/api/applications/{app['id']}/outcomes", json={"outcome": "interview_invited", "notes": "Call Mon"}).json()
    assert out["status"] == "Interview" and len(out["outcomes"]) == 2
    assert mem_client.post(f"/api/applications/{app['id']}/outcomes", json={"outcome": "ghosted"}).status_code == 400
    ins = mem_client.get("/api/memory").json()["insights"]
    row = next(r for r in ins["by_fit"] if r["group"] == "Fit 70+")
    assert row == {"group": "Fit 70+", "applications": 1, "interviews": 1, "rate": 100}
    assert "not proof" in ins["note"]
    oid = out["outcomes"][0]["id"]
    assert mem_client.delete(f"/api/outcomes/{oid}").status_code == 200


def test_export_and_feedback_preference(mem_client):
    mem_client.post("/api/memory/facts", json={"category": "writing_style", "value": "Short bullets, no adjectives"})
    with server.db() as conn:
        fb = memory.add_feedback(conn, None, "rejected_change", "Removed my thesis", "Keep thesis")
    mem_client.patch(f"/api/memory/feedback/{fb['id']}", json={"persistent": True})
    with server.db() as conn:
        prefs = memory.style_preferences(conn)
    assert "Short bullets, no adjectives" in prefs and "Removed my thesis" in prefs
    r = mem_client.get("/api/memory/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    data = r.json()
    assert data["facts"][0]["value"] == "Short bullets, no adjectives" and data["feedback"][0]["persistent"] == 1
