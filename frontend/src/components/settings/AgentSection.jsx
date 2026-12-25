import { useState } from "react";
import { api } from "../../lib/api";
import McpGallery from "./McpGallery.jsx";
import { useSettings } from "./SettingsContext.js";
import Select from "../Select.jsx";
import DesktopControl from "./DesktopControl.jsx";

/** Settings → "agent" section. State lives in SettingsPanel (see SettingsContext). */
export default function AgentSection() {
  const {
    config,
    setConfig,
    mcpServers,
    mcpError,
    newMcpName,
    setNewMcpName,
    newMcpCommand,
    setNewMcpCommand,
    newMcpArgs,
    setNewMcpArgs,
    mcpToolsChecking,
    mcpToolsResult,
    checkCommand,
    setCheckCommand,
    addMcpServer,
    removeMcpServer,
    toggleMcpServer,
    checkMcpTools,
    toggleAgentEnabled,
    setAgentMode,
    saveCheckCommand,
    toggleAutoCheck,
    toggleRepoMap,
    toggleGitCommits,
    refreshMcpServers,
  } = useSettings();

  return (
    <section className="settings-section">
      <h3 className="settings-section-title">Agent tools</h3>
      <p className="settings-section-desc">
        Off by default. When on, Zenith can run shell commands and read/write files
        across multiple steps to complete a request — not just answer from context.
        This runs with the same permissions as the backend process, on whatever
        filesystem it can see (the container's, unless you've bind-mounted your real
        host into docker-compose.yml). Only enable this if you understand what that
        means.
      </p>

      <div className="setting-row">
        <div className="setting-meta">
          <span className="setting-label">Enable agent tools</span>
          <span className="setting-hint">
            Master switch. Off = the Agent composer toggle does nothing.
          </span>
        </div>
        <button
          className={`switch ${config?.agent_enabled ? "switch-on" : ""}`}
          onClick={() => toggleAgentEnabled(!config?.agent_enabled)}
          role="switch"
          aria-checked={!!config?.agent_enabled}
        >
          <span className="switch-thumb" />
        </button>
      </div>

      <div className="setting-row setting-row-stack">
        <label className="setting-label" htmlFor="agent-mode">
          Autonomy
        </label>
        <Select
          id="agent-mode"
          className="settings-select"
          value={config?.agent_mode || "manual"}
          onChange={(e) => setAgentMode(e.target.value)}
          disabled={!config?.agent_enabled}
        >
          <option value="manual">Manual — approve every action</option>
          <option value="semi">Semi-auto — auto-run reads, confirm writes</option>
          <option value="auto">On its own — asks only for risky steps</option>
          <option value="full">Full-auto — no confirmation</option>
          <option value="plan">Plan-first — approve a plan, then it runs unattended</option>
        </Select>
        <span className="setting-hint">
          {config?.agent_mode === "full"
            ? "Nothing pauses for approval. Only as safe as your prompts."
            : config?.agent_mode === "auto"
            ? "Works through the task alone. Asks before sending, buying, deleting, passwords, files outside the folder, and terminal commands (unless the sandbox is on)."
            : config?.agent_mode === "semi"
            ? "Read-only calls (read/list/search) run immediately; writes and shell commands with side effects still ask first."
            : config?.agent_mode === "plan"
            ? "Zenith drafts a step-by-step plan and waits for your approval; once approved, it executes the whole plan without pausing at each step."
            : "Every tool call — even a plain file read — shows up in chat for you to approve or deny."}
        </span>
        <span className="setting-hint">
          Undo reverts file edits, not commands. A shell command that has already run (rm, git
          push) can&apos;t be taken back.
        </span>
      </div>

      <p className="settings-hint-note">
        Small models (roughly under ~4B parameters) often skip the tool-calling
        protocol entirely and answer from guesswork instead of actually using a tool —
        this isn't a bug in Zenith, it's a real limitation of small local models. Pin
        the "general" role to a larger model in Model routing for agent turns to work
        reliably.
      </p>

      <h3 className="settings-section-title" style={{ marginTop: "1.5rem" }}>
        Test / lint checks
      </h3>
      <p className="settings-section-desc">
        A command the agent can run to verify its own edits — e.g.{" "}
        <code>pytest -q</code> or <code>npm test</code>. It runs in the conversation's
        working directory. The agent can call it any time via its <code>run_checks</code>{" "}
        tool; turn on auto-check to have it run automatically after every file edit.
      </p>
      <div className="settings-row">
        <input
          className="settings-input"
          placeholder="e.g. pytest -q"
          aria-label="Check command"
          value={checkCommand}
          onChange={(e) => setCheckCommand(e.target.value)}
          onBlur={(e) => saveCheckCommand(e.target.value.trim())}
        />
      </div>
      <div className="setting-row" style={{ marginTop: "0.75rem" }}>
        <div>
          <strong>Auto-run after edits</strong>
          <span className="setting-hint">
            After each successful file edit, run the check command and feed the pass/fail
            back to the agent so it fixes breakage on its own.
          </span>
        </div>
        <button
          className={`switch ${config?.agent_auto_check ? "switch-on" : ""}`}
          onClick={() => toggleAutoCheck(!config?.agent_auto_check)}
          disabled={!config?.agent_enabled}
          role="switch"
          aria-checked={!!config?.agent_auto_check}
        >
          <span className="switch-thumb" />
        </button>
      </div>

      <div className="setting-row" style={{ marginTop: "0.75rem" }}>
        <div>
          <strong>How models call tools</strong>
          <span className="setting-hint">
            Automatic uses what your model did best with in Settings → Model routing → Test your models. Before a test,
            API and cloud models use their built-in tool calling and local ones use Zenith&apos;s JSON format.
          </span>
        </div>
        <Select className="settings-input" aria-label="How models call tools" disabled={!config?.agent_enabled}
          value={config?.agent_tool_protocol === "auto" && config?.agent_native_tools ? "native" : config?.agent_tool_protocol || "auto"}
          onChange={async (e) => setConfig(await api.patchConfig({ agent_tool_protocol: e.target.value, agent_native_tools: false }))}>
          <option value="auto">Automatic</option>
          <option value="native">Built-in tool calling</option>
          <option value="json">Zenith&apos;s JSON format</option>
        </Select>
      </div>

      <div className="setting-row" style={{ marginTop: "0.75rem" }}>
        <div>
          <strong>Simplify for small models</strong>
          <span className="setting-hint">
            Local models of about 4B or less get a shorter list of tools and a worked example.
          </span>
        </div>
        <button className={`switch ${config?.agent_adapt_to_model !== false ? "switch-on" : ""}`} role="switch"
          aria-checked={config?.agent_adapt_to_model !== false} aria-label="Simplify for small models" disabled={!config?.agent_enabled}
          onClick={async () => setConfig(await api.patchConfig({ agent_adapt_to_model: config?.agent_adapt_to_model === false }))}>
          <span className="switch-thumb" />
        </button>
      </div>

      <div className="setting-row" style={{ marginTop: "0.75rem" }}>
        <div>
          <strong>Repo map</strong>
          <span className="setting-hint">
            Give the agent an outline of the working directory (files and the functions and
            classes in them) so it can find code without exploring first. Uses some context.
          </span>
        </div>
        <button
          className={`switch ${config?.agent_repo_map !== false ? "switch-on" : ""}`}
          onClick={() => toggleRepoMap(config?.agent_repo_map === false)}
          disabled={!config?.agent_enabled}
          role="switch"
          aria-checked={config?.agent_repo_map !== false}
          aria-label="Repo map"
        >
          <span className="switch-thumb" />
        </button>
      </div>

      <div className="setting-row" style={{ marginTop: "0.75rem" }}>
        <div>
          <strong>Commit each change</strong>
          <span className="setting-hint">
            In a git repository, every file edit the agent makes becomes its own commit. On main or
            master it first moves to a new zenith/… branch, so your main branch is never touched.
            Only the edited file goes into each commit; your own changes stay uncommitted.
          </span>
        </div>
        <button
          className={`switch ${config?.agent_git_commits ? "switch-on" : ""}`}
          onClick={() => toggleGitCommits(!config?.agent_git_commits)}
          disabled={!config?.agent_enabled}
          role="switch"
          aria-checked={!!config?.agent_git_commits}
          aria-label="Commit each change"
        >
          <span className="switch-thumb" />
        </button>
      </div>

      <DesktopControl config={config} setConfig={setConfig} />

      <h3 className="settings-section-title" style={{ marginTop: "1.5rem" }}>
        Sandbox
      </h3>
      <p className="settings-section-desc">
        Run the agent's shell commands (bash, checks, background shells) somewhere that sees only
        this conversation's working folder, with no network by default. File tools are confined to
        the same folder. Not needed inside the Docker deployment, which is already isolated.
      </p>
      <div className="setting-row">
        <div>
          <strong>Sandbox</strong>
          <span className="setting-hint">
            {config?.agent_sandbox === "bwrap"
              ? "Bubblewrap: Linux namespaces, starts instantly, no Docker needed. System folders are read-only and the rest of your home is invisible."
              : config?.agent_sandbox === "docker"
              ? "Docker: a throwaway container from the image below. Slower to start; works on any OS with Docker."
              : "Off: commands run as your user with full access to your files."}
          </span>
        </div>
        <Select
          className="settings-input"
          value={config?.agent_sandbox || "off"}
          onChange={async (e) => setConfig(await api.patchConfig({ agent_sandbox: e.target.value }))}
          aria-label="Sandbox"
        >
          <option value="off">Off</option>
          <option value="bwrap">Bubblewrap (Linux, fast)</option>
          <option value="docker">Docker container</option>
        </Select>
      </div>
      {config?.agent_sandbox === "bwrap" && (
        <div className="setting-row">
          <div>
            <strong>Network access</strong>
            <span className="setting-hint">Needed for <code>pip install</code> / <code>npm install</code> inside the sandbox.</span>
          </div>
          <button
            className={`switch ${config?.agent_sandbox_network === "bridge" ? "switch-on" : ""}`}
            onClick={async () =>
              setConfig(await api.patchConfig({ agent_sandbox_network: config?.agent_sandbox_network === "bridge" ? "none" : "bridge" }))
            }
            role="switch"
            aria-checked={config?.agent_sandbox_network === "bridge"}
            aria-label="Sandbox network access"
          >
            <span className="switch-thumb" />
          </button>
        </div>
      )}
      {config?.agent_sandbox === "docker" && (
        <>
          <div className="setting-row">
            <div>
              <strong>Image</strong>
              <span className="setting-hint">Any image with <code>sh</code>; add the tools your project needs.</span>
            </div>
            <input
              className="settings-input"
              defaultValue={config?.agent_sandbox_image || ""}
              aria-label="Sandbox image"
              onBlur={async (e) => {
                const v = e.target.value.trim();
                if (v && v !== config?.agent_sandbox_image) setConfig(await api.patchConfig({ agent_sandbox_image: v }));
              }}
            />
          </div>
          <div className="setting-row">
            <div>
              <strong>Network access</strong>
              <span className="setting-hint">Needed for <code>pip install</code> / <code>npm install</code> inside the sandbox.</span>
            </div>
            <button
              className={`switch ${config?.agent_sandbox_network === "bridge" ? "switch-on" : ""}`}
              onClick={async () =>
                setConfig(await api.patchConfig({ agent_sandbox_network: config?.agent_sandbox_network === "bridge" ? "none" : "bridge" }))
              }
              role="switch"
              aria-checked={config?.agent_sandbox_network === "bridge"}
            >
              <span className="switch-thumb" />
            </button>
          </div>
        </>
      )}

      <h3 className="settings-section-title" style={{ marginTop: "1.5rem" }}>
        MCP servers
      </h3>
      <p className="settings-section-desc">
        Connect external MCP (Model Context Protocol) tool servers — email, calendar,
        Notion, whatever's published — instead of Zenith hand-building each
        integration. Runs as a local subprocess over stdio, same free-by-construction
        posture as everything else here. Their tools appear in agent mode's tool list
        automatically, prefixed <code>mcp__servername__</code>, and go through the same
        approval gate as bash/write_file (external tools are unknown behavior, so
        they're always classified risky).
      </p>

      <McpGallery
        installed={mcpServers}
        onInstalled={refreshMcpServers}
        onPrefill={(name, command, args) => {
          setNewMcpName(name);
          setNewMcpCommand(command);
          setNewMcpArgs(args);
        }}
      />

      <div className="settings-row">
        <input
          className="settings-input"
          placeholder="Name"
          aria-label="MCP server name"
          value={newMcpName}
          onChange={(e) => setNewMcpName(e.target.value)}
          style={{ flex: "0 0 120px" }}
        />
        <input
          className="settings-input"
          placeholder="Command, e.g. npx or /path/to/python"
          aria-label="MCP server command"
          value={newMcpCommand}
          onChange={(e) => setNewMcpCommand(e.target.value)}
        />
        <input
          className="settings-input"
          placeholder="Args (space-separated)"
          aria-label="MCP server args"
          value={newMcpArgs}
          onChange={(e) => setNewMcpArgs(e.target.value)}
        />
        <button className="settings-btn-primary" onClick={addMcpServer}>
          Add
        </button>
      </div>
      {mcpError && <p className="settings-error">{mcpError}</p>}

      <ul className="model-list" style={{ marginTop: "0.75rem" }}>
        {mcpServers.map((s) => (
          <li key={s.id} style={{ flexDirection: "column", alignItems: "stretch", opacity: s.enabled ? 1 : 0.5 }}>
            <div className="settings-row settings-row-space-between">
              <span className="model-name" style={{ flex: 1 }}>
                {s.name}
                <span className="setting-hint" style={{ display: "block", fontFamily: "var(--font-mono)" }}>
                  {s.command} {s.args.join(" ")}
                </span>
                {s.last_check_at && (
                  <span className={s.last_check_ok ? "setting-hint" : "settings-error"} style={{ display: "block", margin: 0 }}>
                    {s.last_check_ok ? `Connected · ${s.tool_count ?? 0} tools` : `Last check failed: ${s.last_error || "error"}`} · {new Date(s.last_check_at * 1000).toLocaleString()}
                  </span>
                )}
              </span>
              <span className="settings-row" style={{ gap: "0.5rem" }}>
                <button className="text-btn" onClick={() => checkMcpTools(s.id)}>
                  {mcpToolsChecking === s.id ? "Checking…" : "Test connection"}
                </button>
                <button className="text-btn" onClick={() => toggleMcpServer(s.id, !s.enabled)}>
                  {s.enabled ? "On" : "Off"}
                </button>
                <button className="icon-btn" onClick={() => removeMcpServer(s.id)} title="Remove" aria-label="Remove server">
                  ×
                </button>
              </span>
            </div>
            {mcpToolsResult[s.id] && (
              <div className="tool-call-body" style={{ padding: "0.5rem 0 0" }}>
                {mcpToolsResult[s.id].error ? (
                  <span className="settings-error">{mcpToolsResult[s.id].error}</span>
                ) : mcpToolsResult[s.id].length === 0 ? (
                  <span className="setting-hint">Connected, but no tools advertised.</span>
                ) : (
                  <ul className="mcp-tools">
                    {mcpToolsResult[s.id].map((t) => (
                      <McpToolRow key={t.name} serverId={s.id} tool={t} />
                    ))}
                  </ul>
                )}
              </div>
            )}
          </li>
        ))}
        {mcpServers.length === 0 && !mcpError && (
          <li className="model-empty">No MCP servers configured.</li>
        )}
      </ul>
    </section>
  );
}


/** One MCP tool: what it does, whether it only reads, and whether the agent
 * may run it without asking. */
function McpToolRow({ serverId, tool, }) {
  const [policy, setPolicy] = useState(tool.policy || "ask");
  const change = async (p) => {
    setPolicy(p);
    try {
      await api.setMcpToolPolicy(serverId, tool.name, p);
    } catch {
      setPolicy(tool.policy || "ask");
    }
  };
  return (
    <li className="mcp-tool">
      <div style={{ flex: 1, minWidth: 0 }}>
        <code>{tool.name}</code>
        {tool.read_only === true && <span className="mb-badge" title="The server says this tool only reads">read-only</span>}
        {tool.destructive === true && <span className="mb-badge mb-badge-warn" title="The server says this tool can delete or overwrite">destructive</span>}
        {tool.description && <span className="setting-hint" style={{ display: "block" }}>{tool.description}</span>}
      </div>
      <Select className="settings-select" style={{ flex: "0 0 150px" }} value={policy} onChange={(e) => change(e.target.value)} aria-label={`Policy for ${tool.name}`}>
        <option value="ask">Ask first</option>
        <option value="auto">Run without asking</option>
        <option value="off">Off (agent can't see it)</option>
      </Select>
    </li>
  );
}
