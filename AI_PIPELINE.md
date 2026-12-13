# My Job Portal: AI pipeline

How the app turns a resume and a job posting into a fit analysis, a tailored CV and cover letter, and an HR outreach message.

Code: [`ai.py`](ai.py) holds the prompts and the API call. [`server.py`](server.py) holds the routes, input checks and storage.

---

## Overview

```
 Resume (paste or upload .txt/.md/.docx/.pdf)          Job (paste text, or a URL → Fetch)
            │                                                      │
            ▼                                                      ▼
   POST /api/resume/file  → text                      POST /api/fetch-job → text
   PUT  /api/resume       → saved in SQLite            (JSON-LD JobPosting, else page main text)
            │                                                      │
            └──────────────────────┬───────────────────────────────┘
                                   ▼
                   ① POST /api/analyze      ai.analyze()    → fit analysis (JSON)
                                   │  saved as a new application row
                                   ▼
                   ② POST /api/applications/{id}/documents   ai.documents() → CV + cover letter
                                   │
                                   ▼
                   ③ POST /api/applications/{id}/outreach    ai.outreach()  → email + short message
```

There are three AI steps. Each step is **one** request to the Claude API, and each answer must match a JSON schema, so the app never has to parse free text.

---

## Shared settings for every AI call (`ask()` in `ai.py`)

| Setting | Value |
|---|---|
| Model | `claude-opus-5-5`, or the `JOBPORTAL_MODEL` environment variable if it is set |
| Fallback | `fallbacks="default"` with beta `server-side-fallback-2026-07-01`. If the model is unavailable, the API uses a default fallback model |
| Max tokens | 16,000 |
| Output | `output_config.format = json_schema` (structured output) |
| Effort | `medium` for the analysis and the documents, `low` for the outreach |
| API key | Read from the `ANTHROPIC_API_KEY` environment variable and never stored in the app |

**Errors are shown to the user in plain words:**
- A bad key, a rate limit, no connection or a server error each get their own message.
- The model refusing (`stop_reason: refusal`) gets "The AI declined this request…".
- An answer cut off by the token limit (`stop_reason: max_tokens`) gets "The AI's answer was cut off…".
- An answer that isn't valid JSON gets "…couldn't read. Please try again."

---

## Inputs and checks before any AI call

| Check | Where | Rule |
|---|---|---|
| Resume exists | `require_resume()` | If there is no resume, the user sees "Add your resume first" |
| Resume file | `POST /api/resume/file` | .txt/.md/.docx/.pdf only, 10 MB at most, and at least 50 characters of text (so scanned PDFs are rejected) |
| Text length | everywhere | Resume and job text are cut to 60,000 characters (`MAX_TEXT`) |
| Job description length | `POST /api/analyze` | Under 150 characters: "Paste the full posting" |
| Job URL fetch | `fetch_job_page()` | Only public http(s) addresses, never this computer or the local network (`_check_public`). It reads the page's structured job data (JSON-LD `JobPosting`) first, then falls back to the page's main text. If there is under 300 characters of text, the user is asked to paste the posting instead |

---

## ① Job analysis: `ai.analyze(resume, job_description)`

**User message:**

```text
<resume>
{resume}
</resume>

<job_description>
{job_description}
</job_description>
```

**System prompt (`ANALYSIS_SYSTEM`):**

```text
You are an experienced recruiter and hiring manager. You compare a candidate's resume with a job description and give an honest, specific assessment.

Scoring (all integers 0-100):
- fit_score: how well the resume matches what the role asks for overall.
- skill_match, experience_match, education_match, keyword_match: the parts of that fit.
- interview_chance: your realistic estimate of the chance this resume gets an interview if submitted as it is today. Weigh must-have requirements more than nice-to-haves, seniority and years of experience, and how competitive such roles usually are. Be realistic, not encouraging: most applications do not get interviews.
- chance_label: Low (<25), Moderate (25-49), Good (50-69), Strong (70+), matching interview_chance.

Rules:
- Only credit skills and experience the resume actually shows. Never assume.
- verdict: two or three plain sentences a candidate can act on.
- matched_skills / missing_skills: short skill names taken from the job description.
- strengths, gaps, improvements: 3-6 items each, one sentence each, concrete. Improvements must be things the candidate can honestly do (reword, reorder, highlight, add a real project, learn a skill) - never invent experience.
- ats_keywords: the 10-15 most important terms from the job description.
- If the text is not a job posting, set is_job_posting false and fill the rest with empty values and zeros.
- Use "" for job_title, company or location when the posting does not say.
```

**Output schema (`ANALYSIS_SCHEMA`).** Every field is required, and no extra fields are allowed.

| Field | Type |
|---|---|
| `is_job_posting` | boolean |
| `job_title`, `company`, `location`, `verdict` | string |
| `fit_score`, `interview_chance`, `skill_match`, `experience_match`, `education_match`, `keyword_match` | integer |
| `chance_label` | one of `Low`, `Moderate`, `Good`, `Strong` |
| `matched_skills`, `missing_skills`, `strengths`, `gaps`, `improvements`, `ats_keywords` | list of strings |

**After the answer:**
- If `is_job_posting` is false, the user sees "That doesn't look like a job description."
- All six scores are clamped to 0–100.
- The result is saved as a new **application** row with title, company, location, URL, job text, `fit_score`, `interview_chance` and the full analysis JSON.
- Emails and phone numbers in the job text are pulled into **HR contacts** by `extract_contacts()`. This runs as plain code, with no AI involved.

---

## ② Tailored CV and cover letter: `ai.documents(resume, job_description, analysis)`

**User message.** The `<analysis>` block is added when an analysis exists:

```text
<resume>
{resume}
</resume>

<job_description>
{job_description}
</job_description>

<analysis>
Matched: {matched_skills}
Missing: {missing_skills}
Keywords: {ats_keywords}
</analysis>
```

**System prompt (`DOCUMENTS_SYSTEM`):**

```text
You are a professional CV writer. You tailor a candidate's real resume to one job, and write a matching cover letter.

Honesty is the first rule: use only facts that are in the resume (employers, titles, dates, degrees, skills, numbers). Never invent experience, employers, tools, certifications or metrics. You may reword, reorder, emphasise, cut what's irrelevant, and use the job's vocabulary where the resume genuinely supports it. If a contact detail is missing, leave it out rather than making one up.

CV (Markdown):
- Start with "# Full Name" and one line of contact details from the resume.
- Then: ## Professional Summary (3 lines aimed at this role), ## Key Skills (ATS-friendly, grouped, job keywords first where true), ## Experience (most relevant first within reverse-chronological order, strong action-verb bullets, results kept), ## Education, and other sections the resume supports (Projects, Certifications, Languages).
- Plain Markdown only: headings, bullets, bold. No tables, no images, so it passes applicant tracking systems.

Cover letter (plain text with blank lines between paragraphs):
- 250-350 words, addressed to the hiring team at the company (use "Hiring Manager" if no name is given).
- Opening that names the role, two body paragraphs linking real achievements to the job's top needs, a short confident close, and a sign-off with the candidate's name.
- Warm and professional, no clichés like "I am writing to express my interest".

notes: 2-5 short tips on what the candidate should check or add before sending (for example a gap they could honestly fill).
```

**Output schema (`DOCUMENTS_SCHEMA`):**

| Field | Type |
|---|---|
| `cv` | string (Markdown) |
| `cover_letter` | string |
| `notes` | list of strings (shown as "Before you send") |

**After the answer:** `cv`, `cover_letter` and `doc_notes` are saved on the application. The user can edit them, copy them, or export them as Word, text or PDF.

---

## ③ HR outreach message: `ai.outreach(resume, job_description, analysis, contact_name, status)`

**User message:**

```text
<resume>
{resume}
</resume>

<job_description>
{job_description}
</job_description>

<context>
Role: {job_title from analysis}
Company: {company from analysis}
Contact name: {contact_name or 'unknown'}
Application status: {status}
</context>
```

**System prompt (`OUTREACH_SYSTEM`):**

```text
You write short, professional outreach messages from a job seeker to a recruiter or HR contact about one specific job.

Honesty is the first rule: use only facts that are in the resume. Never invent experience, tools, numbers or a referral. Do not claim the candidate has already applied unless the status says so.

subject: a clear email subject naming the role, under 70 characters.
email: plain text, 120-180 words, blank lines between paragraphs.
- Greet the contact by first name if a name is given, otherwise "Dear Hiring Team".
- Say which role it is about and, in one or two sentences, why the candidate fits, using one or two concrete achievements from the resume that match the job's top needs.
- One clear, polite ask (a short call, or to be considered / to confirm the application was received).
- Close with the candidate's name and the contact details from the resume. If a detail is missing, leave it out.
- Warm, confident and concise. No clichés like "I hope this email finds you well" or "I am writing to express my interest".
short_message: a 2-3 sentence version under 300 characters for WhatsApp or LinkedIn, same facts, signed with the candidate's first name.
```

**Output schema (`OUTREACH_SCHEMA`):**

| Field | Type |
|---|---|
| `subject` | string |
| `email` | string |
| `short_message` | string |

**After the answer:** the result is saved on the application as `outreach` JSON. The contact name is cut to 80 characters. The app never sends the message; you copy it and send it yourself.

---

## Design choices

- **Honesty guard.** All three prompts allow only facts from the resume. Missing skills go into `gaps`, `improvements` or `notes`, never into the CV.
- **Structured output.** JSON schemas replace text parsing. The server also clamps scores, so a bad number can't break the dashboard.
- **Rejects non-postings.** The `is_job_posting` flag stops the app from scoring random text.
- **Cost and speed.** The analysis and documents use `medium` effort, and the outreach uses `low` because it is short.
- **One call per step.** No chains or agents. Each button press is one request and one answer.

## Privacy

Each AI step sends your **full resume** to the Anthropic API, including your name, contact details and work history. The job text and the contact name are sent too. Everything else, including applications, analyses, documents and contacts, stays in the local SQLite database in `storage/`.
