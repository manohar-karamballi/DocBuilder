import { useCallback, useEffect, useState, type CSSProperties } from "react";

const KEY_STORAGE = "docbuilder_gemini_key";
const KEY_PANEL_COLOR = "docbuilder_panel_color";

const PANEL_COLOR_OPTIONS = ["#4ADEED", "#F2CC80", "#928E11", "#690C19"] as const;
type PanelColor = (typeof PANEL_COLOR_OPTIONS)[number];

function isPanelColor(s: string): s is PanelColor {
  return (PANEL_COLOR_OPTIONS as readonly string[]).includes(s);
}

type JobRow = {
  company_name: string;
  role_name: string;
  job_url: string;
};

type Session = {
  id: string;
  jobs: JobRow[];
  selected_job_index: number;
  selected_job: JobRow | null;
  jd: Record<string, unknown> | null;
  seed_resume: Record<string, unknown> | null;
  draft_resume: Record<string, unknown> | null;
  versions: { label: string; at: string }[];
  last_audit: unknown[];
  gauntlet_progress?: string[];
  confirmed: boolean;
  last_error: string | null;
  kb_files: string[];
  beautifier_summary?: Record<string, unknown> | null;
  /** Server path to uploaded Word template when using DOCX layout mode */
  docx_template_path?: string | null;
  cover_letter_text?: string | null;
  cover_letter_confirmed?: boolean;
  last_final_cover_stem?: string | null;
  apply_status?: {
    status: string;
    portal: string;
    job_url: string;
    filled_fields?: string[];
    log_lines?: string[];
    message?: string;
    error?: string | null;
  } | null;
};

function headersForApi(apiKey: string): HeadersInit {
  const h: HeadersInit = { "Content-Type": "application/json" };
  if (apiKey.trim()) h["X-Gemini-Api-Key"] = apiKey.trim();
  return h;
}

export default function App() {
  const [apiKey, setApiKey] = useState(() => localStorage.getItem(KEY_STORAGE) ?? "");
  const [panelColor, setPanelColor] = useState<PanelColor | null>(() => {
    const saved = localStorage.getItem(KEY_PANEL_COLOR);
    if (saved && isPanelColor(saved)) return saved;
    return null;
  });
  const [session, setSession] = useState<Session | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [seedText, setSeedText] = useState("");
  const [feedback, setFeedback] = useState("");
  const [coverFeedback, setCoverFeedback] = useState("");
  const [coverStem, setCoverStem] = useState("");
  const [applyMsg, setApplyMsg] = useState<string | null>(null);
  const [feedbackMsg, setFeedbackMsg] = useState<string | null>(null);

  useEffect(() => {
    localStorage.setItem(KEY_STORAGE, apiKey);
  }, [apiKey]);

  useEffect(() => {
    if (panelColor === null) localStorage.removeItem(KEY_PANEL_COLOR);
    else localStorage.setItem(KEY_PANEL_COLOR, panelColor);
  }, [panelColor]);

  const refresh = useCallback(async (sid: string) => {
    const r = await fetch(`/api/sessions/${sid}`);
    if (!r.ok) throw new Error(await r.text());
    const data = (await r.json()) as Session;
    setSession(data);
    if (data.seed_resume) setSeedText(JSON.stringify(data.seed_resume, null, 2));
  }, []);

  const newSession = async () => {
    setErr(null);
    setBusy(true);
    try {
      const r = await fetch("/api/sessions", { method: "POST" });
      if (!r.ok) throw new Error(await r.text());
      const data = (await r.json()) as Session;
      setSession(data);
      if (data.seed_resume) setSeedText(JSON.stringify(data.seed_resume, null, 2));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void newSession();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only on mount
  }, []);

  const run = async (path: string, init?: RequestInit) => {
    if (!session) return;
    setErr(null);
    setBusy(true);
    try {
      const r = await fetch(`/api/sessions/${session.id}${path}`, {
        ...init,
        headers: { ...headersForApi(apiKey), ...(init?.headers as object) },
      });
      if (!r.ok) {
        let msg = await r.text();
        try {
          const j = JSON.parse(msg) as { detail?: string };
          if (j.detail) msg = j.detail;
        } catch {
          /* use raw */
        }
        throw new Error(msg);
      }
      const data = (await r.json()) as Session;
      setSession(data);
      if (data.seed_resume) setSeedText(JSON.stringify(data.seed_resume, null, 2));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const selectJob = (index: number) => {
    void run("/select-job", { method: "POST", body: JSON.stringify({ index }) });
  };

  const fetchJd = () => void run("/fetch-jd", { method: "POST" });

  const saveSeed = () => {
    if (!session) return;
    let resume: Record<string, unknown>;
    try {
      resume = JSON.parse(seedText) as Record<string, unknown>;
    } catch {
      setErr("Seed resume JSON is invalid.");
      return;
    }
    void run("/seed-resume", { method: "POST", body: JSON.stringify({ resume }) });
  };

  const generate = () => void run("/generate", { method: "POST" });

  const revise = async () => {
    const fb = feedback.trim();
    if (!fb) {
      setErr("Enter feedback for the revision.");
      return;
    }
    setFeedbackMsg(null);
    setErr(null);
    setBusy(true);
    try {
      const r = await fetch(`/api/sessions/${session!.id}/revise`, {
        method: "POST",
        headers: { ...headersForApi(apiKey), "Content-Type": "application/json" },
        body: JSON.stringify({ feedback: fb }),
      });
      if (!r.ok) {
        let msg = await r.text();
        try {
          const j = JSON.parse(msg) as { detail?: string };
          if (j.detail) msg = j.detail;
        } catch {
          /* use raw */
        }
        throw new Error(msg);
      }
      const data = (await r.json()) as Session;
      setSession(data);
      if (data.seed_resume) setSeedText(JSON.stringify(data.seed_resume, null, 2));
      setFeedback("");
      setFeedbackMsg("Your feedback has been applied. The resume draft has been updated.");
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const confirm = () => void run("/confirm", { method: "POST" });

  const generateCover = () => void run("/cover-letter/generate", { method: "POST" });

  const reviseCover = async () => {
    const fb = coverFeedback.trim();
    if (!fb) {
      setErr("Enter feedback for the cover letter revision.");
      return;
    }
    setFeedbackMsg(null);
    setErr(null);
    setBusy(true);
    try {
      const r = await fetch(`/api/sessions/${session!.id}/cover-letter/revise`, {
        method: "POST",
        headers: { ...headersForApi(apiKey), "Content-Type": "application/json" },
        body: JSON.stringify({ feedback: fb }),
      });
      if (!r.ok) {
        let msg = await r.text();
        try {
          const j = JSON.parse(msg) as { detail?: string };
          if (j.detail) msg = j.detail;
        } catch {
          /* use raw */
        }
        throw new Error(msg);
      }
      const data = (await r.json()) as Session;
      setSession(data);
      setCoverFeedback("");
      setFeedbackMsg("Your feedback has been applied. The cover letter draft has been updated.");
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const confirmCover = () => {
    const stem = coverStem.trim();
    const q = stem ? `?output_file_stem=${encodeURIComponent(stem)}` : "";
    void run(`/cover-letter/confirm${q}`, { method: "POST" });
  };

  const applyToJob = async () => {
    if (!session) return;
    setErr(null);
    setApplyMsg(null);
    setBusy(true);
    try {
      const r = await fetch(`/api/sessions/${session.id}/apply`, {
        method: "POST",
        headers: headersForApi(apiKey),
        body: JSON.stringify({ headless: false }),
      });
      if (!r.ok) {
        let msg = await r.text();
        try {
          const j = JSON.parse(msg) as { detail?: string };
          if (j.detail) msg = j.detail;
        } catch {
          /* use raw */
        }
        throw new Error(msg);
      }
      const data = (await r.json()) as Session;
      setSession(data);
      const m = data.apply_status?.message;
      if (m) setApplyMsg(m);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const exportFinalCoverDocx = async () => {
    if (!session) return;
    const r = await fetch(`/api/sessions/${session.id}/cover-letter/export.docx`, {
      headers: headersForApi(apiKey),
    });
    if (!r.ok) {
      setErr(await r.text());
      return;
    }
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${session.last_final_cover_stem || "final_cover_letter"}.docx`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const uploadKb = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !session) return;
    setErr(null);
    setBusy(true);
    const fd = new FormData();
    // Field name must be "file" (matches FastAPI). Third arg = filename only (no path segments).
    const baseName = (file.name || "upload").split(/[/\\]/).pop() || "upload";
    fd.append("file", file, baseName);
    try {
      const r = await fetch(`/api/sessions/${session.id}/kb/upload`, {
        method: "POST",
        body: fd,
        // Do not set Content-Type: browser sets multipart boundary. (Axios: omit Content-Type for FormData.)
        headers: apiKey.trim() ? { "X-Gemini-Api-Key": apiKey.trim() } : {},
      });
      if (!r.ok) throw new Error(await r.text());
      await refresh(session.id);
    } catch (err2) {
      setErr(err2 instanceof Error ? err2.message : String(err2));
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  };

  /** Same multipart rules as KB: never send Content-Type: application/json with FormData (breaks FastAPI). */
  const uploadDocxTemplate = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !session) return;
    setErr(null);
    setBusy(true);
    const fd = new FormData();
    const baseName = (file.name || "template.docx").split(/[/\\]/).pop() || "template.docx";
    fd.append("file", file, baseName);
    try {
      const r = await fetch(`/api/sessions/${session.id}/docx-template`, {
        method: "POST",
        body: fd,
        headers: apiKey.trim() ? { "X-Gemini-Api-Key": apiKey.trim() } : {},
      });
      const text = await r.text();
      if (!r.ok) {
        let msg = text;
        try {
          const j = JSON.parse(text) as { detail?: string };
          if (j.detail) msg = j.detail;
        } catch {
          /* use raw */
        }
        throw new Error(msg);
      }
      const data = JSON.parse(text) as Session & { mode?: string; detail?: string };
      if (data.mode === "kb_fallback") {
        setErr(data.detail ?? "Not a .docx file — it was saved under knowledge files instead.");
        await refresh(session.id);
      } else {
        setSession(data as Session);
        if (data.seed_resume) setSeedText(JSON.stringify(data.seed_resume, null, 2));
      }
    } catch (err2) {
      setErr(err2 instanceof Error ? err2.message : String(err2));
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  };

  const clearDocxTemplate = async () => {
    if (!session) return;
    setErr(null);
    setBusy(true);
    try {
      const r = await fetch(`/api/sessions/${session.id}/docx-template`, {
        method: "DELETE",
        headers: apiKey.trim() ? { "X-Gemini-Api-Key": apiKey.trim() } : {},
      });
      if (!r.ok) {
        let msg = await r.text();
        try {
          const j = JSON.parse(msg) as { detail?: string };
          if (j.detail) msg = j.detail;
        } catch {
          /* use raw */
        }
        throw new Error(msg);
      }
      const data = (await r.json()) as Session;
      setSession(data);
      if (data.seed_resume) setSeedText(JSON.stringify(data.seed_resume, null, 2));
    } catch (err2) {
      setErr(err2 instanceof Error ? err2.message : String(err2));
    } finally {
      setBusy(false);
    }
  };

  const exportFinalJson = async () => {
    if (!session) return;
    const r = await fetch(`/api/sessions/${session.id}/export.json`, {
      headers: headersForApi(apiKey),
    });
    if (!r.ok) {
      setErr(await r.text());
      return;
    }
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "final_resume.json";
    a.click();
    URL.revokeObjectURL(url);
  };

  const exportFinalDocx = async () => {
    if (!session) return;
    const r = await fetch(`/api/sessions/${session.id}/export.docx`, {
      headers: headersForApi(apiKey),
    });
    if (!r.ok) {
      setErr(await r.text());
      return;
    }
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "final_resume.docx";
    a.click();
    URL.revokeObjectURL(url);
  };

  const j = session?.selected_job;

  return (
    <div className="app">
      <header className="app-header">
        <div className="app-header-left">
          <h1>DocBuilder</h1>
          <div className="panel-color-picker">
            <span className="panel-color-label" id="panel-color-label">
              Panel color
            </span>
            <div
              className="panel-color-swatches"
              role="group"
              aria-labelledby="panel-color-label"
            >
            {PANEL_COLOR_OPTIONS.map((c) => (
              <button
                key={c}
                type="button"
                className={`panel-color-swatch${panelColor === c ? " selected" : ""}`}
                style={{ "--swatch": c } as CSSProperties}
                onClick={() => setPanelColor(c)}
                aria-pressed={panelColor === c}
                title={`Panel color ${c}`}
              />
            ))}
            </div>
          </div>
        </div>
        <div className="key-row">
          <label htmlFor="apikey">Gemini API key</label>
          <input
            id="apikey"
            type="password"
            autoComplete="off"
            placeholder="or set GEMINI_API_KEY on server"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
          />
          <button type="button" onClick={() => void newSession()} disabled={busy}>
            New session
          </button>
        </div>
      </header>

      {err && <div className="error" style={{ padding: "0.5rem 1rem" }}>{err}</div>}

      <div className="layout" style={panelColor ? ({ "--panel-bg": panelColor } as CSSProperties) : undefined}>
        <section className="panel">
          <h2>Job</h2>
          {!session?.jobs.length ? (
            <p className="muted">No spreadsheet loaded. Set <code>jobs_spreadsheet</code> in docbuilder.json.</p>
          ) : (
            <>
              <p className="muted">
                {session.jobs.length} listing(s). Selected index {session.selected_job_index}.
              </p>
              {session.jobs.map((job, i) => (
                <div key={`${job.job_url}-${i}`} className="job-card">
                  <strong>{job.company_name}</strong> — {job.role_name}
                  <div>
                    <a href={job.job_url} target="_blank" rel="noreferrer">
                      Open posting
                    </a>
                  </div>
                  <button type="button" className={session.selected_job_index === i ? "primary" : ""} onClick={() => selectJob(i)} disabled={busy}>
                    Use this job
                  </button>
                </div>
              ))}
            </>
          )}
          <div className="actions">
            <button type="button" className="primary" onClick={fetchJd} disabled={busy || !j}>
              Fetch JD (Gemini)
            </button>
          </div>
          {session?.jd && (
            <pre style={{ fontSize: "0.75rem", overflow: "auto", maxHeight: 200 }}>{JSON.stringify(session.jd, null, 2)}</pre>
          )}

          <h2 style={{ marginTop: "1.25rem" }}>Seed resume (JSON)</h2>
          <textarea className="json-area" value={seedText} onChange={(e) => setSeedText(e.target.value)} spellCheck={false} />
          <div className="actions">
            <button type="button" onClick={saveSeed} disabled={busy}>
              Save seed
            </button>
            <button type="button" className="primary" onClick={generate} disabled={busy || !session?.jd}>
              Generate resume &amp; cover letter
            </button>
          </div>
        </section>

        <section className="panel">
          <h2>Draft</h2>
          {session?.confirmed && <span className="badge">Confirmed</span>}
          {!session?.confirmed && session?.draft_resume && <span className="badge warn">Draft</span>}
          <div className="actions" style={{ marginBottom: "0.75rem" }}>
            <button type="button" className="primary" onClick={confirm} disabled={busy || !session?.draft_resume || session?.confirmed}>
              Confirm final
            </button>
            <button type="button" onClick={() => void exportFinalDocx()} disabled={busy || !session?.confirmed}>
              Download Word
            </button>
            <button type="button" onClick={() => void exportFinalJson()} disabled={busy || !session?.confirmed}>
              Download JSON
            </button>
          </div>
          <textarea
            className="json-area"
            readOnly
            value={session?.draft_resume ? JSON.stringify(session.draft_resume, null, 2) : "(no draft yet)"}
            spellCheck={false}
          />
          {session?.gauntlet_progress && session.gauntlet_progress.length > 0 ? (
            <details style={{ marginTop: "0.75rem" }} open>
              <summary style={{ cursor: "pointer", fontWeight: 600 }}>Review pipeline log</summary>
              <ul style={{ margin: "0.5rem 0 0", paddingLeft: "1.25rem", fontSize: "0.85rem", lineHeight: 1.45 }}>
                {session.gauntlet_progress.map((line, i) => (
                  <li key={`${i}-${line.slice(0, 24)}`}>{line}</li>
                ))}
              </ul>
              <p className="muted" style={{ fontSize: "0.8rem", marginTop: "0.35rem" }}>
                Same lines are written to <code>runs/&lt;session&gt;/output/gauntlet_progress.log</code> on the server.
              </p>
            </details>
          ) : null}
          <h2>Feedback → revise</h2>
          {feedbackMsg ? (
            <p className="success" style={{ marginTop: 0 }}>{feedbackMsg}</p>
          ) : null}
          <textarea className="feedback" value={feedback} onChange={(e) => setFeedback(e.target.value)} placeholder="e.g. Shorten summary; add Kubernetes to skills." />
          <div className="actions">
            <button type="button" onClick={revise} disabled={busy || !session?.draft_resume}>
              Apply feedback
            </button>
          </div>
          {!!session?.versions.length && (
            <div className="version-list" style={{ marginTop: "0.75rem" }}>
              <strong>Versions</strong>
              {session.versions.map((v) => (
                <div key={v.at + v.label}>
                  {v.at} — {v.label}
                </div>
              ))}
            </div>
          )}
          {!!session?.last_audit?.length && (
            <details style={{ marginTop: "0.75rem" }}>
              <summary>Gauntlet audit</summary>
              <pre style={{ fontSize: "0.7rem", overflow: "auto", maxHeight: 180 }}>{JSON.stringify(session.last_audit, null, 2)}</pre>
            </details>
          )}
          {session?.beautifier_summary ? (
            <details style={{ marginTop: "0.75rem" }} open>
              <summary style={{ cursor: "pointer", fontWeight: 600 }}>Document beautifier (post-review)</summary>
              <pre style={{ fontSize: "0.7rem", overflow: "auto", maxHeight: 240 }}>
                {JSON.stringify(session.beautifier_summary, null, 2)}
              </pre>
              <p className="muted" style={{ fontSize: "0.8rem", marginTop: "0.35rem" }}>
                Server also writes <code>doc_beautifier.json</code> under the run output folder.
              </p>
            </details>
          ) : null}
        </section>

        <section className="panel">
          <h2>Knowledge base</h2>
          <p className="muted">Files for this session (upload or seed from docbuilder.json <code>kb_dir</code>).</p>
          <ul className="kb-list">
            {session?.kb_files.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
          <div style={{ marginTop: "0.75rem" }}>
            <label>
              Upload file{" "}
              <input type="file" onChange={(e) => void uploadKb(e)} disabled={busy || !session} />
            </label>
          </div>
          <h2 style={{ marginTop: "1.25rem" }}>Word layout template</h2>
          <p className="muted">
            Optional <strong>.docx</strong> whose formatting is preserved (only text regions are rewritten). Multipart
            field name must be <code>file</code>; do not force <code>Content-Type: application/json</code> (Axios/fetch).
          </p>
          {session?.docx_template_path ? (
            <p className="muted" style={{ fontSize: "0.85rem" }}>
              Active: <code>{session.docx_template_path}</code>
            </p>
          ) : (
            <p className="muted" style={{ fontSize: "0.85rem" }}>
              No template — classic JSON resume layout is used.
            </p>
          )}
          <div style={{ marginTop: "0.5rem" }}>
            <label>
              Upload .docx template{" "}
              <input
                type="file"
                accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                onChange={(e) => void uploadDocxTemplate(e)}
                disabled={busy || !session}
              />
            </label>
            <button type="button" style={{ marginLeft: "0.75rem" }} onClick={() => void clearDocxTemplate()} disabled={busy || !session || !session.docx_template_path}>
              Clear template
            </button>
          </div>
          <p className="muted" style={{ marginTop: "1rem" }}>
            KB text is listed for reference; resume and cover letter generation use JD plus knowledge files and your draft.
          </p>

          <h2 style={{ marginTop: "1.25rem" }}>Cover letter</h2>
          {!session?.jd ? (
            <p className="muted">Fetch the JD first, then use Generate resume &amp; cover letter above.</p>
          ) : (
            <>
              {session.cover_letter_confirmed && <span className="badge">Cover confirmed</span>}
              {!session.cover_letter_confirmed && session.cover_letter_text && (
                <span className="badge warn">Cover draft</span>
              )}
              <p className="muted" style={{ fontSize: "0.85rem" }}>
                Created automatically with resume generation. Regenerate only if you need a fresh letter.
              </p>
              <div className="actions" style={{ marginBottom: "0.5rem" }}>
                <button
                  type="button"
                  onClick={generateCover}
                  disabled={busy}
                >
                  Regenerate cover letter
                </button>
                <button
                  type="button"
                  className="primary"
                  onClick={confirmCover}
                  disabled={busy || !session.cover_letter_text || session.cover_letter_confirmed}
                >
                  Confirm cover final
                </button>
                <button
                  type="button"
                  onClick={() => void exportFinalCoverDocx()}
                  disabled={busy || !session.cover_letter_confirmed}
                >
                  Download cover Word
                </button>
              </div>
              <label className="muted" style={{ fontSize: "0.85rem" }}>
                Save as (base name, optional)
                <input
                  type="text"
                  value={coverStem}
                  onChange={(e) => setCoverStem(e.target.value)}
                  placeholder="e.g. Manohar_Karamballi_Cover_Letter_Acme"
                  style={{ display: "block", width: "100%", marginTop: "0.25rem" }}
                />
              </label>
              {session.cover_letter_text ? (
                <p className="muted" style={{ fontSize: "0.85rem", marginTop: "0.5rem" }}>
                  Preview below; use feedback to regenerate with Gemini.
                </p>
              ) : null}
              <textarea
                className="json-area"
                readOnly
                value={session.cover_letter_text ?? "(no cover letter yet)"}
                spellCheck={false}
                style={{ minHeight: 140, marginTop: "0.5rem" }}
              />
              <h3 style={{ marginTop: "0.75rem", fontSize: "0.95rem" }}>Cover feedback → revise</h3>
              <textarea
                className="feedback"
                value={coverFeedback}
                onChange={(e) => setCoverFeedback(e.target.value)}
                placeholder="e.g. Emphasize distributed systems; shorten opening."
              />
              <div className="actions">
                <button type="button" onClick={reviseCover} disabled={busy || !session.cover_letter_text}>
                  Apply cover feedback
                </button>
              </div>
              {session.last_final_cover_stem ? (
                <p className="muted" style={{ fontSize: "0.8rem" }}>
                  Final file stem: <code>{session.last_final_cover_stem}</code>
                </p>
              ) : null}

              <h3 style={{ marginTop: "1rem", fontSize: "0.95rem" }}>Apply to job portal</h3>
              <p className="muted" style={{ fontSize: "0.85rem" }}>
                Opens the posting in Chromium, fills contact/education fields from{" "}
                <code>candidate_profile</code> in docbuilder.json, removes old uploads, and attaches your
                confirmed resume and cover letter. You review and submit manually (Greenhouse, Workday,
                Vantana).
              </p>
              <div className="actions">
                <button
                  type="button"
                  className="primary"
                  onClick={() => void applyToJob()}
                  disabled={
                    busy ||
                    !session.confirmed ||
                    !session.cover_letter_confirmed ||
                    !session.selected_job?.job_url
                  }
                >
                  Apply
                </button>
              </div>
              {applyMsg ? (
                <p className="muted" style={{ fontSize: "0.85rem", marginTop: "0.5rem" }}>
                  {applyMsg}
                </p>
              ) : null}
              {session.apply_status?.log_lines?.length ? (
                <details style={{ marginTop: "0.5rem" }}>
                  <summary style={{ cursor: "pointer", fontSize: "0.85rem" }}>Apply log</summary>
                  <ul style={{ fontSize: "0.8rem", paddingLeft: "1.25rem" }}>
                    {session.apply_status.log_lines.map((line, i) => (
                      <li key={`${i}-${line.slice(0, 20)}`}>{line}</li>
                    ))}
                  </ul>
                </details>
              ) : null}
            </>
          )}
        </section>
      </div>
    </div>
  );
}
