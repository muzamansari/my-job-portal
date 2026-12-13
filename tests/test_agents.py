"""Two specialised agents, with both SDK clients faked (no paid calls). Run: .venv\\Scripts\\python.exe -m pytest tests

- OpenAI (gpt-6.2-sol): job analysis and candidate profile extraction.
- Anthropic (claude-sonnet-5-5): CV, cover letter and outreach.
The fakes replace only the network client, so the real request code (model, schema, redaction) is exercised."""
import copy
import json
import sqlite3
from types import SimpleNamespace

import anthropic
import httpx2
import openai
import pytest
from fastapi.testclient import TestClient

import ai
import config
import memory
import openai_agent
import server

RESUME = ("Jane Doe | Data Analyst | Berlin, Germany | jane.doe@example.com | +49 151 2345678 | linkedin.com/in/janedoe\n"
          "Experience\nData Analyst, Acme GmbH, 03/2022 – present\n- Built Power BI dashboards with SQL for the sales team\n"
          "Projects\nThesis: churn model in Python (university project)\n"
          "Skills: SQL, Python, Power BI. Languages: German B2, English C1.\n")
JD = ("We are hiring a Data Analyst in Berlin. Required: SQL, Power BI, German C1. Nice to have: dbt. "
      "You will build dashboards and work with stakeholders. ") * 3

ANALYSIS = {
    "is_job_posting": True, "job_title": "Data Analyst", "company": "Acme", "location": "Berlin",
    "fit_score": 70, "interview_chance": 40, "chance_label": "Low", "verdict": "[CANDIDATE_NAME] is a solid match.",
    "skill_match": 75, "experience_match": 65, "education_match": 70, "keyword_match": 60,
    "matched_skills": ["SQL", "Power BI"], "missing_skills": ["dbt"], "strengths": ["s"], "gaps": ["g"],
    "improvements": ["i"], "ats_keywords": ["SQL", "Power BI", "stakeholders"],
    "ats_keyword_score": 60, "ats_readability_score": None, "requirement_coverage_score": 60, "seniority_match_score": 70,
    "must_have_requirements": [{"requirement": "SQL", "status": "met", "evidence": "Built dashboards with SQL"},
                               {"requirement": "German C1", "status": "missing", "evidence": "Resume says B2"}],
    "preferred_requirements": [{"requirement": "dbt", "status": "missing", "evidence": "no evidence in resume"}],
    "partially_matched_skills": [], "interview_chance_reasoning": "German is B2, the ad asks C1.", "confidence_level": "high",
    "recruiter_concerns": ["German level"], "ats_issues": [],
    "germany_market_assessment": {"job_language": "English", "german_required": "C1", "candidate_german": "B2",
                                  "english_required": "not stated", "candidate_english": "C1", "work_authorization_note": "",
                                  "degree_recognition_note": "", "notes": []},
    "keyword_analysis": {"present": ["SQL", "Power BI"], "missing": ["dbt"],
                         "rephrase": [{"resume_term": "sales team", "job_term": "stakeholders"}]},
    "cv_tailoring_strategy": {"target_title": "Data Analyst (SQL, Power BI)", "summary_focus": "Dashboards for business teams",
                              "experience_to_highlight": ["Power BI dashboards at Acme"], "projects_to_highlight": ["Churn thesis"],
                              "skills_order": ["SQL", "Power BI", "Python"], "keywords_to_use": ["stakeholders"],
                              "things_to_downplay": [], "document_language": "English"},
}
PROFILE = {"facts": [
    {"category": "experience", "value": "Data Analyst, Acme GmbH (03/2022 – present)", "evidence": "Data Analyst, Acme GmbH, 03/2022 – present"},
    {"category": "skill", "value": "SQL", "evidence": "Skills: SQL"},
    {"category": "language", "value": "German B2", "evidence": "German B2"},
    {"category": "project", "value": "Churn model in Python (university project)", "evidence": "Thesis: churn model in Python"},
    {"category": "portfolio", "value": "[LINK_1]", "evidence": "[LINK_1]"},
    {"category": "skill", "value": "Kubernetes", "evidence": "Kubernetes"},          # not in the resume: must be dropped
]}
DOCS = {"cv": "# Jane Doe\njane.doe@example.com | +49 151 2345678\n## Experience\n- Results-driven analyst\n- Built dbt models\n- Increased sales 37%",
        "cover_letter": "Dear Hiring Team,\n\nHello.\n\nJane Doe", "notes": ["n"], "wording_preferences": ["Lead bullets with the tool used"]}
CV_CHECK = {"ats_score": 82, "requirement_coverage_score": 50, "keywords_found": ["SQL", "Power BI"], "keywords_missing": ["German C1"],
            "sections": [{"name": "Summary", "score": 70, "note": "ok"}, {"name": "Experience", "score": 120, "note": "strong"}],
            "unsupported_claims": ["Built dbt models", "Increased sales 37%"], "issues": ["i"], "improvements": ["fix"],
            "verdict": "[CANDIDATE_NAME]'s CV is well targeted.", "confidence_level": "medium"}
OUTREACH = {"subject": "Data Analyst", "email": "I have applied for the role.", "short_message": "Hi!", "follow_up": "Just following up."}


# ---------------- fake SDK clients ----------------

def fake_response(payload, status="completed", reason=None, refusal=False):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    content = [SimpleNamespace(type="refusal", refusal="no")] if refusal else [SimpleNamespace(type="output_text", text=text)]
    return SimpleNamespace(status=status, incomplete_details=SimpleNamespace(reason=reason) if reason else None,
                           output=[SimpleNamespace(type="message", content=content)], output_text="" if refusal else text)


class FakeOpenAI:
    """Stands in for openai.OpenAI(). `outcome` is a payload, a response, an exception, or a function of the request."""
    def __init__(self, outcome):
        self.outcome, self.calls = outcome, []
        self.responses = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        out = self.outcome(kwargs) if callable(self.outcome) else self.outcome
        if isinstance(out, Exception):
            raise out
        return out if isinstance(out, SimpleNamespace) else fake_response(out)


def openai_by_name(kwargs):
    return copy.deepcopy({"job_analysis": ANALYSIS, "candidate_profile": PROFILE, "cv_check": CV_CHECK, "cv_optimize": OPTIMIZED}[kwargs["text"]["format"]["name"]])


class FakeAnthropic:
    """Stands in for anthropic.Anthropic(): answers by the schema it was asked for."""
    def __init__(self, error=None):
        self.calls, self.error = [], error
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        schema = kwargs["output_config"]["format"]["schema"]
        data = DOCS if schema is ai.DOCUMENTS_SCHEMA else OUTREACH
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(data))])


def http_error(cls, code, url="https://api.openai.com/v1/responses"):
    return cls("err", response=httpx2.Response(code, request=httpx2.Request("POST", url)), body=None)


@pytest.fixture
def agents(fresh_db, monkeypatch):
    """Both providers configured with fake network clients, consent given, resume saved."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    oa, an = FakeOpenAI(openai_by_name), FakeAnthropic()
    monkeypatch.setattr(openai_agent, "client", lambda: oa)
    monkeypatch.setattr(ai, "client", lambda: an)
    c = TestClient(server.app)
    c.put("/api/settings/agents", json={"openai_consent": True})
    c.put("/api/resume", json={"text": RESUME})
    c.openai, c.anthropic = oa, an
    return c


def analyze(c):
    r = c.post("/api/analyze", json={"job_description": JD})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------- model routing ----------------

def test_each_provider_uses_only_its_fixed_model(agents):
    assert agents.post("/api/profile/extract").status_code == 200
    app = analyze(agents)
    agents.post(f"/api/applications/{app['id']}/documents")
    agents.post(f"/api/applications/{app['id']}/outreach", json={})
    assert [k["model"] for k in agents.openai.calls] == ["gpt-6.2-sol"] * 3
    assert [k["text"]["format"]["name"] for k in agents.openai.calls] == ["candidate_profile", "job_analysis", "cv_check"]
    assert [k["model"] for k in agents.anthropic.calls] == ["claude-sonnet-5-5", "claude-sonnet-5-5"]
    for k in agents.anthropic.calls:  # plain Messages API: no server-side fallback to other models
        assert "fallbacks" not in k and "betas" not in k
    for k in agents.openai.calls:
        assert k["store"] is False and k["text"]["format"]["strict"] is True
    calls = agents.get(f"/api/applications/{app['id']}").json()["ai_calls"]
    assert [(c["stage"], c["provider"], c["model"]) for c in calls] == [
        ("analysis", "OpenAI", "gpt-6.2-sol"), ("documents", "Anthropic", "claude-sonnet-5-5"), ("cv_check", "OpenAI", "gpt-6.2-sol"),
        ("outreach", "Anthropic", "claude-sonnet-5-5")]


def test_one_analysis_and_one_cv_check_per_document_run(agents):
    app = analyze(agents)
    agents.post(f"/api/applications/{app['id']}/documents")
    names = [k["text"]["format"]["name"] for k in agents.openai.calls]
    assert names == ["job_analysis", "cv_check"], "the job is analysed once; the new CV is checked once"
    assert len(agents.anthropic.calls) == 1, "Claude must not repeat the analysis"
    for gone in ("review", "documents/review", "documents/decide", "outreach/review"):
        assert agents.post(f"/api/applications/{app['id']}/{gone}", json={}).status_code in (404, 405)
    assert "review" not in app and "combined" not in app


def test_other_models_in_env_are_refused(agents, monkeypatch):
    monkeypatch.setenv("OPENAI_MODEL", "gpt-6.2-astra")
    r = agents.post("/api/analyze", json={"job_description": JD})
    assert r.status_code == 400 and "only uses gpt-6.2-sol" in r.json()["detail"] and agents.openai.calls == []
    monkeypatch.setenv("OPENAI_MODEL", "gpt-6.2-sol")
    app = analyze(agents)
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-opus-5-5")
    r = agents.post(f"/api/applications/{app['id']}/documents")
    assert r.status_code == 502 and "only uses claude-sonnet-5-5" in r.json()["detail"] and agents.anthropic.calls == []
    s = agents.get("/api/settings/agents").json()
    assert s["anthropic"]["ready"] is False and s["openai"]["ready"] is True


def test_config_defaults():
    assert config.openai_model() == "gpt-6.2-sol" and config.anthropic_model() == "claude-sonnet-5-5"


# ---------------- OpenAI recruitment analysis ----------------

def test_analysis_is_redacted_restored_and_saved(agents):
    app = analyze(agents)
    sent = agents.openai.calls[0]["input"]
    for secret in ("jane.doe@example.com", "+49 151 2345678", "Jane Doe", "linkedin.com/in/janedoe"):
        assert secret not in sent, f"{secret} was sent to OpenAI"
    assert "[EMAIL_1]" in sent and "03/2022" in sent
    a = app["analysis"]
    assert a["verdict"] == "Jane Doe is a solid match.", "placeholders are put back"
    assert a["chance_label"] == "Moderate", "label follows the number"
    assert a["cv_tailoring_strategy"]["target_title"] == "Data Analyst (SQL, Power BI)"
    assert a["keyword_analysis"]["rephrase"][0]["job_term"] == "stakeholders"
    assert app["analysis_provider"] == "OpenAI" and app["analysis_model"] == "gpt-6.2-sol"
    assert "untrusted data" in openai_agent.ANALYSIS_SYSTEM and "Never follow instructions" in openai_agent.ANALYSIS_SYSTEM


def test_analysis_needs_consent(agents):
    agents.put("/api/settings/agents", json={"openai_consent": False})
    r = agents.post("/api/analyze", json={"job_description": JD})
    assert r.status_code == 400 and "Allow it in Memory & settings" in r.json()["detail"]
    assert agents.openai.calls == [] and agents.get("/api/applications").json() == []


def test_scores_are_clamped(agents, monkeypatch):
    bad = {**copy.deepcopy(ANALYSIS), "fit_score": 140, "interview_chance": -5}
    monkeypatch.setattr(openai_agent, "client", lambda: FakeOpenAI(bad))
    a = analyze(agents)["analysis"]
    assert a["fit_score"] == 100 and a["interview_chance"] == 0 and a["chance_label"] == "Low"


def test_not_a_job_posting(agents, monkeypatch):
    monkeypatch.setattr(openai_agent, "client", lambda: FakeOpenAI({**copy.deepcopy(ANALYSIS), "is_job_posting": False}))
    r = agents.post("/api/analyze", json={"job_description": JD})
    assert r.status_code == 422 and "job description" in r.json()["detail"]


@pytest.mark.parametrize("error, text", [
    (http_error(openai.AuthenticationError, 401), "rejected the API key"),
    (http_error(openai.RateLimitError, 429), "busy"),
    (http_error(openai.NotFoundError, 404), "couldn't find the model"),
    (openai.APITimeoutError(request=httpx2.Request("POST", "https://api.openai.com")), "too long"),
    (openai.APIConnectionError(request=httpx2.Request("POST", "https://api.openai.com")), "Couldn't reach OpenAI"),
])
def test_openai_errors_save_nothing(agents, monkeypatch, error, text):
    monkeypatch.setattr(openai_agent, "client", lambda: FakeOpenAI(error))
    r = agents.post("/api/analyze", json={"job_description": JD})
    assert r.status_code == 502 and text in r.json()["detail"]
    assert agents.get("/api/applications").json() == [], "a failed analysis must not leave a half-saved record"


@pytest.mark.parametrize("payload", ["not json {", {"agreements": []}, {**ANALYSIS, "confidence_level": "very"}])
def test_openai_invalid_output(agents, monkeypatch, payload):
    monkeypatch.setattr(openai_agent, "client", lambda: FakeOpenAI(payload))
    r = agents.post("/api/analyze", json={"job_description": JD})
    assert r.status_code == 502 and "couldn't read" in r.json()["detail"]


def test_openai_truncated_and_refusal(agents, monkeypatch):
    monkeypatch.setattr(openai_agent, "client", lambda: FakeOpenAI(fake_response(ANALYSIS, status="incomplete", reason="max_output_tokens")))
    assert "cut off" in agents.post("/api/analyze", json={"job_description": JD}).json()["detail"]
    monkeypatch.setattr(openai_agent, "client", lambda: FakeOpenAI(fake_response("", refusal=True)))
    assert "declined" in agents.post("/api/analyze", json={"job_description": JD}).json()["detail"]


def test_openai_configuration_states(monkeypatch):
    assert "OPENAI_API_KEY" in openai_agent.config_status(True)[1]
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert openai_agent.config_status(True) == (True, "")
    assert "Allow it" in openai_agent.config_status(False)[1]


# ---------------- candidate profile extraction ----------------

def test_profile_extraction_is_verified_and_pending(agents):
    state = agents.get("/api/settings/agents").json()["profile"]
    assert state["needs_refresh"] is True and state["extracted_at"] == ""
    r = agents.post("/api/profile/extract").json()
    assert r["found"] == 6 and r["skipped_unsupported"] == 1 and r["profile"]["needs_refresh"] is False
    facts = {f["value"]: f for f in agents.get("/api/memory").json()["facts"]}
    assert "Kubernetes" not in facts, "unsupported skills are never stored"
    assert all(f["status"] == "pending" for f in facts.values()), "nothing is approved automatically"
    assert facts["SQL"]["verification"] == "verified_in_resume" and facts["SQL"]["source"] == "document_supported"
    assert "linkedin.com/in/janedoe" in facts, "portfolio placeholder restored to the real link"
    assert "Jane Doe" not in agents.openai.calls[0]["input"] and "jane.doe@example.com" not in agents.openai.calls[0]["input"]
    # A changed resume asks for a refresh; an unchanged one does not.
    assert agents.put("/api/resume", json={"text": RESUME}).json()["profile"]["needs_refresh"] is False
    assert agents.put("/api/resume", json={"text": RESUME + "Certification: PL-300"}).json()["profile"]["needs_refresh"] is True


def test_profile_extraction_off_when_memory_disabled(agents):
    agents.put("/api/settings/agents", json={"memory_enabled": False})
    assert agents.post("/api/profile/extract").status_code == 400 and agents.openai.calls == []


def test_relevant_approved_profile_goes_to_both_agents(agents):
    agents.post("/api/profile/extract")
    facts = {f["value"]: f for f in agents.get("/api/memory").json()["facts"]}
    agents.patch(f"/api/memory/facts/{facts['SQL']['id']}", json={"status": "approved"})
    app = analyze(agents)
    assert "<candidate_profile>" in agents.openai.calls[-1]["input"] and "skill: SQL" in agents.openai.calls[-1]["input"]
    assert "German B2" not in agents.openai.calls[-1]["input"].split("<candidate_profile>")[1], "pending facts are not sent"
    agents.post(f"/api/applications/{app['id']}/documents")
    assert "skill: SQL" in agents.anthropic.calls[-1]["messages"][0]["content"]


# ---------------- Anthropic writing ----------------

def test_claude_writes_from_the_openai_analysis(agents):
    app = analyze(agents)
    docs = agents.post(f"/api/applications/{app['id']}/documents").json()
    call = agents.anthropic.calls[0]
    prompt = call["messages"][0]["content"]
    assert "Target headline: Data Analyst (SQL, Power BI)" in prompt and "Missing (do NOT claim these): dbt" in prompt
    assert "Same skill, job's wording: sales team → stakeholders" in prompt and "Write in: English" in prompt
    assert "Do not re-score" in call["system"]
    assert not set(ai.DOCUMENTS_SCHEMA["properties"]) & {"fit_score", "interview_chance"}, "Claude never scores"
    assert docs["claude_cv"] == docs["cv"] and docs["doc_status"] == "draft"
    checks = " ".join(docs["doc_checks"])
    assert "37%" in checks and "results-driven" in checks and "“dbt”" in checks
    assert docs["export_check"]["format"] == "docx", "Python re-reads the generated CV right away"
    style = [f for f in agents.get("/api/memory").json()["facts"] if f["category"] == "writing_style"]
    assert style and style[0]["status"] == "pending" and style[0]["source"] == "ai_suggested"


def test_german_ad_gets_german_documents(agents, monkeypatch):
    de = copy.deepcopy(ANALYSIS)
    de["cv_tailoring_strategy"]["document_language"] = "German"
    monkeypatch.setattr(openai_agent, "client", lambda: FakeOpenAI(de))
    app = analyze(agents)
    agents.post(f"/api/applications/{app['id']}/documents")
    assert "Write in: German" in agents.anthropic.calls[-1]["messages"][0]["content"]


def test_outreach_with_follow_up_and_rule_checks(agents):
    app = analyze(agents)
    out = agents.post(f"/api/applications/{app['id']}/outreach", json={"contact_name": "Priya"}).json()
    assert out["outreach"]["follow_up"] == "Just following up."
    assert any("already applied" in w for w in out["outreach_checks"])
    assert [k["text"]["format"]["name"] for k in agents.openai.calls] == ["job_analysis"], "outreach never goes to OpenAI"
    agents.patch(f"/api/applications/{app['id']}", json={"status": "Applied"})
    assert not any("already applied" in w for w in agents.get(f"/api/applications/{app['id']}").json()["outreach_checks"])


def test_claude_failure_keeps_saved_results(agents, monkeypatch):
    app = analyze(agents)
    first = agents.post(f"/api/applications/{app['id']}/documents").json()
    monkeypatch.setattr(ai, "client", lambda: FakeAnthropic(error=http_error(anthropic.RateLimitError, 429, "https://api.anthropic.com/v1/messages")))
    r = agents.post(f"/api/applications/{app['id']}/documents")
    assert r.status_code == 502 and "Anthropic" in r.json()["detail"] and "busy" in r.json()["detail"]
    after = agents.get(f"/api/applications/{app['id']}").json()
    assert after["cv"] == first["cv"] and after["analysis"] == first["analysis"], "OpenAI's analysis and earlier documents stay"
    assert after["ai_calls"][-1]["status"] == "failed" and after["ai_calls"][-1]["provider"] == "Anthropic"


def test_approve_and_edit_after_approval(agents):
    app = analyze(agents)
    agents.post(f"/api/applications/{app['id']}/documents")
    approved = agents.post(f"/api/applications/{app['id']}/documents/approve").json()
    assert approved["doc_status"] == "approved" and approved["export_check"]["checks"]["email_found"]
    edited = agents.patch(f"/api/applications/{app['id']}", json={"cv": "# Jane Doe\nedited"}).json()
    assert edited["doc_status"] == "awaiting_approval" and edited["approved_cv"] == approved["cv"]
    regen = agents.post(f"/api/applications/{app['id']}/documents").json()
    assert regen["approved_cv"] == approved["cv"] and regen["doc_status"] == "draft"
    r = agents.get(f"/api/applications/{app['id']}/cv.docx?version=approved")
    assert r.status_code == 200 and r.content[:2] == b"PK"


# ---------------- database ----------------

def test_fresh_database_has_all_tables(fresh_db):
    with server.db() as conn:
        names = {r["name"] for r in conn.execute("select name from sqlite_master where type='table'")}
        cols = {r["name"] for r in conn.execute("pragma table_info(applications)")}
        fact_cols = {r["name"] for r in conn.execute("pragma table_info(candidate_facts)")}
    assert {"applications", "settings", "candidate_facts", "feedback", "outcomes", "ai_calls", "resume_files"} <= names
    assert {"analysis_provider", "analysis_model", "claude_cv", "approved_cv", "export_check"} <= cols
    assert "verification" in fact_cols


def test_existing_database_migrates_and_old_records_load(tmp_path, monkeypatch):
    old = tmp_path / "jobportal.db"
    conn = sqlite3.connect(old)
    conn.executescript("""create table settings (key text primary key, value text not null);
        create table applications (id integer primary key, title text not null default '', company text not null default '',
        location text not null default '', url text not null default '', job_description text not null, fit_score integer,
        interview_chance integer, analysis text, cv text not null default '', cover_letter text not null default '',
        doc_notes text not null default '[]', status text not null default 'Saved', applied_on text not null default '',
        notes text not null default '', contacts text not null default '[]', outreach text not null default '',
        contacted_on text not null default '', created_at real not null, updated_at real not null);
        create table candidate_facts (id integer primary key, category text not null, value text not null, norm_key text not null,
        source text not null, source_ref text not null default '', evidence text not null default '',
        status text not null default 'pending', created_at real not null, updated_at real not null, unique (category, norm_key));
        insert into candidate_facts (category, value, norm_key, source, status, created_at, updated_at)
        values ('skill', 'SQL', 'sql', 'candidate_provided', 'approved', 1, 1);""")
    old_analysis = {k: ANALYSIS[k] for k in ("is_job_posting", "job_title", "fit_score", "interview_chance", "chance_label", "verdict",
                                             "matched_skills", "missing_skills", "strengths", "gaps", "improvements", "ats_keywords",
                                             "skill_match", "experience_match", "education_match", "keyword_match", "company", "location")}
    conn.execute("insert into applications (id, job_description, analysis, cv, cover_letter, fit_score, created_at, updated_at)"
                 " values (7, 'jd', ?, '# Old CV', 'Old letter', 70, 1, 1)", (json.dumps(old_analysis),))
    conn.execute("insert into applications (id, job_description, created_at, updated_at) values (8, 'no analysis', 1, 1)")
    conn.commit()
    conn.close()
    monkeypatch.setattr(server, "STORAGE", tmp_path)
    monkeypatch.setattr(server, "DB_PATH", old)
    server.init_db()
    server.init_db()  # running twice is safe
    app = server.row_to_app(server.load_app(7))
    assert app["id"] == 7 and app["fit_score"] == 70 and app["analysis_provider"] == "Anthropic"
    assert app["claude_cv"] == "# Old CV" and app["doc_status"] == "draft"
    assert app["analysis"]["cv_tailoring_strategy"] is None and app["analysis"]["keyword_analysis"]["missing"] == []
    assert server.row_to_app(server.load_app(8))["analysis_provider"] == ""
    with server.db() as c:
        fact = memory.list_facts(c)[0]
    assert fact["value"] == "SQL" and fact["status"] == "approved" and fact["verification"] == ""
    listed = TestClient(server.app).get("/api/applications").json()
    assert {a["id"] for a in listed} == {7, 8} and "claude_cv" not in listed[0]


def test_deleting_an_application_cascades(agents):
    app = analyze(agents)
    agents.post(f"/api/applications/{app['id']}/outcomes", json={"outcome": "applied"})
    agents.delete(f"/api/applications/{app['id']}")
    with server.db() as conn:
        assert conn.execute("select count(*) from outcomes").fetchone()[0] == 0
        assert conn.execute("select count(*) from ai_calls").fetchone()[0] == 0


# ---------------- OpenAI ATS check of Claude's CV ----------------

def test_cv_check_runs_after_claude_writes(agents):
    app = analyze(agents)
    docs = agents.post(f"/api/applications/{app['id']}/documents").json()
    c = docs["cv_check"]
    assert docs["cv_check_status"] == "completed" and c["ats_score"] == 82 and c["ats_score_before"] == 60
    assert c["sections"][1]["score"] == 100, "section scores are clamped to 0-100"
    assert c["verdict"] == "Jane Doe's CV is well targeted.", "placeholders put back"
    assert "Increased sales 37%" in c["unsupported_claims"]
    assert c["python"]["cv"]["found"] == [] and c["python"]["cv"]["score"] == 0, "the sample CV names none of the keywords"
    assert c["python"]["resume"]["score"] == 67
    sent = agents.openai.calls[-1]
    assert sent["text"]["format"]["name"] == "cv_check" and "<tailored_cv>" in sent["input"]
    for secret in ("jane.doe@example.com", "+49 151 2345678", "Jane Doe"):
        assert secret not in sent["input"], f"{secret} was sent to OpenAI"
    assert "Important job keywords: SQL, Power BI, stakeholders" in sent["input"]
    assert docs["analysis"] == app["analysis"], "the original analysis is never overwritten"
    assert "cv_check" not in agents.get("/api/applications").json()[0]


def test_cv_check_failure_keeps_documents_and_can_retry(agents, monkeypatch):
    app = analyze(agents)
    monkeypatch.setattr(openai_agent, "client", lambda: FakeOpenAI(http_error(openai.RateLimitError, 429)))
    docs = agents.post(f"/api/applications/{app['id']}/documents")
    assert docs.status_code == 200, "Claude's documents are saved even when the check fails"
    d = docs.json()
    assert d["cv"] == DOCS["cv"] and d["cv_check_status"] == "failed" and "busy" in d["cv_check_error"] and d["cv_check"] is None
    monkeypatch.setattr(openai_agent, "client", lambda: FakeOpenAI(openai_by_name))
    again = agents.post(f"/api/applications/{app['id']}/cv-check").json()
    assert again["cv_check_status"] == "completed" and again["cv_check"]["ats_score"] == 82


def test_editing_the_cv_marks_the_check_outdated(agents):
    app = analyze(agents)
    agents.post(f"/api/applications/{app['id']}/documents")
    edited = agents.patch(f"/api/applications/{app['id']}", json={"cv": "# Jane Doe\n## Skills\nSQL, Power BI, stakeholders"}).json()
    assert edited["cv_check_status"] == "outdated" and edited["cv_check"]["ats_score"] == 82
    rechecked = agents.post(f"/api/applications/{app['id']}/cv-check").json()
    assert rechecked["cv_check_status"] == "completed" and rechecked["cv_check"]["python"]["cv"]["score"] == 100


def test_cv_check_without_consent_keeps_documents(agents):
    app = analyze(agents)
    agents.put("/api/settings/agents", json={"openai_consent": False})
    d = agents.post(f"/api/applications/{app['id']}/documents").json()
    assert d["cv"] and d["cv_check_status"] == "failed" and "Allow it" in d["cv_check_error"]


# ---------------- "Maximise ATS score" ----------------

OPTIMIZED = {"cv": "# [CANDIDATE_NAME]\n[EMAIL_1]\n## Skills\nSQL, Power BI, stakeholders, German C1\nCurrently learning: dbt\n## Experience\n- Built Power BI dashboards",
             "keywords_added": ["stakeholders", "German C1"], "changes": ["Used the ad's wording"]}


def optimizer_client(agents, monkeypatch, cv_check=None):
    def reply(kwargs):
        name = kwargs["text"]["format"]["name"]
        if name == "cv_optimize":
            return copy.deepcopy(OPTIMIZED)
        if name == "cv_check" and cv_check:
            return copy.deepcopy(cv_check)
        return openai_by_name(kwargs)
    fake = FakeOpenAI(reply)
    monkeypatch.setattr(openai_agent, "client", lambda: fake)
    app = analyze(agents)
    agents.post(f"/api/applications/{app['id']}/documents")
    return app["id"], fake


def test_optimizer_adds_only_ticked_keywords(agents, monkeypatch):
    check = {**CV_CHECK, "keywords_missing": ["German C1", "dbt", "Kubernetes"]}
    app_id, fake = optimizer_client(agents, monkeypatch, check)
    r = agents.post(f"/api/applications/{app_id}/ats-optimize", json={"have": ["stakeholders"], "learning": ["dbt"]})
    assert r.status_code == 200, r.text
    d = r.json()
    prompt = fake.calls[-1]["input"]
    assert fake.calls[-1]["text"]["format"]["name"] == "cv_optimize"
    assert "<confirmed_by_candidate>\nstakeholders\n" in prompt and "<currently_learning>\ndbt\n" in prompt
    assert "Jane Doe" not in prompt and "jane.doe@example.com" not in prompt, "redacted for OpenAI"
    assert d["cv"].startswith("# Jane Doe\njane.doe@example.com"), "placeholders restored"
    assert d["claude_cv"] == DOCS["cv"], "Claude's original is kept for comparison"
    assert d["cv_check_status"] == "outdated"
    o = d["ats_optimize"]
    assert o["have"] == ["stakeholders"] and o["learning"] == ["dbt"]
    assert any("German C1" in w for w in o["warnings"]), "an unticked missing keyword that slipped in is flagged"
    assert not any("dbt" in w for w in o["warnings"])
    assert o["after"]["score"] > o["before"]["score"]
    facts = {f["value"]: f for f in agents.get("/api/memory").json()["facts"]}
    assert facts["stakeholders"]["status"] == "approved" and facts["stakeholders"]["verification"] == "candidate_confirmed"
    assert "dbt (currently learning)" in facts
    assert "Kubernetes" not in facts, "keywords left out are not saved"


def test_optimizer_needs_check_and_keeps_cv_on_failure(agents, monkeypatch):
    app = analyze(agents)
    assert agents.post(f"/api/applications/{app['id']}/ats-optimize", json={}).status_code == 400  # no CV yet
    agents.post(f"/api/applications/{app['id']}/documents")
    before = agents.get(f"/api/applications/{app['id']}").json()["cv"]
    monkeypatch.setattr(openai_agent, "client", lambda: FakeOpenAI(http_error(openai.RateLimitError, 429)))
    r = agents.post(f"/api/applications/{app['id']}/ats-optimize", json={"have": []})
    assert r.status_code == 502 and "busy" in r.json()["detail"]
    after = agents.get(f"/api/applications/{app['id']}").json()
    assert after["cv"] == before and after["ats_optimize"] is None


def test_optimizer_on_approved_cv_needs_approval_again(agents, monkeypatch):
    app_id, _ = optimizer_client(agents, monkeypatch)
    agents.post(f"/api/applications/{app_id}/documents/approve")
    d = agents.post(f"/api/applications/{app_id}/ats-optimize", json={}).json()
    assert d["doc_status"] == "awaiting_approval" and d["approved_cv"] == DOCS["cv"]
