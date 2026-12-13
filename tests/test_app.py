"""API tests with the AI replaced by fixed answers. Run: .venv\\Scripts\\python.exe -m pytest tests"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["JOBPORTAL_STORAGE"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient

import ai
import openai_agent
import server

RESUME = "Jane Doe · jane@example.com\nData Analyst with 3 years of SQL, Python and Power BI experience. " * 3
JD = "We are hiring a Data Analyst. You will build dashboards in Power BI, write SQL, and work with stakeholders. " * 3

ANALYSIS = {
    "is_job_posting": True, "job_title": "Data Analyst", "company": "Acme", "location": "Berlin",
    "fit_score": 82, "interview_chance": 140, "chance_label": "Strong", "verdict": "Good match.",
    "skill_match": 80, "experience_match": 75, "education_match": 90, "keyword_match": 70,
    "matched_skills": ["SQL"], "missing_skills": ["dbt"], "strengths": ["s"], "gaps": ["g"],
    "improvements": ["i"], "ats_keywords": ["SQL", "Power BI"],
}


@pytest.fixture
def client(monkeypatch):
    # Analysis comes from the OpenAI agent, writing from the Anthropic agent; both mocked.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    def fake_openai(instructions, prompt, schema, name, max_output_tokens=None):
        if name != "job_analysis":  # the CV check isn't part of these tests; documents must still save
            raise openai_agent.AgentError("not mocked here")
        return dict(ANALYSIS)
    monkeypatch.setattr(openai_agent, "ask", fake_openai)
    server.init_db()
    server.set_setting("openai_consent", "1")

    def fake_ask(system, prompt, schema, effort="medium"):
        if schema is ai.OUTREACH_SCHEMA:
            fake_ask.last_prompt = prompt
            return {"subject": "Data Analyst role", "email": "Dear Priya,\n\nHello.", "short_message": "Hi Priya!"}
        return {"cv": "# Jane Doe", "cover_letter": "Dear Hiring Manager", "notes": ["n"]}
    monkeypatch.setattr(ai, "ask", fake_ask)
    client = TestClient(server.app)
    client.fake_ask = fake_ask
    return client


def test_extract_contacts():
    jd = """Data Analyst at Acme. Salary 50000-60000 per year, job ID 2024123456.
    Send your CV to Priya.Sharma@Acme.com or careers@acme.com. Questions? Call +91 98765 43210
    or WhatsApp: 98765 12345. Office phone (020) 2345-6789. Experience 2021 - 2023.
    Apply again: priya.sharma@acme.com"""
    found = server.extract_contacts(jd)
    emails = [c["value"] for c in found if c["kind"] == "email"]
    phones = [c["value"] for c in found if c["kind"] == "phone"]
    assert emails == ["priya.sharma@acme.com", "careers@acme.com"]  # lower-cased, no duplicates
    assert phones == ["+91 98765 43210", "98765 12345", "(020) 2345-6789"]  # salary, ID and years skipped
    assert all(c["source"] == "job" for c in found)


def test_contacts_and_outreach(client):
    client.put("/api/resume", json={"text": RESUME})
    jd = JD + " Contact our recruiter at hr@acme.com or call +49 30 1234567."
    app = client.post("/api/analyze", json={"job_description": jd}).json()
    assert [c["value"] for c in app["contacts"]] == ["hr@acme.com", "+49 30 1234567"]
    listed = client.get("/api/applications").json()
    assert listed[0]["contacts"] and "outreach" not in listed[0]

    contacts = app["contacts"] + [{"kind": "email", "value": "Priya@Example.com", "name": "Priya", "source": "manual"}]
    updated = client.patch(f"/api/applications/{app['id']}", json={"contacts": contacts}).json()
    assert updated["contacts"][-1] == {"kind": "email", "value": "priya@example.com", "name": "Priya", "source": "manual"}
    bad = client.patch(f"/api/applications/{app['id']}", json={"contacts": [{"kind": "email", "value": "not-an-email"}]})
    assert bad.status_code == 400
    bad = client.patch(f"/api/applications/{app['id']}", json={"contacts": [{"kind": "phone", "value": "call me"}]})
    assert bad.status_code == 400

    out = client.post(f"/api/applications/{app['id']}/outreach", json={"contact_name": "Priya"}).json()
    assert out["outreach"]["subject"] == "Data Analyst role"
    assert "Contact name: Priya" in client.fake_ask.last_prompt
    done = client.patch(f"/api/applications/{app['id']}", json={"contacted_on": "2026-11-25"}).json()
    assert done["contacted_on"] == "2026-11-25"
    edited = {"subject": "My subject", "email": "My edited email", "short_message": "Hi"}
    assert client.patch(f"/api/applications/{app['id']}", json={"outreach": edited}).json()["outreach"] == {**edited, "follow_up": ""}


def test_old_database_gets_contact_columns(tmp_path, monkeypatch):
    import sqlite3
    old = tmp_path / "jobportal.db"
    conn = sqlite3.connect(old)
    conn.executescript("""create table settings (key text primary key, value text not null);
        create table applications (id integer primary key, title text not null default '', company text not null default '',
        location text not null default '', url text not null default '', job_description text not null, fit_score integer,
        interview_chance integer, analysis text, cv text not null default '', cover_letter text not null default '',
        doc_notes text not null default '[]', status text not null default 'Saved', applied_on text not null default '',
        notes text not null default '', created_at real not null, updated_at real not null);
        insert into applications (job_description, created_at, updated_at) values ('Email jobs@old.com to apply.', 1, 1);""")
    conn.commit(); conn.close()
    monkeypatch.setattr(server, "STORAGE", tmp_path)
    monkeypatch.setattr(server, "DB_PATH", old)
    server.init_db()
    row = server.row_to_app(server.load_app(1))
    assert row["contacts"][0]["value"] == "jobs@old.com" and row["contacted_on"] == "" and row["outreach"] is None


def test_analyze_needs_resume(client):
    server.set_setting("resume", "")
    r = client.post("/api/analyze", json={"job_description": JD})
    assert r.status_code == 400 and "resume" in r.json()["detail"].lower()


def test_full_flow(client):
    assert client.put("/api/resume", json={"text": RESUME}).status_code == 200
    app = client.post("/api/analyze", json={"job_description": JD, "url": "https://example.com/job"}).json()
    assert app["title"] == "Data Analyst" and app["fit_score"] == 82
    assert app["interview_chance"] == 100  # clamped to 0-100

    docs = client.post(f"/api/applications/{app['id']}/documents").json()
    assert docs["cv"].startswith("# Jane") and docs["doc_notes"] == ["n"]

    updated = client.patch(f"/api/applications/{app['id']}", json={"status": "Applied"}).json()
    assert updated["status"] == "Applied" and updated["applied_on"]
    assert client.patch(f"/api/applications/{app['id']}", json={"status": "Nope"}).status_code == 400

    stats = client.get("/api/stats").json()
    assert stats["by_status"]["Applied"] >= 1 and stats["sent"] >= 1
    listed = client.get("/api/applications").json()
    assert "job_description" not in listed[0] and listed[0]["has_documents"]

    assert client.delete(f"/api/applications/{app['id']}").status_code == 200
    assert client.get(f"/api/applications/{app['id']}").status_code == 404


def test_fetch_blocks_private_addresses(client):
    r = client.post("/api/fetch-job", json={"url": "http://127.0.0.1:8110/"})
    assert r.status_code == 400
    assert client.post("/api/fetch-job", json={"url": "file:///etc/passwd"}).status_code == 400


def test_short_job_description(client):
    client.put("/api/resume", json={"text": RESUME})
    assert client.post("/api/analyze", json={"job_description": "too short"}).status_code == 400


def test_job_page_prefers_main_area():
    body = "We need a Data Analyst who writes SQL and builds Power BI dashboards for the sales team. " * 5
    page = (
        "<html><head><title>Job</title></head><body>"
        "<header><ul><li><a href='/'></a></li><li></li><li>Menu</li></ul></header>"
        "<div class='sidebar'><ul><li>Donate</li><li></li></ul></div>"
        f"<section role='main'><h1>Data Analyst</h1><section><p>{body}</p></section><ul><li>SQL</li><li></li></ul></section>"
        "<div><ul><li>Sponsor A</li><li></li></ul></div>"
        "</body></html>"
    )
    text = server.job_from_html(page)["text"]
    assert text.startswith("Data Analyst") and "• SQL" in text
    assert "Donate" not in text and "Sponsor" not in text and "Menu" not in text
    assert all(line.strip() != "•" for line in text.splitlines())


def test_docx_resume():
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>Jane Doe</w:t></w:r></w:p><w:p><w:r><w:t>SQL &amp; Python</w:t></w:r></w:p></w:document>")
    text = server.resume_from_file("cv.docx", buf.getvalue())
    assert "Jane Doe" in text and "SQL & Python" in text
