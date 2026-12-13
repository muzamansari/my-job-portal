"""Agent B (Anthropic, fixed model claude-sonnet-5-5): the writing specialist.

It writes the tailored CV, cover letter, recruiter email, LinkedIn message and follow-up, guided by the
OpenAI analysis. It never analyses or scores the job, and never estimates the interview chance."""
import json

import re

import anthropic

import config
from openai_agent import DATA_RULE
from schemas import STRING, STRINGS, SchemaError, obj, validate

PROVIDER = "Anthropic"


def model():
    return config.anthropic_model()

_client = None


class AIError(Exception):
    """A problem the user should see, in plain words."""


def client():
    global _client
    if _client is None:
        try:
            _client = anthropic.Anthropic()
        except anthropic.AnthropicError as error:
            raise AIError("The AI isn't set up. Set ANTHROPIC_API_KEY before starting the server.") from error
    return _client


def ask(system, prompt, schema, effort="medium"):
    """One Messages API request on the fixed Anthropic model (no fallback models) whose answer must match `schema`."""
    problem = config.anthropic_problem()
    if problem:
        raise AIError(problem)
    try:
        response = client().messages.create(
            model=model(),
            max_tokens=16000,
            system=system,
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.AuthenticationError as error:
        raise AIError("The AI key was rejected. Check ANTHROPIC_API_KEY.") from error
    except anthropic.RateLimitError as error:
        raise AIError("The AI is busy. Please try again in a minute.") from error
    except anthropic.APIConnectionError as error:
        raise AIError("Couldn't reach the AI. Check your internet connection.") from error
    except anthropic.APIStatusError as error:
        print(f"[ai] API error {error.status_code}: {error.message}", flush=True)
        raise AIError("The AI couldn't answer right now. Please try again.") from error
    except anthropic.AnthropicError as error:
        raise AIError("The AI isn't set up. Set ANTHROPIC_API_KEY before starting the server.") from error
    except TypeError as error:  # The SDK raises this when it finds no credentials at all.
        if "authentication" not in str(error):
            raise
        raise AIError("The AI isn't set up. Set ANTHROPIC_API_KEY before starting the server.") from error
    if response.stop_reason == "refusal":
        raise AIError("The AI declined this request. Try a different job description.")
    if response.stop_reason == "max_tokens":
        raise AIError("The AI's answer was cut off. Please try again.")
    text = next((block.text for block in response.content if block.type == "text"), "")
    try:
        return json.loads(text)
    except ValueError as error:
        raise AIError("The AI gave an answer we couldn't read. Please try again.") from error


def job_language(text):
    """Rough guess at the job ad's language from common words, used when no analysis says it."""
    words = re.findall(r"[a-zäöüß]+", (text or "").lower())
    german = sum(w in {"und", "der", "die", "das", "mit", "für", "sie", "wir", "ihre", "bei", "kenntnisse", "erfahrung", "aufgaben", "profil"} for w in words)
    english = sum(w in {"and", "the", "with", "for", "you", "we", "your", "our", "experience", "skills", "requirements", "team"} for w in words)
    if german > 2 * max(english, 1):
        return "German"
    if english > 2 * max(german, 1):
        return "English"
    return "mixed" if german and english else "unknown"


def _profile_block(profile):
    return f"\n\n<candidate_profile>\n{profile}\n</candidate_profile>" if profile else ""


def document_language(job_description, analysis=None):
    strategy = (analysis or {}).get("cv_tailoring_strategy") or {}
    language = strategy.get("document_language") or (analysis or {}).get("germany_market_assessment", {}).get("job_language")
    if language not in ("German", "English"):
        language = job_language(job_description)
    return "German" if language == "German" else "English"


def analysis_brief(analysis):
    """The parts of OpenAI's analysis the writer needs, as plain text (not the scores)."""
    if not analysis:
        return ""
    lines = []
    must = analysis.get("must_have_requirements") or []
    if must:
        lines.append("Must-have requirements: " + "; ".join(f"{r['requirement']} ({r['status']}: {r['evidence']})" for r in must))
    pref = analysis.get("preferred_requirements") or []
    if pref:
        lines.append("Preferred: " + "; ".join(f"{r['requirement']} ({r['status']})" for r in pref))
    for label, key in (("Matched skills", "matched_skills"), ("Partially shown", "partially_matched_skills"),
                       ("Missing (do NOT claim these)", "missing_skills"), ("Important job keywords", "ats_keywords"),
                       ("Recruiter concerns", "recruiter_concerns")):
        if analysis.get(key):
            lines.append(f"{label}: " + ", ".join(analysis[key]))
    kw = analysis.get("keyword_analysis") or {}
    if kw.get("rephrase"):
        lines.append("Same skill, job's wording: " + "; ".join(f"{r['resume_term']} → {r['job_term']}" for r in kw["rephrase"]))
    st = analysis.get("cv_tailoring_strategy") or {}
    if st:
        lines.append(f"Target headline: {st.get('target_title', '')}")
        lines.append(f"Summary focus: {st.get('summary_focus', '')}")
        for label, key in (("Experience to highlight", "experience_to_highlight"), ("Projects to highlight", "projects_to_highlight"),
                           ("Skills order", "skills_order"), ("Keywords to use where true", "keywords_to_use"),
                           ("Downplay", "things_to_downplay")):
            if st.get(key):
                lines.append(f"{label}: " + "; ".join(st[key]))
    return "\n".join(lines)


# ---------------- documents ----------------

DOCUMENTS_SCHEMA = obj({
    "cv": STRING,
    "cover_letter": STRING,
    "notes": STRINGS,
    "wording_preferences": STRINGS,
})

AI_CLICHES = [
    "results-driven", "passionate and dynamic", "proven track record", "highly motivated", "self-starter",
    "exceptional problem-solving", "cutting-edge", "leveraging", "synergy", "dynamic individual",
    "i am writing to express my interest", "i hope this email finds you well", "go-getter", "think outside the box",
]

WRITING_RULES = """Writing style (it must read like a careful human wrote it):
- Clear, specific, concise. Vary sentence openings. Accurate technical terms. Few adjectives.
- Never use these phrases or close variants: "results-driven", "passionate and dynamic", "proven track record", "highly motivated self-starter", "exceptional problem-solving abilities", "leveraging cutting-edge technologies", "synergy", "I am writing to express my interest".
- Experience bullets, where the resume supports it: ACTION + CONTEXT + TOOL/METHOD + RESULT. Keep a result only if the resume states it.
- Do not write to fool AI detectors; write to be credible."""

DOCUMENTS_SYSTEM = f"""You are a professional CV writer for the German and international job market. You tailor a candidate's real resume to one job, and write a matching cover letter. A recruitment analyst has already analysed the job; its findings and CV strategy are in <analysis>. Follow that strategy to decide what to highlight. Do not re-score the job or estimate interview chances.

Honesty is the first rule: use only facts that are in the resume or the approved candidate profile (employers, titles, dates, degrees, skills, numbers). Never invent employment, employers, job titles, dates, revenue, percentages, business outcomes, data volumes, certifications, technical skills or leadership. You may reword, reorder, emphasise, cut what's irrelevant, and use the job's vocabulary where the resume genuinely supports it. If a contact detail is missing, leave it out rather than making one up. Never present an academic or personal project as a job.

Language: write both documents in the language given in <context> (German ads get professional German, English ads get business English). Translate naturally, never word for word.

CV (Markdown):
- Start with "# Full Name", then one line with a professional title, then one line of contact details from the resume.
- Then: ## Professional Summary (German: ## Profil; 3 lines aimed at this role), ## Key Skills (German: ## Kenntnisse; ATS-friendly, grouped, job keywords first where true; languages with CEFR levels only if stated), ## Experience (German: ## Berufserfahrung; reverse-chronological, month/year dates, concise bullets), ## Education (German: ## Ausbildung), and other sections the resume supports (Projects/Projekte, Certifications/Zertifikate, Languages/Sprachen).
- Keep the real job titles, employers, dates and education exactly. Keep work history in reverse-chronological order. Put projects under Projects, never under Experience.
- Rewrite weak bullets; use the analysis' keywords only where the resume supports them; never mention a skill listed as missing.
- About two pages: cut weak or irrelevant points but keep relevant evidence.
- No photo, date of birth, marital status or nationality unless the candidate's resume includes them, and never add them.
- Plain Markdown only: headings, bullets, bold. No tables, no columns, no images, so applicant tracking systems can read it.

Cover letter (plain text with blank lines between paragraphs):
- 250-350 words, addressed to the contact if known, otherwise "Dear Hiring Team" / "Sehr geehrte Damen und Herren".
- Opening that names the role, two body paragraphs linking real achievements to the job's top needs, a short confident close, and a sign-off with the candidate's name.

{WRITING_RULES}

Candidate preferences in <candidate_profile> (style, structure) should be followed when they don't conflict with honesty.

notes: 2-5 short tips on what the candidate should check or add before sending (for example a gap they could honestly fill).
wording_preferences: 0-3 short, reusable style choices you made that the candidate may want to keep for future applications (e.g. "Lead bullets with the tool used"). Never facts about the candidate.

{DATA_RULE}"""


def documents(resume, job_description, analysis=None, profile=""):
    brief = analysis_brief(analysis)
    extra = f"\n\n<analysis>\n{brief}\n</analysis>" if brief else ""
    language = document_language(job_description, analysis)
    prompt = (f"<resume>\n{resume}\n</resume>\n\n<job_description>\n{job_description}\n</job_description>{extra}"
              + _profile_block(profile) + f"\n\n<context>\nWrite in: {language}\n</context>")
    result = ask(DOCUMENTS_SYSTEM, prompt, DOCUMENTS_SCHEMA, effort="medium")
    if isinstance(result, dict):
        result.setdefault("wording_preferences", [])  # optional extra; never fail a good CV over it
    try:
        validate(DOCUMENTS_SCHEMA, result)
    except SchemaError as error:
        raise AIError("The AI gave an answer we couldn't read. Please try again.") from error
    return result


# ---------------- outreach ----------------

OUTREACH_SCHEMA = obj({
    "subject": STRING,
    "email": STRING,
    "short_message": STRING,
    "follow_up": STRING,
})

OUTREACH_SYSTEM = f"""You write short, professional outreach messages from a job seeker to a recruiter or HR contact about one specific job, for German and international recruiters.

Honesty is the first rule: use only facts that are in the resume. Never invent experience, tools, numbers or a referral. Do not claim the candidate has already applied unless the status says Applied, Interview, Offer or Rejected.

Language: write in the language given in <context>. German messages use "Sie", a proper greeting ("Guten Tag Frau/Herr <Nachname>" when a full name is known, otherwise "Guten Tag") and a polite, direct tone.

subject: a clear email subject naming the role, under 70 characters.
email: plain text, 120-180 words, blank lines between paragraphs.
- Greet the contact by name if given, otherwise "Dear Hiring Team" / "Guten Tag".
- Say which role it is about and, in one or two sentences, why the candidate fits, using one or two concrete achievements from the resume that match the job's top needs.
- One clear, polite ask (a short call, or to be considered / to confirm the application was received).
- Close with the candidate's name and the contact details from the resume. If a detail is missing, leave it out.
- No flattery, no generic openings, no clichés like "I hope this email finds you well" or "I am writing to express my interest".
short_message: a 2-3 sentence LinkedIn message under 300 characters, same facts, signed with the candidate's first name.
follow_up: a polite follow-up of 2-4 sentences (under 600 characters) to send about a week later if there is no reply. Refer to the earlier message (and to the application only if the status says it was sent).

{DATA_RULE}"""

SENT_STATUSES = {"Applied", "Interview", "Offer", "Rejected"}


def outreach(resume, job_description, analysis=None, contact_name="", status="Saved"):
    title = (analysis or {}).get("job_title", "")
    company = (analysis or {}).get("company", "")
    language = document_language(job_description, analysis)
    prompt = (
        f"<resume>\n{resume}\n</resume>\n\n<job_description>\n{job_description}\n</job_description>\n\n"
        f"<context>\nRole: {title}\nCompany: {company}\nContact name: {contact_name or 'unknown'}\n"
        f"Application status: {status}\nWrite in: {language}\n</context>"
    )
    result = ask(OUTREACH_SYSTEM, prompt, OUTREACH_SCHEMA, effort="low")
    if isinstance(result, dict):
        result.setdefault("follow_up", "")
    try:
        validate(OUTREACH_SCHEMA, result)
    except SchemaError as error:
        raise AIError("The AI gave an answer we couldn't read. Please try again.") from error
    return result


APPLIED_CLAIMS = re.compile(r"(?i)\b(i (have )?(recently )?applied|i('ve| have) submitted|my application (for|to)|i submitted my application"
                            r"|ich habe mich .{0,40}beworben|meine bewerbung)\b")


def outreach_checks(message, status, resume=""):
    """Cheap rule-based checks instead of a second paid AI call. Returns a list of warnings."""
    warnings = []
    text = f"{message.get('subject', '')}\n{message.get('email', '')}\n{message.get('short_message', '')}\n{message.get('follow_up', '')}"
    if status not in SENT_STATUSES and APPLIED_CLAIMS.search(text):
        warnings.append("The message says you already applied, but this job's status is not Applied yet.")
    lower = text.lower()
    for phrase in AI_CLICHES:
        if phrase in lower:
            warnings.append(f"Generic phrase found: “{phrase}”. Consider rewording it.")
    words = len(message.get("email", "").split())
    if words > 220:
        warnings.append(f"The email is long ({words} words). Recruiters skim; aim for 120-180.")
    if len(message.get("short_message", "")) > 300:
        warnings.append("The short message is over 300 characters, so it may be cut off on LinkedIn.")
    if len(message.get("subject", "")) > 70:
        warnings.append("The subject line is over 70 characters.")
    warnings += [f"“{n}” is not in your resume. Check it before sending." for n in unsupported_numbers(text, resume)]
    return warnings


NUMBER_RE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?\s?(?:%|k\b|m\b|€|eur\b|\+)?)", re.I)


def unsupported_numbers(text, source):
    """Numbers and percentages in `text` that never appear in `source`: possible invented metrics.
    Years, CEFR levels and phone-like numbers are ignored."""
    found = []
    source_digits = {re.sub(r"\s", "", m.group(1)).lower().rstrip("+") for m in NUMBER_RE.finditer(source or "")}
    for match in NUMBER_RE.finditer(text or ""):
        raw = match.group(1).strip()
        token = re.sub(r"\s", "", raw).lower().rstrip("+")
        digits = re.sub(r"\D", "", token)
        if not digits or (len(digits) == 4 and 1950 <= int(digits) <= 2100) or len(digits) >= 6:
            continue
        if len(digits) <= 1 and "%" not in token and "€" not in token:
            continue  # single digits (list numbers, "2 pages") are too noisy
        if token not in source_digits and re.sub(r"[^\d.,]", "", token) not in {re.sub(r"[^\d.,]", "", s) for s in source_digits}:
            if raw not in found:
                found.append(raw)
    return found[:10]
