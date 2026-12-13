"""Run the app on FICTIONAL demo data with every feature filled in, for README screenshots.

    .venv\\Scripts\\python.exe demo\\screenshot_server.py     ->  http://localhost:8122

Builds demo/storage from demo/seed_demo.py, then fills in the Fabrikam Stores job with a full
OpenAI-style analysis and ATS check (hand-written sample values, not real model output).
No AI service is called: both clients are replaced, so no API key is needed."""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
os.environ["OPENAI_API_KEY"] = "sk-demo-not-real"
os.environ["ANTHROPIC_API_KEY"] = "sk-ant-demo-not-real"

import seed_demo  # noqa: E402  (sets JOBPORTAL_STORAGE to demo/storage)
import uvicorn  # noqa: E402

import ai  # noqa: E402
import openai_agent  # noqa: E402
import server  # noqa: E402


class _Offline:
    def __getattr__(self, name):
        raise openai_agent.AgentError("Demo mode: no AI calls.")


openai_agent.client = lambda: _Offline()
ai.client = lambda: _Offline()

ANALYSIS = {
    "is_job_posting": True, "job_title": "Data Analyst", "company": "Fabrikam Stores", "location": "Remote",
    "fit_score": 80, "interview_chance": 45, "chance_label": "Moderate", "confidence_level": "medium",
    "verdict": "Strong match on SQL, Python and retail reporting. The one real gap is A/B testing.",
    "skill_match": 82, "experience_match": 78, "education_match": 95, "keyword_match": 70,
    "ats_keyword_score": 67, "ats_readability_score": None, "requirement_coverage_score": 75, "seniority_match_score": 85,
    "matched_skills": ["SQL", "Python", "pandas", "Power BI", "Statistics", "Retail"],
    "partially_matched_skills": ["Tableau (similar BI tool)"], "missing_skills": ["A/B testing", "Snowflake", "dbt"],
    "strengths": ["Three years of retail sales reporting.", "Cut report prep time from 6 hours to 1 hour with Python."],
    "gaps": ["No A/B testing in the resume.", "No Snowflake or dbt."],
    "improvements": ["Lead with the Python automation result.", "Call Power BI a BI tool next to Tableau's wording."],
    "ats_keywords": ["SQL", "Python", "pandas", "Tableau", "A/B testing", "Snowflake", "dbt", "dashboards", "stakeholders"],
    "must_have_requirements": [
        {"requirement": "2+ years as a data or business analyst", "status": "met", "evidence": "Data Analyst since 2023, Junior Analyst 2021-2023"},
        {"requirement": "Strong SQL", "status": "met", "evidence": "SQL queries in PostgreSQL for sales, returns and stock"},
        {"requirement": "Tableau or a similar BI tool", "status": "partial", "evidence": "Power BI dashboards for 12 store managers"},
        {"requirement": "Python for data work (pandas)", "status": "met", "evidence": "Cleaned and joined data with pandas"},
        {"requirement": "A/B testing and basic statistics", "status": "partial", "evidence": "BSc Statistics; no A/B tests"}],
    "preferred_requirements": [
        {"requirement": "Snowflake", "status": "missing", "evidence": "Not in the resume"},
        {"requirement": "dbt", "status": "missing", "evidence": "Not in the resume"},
        {"requirement": "Retail or e-commerce experience", "status": "met", "evidence": "Northwind Retail, Contoso Shop"}],
    "interview_chance_reasoning": "Core skills match; A/B testing is listed twice in the ad and missing.",
    "recruiter_concerns": ["No A/B testing example"], "ats_issues": [],
    "germany_market_assessment": {"job_language": "English", "german_required": "not stated", "candidate_german": "not stated",
                                  "english_required": "not stated", "candidate_english": "not stated",
                                  "work_authorization_note": "", "degree_recognition_note": "", "notes": []},
    "keyword_analysis": {"present": ["SQL", "Python", "pandas", "dashboards", "stakeholders", "Retail"],
                         "missing": ["A/B testing", "Snowflake", "dbt"],
                         "rephrase": [{"resume_term": "Power BI dashboards", "job_term": "BI dashboards (Tableau-ready)"},
                                      {"resume_term": "store managers", "job_term": "non-technical managers"}]},
    "cv_tailoring_strategy": {"target_title": "Data Analyst | SQL, Python, BI Dashboards | Retail", "summary_focus": "Retail reporting and automation",
                              "experience_to_highlight": ["Northwind Retail dashboards and automation"], "projects_to_highlight": [],
                              "skills_order": ["SQL", "Python", "pandas", "Power BI"], "keywords_to_use": ["stakeholders", "dashboards"],
                              "things_to_downplay": [], "document_language": "English"},
}

CV_CHECK = {
    "ats_score": 84, "ats_score_before": 67, "requirement_coverage_score": 80, "confidence_level": "medium",
    "keywords_found": ["SQL", "Python", "pandas", "dashboards", "stakeholders", "Retail", "BI tool"],
    "keywords_missing": ["A/B testing", "Snowflake", "dbt"],
    "sections": [{"name": "Summary", "score": 82, "note": "Names SQL, Python and retail up front."},
                 {"name": "Skills", "score": 88, "note": "Uses the ad's wording."},
                 {"name": "Experience", "score": 85, "note": "Strong, measurable bullets."},
                 {"name": "Education", "score": 70, "note": "Statistics degree supports A/B testing basics."}],
    "unsupported_claims": [], "issues": ["A/B testing is still missing."],
    "improvements": ["Mention any real experiment you have analysed."],
    "verdict": "Well targeted and honest. Only A/B testing, Snowflake and dbt are missing.",
    "python": {"resume": {"found": ["SQL", "Python", "pandas", "dashboards"], "missing": [], "score": 44},
               "cv": {"found": ["SQL", "Python", "pandas", "dashboards", "stakeholders", "Tableau"], "missing": [], "score": 67}},
    "checked_at": "2026-12-14T10:30",
}

seed_demo.main()
with server.db() as conn:
    row = conn.execute("select id, cv from applications where company = 'Fabrikam Stores'").fetchone()
    conn.execute("update applications set analysis = ?, analysis_provider = 'OpenAI', analysis_model = 'gpt-6.2-sol', claude_cv = ?,"
                 " cv_check = ?, cv_check_status = 'completed', doc_status = 'draft' where id = ?",
                 (json.dumps(ANALYSIS), row["cv"], json.dumps(CV_CHECK), row["id"]))
server.set_setting("openai_consent", "1")

# /shot/<name>: the normal page plus a small script that opens one view, so a headless browser can screenshot it.
from fastapi.responses import HTMLResponse  # noqa: E402

SHOTS = {
    "dashboard": "",
    "job-analysis": "await openFabrikam(); startFrom('#result');",
    "tailored-cv": "await openFabrikam(); startFrom('#result .docs');",
    "ats-check": "await openFabrikam(); startFrom('#result .cv-check');",
}


@server.app.get("/shot/{name}", include_in_schema=False)
def shot(name: str):
    html = (server.STATIC / "index.html").read_text(encoding="utf-8") if hasattr(server, "STATIC") else \
        (HERE.parent / "static" / "index.html").read_text(encoding="utf-8")
    script = f"""<script>
    async function openFabrikam() {{
      const list = await (await fetch('/api/applications')).json();
      const full = await (await fetch('/api/applications/' + list.find(a => a.company === 'Fabrikam Stores').id)).json();
      document.querySelector('[data-view="analyze"]').click();
      renderResult(full);
      await new Promise(r => setTimeout(r, 300));
    }}
    // Hide everything above `sel` inside the Analyze view, so the screenshot starts at that part.
    function startFrom(sel) {{
      let el = document.querySelector(sel);
      const view = el.closest('section, [data-page], main') || document.body;
      while (el && el !== view && el.parentElement) {{
        let prev = el.previousElementSibling;
        while (prev) {{ prev.style.display = 'none'; prev = prev.previousElementSibling; }}
        el = el.parentElement;
      }}
      window.scrollTo(0, 0);
    }}
    window.addEventListener('load', () => setTimeout(async () => {{ {SHOTS.get(name, '')} }}, 800));
    </script>"""
    return HTMLResponse(html.replace("<head>", '<head><base href="/">', 1).replace("</body>", script + "</body>", 1))


server.app.router.routes.insert(0, server.app.router.routes.pop())  # before the static files mounted at "/"


if __name__ == "__main__":
    print("DEMO MODE: fictional data, no AI calls.", flush=True)
    uvicorn.run(server.app, host="127.0.0.1", port=8122)
