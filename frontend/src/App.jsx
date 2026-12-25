import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import ZenithMark from "./components/ZenithMark.jsx";
import Sidebar from "./components/Sidebar";
import Composer from "./components/Composer";
import MessageBubble from "./components/MessageBubble";
import CommandPalette from "./components/CommandPalette";
import ToastStack from "./components/ToastStack";
import Icon from "./components/Icon.jsx";
import LockScreen from "./components/LockScreen.jsx";
import VaultScreen from "./components/VaultScreen.jsx";
import AccessGate from "./components/AccessGate.jsx";
import AmbientCanvas from "./components/AmbientCanvas.jsx";
import BootSplash from "./components/BootSplash";
import WakeWordListener from "./components/WakeWordListener.jsx";
import { THEME_ANIMATIONS } from "./lib/ambientAnimations";
import SelectionPopover from "./components/SelectionPopover.jsx";
import { api, authHeaders, GATE_EVENT } from "./lib/api";
import { buildCommands } from "./lib/commands.js";
import ChatHeader from "./components/ChatHeader.jsx";
import DialogHost from "./components/DialogHost.jsx";
import { confirmDialog, promptDialog } from "./lib/dialogs.js";
import { afterDelete, undoDelete } from "./lib/trash.js";
import { announceDeleted, onRestored } from "./lib/uiEvents.js";
import { SpeechQueue } from "./lib/speech";
import { showCompanion } from "./lib/companion.js";

// Overlay panels load on first open instead of with the app: they were ~half
// of the startup bundle and most sessions never open most of them. Each gets
// its own Suspense boundary so loading one never blanks the rest of the UI.
function greeting() {
  const h = new Date().getHours();
  return h < 5 ? "Working late" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

function lazyPanel(loader) {
  const Inner = lazy(loader);
  function LazyPanel(props) {
    return (
      <Suspense fallback={null}>
        <Inner {...props} />
      </Suspense>
    );
  }
  LazyPanel.preload = loader;
  return LazyPanel;
}
const SettingsPanel = lazyPanel(() => import("./components/SettingsPanel"));
const BranchTree = lazyPanel(() => import("./components/BranchTree.jsx"));
const ProjectDialog = lazyPanel(() => import("./components/ProjectDialog.jsx"));
const VoiceOrb = lazyPanel(() => import("./components/VoiceOrb.jsx"));
const DocumentEditor = lazyPanel(() => import("./components/DocumentEditor.jsx"));
const CalendarPanel = lazyPanel(() => import("./components/CalendarPanel.jsx"));
const NotesPanel = lazyPanel(() => import("./components/NotesPanel.jsx"));
const TodoPanel = lazyPanel(() => import("./components/TodoPanel.jsx"));
const ResearchDashboard = lazyPanel(() => import("./components/ResearchDashboard.jsx"));
const WorkflowCanvas = lazyPanel(() => import("./components/WorkflowCanvas.jsx"));
const MemoryBrowser = lazyPanel(() => import("./components/MemoryBrowser.jsx"));
const TasksPanel = lazyPanel(() => import("./components/TasksPanel.jsx"));
const RunReview = lazyPanel(() => import("./components/RunReview.jsx"));
const TrashPanel = lazyPanel(() => import("./components/TrashPanel.jsx"));
const ChatManager = lazyPanel(() => import("./components/ChatManager.jsx"));
const ModelCompare = lazyPanel(() => import("./components/ModelCompare.jsx"));
const NotificationsPanel = lazyPanel(() => import("./components/NotificationsPanel.jsx"));
const TemplateFillDialog = lazyPanel(() => import("./components/TemplateFillDialog.jsx"));
const ShareDialog = lazyPanel(() => import("./components/ShareDialog.jsx"));
const CleanupPanel = lazyPanel(() => import("./components/CleanupPanel.jsx"));
const TodayCard = lazyPanel(() => import("./components/TodayCard.jsx"));
const GetStarted = lazyPanel(() => import("./components/GetStarted.jsx"));
const MailPanel = lazyPanel(() => import("./components/MailPanel.jsx"));
const GroupChatPicker = lazyPanel(() => import("./components/GroupChatPicker.jsx"));
const OnboardingTour = lazyPanel(() => import("./components/OnboardingTour.jsx"));
const WhatsNewPanel = lazyPanel(() => import("./components/WhatsNewPanel.jsx"));
const UsageDashboard = lazyPanel(() => import("./components/UsageDashboard.jsx"));
const HealthPanel = lazyPanel(() => import("./components/HealthPanel.jsx"));
const TracesPanel = lazyPanel(() => import("./components/TracesPanel"));
const WorkspaceDrawer = lazyPanel(() => import("./components/workspace/WorkspaceDrawer.jsx"));
const SnippetsPanel = lazyPanel(() => import("./components/SnippetsPanel.jsx"));
const KnowledgeGraphPanel = lazyPanel(() => import("./components/KnowledgeGraphPanel.jsx"));
const DigestPanel = lazyPanel(() => import("./components/DigestPanel.jsx"));
const RagSourcesPanel = lazyPanel(() => import("./components/RagSourcesPanel.jsx"));
const SettingsHistoryPanel = lazyPanel(() => import("./components/SettingsHistoryPanel.jsx"));
const BatchJobPanel = lazyPanel(() => import("./components/BatchJobPanel.jsx"));
const BackupPanel = lazyPanel(() => import("./components/BackupPanel.jsx"));
const ShortcutsOverlay = lazyPanel(() => import("./components/ShortcutsOverlay.jsx"));
const WorkdirModal = lazyPanel(() => import("./components/WorkdirModal.jsx"));

export default function App() {
  const [locked, setLocked] = useState(false);
  const [lockChecked, setLockChecked] = useState(false);
  const [accessGate, setAccessGate] = useState(null);
  const [conversations, setConversations] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [messages, setMessages] = useState([]);
  // Start collapsed on narrow screens so the off-canvas sidebar doesn't
  // cover the chat on first load (phones); expanded on desktop.
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => typeof window !== "undefined" && window.innerWidth <= 720
  );
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [status, setStatus] = useState("idle"); // idle | thinking | speaking
  // Live generation stats for the status rail — recomputed on every token
  // event while streaming, cleared shortly after a turn finishes.
  const [genStats, setGenStats] = useState(null); // { model, tokPerSec }
  const genStartRef = useRef(0);
  const genTokenCountRef = useRef(0);
  const [voiceReplyEnabled, setVoiceReplyEnabled] = useState(false);
  const [continuousVoice, setContinuousVoice] = useState(false);
  const [autoListenNonce, setAutoListenNonce] = useState(null);
  const [voiceStopNonce, setVoiceStopNonce] = useState(null);
  const [micPhase, setMicPhase] = useState(null);
  const [connectionError, setConnectionError] = useState(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState(null);
  const [theme, setTheme] = useState(
    () => localStorage.getItem("zenith-theme") || "oled-ember"
  );
  const [density, setDensity] = useState(() => localStorage.getItem("zenith-density") || "comfortable");
  const [fontScale, setFontScale] = useState(() => localStorage.getItem("zenith-font-scale") || "1");
  const [highContrast, setHighContrast] = useState(() => localStorage.getItem("zenith-high-contrast") === "1");
  const [reduceMotion, setReduceMotion] = useState(() => localStorage.getItem("zenith-reduce-motion") === "1");
  const [dyslexiaFont, setDyslexiaFont] = useState(() => localStorage.getItem("zenith-dyslexia-font") === "1");
  const [underlineLinks, setUnderlineLinks] = useState(() => localStorage.getItem("zenith-underline-links") === "1");
  const [ambientAnim, setAmbientAnim] = useState(() => localStorage.getItem("zenith-ambient") || "none");
  const [notificationsEnabled, setNotificationsEnabled] = useState(
    () => localStorage.getItem("zenith-notifications") === "1"
  );
  const lastRunPollRef = useRef(Date.now() / 1000);
  const [focusMode, setFocusMode] = useState(false);
  const [agentAvailable, setAgentAvailable] = useState(false);
  const [imageAvailable, setImageAvailable] = useState(false);
  const [councilModels, setCouncilModels] = useState([]);
  const [personas, setPersonas] = useState([]);
  const [branches, setBranches] = useState({});
  const [branchTreeOpen, setBranchTreeOpen] = useState(false);
  const [seedText, setSeedText] = useState(null);
  const [projects, setProjects] = useState([]);
  const [installedModels, setInstalledModels] = useState([]);
  const [openDoc, setOpenDoc] = useState(null);
  const [calendarOpen, setCalendarOpen] = useState(false);
  const [notesOpen, setNotesOpen] = useState(false);
  const [todosOpen, setTodosOpen] = useState(false);
  const [researchOpen, setResearchOpen] = useState(false);
  const [researchPlanFirst, setResearchPlanFirst] = useState(true);
  useEffect(() => {
    const apply = (c) => {
      if (!c) return;
      if ("research_plan_first" in c) setResearchPlanFirst(c.research_plan_first !== false);
      if ("companion_enabled" in c) showCompanion(!!c.companion_enabled).catch(() => {});
    };
    api.getConfig().then(apply).catch(() => {});
    const on = (e) => apply(e.detail);
    window.addEventListener("zenith:config-changed", on);
    return () => window.removeEventListener("zenith:config-changed", on);
  }, []);
  const [workflowsOpen, setWorkflowsOpen] = useState(false);
  const [memoryBrowser, setMemoryBrowser] = useState(null); // null = closed, else { focusId }
  useEffect(() => {
    const onOpen = (e) => { setSettingsOpen(false); setMemoryBrowser({ focusId: e.detail?.focusId ?? null }); };
    window.addEventListener("zenith:open-memory", onOpen);
    return () => window.removeEventListener("zenith:open-memory", onOpen);
  }, []);
  const [tasksPanel, setTasksPanel] = useState(null); // null = closed, else { focusId }
  const [reviewRunId, setReviewRunId] = useState(null);
  const [chatManager, setChatManager] = useState(null); // null = closed, else { show }
  const [compareOpen, setCompareOpen] = useState(false);
  const [notesPanelOpen, setNotesPanelOpen] = useState(false);
  const [cleanupOpen, setCleanupOpen] = useState(false);
  const [mailOpen, setMailOpen] = useState(false);
  const [trashOpen, setTrashOpen] = useState(false);
  useEffect(() => {
    const onOpen = () => { setSettingsOpen(false); setChatManager(null); setTrashOpen(true); };
    window.addEventListener("zenith:open-trash", onOpen);
    return () => window.removeEventListener("zenith:open-trash", onOpen);
  }, []);
  useEffect(() => {
    const onOpen = () => { setSettingsOpen(false); setMailOpen(true); };
    window.addEventListener("zenith:open-mail", onOpen);
    return () => window.removeEventListener("zenith:open-mail", onOpen);
  }, []);
  useEffect(() => {
    const onOpen = () => { setSettingsOpen(false); setMemoryBrowser(null); setCleanupOpen(true); };
    window.addEventListener("zenith:open-cleanup", onOpen);
    return () => window.removeEventListener("zenith:open-cleanup", onOpen);
  }, []);
  useEffect(() => {
    const onOpen = () => { setSettingsOpen(false); setNotesPanelOpen(true); };
    window.addEventListener("zenith:open-notifications", onOpen);
    return () => window.removeEventListener("zenith:open-notifications", onOpen);
  }, []);
  useEffect(() => {
    const onCompare = () => { setSettingsOpen(false); setCompareOpen(true); };
    window.addEventListener("zenith:open-compare", onCompare);
    return () => window.removeEventListener("zenith:open-compare", onCompare);
  }, []);
  useEffect(() => {
    const onChats = (e) => { setSettingsOpen(false); setChatManager({ show: e.detail?.show || "active" }); };
    window.addEventListener("zenith:open-chats", onChats);
    return () => window.removeEventListener("zenith:open-chats", onChats);
  }, []);
  useEffect(() => {
    const onTasks = (e) => { setSettingsOpen(false); setTasksPanel({ focusId: e.detail?.focusId ?? null }); };
    const onReview = (e) => setReviewRunId(e.detail?.runId ?? null);
    window.addEventListener("zenith:open-tasks", onTasks);
    window.addEventListener("zenith:open-run-review", onReview);
    return () => {
      window.removeEventListener("zenith:open-tasks", onTasks);
      window.removeEventListener("zenith:open-run-review", onReview);
    };
  }, []);
  const [codeEditorOpen, setCodeEditorOpen] = useState(false);
  const [workspaceOpenRequest, setWorkspaceOpenRequest] = useState(null);
  useEffect(() => {
    const onOpen = (e) => {
      setCodeEditorOpen(true);
      setWorkspaceOpenRequest({ path: e.detail.path, line: e.detail.line, nonce: Date.now() });
    };
    window.addEventListener("zenith:open-in-workspace", onOpen);
    return () => window.removeEventListener("zenith:open-in-workspace", onOpen);
  }, []);
  const [workspaceWide, setWorkspaceWide] = useState(false);
  const [codeAfterFolder, setCodeAfterFolder] = useState(false);
  const [snippetsOpen, setSnippetsOpen] = useState(false);
  const [graphOpen, setGraphOpen] = useState(false);
  const [digestOpen, setDigestOpen] = useState(false);
  const [quickActions, setQuickActions] = useState([]);
  const [contextWindow, setContextWindow] = useState(8192);
  const [maxContextMessages, setMaxContextMessages] = useState(24);
  const [onboardingOpen, setOnboardingOpen] = useState(
    () => !localStorage.getItem("zenith-onboarded")
  );
  const [whatsNewOpen, setWhatsNewOpen] = useState(false);
  const [usageOpen, setUsageOpen] = useState(false);
  const [healthOpen, setHealthOpen] = useState(false);
  const [tracesOpen, setTracesOpen] = useState(false);
  const [workdirModalOpen, setWorkdirModalOpen] = useState(false);
  const [runFlags, setRunFlags] = useState({ agentMode: "manual", sandbox: false });
  // Warm the panels people open most once the app is idle, so first open is
  // instant without putting them back in the startup bundle.
  useEffect(() => {
    const warm = () => [SettingsPanel, HealthPanel, TracesPanel, DocumentEditor].forEach((p) => p.preload());
    const id = window.requestIdleCallback ? window.requestIdleCallback(warm, { timeout: 4000 }) : setTimeout(warm, 2000);
    return () => (window.cancelIdleCallback ? window.cancelIdleCallback(id) : clearTimeout(id));
  }, []);

  const announcedMemories = useRef(new Set());

  // E3: OLED night dim — text eases off at night (22:00–07:00) when enabled.
  useEffect(() => {
    const apply = () => {
      let on = false;
      try {
        on = localStorage.getItem("zenith-night-dim") === "1";
      } catch {
        /* storage blocked */
      }
      const h = new Date().getHours();
      document.documentElement.toggleAttribute("data-night", on && (h >= 22 || h < 7));
    };
    apply();
    const id = setInterval(apply, 5 * 60 * 1000);
    window.addEventListener("zenith:night-dim", apply);
    return () => {
      clearInterval(id);
      window.removeEventListener("zenith:night-dim", apply);
    };
  }, []);

  const [booting, setBooting] = useState(() => {
    try {
      return !sessionStorage.getItem("zenith-booted");
    } catch {
      return false;
    }
  });
  const finishBoot = useCallback(() => {
    try {
      sessionStorage.setItem("zenith-booted", "1");
    } catch {
      /* storage blocked: splash shows again next load, harmless */
    }
    setBooting(false);
  }, []);
  const [ragSourcesOpen, setRagSourcesOpen] = useState(false);
  const [backupOpen, setBackupOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [settingsHistoryOpen, setSettingsHistoryOpen] = useState(false);
  const [batchJobOpen, setBatchJobOpen] = useState(false);
  const [wakeWordEnabled, setWakeWordEnabled] = useState(false);
  const [wakeWordPhrase, setWakeWordPhrase] = useState("hey zenith");
  const dismissOnboarding = () => {
    localStorage.setItem("zenith-onboarded", "1");
    setOnboardingOpen(false);
  };
  const [groupPersonaIds, setGroupPersonaIds] = useState([]);
  const [groupPickerOpen, setGroupPickerOpen] = useState(false);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [settingsInitialSection, setSettingsInitialSection] = useState("appearance");
  const [toasts, setToasts] = useState([]);

  const showToast = (message, type = "info", duration, action) => {
    const id = `toast-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    setToasts((t) => [...t, { id, message, type, duration, action }]);
  };

  // Memories are extracted in the background after a reply; look for new ones
  // a little later and offer an Undo, so remembering is never silent.
  const announceNewMemories = (sinceSeconds) => {
    for (const delay of [5000, 15000]) {
      setTimeout(async () => {
        try {
          const fresh = await api.listMemories(sinceSeconds);
          for (const m of fresh) {
            if (announcedMemories.current.has(m.id)) continue;
            announcedMemories.current.add(m.id);
            showToast(`Remembered: ${m.content}`, "success", 9000, {
              label: "Undo",
              onClick: () => api.deleteMemory(m.id).catch(() => {}),
            });
          }
        } catch {
          /* best-effort */
        }
      }, delay);
    }
  };
  useEffect(() => {
    const onDeleted = (e) => {
      const { message, trashIds } = e.detail;
      showToast(message, "success", trashIds.length ? 9000 : undefined, trashIds.length ? {
        label: "Undo",
        onClick: () => undoDelete(trashIds).catch((err) => showToast(err.message || "Couldn't restore it", "error")),
      } : undefined);
    };
    window.addEventListener("zenith:deleted", onDeleted);
    return () => window.removeEventListener("zenith:deleted", onDeleted);
  }, []);
  const dismissToast = (id) => setToasts((t) => t.filter((x) => x.id !== id));

  // Fire a desktop notification if the user has opted in and granted browser
  // permission. `onlyWhenHidden` limits noise for in-app completions (a turn
  // finishing) — background scheduled runs notify regardless of focus.
  const notify = (title, body, { onlyWhenHidden = false } = {}) => {
    if (!notificationsEnabled) return;
    if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
    if (onlyWhenHidden && !document.hidden) return;
    try {
      new Notification(title, { body, tag: "zenith", icon: "/favicon.ico" });
    } catch {
      /* some browsers throw if constructed outside a user gesture — ignore */
    }
  };

  const enableNotifications = async (on) => {
    if (on && typeof Notification !== "undefined" && Notification.permission !== "granted") {
      const perm = await Notification.requestPermission();
      if (perm !== "granted") {
        showToast("Notifications weren't allowed by the browser.", "error");
        return;
      }
    }
    setNotificationsEnabled(on);
    localStorage.setItem("zenith-notifications", on ? "1" : "0");
  };
  const scrollRef = useRef(null);
  const audioRef = useRef(null);
  const abortRef = useRef(null);
  const titleTimerRef = useRef(null);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("zenith-theme", theme);
    // An animation picked under a previous theme might not fit this one
    // (e.g. Stars under Zen Minimal) — drop back to none rather than
    // showing something that doesn't belong.
    const allowed = THEME_ANIMATIONS[theme] || [];
    setAmbientAnim((a) => (allowed.includes(a) ? a : "none"));
  }, [theme]);

  useEffect(() => {
    document.documentElement.setAttribute("data-density", density);
    localStorage.setItem("zenith-density", density);
  }, [density]);

  useEffect(() => {
    document.documentElement.style.setProperty("--font-scale", fontScale);
    localStorage.setItem("zenith-font-scale", fontScale);
  }, [fontScale]);

  useEffect(() => {
    document.documentElement.toggleAttribute("data-high-contrast", highContrast);
    localStorage.setItem("zenith-high-contrast", highContrast ? "1" : "0");
  }, [highContrast]);

  useEffect(() => {
    document.documentElement.toggleAttribute("data-reduce-motion", reduceMotion);
    localStorage.setItem("zenith-reduce-motion", reduceMotion ? "1" : "0");
  }, [reduceMotion]);

  useEffect(() => {
    document.documentElement.toggleAttribute("data-dyslexia-font", dyslexiaFont);
    localStorage.setItem("zenith-dyslexia-font", dyslexiaFont ? "1" : "0");
  }, [dyslexiaFont]);

  useEffect(() => {
    document.documentElement.toggleAttribute("data-underline-links", underlineLinks);
    localStorage.setItem("zenith-underline-links", underlineLinks ? "1" : "0");
  }, [underlineLinks]);

  useEffect(() => {
    localStorage.setItem("zenith-ambient", ambientAnim);
  }, [ambientAnim]);

  // One poller for everything that can notify (schedules, background tasks,
  // digests, urgent mail…). The backend keeps the history and decides
  // which items may pop up (muted types and quiet hours don't); the bell in
  // the header shows the unread count either way.
  const [unreadNotes, setUnreadNotes] = useState(0);
  useEffect(() => {
    lastRunPollRef.current = Date.now() / 1000;
    const tick = async () => {
      try {
        const r = await api.listNotifications({ since: lastRunPollRef.current });
        setUnreadNotes(r.unread);
        if (r.items.length) {
          lastRunPollRef.current = Math.max(...r.items.map((n) => n.created_at));
          for (const n of r.items) if (n.desktop) notify(n.title, n.body || "");
        }
      } catch {
        /* transient; try again next tick */
      }
    };
    tick();
    const id = setInterval(tick, 15000);
    const onRead = () => setUnreadNotes(0);
    window.addEventListener("zenith:notifications-read", onRead);
    return () => { clearInterval(id); window.removeEventListener("zenith:notifications-read", onRead); };
  // oxlint-disable-next-line react-hooks/exhaustive-deps -- notify is recreated every render; restarting the poller on each render would reset its cursor
  }, [notificationsEnabled]);

  useEffect(() => {
    api.getConfig().then((c) => {
      setAgentAvailable(!!c.agent_enabled);
      setCouncilModels(c.council_models || []);
      setContextWindow(c.default_context_window || 8192);
      setMaxContextMessages(c.max_context_messages || 24);
      setWakeWordEnabled(!!c.wake_word_enabled);
      setWakeWordPhrase(c.wake_word_phrase || "hey zenith");
      setRunFlags({ agentMode: c.agent_mode || "manual", sandbox: c.agent_sandbox === "docker" });
    }).catch(() => {});
    api.listPersonas().then(setPersonas).catch(() => {});
    api.listQuickActions().then(setQuickActions).catch(() => {});
  }, []);

  const handlePersonaChange = async (personaId) => {
    if (!activeId) return;
    setConversations((cs) =>
      cs.map((c) => (c.id === activeId ? { ...c, persona_id: personaId } : c))
    );
    try {
      await api.setConversationPersona(activeId, personaId);
    } catch {
      /* best-effort — a failed persona switch isn't worth blocking on */
    }
  };

  const handleSetWorkdir = () => {
    if (!activeId) return;
    setWorkdirModalOpen(true);
  };

  const recentWorkdirs = useMemo(() => {
    const set = new Set();
    for (const c of conversations) {
      if (c.workdir) set.add(c.workdir);
    }
    for (const p of projects) {
      if (p.workdir) set.add(p.workdir);
    }
    return Array.from(set);
  }, [conversations, projects]);

  const handleExtractProject = async () => {
    if (!activeId) return;
    try {
      const result = await api.extractProject(activeId);
      setConversations((cs) =>
        cs.map((c) => (c.id === activeId ? { ...c, workdir: result.workdir } : c))
      );
      showToast(`Extracted ${result.files.length} file${result.files.length === 1 ? "" : "s"} to ${result.workdir}`, "success");
      setCodeEditorOpen(true);
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  // Sharing opens a dialog that redacts and snapshots (ShareDialog.jsx).
  const [shareOpen, setShareOpen] = useState(false);
  const handleShare = () => { if (activeId) setShareOpen(true); };

  const [editingProject, setEditingProject] = useState(null);
  const handleSetProjectAgentMode = (project) => setEditingProject(project);

  const handleTogglePin = async (c) => {
    try {
      await api.setConversationPinned(c.id, !c.pinned);
      setConversations((cs) => cs.map((x) => (x.id === c.id ? { ...x, pinned: !c.pinned } : x)));
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  const handleEditTags = async (c) => {
    const input = await promptDialog({ title: "Tags", message: "Separate tags with commas. Leave empty to remove all tags.", defaultValue: (c.tags || []).join(", "), placeholder: "work, ideas", confirmLabel: "Save", allowEmpty: true });
    if (input === null) return;
    const tags = input.split(",").map((t) => t.trim()).filter(Boolean);
    try {
      await api.setConversationTags(c.id, tags);
      setConversations((cs) => cs.map((x) => (x.id === c.id ? { ...x, tags } : x)));
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  const refreshConversations = async () => {
    try {
      const list = await api.listConversations();
      setConversations(list);
    } catch (err) {
      setConnectionError(err.message);
    }
  };

  const refreshProjects = () => {
    api.listProjects().then(setProjects).catch(() => {});
  };

  const handleCreateProject = async () => {
    const name = await promptDialog({ title: "New project", message: "Projects group chats that share a folder, persona and instructions.", placeholder: "Project name", confirmLabel: "Create" });
    if (!name || !name.trim()) return;
    try {
      await api.createProject(name.trim());
      refreshProjects();
      showToast(`Project "${name.trim()}" created.`, "success");
    } catch (err) {
      showToast(err.message || "Couldn't create project", "error");
    }
  };

  // Passcode lock: on load, ask the backend whether a lock is set. If it is
  // and we don't already hold a valid unlock token this tab session, show
  // the lock screen before anything else loads.
  useEffect(() => {
    refreshProjects();
    const loadModels = (attempt = 0) => {
      api
        .listModels()
        .then((ms) => setInstalledModels(ms.map((m) => m.name)))
        .catch(() => {
          if (attempt < 6) setTimeout(() => loadModels(attempt + 1), 700);
        });
    };
    loadModels();
  }, []);

  useEffect(() => {
    api.imageStatus().then(({ configured }) => setImageAvailable(configured)).catch(() => {});
  }, []);

  useEffect(() => {
    const onGate = (e) => setAccessGate(e.detail);
    window.addEventListener(GATE_EVENT, onGate);
    return () => window.removeEventListener(GATE_EVENT, onGate);
  }, []);

  useEffect(() => {
    api
      .lockStatus()
      .then(({ enabled, auto_lock_minutes }) => {
        setLocked(enabled && !sessionStorage.getItem("zenith-unlock"));
        setAutoLockMinutes(enabled ? auto_lock_minutes || 0 : 0);
        setLockChecked(true);
      })
      .catch(() => setLockChecked(true));
  }, []);

  // Auto-lock after N idle minutes (Settings → Data → Passcode lock).
  const [autoLockMinutes, setAutoLockMinutes] = useState(0);
  useEffect(() => {
    if (!autoLockMinutes || locked) return;
    let last = Date.now();
    const bump = () => { last = Date.now(); };
    const evs = ["pointerdown", "keydown", "wheel", "touchstart"];
    evs.forEach((e) => window.addEventListener(e, bump, { passive: true }));
    const t = setInterval(() => {
      if (Date.now() - last > autoLockMinutes * 60_000) {
        try { sessionStorage.removeItem("zenith-unlock"); } catch { /* ignore */ }
        setLocked(true);
      }
    }, 15_000);
    return () => { clearInterval(t); evs.forEach((e) => window.removeEventListener(e, bump)); };
  }, [autoLockMinutes, locked]);

  const [retryAttempt, setRetryAttempt] = useState(0);
  const [manualRetryNonce, setManualRetryNonce] = useState(0);
  const [isOffline, setIsOffline] = useState(
    () => typeof navigator !== "undefined" && navigator.onLine === false
  );

  // Browser-level connectivity (Wi-Fi/LAN down) is a different failure mode
  // than "backend unreachable" below — surface both distinctly rather than
  // one generic error, since the fix differs (reconnect network vs. check
  // Ollama/Docker).
  useEffect(() => {
    const goOnline = () => {
      setIsOffline(false);
      showToast("Back online.", "success");
      setManualRetryNonce((n) => n + 1); // immediately retry the backend connection
    };
    const goOffline = () => {
      setIsOffline(true);
      showToast("You're offline — check your network connection.", "error");
    };
    window.addEventListener("online", goOnline);
    window.addEventListener("offline", goOffline);
    return () => {
      window.removeEventListener("online", goOnline);
      window.removeEventListener("offline", goOffline);
    };
  }, []);

  const creatingChat = useRef(false); // a "New chat" click is waiting for the backend
  useEffect(() => {
    // The bundled backend can take a while to boot on a first launch or a
    // slower machine. Retry with a capped backoff for as long as this window
    // is open, so a late sidecar startup never leaves the app disconnected.
    let cancelled = false;
    const loadWithRetry = async (attempt = 0) => {
      setRetryAttempt(attempt);
      try {
        const list = await api.listConversations();
        if (cancelled) return;
        if (list.length > 0) {
          setConversations(list);
          selectConversation(list[0].id);
        } else {
          const conv = await api.createConversation();
          if (cancelled) return;
          // You may have started a chat yourself meanwhile: keep it open.
          setConversations((cs) => (cs.some((c) => c.id === conv.id) ? cs : [...cs, conv]));
          setActiveId((current) => current ?? (creatingChat.current ? null : conv.id));
        }
        setConnectionError(null);
        setRetryAttempt(0);
      } catch (err) {
        if (cancelled) return;
        if (attempt >= 6) setConnectionError(err.message);
        setTimeout(() => loadWithRetry(attempt + 1), Math.min(700 * 2 ** attempt, 8000));
      }
    };
    loadWithRetry();
    return () => {
      cancelled = true;
    };
  }, [manualRetryNonce]);

  const [isNearBottom, setIsNearBottom] = useState(true);

  useEffect(() => {
    // Don't yank the view back down if the user has deliberately
    // scrolled up to (re)read something while a reply keeps streaming in.
    if (isNearBottom) {
      scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
    }
  // oxlint-disable-next-line react-hooks/exhaustive-deps -- auto-scroll on new content only; scrolling when isNearBottom flips would fight the user
  }, [messages]);

  const handleChatScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    setIsNearBottom(distanceFromBottom < 120);
  };

  const scrollToBottom = () => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
    setIsNearBottom(true);
  };

  // Keyboard shortcuts (Tier 6 #6) — skip when typing in inputs
  useEffect(() => {
    const handler = (e) => {
      const tag = e.target.tagName;
      const isInput = tag === "INPUT" || tag === "TEXTAREA" || e.target.isContentEditable;
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        setCommandPaletteOpen((v) => !v);
      } else if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        e.preventDefault();
        // Send is handled in Composer; this is a no-op placeholder for focus.
      } else if ((e.metaKey || e.ctrlKey) && e.key === ".") {
        e.preventDefault();
        setFocusMode((v) => !v);
      } else if (e.key === "?" && !isInput) {
        e.preventDefault();
        setShortcutsOpen((v) => !v);
      } else if (e.key === "Escape") {
        if (shortcutsOpen) {
          setShortcutsOpen(false);
          return;
        }
        if (commandPaletteOpen) {
          setCommandPaletteOpen(false);
          return;
        }
        if (focusMode) {
          setFocusMode(false);
          return;
        }
        if (isInput) return; // let inputs handle Escape themselves (blur, etc.)
        setSettingsOpen(false);
        setSearchResults(null);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [commandPaletteOpen, focusMode, shortcutsOpen]);

  const refreshBranches = async (id) => {
    try {
      setBranches(await api.listBranches(id));
    } catch {
      /* branch switcher is a nice-to-have — a failed fetch just hides it */
    }
  };

  const selectConversation = async (id) => {
    setActiveId(id);
    setSearchResults(null);
    if (window.innerWidth <= 720) setSidebarCollapsed(true); // close off-canvas sidebar on mobile
    const [msgs, fbMap] = await Promise.all([api.getMessages(id), api.conversationFeedback(id).catch(() => ({}))]);
    setMessages(msgs.map((m) => (fbMap[m.id] ? { ...m, feedback: fbMap[m.id] } : m)));
    refreshBranches(id);
    api.getGroupPersonas(id).then((r) => setGroupPersonaIds(r.persona_ids || [])).catch(() => setGroupPersonaIds([]));
  };
  useEffect(() => {
    const on = (e) => e.detail?.id && selectConversation(e.detail.id);
    window.addEventListener("zenith:open-conversation", on);
    return () => window.removeEventListener("zenith:open-conversation", on);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // Something came back from the trash: show it where it was.
  const shownChat = useRef(null);
  shownChat.current = activeId;
  useEffect(() => onRestored(["chat", "messages"], ({ conversationIds }) => {
    api.listConversations().then(setConversations).catch(() => {});
    if (conversationIds.includes(shownChat.current)) selectConversation(shownChat.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), []);


  const handleSwitchBranch = async (messageId) => {
    if (!activeId) return;
    try {
      const result = await api.activateBranch(activeId, messageId);
      setMessages(result.messages);
      refreshBranches(activeId);
    } catch {
      /* best-effort */
    }
  };

  const handleDeleteMessage = async (message) => {
    if (!(await confirmDialog({ title: "Delete this message?", message: `It and every message after it in this branch are deleted. ${await afterDelete("")}`, confirmLabel: "Delete", danger: true }))) return;
    // A not-yet-persisted (optimistic) message only exists in local state.
    if (!message.id || String(message.id).startsWith("local")) {
      setMessages((m) => m.filter((x) => x.id !== message.id));
      return;
    }
    try {
      const result = await api.deleteMessage(activeId, message.id);
      setMessages(result.messages);
      refreshBranches(activeId);
      announceDeleted(`Deleted ${result.deleted} message${result.deleted === 1 ? "" : "s"}.`, result.trash_id);
    } catch (err) {
      showToast(err.message || "Delete failed", "error");
    }
  };

  const handleCreate = async (projectId = null) => {
    // Leave the old chat at once. The composer waits for the new one, so a
    // quick message can't go to the previous chat or be cleared away when
    // the new chat arrives.
    const previous = activeId;
    creatingChat.current = true;
    setActiveId(null);
    setMessages([]);
    let conv;
    try {
      conv = await api.createConversation("New chat", projectId);
    } catch (err) {
      showToast(err.message || "Couldn't start a new chat.", "error");
      if (previous) selectConversation(previous);
      return;
    } finally {
      creatingChat.current = false;
    }
    setConversations((c) => [conv, ...c]);
    setActiveId(conv.id);
    if (window.innerWidth <= 720) setSidebarCollapsed(true); // phones: drawer closes after choosing
  };

  // "Code": the editor-first view. Uses this chat's folder, or asks for one
  // (in a fresh chat if this one already has messages), then opens the
  // workspace wide with the file tree and editor.
  const handleOpenCode = async () => {
    const conv = conversations.find((c) => c.id === activeId);
    if (conv?.workdir) {
      setWorkspaceWide(true);
      setCodeEditorOpen(true);
      return;
    }
    if (!activeId || messages.length > 0) {
      const created = await api.createConversation("Code");
      setConversations((c) => [created, ...c]);
      setActiveId(created.id);
      setMessages([]);
    }
    setCodeAfterFolder(true);
    setWorkdirModalOpen(true);
  };

  const handleDelete = async (id) => {
    // Tier 6 #16 — confirm before destroying history.
    if (!(await confirmDialog({ title: "Delete this chat?", message: await afterDelete("its messages and attachments", true), confirmLabel: "Delete", danger: true }))) return;
    const gone = await api.deleteConversation(id);
    announceDeleted("Chat deleted.", gone.trash_id);
    const remaining = conversations.filter((c) => c.id !== id);
    setConversations(remaining);
    if (id === activeId) {
      if (remaining.length > 0) selectConversation(remaining[0].id);
      else handleCreate();
    }
  };

  const speechRef = useRef(null);
  const stopSpeaking = () => {
    speechRef.current?.stop();
    speechRef.current = null;
    audioRef.current?.pause();
  };
  // Reads a reply aloud sentence by sentence while it's still being written.
  const startSpeaking = () => {
    if (!audioRef.current) return null;
    stopSpeaking();
    const queue = new SpeechQueue(
      audioRef.current,
      async (sentence) => {
        const res = await fetch(api.speakUrl(), {
          method: "POST",
          headers: { "Content-Type": "application/json", ...authHeaders() },
          body: JSON.stringify({ text: sentence }),
        });
        return res.ok ? URL.createObjectURL(await res.blob()) : null;
      },
      {
        start: () => setStatus("speaking"),
        done: () => {
          setStatus("idle");
          // Continuous mode: hand the mic back the instant the reply finishes
          // speaking, so the conversation keeps flowing hands-free.
          if (continuousVoice) setAutoListenNonce(Date.now());
        },
      }
    );
    speechRef.current = queue;
    return queue;
  };

  const handleStop = () => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    stopSpeaking();
    setStatus("idle");
    setMessages((m) =>
      m.map((msg) => (msg.streaming ? { ...msg, streaming: false, interrupted: true } : msg))
    );
  };

  const setToolCallStatus = (toolCallId, status) => {
    setMessages((m) =>
      m.map((msg) => ({
        ...msg,
        toolCalls: (msg.toolCalls || []).map((tc) =>
          tc.id === toolCallId ? { ...tc, status } : tc
        ),
      }))
    );
  };

  const handleApproveTool = async (toolCallId, rejectedHunks = null) => {
    setToolCallStatus(toolCallId, "approving");
    try {
      await api.approveToolCall(toolCallId, rejectedHunks);
    } catch {
      setToolCallStatus(toolCallId, "pending");
    }
  };

  const handleDenyTool = async (toolCallId) => {
    setToolCallStatus(toolCallId, "denied");
    try {
      await api.denyToolCall(toolCallId);
    } catch {
      /* the tool_denied SSE event, or the approval timeout, will settle it */
    }
  };

  const handleRevertTool = async (toolCallId) => {
    try {
      const { message } = await api.revertToolCall(toolCallId);
      setToolCallStatus(toolCallId, "reverted");
      showToast(message, "success");
    } catch (err) {
      showToast(err.message || "Revert failed", "error");
    }
  };

  // Plan-first mode reuses the same approve/deny endpoints (the backend
  // awaits approval on the plan id exactly like a tool-call id). The
  // plan_approved/plan_rejected SSE events settle the card's status.
  const handlePlanDecision = async (planId, approved) => {
    try {
      await (approved ? api.approveToolCall(planId) : api.denyToolCall(planId));
    } catch {
      /* the plan_approved/plan_rejected SSE event or timeout will settle it */
    }
  };

  // Terminal-style keys while a turn is live: y / n settle the waiting tool
  // call or plan, Esc stops the reply (the spinner promises it). Ignored
  // while typing or with modifiers, and when overlays own the keyboard.
  const liveKeys = useRef({});
  liveKeys.current = { messages, handleApproveTool, handleDenyTool, handlePlanDecision, handleStop,
    overlayOpen: commandPaletteOpen || shortcutsOpen || settingsOpen };
  useEffect(() => {
    const onKey = (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return;
      const t = e.target;
      if (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable) return;
      const k = liveKeys.current;
      if (k.overlayOpen) return;
      const live = [...k.messages].reverse().find((m) => m.streaming);
      if (!live) return;
      if (e.key === "Escape") {
        e.preventDefault();
        k.handleStop();
        return;
      }
      if (e.key !== "y" && e.key !== "n") return;
      const approve = e.key === "y";
      const call = (live.toolCalls || []).find((tc) => tc.status === "pending");
      if (call) {
        e.preventDefault();
        (approve ? k.handleApproveTool : k.handleDenyTool)(call.id);
      } else if (live.plan?.status === "pending") {
        e.preventDefault();
        k.handlePlanDecision(live.plan.id, approve);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);


  const maybeGenerateTitle = (convId, firstUserText) => {
    // Tier 6 #4 — auto-title after first user message.
    if (titleTimerRef.current) clearTimeout(titleTimerRef.current);
    titleTimerRef.current = setTimeout(async () => {
      try {
        const { title } = await api.setTitle(convId, firstUserText);
        if (title) {
          setConversations((cs) => cs.map((c) => (c.id === convId ? { ...c, title } : c)));
          showToast(`Renamed to "${title}"`, "success");
        }
      } catch {
        /* title is best-effort */
      }
    }, 1200);
  };

  const handleCouncilSend = async (text, attachmentIds, modelsOverride = null) => {
    const models = modelsOverride && modelsOverride.length >= 2 ? modelsOverride : councilModels;
    if (!activeId || models.length < 2) return;
    const userMsg = { id: `local-${Date.now()}`, role: "user", content: text, attachments: [] };
    const assistantMsg = {
      id: `local-assistant-${Date.now()}`,
      role: "assistant",
      content: `Asking ${models.length} models…`,
      streaming: true,
      model: null,
      route_role: "council",
      councilMembers: Object.fromEntries(models.map((m) => [m, "running"])),
      conversationId: activeId,
    };
    setMessages((m) => [...m, userMsg, assistantMsg]);
    setStatus("thinking");
    setConnectionError(null);

    if (abortRef.current) abortRef.current.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    const progress = {}; // model -> chars streamed so far
    const renderProgress = () =>
      models.map((m) => `${m}: ${progress[m] || 0} chars`).join(" · ");

    await api.streamCouncil(
      { conversationId: activeId, message: text, attachmentIds, models },
      (event) => {
        if (event.type === "council_token") {
          progress[event.model] = (progress[event.model] || 0) + event.text.length;
          setMessages((m) =>
            m.map((msg) => (msg.id === assistantMsg.id ? { ...msg, content: renderProgress() } : msg))
          );
        } else if (event.type === "council_error" || event.type === "council_done") {
          if (event.type === "council_error") progress[event.model] = `${event.message}`;
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id
                ? { ...msg, content: renderProgress(), councilMembers: { ...msg.councilMembers, [event.model]: event.type === "council_error" ? "stopped" : "done" } }
                : msg
            )
          );
        } else if (event.type === "error") {
          setConnectionError(event.message);
          setStatus("idle");
        }
      },
      controller.signal
    );
    if (abortRef.current === controller) abortRef.current = null;

    try {
      setMessages(await api.getMessages(activeId));
      refreshBranches(activeId);
    } catch {
      /* best-effort reconciliation */
    }
    setStatus("idle");
  };

  const handleImageSend = async (text) => {
    if (!activeId || !text.trim()) return;
    const userMsg = { id: `local-${Date.now()}`, role: "user", content: text, attachments: [] };
    const assistantMsg = {
      id: `local-assistant-${Date.now()}`,
      role: "assistant",
      content: "",
      streaming: true,
      model: null,
      route_role: "vision",
    };
    setMessages((m) => [...m, userMsg, assistantMsg]);
    setStatus("thinking");
    try {
      const { images } = await api.generateImage(text);
      const urls = (images || []).map((b64) =>
        b64.startsWith("data:") ? b64 : `data:image/png;base64,${b64}`
      );
      setMessages((m) =>
        m.map((msg) =>
          msg.id === assistantMsg.id
            ? { ...msg, streaming: false, content: `*${text}*`, generatedImages: urls }
            : msg
        )
      );
    } catch (err) {
      setMessages((m) =>
        m.map((msg) =>
          msg.id === assistantMsg.id
            ? { ...msg, streaming: false, interrupted: true, interrupted_reason: err.message || "Image generation failed" }
            : msg
        )
      );
    } finally {
      setStatus("idle");
    }
  };

  const handleGroupSend = async (text) => {
    if (!activeId || !text.trim()) return;
    const userMsg = { id: `local-user-${Date.now()}`, role: "user", content: text };
    setMessages((m) => [...m, userMsg]);
    setStatus("thinking");
    const bySpeaker = {};
    await api.streamGroupChat(activeId, text, (ev) => {
      if (ev.type === "speaker_start") {
        const persona = personas.find((p) => p.id === ev.persona_id);
        const localId = `local-group-${ev.persona_id}-${Date.now()}`;
        bySpeaker[ev.persona_id] = localId;
        setMessages((m) => [
          ...m,
          {
            id: localId, role: "assistant", content: "", streaming: true,
            speaker_persona_id: ev.persona_id,
            speakerName: persona?.name || "Bot",
            speakerIcon: persona?.icon || "",
          },
        ]);
      } else if (ev.type === "token") {
        const localId = bySpeaker[ev.persona_id];
        if (!localId) return;
        setMessages((m) => m.map((msg) => (msg.id === localId ? { ...msg, content: msg.content + ev.text } : msg)));
      } else if (ev.type === "speaker_done") {
        const localId = bySpeaker[ev.persona_id];
        if (!localId) return;
        setMessages((m) => m.map((msg) => (msg.id === localId ? { ...msg, id: ev.message_id, content: ev.text, streaming: false } : msg)));
      } else if (ev.type === "error") {
        showToast(ev.message, "error");
      } else if (ev.type === "done") {
        setStatus("idle");
        selectConversation(activeId); // reconcile with persisted state
      }
    });
    setStatus("idle");
  };

  const handleSend = async (
    text,
    attachmentIds,
    editContext = null,
    webSearch = false,
    agentMode = false,
    deepResearch = false,
    regenerateOf = null,
    councilMode = false,
    imageMode = false,
    modelOverride = null,
    compareModels = null
  ) => {
    if (!activeId) return;
    if (councilMode) return handleCouncilSend(text, attachmentIds, compareModels);
    if (imageMode) return handleImageSend(text);
    if (groupPersonaIds.length >= 2) return handleGroupSend(text);
    const editOf = editContext?.messageId || null;
    let researchPlan = null;
    if (deepResearch && !regenerateOf && researchPlanFirst) {
      const draft = await api.draftResearchPlan(text).catch(() => null);
      if (draft?.steps?.length) {
        const edited = await promptDialog({
          title: "Research plan",
          message: "Zenith will cover these, in order. Edit, add or remove lines, then start.",
          defaultValue: draft.steps.join("\n"),
          multiline: true,
          confirmLabel: "Start research",
        });
        if (edited == null) return;
        researchPlan = edited.split("\n").map((l) => l.trim()).filter(Boolean).slice(0, 12);
      }
    }

    let assistantMsg;
    if (regenerateOf) {
      // No new user bubble — replace the target assistant reply in place.
      assistantMsg = {
        id: `local-assistant-${Date.now()}`,
        role: "assistant",
        content: "",
        streaming: true,
        model: null,
        route_role: null,
      };
      setMessages((m) => m.map((msg) => (msg.id === regenerateOf ? assistantMsg : msg)));
    } else {
      const userMsg = { id: `local-${Date.now()}`, role: "user", content: text, attachments: [] };
      assistantMsg = {
        id: `local-assistant-${Date.now()}`,
        role: "assistant",
        content: "",
        streaming: true,
        model: null,
        route_role: null,
      };
      if (editOf) {
        // Optimistically drop the edited message + everything after it;
        // the post-stream refetch below reconciles with server truth
        // (branch structure, real ids) either way.
        const idx = messages.findIndex((m) => m.id === editOf);
        const base = idx >= 0 ? messages.slice(0, idx) : messages;
        setMessages([...base, userMsg, assistantMsg]);
      } else {
        setMessages((m) => [...m, userMsg, assistantMsg]);
      }
    }
    setStatus("thinking");
    setConnectionError(null);

    // Cancel any in-flight stream before starting a new one (Tier 1 #7).
    if (abortRef.current) abortRef.current.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    // Auto-title on first user message of a fresh conversation.
    const conv = conversations.find((c) => c.id === activeId);
    if (!regenerateOf && conv && (conv.title === "New chat" || !conv.title)) {
      maybeGenerateTitle(activeId, text);
    }

    const turnStartedAt = Date.now() / 1000 - 1;
    setIsNearBottom(true); // your own message always brings the view down
    let fullText = "";
    let thinkingText = "";
    let thinkingStartedAt = 0;
    let thoughtFor = 0;
    let flushScheduled = false;
    const flushText = () => {
      flushScheduled = false;
      const text = fullText;
      setMessages((m) =>
        m.map((msg) =>
          msg.id === assistantMsg.id ? { ...msg, content: text, ...(thoughtFor ? { thoughtMs: thoughtFor } : {}) } : msg
        )
      );
    };
    const speech = voiceReplyEnabled ? startSpeaking() : null;
    await api.streamChat(
      { conversationId: activeId, message: text, attachmentIds, webSearch, agentMode, deepResearch, researchPlan, editOf, regenerateOf, modelOverride },
      (event) => {
        if (event.type === "route") {
          genStartRef.current = Date.now();
          genTokenCountRef.current = 0;
          setGenStats({ model: event.model, tokPerSec: 0 });
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id
                ? {
                    ...msg,
                    model: event.model,
                    route_role: event.role,
                    route_reason: event.reason,
                    confidence: event.confidence,
                  }
                : msg
            )
          );
        } else if (event.type === "downgrade") {
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id
                ? {
                    ...msg,
                    model: event.to,
                    route_reason: `Original model '${event.from}' failed mid-stream — downgraded to '${event.to}'.`,
                  }
                : msg
            )
          );
        } else if (event.type === "sources") {
          setMessages((m) =>
            m.map((msg) => (msg.id === assistantMsg.id ? { ...msg, sources: event.sources } : msg))
          );
        } else if (event.type === "memory_saved") {
          const [first, ...rest] = event.facts;
          showToast(
            rest.length ? `Remembered: "${first}" (+${rest.length} more)` : `Remembered: "${first}"`,
            "success"
          );
        } else if (event.type === "tool_call") {
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id
                ? {
                    ...msg,
                    toolCalls: [
                      ...(msg.toolCalls || []),
                      { id: event.id, tool: event.tool, args: event.args, risk: event.risk, diff: event.diff, label: event.label, status: "running" },
                    ],
                  }
                : msg
            )
          );
        } else if (event.type === "tool_pending") {
          // The card waiting on you must be on screen, wherever you scrolled.
          setTimeout(
            () => document.querySelector(".tool-call-pending")?.scrollIntoView({ block: "center", behavior: "smooth" }),
            120
          );
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id
                ? {
                    ...msg,
                    toolCalls: (msg.toolCalls || []).map((tc) =>
                      tc.id === event.id ? { ...tc, status: "pending", why: event.why } : tc
                    ),
                  }
                : msg
            )
          );
        } else if (event.type === "tool_result") {
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id
                ? {
                    ...msg,
                    toolCalls: (msg.toolCalls || []).map((tc) =>
                      tc.id === event.id ? { ...tc, status: "done", result: event.result } : tc
                    ),
                  }
                : msg
            )
          );
        } else if (event.type === "tool_denied") {
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id
                ? {
                    ...msg,
                    toolCalls: (msg.toolCalls || []).map((tc) =>
                      tc.id === event.id ? { ...tc, status: event.why ? "refused" : "denied", why: event.why } : tc
                    ),
                  }
                : msg
            )
          );
        } else if (event.type === "plan_pending") {
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id
                ? { ...msg, plan: { id: event.id, text: event.plan, status: "pending" } }
                : msg
            )
          );
        } else if (event.type === "plan_approved" || event.type === "plan_rejected") {
          const status = event.type === "plan_approved" ? "approved" : "rejected";
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id && msg.plan
                ? { ...msg, plan: { ...msg.plan, status } }
                : msg
            )
          );
        } else if (event.type === "thinking") {
          // Live reasoning from a thinking model (never part of the reply).
          thinkingText += event.text;
          if (!thinkingStartedAt) thinkingStartedAt = Date.now();
          setMessages((m) =>
            m.map((msg) => (msg.id === assistantMsg.id ? { ...msg, thinking: thinkingText } : msg))
          );
        } else if (event.type === "token") {
          fullText += event.text;
          speech?.push(event.text);
          if (thinkingStartedAt && !thoughtFor) thoughtFor = Date.now() - thinkingStartedAt;
          // One render per animation frame instead of one per token: an even
          // cadence for bursty local models, and far less work on fast ones.
          if (!flushScheduled) {
            flushScheduled = true;
            requestAnimationFrame(flushText);
          }
          genTokenCountRef.current += 1;
          const elapsed = (Date.now() - genStartRef.current) / 1000;
          if (elapsed > 0.3) {
            setGenStats((s) => (s ? { ...s, tokPerSec: genTokenCountRef.current / elapsed } : s));
          }
        } else if (event.type === "resumed") {
          showToast("Resuming from where the last run left off…", "info");
        } else if (event.type === "done") {
          const finalText = fullText;
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id
                ? { ...msg, streaming: false, content: finalText || msg.content }
                : msg
            )
          );
          setTimeout(() => setGenStats(null), 2500); // let the final tok/s linger briefly
          if (event.checkpointed) {
            showToast("Run paused at the step limit — send a message to continue.", "info", 6000);
          }
          if (event.new_skill) {
            showToast(`New skill saved: "${event.new_skill.name}" — find it in Settings → Skills.`, "info", 6000);
          }
          setConversations((cs) =>
            cs.map((c) => (c.id === activeId ? { ...c, updated_at: Date.now() / 1000 } : c))
          );
          if (speech && fullText.trim()) {
            speech.finish();
          } else {
            setStatus("idle");
          }
          // Notify when the tab is backgrounded and the user opted in.
          notify("Zenith", "Your response is ready.", { onlyWhenHidden: true });
          if (!agentMode && !deepResearch) announceNewMemories(turnStartedAt);
        } else if (event.type === "error") {
          setConnectionError(event.message);
          setStatus("idle");
          // Tier 1 #7: never leave the bubble stuck in "streaming" — mark it
          // interrupted so MessageBubble can show a retry affordance.
          setMessages((m) =>
            m.map((msg) =>
              msg.id === assistantMsg.id
                ? {
                    ...msg,
                    streaming: false,
                    interrupted: true,
                    interrupted_reason: event.message,
                    content: msg.content || event.message,
                  }
                : msg
            )
          );
        }
      },
      controller.signal
    );
    if (abortRef.current === controller) abortRef.current = null;

    // Edit/regenerate change the branch structure server-side (hiding the
    // old subtree, new parent_ids) — reconcile local state with the
    // authoritative list rather than trust the optimistic splice above.
    if (editOf || regenerateOf) {
      try {
        setMessages(await api.getMessages(activeId));
        refreshBranches(activeId);
      } catch {
        /* keep optimistic state if the refetch itself fails */
      }
    }
  };

  const handleRetry = async (msg) => {
    // Find the user turn immediately before the interrupted assistant turn
    // and resend it.
    const idx = messages.findIndex((m) => m.id === msg.id);
    if (idx < 0) return;
    let userText = "";
    const attachments = [];
    for (let i = idx - 1; i >= 0; i -= 1) {
      if (messages[i].role === "user") {
        userText = messages[i].content;
        break;
      }
    }
    if (!userText) return;
    // Drop the failed assistant message so the retry produces a clean chain.
    setMessages((m) => m.filter((mm) => mm.id !== msg.id));
    await handleSend(userText, attachments);
  };

  const handleRegenerate = async (msg) => {
    // Branch-aware regenerate: the backend hides the old reply and
    // creates a fresh sibling under the same user message — the original
    // is never lost, just switched away from (see the branch switcher).
    await handleSend("", [], null, false, false, false, msg.id);
  };

  const handleEdit = async (msg, newText) => {
    await handleSend(newText, [], { messageId: msg.id });
  };

  const runSearch = async (q) => {
    setSearchQuery(q);
    if (!q.trim()) {
      setSearchResults(null);
      return;
    }
    try {
      const results = await api.searchAll(q);
      setSearchResults(results);
    } catch {
      setSearchResults({ conversations: [], documents: [], memories: [] });
    }
  };

  const activeConversation = useMemo(
    () => conversations.find((c) => c.id === activeId),
    [conversations, activeId]
  );

  const openSettingsAt = (section) => {
    setSettingsInitialSection(section);
    setSettingsOpen(true);
  };

  // The palette list is memoised, so its actions must not close over
  // handlers directly — that froze them at whatever state existed when the
  // list was last rebuilt (an auto-send quick action used stale composer
  // settings). Actions read the latest handlers through this ref instead.
  // Starters for the empty chat: pick up recent threads first, then defaults.
  const emptySuggestions = useMemo(() => {
    const recent = conversations
      .filter((c) => c.id !== activeId && c.title && !/^new chat$/i.test(c.title))
      .slice(0, 2)
      .map((c) => `Pick up where we left off on “${c.title}”`);
    const defaults = [
      "Summarise a document I'll attach",
      "Plan my week from my to-do list",
      "Explain the last error I got",
    ];
    return [...recent, ...defaults].slice(0, 3);
  }, [conversations, activeId]);

  // Quick actions with {{fields}} ask for them first; the rest insert or send directly.
  const [fillAction, setFillAction] = useState(null);
  const finishQuickAction = (action, text) => {
    if (action.auto_send) handleSend(text, []);
    else setSeedText({ text, nonce: Date.now() });
  };
  const runQuickAction = (action) => {
    if (action.fields?.length) setFillAction(action);
    else finishQuickAction(action, action.prompt_template);
  };

  const paletteHandlers = useRef({});
  paletteHandlers.current = { handleSend, handleSetWorkdir, handlePersonaChange, runQuickAction };

  const commands = useMemo(
    () =>
      buildCommands({
        conversations,
        sidebarCollapsed,
        setSidebarCollapsed,
        voiceReplyEnabled,
        setVoiceReplyEnabled,
        density,
        setDensity,
        focusMode,
        setFocusMode,
        agentAvailable,
        personas,
        setSeedText,
        quickActions,
        setOnboardingOpen,
        setWhatsNewOpen,
        setTracesOpen,
        setShortcutsOpen,
        selectConversation,
        handleCreate,
        activeConversation,
        openSettingsAt,
        paletteHandlers,
      }),
    // oxlint-disable-next-line react-hooks/exhaustive-deps -- handlers are read via paletteHandlers (latest), not captured
    [conversations, personas, activeConversation, sidebarCollapsed, voiceReplyEnabled, focusMode, density, quickActions, agentAvailable],
  );

  if (accessGate?.kind === "vault") return <VaultScreen />;
  if (accessGate) return <AccessGate kind={accessGate.kind} message={accessGate.message} />;
  if (!lockChecked) return null; // avoid a flash of the app before we know
  if (booting && !locked) return <BootSplash onDone={finishBoot} />;
  if (locked) return <LockScreen onUnlocked={() => window.location.reload()} />;

  return (
    <div className={`app-shell ${focusMode ? "app-shell-focus" : ""}`}>
      <a href="#chat-main-content" className="skip-link">Skip to chat</a>
      <AmbientCanvas animationId={ambientAnim} />
      {editingProject && (
        <Suspense fallback={null}>
          <ProjectDialog
            project={editingProject}
            personas={personas}
            onClose={() => setEditingProject(null)}
            onSaved={(p) => {
              setProjects((ps) => ps.map((x) => (x.id === p.id ? { ...x, ...p } : x)));
              showToast(`Saved ${p.name}.`, "success");
            }}
          />
        </Suspense>
      )}
      {continuousVoice && (
        <Suspense fallback={null}>
          <VoiceOrb
            phase={micPhase || (status === "speaking" ? "speaking" : status === "thinking" ? "thinking" : "idle")}
            userText={[...messages].reverse().find((m) => m.role === "user")?.content}
            replyText={[...messages].reverse().find((m) => m.role === "assistant")?.content}
            onTap={() => {
              if (micPhase === "listening") setVoiceStopNonce(Date.now());
              else if (status === "speaking") {
                handleStop();
                setAutoListenNonce(Date.now());
              } else if (!micPhase && status === "idle") setAutoListenNonce(Date.now());
            }}
            onBargeIn={() => {
              handleStop(); // also stops a reply that's still being written
              setAutoListenNonce(Date.now());
            }}
            onExit={() => {
              stopSpeaking();
              if (micPhase === "listening") setVoiceStopNonce(Date.now());
              setContinuousVoice(false);
            }}
          />
        </Suspense>
      )}
      <WakeWordListener
        enabled={wakeWordEnabled}
        phrase={wakeWordPhrase}
        onWake={() => setAutoListenNonce(Date.now())}
      />
      {!focusMode && (
        <Sidebar
          modelCount={installedModels.length || null}
          ollamaOk={!connectionError}
          conversations={conversations}
          activeId={activeId}
          onSelect={selectConversation}
          onCreate={handleCreate}
          onDelete={handleDelete}
          onOpenSettings={() => setSettingsOpen(true)}
          onOpenCode={handleOpenCode}
          onOpenMemory={() => openSettingsAt("memory")}
          collapsed={sidebarCollapsed}
          onToggleCollapse={() => setSidebarCollapsed((v) => !v)}
          searchQuery={searchQuery}
          onSearch={runSearch}
          searchResults={searchResults}
          projects={projects}
          onCreateProject={handleCreateProject}
          onCreateInProject={handleCreate}
          onOpenNotes={() => setNotesOpen(true)}
          onOpenTodos={() => setTodosOpen(true)}
          onOpenCalendar={() => setCalendarOpen(true)}
          onOpenResearch={() => setResearchOpen(true)}
          onOpenWorkflows={() => setWorkflowsOpen(true)}
          onOpenTasks={() => setTasksPanel({ focusId: null })}
          onOpenMail={() => setMailOpen(true)}
          onTogglePin={handleTogglePin}
          onEditTags={handleEditTags}
          onSetProjectAgentMode={handleSetProjectAgentMode}
        />
      )}

      {!focusMode && !sidebarCollapsed && (
        <div
          className="sidebar-backdrop"
          onClick={() => setSidebarCollapsed(true)}
          aria-hidden="true"
        />
      )}

      <main
        className={`chat-main ${openDoc || (codeEditorOpen && activeConversation?.workdir) ? "chat-main-split" : ""}`}
        id="chat-main-content"
      >
        <div className={`chat-column ${messages.length === 0 ? "is-empty" : ""}`}>
        <ChatHeader
          unreadNotifications={unreadNotes}
          activeId={activeId}
          messages={messages}
          setSidebarCollapsed={setSidebarCollapsed}
          genStats={genStats}
          voiceReplyEnabled={voiceReplyEnabled}
          setVoiceReplyEnabled={setVoiceReplyEnabled}
          continuousVoice={continuousVoice}
          setContinuousVoice={(on) => {
            setContinuousVoice(on);
            if (on) setAutoListenNonce(Date.now()); // voice mode opens listening
          }}
          focusMode={focusMode}
          setFocusMode={setFocusMode}
          agentAvailable={agentAvailable}
          personas={personas}
          branches={branches}
          branchTreeOpen={branchTreeOpen}
          setBranchTreeOpen={setBranchTreeOpen}
          calendarOpen={calendarOpen}
          setCalendarOpen={setCalendarOpen}
          notesOpen={notesOpen}
          setNotesOpen={setNotesOpen}
          todosOpen={todosOpen}
          setTodosOpen={setTodosOpen}
          researchOpen={researchOpen}
          setResearchOpen={setResearchOpen}
          codeEditorOpen={codeEditorOpen}
          setCodeEditorOpen={setCodeEditorOpen}
          snippetsOpen={snippetsOpen}
          setSnippetsOpen={setSnippetsOpen}
          graphOpen={graphOpen}
          setGraphOpen={setGraphOpen}
          digestOpen={digestOpen}
          setDigestOpen={setDigestOpen}
          setQuickActions={setQuickActions}
          usageOpen={usageOpen}
          setUsageOpen={setUsageOpen}
          healthOpen={healthOpen}
          setHealthOpen={setHealthOpen}
          ragSourcesOpen={ragSourcesOpen}
          setRagSourcesOpen={setRagSourcesOpen}
          backupOpen={backupOpen}
          setBackupOpen={setBackupOpen}
          settingsHistoryOpen={settingsHistoryOpen}
          setSettingsHistoryOpen={setSettingsHistoryOpen}
          batchJobOpen={batchJobOpen}
          setBatchJobOpen={setBatchJobOpen}
          groupPersonaIds={groupPersonaIds}
          setGroupPickerOpen={setGroupPickerOpen}
          handlePersonaChange={handlePersonaChange}
          handleSetWorkdir={handleSetWorkdir}
          handleExtractProject={handleExtractProject}
          handleShare={handleShare}
          activeConversation={activeConversation}
          openSettingsAt={openSettingsAt}
        />

        {onboardingOpen && (
          <OnboardingTour onClose={dismissOnboarding} onOpenSettings={openSettingsAt} onOpenCode={handleOpenCode} />
        )}
        {whatsNewOpen && <WhatsNewPanel onClose={() => setWhatsNewOpen(false)} />}
        {calendarOpen && <CalendarPanel onClose={() => setCalendarOpen(false)} />}
        {notesOpen && <NotesPanel onClose={() => setNotesOpen(false)} />}
        {todosOpen && <TodoPanel onClose={() => setTodosOpen(false)} />}
        {researchOpen && <ResearchDashboard onClose={() => setResearchOpen(false)} />}
        {workflowsOpen && <WorkflowCanvas onClose={() => setWorkflowsOpen(false)} />}
        {tasksPanel && (
          <TasksPanel
            focusId={tasksPanel.focusId}
            conversationId={activeId}
            conversationTitle={activeConversation?.title}
            agentAvailable={agentAvailable}
            onClose={() => setTasksPanel(null)}
            onOpenConversation={(cid) => { setTasksPanel(null); selectConversation(cid); }}
          />
        )}
        {compareOpen && <ModelCompare onClose={() => setCompareOpen(false)} />}
        {cleanupOpen && <CleanupPanel onClose={() => setCleanupOpen(false)} />}
        {trashOpen && <TrashPanel onClose={() => setTrashOpen(false)} />}
        {mailOpen && <MailPanel onClose={() => setMailOpen(false)} onOpenSettings={openSettingsAt} />}
        {shareOpen && activeId && (
          <ShareDialog
            conversationId={activeId}
            title={activeConversation?.title}
            existingToken={activeConversation?.share_token}
            onClose={() => setShareOpen(false)}
            onShared={(token, url) => {
              setShareOpen(false);
              setConversations((cs) => cs.map((c) => (c.id === activeId ? { ...c, share_token: token } : c)));
              showToast(`Link copied: ${url}`, "success");
            }}
            onRevoked={async () => {
              await api.unshareConversation(activeId);
              setConversations((cs) => cs.map((c) => (c.id === activeId ? { ...c, share_token: null } : c)));
              setShareOpen(false);
              showToast("Share link turned off.", "success");
            }}
          />
        )}
        {fillAction && (
          <TemplateFillDialog
            action={fillAction}
            onCancel={() => setFillAction(null)}
            onDone={(text) => { const a = fillAction; setFillAction(null); finishQuickAction(a, text); }}
          />
        )}
        {notesPanelOpen && (
          <NotificationsPanel
            onClose={() => setNotesPanelOpen(false)}
            notificationsEnabled={notificationsEnabled}
            onEnableDesktop={() => enableNotifications(true)}
          />
        )}
        {chatManager && (
          <ChatManager
            initialShow={chatManager.show}
            onClose={() => setChatManager(null)}
            onChanged={() => api.listConversations().then(setConversations).catch(() => {})}
            onOpen={(cid) => { setChatManager(null); selectConversation(cid); }}
          />
        )}
        {reviewRunId && (
          <RunReview
            runId={reviewRunId}
            onClose={() => setReviewRunId(null)}
            onReverted={() => { showToast("Run undone — files restored.", "success"); if (activeId) selectConversation(activeId); }}
            onContinue={() => { setTasksPanel(null); setSeedText("Continue from where that run left off: "); }}
          />
        )}
        {memoryBrowser && (
          <MemoryBrowser
            focusId={memoryBrowser.focusId}
            onClose={() => setMemoryBrowser(null)}
            onOpenConversation={async (cid, mid) => {
              setMemoryBrowser(null);
              await selectConversation(cid);
              if (mid) setTimeout(() => document.getElementById(`msg-${mid}`)?.scrollIntoView({ block: "center", behavior: "smooth" }), 400);
            }}
          />
        )}
        {snippetsOpen && (
          <SnippetsPanel
            onClose={() => setSnippetsOpen(false)}
            onInsert={(text) => {
              setSeedText({ text, nonce: Date.now() });
              setSnippetsOpen(false);
            }}
            onRunQuickAction={(action) => {
              setSnippetsOpen(false);
              runQuickAction(action);
            }}
          />
        )}
        {graphOpen && (
          <KnowledgeGraphPanel
            onClose={() => setGraphOpen(false)}
            onOpenConversation={(id) => selectConversation(id)}
          />
        )}
        {digestOpen && <DigestPanel onClose={() => setDigestOpen(false)} />}
        {usageOpen && <UsageDashboard onClose={() => setUsageOpen(false)} />}
        {healthOpen && <HealthPanel onClose={() => setHealthOpen(false)} />}
        {tracesOpen && <TracesPanel conversationId={activeConversation?.id} onClose={() => setTracesOpen(false)} />}
        {ragSourcesOpen && <RagSourcesPanel onClose={() => setRagSourcesOpen(false)} />}
        {settingsHistoryOpen && <SettingsHistoryPanel onClose={() => setSettingsHistoryOpen(false)} />}
        {batchJobOpen && <BatchJobPanel onClose={() => setBatchJobOpen(false)} />}
        {backupOpen && <BackupPanel onClose={() => setBackupOpen(false)} />}
        {shortcutsOpen && <ShortcutsOverlay onClose={() => setShortcutsOpen(false)} />}
        {workdirModalOpen && (
          <WorkdirModal
            currentWorkdir={activeConversation?.workdir || ""}
            recentWorkdirs={recentWorkdirs}
            onClose={() => {
              setWorkdirModalOpen(false);
              setCodeAfterFolder(false);
            }}
            onSave={async (newWorkdir) => {
              const result = await api.setConversationWorkdir(activeId, newWorkdir);
              setConversations((cs) =>
                cs.map((c) => (c.id === activeId ? { ...c, workdir: result.workdir } : c))
              );
              showToast(
                result.workdir
                  ? `Working directory set: ${result.workdir}`
                  : "Working directory cleared",
                "success"
              );
              if (codeAfterFolder && result.workdir) {
                setWorkspaceWide(true);
                setCodeEditorOpen(true);
              }
              setCodeAfterFolder(false);
            }}
          />
        )}
        {groupPickerOpen && (
          <GroupChatPicker
            personas={personas}
            selectedIds={groupPersonaIds}
            onChange={(ids) => {
              setGroupPersonaIds(ids);
              api.setGroupPersonas(activeId, ids.length >= 2 ? ids : null).catch(() => {});
            }}
            onClose={() => setGroupPickerOpen(false)}
          />
        )}

        {branchTreeOpen && (
          <BranchTree
            branches={branches}
            messages={messages}
            onSwitchBranch={(id) => {
              handleSwitchBranch(id);
              setBranchTreeOpen(false);
            }}
            onClose={() => setBranchTreeOpen(false)}
          />
        )}

        {isOffline && (
          <div className="banner-error" role="alert">
            You're offline — Zenith needs a network connection to reach its backend, even on your
            own LAN.
          </div>
        )}

        {!isOffline && connectionError && (
          <div className="banner-error" role="alert">
            Can't reach the Zenith backend: {connectionError}
            <button onClick={() => setManualRetryNonce((n) => n + 1)}>Retry now</button>
            <button onClick={() => setSettingsOpen(true)}>Open settings</button>
          </div>
        )}

        {!connectionError && retryAttempt > 0 && (
          <div className="banner-error" role="status">
            Reconnecting to the backend… (attempt {retryAttempt + 1})
          </div>
        )}

        <div
          className="chat-scroll"
          ref={scrollRef}
          onScroll={handleChatScroll}
          role="log"
          aria-live="polite"
          aria-relevant="additions text"
          aria-label="Conversation messages"
        >
          <SelectionPopover
            containerRef={scrollRef}
            onExplain={(text) => setSeedText({ text: `Explain this: "${text}"`, nonce: Date.now() })}
            onAsk={(text) => setSeedText({ text: `About this: "${text}"\n`, nonce: Date.now() })}
          />
          {messages.length === 0 && (
            <div className="empty-state">
              <ZenithMark className="hero-mark" size={84} />
              <span className="empty-kicker">{greeting()}</span>
              <h2>What should we make today?</h2>
              <div className="empty-state-suggestions" role="group" aria-label="Suggestions">
                {emptySuggestions.map((sug) => (
                  <button
                    key={sug}
                    className="empty-state-suggestion"
                    onClick={() => setSeedText({ text: sug, nonce: Date.now() })}
                  >
                    {sug}
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m) => (
            <MessageBubble
              key={m.id}
              message={m}
              onRetry={handleRetry}
              onRegenerate={handleRegenerate}
              onEdit={handleEdit}
              onApproveTool={handleApproveTool}
              onDenyTool={handleDenyTool}
              onRevertTool={handleRevertTool}
              onOpenInWorkspace={activeConversation?.workdir ? (path) => {
                const wd = activeConversation.workdir.replace(/[\\/]+$/, "");
                let rel = path;
                if (/^([a-zA-Z]:)?[\\/]/.test(path)) {
                  if (!path.startsWith(wd + "/") && !path.startsWith(wd + "\\")) {
                    showToast("That file is outside this chat's working folder.", "info");
                    return;
                  }
                  rel = path.slice(wd.length + 1);
                }
                setCodeEditorOpen(true);
                setWorkspaceOpenRequest({ path: rel.replace(/^\.\//, ""), nonce: Date.now() });
              } : undefined}
              onPlanDecision={handlePlanDecision}
              siblings={branches[m.parent_id || "root"]}
              onSwitchBranch={handleSwitchBranch}
              onDeleteMessage={handleDeleteMessage}
              onOpenEditor={(text, lang) => setOpenDoc({ text, lang })}
              onRunReverted={() => {
                showToast("Run undone — files restored.", "success");
                selectConversation(activeId);
              }}
              personas={personas}
            />
          ))}
        </div>

        {!isNearBottom && messages.length > 0 && (
          <button className="scroll-to-bottom-btn" onClick={scrollToBottom} title="Scroll to latest">
            <Icon name="chevron-down" size={16} />
          </button>
        )}

        <Composer
          onSend={handleSend}
          onStop={handleStop}
          disabled={!activeId}
          conversationId={activeId}
          agentAvailable={agentAvailable}
          councilAvailable={councilModels.length >= 2}
          imageAvailable={imageAvailable}
          isStreaming={status === "thinking"}
          onError={(msg) => showToast(msg, "error")}
          seedText={seedText}
          installedModels={installedModels}
          continuousVoice={continuousVoice}
          autoListenNonce={autoListenNonce}
          voiceStopNonce={voiceStopNonce}
          onVoicePhase={setMicPhase}
          messages={messages}
          contextWindow={contextWindow}
          maxContextMessages={maxContextMessages}
          statusModel={genStats?.model || [...messages].reverse().find((m) => m.model)?.model}
          tokPerSec={genStats?.tokPerSec}
          runFlags={runFlags}
        />
        {messages.length === 0 && (
          <>
          <GetStarted
            onOpenSettings={openSettingsAt}
            onOpenCode={handleOpenCode}
            onOpenTour={() => setOnboardingOpen(true)}
            onFocusComposer={() => document.querySelector(".composer textarea")?.focus()}
          />
          <TodayCard onOpenSettings={openSettingsAt} onOpenTodos={() => setTodosOpen(true)} />
          <div className="hero-cards" role="group" aria-label="Start with">
            <button className="hero-card" onClick={handleOpenCode}>
              <span className="hero-card-icon"><Icon name="terminal" size={16} /></span>
              <span className="hero-card-arrow" aria-hidden="true"><Icon name="chevron-right" size={14} /></span>
              <strong>Code</strong>
              <span>Open a project folder with an editor, terminal and git, and let the agent work in it.</span>
            </button>
            <button className="hero-card" onClick={() => setSeedText({ text: "/research ", nonce: Date.now() })}>
              <span className="hero-card-icon"><Icon name="flask" size={16} /></span>
              <span className="hero-card-arrow" aria-hidden="true"><Icon name="chevron-right" size={14} /></span>
              <strong>Deep research</strong>
              <span>Search, read and get a report with sources you can reopen and ask about.</span>
            </button>
            <button className="hero-card" onClick={() => openSettingsAt("agent")}>
              <span className="hero-card-icon"><Icon name="bot" size={16} /></span>
              <span className="hero-card-arrow" aria-hidden="true"><Icon name="chevron-right" size={14} /></span>
              <strong>Desktop control</strong>
              <span>Press Super+Space anywhere and tell Zenith what to do on your computer.</span>
            </button>
          </div>
          </>
        )}
        </div>

        {codeEditorOpen && activeConversation?.workdir && !openDoc && (
          <WorkspaceDrawer
            key={`${activeId}:${activeConversation.workdir}`}
            wide={workspaceWide}
            onToggleWide={() => setWorkspaceWide((w) => !w)}
            conversationId={activeId}
            workdir={activeConversation.workdir}
            openRequest={workspaceOpenRequest}
            onClose={() => {
              setCodeEditorOpen(false);
              setWorkspaceWide(false);
            }}
            onAskAboutCode={(text) => setSeedText({ text, nonce: Date.now() })}
            onOpenConversation={async (id) => {
              await refreshConversations();
              await selectConversation(id);
              setCodeEditorOpen(true);
            }}
            onStartIssue={(issue, branch) => {
              const body = (issue.body || "").trim();
              const text = [
                `/agent Work on GitHub issue #${issue.number}: ${issue.title}`,
                issue.url ? `(${issue.url})` : "",
                body ? `\n${body.length > 3000 ? body.slice(0, 3000) + "\n…" : body}` : "",
                `\nCreate a branch called zenith/issue-${issue.number}${branch ? ` from ${branch}` : ""}, make the change, run the checks, and commit with a message that references #${issue.number}. Don't push; I'll open the pull request from the Changes tab.`,
              ].filter(Boolean).join("\n");
              setSeedText({ text, nonce: Date.now() });
            }}
          />
        )}
        {openDoc && (
          <DocumentEditor
            doc={openDoc}
            onClose={() => setOpenDoc(null)}
            onSendBack={(text) => {
              setSeedText({ text: "```\n" + text + "\n```", nonce: Date.now() });
              setOpenDoc(null);
            }}
          />
        )}
      </main>

      {settingsOpen && (
        <SettingsPanel
          onClose={() => {
            setSettingsOpen(false);
            // Agent/council toggles in the composer depend on config set
            // inside Settings — pick up anything changed this session.
            api.getConfig().then((c) => {
              setAgentAvailable(!!c.agent_enabled);
              setCouncilModels(c.council_models || []);
              setWakeWordEnabled(!!c.wake_word_enabled);
              setWakeWordPhrase(c.wake_word_phrase || "hey zenith");
            }).catch(() => {});
            api.listPersonas().then(setPersonas).catch(() => {});
            // New providers, pulled or deleted models: refresh every model picker.
            api.listModels(true).then((ms) => setInstalledModels(ms.map((m) => m.name))).catch(() => {});
          }}
          theme={theme}
          onThemeChange={setTheme}
          voiceReplyEnabled={voiceReplyEnabled}
          onVoiceReplyChange={setVoiceReplyEnabled}
          density={density}
          onDensityChange={setDensity}
          ambientAnim={ambientAnim}
          onAmbientChange={setAmbientAnim}
          notificationsEnabled={notificationsEnabled}
          onNotificationsChange={enableNotifications}
          onImported={() => { refreshConversations(); showToast("Import complete — conversations added.", "success"); }}
          onUseSkill={(prompt) => setSeedText({ text: prompt, nonce: Date.now() })}
          initialSection={settingsInitialSection}
          fontScale={fontScale}
          onFontScaleChange={setFontScale}
          highContrast={highContrast}
          onHighContrastChange={setHighContrast}
          reduceMotion={reduceMotion}
          onReduceMotionChange={setReduceMotion}
          dyslexiaFont={dyslexiaFont}
          onDyslexiaFontChange={setDyslexiaFont}
          underlineLinks={underlineLinks}
          onUnderlineLinksChange={setUnderlineLinks}
        />
      )}

      <DialogHost />
      {commandPaletteOpen && (
        <CommandPalette
          open={commandPaletteOpen}
          onClose={() => setCommandPaletteOpen(false)}
          commands={commands}
        />
      )}

      <ToastStack toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}
