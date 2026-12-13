"""Candidate intelligence: approved facts, feedback and application outcomes, stored in the local SQLite database.

Rules:
- Nothing inferred by an AI becomes a fact by itself. AI or document-based suggestions are saved as "pending"
  and are only used after the candidate approves them. Facts the candidate types in are approved directly.
- Job requirements are never saved as candidate skills.
- A corrected fact updates the existing entry (same category + normalised value) instead of adding a duplicate.
- Only approved facts relevant to the job are sent to an AI, never the whole memory or other applications."""
import json
import re
import time

CATEGORIES = ["skill", "experience", "education", "certification", "language", "project", "achievement", "portfolio",
              "target_role", "location", "work_preference", "writing_style"]
# Python's check of an extracted fact against the master resume (never the AI's own claim).
VERIFICATIONS = ["verified_in_resume", "partly_found", "not_found", "candidate_confirmed"]
SOURCES = ["candidate_provided", "document_supported", "ai_suggested"]
STATUSES = ["pending", "approved", "rejected", "outdated"]
OUTCOMES = ["applied", "recruiter_contacted", "interview_invited", "assessment_requested", "rejected",
            "offer_received", "withdrawn", "no_response"]
FEEDBACK_KINDS = ["accepted_change", "rejected_change", "accepted_revision", "rejected_revision", "correction", "style_preference"]

SCHEMA = """
create table if not exists candidate_facts (
    id integer primary key,
    category text not null,
    value text not null,
    norm_key text not null,
    source text not null,
    source_ref text not null default '',
    evidence text not null default '',
    status text not null default 'pending',
    verification text not null default '',
    created_at real not null,
    updated_at real not null,
    unique (category, norm_key)
);
create index if not exists idx_facts_status on candidate_facts(status);
create table if not exists feedback (
    id integer primary key,
    application_id integer references applications(id) on delete set null,
    kind text not null,
    item text not null,
    reason text not null default '',
    persistent integer not null default 0,
    created_at real not null
);
create index if not exists idx_feedback_app on feedback(application_id);
create table if not exists outcomes (
    id integer primary key,
    application_id integer not null references applications(id) on delete cascade,
    outcome text not null,
    date text not null default '',
    notes text not null default '',
    created_at real not null
);
create index if not exists idx_outcomes_app on outcomes(application_id);
"""

# Related terms so a Data Analyst job also finds "Power BI" or "dashboards", etc.
RELATED = [
    {"data", "analyst", "analytics", "analysis", "sql", "python", "power", "bi", "tableau", "excel", "dashboard",
     "dashboards", "reporting", "kpi", "statistics", "pandas", "visualisation", "visualization", "etl"},
    {"business", "stakeholder", "stakeholders", "requirements", "process", "processes", "jira", "confluence",
     "documentation", "reporting", "workshops", "bpmn", "agile", "scrum", "user", "stories"},
    {"machine", "learning", "ml", "model", "models", "scikit", "tensorflow", "pytorch", "nlp", "ai", "statistics"},
    {"cloud", "aws", "azure", "gcp", "docker", "kubernetes", "devops", "ci", "cd", "terraform"},
    {"marketing", "seo", "campaign", "campaigns", "google", "ads", "analytics", "crm", "hubspot", "salesforce"},
]
STOP = {"and", "or", "the", "a", "an", "of", "in", "to", "with", "for", "on", "at", "und", "der", "die", "das", "mit",
        "für", "in", "von", "zu", "auf", "experience", "years", "year", "skills", "knowledge", "kenntnisse", "erfahrung"}
ALWAYS_RELEVANT = {"language", "target_role", "location", "work_preference"}


def migrate(conn):
    """Add columns introduced after a database was created (alter table, never recreate)."""
    have = {row[1] for row in conn.execute("pragma table_info(candidate_facts)")}
    if "verification" not in have:
        conn.execute("alter table candidate_facts add column verification text not null default ''")


def verify_against(resume, value, evidence=""):
    """How well the master resume supports a fact: the quote is in it, most words are in it, or not."""
    text = re.sub(r"\s+", " ", (resume or "").lower())
    quote = re.sub(r"\s+", " ", (evidence or "").lower()).strip(" .\"'“”")
    if quote and len(quote) >= 4 and quote in text:
        return "verified_in_resume"
    words = tokens(value)
    if not words:
        return "not_found"
    found = sum(w in text for w in words) / len(words)
    return "verified_in_resume" if found >= 0.8 else "partly_found" if found >= 0.4 else "not_found"


def store_profile_facts(conn, facts, resume):
    """Save facts extracted from the master resume as pending suggestions, each with Python's verification.
    Facts the resume doesn't support are dropped. Returns (added, skipped)."""
    added, skipped = [], 0
    for f in facts:
        check = verify_against(resume, f["value"], f.get("evidence", ""))
        if check == "not_found":
            skipped += 1
            continue
        fact, created = upsert_fact(conn, f["category"], f["value"], "document_supported", evidence=f.get("evidence", ""),
                                    source_ref="resume:profile_extraction")
        if fact["status"] == "pending":
            conn.execute("update candidate_facts set verification = ? where id = ?", (check, fact["id"]))
        if created:
            added.append(fact)
    return added, skipped


def norm_key(value):
    return re.sub(r"[^a-z0-9äöüß+#]+", " ", value.lower()).strip()


def tokens(text):
    return {t for t in re.findall(r"[a-zäöüß0-9+#]+", (text or "").lower()) if t not in STOP and len(t) > 1}


def enabled(get_setting):
    return get_setting("memory_enabled", "1") == "1"


# ---------------- facts ----------------

def fact_row(row):
    return dict(row)


def list_facts(conn, status=None):
    if status:
        rows = conn.execute("select * from candidate_facts where status = ? order by category, value", (status,)).fetchall()
    else:
        rows = conn.execute("select * from candidate_facts order by status, category, value").fetchall()
    return [fact_row(r) for r in rows]


def upsert_fact(conn, category, value, source, evidence="", source_ref="", status=None):
    """Add a fact or update the existing one with the same category and normalised value.
    Returns (fact, created). A suggestion never overrides the candidate's earlier decision."""
    value = value.strip()[:300]
    if category not in CATEGORIES:
        raise ValueError("Unknown category.")
    if source not in SOURCES:
        raise ValueError("Unknown source.")
    if not value:
        raise ValueError("The fact is empty.")
    key = norm_key(value)
    now = time.time()
    status = status or ("approved" if source == "candidate_provided" else "pending")
    existing = conn.execute("select * from candidate_facts where category = ? and norm_key = ?", (category, key)).fetchone()
    if existing:
        if source != "candidate_provided" and existing["status"] in ("approved", "rejected", "outdated"):
            return fact_row(existing), False  # don't resurrect or downgrade the candidate's decision
        conn.execute("update candidate_facts set value = ?, source = ?, evidence = ?, source_ref = ?, status = ?, updated_at = ? where id = ?",
                     (value, source, evidence[:500] or existing["evidence"], source_ref or existing["source_ref"], status, now, existing["id"]))
        return fact_row(conn.execute("select * from candidate_facts where id = ?", (existing["id"],)).fetchone()), False
    cur = conn.execute("insert into candidate_facts (category, value, norm_key, source, source_ref, evidence, status, created_at, updated_at)"
                       " values (?, ?, ?, ?, ?, ?, ?, ?, ?)", (category, value, key, source, source_ref, evidence[:500], status, now, now))
    return fact_row(conn.execute("select * from candidate_facts where id = ?", (cur.lastrowid,)).fetchone()), True


def update_fact(conn, fact_id, value=None, status=None, evidence=None, category=None):
    row = conn.execute("select * from candidate_facts where id = ?", (fact_id,)).fetchone()
    if not row:
        return None
    if status is not None and status not in STATUSES:
        raise ValueError("Unknown status.")
    new_value = (value or row["value"]).strip()[:300]
    new_category = category or row["category"]
    if new_category not in CATEGORIES:
        raise ValueError("Unknown category.")
    key = norm_key(new_value)
    clash = conn.execute("select id from candidate_facts where category = ? and norm_key = ? and id != ?", (new_category, key, fact_id)).fetchone()
    if clash:  # the corrected value already exists: keep one entry
        conn.execute("delete from candidate_facts where id = ?", (clash["id"],))
    # Editing a fact is the candidate's own correction, so it becomes candidate-provided.
    source = "candidate_provided" if value is not None and value.strip() != row["value"] else row["source"]
    verification = "candidate_confirmed" if source == "candidate_provided" and row["source"] != "candidate_provided" else row["verification"]
    conn.execute("update candidate_facts set value = ?, norm_key = ?, category = ?, status = ?, evidence = ?, source = ?, verification = ?,"
                 " updated_at = ? where id = ?",
                 (new_value, key, new_category, status or row["status"], row["evidence"] if evidence is None else evidence[:500],
                  source, verification, time.time(), fact_id))
    return fact_row(conn.execute("select * from candidate_facts where id = ?", (fact_id,)).fetchone())


def delete_fact(conn, fact_id):
    return conn.execute("delete from candidate_facts where id = ?", (fact_id,)).rowcount > 0


def delete_all(conn):
    """Everything the memory holds: facts, feedback and recorded outcomes. Applications themselves stay."""
    conn.execute("delete from candidate_facts")
    conn.execute("delete from feedback")
    conn.execute("delete from outcomes")


def relevant_facts(conn, job_description, limit=25):
    """Approved facts that relate to this job. Unrelated facts and other applications are left out."""
    job = tokens(job_description)
    expanded = set(job)
    for group in RELATED:
        if len(job & group) >= 2:
            expanded |= group
    scored = []
    for row in conn.execute("select * from candidate_facts where status = 'approved'").fetchall():
        if row["category"] == "writing_style":
            continue
        if row["category"] in ALWAYS_RELEVANT:
            scored.append((100, row))
            continue
        fact = tokens(row["value"] + " " + (row["evidence"] if row["category"] in ("experience", "project") else ""))
        direct = len(fact & job)
        related = len(fact & expanded) - direct
        score = 3 * direct + related
        if score > 0:
            scored.append((score, row))
    scored.sort(key=lambda pair: -pair[0])
    return [fact_row(row) for _, row in scored[:limit]]


def style_preferences(conn):
    facts = [r["value"] for r in conn.execute("select value from candidate_facts where status = 'approved' and category = 'writing_style'")]
    prefs = [r["item"] for r in conn.execute("select item from feedback where persistent = 1 order by created_at desc limit 10")]
    return facts + prefs


def profile_text(facts, preferences=()):
    """The text block given to the AI. Only approved facts, labelled by category."""
    lines = [f"- {f['category'].replace('_', ' ')}: {f['value']}" + (f" (evidence: {f['evidence']})" if f.get("evidence") else "")
             for f in facts]
    if preferences:
        lines.append("Writing preferences approved by the candidate:")
        lines += [f"- {p}" for p in preferences]
    if not lines:
        return ""
    return "Approved by the candidate (use as facts only where relevant to this job):\n" + "\n".join(lines)


CEFR_RE = re.compile(r"(?i)\b(german|deutsch|english|englisch|french|französisch|spanish|spanisch|hindi|urdu|arabic|turkish)\b[^\n]{0,40}?\b(A1|A2|B1|B2|C1|C2|native|muttersprache|fluent|fließend)\b")


def suggest_from_analysis(conn, application_id, analysis, resume):
    """After an analysis, propose facts that the resume supports (pending until approved).
    Only skills the analysis found IN the resume, and language levels written in the resume. Never missing skills."""
    title = analysis.get("job_title") or "a job"
    suggested = []
    resume_lower = (resume or "").lower()
    for skill in analysis.get("matched_skills", [])[:15]:
        if skill and skill.lower() in resume_lower:  # only when the resume literally shows it
            fact, created = upsert_fact(conn, "skill", skill, "document_supported",
                                        evidence=f"Appears in your resume; matched for {title}.", source_ref=f"application:{application_id}")
            if created:
                suggested.append(fact)
    for lang, level in CEFR_RE.findall(resume or ""):
        fact, created = upsert_fact(conn, "language", f"{lang.title()} {level.upper() if len(level) == 2 else level.lower()}",
                                    "document_supported", evidence="Written in your resume.", source_ref="resume")
        if created:
            suggested.append(fact)
    return suggested


# ---------------- feedback ----------------

def add_feedback(conn, application_id, kind, item, reason=""):
    if kind not in FEEDBACK_KINDS:
        raise ValueError("Unknown feedback type.")
    cur = conn.execute("insert into feedback (application_id, kind, item, reason, persistent, created_at) values (?, ?, ?, ?, 0, ?)",
                       (application_id, kind, item[:600], reason[:300], time.time()))
    return dict(conn.execute("select * from feedback where id = ?", (cur.lastrowid,)).fetchone())


def list_feedback(conn):
    return [dict(r) for r in conn.execute("select * from feedback order by created_at desc limit 200")]


def set_feedback_persistent(conn, feedback_id, persistent):
    return conn.execute("update feedback set persistent = ? where id = ?", (1 if persistent else 0, feedback_id)).rowcount > 0


def delete_feedback(conn, feedback_id):
    return conn.execute("delete from feedback where id = ?", (feedback_id,)).rowcount > 0


# ---------------- outcomes ----------------

def add_outcome(conn, application_id, outcome, date="", notes=""):
    if outcome not in OUTCOMES:
        raise ValueError("Unknown outcome.")
    cur = conn.execute("insert into outcomes (application_id, outcome, date, notes, created_at) values (?, ?, ?, ?, ?)",
                       (application_id, outcome, date[:10], notes[:500], time.time()))
    return dict(conn.execute("select * from outcomes where id = ?", (cur.lastrowid,)).fetchone())


def list_outcomes(conn, application_id=None):
    if application_id is None:
        return [dict(r) for r in conn.execute("select * from outcomes order by date desc, created_at desc")]
    return [dict(r) for r in conn.execute("select * from outcomes where application_id = ? order by date, created_at", (application_id,))]


def delete_outcome(conn, outcome_id):
    return conn.execute("delete from outcomes where id = ?", (outcome_id,)).rowcount > 0


def insights(conn):
    """Descriptive counts with sample sizes. Correlation only: no claim about what caused an interview."""
    apps = conn.execute("select id, fit_score, doc_status from applications").fetchall()
    by_app = {}
    for row in conn.execute("select application_id, outcome from outcomes"):
        by_app.setdefault(row["application_id"], set()).add(row["outcome"])
    counts = {o: sum(1 for s in by_app.values() if o in s) for o in OUTCOMES}
    applied = [a for a in apps if "applied" in by_app.get(a["id"], set())]

    def rate(group):
        n = len(group)
        hits = sum(1 for a in group if by_app.get(a["id"], set()) & {"interview_invited", "assessment_requested", "offer_received"})
        return {"applications": n, "interviews": hits, "rate": round(100 * hits / n) if n else None}

    buckets = [("Fit 70+", lambda f: f is not None and f >= 70), ("Fit 50-69", lambda f: f is not None and 50 <= f < 70),
               ("Fit under 50", lambda f: f is not None and f < 50)]
    return {
        "applications_with_outcomes": len(by_app),
        "counts": counts,
        "by_fit": [{"group": name, **rate([a for a in applied if test(a["fit_score"])])} for name, test in buckets],
        "by_review": [
            {"group": "Tailored CV approved in the app", **rate([a for a in applied if a["doc_status"] == "approved"])},
            {"group": "Other applications", **rate([a for a in applied if a["doc_status"] != "approved"])},
        ],
        "note": "These are simple counts from your own records, not proof of what caused an interview. "
                "With fewer than about 20 applications per group, differences are mostly chance. Scoring is never changed automatically from these numbers.",
    }


def export(conn):
    return {
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "facts": list_facts(conn),
        "feedback": list_feedback(conn),
        "outcomes": list_outcomes(conn),
    }


def as_json(conn):
    return json.dumps(export(conn), ensure_ascii=False, indent=2)
