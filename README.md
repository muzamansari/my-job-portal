# My Job Portal

A personal job application tool:

- **Analyze a job** – paste a job link (press Fetch) or the job description. Claude compares it with your resume and gives a **resume fit score**, an **interview chance estimate**, matched and missing skills, ATS keywords, strengths, gaps and concrete improvements.
- **Tailored CV and cover letter** – one click writes a CV rewritten for that role and a matching cover letter, using only facts from your resume. Edit, copy, or download as Word, text or PDF.
- **Dashboard** – every analysed job lands in your tracker. Move it through Saved → Applied → Interview → Offer / Rejected, add the date and notes, and see your pipeline, interview rate, average fit and applications per week.

Your resume and applications are stored only on this computer, in `storage/jobportal.db`.

## Run it

From this folder, on Windows:

```bash
python -m venv .venv
```

```bash
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

In PowerShell, set your Anthropic API key in the same window you start the server from:

```powershell
$env:ANTHROPIC_API_KEY = "your-key-here"
```

```bash
.venv\Scripts\python.exe server.py
```

Then open http://localhost:8110. Without a key, the resume, dashboard and tracker work, and the AI buttons say the key is missing.

## Notes

- Some job sites (LinkedIn, Indeed and others) block tools from reading their pages. When Fetch fails, copy the job description from the page and paste it.
- The interview chance is an estimate from your resume and the posting only; it can't see how many people applied, referrals or the employer's internal criteria.
- Model: `claude-opus-5-5` (change with the `JOBPORTAL_MODEL` environment variable).
