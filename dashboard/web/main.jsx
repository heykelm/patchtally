import React, { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  Bell,
  Bot,
  Check,
  CheckCheck,
  ChevronRight,
  CircleAlert,
  Copy,
  Download,
  FolderGit2,
  GitBranch,
  KeyRound,
  Layers,
  LayoutDashboard,
  ListFilter,
  LoaderCircle,
  LogOut,
  Menu,
  Moon,
  Plus,
  Radio,
  RotateCw,
  Search,
  Server,
  Settings as SettingsIcon,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Sun,
  Terminal,
  X,
} from "lucide-react";
import "@fontsource-variable/inter/index.css";
import "./style.css";

if ("serviceWorker" in navigator)
  navigator.serviceWorker.register("/sw.js").catch(() => {});

const statusNames = {
  QUEUED: "Queued",
  ASSIGNED: "Assigned",
  PLANNING: "Planning",
  RUNNING: "Running",
  VERIFYING: "Verifying",
  RETRY_PENDING: "Retry pending",
  UNCERTAIN: "Uncertain",
  AWAITING_APPROVAL: "Needs approval",
  FAILED: "Failed",
  BLOCKED: "Blocked",
  CANCELLED: "Cancelled",
  SIMULATED: "Simulated",
  COMPLETED: "Completed",
};

const taskGroup = (t) =>
  ({
    FAILED: "attention",
    BLOCKED: "attention",
    UNCERTAIN: "attention",
    AWAITING_APPROVAL: "attention",
    SIMULATED: "closed",
    CANCELLED: "closed",
    COMPLETED: "closed",
  })[t.status] || "active";

const parseDate = (t) => {
  if (!t) return null;
  return new Date(/Z|[+-]\d\d:\d\d$/.test(t) ? t : t + "Z");
};

const formatStamp = (t) => {
  const d = parseDate(t);
  if (!d || Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
};

const agentLabel = (a) => (a === "mock" ? "Simulator (mock)" : a || "Unassigned");
const taskId = (t) => t.task_id;

function buildFixPrompt(items, { includeRules = true, requireVerify = true, heading = "Fixes to apply" } = {}) {
  if (!items.length) return "";
  const lines = [`# ${heading}`, ""];
  items.forEach((f, idx) => {
    const sev = (f.severity || "warning").toUpperCase();
    lines.push(`## ${idx + 1}. [${sev}] ${f.title}`);
    if (f.project_id) {
      lines.push(`- Repo: \`${f.project_id}\`${f.branch ? ` (\`${f.branch}\`)` : ""}`);
    }
    if (f.reason) lines.push(`- Why: ${f.reason}`);
    if (f.fix_command) {
      lines.push("```bash");
      lines.push(f.fix_command);
      lines.push("```");
    }
    if (includeRules && f.agent_rule) {
      lines.push(`- Rule: ${f.agent_rule}`);
    }
    lines.push("");
  });
  if (requireVerify) {
    lines.push("After fixing, re-run `patchtally scan` (or `patchtally verify`) and report any remaining issues.");
  }
  return lines.join("\n").trim() + "\n";
}

function downloadMarkdown(filename, content) {
  const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 500);
}

function Brand() {
  return (
    <div className="brand">
      <img src="/mark.svg" width="24" height="24" alt="" />
      <span>PatchTally</span>
      <span className="pill pill-version">v0.2</span>
    </div>
  );
}

function SeverityPill({ severity }) {
  const s = (severity || "info").toLowerCase();
  const label = s === "critical" ? "Critical" : s === "warning" ? "Warning" : "Info";
  return (
    <span className={"pill pill-" + s}>
      <i />
      {label}
    </span>
  );
}

function SourcePill({ source }) {
  const isAdvisory = (source || "").toUpperCase() === "ADVISORY";
  return (
    <span className={"pill " + (isAdvisory ? "pill-advisory" : "pill-deterministic")}>
      {isAdvisory ? <Sparkles style={{ width: 11, height: 11 }} /> : <ShieldCheck style={{ width: 11, height: 11 }} />}
      {isAdvisory ? "ADVISORY" : "DETERMINISTIC"}
    </span>
  );
}

function StatusPill({ task }) {
  const grp = taskGroup(task);
  const cls =
    task.status === "COMPLETED"
      ? "pill-ok"
      : task.status === "FAILED"
        ? "pill-critical"
        : task.status === "SIMULATED"
          ? "pill-advisory"
          : grp === "attention"
            ? "pill-warning"
            : "pill-info";
  return (
    <span className={"pill " + cls}>
      <i />
      {statusNames[task.status] || task.status}
    </span>
  );
}

function renderInlineMd(text) {
  const parts = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let match;
  let idx = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) parts.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith("**")) {
      parts.push(<strong key={idx++}>{token.slice(2, -2)}</strong>);
    } else {
      parts.push(<code key={idx++} className="mono">{token.slice(1, -1)}</code>);
    }
    last = match.index + token.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

function AdvisoryMarkdown({ text }) {
  const lines = String(text || "").split("\n");
  const bullets = [];
  const paragraphs = [];
  for (const raw of lines) {
    const line = raw.trim();
    if (!line) continue;
    if (/^[-*]\s+/.test(line)) {
      bullets.push(line.replace(/^[-*]\s+/, ""));
    } else {
      paragraphs.push(line);
    }
  }
  return (
    <div className="advisory-body">
      {paragraphs.map((p, i) => (
        <p key={"p" + i}>{renderInlineMd(p)}</p>
      ))}
      {bullets.length > 0 && (
        <ul>
          {bullets.map((b, i) => (
            <li key={"b" + i}>{renderInlineMd(b)}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function CopyButton({ text, label = "Copy", className = "btn btn-secondary btn-sm" }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className={className}
      onClick={() => {
        navigator.clipboard?.writeText(text || "").catch(() => {});
        setCopied(true);
        setTimeout(() => setCopied(false), 1400);
      }}
    >
      {copied ? <Check style={{ width: 13, height: 13 }} /> : <Copy style={{ width: 13, height: 13 }} />}
      {copied ? "Copied" : label}
    </button>
  );
}

function Modal({ title, close, children }) {
  const ref = useRef();
  useEffect(() => {
    const dialog = ref.current;
    dialog.showModal();
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);
  return (
    <dialog ref={ref} onCancel={close} aria-label={title}>
      <div className="dialog-head">
        <h2>{title}</h2>
        <button type="button" className="btn btn-ghost" aria-label="Close" onClick={close}>
          <X />
        </button>
      </div>
      {children}
    </dialog>
  );
}

function Login({ login, error, busy }) {
  return (
    <main className="login">
      <section className="login-card">
        <Brand />
        <div>
          <h1>Local Control Center</h1>
          <p>Sign in with your orchestrator token to run zero-token repository scans and review findings.</p>
        </div>
        <form
          className="login-form"
          onSubmit={(e) => {
            e.preventDefault();
            login(e.target.elements.key.value.trim());
          }}
        >
          <label className="stack">
            Access Token
            <div className="field">
              <KeyRound />
              <input
                name="key"
                type="password"
                autoComplete="current-password"
                placeholder="Paste orchestrator token"
                required
              />
            </div>
          </label>
          {error && (
            <div className="alert" role="alert">
              {error}
            </div>
          )}
          <button disabled={busy} className="btn btn-primary btn-lg">
            {busy ? "Signing in…" : "Sign in"}
            <ArrowRight />
          </button>
        </form>
        <div className="login-hint">
          <ShieldCheck style={{ width: 14, height: 14 }} />
          Read-only by default. Token stays in memory until page reload.
        </div>
      </section>
    </main>
  );
}

function ScanDetailPanel({
  scan,
  providers,
  onBack,
  onOpenFindings,
  onRunAgain,
  rerunning,
  onOpenHandoff,
  onRunAdvisory,
  advisoryBusy,
}) {
  const findingsForPrompt = (scan.recommendations || []).map((r) => ({
    ...r,
    project_id: scan.project_id,
    branch: scan.branch,
  }));
  const allPrompt = buildFixPrompt(findingsForPrompt, {
    heading: `PatchTally scan fixes for ${scan.project_id}`,
  });
  const issueCount = findingsForPrompt.filter((f) => (f.severity || "").toLowerCase() !== "info").length;
  const advisoryClis = (providers || []).filter((p) => p.advisory_supported && p.detected);

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-head">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6, flexWrap: "wrap" }}>
            <button type="button" className="btn btn-secondary btn-sm" onClick={onBack}>
              <ArrowLeft style={{ width: 13, height: 13 }} />
              Back to scans
            </button>
            <SourcePill source={scan.source || "DETERMINISTIC"} />
            <span className="pill">0 tokens</span>
            {(scan.scope_violations || []).length === 0 && issueCount === 0 ? (
              <span className="pill pill-ok">Ready to ship</span>
            ) : (
              <span className="pill pill-warning">Needs review</span>
            )}
          </div>
          <h1>{scan.project_id}</h1>
          <p>
            <GitBranch style={{ width: 14, height: 14 }} />
            <code className="mono">{scan.branch}</code>
            <span>·</span>
            <code className="mono">{(scan.head_sha || "").slice(0, 7)}</code>
            <span>·</span>
            <span>{formatStamp(scan.scanned_at)}</span>
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={rerunning}
            onClick={() => onRunAgain(scan.project_id)}
          >
            {rerunning ? (
              <LoaderCircle className="spin" style={{ width: 14, height: 14 }} />
            ) : (
              <RotateCw style={{ width: 14, height: 14 }} />
            )}
            {rerunning ? "Scanning…" : "Run again"}
          </button>
          <button type="button" className="btn btn-primary" onClick={() => onOpenFindings(scan.scan_id)}>
            <ShieldAlert />
            {issueCount > 0 ? `Findings (${issueCount})` : "Clean"}
          </button>
          {findingsForPrompt.length > 0 && onOpenHandoff && (
            <button type="button" className="btn btn-secondary" onClick={() => onOpenHandoff(scan.scan_id)}>
              <Sparkles style={{ width: 14, height: 14 }} />
              Fix Handoff
            </button>
          )}
        </div>
      </div>

      {rerunning && (
        <div className="scan-loader" role="status" aria-live="polite">
          <LoaderCircle className="spin" style={{ width: 18, height: 18, color: "var(--accent)" }} />
          <div>
            <strong>Scanning {scan.project_id}…</strong>
            <span>Running read-only local Git check · 0 tokens · 0 bytes egress</span>
          </div>
        </div>
      )}

      <section className="kpi-grid">
        <div className="kpi">
          <span className="kpi-label">Stacks</span>
          <span className="kpi-value" style={{ fontSize: 18 }}>
            {(scan.stacks || []).join(", ") || "unknown"}
          </span>
          <span className="kpi-sub">Auto-detected</span>
        </div>
        <div className="kpi">
          <span className="kpi-label">Modified files</span>
          <span className="kpi-value tabular">{(scan.changed_files || []).length.toLocaleString()}</span>
          <span className="kpi-sub">Edited since last save</span>
        </div>
        <div className="kpi">
          <span className="kpi-label">New unsaved files</span>
          <span className="kpi-value tabular">{(scan.untracked_files || []).length.toLocaleString()}</span>
          <span className="kpi-sub">Not tracked yet</span>
        </div>
        <div className="kpi">
          <span className="kpi-label">Risky / protected files</span>
          <span className={"kpi-value tabular " + ((scan.scope_violations || []).length > 0 ? "critical" : "ok")}>
            {(scan.scope_violations || []).length}
          </span>
          <span className="kpi-sub">Keys, CI workflows, blocked paths</span>
        </div>
      </section>

      {scan.user_prompt && (
        <div className="callout">
          <Sparkles style={{ color: "var(--purple)" }} />
          <span>
            <strong>Question:</strong> {scan.user_prompt}
          </span>
        </div>
      )}

      <section className="card" style={{ display: "grid", gap: 12 }}>
        <div className="card-head" style={{ marginBottom: 0 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <h2>Second Opinion (read-only)</h2>
            <SourcePill source="ADVISORY" />
          </div>
          {advisoryClis.length > 0 && (
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {advisoryClis.map((cli) => (
                <button
                  key={cli.id}
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={advisoryBusy}
                  onClick={() => onRunAdvisory(scan.scan_id, cli.id)}
                >
                  <Sparkles style={{ width: 13, height: 13 }} />
                  {advisoryBusy ? "Running…" : `Ask ${cli.label}`}
                </button>
              ))}
            </div>
          )}
        </div>
        {advisoryBusy ? (
          <div className="scan-loader" role="status" aria-live="polite">
            <LoaderCircle className="spin" style={{ width: 18, height: 18, color: "var(--purple)" }} />
            <div>
              <strong>Running read-only second opinion…</strong>
              <span>Sending sanitized paths &amp; counts only (never edits files or reads secrets). This can take 10–40s.</span>
            </div>
          </div>
        ) : scan.advisory ? (
          scan.advisory.status === "ok" ? (
            <>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
                <span className="muted" style={{ fontSize: 12 }}>
                  Provider: <strong style={{ color: "var(--text)" }}>{scan.advisory.provider}</strong> ·{" "}
                  {scan.advisory.duration_s}s · Read-only analysis (does not modify your repo).
                </span>
                <CopyButton text={scan.advisory.summary} label="Copy summary" />
              </div>
              <AdvisoryMarkdown text={scan.advisory.summary} />
            </>
          ) : (
            <div className="alert" role="alert">
              Second opinion ({scan.advisory.provider}) failed: {scan.advisory.error || "Unknown error"}
            </div>
          )
        ) : (
          <p className="muted" style={{ margin: 0, fontSize: 12 }}>
            Optional read-only review on the sanitized summary above (never sends file contents or secrets, never edits files).
            {advisoryClis.length === 0 ? " No local advisory CLI detected." : " Pick a detected CLI to get a second opinion."}
          </p>
        )}
      </section>

      <section className="card">
        <div className="card-head">
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <h2>Actionable Fixes &amp; Guardrails</h2>
            <SourcePill source="DETERMINISTIC" />
          </div>
          {findingsForPrompt.length > 0 && (
            <CopyButton text={allPrompt} label="Copy fix prompt for IDE" />
          )}
        </div>
        {(scan.recommendations || []).length === 0 ? (
          <p className="muted" style={{ margin: 0 }}>
            No violations or warnings detected. Repository looks clean.
          </p>
        ) : (
          <div style={{ display: "grid", gap: 10 }}>
            {scan.recommendations.map((rec, i) => (
              <div
                key={i}
                style={{
                  border: "1px solid var(--line)",
                  borderRadius: 10,
                  padding: 14,
                  background: "var(--panel-2)",
                  display: "grid",
                  gap: 8,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <SeverityPill severity={rec.severity} />
                    <strong style={{ fontSize: 13 }}>{rec.title}</strong>
                  </div>
                  <CopyButton text={rec.fix_command} label="Copy fix" />
                </div>
                <p className="muted" style={{ margin: 0, fontSize: 12 }}>
                  {rec.reason}
                </p>
                {rec.fix_command && <pre className="code-block">{rec.fix_command}</pre>}
                {rec.agent_rule && (
                  <small className="faint">
                    <strong style={{ color: "var(--text)" }}>AI agent rule:</strong> {rec.agent_rule}
                  </small>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      <div className="grid-2">
        <section className="card">
          <div className="card-head">
            <h2>Paste into AGENTS.md / CLAUDE.md</h2>
            <CopyButton text={scan.agent_rules_snippet || ""} label="Copy rules" />
          </div>
          <pre className="code-block" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
            {scan.agent_rules_snippet || "# No extra guardrails suggested."}
          </pre>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Suggested .patchtally.yml</h2>
            <CopyButton text={scan.suggested_yaml || ""} label="Copy YAML" />
          </div>
          <p className="muted" style={{ margin: "0 0 8px", fontSize: 12 }}>
            Test paths: {(scan.test_paths || []).length ? scan.test_paths.join(", ") : "none detected"}
          </p>
          <pre className="code-block">{scan.suggested_yaml || ""}</pre>
        </section>
      </div>

      {(scan.grouped_untracked || []).length > 0 && (
        <section className="card">
          <div className="card-head">
            <h2>Top Untracked Folders &amp; Files</h2>
          </div>
          <div style={{ display: "grid", gap: 6 }}>
            {scan.grouped_untracked.map((item) => (
              <div
                key={item.path}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  padding: "8px 11px",
                  borderRadius: 8,
                  background: "var(--panel-2)",
                  fontSize: 12,
                }}
              >
                <code className="mono">{item.path}</code>
                <strong className="tabular">{item.count.toLocaleString()} file(s)</strong>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function ScanWizard({ projects, providers, defaultProject, onRunScan, scanning, scanError, onCancel }) {
  const scannable = projects.filter((p) => p.scan_available);
  const [step, setStep] = useState(defaultProject ? 2 : 1);
  const [projectId, setProjectId] = useState(
    defaultProject || (scannable[0] || projects[0] || {}).project_id || "",
  );
  const [providerId, setProviderId] = useState("deterministic");
  const selectedProject = projects.find((p) => p.project_id === projectId);
  const selectedProvider = providers.find((p) => p.id === providerId) || providers[0];

  return (
    <section className="wizard-card">
      <div className="wizard-steps">
        <span className={"wizard-step " + (step === 1 ? "active" : step > 1 ? "done" : "")}>
          1. Project
        </span>
        <span className={"wizard-step " + (step === 2 ? "active" : step > 2 ? "done" : "")}>
          2. Engine
        </span>
        <span className={"wizard-step " + (step === 3 ? "active" : "")}>
          3. Confirm
        </span>
      </div>

      {step === 1 && (
        <>
          <div className="wizard-title">
            <h2>Choose a project</h2>
            <p>Read-only local Git check. No files will be modified.</p>
          </div>
          <div className="choice-list">
            {projects.map((p) => (
              <button
                key={p.project_id}
                type="button"
                className="choice-item"
                disabled={!p.scan_available}
                aria-pressed={projectId === p.project_id}
                onClick={() => setProjectId(p.project_id)}
              >
                <div className="choice-main">
                  <strong>
                    <FolderGit2 />
                    {p.project_id}
                  </strong>
                  <span>
                    {p.scan_available
                      ? p.has_git
                        ? p.last_scan_at
                          ? `Last scanned ${formatStamp(p.last_scan_at)}`
                          : "Git repository ready to scan"
                        : "Local path configured (Git check pending)"
                      : "No local path configured"}
                  </span>
                </div>
                {p.last_violation_count > 0 ? (
                  <span className="pill pill-critical">{p.last_violation_count} violation(s)</span>
                ) : p.scan_available ? (
                  <span className="pill pill-ok">Ready</span>
                ) : (
                  <span className="pill">Unavailable</span>
                )}
              </button>
            ))}
          </div>
          <div className="wizard-foot">
            <span className="wizard-note">Read-only.</span>
            <div style={{ display: "flex", gap: 8 }}>
              {onCancel && (
                <button type="button" className="btn btn-secondary" onClick={onCancel}>
                  Cancel
                </button>
              )}
              <button
                type="button"
                className="btn btn-primary"
                disabled={!selectedProject?.scan_available}
                onClick={() => setStep(2)}
              >
                Continue
                <ArrowRight />
              </button>
            </div>
          </div>
        </>
      )}

      {step === 2 && (
        <>
          <div className="wizard-title">
            <h2>Choose verification engine</h2>
            <p>PatchTally always runs a deterministic 0-token scan first. Local CLIs are detected without reading tokens.</p>
          </div>
          <div className="choice-list">
            {providers
              .filter((p) => p.kind !== "simulator")
              .map((p) => {
                const isDeterministic = p.kind === "deterministic";
                const selectable = isDeterministic || (p.advisory_supported && p.detected);
                return (
                  <button
                    key={p.id}
                    type="button"
                    className="choice-item"
                    disabled={!selectable}
                    aria-pressed={providerId === p.id}
                    onClick={() => setProviderId(p.id)}
                  >
                    <div className="choice-main">
                      <strong>
                        {isDeterministic ? <ShieldCheck /> : <Terminal />}
                        {p.label}
                        {isDeterministic ? (
                          <SourcePill source="DETERMINISTIC" />
                        ) : (
                          <SourcePill source="ADVISORY" />
                        )}
                      </strong>
                      <span>{p.auth_hint}</span>
                    </div>
                    {isDeterministic ? (
                      <span className="pill pill-ok">0 tokens</span>
                    ) : selectable ? (
                      <span className="pill pill-info">CLI ready</span>
                    ) : p.detected ? (
                      <span className="pill">Detected</span>
                    ) : (
                      <span className="pill">Not installed</span>
                    )}
                  </button>
                );
              })}
          </div>
          <div className="wizard-foot">
            <span className="wizard-note">Deterministic engine stays LLM-free.</span>
            <div style={{ display: "flex", gap: 8 }}>
              <button type="button" className="btn btn-secondary" onClick={() => setStep(1)}>
                Back
              </button>
              <button type="button" className="btn btn-primary" onClick={() => setStep(3)}>
                Continue
                <ArrowRight />
              </button>
            </div>
          </div>
        </>
      )}

      {step === 3 && (
        <>
          <div className="wizard-title">
            <h2>Ready to scan</h2>
            <p>Nothing runs until you start.</p>
          </div>
          <div className="recap-box">
            <div className="recap-row">
              <span>Project</span>
              <strong>{projectId}</strong>
            </div>
            <div className="recap-row">
              <span>Engine</span>
              <strong>
                {providerId === "deterministic"
                  ? "PatchTally Local Engine"
                  : `Deterministic + ${selectedProvider?.label || providerId}`}
              </strong>
            </div>
            <div className="recap-row">
              <span>Trust boundary</span>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                <SourcePill source="DETERMINISTIC" />
                {providerId !== "deterministic" && <SourcePill source="ADVISORY" />}
              </div>
            </div>
            <div className="recap-row">
              <span>Estimated cost</span>
              <strong style={{ color: "var(--ok)" }}>
                {providerId === "deterministic"
                  ? "0 tokens · Free & local"
                  : "0 tokens (scan) + local CLI plan (advisory)"}
              </strong>
            </div>
          </div>
          {scanning && (
            <div className="scan-loader" role="status" aria-live="polite">
              <LoaderCircle className="spin" style={{ width: 18, height: 18, color: "var(--accent)" }} />
              <div>
                <strong>
                  {providerId === "deterministic"
                    ? `Scanning ${projectId}…`
                    : `Scanning ${projectId} + running ${selectedProvider?.label || providerId} triage…`}
                </strong>
                <span>
                  {providerId === "deterministic"
                    ? "Read-only local Git check · 0 tokens · 0 bytes egress"
                    : "Deterministic scan first, then read-only advisory summary (no secrets sent)."}
                </span>
              </div>
            </div>
          )}
          {scanError && (
            <div className="alert" role="alert">
              {scanError}
            </div>
          )}
          <div className="wizard-foot">
            <span className="wizard-note">
              {providerId === "deterministic"
                ? "No files modified. No external API calls."
                : "Read-only CLI triage on sanitized summary (never sends secrets)."}
            </span>
            <div style={{ display: "flex", gap: 8 }}>
              <button type="button" className="btn btn-secondary" disabled={scanning} onClick={() => setStep(2)}>
                Back
              </button>
              <button
                type="button"
                className="btn btn-primary btn-lg"
                disabled={scanning || !projectId}
                onClick={() => onRunScan(projectId, providerId === "deterministic" ? "" : providerId)}
              >
                {scanning ? (
                  <LoaderCircle className="spin" />
                ) : (
                  <GitBranch />
                )}
                {scanning ? "Scanning…" : "Start scan"}
                <ArrowRight />
              </button>
            </div>
          </div>
        </>
      )}
    </section>
  );
}

function AddProjectModal({ close, request, onAdded }) {
  const [repoPath, setRepoPath] = useState("");
  const [alias, setAlias] = useState("");
  const [busy, setBusy] = useState(false);
  const [browsing, setBrowsing] = useState(false);
  const [gitHint, setGitHint] = useState(null);
  const [err, setErr] = useState("");

  async function browseFolder() {
    if (browsing || busy) return;
    setBrowsing(true);
    setErr("");
    try {
      const res = await request("/projects/browse", {});
      if (res.cancelled) return;
      if (!res.supported) {
        setErr(res.detail || "Native folder picker unavailable; paste a path instead.");
        return;
      }
      setRepoPath(res.path || "");
      if (!alias.trim() && res.name) setAlias(res.name);
      setGitHint(Boolean(res.has_git));
      if (!res.has_git) {
        setErr("No local Git history yet. Click 'Enable safety net' below to track changes safely (no GitHub needed).");
      }
    } catch (error) {
      setErr(error.message || "Could not open folder picker.");
    } finally {
      setBrowsing(false);
    }
  }

  async function initSafetyNet() {
    if (!repoPath.trim() || busy) return;
    setBusy(true);
    setErr("");
    try {
      const payload = { path: repoPath.trim() };
      if (alias.trim()) payload.project_id = alias.trim();
      const created = await request("/projects/init-git", payload);
      await onAdded(created.project_id);
      close();
    } catch (error) {
      setErr(error.message || "Could not initialize local safety net.");
    } finally {
      setBusy(false);
    }
  }

  async function submit(e) {
    e.preventDefault();
    if (!repoPath.trim() || busy) return;
    setBusy(true);
    setErr("");
    try {
      const payload = { path: repoPath.trim() };
      if (alias.trim()) payload.project_id = alias.trim();
      const created = await request("/projects", payload);
      await onAdded(created.project_id);
      close();
    } catch (error) {
      setErr(error.message || "Could not add repository.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title="Add local repository" close={close}>
      <form style={{ display: "grid", gap: 14 }} onSubmit={submit}>
        <div className="callout">
          <ShieldCheck style={{ color: "var(--ok)" }} />
          <span>Read-only local Git path. Stored only in your local orchestrator config.</span>
        </div>
        <label className="stack">
          Repository folder path
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <input
              required
              type="text"
              style={{
                flex: 1,
                minWidth: 0,
                background: "var(--panel-2)",
                border: "1px solid var(--line)",
                borderRadius: 8,
                padding: "9px 11px",
                fontSize: 13,
                fontWeight: 400,
              }}
              placeholder="/path/to/your-repo"
              value={repoPath}
              onChange={(e) => {
                setRepoPath(e.target.value);
                setGitHint(null);
              }}
            />
            <button
              type="button"
              className="btn btn-secondary"
              disabled={browsing || busy}
              onClick={browseFolder}
            >
              {browsing ? (
                <LoaderCircle className="spin" style={{ width: 14, height: 14 }} />
              ) : (
                <FolderGit2 style={{ width: 14, height: 14 }} />
              )}
              {browsing ? "Opening…" : "Browse…"}
            </button>
          </div>
          {gitHint === true && (
            <small style={{ color: "var(--ok)", fontSize: 11, fontWeight: 500 }}>
              Git repository detected (.git found).
            </small>
          )}
        </label>
        <label className="stack">
          Display name (optional)
          <input
            type="text"
            placeholder="Defaults to folder name"
            value={alias}
            onChange={(e) => setAlias(e.target.value)}
          />
        </label>
        {err && (
          <div className="alert" role="alert">
            {err}
          </div>
        )}
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, flexWrap: "wrap" }}>
          <button type="button" className="btn btn-secondary" onClick={close}>
            Cancel
          </button>
          {gitHint === false && repoPath.trim() && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={initSafetyNet}
            >
              <ShieldCheck style={{ width: 14, height: 14 }} />
              {busy ? "Setting up…" : "Enable safety net"}
            </button>
          )}
          <button type="submit" className="btn btn-primary" disabled={busy || !repoPath.trim()}>
            <Plus style={{ width: 14, height: 14 }} />
            {busy ? "Adding…" : "Add repository"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function DashboardView({
  projects,
  providers,
  scans,
  findings,
  tasks,
  request,
  onScanComplete,
  onNewScan,
  onOpenScan,
  onOpenFindings,
  onOpenProjects,
  onAddProject,
}) {
  const scannable = projects.filter((p) => p.scan_available);
  const advisoryClis = (providers || []).filter((p) => p.advisory_supported && p.detected);
  const [prompt, setPrompt] = useState("");
  const [projectId, setProjectId] = useState(() => (scannable[0] || projects[0] || {}).project_id || "");
  const [engine, setEngine] = useState("deterministic");
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState("");

  const criticalCount = findings.filter((f) => f.severity === "critical").length;
  const warningCount = findings.filter((f) => f.severity === "warning").length;
  const latestScan = scans[0] || null;
  const openAttention = tasks.filter((t) => taskGroup(t) === "attention").length;

  const quickPrompts = [
    "Check if I'm ready to push",
    "What are my critical findings right now?",
    "What should I fix first, and why?",
    "Flag noisy folders & AI artifacts",
  ];

  async function handleSubmit(e) {
    e?.preventDefault();
    if (!projectId || running) return;
    setRunning(true);
    setRunError("");
    try {
      const payload = { project_id: projectId };
      if (prompt.trim()) payload.user_prompt = prompt.trim();
      if (engine !== "deterministic") payload.advisory_provider = engine;
      const data = await request("/scan", payload);
      await onScanComplete();
      onOpenScan(data.scan_id);
    } catch (err) {
      setRunError(err.message || "Scan failed.");
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Dashboard</h1>
          <p>
            <ShieldCheck style={{ width: 14, height: 14, color: "var(--ok)" }} />
            Deterministic Git checks first · Zero API key required
          </p>
        </div>
        <button type="button" className="btn btn-secondary" onClick={() => onNewScan("")}>
          <Plus />
          Scan wizard
        </button>
      </div>

      <section className="composer-hero">
        <h2>What should we verify today?</h2>
        <p>Run a 0-token local Git check, or ask a detected CLI for a read-only advisory triage.</p>
        <form className="composer-box" onSubmit={handleSubmit}>
          <textarea
            aria-label="Ask PatchTally or describe what to check"
            placeholder="Ask PatchTally, or describe what to check… (⌘+Enter to run)"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            onKeyDown={(e) => {
              if ((e.metaKey || e.ctrlKey) && e.key === "Enter") handleSubmit(e);
            }}
          />
          <div className="composer-bar">
            {projects.length === 0 ? (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={onAddProject}
              >
                <FolderGit2 style={{ width: 13, height: 13 }} />
                Add repository…
              </button>
            ) : (
              <label className="composer-select">
                <FolderGit2 style={{ width: 13, height: 13, color: "var(--muted)" }} />
                <select
                  aria-label="Select project to verify"
                  value={projectId || (scannable[0] || projects[0] || {}).project_id || ""}
                  onChange={(e) => {
                    if (e.target.value === "__add__") {
                      onAddProject();
                      return;
                    }
                    setProjectId(e.target.value);
                  }}
                >
                  {projects.map((p) => (
                    <option key={p.project_id} value={p.project_id} disabled={!p.scan_available}>
                      {p.project_id}
                    </option>
                  ))}
                  <option value="__add__">+ Add local repo…</option>
                </select>
              </label>
            )}

            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <label className="composer-select">
                <Sparkles style={{ width: 13, height: 13, color: engine === "deterministic" ? "var(--ok)" : "var(--purple)" }} />
                <select
                  aria-label="Select verification engine"
                  value={engine}
                  onChange={(e) => setEngine(e.target.value)}
                >
                  <option value="deterministic">Deterministic (0 tokens)</option>
                  {advisoryClis.map((cli) => (
                    <option key={cli.id} value={cli.id}>
                      + {cli.label} (advisory)
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="submit"
                className="composer-send"
                aria-label="Run verification"
                disabled={running || !projectId}
              >
                {running ? (
                  <LoaderCircle className="spin" style={{ width: 16, height: 16 }} />
                ) : (
                  <ArrowUp style={{ width: 16, height: 16 }} />
                )}
              </button>
            </div>
          </div>
        </form>

        {running && (
          <div className="scan-loader" role="status" aria-live="polite" style={{ textAlign: "left" }}>
            <LoaderCircle className="spin" style={{ width: 18, height: 18, color: "var(--accent)" }} />
            <div>
              <strong>
                {engine === "deterministic"
                  ? `Scanning ${projectId}…`
                  : `Scanning ${projectId} + running ${engine} advisory triage…`}
              </strong>
              <span>
                {engine === "deterministic"
                  ? "Read-only local Git check · 0 tokens · 0 bytes egress"
                  : "Deterministic check first, then read-only sanitized summary (no secrets sent)."}
              </span>
            </div>
          </div>
        )}

        {runError && (
          <div className="alert" role="alert" style={{ textAlign: "left" }}>
            {runError}
          </div>
        )}

        <div className="prompt-chips">
          {quickPrompts.map((chip) => (
            <button
              key={chip}
              type="button"
              className="prompt-chip"
              onClick={() => setPrompt(chip)}
            >
              {chip}
            </button>
          ))}
        </div>
      </section>

      <section className="kpi-grid">
        <button type="button" className="kpi" onClick={onOpenProjects}>
          <span className="kpi-label">
            <FolderGit2 />
            Projects
          </span>
          <span className="kpi-value tabular">{projects.length}</span>
          <span className="kpi-sub">
            {projects.filter((p) => p.scan_available).length} ready to scan
          </span>
        </button>
        <button type="button" className="kpi" onClick={() => onNewScan("")}>
          <span className="kpi-label">
            <GitBranch />
            Scans run
          </span>
          <span className="kpi-value tabular">{scans.length}</span>
          <span className="kpi-sub">0 tokens consumed</span>
        </button>
        <button type="button" className="kpi" onClick={() => onOpenFindings("")}>
          <span className="kpi-label">
            <ShieldAlert />
            Open findings
          </span>
          <span className={"kpi-value tabular " + (criticalCount > 0 ? "critical" : "ok")}>
            {findings.filter((f) => f.severity !== "info").length}
          </span>
          <span className="kpi-sub">
            {criticalCount} critical · {warningCount} warning
          </span>
        </button>
        <div className="kpi">
          <span className="kpi-label">
            <Activity />
            Simulator queue
          </span>
          <span className="kpi-value tabular">{tasks.length}</span>
          <span className="kpi-sub">{openAttention} needing attention</span>
        </div>
      </section>

      {latestScan ? (
        <div className="grid-2">
          <section className="card">
            <div className="card-head">
              <h2>Latest scan</h2>
              <SourcePill source={latestScan.source} />
            </div>
            <div style={{ display: "grid", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div>
                  <strong style={{ fontSize: 15 }}>{latestScan.project_id}</strong>
                  <div className="muted" style={{ fontSize: 12 }}>
                    <code className="mono">{latestScan.branch}</code> ·{" "}
                    <code className="mono">{(latestScan.head_sha || "").slice(0, 7)}</code> ·{" "}
                    {formatStamp(latestScan.scanned_at)}
                  </div>
                </div>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => onOpenScan(latestScan.scan_id)}>
                  Open report
                  <ChevronRight style={{ width: 14, height: 14 }} />
                </button>
              </div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <span className="pill">{latestScan.changed_count.toLocaleString()} changed</span>
                <span className="pill">{latestScan.untracked_count.toLocaleString()} untracked</span>
                <span className={"pill " + (latestScan.violation_count > 0 ? "pill-critical" : "pill-ok")}>
                  {latestScan.violation_count} violation(s)
                </span>
              </div>
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>Top findings</h2>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => onOpenFindings("")}>
                View all
                <ArrowRight style={{ width: 13, height: 13 }} />
              </button>
            </div>
            {findings.length === 0 ? (
              <p className="muted" style={{ margin: 0 }}>
                No findings from the latest scans.
              </p>
            ) : (
              <div style={{ display: "grid", gap: 8 }}>
                {findings.slice(0, 3).map((f) => (
                  <button
                    key={f.finding_id}
                    type="button"
                    className="choice-item"
                    style={{ padding: "10px 12px" }}
                    onClick={() => onOpenFindings(f.scan_id)}
                  >
                    <div className="choice-main">
                      <strong>{f.title}</strong>
                      <span>{f.project_id} · {f.branch}</span>
                    </div>
                    <SeverityPill severity={f.severity} />
                  </button>
                ))}
              </div>
            )}
          </section>
        </div>
      ) : (
        <section className="card">
          <div className="empty-state">
            <div className="empty-icon">
              <GitBranch />
            </div>
            <h2>No scans yet</h2>
            <p>
              Run your first read-only local Git scan. PatchTally detects stacks, protected files, noisy folders, and writes copy-paste fixes using 0 tokens.
            </p>
            <button type="button" className="btn btn-primary" onClick={() => onNewScan("")}>
              Start first scan
              <ArrowRight />
            </button>
          </div>
        </section>
      )}
    </div>
  );
}

function ScansView({
  projects,
  providers,
  scans,
  request,
  onScanComplete,
  initialProject,
  openScanId,
  setOpenScanId,
  onOpenFindings,
  onOpenHandoff,
}) {
  const [wizardOpen, setWizardOpen] = useState(Boolean(initialProject) || scans.length === 0);
  const [scanning, setScanning] = useState(false);
  const [advisoryBusy, setAdvisoryBusy] = useState(false);
  const [scanError, setScanError] = useState("");
  const [activeScan, setActiveScan] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  useEffect(() => {
    if (initialProject) {
      setActiveScan(null);
      setWizardOpen(true);
    }
  }, [initialProject]);

  useEffect(() => {
    if (!openScanId) return;
    let alive = true;
    setLoadingDetail(true);
    request("/scans/" + encodeURIComponent(openScanId))
      .then((data) => {
        if (alive) {
          setActiveScan(data);
          setWizardOpen(false);
        }
      })
      .catch((e) => {
        if (alive) setScanError(e.message || "Could not load scan.");
      })
      .finally(() => {
        if (alive) setLoadingDetail(false);
      });
    return () => {
      alive = false;
    };
  }, [openScanId]);

  async function runScan(projectId, advisoryProvider = "") {
    setScanning(true);
    setScanError("");
    try {
      const payload = { project_id: projectId };
      if (advisoryProvider) payload.advisory_provider = advisoryProvider;
      const data = await request("/scan", payload);
      setActiveScan(data);
      setWizardOpen(false);
      setOpenScanId(data.scan_id);
      await onScanComplete();
    } catch (e) {
      setScanError(e.message || "Scan failed.");
    } finally {
      setScanning(false);
    }
  }

  async function runAdvisory(scanId, provider) {
    setAdvisoryBusy(true);
    setScanError("");
    try {
      const updated = await request(
        "/scans/" + encodeURIComponent(scanId) + "/advisory",
        { provider },
      );
      setActiveScan(updated);
      await onScanComplete();
    } catch (e) {
      setScanError(e.message || "Advisory triage failed.");
    } finally {
      setAdvisoryBusy(false);
    }
  }

  if (loadingDetail) {
    return (
      <div className="page">
        <p className="muted">Loading scan report…</p>
      </div>
    );
  }

  if (activeScan && !wizardOpen) {
    return (
      <div className="page">
        <ScanDetailPanel
          scan={activeScan}
          providers={providers}
          onBack={() => {
            setActiveScan(null);
            setOpenScanId("");
          }}
          onOpenFindings={onOpenFindings}
          onRunAgain={(pid) => runScan(pid, "")}
          rerunning={scanning}
          onOpenHandoff={onOpenHandoff}
          onRunAdvisory={runAdvisory}
          advisoryBusy={advisoryBusy}
        />
      </div>
    );
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Scans</h1>
          <p>Read-only deterministic repository checks · 0 tokens</p>
        </div>
        {!wizardOpen && (
          <button type="button" className="btn btn-primary" onClick={() => setWizardOpen(true)}>
            <Plus />
            New scan
          </button>
        )}
      </div>

      {wizardOpen && (
        <ScanWizard
          projects={projects}
          providers={providers}
          defaultProject={initialProject}
          onRunScan={runScan}
          scanning={scanning}
          scanError={scanError}
          onCancel={scans.length > 0 ? () => setWizardOpen(false) : null}
        />
      )}

      {scans.length > 0 && (
        <section style={{ display: "grid", gap: 10 }}>
          <h2 style={{ margin: 0, fontSize: 14, fontWeight: 600 }}>Scan history</h2>
          <div className="data-table">
            <div className="data-row legend">
              <span>Repository</span>
              <span>Trust</span>
              <span>Violations</span>
              <span>Scanned</span>
              <span />
            </div>
            {scans.map((s) => (
              <button
                key={s.scan_id}
                type="button"
                className="data-row"
                onClick={() => setOpenScanId(s.scan_id)}
              >
                <span className="cell-title">
                  <strong>{s.project_id}</strong>
                  <small className="mono">
                    {s.branch} · {(s.head_sha || "").slice(0, 7)} · {s.finding_count} finding(s)
                  </small>
                </span>
                <span className="hide-sm">
                  <SourcePill source={s.source} />
                </span>
                <span className="hide-sm">
                  <span className={"pill " + (s.violation_count > 0 ? "pill-critical" : "pill-ok")}>
                    {s.violation_count}
                  </span>
                </span>
                <span className="hide-sm muted tabular">{formatStamp(s.scanned_at)}</span>
                <ChevronRight className="faint" />
              </button>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function FindingsView({ findings, projects, filterScanId, clearScanFilter, onOpenScan }) {
  const [severity, setSeverity] = useState("all");
  const [project, setProject] = useState("");
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const searchRef = useRef(null);

  const filtered = useMemo(() => {
    return findings.filter((f) => {
      if (filterScanId && f.scan_id !== filterScanId) return false;
      if (project && f.project_id !== project) return false;
      if (severity !== "all" && f.severity !== severity) return false;
      if (query) {
        const hay = [f.title, f.reason, f.project_id, f.fix_command, f.agent_rule].join(" ").toLowerCase();
        if (!hay.includes(query.toLowerCase())) return false;
      }
      return true;
    });
  }, [findings, filterScanId, project, severity, query]);

  const active = filtered.find((f) => f.finding_id === selectedId) || filtered[0] || null;

  useEffect(() => {
    function onKey(e) {
      if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
      if (e.key === "/") {
        e.preventDefault();
        searchRef.current?.focus();
        return;
      }
      if (!filtered.length) return;
      const idx = filtered.findIndex((f) => f.finding_id === active?.finding_id);
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setSelectedId(filtered[Math.min(filtered.length - 1, idx + 1)].finding_id);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setSelectedId(filtered[Math.max(0, idx - 1)].finding_id);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [filtered, active]);

  return (
    <div className="page-full">
      <div className="split-head">
        <div>
          <h1>Findings</h1>
          <p>
            Grouped by severity · Every item below is produced deterministically from local Git state.
          </p>
        </div>
        {filterScanId && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={clearScanFilter}>
            <X style={{ width: 13, height: 13 }} />
            Showing scan {filterScanId.slice(0, 10)} (show all)
          </button>
        )}
      </div>

      <div className="split-shell">
        <aside className="split-list">
          <div className="split-filters">
            <div className="field">
              <Search />
              <input
                ref={searchRef}
                type="search"
                aria-label="Search findings"
                placeholder="Find a finding… (/)"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
              <div className="filter-pills">
                {[
                  ["all", "All"],
                  ["critical", "Critical"],
                  ["warning", "Warning"],
                  ["info", "Info"],
                ].map(([k, label]) => (
                  <button
                    key={k}
                    type="button"
                    className="filter-pill"
                    aria-pressed={severity === k}
                    onClick={() => setSeverity(k)}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <select
                aria-label="Filter findings by project"
                value={project}
                onChange={(e) => setProject(e.target.value)}
                style={{
                  background: "var(--panel-2)",
                  border: "1px solid var(--line)",
                  borderRadius: 7,
                  padding: "3px 8px",
                  fontSize: 12,
                }}
              >
                <option value="">All projects</option>
                {projects.map((p) => (
                  <option key={p.project_id} value={p.project_id}>
                    {p.project_id}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="finding-items">
            {filtered.length === 0 ? (
              <div className="empty-state">
                <div className="empty-icon">
                  <ShieldCheck />
                </div>
                <h3>No findings</h3>
                <p>Run a scan or clear filters to inspect repository violations and guardrails.</p>
              </div>
            ) : (
              filtered.map((f) => (
                <button
                  key={f.finding_id}
                  type="button"
                  className="finding-item"
                  aria-selected={active?.finding_id === f.finding_id}
                  onClick={() => setSelectedId(f.finding_id)}
                >
                  <div className="finding-item-top">
                    <SeverityPill severity={f.severity} />
                    <SourcePill source={f.source} />
                  </div>
                  <strong>{f.title}</strong>
                  <small>
                    {f.project_id} · {f.branch} · {formatStamp(f.scanned_at)}
                  </small>
                </button>
              ))
            )}
          </div>

          <div className="split-foot">
            <span>↑ ↓ to navigate</span>
            <span>{filtered.length} finding(s)</span>
          </div>
        </aside>

        <section className="split-detail">
          {!active ? (
            <div className="empty-state" style={{ margin: "auto" }}>
              <div className="empty-icon">
                <ShieldCheck />
              </div>
              <h2>No finding selected</h2>
              <p>Select a finding on the left to inspect its reason, copy-paste fix command, and AI agent rule.</p>
            </div>
          ) : (
            <>
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <SeverityPill severity={active.severity} />
                <SourcePill source={active.source} />
                <span className="pill">{active.project_id}</span>
                <span className="pill mono">{active.branch}</span>
                <div style={{ marginLeft: "auto", display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <CopyButton
                    text={buildFixPrompt([active], { heading: `Fix: ${active.title}` })}
                    label="Copy AI prompt"
                  />
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => onOpenScan(active.scan_id)}
                  >
                    Open scan
                    <ChevronRight style={{ width: 13, height: 13 }} />
                  </button>
                </div>
              </div>

              <div>
                <h2>{active.title}</h2>
                <p className="muted" style={{ margin: "6px 0 0", fontSize: 13 }}>
                  Detected {formatStamp(active.scanned_at)} on commit <code className="mono">{(active.head_sha || "").slice(0, 7)}</code>.
                </p>
              </div>

              <div className="card">
                <div className="card-head">
                  <h3>Why this matters</h3>
                </div>
                <p style={{ margin: 0, fontSize: 13, color: "var(--text)" }}>{active.reason}</p>
              </div>

              {active.fix_command && (
                <div className="card">
                  <div className="card-head">
                    <h3>Suggested fix command</h3>
                    <CopyButton text={active.fix_command} label="Copy fix" />
                  </div>
                  <pre className="code-block">{active.fix_command}</pre>
                </div>
              )}

              {active.agent_rule && (
                <div className="card">
                  <div className="card-head">
                    <h3>Rule to add in AGENTS.md / CLAUDE.md</h3>
                    <CopyButton text={active.agent_rule} label="Copy rule" />
                  </div>
                  <p style={{ margin: 0, fontSize: 13 }}>{active.agent_rule}</p>
                </div>
              )}

              <div className="callout">
                <Sparkles style={{ color: "var(--purple)" }} />
                <span>
                  <strong>Advisory fix loop (opt-in):</strong> Ask your connected MCP assistant (Codex, Claude Code, OpenCode, Antigravity) to apply the fix, then re-run <code className="mono">patchtally scan</code> to verify deterministically.
                </span>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}

function ProjectsView({ projects, onScanProject, onOpenScan, onAddProject }) {
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Projects</h1>
          <p>Local Git repositories registered in your orchestrator.</p>
        </div>
        <button type="button" className="btn btn-primary" onClick={onAddProject}>
          <Plus />
          Add repository
        </button>
      </div>

      <div className="project-grid">
        {projects.map((p) => (
          <section className="card" key={p.project_id} style={{ display: "grid", gap: 14 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
              <div style={{ display: "grid", gap: 3 }}>
                <strong style={{ fontSize: 15, display: "flex", alignItems: "center", gap: 8 }}>
                  <FolderGit2 />
                  {p.project_id}
                </strong>
                <span className="muted" style={{ fontSize: 12 }}>
                  {p.last_scan_at ? `Scanned ${formatStamp(p.last_scan_at)}` : "Never scanned yet"}
                </span>
              </div>
              {p.scan_available ? (
                <span className="pill pill-ok">Local</span>
              ) : (
                <span className="pill">No path</span>
              )}
            </div>

            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              <span className="pill">{p.has_git ? "Git repo" : "Path only"}</span>
              {p.last_violation_count !== null && (
                <span className={"pill " + (p.last_violation_count > 0 ? "pill-critical" : "pill-ok")}>
                  {p.last_violation_count} violation(s)
                </span>
              )}
              {p.last_finding_count !== null && (
                <span className="pill">{p.last_finding_count} finding(s)</span>
              )}
            </div>

            <div style={{ display: "flex", gap: 8, marginTop: "auto" }}>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={!p.scan_available}
                onClick={() => onScanProject(p.project_id)}
              >
                <GitBranch style={{ width: 13, height: 13 }} />
                Scan
              </button>
              {p.last_scan_id && (
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => onOpenScan(p.last_scan_id)}
                >
                  Last report
                </button>
              )}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}

function Creator({ config, create, busy }) {
  const { projects, agents, limits } = config;
  const enabled =
    agents.some((a) => a.name === "mock" && a.allowed && a.available) &&
    projects.length > 0;
  const [key] = useState(
    () =>
      crypto.randomUUID?.() ??
      Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) =>
        b.toString(16).padStart(2, "0"),
      ).join(""),
  );
  return (
    <form
      style={{ display: "grid", gap: 14 }}
      onSubmit={(e) => {
        e.preventDefault();
        const body = Object.fromEntries(new FormData(e.target));
        create({
          ...body,
          objective: body.objective.trim(),
          assigned_agent: "mock",
          strategy: "simulation",
          idempotency_key: key,
        });
      }}
    >
      <div className="callout">
        <Bot />
        <span>
          <strong>Demo simulator only.</strong> Does not modify repository files or call an AI API.
        </span>
      </div>
      <label className="stack">
        Objective
        <textarea
          required
          name="objective"
          minLength={3}
          maxLength={4000}
          placeholder="Describe the expected result…"
          rows="3"
        />
      </label>
      <div className="grid-2">
        <label className="stack">
          Project
          <select required name="project_id">
            {projects.map((p) => (
              <option key={p.project_id}>{p.project_id}</option>
            ))}
          </select>
        </label>
        <label className="stack">
          Agent
          <select defaultValue="mock">
            {agents.map((a) => (
              <option key={a.name} value={a.name} disabled={a.name !== "mock"}>
                {agentLabel(a.name)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <details>
        <summary style={{ fontSize: 12, color: "var(--muted)" }}>Criteria &amp; limits</summary>
        <div style={{ display: "grid", gap: 10, marginTop: 10 }}>
          <label className="stack">
            Acceptance criteria
            <textarea name="acceptance_criteria" maxLength={4000} />
          </label>
          <div className="grid-2">
            {[
              ["max_attempts", "Attempts", 1],
              ["max_runtime", "Timeout (s)", 10],
              ["max_api_cost", "Budget ($)", 0],
            ].map(([k, label, min]) => (
              <label className="stack" key={k}>
                {label}
                <input
                  required
                  type="number"
                  step={min === 0 ? "0.01" : 1}
                  name={k}
                  defaultValue={limits[k]}
                  max={limits[k]}
                  min={min}
                />
              </label>
            ))}
          </div>
        </div>
      </details>
      <button disabled={!enabled || busy} className="btn btn-primary btn-lg">
        {enabled ? "Run simulation" : "Simulator unavailable"}
        <ArrowRight />
      </button>
    </form>
  );
}

function TaskDetail({ task: t, request, act, busy }) {
  const [data, set] = useState(null);
  const [confirm, ask] = useState("");
  const path = "/tasks/" + encodeURIComponent(taskId(t));
  useEffect(() => {
    let alive = true;
    Promise.all([
      request(path + "/attempts"),
      t.diff_sha256 ? request(path + "/diff", undefined, true) : null,
    ])
      .then(([attempts, diff]) => {
        if (alive) set({ attempts, diff });
      })
      .catch(() => {
        if (alive) set({ error: true });
      });
    return () => {
      alive = false;
    };
  }, [path, t.status, t.diff_sha256, t.attempts_count]);

  const pending = t.status === "AWAITING_APPROVAL";
  const review = data?.diff && data.diff.sha256 === t.diff_sha256;
  const actions = {
    approve: "Approve",
    reject: "Reject",
    cancel: "Cancel mission",
    retry: "Retry",
  };

  return (
    <div style={{ display: "grid", gap: 14 }}>
      <StatusPill task={t} />
      <h3 style={{ margin: 0, fontSize: 16 }}>{t.objective}</h3>
      <p className="muted" style={{ margin: 0, fontSize: 12 }}>
        {t.project_id} · {agentLabel(t.assigned_agent)} · {formatStamp(t.created_at)}
      </p>
      {t.acceptance_criteria && <p style={{ margin: 0, fontSize: 13 }}>{t.acceptance_criteria}</p>}
      {t.last_error && (
        <div className="alert" role="alert">
          {t.last_error}
        </div>
      )}
      <div className="callout">
        {t.verification_status
          ? "PatchTally verdict · " + t.verification_status
          : t.assigned_agent === "mock"
            ? "Simulation · no independent verdict"
            : "No verdict available"}
      </div>
      <h4 style={{ margin: 0, fontSize: 13 }}>
        Attempts · {t.attempts_count}/{t.max_attempts}
      </h4>
      {!data ? (
        <p className="muted">Loading…</p>
      ) : data.error ? (
        <div className="alert" role="alert">
          History unavailable
        </div>
      ) : (
        data.attempts.map((a) => (
          <section className="card card-tight" key={a.attempt_id}>
            <strong style={{ fontSize: 13 }}>
              #{a.attempt_number} · {a.model} · {a.status}
            </strong>
            <p className="muted" style={{ margin: "4px 0 0", fontSize: 12 }}>
              {a.duration_s ?? "—"} s · {a.input_tokens ?? "—"} in · {a.cached_input_tokens ?? 0} cached · {a.output_tokens ?? "—"} out
            </p>
            <p className="muted" style={{ margin: "2px 0 0", fontSize: 12 }}>
              {a.status === "SIMULATED" ? "Simulated cost" : a.cost_source} · {a.api_cost ?? "N/A"} {a.currency}
            </p>
          </section>
        ))
      )}
      {review ? (
        <>
          <h4 style={{ margin: 0, fontSize: 13 }}>Verified diff</h4>
          <pre className="code-block">
            {data.diff.patch.split("\n").map((line, i) => (
              <div key={i} className={line.startsWith("+") ? "diff-add" : line.startsWith("-") ? "diff-del" : ""}>
                {line || " "}
              </div>
            ))}
          </pre>
          <small className="faint mono">SHA-256 · {t.diff_sha256}</small>
        </>
      ) : (
        pending && <p className="muted">Approval unavailable without verified diff.</p>
      )}
      {confirm ? (
        <div className="callout" style={{ justifyContent: "space-between" }}>
          <span>
            {actions[confirm]}? {pending && "No automatic Git merge."}
          </span>
          <div style={{ display: "flex", gap: 8 }}>
            <button
              disabled={busy}
              className="btn btn-primary btn-sm"
              onClick={() =>
                act(
                  path + "/" + confirm,
                  ["approve", "reject"].includes(confirm)
                    ? { decided_by: "dashboard", diff_sha256: t.diff_sha256 }
                    : {},
                )
              }
            >
              Confirm
            </button>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => ask("")}>
              Back
            </button>
          </div>
        </div>
      ) : (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {pending && (
            <>
              <button
                className="btn btn-primary"
                disabled={!review || t.verification_status !== "VERIFIED"}
                onClick={() => ask("approve")}
              >
                Approve
              </button>
              <button className="btn btn-secondary" onClick={() => ask("reject")}>
                Reject
              </button>
            </>
          )}
          {["BLOCKED", "FAILED"].includes(t.status) && t.attempts_count < t.max_attempts && (
            <button className="btn btn-secondary" onClick={() => ask("retry")}>
              Retry
            </button>
          )}
          {taskGroup(t) !== "closed" && t.status !== "FAILED" && !pending && (
            <button className="btn btn-secondary" onClick={() => ask("cancel")}>
              Cancel mission
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function MissionsView({ tasks, projects, health, openModal }) {
  const [filter, setFilter] = useState("all");
  const [project, setProject] = useState("");
  const [query, setQuery] = useState("");

  const rows = tasks.filter(
    (t) =>
      (!project || t.project_id === project) &&
      (filter === "all" || filter === taskGroup(t)) &&
      [t.objective, t.project_id, taskId(t), t.assigned_agent]
        .join(" ")
        .toLowerCase()
        .includes(query.toLowerCase()),
  );

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Demo Missions</h1>
          <p>
            <Server style={{ width: 14, height: 14 }} />
            {health.workers_online || 0} worker{health.workers_online > 1 ? "s" : ""} online · Mock simulator queue
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => openModal("new")}>
          <Plus />
          Run simulation
        </button>
      </div>

      <section className="kpi-grid">
        {[
          ["all", "Total", Layers],
          ["active", "Active", Activity],
          ["attention", "Attention", CircleAlert],
          ["closed", "Closed", CheckCheck],
        ].map(([key, title, Icon]) => (
          <button
            key={key}
            type="button"
            className="kpi"
            aria-pressed={filter === key}
            onClick={() => setFilter(key)}
          >
            <span className="kpi-label">
              <Icon />
              {title}
            </span>
            <span className="kpi-value tabular">
              {tasks.filter((t) => key === "all" || taskGroup(t) === key).length}
            </span>
          </button>
        ))}
      </section>

      <div className="toolbar">
        <div className="field field-grow">
          <Search />
          <input
            aria-label="Search missions"
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search missions…"
          />
        </div>
        <div className="field">
          <ListFilter />
          <select aria-label="Filter by project" value={project} onChange={(e) => setProject(e.target.value)}>
            <option value="">All projects</option>
            {[...new Set([...projects.map((p) => p.project_id), ...tasks.map((t) => t.project_id)])].map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
        </div>
      </div>

      <section className="data-table">
        <div className="data-row legend">
          <span>Mission</span>
          <span>Agent</span>
          <span>Status</span>
          <span>Created</span>
          <span />
        </div>
        {rows.map((t) => (
          <button type="button" className="data-row" key={taskId(t)} onClick={() => openModal(taskId(t))}>
            <span className="cell-title">
              <strong>{t.objective}</strong>
              <small className="mono">
                {t.project_id} · {taskId(t)}
              </small>
            </span>
            <span className="hide-sm muted">{agentLabel(t.assigned_agent)}</span>
            <span>
              <StatusPill task={t} />
            </span>
            <span className="hide-sm muted tabular">{formatStamp(t.created_at)}</span>
            <ChevronRight className="faint" />
          </button>
        ))}
        {!rows.length && (
          <div className="empty-state">
            <div className="empty-icon">
              <Radio />
            </div>
            <h2>{tasks.length ? "No matches" : "No simulated missions yet"}</h2>
            <p>
              {tasks.length
                ? "Try another search term or clear filters."
                : "Use Scans for real Git checks, or launch a mock simulation here."}
            </p>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                if (!tasks.length) openModal("new");
                else {
                  setFilter("all");
                  setProject("");
                  setQuery("");
                }
              }}
            >
              {tasks.length ? "Clear filters" : "Run simulation"}
              <ArrowRight />
            </button>
          </div>
        )}
      </section>
    </div>
  );
}

function FixHandoffView({ findings, scans, initialScanId, onNewScan }) {
  const [scopeScanId, setScopeScanId] = useState(initialScanId || "");
  const [includeRules, setIncludeRules] = useState(true);
  const [requireVerify, setRequireVerify] = useState(true);
  const [excluded, setExcluded] = useState(() => new Set());

  useEffect(() => {
    setScopeScanId(initialScanId || "");
    setExcluded(new Set());
  }, [initialScanId]);

  const actionable = useMemo(
    () => findings.filter((f) => (f.severity || "").toLowerCase() !== "info"),
    [findings],
  );
  const scoped = useMemo(
    () => (scopeScanId ? actionable.filter((f) => f.scan_id === scopeScanId) : actionable),
    [actionable, scopeScanId],
  );
  const selected = useMemo(
    () => scoped.filter((f) => !excluded.has(f.finding_id)),
    [scoped, excluded],
  );
  const prompt = useMemo(
    () =>
      buildFixPrompt(selected, {
        includeRules,
        requireVerify,
        heading: scopeScanId ? `Fixes (${scopeScanId})` : "Fixes to apply",
      }),
    [selected, includeRules, requireVerify, scopeScanId],
  );

  function toggleItem(id) {
    setExcluded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Fix Handoff</h1>
          <p>Select actionable findings to copy into your IDE agent. Paths and rules only, never secrets.</p>
        </div>
        {selected.length > 0 && (
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => downloadMarkdown("patchtally-fixes.md", prompt)}
          >
            <Download style={{ width: 14, height: 14 }} />
            Download .md
          </button>
        )}
      </div>

      {!actionable.length ? (
        <section className="card">
          <div className="empty-state">
            <div className="empty-icon">
              <ShieldCheck />
            </div>
            <h2>Nothing to fix</h2>
            <p>
              {findings.length > 0
                ? "Your latest scans are clean — only informational status messages were returned."
                : "Run a 0-token scan first to generate fix prompts for your IDE agent."}
            </p>
            <button type="button" className="btn btn-primary" onClick={() => onNewScan("")}>
              {findings.length > 0 ? "Run another scan" : "Start first scan"}
              <ArrowRight />
            </button>
          </div>
        </section>
      ) : (
        <div className="handoff-grid">
          <section className="card" style={{ display: "grid", gap: 12 }}>
            <div className="card-head" style={{ marginBottom: 0 }}>
              <h2>Findings ({selected.length}/{scoped.length})</h2>
              <select
                aria-label="Filter handoff by scan"
                value={scopeScanId}
                onChange={(e) => {
                  setScopeScanId(e.target.value);
                  setExcluded(new Set());
                }}
                style={{
                  background: "var(--panel-2)",
                  border: "1px solid var(--line)",
                  borderRadius: 7,
                  padding: "4px 8px",
                  fontSize: 12,
                }}
              >
                <option value="">All latest scans</option>
                {scans.map((s) => (
                  <option key={s.scan_id} value={s.scan_id}>
                    {s.project_id} · {s.scan_id.slice(0, 10)}
                  </option>
                ))}
              </select>
            </div>

            <div style={{ display: "grid", gap: 8 }}>
              <label className="check-row">
                <input
                  type="checkbox"
                  checked={includeRules}
                  onChange={(e) => setIncludeRules(e.target.checked)}
                />
                <span>Include AGENTS.md rules</span>
              </label>
              <label className="check-row">
                <input
                  type="checkbox"
                  checked={requireVerify}
                  onChange={(e) => setRequireVerify(e.target.checked)}
                />
                <span>Require <code className="mono">patchtally scan</code> after fixes</span>
              </label>
            </div>

            <div style={{ display: "grid", gap: 6, maxHeight: "48dvh", overflowY: "auto" }}>
              {scoped.map((f) => {
                const checked = !excluded.has(f.finding_id);
                return (
                  <label className="check-row" key={f.finding_id}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleItem(f.finding_id)}
                    />
                    <div style={{ display: "grid", gap: 4, minWidth: 0 }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <SeverityPill severity={f.severity} />
                        <span className="faint" style={{ fontSize: 11 }}>{f.project_id}</span>
                      </div>
                      <strong style={{ fontSize: 13 }}>{f.title}</strong>
                    </div>
                  </label>
                );
              })}
            </div>
          </section>

          <section className="card" style={{ display: "grid", gap: 12 }}>
            <div className="card-head" style={{ marginBottom: 0 }}>
              <h2>Prompt for IDE</h2>
              <CopyButton text={prompt} label="Copy prompt" className="btn btn-primary btn-sm" />
            </div>
            <pre className="code-block" style={{ maxHeight: "62dvh", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
              {prompt || "Select at least one finding."}
            </pre>
          </section>
        </div>
      )}
    </div>
  );
}

function CommandPalette({ open, close, items }) {
  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const inputRef = useRef(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items.slice(0, 12);
    return items.filter((item) =>
      [item.label, item.hint, item.group].join(" ").toLowerCase().includes(q),
    ).slice(0, 14);
  }, [items, query]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIdx(0);
      setTimeout(() => inputRef.current?.focus(), 20);
    }
  }, [open]);

  if (!open) return null;

  return (
    <Modal title="Quick jump" close={close}>
      <div className="field">
        <Search />
        <input
          ref={inputRef}
          type="search"
          aria-label="Command palette search"
          placeholder="Search views, projects, scans, or findings…"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setActiveIdx(0);
          }}
          onKeyDown={(e) => {
            if (!filtered.length) return;
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setActiveIdx((i) => Math.min(filtered.length - 1, i + 1));
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setActiveIdx((i) => Math.max(0, i - 1));
            } else if (e.key === "Enter") {
              e.preventDefault();
              filtered[activeIdx]?.run();
              close();
            }
          }}
        />
      </div>
      <div className="cmdk-list">
        {filtered.length === 0 ? (
          <p className="muted" style={{ padding: "12px 8px", margin: 0, fontSize: 13 }}>
            No matches.
          </p>
        ) : (
          filtered.map((item, idx) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                className="cmdk-item"
                data-active={idx === activeIdx}
                onMouseEnter={() => setActiveIdx(idx)}
                onClick={() => {
                  item.run();
                  close();
                }}
              >
                <span className="cmdk-item-main">
                  <Icon style={{ color: "var(--muted)" }} />
                  <span>{item.label}</span>
                </span>
                <span className="faint" style={{ fontSize: 11 }}>{item.hint}</span>
              </button>
            );
          })
        )}
      </div>
    </Modal>
  );
}

function NotificationsView({ data, onCheckNow, onMarkAllRead, busy, onOpenProject }) {
  const items = data?.items || [];
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Notifications</h1>
          <p>
            <Bell style={{ width: 14, height: 14 }} />
            Zero-egress local watcher ·{" "}
            {data?.watcher_enabled
              ? `Polling every ${data.watcher_interval_s}s`
              : "Manual check mode"}
            {data?.native_notifications ? " · macOS banners enabled" : ""}
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy || !(data?.unread_count > 0)}
            onClick={onMarkAllRead}
          >
            <Check style={{ width: 14, height: 14 }} />
            Mark all read
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={onCheckNow}
          >
            <RotateCw style={{ width: 14, height: 14 }} />
            {busy ? "Checking…" : "Check now (0 tokens)"}
          </button>
        </div>
      </div>

      <div className="callout">
        <ShieldCheck style={{ color: "var(--ok)" }} />
        <span>
          <strong>0 bytes egress · 0 tokens.</strong> Alerts fire only when a <em>new</em> protected file or critical violation appears in your configured repositories.
        </span>
      </div>

      {items.length === 0 ? (
        <section className="card">
          <div className="empty-state">
            <div className="empty-icon">
              <Bell />
            </div>
            <h2>No alerts yet</h2>
            <p>
              Click <strong>Check now</strong> to run a 0-token sweep across your repositories, or leave PatchTally running while your AI agents work.
            </p>
          </div>
        </section>
      ) : (
        <section style={{ display: "grid", gap: 10 }}>
          {items.map((n) => (
            <div
              key={n.notification_id}
              className="card"
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "flex-start",
                gap: 12,
                borderColor: n.read ? "var(--line)" : "var(--critical)",
                flexWrap: "wrap",
              }}
            >
              <div style={{ display: "grid", gap: 5, minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 7, flexWrap: "wrap" }}>
                  <SeverityPill severity={n.severity} />
                  <SourcePill source={n.source || "DETERMINISTIC"} />
                  {!n.read && <span className="pill pill-accent">New</span>}
                  <span className="faint" style={{ fontSize: 11 }}>{formatStamp(n.created_at)}</span>
                </div>
                <strong style={{ fontSize: 14 }}>{n.title}</strong>
                <span className="muted mono" style={{ fontSize: 12 }}>{n.body}</span>
              </div>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => onOpenProject(n.project_id)}
              >
                Scan {n.project_id}
                <ChevronRight style={{ width: 13, height: 13 }} />
              </button>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}

function SettingsView({ providers, limits }) {
  const mcpRule =
    "Before saying \"done\", run `patchtally_scan` (and `patchtally_verify` if a contract exists) via MCP and report every violation directly in this chat.";
  const preCommitHook = `#!/bin/sh
# Install in .git/hooks/pre-commit (chmod +x .git/hooks/pre-commit)
patchtally scan . || {
  echo "PatchTally blocked this commit: fix the violations above first."
  exit 1
}`;
  const ghActionSnippet = `name: PatchTally
on: [pull_request]
jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: heykelm/patchtally@main`;
  const mcpSnippet = JSON.stringify(
    {
      mcpServers: {
        patchtally: {
          command: "patchtally",
          args: ["mcp"],
        },
      },
    },
    null,
    2,
  );

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Settings</h1>
          <p>Detected local providers, trust boundary, and MCP connection.</p>
        </div>
      </div>

      <section className="card">
        <div className="card-head">
          <h2>Providers &amp; Trust Boundary</h2>
          <SourcePill source="DETERMINISTIC" />
        </div>
        <div style={{ display: "grid", gap: 8 }}>
          {providers.map((p) => (
            <div
              key={p.id}
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 12,
                padding: "11px 13px",
                borderRadius: 9,
                background: "var(--panel-2)",
                flexWrap: "wrap",
              }}
            >
              <div style={{ display: "grid", gap: 2 }}>
                <strong style={{ fontSize: 13 }}>{p.label}</strong>
                <span className="muted" style={{ fontSize: 12 }}>
                  {p.auth_hint}
                </span>
              </div>
              <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <span className="pill">{p.tokens}</span>
                {p.kind === "deterministic" ? (
                  <span className="pill pill-ok">Default</span>
                ) : p.detected ? (
                  <span className="pill pill-info">Detected</span>
                ) : (
                  <span className="pill">Not found</span>
                )}
              </div>
            </div>
          ))}
        </div>
      </section>

      <div className="grid-2">
        <section className="card">
          <div className="card-head">
            <h2>1. MCP chat rule (AGENTS.md)</h2>
            <CopyButton text={mcpRule} label="Copy rule" />
          </div>
          <p className="muted" style={{ margin: "0 0 10px", fontSize: 12 }}>
            Your AI agent calls PatchTally before saying &ldquo;done&rdquo; and alerts you directly inside the active IDE chat.
          </p>
          <pre className="code-block" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{mcpRule}</pre>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>2. Git pre-commit hook</h2>
            <CopyButton text={preCommitHook} label="Copy hook" />
          </div>
          <p className="muted" style={{ margin: "0 0 10px", fontSize: 12 }}>
            Blocks bad commits automatically and surfaces violations right inside your IDE Source Control / terminal.
          </p>
          <pre className="code-block">{preCommitHook}</pre>
        </section>
      </div>

      <div className="grid-2">
        <section className="card">
          <div className="card-head">
            <h2>3. GitHub Action (PR check)</h2>
            <CopyButton text={ghActionSnippet} label="Copy YAML" />
          </div>
          <p className="muted" style={{ margin: "0 0 10px", fontSize: 12 }}>
            Turns Pull Requests red/green automatically as the final safety net.
          </p>
          <pre className="code-block">{ghActionSnippet}</pre>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Connect MCP (zero API key)</h2>
            <CopyButton text={mcpSnippet} label="Copy JSON" />
          </div>
          <p className="muted" style={{ margin: "0 0 10px", fontSize: 12 }}>
            Add PatchTally&apos;s read-only MCP server to Antigravity, OpenCode, or Codex so your assistant can scan, fix, and re-verify.
          </p>
          <pre className="code-block">{mcpSnippet}</pre>
        </section>
      </div>

      <section className="card">
        <div className="card-head">
          <h2>Operator limits</h2>
        </div>
        <div className="recap-box">
          <div className="recap-row">
            <span>Max attempts / mission</span>
            <strong className="tabular">{limits.max_attempts}</strong>
          </div>
          <div className="recap-row">
            <span>Max API cost / mission</span>
            <strong className="tabular">${limits.max_api_cost}</strong>
          </div>
          <div className="recap-row">
            <span>Max runtime / mission</span>
            <strong className="tabular">{limits.max_runtime}s</strong>
          </div>
        </div>
      </section>
    </div>
  );
}

function App() {
  const [theme, setTheme] = useState(() => localStorage.getItem("pt-theme") || "dark");
  const [token, setToken] = useState("");
  const [config, setConfig] = useState(null);
  const [tasks, setTasks] = useState([]);
  const [scans, setScans] = useState([]);
  const [findings, setFindings] = useState([]);
  const [providers, setProviders] = useState([]);
  const [notifications, setNotifications] = useState({ items: [], unread_count: 0 });
  const [notifBusy, setNotifBusy] = useState(false);
  const [health, setHealth] = useState({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState("dashboard");
  const [navOpen, setNavOpen] = useState(false);
  const [modal, setModal] = useState("");
  const [online, setOnline] = useState(false);
  const [scanProjectSeed, setScanProjectSeed] = useState("");
  const [openScanId, setOpenScanId] = useState("");
  const [filterScanId, setFilterScanId] = useState("");
  const [handoffScanId, setHandoffScanId] = useState("");
  const [cmdOpen, setCmdOpen] = useState(false);
  const [addProjectOpen, setAddProjectOpen] = useState(false);

  useEffect(() => {
    function onGlobalKey(e) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (token) setCmdOpen((o) => !o);
      }
    }
    window.addEventListener("keydown", onGlobalKey);
    return () => window.removeEventListener("keydown", onGlobalKey);
  }, [token]);

  const version = useRef(0);
  const logout = () => location.reload();

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("pt-theme", theme);
  }, [theme]);

  async function request(url, body, optional = false, key = token, signal) {
    const res = await fetch(url, {
      headers: {
        Authorization: "Bearer " + key,
        "Content-Type": "application/json",
      },
      cache: "no-store",
      signal,
      ...(body ? { method: "POST", body: JSON.stringify(body) } : {}),
    });
    if (res.status === 401 && token) logout();
    if (optional && res.status === 404) return null;
    if (!res.ok) {
      let detail = "";
      try {
        detail = (await res.json()).detail || "";
      } catch {}
      throw Error(
        detail ||
          {
            401: "Invalid token.",
            403: "Access denied.",
            409: "Mission state changed or expired.",
            422: "Invalid input or limits exceeded.",
          }[res.status] ||
          "Server unavailable.",
      );
    }
    return res.json();
  }

  async function run(fn) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof TypeError ? "Cannot reach server." : e.message);
    } finally {
      setBusy(false);
    }
  }

  function login(key) {
    run(async () => {
      const [
        agents,
        projects,
        limits,
        initialTasks,
        server,
        initialProviders,
        initialScans,
        initialFindings,
        initialNotifs,
      ] = await Promise.all([
        request("/agents", undefined, false, key),
        request("/projects", undefined, false, key),
        request("/limits", undefined, false, key),
        request("/tasks", undefined, false, key),
        request("/health", undefined, false, key),
        request("/providers", undefined, false, key),
        request("/scans", undefined, false, key),
        request("/findings", undefined, false, key),
        request("/notifications", undefined, false, key),
      ]);
      setConfig({ agents, projects, limits });
      setTasks(initialTasks);
      setHealth(server);
      setProviders(initialProviders);
      setScans(initialScans);
      setFindings(initialFindings);
      setNotifications(initialNotifs);
      setToken(key);
    });
  }

  async function refreshTasks() {
    const n = ++version.current;
    const [rows, server] = await Promise.all([request("/tasks"), request("/health")]);
    if (version.current === n) {
      setTasks(rows);
      setHealth(server);
    }
  }

  async function refreshScanData() {
    const [nextProjects, nextScans, nextFindings] = await Promise.all([
      request("/projects"),
      request("/scans"),
      request("/findings"),
    ]);
    setConfig((prev) => ({ ...prev, projects: nextProjects }));
    setScans(nextScans);
    setFindings(nextFindings);
  }

  async function refreshNotifications() {
    const data = await request("/notifications");
    setNotifications(data);
  }

  async function checkNotificationsNow() {
    setNotifBusy(true);
    try {
      await request("/notifications/check", {});
      await refreshNotifications();
    } finally {
      setNotifBusy(false);
    }
  }

  async function markAllNotificationsRead() {
    setNotifBusy(true);
    try {
      await request("/notifications/read", {});
      await refreshNotifications();
    } finally {
      setNotifBusy(false);
    }
  }

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    const signal = controller.signal;
    async function stream() {
      while (!signal.aborted) {
        try {
          const response = await fetch("/events", {
            headers: { Authorization: "Bearer " + token },
            signal,
          });
          if (response.status === 401) return logout();
          if (!response.ok) throw Error();
          const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
          let buffer = "";
          try {
            while (!signal.aborted) {
              const { done, value } = await reader.read();
              if (done) break;
              buffer += value;
              const events = buffer.split("\n\n");
              buffer = events.pop();
              if (events.includes("data: refresh")) await refreshTasks();
              setOnline(true);
            }
          } finally {
            await reader.cancel();
          }
        } catch {}
        setOnline(false);
        if (!signal.aborted) await new Promise((r) => setTimeout(r, 3000));
      }
    }
    stream();
    const timer = setInterval(() => {
      request("/health")
        .then(setHealth)
        .catch(() => setOnline(false));
      request("/notifications")
        .then(setNotifications)
        .catch(() => {});
    }, 15000);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [token]);

  if (!token) return <Login login={login} error={error} busy={busy} />;

  const selectedTask = tasks.find((t) => taskId(t) === modal);
  const criticalCount = findings.filter((f) => f.severity === "critical").length;
  const actionableFindingsCount = findings.filter((f) => f.severity !== "info").length;

  function go(nextView) {
    setView(nextView);
    setNavOpen(false);
  }

  function openNewScan(projectId = "") {
    setScanProjectSeed(projectId);
    setOpenScanId("");
    go("scans");
  }

  function openScan(scanId) {
    setScanProjectSeed("");
    setOpenScanId(scanId);
    go("scans");
  }

  function openFindings(scanId = "") {
    setFilterScanId(scanId);
    go("findings");
  }

  function openHandoff(scanId = "") {
    setHandoffScanId(scanId);
    go("handoff");
  }

  function act(url, body) {
    run(async () => {
      const updated = await request(url, body);
      version.current++;
      setTasks((old) =>
        [updated, ...old.filter((t) => taskId(t) !== taskId(updated))].sort(
          (a, b) => parseDate(b.created_at) - parseDate(a.created_at),
        ),
      );
      setModal(taskId(updated));
    });
  }

  const navItems = [
    ["handoff", "Fix Handoff", Sparkles, null],
    ["dashboard", "Dashboard", LayoutDashboard, null],
    ["scans", "Scans", GitBranch, scans.length || null],
    ["findings", "Findings", ShieldAlert, actionableFindingsCount || null, criticalCount > 0],
    ["notifications", "Notifications", Bell, notifications.unread_count || null, notifications.unread_count > 0],
    ["projects", "Projects", FolderGit2, config.projects.length],
    ["missions", "Demo Missions", Layers, tasks.length || null],
  ];

  const commandItems = [
    { id: "act-new-scan", label: "New scan (0 tokens)", hint: "Action", group: "Actions", icon: Plus, run: () => openNewScan("") },
    { id: "act-handoff", label: "Fix Handoff (copy AI prompt)", hint: "View", group: "Views", icon: Sparkles, run: () => openHandoff("") },
    { id: "act-dashboard", label: "Dashboard", hint: "View", group: "Views", icon: LayoutDashboard, run: () => go("dashboard") },
    { id: "act-scans", label: "Scans", hint: "View", group: "Views", icon: GitBranch, run: () => go("scans") },
    { id: "act-findings", label: "Findings", hint: "View", group: "Views", icon: ShieldAlert, run: () => openFindings("") },
    { id: "act-projects", label: "Projects", hint: "View", group: "Views", icon: FolderGit2, run: () => go("projects") },
    { id: "act-missions", label: "Demo Missions", hint: "View", group: "Views", icon: Layers, run: () => go("missions") },
    { id: "act-settings", label: "Settings", hint: "View", group: "Views", icon: SettingsIcon, run: () => go("settings") },
    { id: "act-theme", label: theme === "dark" ? "Switch to light mode" : "Switch to dark mode", hint: "Theme", group: "Actions", icon: theme === "dark" ? Sun : Moon, run: () => setTheme((t) => (t === "dark" ? "light" : "dark")) },
    ...config.projects.map((p) => ({
      id: `proj-${p.project_id}`,
      label: `Scan ${p.project_id}`,
      hint: "Project",
      group: "Projects",
      icon: FolderGit2,
      run: () => openNewScan(p.project_id),
    })),
    ...findings.slice(0, 8).map((f) => ({
      id: `fnd-${f.finding_id}`,
      label: f.title,
      hint: f.project_id,
      group: "Findings",
      icon: ShieldAlert,
      run: () => openFindings(f.scan_id),
    })),
  ];

  return (
    <div className="app-shell">
      <div className={"sidebar-backdrop " + (navOpen ? "open" : "")} onClick={() => setNavOpen(false)} />

      <aside className={"sidebar " + (navOpen ? "open" : "")}>
        <div className="sidebar-head">
          <Brand />
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-label="Close navigation"
            style={{ display: navOpen ? "inline-flex" : "none" }}
            onClick={() => setNavOpen(false)}
          >
            <X />
          </button>
        </div>

        <button
          type="button"
          className="cmdk-trigger"
          aria-label="Open command palette"
          onClick={() => setCmdOpen(true)}
        >
          <Search style={{ width: 14, height: 14 }} />
          <span>Find</span>
          <kbd>⌘K</kbd>
        </button>

        <nav className="sidebar-nav" aria-label="Primary">
          <div className="nav-section">Workspace</div>
          {navItems.map(([key, label, Icon, count, isCritical]) => (
            <button
              key={key}
              type="button"
              className="nav-item"
              aria-current={view === key ? "page" : undefined}
              onClick={() => {
                if (key === "scans") setOpenScanId("");
                go(key);
              }}
            >
              <Icon />
              <span>{label}</span>
              {count !== null && (
                <span className={"nav-count " + (isCritical ? "critical" : "")}>{count}</span>
              )}
            </button>
          ))}
        </nav>

        <div className="sidebar-foot">
          <div className="status-row">
            <span className={"live-dot " + (online ? "online" : "")}>
              <i />
              {online ? "Live" : "Reconnecting…"}
            </span>
            <span className="pill">0 tokens</span>
          </div>
          <button
            type="button"
            className="nav-item"
            onClick={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
          >
            {theme === "dark" ? <Sun /> : <Moon />}
            <span>{theme === "dark" ? "Light mode" : "Dark mode"}</span>
          </button>
          <button
            type="button"
            className="nav-item"
            aria-current={view === "settings" ? "page" : undefined}
            onClick={() => go("settings")}
          >
            <SettingsIcon />
            <span>Settings</span>
          </button>
          <button type="button" className="nav-item" onClick={logout}>
            <LogOut />
            <span>Sign out</span>
          </button>
        </div>
      </aside>

      <div className="workspace">
        <header className="mobile-bar">
          <button
            type="button"
            className="btn btn-ghost"
            aria-label="Open menu"
            onClick={() => setNavOpen(true)}
          >
            <Menu />
          </button>
          <Brand />
          <button
            type="button"
            className="btn btn-ghost"
            aria-label="Toggle theme"
            onClick={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
          >
            {theme === "dark" ? <Sun /> : <Moon />}
          </button>
        </header>

        <main style={{ flex: 1, display: "flex", flexDirection: "column" }}>
          {view === "handoff" && (
            <FixHandoffView
              findings={findings}
              scans={scans}
              initialScanId={handoffScanId}
              onNewScan={openNewScan}
            />
          )}
          {view === "dashboard" && (
            <DashboardView
              projects={config.projects}
              providers={providers}
              scans={scans}
              findings={findings}
              tasks={tasks}
              request={request}
              onScanComplete={refreshScanData}
              onNewScan={openNewScan}
              onOpenScan={openScan}
              onOpenFindings={openFindings}
              onOpenProjects={() => go("projects")}
              onAddProject={() => setAddProjectOpen(true)}
            />
          )}
          {view === "scans" && (
            <ScansView
              projects={config.projects}
              providers={providers}
              scans={scans}
              request={request}
              onScanComplete={refreshScanData}
              initialProject={scanProjectSeed}
              openScanId={openScanId}
              setOpenScanId={setOpenScanId}
              onOpenFindings={openFindings}
              onOpenHandoff={openHandoff}
            />
          )}
          {view === "findings" && (
            <FindingsView
              findings={findings}
              projects={config.projects}
              filterScanId={filterScanId}
              clearScanFilter={() => setFilterScanId("")}
              onOpenScan={openScan}
            />
          )}
          {view === "projects" && (
            <ProjectsView
              projects={config.projects}
              onScanProject={openNewScan}
              onOpenScan={openScan}
              onAddProject={() => setAddProjectOpen(true)}
            />
          )}
          {view === "missions" && (
            <MissionsView
              tasks={tasks}
              projects={config.projects}
              health={health}
              openModal={(v) => {
                if (!busy) {
                  setModal(v);
                  setError("");
                }
              }}
            />
          )}
          {view === "notifications" && (
            <NotificationsView
              data={notifications}
              busy={notifBusy}
              onCheckNow={checkNotificationsNow}
              onMarkAllRead={markAllNotificationsRead}
              onOpenProject={(pid) => openNewScan(pid)}
            />
          )}
          {view === "settings" && <SettingsView providers={providers} limits={config.limits} />}
        </main>
      </div>

      <CommandPalette open={cmdOpen} close={() => setCmdOpen(false)} items={commandItems} />

      {addProjectOpen && (
        <AddProjectModal
          close={() => setAddProjectOpen(false)}
          request={request}
          onAdded={async () => {
            await refreshScanData();
          }}
        />
      )}

      {modal && (
        <Modal
          title={selectedTask ? taskId(selectedTask) : "Run demo simulation"}
          close={() => {
            if (!busy) {
              setModal("");
              setError("");
            }
          }}
        >
          {modal === "new" ? (
            <Creator config={config} busy={busy} create={(data) => act("/tasks", data)} />
          ) : selectedTask ? (
            <TaskDetail
              key={taskId(selectedTask) + selectedTask.status + selectedTask.diff_sha256}
              task={selectedTask}
              request={request}
              act={act}
              busy={busy}
            />
          ) : null}
          {error && (
            <div className="alert" role="alert" style={{ marginTop: 12 }}>
              {error}
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);
