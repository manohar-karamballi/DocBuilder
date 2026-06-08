# DocBuilder

Agentic resume builder — developed **eval-first** (pytest contracts before orchestration).

## Setup

On macOS, Python is often `python3` (not `python`). Upgrade **pip** first if editable install fails:

```bash
cd DocBuilder
python3 -m venv .venv && source .venv/bin/activate
python3 -m pip install --upgrade pip setuptools wheel
python3 -m pip install -e ".[dev]"
python3 -m pytest tests/evals -q
```

**If you see:** `Directory cannot be installed in editable mode … setup.py … not found` — your **pip was too old** to use `pyproject.toml` alone. Upgrading pip (above) fixes it; this repo also includes a minimal `setup.py` shim for older tools.

- **Eval tests** live under `tests/evals/` and are marked `eval`.
- **Fixtures** for schema contracts: `tests/fixtures/evals/`.
- **Core logic (rubric, schemas, lane gauntlet):** `src/docbuilder/evaluation/`.
  - `lane_passes_95(findings)` implements the operational “95%” gate (0× P0, ≤1× P1).
  - `resolve_lane_loop` / `run_gauntlet` simulate ATS → recruiter → hiring_manager → level_calibrator → formatter with up to 5 attempts per lane.

## Run workspace (on-disk)

Each run uses a folder under a configurable base (default: **`./runs`**, gitignored). **Project config:** edit **`docbuilder.json`** in this repo (or set **`DOCBUILDER_CONFIG`** to another JSON file path). Use **`runs_dir`** for the runs root; relative paths are resolved **relative to the config file’s directory**. **`DOCBUILDER_RUNS_DIR`** still overrides everything when set (non-empty). Layout: `<base>/<run_id>/{uploads,output,logs}`. API: `docbuilder.storage.ensure_run_workspace`, `new_run_id`, `sanitize_run_id`; `docbuilder.config.load_config`.

Optional keys (same file, same relative-path rules as `runs_dir`):

- **`jobs_spreadsheet`** — `.xlsx` with `company_name` (or `company`), `role_name` (or `role` / `title`), `job_url` (or `url` / `link`). Optional `job_id` (or `id` / `req_id`) for the export subfolder name.
- **`inputs_dir`** — **Persistent knowledge**: notes plus **other resumes** as `.pdf` or `.docx` (text is extracted), or plain `.txt` / `.md` / `.csv`. Shared across runs; edit offline. The UI reads this folder (including subfolders) when building drafts. Install the **`[ui]`** extra for PDF/Word extraction (`pypdf`, `python-docx`). Env override: **`DOCBUILDER_INPUTS_DIR`**.
- **`outputs_dir`** — **Base folder for final resumes and cover letters.** On confirm, **`final_resume.json`** and **`final_resume.docx`** (or a custom base name you set in the UI) are written under **`<outputs_dir>/<company name>/<job title or job_id>/`**. Cover letters are saved as matching **`.txt`** / **`.docx`** (default stem `{Candidate} - Cover Letter - {Company}` or your custom name). Optional spreadsheet column **`job_id`** (aliases: `id`, `req_id`, …) chooses the subfolder when present; otherwise the job title is used. Copies also go to `runs/<id>/output/final_resume.json` and `final_resume.docx`. Env override: **`DOCBUILDER_OUTPUTS_DIR`**. Optional **`CANDIDATE_NAME`**, **`DEFAULT_EMAIL`**, **`DEFAULT_PHONE`** in `.env` for cover letter headers (same as Job Application Assistant).
- **`candidate_profile`** — Static applicant fields for **Apply** automation (name, gender, education, email, phone, linkedin, location). Used when prefilling Greenhouse, Workday, and Vantana forms. Env vars still override email/phone when omitted in the file.
- **`kb_dir`** — Legacy: used only if **`inputs_dir`** is omitted; same role as the old knowledge path for `resolve_inputs_dir()`.
- **`default_batch_docx_template`** — Absolute or config-relative path to a **`.docx`** used for **batch** mode. When you select **Batch** in the Streamlit UI, draft generation starts automatically with this template (override the path in the batch section; **Apply template & restart batch** regenerates every listing). Relative paths resolve from the config file’s directory.

## Web UI

### Friendly app (Streamlit — for most users)

Install UI extras, then start from the **repository root** (so `.streamlit/config.toml` is picked up):

```bash
python3 -m pip install -e ".[ui]"
docbuilder-ui
```

Open **http://127.0.0.1:8501**.

If `docbuilder-ui` fails to find files, run from the repo root instead (uses the same app code):

```bash
streamlit run run_streamlit_ui.py
```

Do **not** use a path like `rc/docbuilder/...` — the package lives under **`src/docbuilder/`**. Enter your Gemini API key in **Control pane** (or set `GEMINI_API_KEY` on the server).

**Three sidebar views:**

| View | Purpose |
|------|---------|
| **Control pane** | API key, fast-quality mode, templates, export file names, knowledge uploads, background notes |
| **Draft workspace** | 1-on-1 vs **Batch** workflow, load JD (1-on-1), **Generate** / batch progress |
| **Review & finalize** | Draft preview, feedback, cover letter, finalize to `outputs_dir` (available while batch is still running once a draft exists) |

Typical flow: configure in **Control pane** → **Draft workspace** (generate) → **Review & finalize** (edit and export). Batch jobs can be reviewed and finalized while remaining listings are still generating.

Artifacts are saved under `runs/<run_id>/output/` (`draft_resume.json`, `final_resume.json`, `final_resume.docx`, `draft_cover_letter.txt`, `final_cover_letter.docx` after confirm). Company-folder exports follow **`outputs_dir`** (see config above).

### Developer UI (React + FastAPI)

For the JSON-oriented UI and REST API:

```bash
python3 -m pip install -e ".[web]"
docbuilder-web
```

In a second terminal: `cd frontend && npm install && npm run dev` → **http://localhost:5173**.

The **Cover letter** panel supports generate → feedback revise → confirm with optional file stem → download Word (same REST pattern as the resume).

**Apply to job portal:** after resume and cover letter are confirmed, click **Apply** (React UI section 7 in Streamlit). Installs **`pip install -e ".[apply]"`** and **`playwright install chromium`**. Opens a headed browser, fills contact/education fields from **`candidate_profile`**, replaces resume/cover uploads with your confirmed Word files, and shows an alert — you review and submit manually (never auto-submits).

**KB upload (React or Axios):** the multipart field name must be **`file`**. Do not set **`Content-Type: application/json`** (or a fixed `multipart` type) on the request—let the client set the boundary. With Axios, use `FormData` and only extra headers like `X-Gemini-Api-Key` if needed.

## TDD / evals

1. Add or change golden JSON under `tests/fixtures/evals/`.
2. Extend `tests/evals/*.py` to assert behavior.
3. Implement features in `src/docbuilder/` until green.

Future **live LLM** evals should use `@pytest.mark.live_llm` and run only with `GEMINI_API_KEY` (or be skipped in CI).

## Gemini API key — where to set it

The tests accept **`GEMINI_API_KEY`** or **`GOOGLE_API_KEY`**. The `google-genai` library (and this repo) resolve them like the official SDK: **if both are set, `GOOGLE_API_KEY` wins.** If your “good” key is only in `GEMINI_API_KEY` but an old or placeholder `GOOGLE_API_KEY` is also set, requests will use the **wrong** key and return `API_KEY_INVALID`. Fix: `unset GOOGLE_API_KEY` or set both to the same value.

If **`GOOGLE_API_KEY` is unset** and you only use **`GEMINI_API_KEY`**, that conflict does not apply — the SDK uses `GEMINI_API_KEY`. Then `API_KEY_INVALID` means Google still rejects that credential (restrictions, disabled Generative Language API, revoked key, or wrong Cloud project). Run `python3 scripts/verify_gemini_key.py`; it prints **which env var** provided the key.

1. **Create a key** for the **Gemini Developer API**: [Google AI Studio → Get API key](https://aistudio.google.com/apikey). Keys created only under arbitrary GCP projects sometimes need [Generative Language API](https://console.cloud.google.com/apis/library/generativelanguage.googleapis.com) enabled for that project.

2. **Sanity-check the key** before pytest (plain text call — no DocBuilder logic):

   ```bash
   export GEMINI_API_KEY=PASTE_YOUR_KEY_HERE
   python3 scripts/verify_gemini_key.py
   ```

   Normal runs print progress on **stdout**. **Stderr** is only used for “no key” errors or a **FAILED** block + tips when Google returns `API_KEY_INVALID` (that is not a Python traceback — it means the key was rejected).

   If the **SDK path fails** but you believe the key is valid, the script automatically retries using **plain HTTPS** to `generativelanguage.googleapis.com`. If HTTPS succeeds, your key is fine for the Developer API and the issue is specific to the Python SDK or environment; if **both** fail, Google is rejecting that key string for this API (double-check the same key value other apps use: Vertex vs Developer API is a common mismatch).

   If this fails with **400 API key not valid**, fix the key first (new key in AI Studio, no quotes/newlines). If it **succeeds** but live tests fail, open an issue with the test error (not your key).

3. **Set it in the same terminal** where you run pytest (each new terminal tab starts empty):

   ```bash
   export GEMINI_API_KEY=PASTE_YOUR_KEY_HERE
   # optional alias:
   # export GOOGLE_API_KEY=PASTE_SAME_KEY
   ```

   No spaces around `=`. Avoid wrapping in quotes unless your shell requires it.

4. **Confirm it is visible** (should print `set`):

   ```bash
   python3 -c "import os; k=os.getenv('GEMINI_API_KEY') or os.getenv('GOOGLE_API_KEY'); print('set' if k else 'MISSING')"
   ```

5. **Run live tests** in that same terminal:

   ```bash
   cd "/path/to/DocBuilder"
   source .venv/bin/activate
   python3 -m pytest tests/evals/test_gemini_optional_live.py -m live_llm -v
   ```

6. **Cursor / VS Code:** If you use the **Test** UI or **Run** button, it often starts a subprocess **without** your shell profile. Prefer running pytest from the **integrated Terminal** after `export`, or configure [**Python: Env File**](https://code.visualstudio.com/docs/python/environments) / test env so `GEMINI_API_KEY` is injected (e.g. a local `.env` file that is **gitignored** — add `.env` to `.gitignore` if you use this).

7. **One line without exporting** (same effect for one command):

   ```bash
   GEMINI_API_KEY=PASTE_KEY_HERE python3 -m pytest tests/evals/test_gemini_optional_live.py -m live_llm -v
   ```

Do **not** commit API keys. Rotate the key if it was ever pasted into chat or a public repo.

## Gemini wiring (session API key)

Use the user’s key only server-side. Wire `GeminiAdapter` into the gauntlet:

```python
from docbuilder.llm import GeminiAdapter
from docbuilder.pipeline import run_gauntlet_with_hooks
from docbuilder.evaluation.schemas import JDSchema, ResumeContent

jd = JDSchema(must_have=["Python"], title_guess="Engineer")
resume = ResumeContent(summary="…", skills=["Python"], experience=[])

adapter = GeminiAdapter(api_key=user_session_key)
out = run_gauntlet_with_hooks(jd, resume, adapter.as_reviewer(), adapter.as_builder())
```

Environment variables (optional):

- `GEMINI_MODEL_REVIEW` / `GEMINI_MODEL_BUILD` — optional env override (Control pane model picker sets both at runtime)
- `GROQ_API_KEY` — Groq API key for Llama models (Control pane)
- `GEMINI_RATE_LIMIT` — `free` (default), `paid`, or `off`; per-model limits apply when a model is selected in Control pane
- `GEMINI_RPM` / `GEMINI_RPD` — override requests-per-minute and requests-per-day (free default: **4 RPM**, **200 RPD**, **12.5s** min gap between calls)
- `GEMINI_MIN_INTERVAL_S` — optional extra gap between calls
- `GEMINI_RPD_CACHE` — path for daily usage counter (default `~/.cache/docbuilder/gemini_rpd.json`)

Debug (local only — **never** enable in shared logs):

- `scripts/verify_gemini_key.py` **always** prints a masked fingerprint of the key before calling Google (stdout).
- `GEMINI_DEBUG_PRINT_KEY=1` — when constructing `GeminiAdapter`, prints masked key (stderr **and** stdout). **Pytest hides output unless you pass `-s`:**  
  `GEMINI_DEBUG_PRINT_KEY=1 python3 -m pytest -s tests/evals/test_gemini_optional_live.py -m live_llm`
- `GEMINI_DEBUG_PRINT_KEY_FULL=1` — prints the **full** key (unsafe); unset immediately after debugging.

Live smoke tests: `GEMINI_API_KEY=… pytest tests/evals/test_gemini_optional_live.py -m live_llm`

If you **did** set `GEMINI_API_KEY` but those tests still **skip**, the pytest process you’re using (e.g. IDE Test panel) often **does not inherit** your shell `export`. Run the same command in the **integrated terminal**, or one-shot: `GEMINI_API_KEY=your_key python3 -m pytest tests/evals/test_gemini_optional_live.py -m live_llm -v`

**`400` / `API_KEY_INVALID` / “API key not valid”:** Your env var is set, but **Google rejects that credential** for `generativelanguage.googleapis.com`. Common fixes:

1. Create a **new** key in [AI Studio](https://aistudio.google.com/apikey) (not an unrelated GCP API key).
2. If the key was created under **Google Cloud → Credentials**: open the key → **Application restrictions** → **None** for local scripts (or correct restriction type). **Android/iOS/HTTP referrer** restrictions often block Python on your laptop.
3. **API restrictions** → **Don’t restrict key**, or restrict only to **Generative Language API**.
4. Enable [Generative Language API](https://console.cloud.google.com/apis/library/generativelanguage.googleapis.com) for the linked project.

Then run `python3 scripts/verify_gemini_key.py` until it prints `SUCCESS`.
