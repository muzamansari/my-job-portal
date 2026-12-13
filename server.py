"""My Job Portal (Vegeta): two AI agents with separate jobs, plus Python checks and local memory.

- OpenAI (gpt-6.2-sol): job analysis, scores, keyword strategy, candidate profile extraction.
- Anthropic (claude-sonnet-5-5): CV, cover letter, recruiter email, LinkedIn message, follow-up.
- Python: ATS audit of real files and exports. SQLite: applications and approved candidate memory.
Run: python server.py"""
import asyncio
import base64
import datetime
import hashlib
import html
import io
import ipaddress
import json
import os
import re
import socket
import sqlite3
import time
import urllib.parse
import urllib.request
import zipfile
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from env_file import load_env_file

# Load keys and settings from job-portal/.env before anything reads them (ai.py reads the model name on import).
ENV_LOADED = load_env_file(Path(__file__).resolve().parent / ".env")

import ai  # noqa: E402
import ats_audit  # noqa: E402
import config  # noqa: E402
import memory  # noqa: E402
import openai_agent  # noqa: E402

HERE = Path(__file__).resolve().parent
STORAGE = Path(os.environ.get("JOBPORTAL_STORAGE", HERE / "storage"))
DB_PATH = STORAGE / "jobportal.db"
PORT = int(os.environ.get("JOBPORTAL_PORT", "8110"))
STATUSES = ["Saved", "Applied", "Interview", "Offer", "Rejected"]
MAX_TEXT = 60000

SCHEMA = """
create table if not exists settings (key text primary key, value text not null);
create table if not exists applications (
    id integer primary key,
    title text not null default '',
    company text not null default '',
    location text not null default '',
    url text not null default '',
    job_description text not null,
    fit_score integer,
    interview_chance integer,
    analysis text,
    cv text not null default '',
    cover_letter text not null default '',
    doc_notes text not null default '[]',
    status text not null default 'Saved',
    applied_on text not null default '',
    notes text not null default '',
    contacts text not null default '[]',
    outreach text not null default '',
    contacted_on text not null default '',
    created_at real not null,
    updated_at real not null
);
create table if not exists ai_calls (
    id integer primary key,
    application_id integer references applications(id) on delete cascade,
    stage text not null,
    provider text not null,
    model text not null default '',
    status text not null,
    message text not null default '',
    started_at real not null,
    finished_at real
);
create index if not exists idx_ai_calls_app on ai_calls(application_id);
create table if not exists resume_files (
    id integer primary key,
    name text not null,
    data blob not null,
    uploaded_at real not null
);
"""
# Columns added after the first version; older databases get them on start-up (alter table, never recreate).
NEW_COLUMNS = {
    "contacts": "text not null default '[]'",
    "outreach": "text not null default ''",
    "contacted_on": "text not null default ''",
    # Earlier two-agent version (OpenAI reviewed Claude). Kept so old data stays readable; no longer written.
    "review": "text not null default ''",
    "review_status": "text not null default 'not_reviewed'",
    "review_error": "text not null default ''",
    "combined": "text not null default ''",             # final combined assessment (JSON)
    "memory_used": "text not null default '[]'",        # which approved facts were sent with the analysis
    "claude_cv": "text not null default ''",            # Claude's original documents, never overwritten by edits
    "claude_cover_letter": "text not null default ''",
    "doc_checks": "text not null default '[]'",         # rule-based warnings on Claude's documents
    "doc_review": "text not null default ''",           # OpenAI document review incl. revised versions (JSON)
    "doc_review_status": "text not null default 'not_reviewed'",
    "doc_review_error": "text not null default ''",
    "doc_status": "text not null default ''",           # '', draft, awaiting_approval, approved
    "approved_cv": "text not null default ''",
    "approved_cover_letter": "text not null default ''",
    "approved_at": "text not null default ''",
    "export_check": "text not null default ''",         # re-read of the exported DOCX (JSON)
    # Specialised agents: which provider produced the analysis ("OpenAI", or "Anthropic" for older records).
    "analysis_provider": "text not null default ''",
    "analysis_model": "text not null default ''",
    # OpenAI's ATS check of Claude's tailored CV (JSON), its state ('', checking, completed, failed, outdated) and error.
    "cv_check": "text not null default ''",
    "cv_check_status": "text not null default ''",
    "cv_check_error": "text not null default ''",
    # Last "Maximise ATS score" run (JSON): the candidate's keyword choices, what changed and the keyword count before/after.
    "ats_optimize": "text not null default ''",
}
OUTCOME_TO_STATUS = {"applied": "Applied", "interview_invited": "Interview", "assessment_requested": "Interview",
                     "offer_received": "Offer", "rejected": "Rejected"}

# ---------- finding recruiter emails and phone numbers in a job ad ----------

EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}(?![\w-])")
PHONE_RE = re.compile(r"(?<![\w+(])(?:\+|\()?\d[\d ().-]{6,20}\d(?!\w)")
PHONE_CONTEXT = re.compile(r"(?i)(phone|tel|mobile|mob|cell|call|whats\s?app|contact|reach|ph\.?|hr)\W*$")
MAX_CONTACTS = 10


def extract_contacts(text):
    """Emails and phone numbers written in a job description. Phone numbers only count when they
    start with + or follow a word like 'phone', 'call' or 'WhatsApp', so salaries and IDs are skipped."""
    found, seen = [], set()
    for match in EMAIL_RE.finditer(text or ""):
        value = match.group(0).strip(".").lower()
        if value not in seen:
            seen.add(value)
            found.append({"kind": "email", "value": value, "name": "", "source": "job"})
    for match in PHONE_RE.finditer(text or ""):
        raw = match.group(0).strip()
        digits = re.sub(r"\D", "", raw)
        before = (text or "")[max(0, match.start() - 40):match.start()]
        if not 9 <= len(digits) <= 15:
            continue
        if not raw.startswith("+") and not PHONE_CONTEXT.search(before):
            continue
        key = digits[-10:]
        if key not in seen:
            seen.add(key)
            found.append({"kind": "phone", "value": raw, "name": "", "source": "job"})
    return found[:MAX_CONTACTS]


@contextmanager
def db():
    STORAGE.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma foreign_keys = on")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with db() as conn:
        conn.executescript(SCHEMA)
        have = {row["name"] for row in conn.execute("pragma table_info(applications)")}
        added = [name for name in NEW_COLUMNS if name not in have]
        for name in added:
            conn.execute(f"alter table applications add column {name} {NEW_COLUMNS[name]}")
        if "contacts" in added:  # fill in contacts for jobs saved before this feature
            for row in conn.execute("select id, job_description from applications").fetchall():
                conn.execute("update applications set contacts = ? where id = ?",
                             (json.dumps(extract_contacts(row["job_description"])), row["id"]))
        if "claude_cv" in added:  # documents made before the upgrade were written by Claude
            conn.execute("update applications set claude_cv = cv, claude_cover_letter = cover_letter, doc_status = 'draft' where cv != ''")
        if "analysis_provider" in added:  # analyses saved before the switch were written by Claude
            conn.execute("update applications set analysis_provider = 'Anthropic' where analysis is not null and analysis != ''")
        conn.executescript(memory.SCHEMA)
        memory.migrate(conn)


def get_setting(key, default=""):
    with db() as conn:
        row = conn.execute("select value from settings where key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    with db() as conn:
        conn.execute("insert into settings (key, value) values (?, ?) on conflict(key) do update set value = excluded.value", (key, value))


def _json(value, default):
    try:
        return json.loads(value) if value else default
    except ValueError:
        return default


def row_to_app(row, full=True):
    app = dict(row)
    app["analysis"] = openai_agent.normalize_analysis(_json(app.get("analysis"), None)) if app.get("analysis") else None
    app["doc_notes"] = _json(app.get("doc_notes"), [])
    app["contacts"] = _json(app.get("contacts"), [])
    app["outreach"] = _json(app.get("outreach"), None)
    for key, default in (("memory_used", []), ("doc_checks", []), ("export_check", None), ("cv_check", None), ("ats_optimize", None)):
        app[key] = _json(app.get(key), default)
    for key, default in (("doc_status", ""), ("claude_cv", ""), ("claude_cover_letter", ""), ("approved_cv", ""),
                         ("approved_cover_letter", ""), ("approved_at", ""), ("analysis_provider", ""), ("analysis_model", ""),
                         ("cv_check_status", ""), ("cv_check_error", "")):
        app.setdefault(key, default)
    # Results of the earlier OpenAI-reviews-Claude design are not shown any more (one analysis per job).
    for key in ("review", "review_status", "review_error", "combined", "doc_review", "doc_review_status", "doc_review_error"):
        app.pop(key, None)
    if full:
        # Rule-based warnings on the outreach draft (no AI call); worked out on read so they follow edits and status changes.
        app["outreach_checks"] = ai.outreach_checks(app["outreach"], app["status"], get_setting("resume")) if app["outreach"] else []
        with db() as conn:
            app["ai_calls"] = [dict(r) for r in conn.execute(
                "select stage, provider, model, status, message, started_at, finished_at from ai_calls where application_id = ? order by started_at", (row["id"],))]
            app["outcomes"] = memory.list_outcomes(conn, row["id"])
    else:
        for key in ("job_description", "cv", "cover_letter", "analysis", "doc_notes", "outreach",
                    "claude_cv", "claude_cover_letter", "doc_review", "approved_cv", "approved_cover_letter", "export_check", "cv_check", "ats_optimize",
                    "doc_checks", "memory_used"):
            app.pop(key, None)
        app["has_documents"] = bool(row["cv"])
    return app


# ---------- reading job pages ----------

class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "form"}
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article"}

    def __init__(self):
        super().__init__()
        self.parts, self.skip, self.jsonld, self.in_jsonld, self.title, self.in_title = [], 0, [], False, "", False
        # Text inside the page's main area (<main> or role="main"), if the page marks one.
        self.main_parts, self.main_tag, self.main_depth, self.main_done = [], None, 0, False

    def _add(self, text):
        self.parts.append(text)
        if self.main_tag:
            self.main_parts.append(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and (attrs.get("type") or "").lower() == "application/ld+json":
            self.in_jsonld = True
        if tag == "title":
            self.in_title = True
        if self.main_tag == tag:
            self.main_depth += 1
        elif not self.main_tag and not self.main_done and (tag == "main" or (attrs.get("role") or "").lower() == "main"):
            self.main_tag, self.main_depth = tag, 1
        if tag in self.SKIP:
            self.skip += 1
        if tag in self.BLOCK:
            self._add("\n")
        if tag == "li":
            self._add("• ")

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_jsonld = False
        if tag == "title":
            self.in_title = False
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag in self.BLOCK:
            self._add("\n")
        if self.main_tag == tag:
            self.main_depth -= 1
            if self.main_depth == 0:
                self.main_tag, self.main_done = None, True

    def handle_data(self, data):
        if self.in_jsonld:
            self.jsonld.append(data)
        elif self.in_title:
            self.title += data
        elif not self.skip:
            self._add(data)


def _clean(text):
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"(?m)^[ \t]*[•\-*][ \t]*$", "", text)  # empty bullet points
    text = re.sub(r"\n\s*\n\s*(\n\s*)+", "\n\n", text)
    return text.strip()


def _html_to_text(fragment):
    parser = _TextExtractor()
    parser.feed(html.unescape(fragment))
    return _clean("".join(parser.parts))


def _find_job_posting(data):
    if isinstance(data, list):
        for item in data:
            found = _find_job_posting(item)
            if found:
                return found
    elif isinstance(data, dict):
        kind = data.get("@type")
        if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
            return data
        for key in ("@graph", "mainEntity", "itemListElement"):
            if key in data:
                found = _find_job_posting(data[key])
                if found:
                    return found
    return None


def _check_public(url):
    """Only fetch public http(s) pages, not this computer or the local network."""
    parts = urllib.parse.urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise HTTPException(400, "Enter a full link that starts with http:// or https://")
    try:
        infos = socket.getaddrinfo(parts.hostname, None)
    except socket.gaierror:
        raise HTTPException(400, "That website couldn't be found. Check the link.")
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved:
            raise HTTPException(400, "That link points to a private address, so it can't be read.")


def fetch_job_page(url):
    _check_public(url)
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en;q=0.9,de;q=0.8",
    })
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read(4_000_000)
            charset = response.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as error:
        raise HTTPException(400, f"The job site refused the request (error {error.code}). Copy the job description and paste it instead.")
    except (urllib.error.URLError, TimeoutError, OSError):
        raise HTTPException(400, "Couldn't open that link. Copy the job description and paste it instead.")
    return job_from_html(raw.decode(charset, errors="replace"))


def job_from_html(page):
    parser = _TextExtractor()
    parser.feed(page)
    title = _clean(html.unescape(parser.title))
    for block in parser.jsonld:
        try:
            posting = _find_job_posting(json.loads(block))
        except ValueError:
            continue
        if posting and posting.get("description"):
            org = posting.get("hiringOrganization") or {}
            company = org.get("name", "") if isinstance(org, dict) else ""
            header = "\n".join(x for x in [posting.get("title", ""), company] if x)
            return {"text": (header + "\n\n" + _html_to_text(posting["description"]))[:MAX_TEXT], "title": posting.get("title") or title}

    text = _clean(html.unescape("".join(parser.parts)))
    main_text = _clean(html.unescape("".join(parser.main_parts)))
    if len(main_text) >= 300:  # prefer the page's main area over menus and footers
        text = main_text
    if len(text) < 300:
        raise HTTPException(400, "This site doesn't show the job text to tools (common on LinkedIn and some portals). Copy the job description and paste it instead.")
    return {"text": text[:MAX_TEXT], "title": title}


# ---------- reading resume files ----------

def resume_from_file(name, data):
    lower = name.lower()
    if lower.endswith((".txt", ".md")):
        return data.decode("utf-8", errors="replace")
    if lower.endswith(".docx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as docx:
                xml = docx.read("word/document.xml").decode("utf-8", errors="replace")
        except (zipfile.BadZipFile, KeyError):
            raise HTTPException(400, "That Word file couldn't be read.")
        xml = re.sub(r"</w:p>", "\n", xml)
        xml = re.sub(r"<w:tab/>", "\t", xml)
        return _clean(html.unescape(re.sub(r"<[^>]+>", "", xml)))
    if lower.endswith(".pdf"):
        try:
            from pypdf import PdfReader
        except ImportError:
            raise HTTPException(400, "PDF reading needs the pypdf package (pip install -r requirements.txt).")
        try:
            reader = PdfReader(io.BytesIO(data))
            return _clean("\n".join(page.extract_text() or "" for page in reader.pages))
        except Exception:
            raise HTTPException(400, "That PDF couldn't be read. Try a .docx or paste the text.")
    raise HTTPException(400, "Use a PDF, Word (.docx) or text file, or paste your resume.")


# ---------- API ----------

app = FastAPI(title="My Job Portal")


@app.exception_handler(ai.AIError)
async def ai_error(_, error):
    return JSONResponse({"detail": f"Anthropic: {error}"}, status_code=502)


@app.exception_handler(openai_agent.AgentError)
async def openai_error(_, error):
    return JSONResponse({"detail": str(error)}, status_code=422 if isinstance(error, openai_agent.NotAJobPosting) else 502)


@app.exception_handler(openai_agent.AgentUnavailable)
async def openai_unavailable(_, error):
    return JSONResponse({"detail": str(error), "needs": "openai_setup"}, status_code=400)


class ResumeIn(BaseModel):
    text: str


class FileIn(BaseModel):
    name: str
    data: str  # base64


class FetchIn(BaseModel):
    url: str


class AnalyzeIn(BaseModel):
    job_description: str
    url: str = ""


class ContactIn(BaseModel):
    kind: str
    value: str
    name: str = ""
    source: str = "manual"


class UpdateIn(BaseModel):
    status: str | None = None
    applied_on: str | None = None
    notes: str | None = None
    title: str | None = None
    company: str | None = None
    cv: str | None = None
    cover_letter: str | None = None
    contacts: list[ContactIn] | None = None
    contacted_on: str | None = None
    outreach: "OutreachDraft | None" = None


class OutreachDraft(BaseModel):
    subject: str
    email: str
    short_message: str
    follow_up: str = ""


UpdateIn.model_rebuild()


class OutreachIn(BaseModel):
    contact_name: str = ""


class AgentSettingsIn(BaseModel):
    openai_consent: bool | None = None
    memory_enabled: bool | None = None


class FactIn(BaseModel):
    category: str
    value: str
    evidence: str = ""


class FactUpdateIn(BaseModel):
    value: str | None = None
    status: str | None = None
    evidence: str | None = None
    category: str | None = None


class FeedbackUpdateIn(BaseModel):
    persistent: bool


class OutcomeIn(BaseModel):
    outcome: str
    date: str = ""
    notes: str = ""


def clean_contacts(contacts):
    """Check contacts sent from the page: a valid email or phone number, short name."""
    cleaned = []
    for c in contacts[:MAX_CONTACTS]:
        kind, value, name = c.kind, c.value.strip(), c.name.strip()[:80]
        if kind == "email":
            if not EMAIL_RE.fullmatch(value):
                raise HTTPException(400, f"“{value}” doesn't look like an email address.")
            value = value.lower()
        elif kind == "phone":
            if not re.fullmatch(r"\+?[\d ().-]{6,24}", value) or not 7 <= len(re.sub(r"\D", "", value)) <= 15:
                raise HTTPException(400, f"“{value}” doesn't look like a phone number.")
        else:
            raise HTTPException(400, "A contact must be an email or a phone number.")
        cleaned.append({"kind": kind, "value": value, "name": name, "source": "job" if c.source == "job" else "manual"})
    return cleaned


def require_resume():
    resume = get_setting("resume").strip()
    if len(resume) < 100:
        raise HTTPException(400, "Add your resume first (the My Resume tab).")
    return resume


# ---------- AI call log and agent settings ----------

def log_call(app_id, stage, provider, model_name, status, message="", started=None):
    """Record which provider was called, when, and whether it worked. Never stores prompts or answers."""
    with db() as conn:
        conn.execute("insert into ai_calls (application_id, stage, provider, model, status, message, started_at, finished_at)"
                     " values (?, ?, ?, ?, ?, ?, ?, ?)",
                     (app_id, stage, provider, model_name, status, message[:300], started or time.time(), time.time()))


async def call_claude(app_id, stage, fn, *args, **kwargs):
    """Agent B (writing). Every call uses the one fixed Anthropic model; errors keep earlier saved results."""
    started = time.time()
    try:
        result = await asyncio.to_thread(fn, *args, **kwargs)
    except ai.AIError as error:
        if app_id:
            log_call(app_id, stage, ai.PROVIDER, ai.model(), "failed", str(error), started)
        raise
    if app_id:
        log_call(app_id, stage, ai.PROVIDER, ai.model(), "completed", "", started)
    return result


def openai_ready():
    return openai_agent.config_status(get_setting("openai_consent", "0") == "1")


async def call_openai(app_id, stage, fn, *args):
    """Agent A (recruitment intelligence) on the one fixed OpenAI model. Raises AgentUnavailable / AgentError."""
    ready, reason = openai_ready()
    if not ready:
        raise openai_agent.AgentUnavailable(reason)
    started = time.time()
    try:
        result = await asyncio.to_thread(fn, *args)
    except (openai_agent.AgentError, openai_agent.AgentUnavailable) as error:
        if app_id:
            log_call(app_id, stage, openai_agent.PROVIDER, openai_agent.model(), "failed", str(error), started)
        raise
    if app_id:
        log_call(app_id, stage, openai_agent.PROVIDER, openai_agent.model(), "completed", "", started)
    return result


def memory_on():
    return memory.enabled(get_setting)


def profile_for(job_description):
    """Approved, relevant facts for this job (or nothing when memory is switched off)."""
    if not memory_on():
        return [], ""
    with db() as conn:
        facts = memory.relevant_facts(conn, job_description)
    return facts, memory.profile_text(facts)


def style_profile(job_description):
    if not memory_on():
        return ""
    with db() as conn:
        facts = memory.relevant_facts(conn, job_description)
        prefs = memory.style_preferences(conn)
    return memory.profile_text(facts, prefs)


@app.get("/api/settings/agents")
def agent_settings():
    ready, reason = openai_ready()
    anthropic_problem = config.anthropic_problem()
    return {
        "openai": {"provider": "OpenAI", "model": openai_agent.model(), "fixed_model": config.OPENAI_FIXED_MODEL, "role": config.OPENAI_ROLE,
                   "key_set": bool(os.environ.get("OPENAI_API_KEY", "").strip()), "consent": get_setting("openai_consent", "0") == "1",
                   "ready": ready, "reason": reason},
        "anthropic": {"provider": "Anthropic", "model": ai.model(), "fixed_model": config.ANTHROPIC_FIXED_MODEL, "role": config.ANTHROPIC_ROLE,
                      "key_set": bool(os.environ.get("ANTHROPIC_API_KEY", "").strip()), "ready": not anthropic_problem,
                      "reason": anthropic_problem},
        "memory_enabled": memory_on(),
        "profile": profile_state(),
    }


@app.put("/api/settings/agents")
def save_agent_settings(body: AgentSettingsIn):
    if body.openai_consent is not None:
        set_setting("openai_consent", "1" if body.openai_consent else "0")
    if body.memory_enabled is not None:
        set_setting("memory_enabled", "1" if body.memory_enabled else "0")
    return agent_settings()


# ---------- resume ----------

@app.get("/api/resume")
def read_resume():
    with db() as conn:
        f = conn.execute("select name, uploaded_at from resume_files order by uploaded_at desc limit 1").fetchone()
    return {"text": get_setting("resume"), "updated_at": get_setting("resume_updated", ""),
            "file": {"name": f["name"], "uploaded_at": f["uploaded_at"]} if f else None}


@app.put("/api/resume")
def save_resume(body: ResumeIn):
    text = body.text.strip()[:MAX_TEXT]
    set_setting("resume", text)
    set_setting("resume_updated", datetime.datetime.now().isoformat(timespec="minutes"))
    return {"ok": True, "chars": len(text), "profile": profile_state()}


def resume_hash(text=None):
    return hashlib.sha256((get_setting("resume") if text is None else text).strip().encode()).hexdigest()[:16]


def profile_state():
    """Whether the candidate profile was extracted from the current master resume."""
    done = get_setting("profile_resume_hash", "")
    has_resume = len(get_setting("resume").strip()) >= 100
    return {"extracted_at": get_setting("profile_extracted_at", ""), "needs_refresh": has_resume and done != resume_hash(),
            "memory_enabled": memory_on()}


@app.post("/api/profile/extract")
async def extract_profile():
    """OpenAI reads the master resume once and suggests profile facts. Python verifies each one against the
    resume; they wait as 'pending' until the candidate approves them. Run on a new or changed resume, or on request."""
    resume = require_resume()
    if not memory_on():
        raise HTTPException(400, "Memory is switched off. Turn it on in Memory & settings to build your profile.")
    facts = await call_openai(None, "profile_extraction", openai_agent.extract_profile, resume)
    with db() as conn:
        added, skipped = memory.store_profile_facts(conn, facts, resume)
    set_setting("profile_resume_hash", resume_hash(resume))
    set_setting("profile_extracted_at", datetime.datetime.now().isoformat(timespec="minutes"))
    return {"found": len(facts), "added": len(added), "skipped_unsupported": skipped, "profile": profile_state()}


@app.post("/api/resume/file")
def parse_resume_file(body: FileIn):
    try:
        data = base64.b64decode(body.data)
    except ValueError:
        raise HTTPException(400, "That file couldn't be read.")
    if len(data) > 10_000_000:
        raise HTTPException(400, "That file is too big (10 MB max).")
    name = Path(body.name).name[:200]
    text = resume_from_file(name, data).strip()
    audit = ats_audit.audit_file(name, data) if name.lower().endswith((".pdf", ".docx")) else None
    if name.lower().endswith((".pdf", ".docx")):
        # Keep the latest original file on this computer, so its layout can be audited.
        with db() as conn:
            conn.execute("delete from resume_files")
            conn.execute("insert into resume_files (name, data, uploaded_at) values (?, ?, ?)", (name, data, time.time()))
    if len(text) < 50:
        raise HTTPException(400, "No text found in that file. If it is a scanned PDF, paste the text instead.")
    return {"text": text[:MAX_TEXT], "ats": audit}


@app.get("/api/resume/ats")
def resume_ats():
    with db() as conn:
        f = conn.execute("select name, data from resume_files order by uploaded_at desc limit 1").fetchone()
    if not f:
        return ats_audit.not_assessed()
    return {**ats_audit.audit_file(f["name"], f["data"]), "file_name": f["name"]}


@app.delete("/api/resume/file")
def delete_resume_file():
    with db() as conn:
        conn.execute("delete from resume_files")
    return {"ok": True}


@app.post("/api/fetch-job")
async def fetch_job(body: FetchIn):
    return await asyncio.to_thread(fetch_job_page, body.url.strip())


# ---------- analysis: one OpenAI call per job ----------

@app.post("/api/analyze")
async def analyze(body: AnalyzeIn):
    resume = require_resume()
    jd = body.job_description.strip()[:MAX_TEXT]
    if len(jd) < 150:
        raise HTTPException(400, "The job description is too short. Paste the full posting.")
    facts, profile = profile_for(jd)
    started = time.time()
    result = await call_openai(None, "analysis", openai_agent.analyze, resume, jd, profile)
    now = time.time()
    with db() as conn:
        cursor = conn.execute(
            "insert into applications (title, company, location, url, job_description, fit_score, interview_chance, analysis, contacts,"
            " analysis_provider, analysis_model, memory_used, created_at, updated_at) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (result["job_title"], result["company"], result["location"], body.url.strip(), jd,
             result["fit_score"], result["interview_chance"], json.dumps(result), json.dumps(extract_contacts(jd)),
             openai_agent.PROVIDER, openai_agent.model(),
             json.dumps([{"id": f["id"], "category": f["category"], "value": f["value"]} for f in facts]), now, now),
        )
        app_id = cursor.lastrowid
        suggested = memory.suggest_from_analysis(conn, app_id, result, resume) if memory_on() else []
    log_call(app_id, "analysis", openai_agent.PROVIDER, openai_agent.model(), "completed", "", started)
    out = row_to_app(load_app(app_id))
    out["suggested_facts"] = len(suggested)
    return out


def load_app(app_id):
    with db() as conn:
        row = conn.execute("select * from applications where id = ?", (app_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Application not found.")
    return row


# ---------- documents: Claude writes from OpenAI's analysis, Python checks, the candidate approves ----------

def source_text(resume, job_description):
    """Everything a document may truthfully draw on: the resume plus approved relevant facts."""
    _, profile = profile_for(job_description)
    return resume + "\n" + profile


@app.post("/api/applications/{app_id}/documents")
async def make_documents(app_id: int):
    resume = require_resume()
    row = load_app(app_id)
    analysis = openai_agent.normalize_analysis(json.loads(row["analysis"])) if row["analysis"] else None
    profile = style_profile(row["job_description"])
    args = (resume, row["job_description"], analysis) + ((profile,) if profile else ())
    result = await call_claude(app_id, "documents", ai.documents, *args)
    source = source_text(resume, row["job_description"])
    checks = [f"“{n}” appears in the CV but not in your resume. Confirm it is true." for n in ai.unsupported_numbers(result["cv"], source)]
    checks += [f"“{n}” appears in the cover letter but not in your resume. Confirm it is true." for n in ai.unsupported_numbers(result["cover_letter"], source)]
    checks += [f"Generic phrase in the documents: “{p}”." for p in ai.AI_CLICHES if p in (result["cv"] + result["cover_letter"]).lower()]
    missing = [m for m in ((analysis or {}).get("missing_skills") or []) if len(m) > 2 and re.search(rf"(?i)\b{re.escape(m)}\b", result["cv"])
               and not re.search(rf"(?i)\b{re.escape(m)}\b", source)]
    checks += [f"The CV mentions “{m}”, which the analysis found missing from your resume. Remove it unless it is true." for m in missing]
    export, _ = ats_audit.recheck_export(result["cv"], "CV")  # Python re-reads the generated file right away
    with db() as conn:
        # The approved version (if any) is kept untouched in approved_cv / approved_cover_letter.
        conn.execute("update applications set cv = ?, cover_letter = ?, doc_notes = ?, claude_cv = ?, claude_cover_letter = ?, doc_checks = ?,"
                     " export_check = ?, doc_status = 'draft', updated_at = ? where id = ?",
                     (result["cv"], result["cover_letter"], json.dumps(result["notes"]), result["cv"], result["cover_letter"],
                      json.dumps(checks), json.dumps(export), time.time(), app_id))
        if memory_on():  # Claude's style suggestions wait for approval like any other suggestion
            for pref in result.get("wording_preferences", [])[:3]:
                if pref.strip():
                    memory.upsert_fact(conn, "writing_style", pref, "ai_suggested", evidence="Suggested by Claude while writing documents.",
                                       source_ref=f"application:{app_id}")
    await run_cv_check(app_id)  # OpenAI scores the new CV; if that fails, Claude's documents are kept as they are
    return row_to_app(load_app(app_id))


async def run_cv_check(app_id):
    """One OpenAI call: ATS score of the current tailored CV, keywords, per-section scores and unsupported claims.
    Python adds a plain keyword count for the original resume and the CV, so the numbers can be compared."""
    resume = require_resume()
    row = load_app(app_id)
    if not row["cv"]:
        raise HTTPException(400, "Create the CV first.")
    analysis = openai_agent.normalize_analysis(json.loads(row["analysis"])) if row["analysis"] else {}
    with db() as conn:
        conn.execute("update applications set cv_check_status = 'checking', cv_check_error = '' where id = ?", (app_id,))
    try:
        result = await call_openai(app_id, "cv_check", openai_agent.check_cv, resume, row["job_description"], row["cv"], analysis)
    except (openai_agent.AgentError, openai_agent.AgentUnavailable) as error:
        with db() as conn:  # keep any earlier successful check; record only this attempt's failure
            conn.execute("update applications set cv_check_status = 'failed', cv_check_error = ?, updated_at = ? where id = ?",
                         (str(error), time.time(), app_id))
        return False
    keywords = analysis.get("ats_keywords") or []
    result["ats_score_before"] = analysis.get("ats_keyword_score")  # OpenAI's score for the original resume
    result["python"] = {"resume": ats_audit.keyword_coverage(resume, keywords), "cv": ats_audit.keyword_coverage(row["cv"], keywords)}
    result["checked_at"] = datetime.datetime.now().isoformat(timespec="minutes")
    with db() as conn:
        conn.execute("update applications set cv_check = ?, cv_check_status = 'completed', cv_check_error = '', updated_at = ? where id = ?",
                     (json.dumps(result), time.time(), app_id))
    return True


class OptimizeIn(BaseModel):
    have: list[str] = []      # missing keywords the candidate says they really have
    learning: list[str] = []  # missing keywords the candidate is learning (shown only under "Currently learning")


@app.post("/api/applications/{app_id}/ats-optimize")
async def ats_optimize(app_id: int, body: OptimizeIn):
    """OpenAI rewrites the working CV for the ATS, adding only skills the resume supports or the candidate ticked.
    Python then counts the job keywords before and after, and flags any unticked missing keyword that slipped in."""
    resume = require_resume()
    row = load_app(app_id)
    if not row["cv"]:
        raise HTTPException(400, "Create the CV first.")
    if not row["cv_check"]:
        raise HTTPException(400, "Run the ATS check first, so OpenAI knows which keywords are missing.")
    clean = lambda items: [x.strip()[:100] for x in dict.fromkeys(items) if x.strip()][:40]  # noqa: E731
    have, learning = clean(body.have), clean(body.learning)
    learning = [x for x in learning if x not in have]
    report = json.loads(row["cv_check"])
    if memory_on():  # remember the answers, so they are not asked again and later CVs can use them
        with db() as conn:
            for value, label in [(x, x) for x in have] + [(x, f"{x} (currently learning)") for x in learning]:
                fact, _ = memory.upsert_fact(conn, "skill", label, "candidate_provided", evidence="Confirmed by you in the ATS optimiser.",
                                             source_ref=f"application:{app_id}")
                conn.execute("update candidate_facts set verification = 'candidate_confirmed' where id = ?", (fact["id"],))
    _, profile = profile_for(row["job_description"])
    result = await call_openai(app_id, "cv_optimize", openai_agent.optimize_cv, resume, row["job_description"], row["cv"],
                               report, have, learning, profile)
    new_cv = result["cv"].strip()
    if not new_cv:
        raise HTTPException(502, "OpenAI returned an empty CV. Your current CV was kept.")
    analysis = json.loads(row["analysis"]) if row["analysis"] else {}
    keywords = list(dict.fromkeys((analysis.get("ats_keywords") or []) + report.get("keywords_found", []) + report.get("keywords_missing", [])))
    chosen = {x.lower() for x in have + learning}
    unticked = [k for k in report.get("keywords_missing", []) if k.lower() not in chosen]
    slipped = [k for k in ats_audit.keyword_coverage(new_cv, unticked)["found"]
               if k not in ats_audit.keyword_coverage(resume + "\n" + row["cv"], [k])["found"]]
    summary = {"have": have, "learning": learning, "keywords_added": result["keywords_added"], "changes": result["changes"],
               "warnings": [f"“{k}” was added although you didn't tick it. Remove it unless it is true." for k in slipped],
               "before": ats_audit.keyword_coverage(row["cv"], keywords), "after": ats_audit.keyword_coverage(new_cv, keywords),
               "at": datetime.datetime.now().isoformat(timespec="minutes")}
    changes = {"cv": new_cv, "ats_optimize": json.dumps(summary), "cv_check_status": "outdated", "updated_at": time.time()}
    if row["doc_status"] == "approved":
        changes["doc_status"] = "awaiting_approval"
    with db() as conn:
        conn.execute(f"update applications set {', '.join(k + ' = ?' for k in changes)} where id = ?", (*changes.values(), app_id))
    return row_to_app(load_app(app_id))


@app.post("/api/applications/{app_id}/cv-check")
async def cv_check(app_id: int):
    """Re-run OpenAI's ATS check, e.g. after editing the CV."""
    await run_cv_check(app_id)
    return row_to_app(load_app(app_id))


@app.post("/api/applications/{app_id}/documents/approve")
def approve_documents(app_id: int):
    """Save the current working CV and letter as the approved version and re-check the exported DOCX."""
    row = load_app(app_id)
    if not row["cv"]:
        raise HTTPException(400, "There is no CV to approve yet.")
    check, _ = ats_audit.recheck_export(row["cv"], "CV")
    with db() as conn:
        conn.execute("update applications set approved_cv = cv, approved_cover_letter = cover_letter, doc_status = 'approved',"
                     " approved_at = ?, export_check = ?, updated_at = ? where id = ?",
                     (datetime.datetime.now().isoformat(timespec="minutes"), json.dumps(check), time.time(), app_id))
    return row_to_app(load_app(app_id))


@app.get("/api/applications/{app_id}/cv.docx")
def download_cv_docx(app_id: int, version: str = "current"):
    row = load_app(app_id)
    text = row["approved_cv"] if version == "approved" else row["cv"]
    if not text:
        raise HTTPException(404, "No CV for that version.")
    _, data = ats_audit.recheck_export(text, "CV")
    name = re.sub(r"[^\w .-]", "", f"CV - {row['company'] or ''} {row['title'] or ''}").strip()[:80] or "CV"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{name}.docx"'})


@app.post("/api/applications/{app_id}/export-check")
def export_check(app_id: int):
    """Re-check the current working CV without approving it."""
    row = load_app(app_id)
    if not row["cv"]:
        raise HTTPException(400, "There is no CV yet.")
    check, _ = ats_audit.recheck_export(row["cv"], "CV")
    return check


# ---------- outreach ----------

@app.post("/api/applications/{app_id}/outreach")
async def make_outreach(app_id: int, body: OutreachIn):
    resume = require_resume()
    row = load_app(app_id)
    analysis = json.loads(row["analysis"]) if row["analysis"] else None
    result = await call_claude(app_id, "outreach", ai.outreach, resume, row["job_description"], analysis,
                               body.contact_name.strip()[:80], row["status"])
    with db() as conn:
        conn.execute("update applications set outreach = ?, updated_at = ? where id = ?",
                     (json.dumps(result), time.time(), app_id))
    return row_to_app(load_app(app_id))


@app.get("/api/applications")
def list_apps():
    with db() as conn:
        rows = conn.execute("select * from applications order by created_at desc").fetchall()
    return [row_to_app(r, full=False) for r in rows]


@app.get("/api/applications/{app_id}")
def get_app(app_id: int):
    return row_to_app(load_app(app_id))


@app.patch("/api/applications/{app_id}")
def update_app(app_id: int, body: UpdateIn):
    row = load_app(app_id)
    changes = body.model_dump(exclude_none=True)
    if body.contacts is not None:
        changes["contacts"] = json.dumps(clean_contacts(body.contacts))
    if body.outreach is not None:
        draft = body.outreach
        old = _json(row["outreach"], {}) or {}
        message = {"subject": draft.subject[:300], "email": draft.email[:MAX_TEXT], "short_message": draft.short_message[:2000],
                   "follow_up": (draft.follow_up or old.get("follow_up", ""))[:3000]}
        changes["outreach"] = json.dumps(message)
    if "status" in changes and changes["status"] not in STATUSES:
        raise HTTPException(400, "Unknown status.")
    if ("cv" in changes or "cover_letter" in changes) and row["doc_status"] == "approved":
        changes["doc_status"] = "awaiting_approval"  # a manual edit after approval needs approving again
    if "cv" in changes and changes["cv"] != row["cv"] and row["cv_check_status"] == "completed":
        changes["cv_check_status"] = "outdated"  # the ATS check was for the earlier text
    if changes.get("status") == "Applied" and "applied_on" not in changes:
        if not row["applied_on"]:
            changes["applied_on"] = datetime.date.today().isoformat()
    if changes:
        sets = ", ".join(f"{k} = ?" for k in changes)
        with db() as conn:
            conn.execute(f"update applications set {sets}, updated_at = ? where id = ?", (*changes.values(), time.time(), app_id))
    return row_to_app(load_app(app_id))


@app.delete("/api/applications/{app_id}")
def delete_app(app_id: int):
    load_app(app_id)
    with db() as conn:
        conn.execute("delete from applications where id = ?", (app_id,))
    return {"ok": True}


# ---------- outcomes ----------

@app.get("/api/applications/{app_id}/outcomes")
def get_outcomes(app_id: int):
    load_app(app_id)
    with db() as conn:
        return memory.list_outcomes(conn, app_id)


@app.post("/api/applications/{app_id}/outcomes")
def add_outcome(app_id: int, body: OutcomeIn):
    row = load_app(app_id)
    if body.date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", body.date):
        raise HTTPException(400, "Use a date like 2026-12-09.")
    with db() as conn:
        try:
            memory.add_outcome(conn, app_id, body.outcome, body.date or datetime.date.today().isoformat(), body.notes)
        except ValueError as error:
            raise HTTPException(400, str(error))
        # Move the tracker status forward to match (never backwards from Offer/Rejected).
        new = OUTCOME_TO_STATUS.get(body.outcome)
        if new and STATUSES.index(new) > STATUSES.index(row["status"]) and row["status"] not in ("Offer", "Rejected"):
            conn.execute("update applications set status = ?, applied_on = case when applied_on = '' and ? = 'Applied' then ? else applied_on end,"
                         " updated_at = ? where id = ?", (new, new, body.date or datetime.date.today().isoformat(), time.time(), app_id))
    return row_to_app(load_app(app_id))


@app.delete("/api/outcomes/{outcome_id}")
def remove_outcome(outcome_id: int):
    with db() as conn:
        if not memory.delete_outcome(conn, outcome_id):
            raise HTTPException(404, "Outcome not found.")
    return {"ok": True}


# ---------- memory ----------

@app.get("/api/memory")
def get_memory():
    with db() as conn:
        return {"enabled": memory_on(), "facts": memory.list_facts(conn), "feedback": memory.list_feedback(conn),
                "insights": memory.insights(conn), "categories": memory.CATEGORIES, "outcomes": memory.OUTCOMES}


@app.post("/api/memory/facts")
def add_fact(body: FactIn):
    with db() as conn:
        try:
            fact, _ = memory.upsert_fact(conn, body.category, body.value, "candidate_provided", body.evidence, "entered by you")
        except ValueError as error:
            raise HTTPException(400, str(error))
    return fact


@app.patch("/api/memory/facts/{fact_id}")
def edit_fact(fact_id: int, body: FactUpdateIn):
    with db() as conn:
        try:
            fact = memory.update_fact(conn, fact_id, body.value, body.status, body.evidence, body.category)
        except ValueError as error:
            raise HTTPException(400, str(error))
    if not fact:
        raise HTTPException(404, "Fact not found.")
    return fact


@app.delete("/api/memory/facts/{fact_id}")
def remove_fact(fact_id: int):
    with db() as conn:
        if not memory.delete_fact(conn, fact_id):
            raise HTTPException(404, "Fact not found.")
    return {"ok": True}


@app.delete("/api/memory")
def clear_memory():
    with db() as conn:
        memory.delete_all(conn)
    return {"ok": True}


@app.get("/api/memory/export")
def export_memory():
    with db() as conn:
        data = memory.as_json(conn)
    return Response(data, media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="vegeta-memory.json"'})


@app.patch("/api/memory/feedback/{feedback_id}")
def edit_feedback(feedback_id: int, body: FeedbackUpdateIn):
    with db() as conn:
        if not memory.set_feedback_persistent(conn, feedback_id, body.persistent):
            raise HTTPException(404, "Feedback not found.")
    return {"ok": True}


@app.delete("/api/memory/feedback/{feedback_id}")
def remove_feedback(feedback_id: int):
    with db() as conn:
        if not memory.delete_feedback(conn, feedback_id):
            raise HTTPException(404, "Feedback not found.")
    return {"ok": True}


@app.get("/api/stats")
def stats():
    with db() as conn:
        rows = conn.execute("select status, fit_score, interview_chance, created_at, applied_on from applications").fetchall()
    by_status = {s: 0 for s in STATUSES}
    for r in rows:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    sent = by_status["Applied"] + by_status["Interview"] + by_status["Offer"] + by_status["Rejected"]
    fits = [r["fit_score"] for r in rows if r["fit_score"] is not None]
    chances = [r["interview_chance"] for r in rows if r["interview_chance"] is not None]
    today = datetime.date.today()
    weeks = []
    for back in range(7, -1, -1):
        start = today - datetime.timedelta(days=today.weekday() + 7 * back)
        end = start + datetime.timedelta(days=7)
        count = sum(1 for r in rows if r["applied_on"] and start.isoformat() <= r["applied_on"] < end.isoformat())
        weeks.append({"week": start.isoformat(), "count": count})
    return {
        "total": len(rows),
        "by_status": by_status,
        "sent": sent,
        "interview_rate": round(100 * (by_status["Interview"] + by_status["Offer"]) / sent) if sent else None,
        "avg_fit": round(sum(fits) / len(fits)) if fits else None,
        "avg_chance": round(sum(chances) / len(chances)) if chances else None,
        "weeks": weeks,
        "statuses": STATUSES,
    }


init_db()
app.mount("/", StaticFiles(directory=HERE / "static", html=True), name="static")

if __name__ == "__main__":
    # Names only: values are never printed.
    print(f".env: {', '.join(ENV_LOADED) if ENV_LOADED else 'no values set (using Windows environment variables)'}", flush=True)
    print(f"My Job Portal running at http://localhost:{PORT}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=PORT)
