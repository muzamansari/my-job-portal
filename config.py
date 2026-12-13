"""The two AI agents and their single fixed models. Every AI call in the app reads its model from here.

- OpenAI (recruitment intelligence): job analysis and candidate profile extraction.
- Anthropic (writing specialist): CV, cover letter and outreach.

The model names can be written in .env (OPENAI_MODEL, ANTHROPIC_MODEL), but only the fixed model is accepted:
a different value switches that agent off with a clear message instead of silently using another model.
There is no automatic fallback to other models. API keys only ever come from the environment."""
import os

OPENAI_FIXED_MODEL = "gpt-6.2-sol"
ANTHROPIC_FIXED_MODEL = "claude-sonnet-5-5"

OPENAI_ROLE = "Recruitment intelligence: job analysis, matching, scores and candidate profile"
ANTHROPIC_ROLE = "Writing: tailored CV, cover letter, recruiter email, LinkedIn message and follow-up"


def _configured(name, fixed):
    return (os.environ.get(name) or "").strip() or fixed


def openai_model():
    return _configured("OPENAI_MODEL", OPENAI_FIXED_MODEL)


def anthropic_model():
    return _configured("ANTHROPIC_MODEL", ANTHROPIC_FIXED_MODEL)


def model_problem(name, fixed):
    """A message when .env asks for a model other than the fixed one, else ''."""
    value = _configured(name, fixed)
    if value != fixed:
        return f"{name} is “{value}”, but this app only uses {fixed}. Set {name}={fixed} in job-portal\\.env (or remove the line) and restart."
    return ""


def openai_problem():
    if not (os.environ.get("OPENAI_API_KEY") or "").strip():
        return "OpenAI isn't set up: add OPENAI_API_KEY to job-portal\\.env and restart."
    return model_problem("OPENAI_MODEL", OPENAI_FIXED_MODEL)


def anthropic_problem():
    if not (os.environ.get("ANTHROPIC_API_KEY") or "").strip():
        return "Anthropic isn't set up: add ANTHROPIC_API_KEY to job-portal\\.env and restart."
    return model_problem("ANTHROPIC_MODEL", ANTHROPIC_FIXED_MODEL)
