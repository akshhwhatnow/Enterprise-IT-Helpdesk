(() => {
  "use strict";

  const CHANNELS = [
    { id: "it-help", name: "it-help", description: "General IT support and issue intake" },
    { id: "network-ops", name: "network-ops", description: "Network-related issues and outages" },
    { id: "access-password", name: "access-password", description: "Password and account access issues" },
    { id: "billing-software", name: "billing-software", description: "Billing and software-related issues" },
  ];

  const CHANNEL_MAP = {
    Network: "network-ops",
    Password: "access-password",
    Billing: "billing-software",
    Software: "billing-software",
    Other: "it-help",
  };

  const PRIORITY_ORDER = { High: 0, Medium: 1, Low: 2 };
  const CATEGORY_PRECEDENCE = ["Password", "Network", "Billing", "Software", "Other"];

  const CATEGORY_RULES = {
    Password: [
      ["account locked", 4], ["locked out", 4], ["password reset", 4], ["forgot password", 4],
      ["cannot login", 3], ["can't login", 3], ["cannot log in", 3], ["can't log in", 3],
      ["access denied", 3], ["password", 3], ["authentication", 3], ["login", 2],
      ["log in", 2], ["sign in", 2], ["signin", 2], ["reset", 2], ["mfa", 2],
      ["2fa", 2], ["sso", 2], ["credentials", 2], ["passcode", 2], ["unlock", 2], ["auth", 2],
    ],
    Network: [
      ["entire network down", 4], ["network down", 4], ["network outage", 4],
      ["wi-fi", 3], ["wifi", 3], ["vpn", 3], ["connectivity", 3], ["internet", 3],
      ["router", 3], ["network", 3], ["ethernet", 3], ["firewall", 3], ["packet loss", 3],
      ["connection", 2], ["dns", 2], ["bandwidth", 2], ["latency", 2], ["proxy", 2],
      ["switch", 2], ["lan", 2], ["wan", 2],
    ],
    Billing: [
      ["credit card", 3], ["purchase order", 3], ["billing", 3], ["invoice", 3],
      ["payment", 3], ["subscription", 3], ["overcharge", 3], ["refund", 3],
      ["charge", 2], ["charged", 2], ["receipt", 2], ["renewal", 2], ["expense", 2],
    ],
    Software: [
      ["app crash", 4], ["keeps crashing", 4], ["application", 3], ["software", 3],
      ["installation", 3], ["install", 2], ["update", 2], ["error", 2], ["crash", 3],
      ["crashes", 3], ["crashing", 3], ["bug", 2], ["freeze", 2], ["freezing", 2],
      ["driver", 2], ["plugin", 2], ["desktop", 2], ["outlook", 2], ["excel", 2],
      ["teams", 2], ["slack", 2], ["jira", 2], ["zoom", 2], ["figma", 2],
      ["browser", 2], ["app", 2],
    ],
  };

  const HIGH_PRIORITY_KEYWORDS = [
    "outage", "critical", "critical failure", "entire network down", "network down",
    "system-wide", "system wide", "business disruption", "production down", "urgent",
    "security breach", "security incident", "unauthorized access", "breach", "compromised",
    "ransomware", "phishing", "all users", "everyone", "company-wide", "company wide",
    "completely down", "emergency", "sev1", "p1", "data loss",
  ];

  const MEDIUM_PRIORITY_KEYWORDS = [
    "repeated", "repeatedly", "intermittent", "intermittently", "recurring",
    "keeps dropping", "dropping", "keeps crashing", "crashing", "crashes", "crash",
    "degraded", "unstable", "slow", "timeout", "disconnecting", "error", "errors",
    "failing", "failed", "unable to", "cannot", "can't", "blocked", "not working",
    "stuck", "frozen", "freeze", "account locked", "locked out", "locked",
    "duplicate charge", "overcharge",
  ];

  function escapeRegex(term) {
    return term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function hasKeyword(text, term) {
    const pattern = new RegExp(`(?<![a-z0-9])${escapeRegex(term)}(?![a-z0-9])`, "i");
    return pattern.test(text);
  }

  function triagePreview(description) {
    const text = (description || "").trim();
    if (!text) {
      return { category: "Other", priority: "Low", channel_id: "it-help" };
    }

    const scores = { Password: 0, Network: 0, Billing: 0, Software: 0, Other: 0 };
    for (const [category, rules] of Object.entries(CATEGORY_RULES)) {
      for (const [term, weight] of rules) {
        if (hasKeyword(text, term)) {
          scores[category] += weight;
        }
      }
    }

    let bestCategory = "Other";
    let bestScore = 0;
    for (const category of CATEGORY_PRECEDENCE) {
      if (category === "Other") continue;
      if (scores[category] > bestScore) {
        bestScore = scores[category];
        bestCategory = category;
      }
    }

    let priority = "Low";
    if (HIGH_PRIORITY_KEYWORDS.some((term) => hasKeyword(text, term))) {
      priority = "High";
    } else if (MEDIUM_PRIORITY_KEYWORDS.some((term) => hasKeyword(text, term))) {
      priority = "Medium";
    }

    return {
      category: bestCategory,
      priority,
      channel_id: CHANNEL_MAP[bestCategory] || "it-help",
    };
  }

  // Fallback single-shared-store only when opened directly via file:// without server.py
  const LOCAL_STORAGE_KEY = "enterprise_it_helpdesk_shared_state_v1";

  function buildSeedStateForFileMode() {
    const now = Date.now();
    const iso = (minsAgo) => new Date(now - minsAgo * 60_000).toISOString().replace(/\.\d{3}Z$/, "Z");
    const messages_by_channel = {
      "it-help": [],
      "network-ops": [],
      "access-password": [],
      "billing-software": [],
    };
    const tickets = [];
    let msgId = 1;
    let seq = 1;

    const addChat = (channel_id, author, content, minsAgo) => {
      messages_by_channel[channel_id].push({
        id: msgId++,
        channel_id,
        author,
        content,
        created_at: iso(minsAgo),
        is_ticket_notification: false,
        ticket_id: null,
        ticket_category: null,
        ticket_priority: null,
        ticket_description: null,
        has_oncall: /(?<![a-z0-9_])@oncall(?![a-z0-9_])/i.test(content),
      });
    };

    const addTicket = (author, description, status, minsAgo) => {
      const triaged = triagePreview(description);
      const ticket_id = `INC-${1000 + seq}`;
      const created_at = iso(minsAgo);
      tickets.push({
        seq: seq++,
        ticket_id,
        author,
        description,
        category: triaged.category,
        priority: triaged.priority,
        status,
        channel_id: triaged.channel_id,
        created_at,
      });
      const prefix = triaged.priority === "High" ? "@oncall HIGH PRIORITY INCIDENT — " : "";
      messages_by_channel[triaged.channel_id].push({
        id: msgId++,
        channel_id: triaged.channel_id,
        author,
        content: `${prefix}[${ticket_id}] (${triaged.priority} | ${triaged.category}) Reported by ${author} at ${created_at}: ${description}`,
        created_at,
        is_ticket_notification: true,
        ticket_id,
        ticket_category: triaged.category,
        ticket_priority: triaged.priority,
        ticket_description: description,
        has_oncall: triaged.priority === "High",
      });
    };

    addChat("it-help", "IT Dispatch", "Morning team — general IT support intake is open. Tag @oncall for urgent escalations or @alex for hardware requests.", 140);
    addChat("network-ops", "Alex Rivera", "Monitoring switch telemetry on Buildings A & B. Ping @netops if you see packet loss.", 135);
    addChat("access-password", "Identity Admin", "MFA hardware key enrollment window is active today. Mention @iam-team for manual token resets.", 130);
    addChat("billing-software", "Finance IT", "Q4 SaaS license renewals are under review. Tag @procurement for invoice approvals.", 125);

    addTicket("Marcus Vance", "Core router failure causing entire network down across Building A — critical outage affecting all users.", "In Progress", 95);
    addTicket("Elena Rostova", "Urgent security incident: SSO authentication gateway returning 500 errors and executive accounts locked.", "Open", 75);
    addTicket("Priya Nair", "VPN keeps dropping on Floor 3 every 15 minutes during client video calls.", "Open", 60);
    addTicket("Devon Brooks", "Desktop Salesforce plugin application keeps crashing with an error after today's update.", "In Progress", 48);
    addTicket("Hannah Kim", "Duplicate charge on our Q4 cloud analytics subscription invoice — vendor payment failed.", "Open", 35);
    addTicket("Liam O'Connor", "How do I reset my MFA recovery password codes before switching to a new phone?", "Open", 22);
    addTicket("Chloe Bennett", "Request for a spare USB-C docking station and HDMI cable for Conference Room 4B.", "Open", 12);

    addChat("network-ops", "Alex Rivera", "@oncall acknowledged INC-1001 — failing over Building A core router to backup link. @marcus please confirm Floor 2 connectivity.", 88);
    addChat("network-ops", "Marcus Vance", "@alex Floor 2 is back online, still seeing intermittent drops on Floor 3 APs.", 55);
    addChat("access-password", "Identity Admin", "@oncall investigating SSO auth cluster logs for INC-1002 now. @elena we are rotating the gateway cert.", 70);
    addChat("billing-software", "Finance IT", "@hannah reviewing the duplicate invoice charge on INC-1005 and @devon checking the Salesforce rollback package.", 30);
    addChat("it-help", "IT Dispatch", "@chloe we have a spare USB-C dock staged at Desk 12 for Conference Room 4B.", 8);

    return { channels: CHANNELS, tickets, messages_by_channel };
  }

  const isFileMode = window.location.protocol === "file:";
  const BASE_POLL_MS = 3000;
  const MAX_POLL_MS = 15000;

  const appState = {
    activeTab: "channels",
    activeChannelId: "it-help",
    channels: CHANNELS,
    tickets: [],
    messagesByChannel: {
      "it-help": [],
      "network-ops": [],
      "access-password": [],
      "billing-software": [],
    },
    seenCountByChannel: null,
    unreadByChannel: {
      "it-help": 0,
      "network-ops": 0,
      "access-password": 0,
      "billing-software": 0,
    },
    draftsByChannel: {
      "it-help": "",
      "network-ops": "",
      "access-password": "",
      "billing-software": "",
    },
    priorityFilter: "All",
    statusFilter: "All",
    searchQuery: "",
    etag: "",
    pollDelayMs: BASE_POLL_MS,
    pollTimerId: null,
    isSubmittingTicket: false,
    isSendingMessage: false,
    lastSyncSnapshot: "",
  };

  // DOM References
  const els = {
    tabChannels: document.getElementById("tab-channels"),
    tabTriage: document.getElementById("tab-triage"),
    navChannelsCount: document.getElementById("nav-channels-count"),
    navTriageCount: document.getElementById("nav-triage-count"),
    syncStatus: document.getElementById("sync-status"),
    syncStatusText: document.getElementById("sync-status-text"),

    viewChannels: document.getElementById("view-channels"),
    viewTriage: document.getElementById("view-triage"),

    channelList: document.getElementById("channel-list"),
    activeChannelName: document.getElementById("active-channel-name"),
    activeChannelCount: document.getElementById("active-channel-count"),
    activeChannelDesc: document.getElementById("active-channel-desc"),
    messageFeed: document.getElementById("message-feed"),
    channelErrorBanner: document.getElementById("channel-error-banner"),
    channelErrorText: document.getElementById("channel-error-text"),
    channelErrorDismiss: document.getElementById("channel-error-dismiss"),
    messageForm: document.getElementById("message-form"),
    messageAuthor: document.getElementById("message-author"),
    messageInput: document.getElementById("message-input"),
    sendMessageBtn: document.getElementById("send-message-btn"),

    kpiHighCount: document.getElementById("kpi-high-count"),
    kpiMediumCount: document.getElementById("kpi-medium-count"),
    kpiLowCount: document.getElementById("kpi-low-count"),
    kpiTotalCount: document.getElementById("kpi-total-count"),

    ticketForm: document.getElementById("ticket-form"),
    ticketAuthor: document.getElementById("ticket-author"),
    ticketDescription: document.getElementById("ticket-description"),
    ticketCharCount: document.getElementById("ticket-char-count"),
    previewCategory: document.getElementById("preview-category"),
    previewPriority: document.getElementById("preview-priority"),
    previewChannel: document.getElementById("preview-channel"),
    submitTicketBtn: document.getElementById("submit-ticket-btn"),
    triageFeedback: document.getElementById("triage-feedback"),
    ticketQueue: document.getElementById("ticket-queue"),
    queueStatusFilter: document.getElementById("queue-status-filter"),
    queueSearchInput: document.getElementById("queue-search-input"),
    priorityFilterPills: Array.from(document.querySelectorAll("[data-priority-filter]")),
  };

  function generateClientRequestId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  }

  function escapeHtml(text) {
    return String(text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatTimestamp(isoString) {
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) {
      return isoString;
    }
    return date.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function getInitials(name) {
    const parts = String(name || "IT").trim().split(/\s+/);
    if (parts.length === 1) {
      return parts[0].slice(0, 2).toUpperCase();
    }
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  }

  function detectMentions(text) {
    const raw = String(text || "");
    const hasOncall = /(^|[^a-zA-Z0-9_])@oncall(?![a-zA-Z0-9_])/i.test(raw);
    const hasUserMention = /(^|[^a-zA-Z0-9_])@(?!oncall(?![a-zA-Z0-9_]))[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*/i.test(raw);
    return { hasOncall, hasUserMention };
  }

  function renderTextWithMentions(text) {
    const escaped = escapeHtml(text);
    return escaped.replace(/(^|[^a-zA-Z0-9_])(@[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*)/g, (match, prefix, mention) => {
      if (mention.toLowerCase() === "@oncall") {
        return `${prefix}<span class="mention-oncall">${mention}</span>`;
      }
      return `${prefix}<span class="mention-user">${mention}</span>`;
    });
  }

  function sortTicketsStrict(tickets) {
    return [...tickets].sort((a, b) => {
      const pDiff = (PRIORITY_ORDER[a.priority] ?? 9) - (PRIORITY_ORDER[b.priority] ?? 9);
      if (pDiff !== 0) return pDiff;
      return (b.seq ?? 0) - (a.seq ?? 0);
    });
  }

  function setConnectionStatus(mode, label) {
    els.syncStatus.classList.remove("is-reconnecting", "is-offline");
    if (mode === "reconnecting") {
      els.syncStatus.classList.add("is-reconnecting");
    } else if (mode === "offline") {
      els.syncStatus.classList.add("is-offline");
    }
    els.syncStatusText.textContent = label;
  }

  function showChannelError(message) {
    els.channelErrorText.textContent = message;
    els.channelErrorBanner.hidden = false;
  }

  function hideChannelError() {
    els.channelErrorBanner.hidden = true;
    els.channelErrorText.textContent = "";
  }

  // =========================================================================
  // SHARED STORE ADAPTER (HTTP SQLite API primary, localStorage for file://)
  // =========================================================================
  function loadLocalFallbackState() {
    let raw = localStorage.getItem(LOCAL_STORAGE_KEY);
    if (!raw) {
      const seeded = buildSeedStateForFileMode();
      localStorage.setItem(LOCAL_STORAGE_KEY, JSON.stringify(seeded));
      return seeded;
    }
    return JSON.parse(raw);
  }

  function saveLocalFallbackState(data) {
    localStorage.setItem(LOCAL_STORAGE_KEY, JSON.stringify(data));
  }

  async function apiFetchState() {
    if (isFileMode) {
      return { modified: true, data: loadLocalFallbackState(), etag: "" };
    }
    const headers = {};
    if (appState.etag) {
      headers["If-None-Match"] = appState.etag;
    }
    const resp = await fetch("/api/state", { cache: "no-store", headers });
    if (resp.status === 304) {
      return { modified: false, data: null, etag: appState.etag };
    }
    if (!resp.ok) {
      throw new Error(`Sync failed (HTTP ${resp.status})`);
    }
    const data = await resp.json();
    const etag = resp.headers.get("ETag") || "";
    return { modified: true, data, etag };
  }

  async function apiCreateTicket(author, description, clientRequestId) {
    if (isFileMode) {
      const data = loadLocalFallbackState();
      const triaged = triagePreview(description);
      const nextSeq = data.tickets.reduce((m, t) => Math.max(m, t.seq || 0), 0) + 1;
      const ticket_id = `INC-${1000 + nextSeq}`;
      const created_at = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
      const ticket = {
        seq: nextSeq,
        ticket_id,
        author,
        description,
        category: triaged.category,
        priority: triaged.priority,
        status: "Open",
        channel_id: triaged.channel_id,
        created_at,
      };
      data.tickets.push(ticket);
      const prefix = triaged.priority === "High" ? "@oncall HIGH PRIORITY INCIDENT — " : "";
      const nextMsgId = Object.values(data.messages_by_channel)
        .flat()
        .reduce((m, msg) => Math.max(m, msg.id || 0), 0) + 1;
      const message = {
        id: nextMsgId,
        channel_id: triaged.channel_id,
        author,
        content: `${prefix}[${ticket_id}] (${triaged.priority} | ${triaged.category}) Reported by ${author} at ${created_at}: ${description}`,
        created_at,
        is_ticket_notification: true,
        ticket_id,
        ticket_category: triaged.category,
        ticket_priority: triaged.priority,
        ticket_description: description,
        has_oncall: triaged.priority === "High",
      };
      data.messages_by_channel[triaged.channel_id].push(message);
      saveLocalFallbackState(data);
      return { ticket, message, deduplicated: false };
    }

    const resp = await fetch("/api/tickets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        author,
        description,
        client_request_id: clientRequestId,
      }),
    });
    const payload = await resp.json();
    if (!resp.ok) {
      throw new Error(payload.error || "Failed to submit ticket.");
    }
    return payload;
  }

  async function apiUpdateTicketStatus(ticketId, status) {
    if (isFileMode) {
      const data = loadLocalFallbackState();
      const target = data.tickets.find((t) => t.ticket_id === ticketId);
      if (target) target.status = status;
      saveLocalFallbackState(data);
      return { ticket: target };
    }
    const resp = await fetch(`/api/tickets/${encodeURIComponent(ticketId)}/status`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    });
    const payload = await resp.json();
    if (!resp.ok) throw new Error(payload.error || "Failed to update status.");
    return payload;
  }

  async function apiPostMessage(channelId, author, content, clientRequestId) {
    if (isFileMode) {
      const data = loadLocalFallbackState();
      const nextMsgId = Object.values(data.messages_by_channel)
        .flat()
        .reduce((m, msg) => Math.max(m, msg.id || 0), 0) + 1;
      const message = {
        id: nextMsgId,
        channel_id: channelId,
        author,
        content,
        created_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
        is_ticket_notification: false,
        ticket_id: null,
        ticket_category: null,
        ticket_priority: null,
        ticket_description: null,
        has_oncall: /(?<![a-zA-Z0-9_])@oncall(?![a-zA-Z0-9_])/i.test(content),
      };
      data.messages_by_channel[channelId].push(message);
      saveLocalFallbackState(data);
      return { message };
    }

    const resp = await fetch("/api/messages", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        channel_id: channelId,
        author,
        content,
        client_request_id: clientRequestId,
      }),
    });
    const payload = await resp.json();
    if (!resp.ok) throw new Error(payload.error || "Failed to send message.");
    return payload;
  }

  // =========================================================================
  // RENDERING
  // =========================================================================
  function updateUnreadCounts(messagesByChannel) {
    if (!appState.seenCountByChannel) {
      appState.seenCountByChannel = {};
      for (const ch of CHANNELS) {
        appState.seenCountByChannel[ch.id] = (messagesByChannel[ch.id] || []).length;
      }
      return;
    }

    for (const ch of CHANNELS) {
      const currentLen = (messagesByChannel[ch.id] || []).length;
      const prevLen = appState.seenCountByChannel[ch.id] ?? currentLen;
      if (ch.id === appState.activeChannelId && appState.activeTab === "channels") {
        appState.seenCountByChannel[ch.id] = currentLen;
        appState.unreadByChannel[ch.id] = 0;
      } else if (currentLen > prevLen) {
        appState.unreadByChannel[ch.id] = (appState.unreadByChannel[ch.id] || 0) + (currentLen - prevLen);
        appState.seenCountByChannel[ch.id] = currentLen;
      }
    }
  }

  function applyServerState(data, etag = "", forceRender = false) {
    if (etag) {
      appState.etag = etag;
    }
    const sortedTickets = sortTicketsStrict(data.tickets || []);
    const messagesByChannel = data.messages_by_channel || appState.messagesByChannel;
    const snapshot = JSON.stringify({
      tickets: sortedTickets,
      messages_by_channel: messagesByChannel,
    });
    if (!forceRender && snapshot === appState.lastSyncSnapshot) {
      return;
    }
    appState.lastSyncSnapshot = snapshot;
    appState.channels = data.channels || CHANNELS;
    appState.tickets = sortedTickets;
    appState.messagesByChannel = messagesByChannel;
    updateUnreadCounts(messagesByChannel);
    renderAll();
  }

  function renderAll() {
    renderTopNavCounts();
    renderChannelSidebar();
    renderActiveChannelMessages();
    renderTriageDashboard();
  }

  function renderTopNavCounts() {
    const totalMessages = Object.values(appState.messagesByChannel).reduce(
      (sum, list) => sum + (Array.isArray(list) ? list.length : 0),
      0
    );
    els.navChannelsCount.textContent = String(totalMessages);
    els.navTriageCount.textContent = String(appState.tickets.length);
  }

  function renderChannelSidebar() {
    els.channelList.innerHTML = "";
    for (const ch of appState.channels) {
      const msgs = appState.messagesByChannel[ch.id] || [];
      const hasOncall = msgs.some(
        (m) => m.has_oncall || detectMentions(m.content).hasOncall
      );
      const unread = appState.unreadByChannel[ch.id] || 0;
      const isActive = ch.id === appState.activeChannelId;

      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `channel-item-btn${isActive ? " is-active" : ""}`;
      btn.setAttribute("role", "option");
      btn.setAttribute("aria-selected", String(isActive));
      btn.dataset.channelId = ch.id;

      btn.innerHTML = `
        <span class="channel-item-left">
          <span class="channel-hash">#</span>
          <span>${escapeHtml(ch.name)}</span>
        </span>
        <span class="channel-item-right">
          ${unread > 0 ? `<span class="channel-unread-dot" title="New messages">${unread} new</span>` : ""}
          ${hasOncall ? '<span class="channel-oncall-flag" title="Contains @oncall alert">@oncall</span>' : ""}
          <span class="channel-badge-count">${msgs.length}</span>
        </span>
      `;
      btn.addEventListener("click", () => selectChannel(ch.id));
      li.appendChild(btn);
      els.channelList.appendChild(li);
    }
  }

  function renderActiveChannelMessages(scrollToBottom = false) {
    const channel = appState.channels.find((c) => c.id === appState.activeChannelId) || CHANNELS[0];
    const messages = appState.messagesByChannel[channel.id] || [];

    els.activeChannelName.textContent = `#${channel.name}`;
    els.activeChannelDesc.textContent = channel.description;
    els.activeChannelCount.textContent = `${messages.length} message${messages.length === 1 ? "" : "s"}`;
    els.messageInput.placeholder = `Message #${channel.name} (use @oncall or @username to mention)...`;

    const wasNearBottom =
      els.messageFeed.scrollHeight - els.messageFeed.scrollTop - els.messageFeed.clientHeight < 60;

    if (messages.length === 0) {
      els.messageFeed.innerHTML = `<div class="empty-state">No messages in #${escapeHtml(channel.name)} yet.</div>`;
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const msg of messages) {
      const mentions = detectMentions(msg.content);
      const isOncall = Boolean(msg.has_oncall || mentions.hasOncall);
      const cardClasses = ["message-card"];
      if (msg.is_ticket_notification) cardClasses.push("is-ticket");
      if (isOncall) {
        cardClasses.push("has-mention-oncall");
      } else if (mentions.hasUserMention) {
        cardClasses.push("has-mention-user");
      }

      const card = document.createElement("article");
      card.className = cardClasses.join(" ");

      const formattedTime = formatTimestamp(msg.created_at);
      const avatarText = msg.is_ticket_notification ? "8A" : getInitials(msg.author);

      let bodyHtml = "";
      if (msg.is_ticket_notification) {
        const cat = msg.ticket_category || "Other";
        const prio = msg.ticket_priority || "Low";
        const desc = msg.ticket_description || msg.content;
        bodyHtml = `
          <div class="message-text">${renderTextWithMentions(msg.content)}</div>
          <div class="ticket-embed">
            <div class="ticket-embed-top">
              <span class="ticket-id-code">${escapeHtml(msg.ticket_id || "")}</span>
              <span class="badge badge-priority-${prio.toLowerCase()}">${escapeHtml(prio)} Priority</span>
              <span class="badge badge-category badge-category-${cat.toLowerCase()}">${escapeHtml(cat)}</span>
              ${isOncall ? '<span class="mention-oncall">@oncall</span>' : ""}
            </div>
            <div class="ticket-embed-desc">${escapeHtml(desc)}</div>
          </div>
        `;
      } else {
        bodyHtml = `<div class="message-text">${renderTextWithMentions(msg.content)}</div>`;
      }

      card.innerHTML = `
        <div class="message-avatar" aria-hidden="true">${escapeHtml(avatarText)}</div>
        <div class="message-body">
          <div class="message-meta">
            <span class="message-author">${escapeHtml(msg.author)}</span>
            <time class="message-timestamp" datetime="${escapeHtml(msg.created_at)}" title="${escapeHtml(msg.created_at)}">${escapeHtml(formattedTime)}</time>
            ${msg.is_ticket_notification ? '<span class="auto-ticket-tag">Auto-Triaged Ticket</span>' : ""}
            ${isOncall ? '<span class="oncall-alert-tag">@oncall Escalation</span>' : ""}
          </div>
          ${bodyHtml}
        </div>
      `;

      fragment.appendChild(card);
    }

    els.messageFeed.innerHTML = "";
    els.messageFeed.appendChild(fragment);

    if (scrollToBottom || wasNearBottom) {
      els.messageFeed.scrollTop = els.messageFeed.scrollHeight;
    }
  }

  function getFilteredTickets() {
    const query = appState.searchQuery.trim().toLowerCase();
    return appState.tickets.filter((ticket) => {
      if (appState.priorityFilter !== "All" && ticket.priority !== appState.priorityFilter) {
        return false;
      }
      if (appState.statusFilter !== "All" && ticket.status !== appState.statusFilter) {
        return false;
      }
      if (query) {
        const haystack = `${ticket.ticket_id} ${ticket.description} ${ticket.author} ${ticket.category}`.toLowerCase();
        if (!haystack.includes(query)) {
          return false;
        }
      }
      return true;
    });
  }

  function renderTriageDashboard() {
    const tickets = appState.tickets;
    const highCount = tickets.filter((t) => t.priority === "High").length;
    const medCount = tickets.filter((t) => t.priority === "Medium").length;
    const lowCount = tickets.filter((t) => t.priority === "Low").length;

    els.kpiHighCount.textContent = String(highCount);
    els.kpiMediumCount.textContent = String(medCount);
    els.kpiLowCount.textContent = String(lowCount);
    els.kpiTotalCount.textContent = String(tickets.length);

    const visibleTickets = getFilteredTickets();

    if (visibleTickets.length === 0) {
      const msg = tickets.length === 0
        ? "No tickets in the triage queue yet."
        : "No tickets match the current filters.";
      els.ticketQueue.innerHTML = `<div class="empty-state">${escapeHtml(msg)}</div>`;
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const ticket of visibleTickets) {
      const prioLower = ticket.priority.toLowerCase();
      const catLower = ticket.category.toLowerCase();
      const statusSlug = ticket.status.toLowerCase().replace(/\s+/g, "-");
      const row = document.createElement("article");
      row.className = `ticket-row priority-${prioLower}`;

      row.innerHTML = `
        <div class="ticket-row-top">
          <div class="ticket-row-badges">
            <span class="ticket-id-code">${escapeHtml(ticket.ticket_id)}</span>
            <span class="badge badge-priority-${prioLower}">${escapeHtml(ticket.priority)}</span>
            <span class="badge badge-category badge-category-${catLower}">${escapeHtml(ticket.category)}</span>
            <span class="badge-status badge-status-${statusSlug}">${escapeHtml(ticket.status)}</span>
            ${ticket.priority === "High" ? '<span class="mention-oncall">@oncall</span>' : ""}
          </div>
          <div class="status-controls">
            <label class="sr-only" for="status-${escapeHtml(ticket.ticket_id)}">Status for ${escapeHtml(ticket.ticket_id)}</label>
            <select id="status-${escapeHtml(ticket.ticket_id)}" class="status-select" data-ticket-id="${escapeHtml(ticket.ticket_id)}">
              <option value="Open"${ticket.status === "Open" ? " selected" : ""}>Open</option>
              <option value="In Progress"${ticket.status === "In Progress" ? " selected" : ""}>In Progress</option>
              <option value="Resolved"${ticket.status === "Resolved" ? " selected" : ""}>Resolved</option>
            </select>
          </div>
        </div>
        <p class="ticket-row-desc">${escapeHtml(ticket.description)}</p>
        <div class="ticket-row-meta">
          <div class="ticket-meta-left">
            <span>Reporter: <strong>${escapeHtml(ticket.author)}</strong></span>
            <span>Submitted: <time datetime="${escapeHtml(ticket.created_at)}" title="${escapeHtml(ticket.created_at)}">${escapeHtml(formatTimestamp(ticket.created_at))}</time></span>
          </div>
          <button type="button" class="channel-route-link" data-jump-channel="${escapeHtml(ticket.channel_id)}">
            Posted in #${escapeHtml(ticket.channel_id)} &rarr;
          </button>
        </div>
      `;

      const selectEl = row.querySelector(".status-select");
      selectEl.addEventListener("change", async (e) => {
        const newStatus = e.target.value;
        const previousStatus = ticket.status;
        selectEl.disabled = true;
        try {
          await apiUpdateTicketStatus(ticket.ticket_id, newStatus);
          await refreshState(true);
        } catch (err) {
          selectEl.value = previousStatus;
          showFeedback(escapeHtml(err.message), true);
        } finally {
          selectEl.disabled = false;
        }
      });

      const jumpBtn = row.querySelector(".channel-route-link");
      jumpBtn.addEventListener("click", () => {
        switchTab("channels");
        selectChannel(ticket.channel_id);
      });

      fragment.appendChild(row);
    }

    els.ticketQueue.innerHTML = "";
    els.ticketQueue.appendChild(fragment);
  }

  // =========================================================================
  // INTERACTIONS
  // =========================================================================
  function switchTab(tabName) {
    appState.activeTab = tabName;
    const showChannels = tabName === "channels";

    els.tabChannels.classList.toggle("is-active", showChannels);
    els.tabChannels.setAttribute("aria-selected", String(showChannels));
    els.tabChannels.setAttribute("tabindex", showChannels ? "0" : "-1");

    els.tabTriage.classList.toggle("is-active", !showChannels);
    els.tabTriage.setAttribute("aria-selected", String(!showChannels));
    els.tabTriage.setAttribute("tabindex", !showChannels ? "0" : "-1");

    els.viewChannels.hidden = !showChannels;
    els.viewTriage.hidden = showChannels;

    if (showChannels) {
      markChannelRead(appState.activeChannelId);
      renderChannelSidebar();
      els.messageFeed.scrollTop = els.messageFeed.scrollHeight;
    }
  }

  function markChannelRead(channelId) {
    const len = (appState.messagesByChannel[channelId] || []).length;
    if (!appState.seenCountByChannel) {
      appState.seenCountByChannel = {};
    }
    appState.seenCountByChannel[channelId] = len;
    appState.unreadByChannel[channelId] = 0;
  }

  function selectChannel(channelId) {
    appState.draftsByChannel[appState.activeChannelId] = els.messageInput.value;
    appState.activeChannelId = channelId;
    markChannelRead(channelId);
    els.messageInput.value = appState.draftsByChannel[channelId] || "";
    hideChannelError();
    renderChannelSidebar();
    renderActiveChannelMessages(true);
  }

  function updateRoutingPreview() {
    const val = els.ticketDescription.value;
    els.ticketCharCount.textContent = `${val.length} / 2000`;
    const preview = triagePreview(val);
    els.previewCategory.textContent = preview.category;
    els.previewPriority.textContent = preview.priority;
    els.previewChannel.textContent = `#${preview.channel_id}`;
  }

  function showFeedback(htmlContent, isError = false) {
    els.triageFeedback.hidden = false;
    els.triageFeedback.classList.toggle("is-error", isError);
    els.triageFeedback.innerHTML = htmlContent;
  }

  els.tabChannels.addEventListener("click", () => switchTab("channels"));
  els.tabTriage.addEventListener("click", () => switchTab("triage"));

  // Keyboard navigation for tabs (Left/Right arrows)
  [els.tabChannels, els.tabTriage].forEach((tabEl) => {
    tabEl.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        const nextTab = appState.activeTab === "channels" ? "triage" : "channels";
        switchTab(nextTab);
        (nextTab === "channels" ? els.tabChannels : els.tabTriage).focus();
      }
    });
  });

  // Keyboard navigation for channels (Up/Down arrows)
  els.channelList.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const idx = appState.channels.findIndex((c) => c.id === appState.activeChannelId);
    if (idx === -1) return;
    const delta = e.key === "ArrowDown" ? 1 : -1;
    const nextIdx = (idx + delta + appState.channels.length) % appState.channels.length;
    const nextId = appState.channels[nextIdx].id;
    selectChannel(nextId);
    const btn = els.channelList.querySelector(`[data-channel-id="${nextId}"]`);
    if (btn) btn.focus();
  });

  els.channelErrorDismiss.addEventListener("click", hideChannelError);
  els.ticketDescription.addEventListener("input", updateRoutingPreview);

  els.priorityFilterPills.forEach((pill) => {
    pill.addEventListener("click", () => {
      appState.priorityFilter = pill.dataset.priorityFilter || "All";
      els.priorityFilterPills.forEach((p) => p.classList.toggle("is-active", p === pill));
      renderTriageDashboard();
    });
  });

  els.queueStatusFilter.addEventListener("change", () => {
    appState.statusFilter = els.queueStatusFilter.value;
    renderTriageDashboard();
  });

  els.queueSearchInput.addEventListener("input", () => {
    appState.searchQuery = els.queueSearchInput.value;
    renderTriageDashboard();
  });

  els.messageForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (appState.isSendingMessage) return;
    hideChannelError();

    const author = els.messageAuthor.value.trim() || "Alex Rivera";
    const content = els.messageInput.value.trim();
    if (!content) return;

    appState.isSendingMessage = true;
    els.sendMessageBtn.disabled = true;
    try {
      await apiPostMessage(
        appState.activeChannelId,
        author,
        content,
        generateClientRequestId()
      );
      els.messageInput.value = "";
      appState.draftsByChannel[appState.activeChannelId] = "";
      await refreshState(true);
      els.messageFeed.scrollTop = els.messageFeed.scrollHeight;
    } catch (err) {
      showChannelError(err.message || "Failed to send message.");
    } finally {
      appState.isSendingMessage = false;
      els.sendMessageBtn.disabled = false;
      els.messageInput.focus();
    }
  });

  els.ticketForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (appState.isSubmittingTicket) return;

    const author = els.ticketAuthor.value.trim() || "Jordan Lee";
    const description = els.ticketDescription.value.trim();
    if (!description) return;

    appState.isSubmittingTicket = true;
    els.submitTicketBtn.disabled = true;
    els.submitTicketBtn.textContent = "Triaging & Posting...";

    try {
      const result = await apiCreateTicket(author, description, generateClientRequestId());
      const ticket = result.ticket;
      els.ticketDescription.value = "";
      updateRoutingPreview();
      await refreshState(true);

      const oncallNote = ticket.priority === "High" ? " with <strong>@oncall</strong> alert" : "";
      showFeedback(
        `<div>Created <strong>${escapeHtml(ticket.ticket_id)}</strong> (${escapeHtml(ticket.priority)} &middot; ${escapeHtml(ticket.category)}) and published notification in <strong>#${escapeHtml(ticket.channel_id)}</strong>${oncallNote}.</div>
         <button type="button" class="btn-jump-channel" id="feedback-jump-btn">Open #${escapeHtml(ticket.channel_id)} in Channels (7A)</button>`
      );

      const jumpBtn = document.getElementById("feedback-jump-btn");
      if (jumpBtn) {
        jumpBtn.addEventListener("click", () => {
          switchTab("channels");
          selectChannel(ticket.channel_id);
        });
      }
    } catch (err) {
      showFeedback(escapeHtml(err.message), true);
    } finally {
      appState.isSubmittingTicket = false;
      els.submitTicketBtn.disabled = false;
      els.submitTicketBtn.textContent = "Submit Ticket";
    }
  });

  async function refreshState(forceRender = false) {
    try {
      const res = await apiFetchState();
      appState.pollDelayMs = BASE_POLL_MS;
      setConnectionStatus("synced", isFileMode ? "Local Shared Store" : "Shared DB Synced");
      if (res.modified && res.data) {
        applyServerState(res.data, res.etag, forceRender);
      }
    } catch (err) {
      appState.pollDelayMs = Math.min(MAX_POLL_MS, appState.pollDelayMs * 2);
      setConnectionStatus(
        appState.pollDelayMs >= MAX_POLL_MS ? "offline" : "reconnecting",
        appState.pollDelayMs >= MAX_POLL_MS ? "Connection Lost" : "Reconnecting..."
      );
    }
  }

  function schedulePoll() {
    if (isFileMode) return;
    if (appState.pollTimerId) {
      clearTimeout(appState.pollTimerId);
    }
    appState.pollTimerId = setTimeout(async () => {
      if (!appState.isSubmittingTicket && !appState.isSendingMessage && !document.hidden) {
        await refreshState(false);
      }
      schedulePoll();
    }, appState.pollDelayMs);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !isFileMode) {
      refreshState(false);
    }
  });

  // Bootstrap
  updateRoutingPreview();
  refreshState(true).then(() => {
    els.messageFeed.scrollTop = els.messageFeed.scrollHeight;
    schedulePoll();
  });

  if (isFileMode) {
    window.addEventListener("storage", (e) => {
      if (e.key === LOCAL_STORAGE_KEY) {
        refreshState(false);
      }
    });
  }
})();
