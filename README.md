# My Job Portal

I built this because applying for jobs was eating my evenings. Every posting meant reading the ad, guessing if I was a fit, rewriting my CV, writing a cover letter, and then losing track of where I had applied. So I made one small app that does all of that in one place, on my own laptop.

You paste a job, it tells you honestly how well you fit, writes a CV and cover letter for that role, checks the CV against an ATS, and keeps track of every application.

![Dashboard](docs/screenshots/dashboard.png)

## What it does

**1. Analyses the job.** Paste a link or the job text. You get a fit score, an interview chance estimate, ATS keyword score, must-have requirements (met, partly, missing), and the keywords your resume has or is missing. The long explanations are folded away, so you see the numbers first.

![Job analysis](docs/screenshots/job-analysis.png)

**2. Writes the CV and cover letter.** One click and you get a CV tailored to that role, plus a matching cover letter. It only uses what is actually in your resume. You can edit it, compare it with the original, approve it, and download it as Word, text or PDF.

![Tailored CV](docs/screenshots/tailored-cv.png)

**3. Checks the CV against an ATS.** After the CV is written, it gets an ATS score with a before/after bar, a small heat strip per section, and the keywords found or missing. Then there's a **Maximise ATS score** button. For every missing keyword you choose *I have this*, *Learning* or *Leave out*, and only what you tick gets added. I didn't want a tool that makes up skills for me.

![ATS check](docs/screenshots/ats-check.png)

**4. Keeps track of everything.** Saved, Applied, Interview, Offer, Rejected. Dates, notes, HR contacts, ready-made recruiter emails, LinkedIn messages and follow-ups.

Also in there:
- A warning before writing a CV for a job with a very low fit score, so you don't waste time (and API money) on it.
- A memory of facts about you. It only uses facts you approved.
- A Germany check (German level needed vs yours, job language), because that's where I'm applying.

## Two AI models, two jobs

I split the work so neither model repeats the other:

| Step | Who does it |
|---|---|
| Job analysis, scores, requirements, keyword strategy | OpenAI (`gpt-6.2-sol`) |
| Building your profile from your resume | OpenAI |
| ATS check and "Maximise ATS score" | OpenAI |
| CV, cover letter, recruiter email, LinkedIn message, follow-up | Claude (`claude-sonnet-5-5`) |
| Checking the exported Word file can still be read | Plain Python, no AI |

Both models are fixed in `config.py`. If you put a different model name in `.env`, that part switches off and tells you why, instead of quietly using something else.

## Your data

- Your resume and applications stay on your computer, in `storage/jobportal.db`. That folder is in `.gitignore`.
- When you use the AI buttons, your resume does go to the AI provider. OpenAI gets it with your name, email, phone and links swapped for placeholders. Claude gets the full resume, because the CV needs your real contact details.
- The app asks for your OK before the first OpenAI call.
- API keys live in `.env`, which is never committed.

## Run it

You need Python (I use 3.13) and Windows. It should work elsewhere too, but Windows is what I test on.

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` and add your keys:

```
OPENAI_API_KEY=your-openai-key
ANTHROPIC_API_KEY=your-anthropic-key
```

Then start it:

```powershell
.\start.ps1
```

Open http://localhost:8110. Without keys, the resume, dashboard and tracker still work; the AI buttons tell you what's missing.

## Try it without API keys

There's a demo with a made-up person ("Alex Sample") and made-up companies. No AI calls, no keys needed:

```powershell
.venv\Scripts\python.exe demo\screenshot_server.py
```

Open http://localhost:8122. This is what the screenshots above come from.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest tests
```

The AI clients are faked in the tests, so they don't cost anything.

## Things to know

- Some job sites (LinkedIn, Indeed and others) block tools from reading their pages. If Fetch fails, copy the job text and paste it.
- The interview chance is an estimate from your resume and the ad only. It can't see how many people applied or who got a referral.
- A high ATS score helps you get past the filter, but a person still reads the CV. Keep it true.
