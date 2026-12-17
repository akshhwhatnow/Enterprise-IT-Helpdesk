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

  const LANGUAGE_LABELS = {
    en: "EN",
    hi: "HI",
    kn: "KN",
    ur: "UR",
  };

  const LANGUAGE_PLACEHOLDERS = {
    en: 'Describe your IT issue naturally (e.g., "VPN keeps dropping on Floor 3.")',
    hi: 'अपनी समस्या लिखें (उदा. "मेरा पासवर्ड रीसेट करें, खाता लॉक हो गया है")',
    kn: 'ನಿಮ್ಮ ಐಟಿ ಸಮಸ್ಯೆಯನ್ನು ವಿವರಿಸಿ (ಉದಾ. "ಇಡೀ ನೆಟ್‌ವರ್ಕ್ ಸ್ಥಗಿತಗೊಂಡಿದೆ")',
    ur: 'اپنا آئی ٹی مسئلہ درج کریں (مثلاً "انوائس پر دوہرا چارج آ گیا ہے")',
  };

  const PRIORITY_ORDER = { High: 0, Medium: 1, Low: 2 };
  const PUBLIC_ROUTES = new Set(["/", "/login", "/signup", "/forgot-password", "/reset-password"]);
  const PROTECTED_ROUTES = new Set(["/dashboard", "/channels", "/triage", "/profile"]);

  const BASE_POLL_MS = 3000;
  const MAX_POLL_MS = 15000;

  const appState = {
    authenticated: false,
    user: null,
    csrfToken: "",
    emailConfigured: false,
    triageRules: null,
    publicPage: "landing",
    authView: "dashboard", // "dashboard" | "channels" | "triage" | "profile"
    activeChannelId: "it-help",
    channels: CHANNELS,
    tickets: [],
    messagesByChannel: {
      "it-help": [],
      "network-ops": [],
      "access-password": [],
      "billing-software": [],
    },
    retentionPolicy: {
      retention_days: 90,
      warning_window_days: 14,
      expiring_soon_total: 0,
      expiring_by_channel: {},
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
    categoryFilter: "All",
    statusFilter: "All",
    searchQuery: "",
    etag: "",
    pollDelayMs: BASE_POLL_MS,
    pollTimerId: null,
    isSubmittingTicket: false,
    isSendingMessage: false,
    lastSyncSnapshot: "",
    adminUsers: [],
    adminAuditLogs: [],
  };

  const els = {
    publicShell: document.getElementById("public-shell"),
    appShell: document.getElementById("app-shell"),

    pageLanding: document.getElementById("page-landing"),
    pageLogin: document.getElementById("page-login"),
    pageSignup: document.getElementById("page-signup"),
    pageForgot: document.getElementById("page-forgot"),

    loginForm: document.getElementById("login-form"),
    loginEmail: document.getElementById("login-email"),
    loginPassword: document.getElementById("login-password"),
    loginTogglePw: document.getElementById("login-toggle-pw"),
    loginRemember: document.getElementById("login-remember"),
    loginError: document.getElementById("login-error"),
    loginSubmitBtn: document.getElementById("login-submit-btn"),

    signupForm: document.getElementById("signup-form"),
    signupName: document.getElementById("signup-name"),
    signupEmail: document.getElementById("signup-email"),
    signupPassword: document.getElementById("signup-password"),
    signupTogglePw: document.getElementById("signup-toggle-pw"),
    signupConfirm: document.getElementById("signup-confirm"),
    signupToggleConfirm: document.getElementById("signup-toggle-confirm"),
    signupTerms: document.getElementById("signup-terms"),
    signupError: document.getElementById("signup-error"),
    signupSubmitBtn: document.getElementById("signup-submit-btn"),
    signupPwBarFill: document.getElementById("signup-pw-bar-fill"),
    signupPwLabel: document.getElementById("signup-pw-label"),
    signupPwChecklist: document.getElementById("signup-pw-checklist"),
    signupMatchHint: document.getElementById("signup-match-hint"),

    forgotPanel: document.getElementById("forgot-panel"),
    resetPanel: document.getElementById("reset-panel"),
    forgotForm: document.getElementById("forgot-form"),
    forgotEmail: document.getElementById("forgot-email"),
    forgotFeedback: document.getElementById("forgot-feedback"),
    forgotSubmitBtn: document.getElementById("forgot-submit-btn"),
    switchToResetBtn: document.getElementById("switch-to-reset-btn"),
    switchToForgotBtn: document.getElementById("switch-to-forgot-btn"),
    resetForm: document.getElementById("reset-form"),
    resetToken: document.getElementById("reset-token"),
    resetNewPassword: document.getElementById("reset-new-password"),
    resetTogglePw: document.getElementById("reset-toggle-pw"),
    resetConfirmPassword: document.getElementById("reset-confirm-password"),
    resetFeedback: document.getElementById("reset-feedback"),
    resetSubmitBtn: document.getElementById("reset-submit-btn"),

    navDashboardBrand: document.getElementById("nav-dashboard-brand"),
    tabChannels: document.getElementById("tab-channels"),
    tabTriage: document.getElementById("tab-triage"),
    navChannelsCount: document.getElementById("nav-channels-count"),
    navTriageCount: document.getElementById("nav-triage-count"),
    syncStatus: document.getElementById("sync-status"),
    syncStatusText: document.getElementById("sync-status-text"),

    notificationsBtn: document.getElementById("notifications-btn"),
    notificationsBadge: document.getElementById("notifications-badge"),
    notificationsPopover: document.getElementById("notifications-popover"),
    notificationsList: document.getElementById("notifications-list"),

    profileMenuBtn: document.getElementById("profile-menu-btn"),
    profileDropdown: document.getElementById("profile-dropdown"),
    topbarUserAvatar: document.getElementById("topbar-user-avatar"),
    topbarUserName: document.getElementById("topbar-user-name"),
    topbarUserRole: document.getElementById("topbar-user-role"),
    dropdownUserName: document.getElementById("dropdown-user-name"),
    dropdownUserEmail: document.getElementById("dropdown-user-email"),
    menuDashboardBtn: document.getElementById("menu-dashboard-btn"),
    menuProfileBtn: document.getElementById("menu-profile-btn"),
    menuLogoutBtn: document.getElementById("menu-logout-btn"),

    viewDashboard: document.getElementById("view-dashboard"),
    viewChannels: document.getElementById("view-channels"),
    viewTriage: document.getElementById("view-triage"),
    viewProfile: document.getElementById("view-profile"),

    dashWelcomeName: document.getElementById("dash-welcome-name"),
    dashRoleSummary: document.getElementById("dash-role-summary"),
    dashOpenChannelsBtn: document.getElementById("dash-open-channels-btn"),
    dashOpenTriageBtn: document.getElementById("dash-open-triage-btn"),
    cardGotoChannelsBtn: document.getElementById("card-goto-channels-btn"),
    cardGotoTriageBtn: document.getElementById("card-goto-triage-btn"),
    dashHighCount: document.getElementById("dash-high-count"),
    dashActiveCount: document.getElementById("dash-active-count"),
    dashMessagesCount: document.getElementById("dash-messages-count"),
    dashExpiringCount: document.getElementById("dash-expiring-count"),
    dashChannelsSummary: document.getElementById("dash-channels-summary"),
    dashTicketsSummary: document.getElementById("dash-tickets-summary"),
    dashActivityFeed: document.getElementById("dash-activity-feed"),

    channelSidebar: document.getElementById("channel-sidebar"),
    sidebarBackdrop: document.getElementById("sidebar-backdrop"),
    sidebarCloseBtn: document.getElementById("sidebar-close-btn"),
    mobileChannelsToggle: document.getElementById("mobile-channels-toggle"),
    channelList: document.getElementById("channel-list"),
    activeChannelName: document.getElementById("active-channel-name"),
    activeChannelCount: document.getElementById("active-channel-count"),
    activeChannelDesc: document.getElementById("active-channel-desc"),
    retentionBanner: document.getElementById("retention-banner"),
    retentionBadge: document.getElementById("retention-badge"),
    retentionNoticeText: document.getElementById("retention-notice-text"),
    exportJsonBtn: document.getElementById("export-json-btn"),
    exportTxtBtn: document.getElementById("export-txt-btn"),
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
    ticketLanguage: document.getElementById("ticket-language"),
    ticketDescription: document.getElementById("ticket-description"),
    ticketCharCount: document.getElementById("ticket-char-count"),
    previewLanguage: document.getElementById("preview-language"),
    previewCategory: document.getElementById("preview-category"),
    previewPriority: document.getElementById("preview-priority"),
    previewChannel: document.getElementById("preview-channel"),
    submitTicketBtn: document.getElementById("submit-ticket-btn"),
    triageFeedback: document.getElementById("triage-feedback"),
    ticketQueue: document.getElementById("ticket-queue"),
    queueCategoryFilter: document.getElementById("queue-category-filter"),
    queueStatusFilter: document.getElementById("queue-status-filter"),
    queueSearchInput: document.getElementById("queue-search-input"),
    priorityFilterPills: Array.from(document.querySelectorAll("[data-priority-filter]")),

    profileAvatarLg: document.getElementById("profile-avatar-lg"),
    profileDisplayName: document.getElementById("profile-display-name"),
    profileRoleBadge: document.getElementById("profile-role-badge"),
    profileDisplayEmail: document.getElementById("profile-display-email"),
    profileMemberSince: document.getElementById("profile-member-since"),
    profileBackDashBtn: document.getElementById("profile-back-dash-btn"),
    profileLogoutBtn: document.getElementById("profile-logout-btn"),
    profileFeedback: document.getElementById("profile-feedback"),
    profileForm: document.getElementById("profile-form"),
    profileFullname: document.getElementById("profile-fullname"),
    profileEmailReadonly: document.getElementById("profile-email-readonly"),
    profileJobTitle: document.getElementById("profile-job-title"),
    profileDepartment: document.getElementById("profile-department"),
    profileLanguage: document.getElementById("profile-language"),
    profileNotifyMentions: document.getElementById("profile-notify-mentions"),
    profileNotifyRetention: document.getElementById("profile-notify-retention"),
    saveProfileBtn: document.getElementById("save-profile-btn"),

    passwordFeedback: document.getElementById("password-feedback"),
    changePasswordForm: document.getElementById("change-password-form"),
    cpCurrent: document.getElementById("cp-current"),
    cpNew: document.getElementById("cp-new"),
    cpConfirm: document.getElementById("cp-confirm"),
    changePasswordBtn: document.getElementById("change-password-btn"),

    adminGovernanceSection: document.getElementById("admin-governance-section"),
    adminPurgeBtn: document.getElementById("admin-purge-btn"),
    adminFeedback: document.getElementById("admin-feedback"),
    adminUsersTbody: document.getElementById("admin-users-tbody"),
    adminAuditList: document.getElementById("admin-audit-list"),
  };

  // =========================================================================
  // UTILITIES & MULTILINGUAL CLIENT PREVIEW
  // =========================================================================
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

  function escapeRegex(term) {
    return term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function normalizeForMatching(text) {
    return String(text || "").replace(/[\u200c\u200d\ufeff]/g, "").trim();
  }

  function hasKeyword(text, term) {
    const cleanTerm = normalizeForMatching(term).toLowerCase();
    if (!cleanTerm) return false;
    const escaped = escapeRegex(cleanTerm);
    const isAsciiOnly = /^[\x00-\x7f]+$/.test(cleanTerm);
    if (isAsciiOnly) {
      return new RegExp(`(?<![a-z0-9])${escaped}(?![a-z0-9])`, "i").test(text);
    }
    const scriptClass = "a-z0-9\\u0900-\\u097f\\u0c80-\\u0cff\\u0600-\\u06ff";
    if (cleanTerm.length <= 3) {
      return new RegExp(`(?<![${scriptClass}])${escaped}(?![${scriptClass}])`, "i").test(text);
    }
    return new RegExp(`(?<![${scriptClass}])${escaped}`, "i").test(text);
  }

  function triagePreview(description, language = "en") {
    const text = normalizeForMatching(description);
    const lang = (language || "en").toLowerCase();
    if (!text) {
      return { language: lang, category: "Other", priority: "Low", channel_id: "it-help" };
    }

    const rules = appState.triageRules;
    if (!rules) {
      return { language: lang, category: "Other", priority: "Low", channel_id: "it-help" };
    }

    const precedence = rules.category_precedence || ["Password", "Network", "Billing", "Software", "Other"];
    const scores = { Password: 0, Network: 0, Billing: 0, Software: 0, Other: 0 };

    const applyCatRules = (catRules) => {
      if (!catRules) return;
      for (const [category, entries] of Object.entries(catRules)) {
        for (const [term, weight] of entries) {
          if (hasKeyword(text, term)) {
            scores[category] += weight;
          }
        }
      }
    };

    applyCatRules(rules.english && rules.english.category_rules);
    if (lang !== "en" && rules.multilingual && rules.multilingual[lang]) {
      applyCatRules(rules.multilingual[lang].category_rules);
    }

    let bestCategory = "Other";
    let bestScore = 0;
    for (const cat of precedence) {
      if (cat === "Other") continue;
      if (scores[cat] > bestScore) {
        bestScore = scores[cat];
        bestCategory = cat;
      }
    }

    const langRules = lang !== "en" && rules.multilingual ? rules.multilingual[lang] : null;
    const highList = [
      ...((rules.english && rules.english.high_priority) || []),
      ...((langRules && langRules.high_priority) || []),
    ];
    const medList = [
      ...((rules.english && rules.english.medium_priority) || []),
      ...((langRules && langRules.medium_priority) || []),
    ];

    let priority = "Low";
    if (highList.some((term) => hasKeyword(text, term))) {
      priority = "High";
    } else if (medList.some((term) => hasKeyword(text, term))) {
      priority = "Medium";
    }

    return {
      language: lang,
      category: bestCategory,
      priority,
      channel_id: CHANNEL_MAP[bestCategory] || "it-help",
    };
  }

  function sortTicketsStrict(tickets) {
    return [...tickets].sort((a, b) => {
      const pDiff = (PRIORITY_ORDER[a.priority] ?? 9) - (PRIORITY_ORDER[b.priority] ?? 9);
      if (pDiff !== 0) return pDiff;
      return (b.seq ?? 0) - (a.seq ?? 0);
    });
  }

  function setAlertBanner(el, message, tone = "error") {
    if (!el) return;
    if (!message) {
      el.hidden = true;
      el.textContent = "";
      el.classList.remove("auth-alert-error", "auth-alert-success", "auth-alert-warning");
      return;
    }
    el.classList.remove("auth-alert-error", "auth-alert-success", "auth-alert-warning");
    if (tone === "error") el.classList.add("auth-alert-error");
    else if (tone === "success") el.classList.add("auth-alert-success");
    else if (tone === "warning") el.classList.add("auth-alert-warning");
    el.textContent = message;
    el.hidden = false;
  }

  function setConnectionStatus(mode, label) {
    els.syncStatus.classList.remove("is-reconnecting", "is-offline");
    if (mode === "reconnecting") els.syncStatus.classList.add("is-reconnecting");
    else if (mode === "offline") els.syncStatus.classList.add("is-offline");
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
  // API CLIENT (COOKIE SESSIONS + CSRF PROTECTION)
  // =========================================================================
  async function apiRequest(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const headers = { ...(options.headers || {}) };

    if (options.body !== undefined && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    if (method !== "GET" && method !== "HEAD" && appState.csrfToken) {
      headers["X-CSRF-Token"] = appState.csrfToken;
    }

    const resp = await fetch(url, {
      method,
      headers,
      credentials: "same-origin",
      cache: "no-store",
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });

    if (resp.status === 304) {
      return { status: 304, data: null, headers: resp.headers };
    }

    let data = {};
    const text = await resp.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = { error: text };
      }
    }

    if (resp.status === 401 && appState.authenticated) {
      handleSessionExpired();
      throw new Error(data.error || "Session expired. Please sign in again.");
    }

    if (!resp.ok) {
      throw new Error(data.error || `Request failed (HTTP ${resp.status})`);
    }
    return { status: resp.status, data, headers: resp.headers };
  }

  function handleSessionExpired() {
    stopPollTimer();
    appState.authenticated = false;
    appState.user = null;
    appState.csrfToken = "";
    appState.etag = "";
    appState.lastSyncSnapshot = "";
    renderShellVisibility();
    navigateTo("/login", { replace: true });
    setAlertBanner(els.loginError, "Your session has expired. Please sign in again.", "warning");
  }

  // =========================================================================
  // ROUTER (PUBLIC & PROTECTED VIEWS)
  // =========================================================================
  function navigateTo(path, { replace = false } = {}) {
    const url = new URL(path, window.location.origin);
    const targetPath = url.pathname;

    if (!appState.authenticated && PROTECTED_ROUTES.has(targetPath)) {
      const loginUrl = "/login";
      if (replace) history.replaceState(null, "", loginUrl);
      else history.pushState(null, "", loginUrl);
      showPublicPage("login");
      return;
    }

    if (appState.authenticated && PUBLIC_ROUTES.has(targetPath)) {
      if (replace) history.replaceState(null, "", "/dashboard");
      else history.pushState(null, "", "/dashboard");
      showAuthView("dashboard");
      return;
    }

    const fullDest = url.pathname + url.search + url.hash;
    if (replace) history.replaceState(null, "", fullDest);
    else if (window.location.pathname + window.location.search !== fullDest) {
      history.pushState(null, "", fullDest);
    }

    applyRoute(url.pathname, url.searchParams);
  }

  function applyRoute(pathname, searchParams) {
    if (!appState.authenticated) {
      renderShellVisibility();
      if (pathname === "/login") showPublicPage("login");
      else if (pathname === "/signup") showPublicPage("signup");
      else if (pathname === "/forgot-password") {
        showPublicPage("forgot");
        toggleForgotMode("forgot");
      } else if (pathname === "/reset-password") {
        showPublicPage("forgot");
        toggleForgotMode("reset");
        const tokenParam = searchParams.get("token");
        if (tokenParam) els.resetToken.value = tokenParam;
      } else {
        showPublicPage("landing");
      }
      return;
    }

    renderShellVisibility();
    if (pathname === "/channels") showAuthView("channels");
    else if (pathname === "/triage") showAuthView("triage");
    else if (pathname === "/profile") showAuthView("profile");
    else showAuthView("dashboard");
  }

  function renderShellVisibility() {
    els.publicShell.hidden = appState.authenticated;
    els.appShell.hidden = !appState.authenticated;
  }

  function showPublicPage(pageName) {
    appState.publicPage = pageName;
    els.pageLanding.hidden = pageName !== "landing";
    els.pageLogin.hidden = pageName !== "login";
    els.pageSignup.hidden = pageName !== "signup";
    els.pageForgot.hidden = pageName !== "forgot";
  }

  function toggleForgotMode(mode) {
    const isReset = mode === "reset";
    els.forgotPanel.hidden = isReset;
    els.resetPanel.hidden = !isReset;
  }

  function showAuthView(viewName) {
    appState.authView = viewName;
    closePopovers();
    closeMobileSidebar();

    els.viewDashboard.hidden = viewName !== "dashboard";
    els.viewChannels.hidden = viewName !== "channels";
    els.viewTriage.hidden = viewName !== "triage";
    els.viewProfile.hidden = viewName !== "profile";

    const isChannels = viewName === "channels";
    const isTriage = viewName === "triage";

    els.tabChannels.classList.toggle("is-active", isChannels);
    els.tabChannels.setAttribute("aria-selected", String(isChannels));
    els.tabChannels.setAttribute("tabindex", isChannels ? "0" : "-1");

    els.tabTriage.classList.toggle("is-active", isTriage);
    els.tabTriage.setAttribute("aria-selected", String(isTriage));
    els.tabTriage.setAttribute("tabindex", isTriage ? "0" : "-1");

    if (isChannels) {
      markChannelRead(appState.activeChannelId);
      renderChannelSidebar();
      renderRetentionBanner();
      els.messageFeed.scrollTop = els.messageFeed.scrollHeight;
    } else if (viewName === "profile") {
      renderProfileView();
      if (appState.user && appState.user.role === "Admin") {
        loadAdminGovernanceData();
      }
    }
  }

  // =========================================================================
  // AUTHENTICATION FLOWS
  // =========================================================================
  function setupPasswordToggle(buttonEl, inputEl) {
    if (!buttonEl || !inputEl) return;
    buttonEl.addEventListener("click", () => {
      const show = inputEl.type === "password";
      inputEl.type = show ? "text" : "password";
      buttonEl.textContent = show ? "Hide" : "Show";
      buttonEl.setAttribute("aria-pressed", String(show));
    });
  }

  function evaluatePasswordStrength(pw) {
    const checks = {
      len: pw.length >= 8,
      upper: /[A-Z]/.test(pw),
      lower: /[a-z]/.test(pw),
      digit: /[0-9]/.test(pw),
      special: /[^a-zA-Z0-9\s]/.test(pw),
    };
    const score = Object.values(checks).filter(Boolean).length;
    return { checks, score };
  }

  function updateSignupPasswordUI() {
    const pw = els.signupPassword.value;
    const { checks, score } = evaluatePasswordStrength(pw);

    for (const li of els.signupPwChecklist.querySelectorAll("li[data-req]")) {
      const key = li.dataset.req;
      li.classList.toggle("is-met", Boolean(checks[key]));
    }

    els.signupPwBarFill.classList.remove("is-weak", "is-fair", "is-strong");
    if (!pw) {
      els.signupPwLabel.textContent = "Password requirements";
    } else if (score <= 2) {
      els.signupPwBarFill.classList.add("is-weak");
      els.signupPwLabel.textContent = "Weak password";
    } else if (score <= 4) {
      els.signupPwBarFill.classList.add("is-fair");
      els.signupPwLabel.textContent = "Fair — finish all requirements";
    } else {
      els.signupPwBarFill.classList.add("is-strong");
      els.signupPwLabel.textContent = "Strong password";
    }

    const confirmVal = els.signupConfirm.value;
    els.signupMatchHint.classList.remove("is-error", "is-ok");
    if (!confirmVal) {
      els.signupMatchHint.textContent = "";
    } else if (confirmVal === pw) {
      els.signupMatchHint.textContent = "Passwords match";
      els.signupMatchHint.classList.add("is-ok");
    } else {
      els.signupMatchHint.textContent = "Passwords do not match";
      els.signupMatchHint.classList.add("is-error");
    }
  }

  async function onAuthenticatedSession(payload) {
    appState.authenticated = true;
    appState.user = payload.user;
    appState.csrfToken = payload.csrf_token || "";
    if (payload.triage_rules) {
      appState.triageRules = payload.triage_rules;
    }
    syncUserIdentityFields();
    renderShellVisibility();
    await refreshState(true);
    schedulePoll();
  }

  function syncUserIdentityFields() {
    const user = appState.user;
    if (!user) return;
    const initials = getInitials(user.full_name);
    const isAdmin = user.role === "Admin";

    els.topbarUserAvatar.textContent = initials;
    els.topbarUserName.textContent = user.full_name;
    els.topbarUserRole.textContent = user.role;
    els.topbarUserRole.className = `role-pill ${isAdmin ? "role-pill-admin" : "role-pill-member"}`;

    els.dropdownUserName.textContent = user.full_name;
    els.dropdownUserEmail.textContent = user.email;

    els.messageAuthor.value = user.full_name;
    els.ticketAuthor.value = user.full_name;
    els.ticketAuthor.readOnly = !isAdmin;

    if (user.preferred_language && els.ticketLanguage.value !== user.preferred_language) {
      els.ticketLanguage.value = user.preferred_language;
      applyTicketLanguageDirection();
    }
  }

  // =========================================================================
  // STATE SYNC, RETENTION & RENDERING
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
      if (ch.id === appState.activeChannelId && appState.authView === "channels") {
        appState.seenCountByChannel[ch.id] = currentLen;
        appState.unreadByChannel[ch.id] = 0;
      } else if (currentLen > prevLen) {
        appState.unreadByChannel[ch.id] = (appState.unreadByChannel[ch.id] || 0) + (currentLen - prevLen);
        appState.seenCountByChannel[ch.id] = currentLen;
      }
    }
  }

  function applyServerState(data, etag = "", forceRender = false) {
    if (etag) appState.etag = etag;
    if (data.triage_rules) appState.triageRules = data.triage_rules;

    const sortedTickets = sortTicketsStrict(data.tickets || []);
    const messagesByChannel = data.messages_by_channel || appState.messagesByChannel;
    const retentionPolicy = data.retention_policy || appState.retentionPolicy;

    const snapshot = JSON.stringify({
      tickets: sortedTickets,
      messages_by_channel: messagesByChannel,
      retention_policy: retentionPolicy,
    });
    if (!forceRender && snapshot === appState.lastSyncSnapshot) {
      return;
    }
    appState.lastSyncSnapshot = snapshot;
    appState.channels = data.channels || CHANNELS;
    appState.tickets = sortedTickets;
    appState.messagesByChannel = messagesByChannel;
    appState.retentionPolicy = retentionPolicy;

    updateUnreadCounts(messagesByChannel);
    renderAll();
  }

  function renderAll() {
    if (!appState.authenticated) return;
    renderTopNavCounts();
    renderNotifications();
    renderDashboardOverview();
    renderChannelSidebar();
    renderRetentionBanner();
    renderActiveChannelMessages();
    renderTriageDashboard();
    updateRoutingPreview();
    if (appState.authView === "profile") {
      renderProfileView();
    }
  }

  function renderTopNavCounts() {
    const totalMessages = Object.values(appState.messagesByChannel).reduce(
      (sum, list) => sum + (Array.isArray(list) ? list.length : 0),
      0
    );
    els.navChannelsCount.textContent = String(totalMessages);
    els.navTriageCount.textContent = String(appState.tickets.length);
  }

  function renderNotifications() {
    const alerts = [];
    const highOpen = appState.tickets.filter((t) => t.priority === "High" && t.status !== "Resolved");
    for (const t of highOpen.slice(0, 5)) {
      alerts.push({
        type: "oncall",
        title: `@oncall ${t.ticket_id} (${t.category})`,
        sub: t.description.slice(0, 88) + (t.description.length > 88 ? "..." : ""),
        action: () => {
          navigateTo("/channels");
          selectChannel(t.channel_id);
        },
      });
    }

    const expMap = (appState.retentionPolicy && appState.retentionPolicy.expiring_by_channel) || {};
    for (const ch of appState.channels) {
      const info = expMap[ch.id];
      if (info && info.count > 0) {
        alerts.push({
          type: "retention",
          title: `90-Day Retention: #${ch.name}`,
          sub: `${info.count} message(s) expiring within ${info.oldest_expires_in_days} day(s). Export recommended.`,
          action: () => {
            navigateTo("/channels");
            selectChannel(ch.id);
          },
        });
      }
    }

    if (alerts.length > 0) {
      els.notificationsBadge.textContent = String(alerts.length);
      els.notificationsBadge.hidden = false;
    } else {
      els.notificationsBadge.hidden = true;
    }

    els.notificationsList.innerHTML = "";
    if (alerts.length === 0) {
      els.notificationsList.innerHTML = '<div class="empty-state">No active incident or retention alerts.</div>';
      return;
    }

    for (const item of alerts) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "popover-item";
      btn.innerHTML = `
        <span class="popover-item-title">${escapeHtml(item.title)}</span>
        <span class="popover-item-sub">${escapeHtml(item.sub)}</span>
      `;
      btn.addEventListener("click", () => {
        closePopovers();
        item.action();
      });
      els.notificationsList.appendChild(btn);
    }
  }

  function renderDashboardOverview() {
    const user = appState.user;
    if (!user) return;
    els.dashWelcomeName.textContent = user.full_name;
    els.dashRoleSummary.textContent =
      user.role === "Admin"
        ? "Role: Administrator — Full access to ticket status management, all channels, retention cleanup, and user role governance."
        : "Role: Member — Submit multilingual IT tickets, collaborate in incident channels, and export channel logs.";

    const highCount = appState.tickets.filter((t) => t.priority === "High").length;
    const activeCount = appState.tickets.filter((t) => t.status !== "Resolved").length;
    const totalMessages = Object.values(appState.messagesByChannel).reduce(
      (sum, list) => sum + (Array.isArray(list) ? list.length : 0),
      0
    );
    const expiringTotal = (appState.retentionPolicy && appState.retentionPolicy.expiring_soon_total) || 0;

    els.dashHighCount.textContent = String(highCount);
    els.dashActiveCount.textContent = String(activeCount);
    els.dashMessagesCount.textContent = String(totalMessages);
    els.dashExpiringCount.textContent = String(expiringTotal);

    els.dashChannelsSummary.innerHTML = appState.channels
      .map((ch) => {
        const len = (appState.messagesByChannel[ch.id] || []).length;
        return `<span class="dash-mini-chip">#${escapeHtml(ch.name)}: ${len}</span>`;
      })
      .join("");

    const cats = ["Network", "Password", "Software", "Billing", "Other"];
    els.dashTicketsSummary.innerHTML = cats
      .map((cat) => {
        const count = appState.tickets.filter((t) => t.category === cat).length;
        return `<span class="dash-mini-chip">${escapeHtml(cat)}: ${count}</span>`;
      })
      .join("");

    els.dashActivityFeed.innerHTML = "";
    const expMap = (appState.retentionPolicy && appState.retentionPolicy.expiring_by_channel) || {};
    const items = [];

    for (const ch of appState.channels) {
      const info = expMap[ch.id];
      if (info && info.count > 0) {
        items.push({
          cls: "activity-item activity-item-alert",
          title: `Retention Notice — #${ch.name}`,
          desc: `${info.count} message(s) will be deleted in ${info.oldest_expires_in_days} day(s) under the 90-day policy.`,
          btnLabel: "Review & Export",
          onClick: () => {
            navigateTo("/channels");
            selectChannel(ch.id);
          },
        });
      }
    }

    for (const t of appState.tickets.filter((x) => x.priority === "High").slice(0, 4)) {
      items.push({
        cls: "activity-item activity-item-oncall",
        title: `${t.ticket_id} · ${t.category} · @oncall`,
        desc: t.description,
        btnLabel: `Open #${t.channel_id}`,
        onClick: () => {
          navigateTo("/channels");
          selectChannel(t.channel_id);
        },
      });
    }

    if (items.length === 0) {
      els.dashActivityFeed.innerHTML = '<div class="empty-state">All systems nominal. No urgent escalations or expiring messages.</div>';
      return;
    }

    for (const item of items) {
      const div = document.createElement("div");
      div.className = item.cls;
      div.innerHTML = `
        <div>
          <strong>${escapeHtml(item.title)}</strong>
          <div class="popover-item-sub">${escapeHtml(item.desc)}</div>
        </div>
        <button type="button" class="channel-route-link">${escapeHtml(item.btnLabel)}</button>
      `;
      div.querySelector("button").addEventListener("click", item.onClick);
      els.dashActivityFeed.appendChild(div);
    }
  }

  function renderChannelSidebar() {
    els.channelList.innerHTML = "";
    for (const ch of appState.channels) {
      const msgs = appState.messagesByChannel[ch.id] || [];
      const hasOncall = msgs.some((m) => m.has_oncall || detectMentions(m.content).hasOncall);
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
      btn.addEventListener("click", () => {
        selectChannel(ch.id);
        closeMobileSidebar();
      });
      li.appendChild(btn);
      els.channelList.appendChild(li);
    }
  }

  function renderRetentionBanner() {
    const channel = appState.channels.find((c) => c.id === appState.activeChannelId) || CHANNELS[0];
    const policy = appState.retentionPolicy || { retention_days: 90, expiring_by_channel: {} };
    const days = policy.retention_days || 90;
    const expInfo = (policy.expiring_by_channel && policy.expiring_by_channel[channel.id]) || null;

    if (expInfo && expInfo.count > 0) {
      els.retentionBanner.classList.add("is-expiring");
      els.retentionBadge.textContent = "Deletion Warning";
      els.retentionNoticeText.textContent =
        `${expInfo.count} message(s) in #${channel.name} will be automatically deleted within ${expInfo.oldest_expires_in_days} day(s) (${days}-day retention policy). Export important chats now.`;
    } else {
      els.retentionBanner.classList.remove("is-expiring");
      els.retentionBadge.textContent = `${days}-Day Retention`;
      els.retentionNoticeText.textContent =
        `All messages in #${channel.name} are automatically deleted after ${days} days. Export important chats before deletion.`;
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
      if (isOncall) cardClasses.push("has-mention-oncall");
      else if (mentions.hasUserMention) cardClasses.push("has-mention-user");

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
      if (appState.categoryFilter !== "All" && ticket.category !== appState.categoryFilter) {
        return false;
      }
      if (appState.statusFilter !== "All" && ticket.status !== appState.statusFilter) {
        return false;
      }
      if (query) {
        const haystack = `${ticket.ticket_id} ${ticket.description} ${ticket.author} ${ticket.category} ${ticket.language || "en"}`.toLowerCase();
        if (!haystack.includes(query)) return false;
      }
      return true;
    });
  }

  function renderTriageDashboard() {
    const tickets = appState.tickets;
    const isAdmin = appState.user && appState.user.role === "Admin";

    els.kpiHighCount.textContent = String(tickets.filter((t) => t.priority === "High").length);
    els.kpiMediumCount.textContent = String(tickets.filter((t) => t.priority === "Medium").length);
    els.kpiLowCount.textContent = String(tickets.filter((t) => t.priority === "Low").length);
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
      const langCode = (ticket.language || "en").toUpperCase();
      const row = document.createElement("article");
      row.className = `ticket-row priority-${prioLower}`;

      const statusControlHtml = isAdmin
        ? `<label class="sr-only" for="status-${escapeHtml(ticket.ticket_id)}">Status for ${escapeHtml(ticket.ticket_id)}</label>
           <select id="status-${escapeHtml(ticket.ticket_id)}" class="status-select" data-ticket-id="${escapeHtml(ticket.ticket_id)}">
             <option value="Open"${ticket.status === "Open" ? " selected" : ""}>Open</option>
             <option value="In Progress"${ticket.status === "In Progress" ? " selected" : ""}>In Progress</option>
             <option value="Resolved"${ticket.status === "Resolved" ? " selected" : ""}>Resolved</option>
           </select>`
        : `<span class="status-readonly-note">Managed by Admin</span>`;

      row.innerHTML = `
        <div class="ticket-row-top">
          <div class="ticket-row-badges">
            <span class="ticket-id-code">${escapeHtml(ticket.ticket_id)}</span>
            <span class="badge badge-priority-${prioLower}">${escapeHtml(ticket.priority)}</span>
            <span class="badge badge-category badge-category-${catLower}">${escapeHtml(ticket.category)}</span>
            <span class="badge-status badge-status-${statusSlug}">${escapeHtml(ticket.status)}</span>
            <span class="lang-chip" title="Intake language">${escapeHtml(langCode)}</span>
            ${ticket.priority === "High" ? '<span class="mention-oncall">@oncall</span>' : ""}
          </div>
          <div class="status-controls">${statusControlHtml}</div>
        </div>
        <p class="ticket-row-desc" dir="${langCode === "UR" ? "rtl" : "ltr"}">${escapeHtml(ticket.description)}</p>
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

      if (isAdmin) {
        const selectEl = row.querySelector(".status-select");
        selectEl.addEventListener("change", async (e) => {
          const newStatus = e.target.value;
          const previousStatus = ticket.status;
          selectEl.disabled = true;
          try {
            await apiRequest(`/api/tickets/${encodeURIComponent(ticket.ticket_id)}/status`, {
              method: "PATCH",
              body: { status: newStatus },
            });
            await refreshState(true);
          } catch (err) {
            selectEl.value = previousStatus;
            showFeedback(escapeHtml(err.message), true);
          } finally {
            selectEl.disabled = false;
          }
        });
      }

      row.querySelector(".channel-route-link").addEventListener("click", () => {
        navigateTo("/channels");
        selectChannel(ticket.channel_id);
      });

      fragment.appendChild(row);
    }

    els.ticketQueue.innerHTML = "";
    els.ticketQueue.appendChild(fragment);
  }

  function renderProfileView() {
    const user = appState.user;
    if (!user) return;
    const isAdmin = user.role === "Admin";

    els.profileAvatarLg.textContent = getInitials(user.full_name);
    els.profileDisplayName.textContent = user.full_name;
    els.profileRoleBadge.textContent = user.role;
    els.profileRoleBadge.className = `role-pill ${isAdmin ? "role-pill-admin" : "role-pill-member"}`;
    els.profileDisplayEmail.textContent = user.email;
    els.profileMemberSince.textContent = `Account created ${formatTimestamp(user.created_at)}`;

    els.profileFullname.value = user.full_name;
    els.profileEmailReadonly.value = user.email;
    els.profileJobTitle.value = user.job_title || "";
    els.profileDepartment.value = user.department || "";
    els.profileLanguage.value = user.preferred_language || "en";
    els.profileNotifyMentions.checked = Boolean(user.notify_mentions);
    els.profileNotifyRetention.checked = Boolean(user.notify_retention);

    els.adminGovernanceSection.hidden = !isAdmin;
  }

  async function loadAdminGovernanceData() {
    if (!appState.user || appState.user.role !== "Admin") return;
    try {
      const [usersRes, auditRes] = await Promise.all([
        apiRequest("/api/admin/users"),
        apiRequest("/api/admin/audit"),
      ]);
      appState.adminUsers = usersRes.data.users || [];
      appState.adminAuditLogs = auditRes.data.logs || [];
      renderAdminGovernance();
    } catch (err) {
      setAlertBanner(els.adminFeedback, err.message, "error");
    }
  }

  function renderAdminGovernance() {
    els.adminUsersTbody.innerHTML = "";
    for (const u of appState.adminUsers) {
      const tr = document.createElement("tr");
      const isSelf = appState.user && u.id === appState.user.id;
      tr.innerHTML = `
        <td><strong>${escapeHtml(u.full_name)}</strong>${isSelf ? " (You)" : ""}</td>
        <td>${escapeHtml(u.email)}</td>
        <td>
          <select class="status-select admin-role-select" aria-label="Role for ${escapeHtml(u.email)}">
            <option value="Admin"${u.role === "Admin" ? " selected" : ""}>Admin</option>
            <option value="Member"${u.role === "Member" ? " selected" : ""}>Member</option>
          </select>
        </td>
        <td>
          <span class="badge-status ${u.is_active ? "badge-status-resolved" : "badge-status-in-progress"}">
            ${u.is_active ? "Active" : "Suspended"}
          </span>
        </td>
        <td>
          <button type="button" class="btn-export admin-active-btn"${isSelf ? " disabled" : ""}>
            ${u.is_active ? "Suspend" : "Activate"}
          </button>
        </td>
      `;

      const roleSel = tr.querySelector(".admin-role-select");
      roleSel.addEventListener("change", async (e) => {
        const nextRole = e.target.value;
        try {
          await apiRequest(`/api/admin/users/${u.id}/role`, {
            method: "PATCH",
            body: { role: nextRole },
          });
          setAlertBanner(els.adminFeedback, `Updated ${u.email} to ${nextRole}.`, "success");
          if (isSelf) {
            const me = await apiRequest("/api/auth/me");
            appState.user = me.data.user;
            syncUserIdentityFields();
          }
          await loadAdminGovernanceData();
        } catch (err) {
          roleSel.value = u.role;
          setAlertBanner(els.adminFeedback, err.message, "error");
        }
      });

      const activeBtn = tr.querySelector(".admin-active-btn");
      activeBtn.addEventListener("click", async () => {
        try {
          await apiRequest(`/api/admin/users/${u.id}/status`, {
            method: "PATCH",
            body: { is_active: !u.is_active },
          });
          setAlertBanner(els.adminFeedback, `Updated status for ${u.email}.`, "success");
          await loadAdminGovernanceData();
        } catch (err) {
          setAlertBanner(els.adminFeedback, err.message, "error");
        }
      });

      els.adminUsersTbody.appendChild(tr);
    }

    els.adminAuditList.innerHTML = "";
    if (appState.adminAuditLogs.length === 0) {
      els.adminAuditList.innerHTML = '<div class="empty-state">No audit events recorded yet.</div>';
      return;
    }
    for (const log of appState.adminAuditLogs) {
      const row = document.createElement("div");
      row.className = "audit-row";
      row.innerHTML = `
        <span><strong>${escapeHtml(log.action)}</strong> &middot; ${escapeHtml(log.actor_name)} &rarr; <code>${escapeHtml(log.target)}</code></span>
        <span class="message-timestamp">${escapeHtml(log.detail)} &middot; ${escapeHtml(formatTimestamp(log.created_at))}</span>
      `;
      els.adminAuditList.appendChild(row);
    }
  }

  // =========================================================================
  // CHANNEL EXPORT (.JSON / .TXT) & CHANNEL SWITCHING
  // =========================================================================
  async function exportCurrentChannel(format) {
    const channelId = appState.activeChannelId;
    hideChannelError();
    try {
      const resp = await fetch(
        `/api/channels/${encodeURIComponent(channelId)}/export?format=${encodeURIComponent(format)}`,
        { method: "GET", credentials: "same-origin", cache: "no-store" }
      );
      if (resp.status === 401) {
        handleSessionExpired();
        return;
      }
      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.error || `Export failed (HTTP ${resp.status})`);
      }
      const blob = await resp.blob();
      const disposition = resp.headers.get("Content-Disposition") || "";
      const match = /filename="([^"]+)"/i.exec(disposition);
      const filename = match ? match[1] : `${channelId}-history.${format}`;

      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      showChannelError(err.message || "Unable to export channel history.");
    }
  }

  function markChannelRead(channelId) {
    const len = (appState.messagesByChannel[channelId] || []).length;
    if (!appState.seenCountByChannel) appState.seenCountByChannel = {};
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
    renderRetentionBanner();
    renderActiveChannelMessages(true);
  }

  function applyTicketLanguageDirection() {
    const lang = els.ticketLanguage.value || "en";
    els.ticketDescription.dir = lang === "ur" ? "rtl" : "ltr";
    els.ticketDescription.placeholder = LANGUAGE_PLACEHOLDERS[lang] || LANGUAGE_PLACEHOLDERS.en;
  }

  function updateRoutingPreview() {
    const val = els.ticketDescription.value;
    const lang = els.ticketLanguage.value || "en";
    els.ticketCharCount.textContent = `${val.length} / 2000`;
    const preview = triagePreview(val, lang);
    els.previewLanguage.textContent = LANGUAGE_LABELS[lang] || lang.toUpperCase();
    els.previewCategory.textContent = preview.category;
    els.previewPriority.textContent = preview.priority;
    els.previewChannel.textContent = `#${preview.channel_id}`;
  }

  function showFeedback(htmlContent, isError = false) {
    els.triageFeedback.hidden = false;
    els.triageFeedback.classList.toggle("is-error", isError);
    els.triageFeedback.innerHTML = htmlContent;
  }

  // =========================================================================
  // POPOVERS, DRAWER & POLLING
  // =========================================================================
  function closePopovers() {
    els.notificationsPopover.hidden = true;
    els.notificationsBtn.setAttribute("aria-expanded", "false");
    els.profileDropdown.hidden = true;
    els.profileMenuBtn.setAttribute("aria-expanded", "false");
  }

  function openMobileSidebar() {
    els.channelSidebar.classList.add("is-open");
    els.sidebarBackdrop.classList.add("is-open");
    els.sidebarBackdrop.hidden = false;
  }

  function closeMobileSidebar() {
    els.channelSidebar.classList.remove("is-open");
    els.sidebarBackdrop.classList.remove("is-open");
    els.sidebarBackdrop.hidden = true;
  }

  async function refreshState(forceRender = false) {
    if (!appState.authenticated) return;
    try {
      const headers = {};
      if (appState.etag) headers["If-None-Match"] = appState.etag;
      const res = await apiRequest("/api/state", { headers });
      appState.pollDelayMs = BASE_POLL_MS;
      setConnectionStatus("synced", "Shared DB Synced");
      if (res.status !== 304 && res.data) {
        applyServerState(res.data, res.headers.get("ETag") || "", forceRender);
      }
    } catch (err) {
      if (!appState.authenticated || (err && err.name === "AbortError")) return;
      appState.pollDelayMs = Math.min(MAX_POLL_MS, appState.pollDelayMs * 2);
      setConnectionStatus(
        appState.pollDelayMs >= MAX_POLL_MS ? "offline" : "reconnecting",
        appState.pollDelayMs >= MAX_POLL_MS ? "Connection Lost" : "Reconnecting..."
      );
    }
  }

  function stopPollTimer() {
    if (appState.pollTimerId) {
      clearTimeout(appState.pollTimerId);
      appState.pollTimerId = null;
    }
  }

  function schedulePoll() {
    stopPollTimer();
    if (!appState.authenticated) return;
    appState.pollTimerId = setTimeout(async () => {
      if (
        appState.authenticated &&
        !appState.isSubmittingTicket &&
        !appState.isSendingMessage &&
        !document.hidden
      ) {
        await refreshState(false);
      }
      schedulePoll();
    }, appState.pollDelayMs);
  }

  // =========================================================================
  // EVENT BINDINGS
  // =========================================================================
  setupPasswordToggle(els.loginTogglePw, els.loginPassword);
  setupPasswordToggle(els.signupTogglePw, els.signupPassword);
  setupPasswordToggle(els.signupToggleConfirm, els.signupConfirm);
  setupPasswordToggle(els.resetTogglePw, els.resetNewPassword);

  els.signupPassword.addEventListener("input", updateSignupPasswordUI);
  els.signupConfirm.addEventListener("input", updateSignupPasswordUI);

  document.addEventListener("click", (e) => {
    const routeEl = e.target.closest("[data-route]");
    if (routeEl) {
      e.preventDefault();
      navigateTo(routeEl.getAttribute("data-route"));
      return;
    }

    const scrollEl = e.target.closest("[data-scroll-target]");
    if (scrollEl) {
      e.preventDefault();
      const targetId = scrollEl.getAttribute("data-scroll-target");
      if (window.location.pathname !== "/") {
        navigateTo("/");
      }
      const section = document.getElementById(targetId);
      if (section) section.scrollIntoView({ behavior: "smooth" });
      return;
    }

    if (!e.target.closest(".popover-anchor")) {
      closePopovers();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closePopovers();
      closeMobileSidebar();
    }
  });

  window.addEventListener("popstate", () => {
    const url = new URL(window.location.href);
    applyRoute(url.pathname, url.searchParams);
  });

  els.loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlertBanner(els.loginError, "");
    els.loginSubmitBtn.disabled = true;
    els.loginSubmitBtn.textContent = "Signing In...";
    try {
      const res = await apiRequest("/api/auth/login", {
        method: "POST",
        body: {
          email: els.loginEmail.value.trim(),
          password: els.loginPassword.value,
          remember_me: els.loginRemember.checked,
        },
      });
      els.loginPassword.value = "";
      await onAuthenticatedSession(res.data);
      navigateTo("/dashboard", { replace: true });
    } catch (err) {
      setAlertBanner(els.loginError, err.message, "error");
    } finally {
      els.loginSubmitBtn.disabled = false;
      els.loginSubmitBtn.textContent = "Sign In";
    }
  });

  els.signupForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlertBanner(els.signupError, "");
    els.signupSubmitBtn.disabled = true;
    els.signupSubmitBtn.textContent = "Creating Account...";
    try {
      const res = await apiRequest("/api/auth/register", {
        method: "POST",
        body: {
          full_name: els.signupName.value.trim(),
          email: els.signupEmail.value.trim(),
          password: els.signupPassword.value,
          confirm_password: els.signupConfirm.value,
          accepted_terms: els.signupTerms.checked,
        },
      });
      els.signupPassword.value = "";
      els.signupConfirm.value = "";
      await onAuthenticatedSession(res.data);
      navigateTo("/dashboard", { replace: true });
    } catch (err) {
      setAlertBanner(els.signupError, err.message, "error");
    } finally {
      els.signupSubmitBtn.disabled = false;
      els.signupSubmitBtn.textContent = "Create Account";
    }
  });

  els.switchToResetBtn.addEventListener("click", () => toggleForgotMode("reset"));
  els.switchToForgotBtn.addEventListener("click", () => toggleForgotMode("forgot"));

  els.forgotForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlertBanner(els.forgotFeedback, "");
    els.forgotSubmitBtn.disabled = true;
    els.forgotSubmitBtn.textContent = "Checking...";
    try {
      const res = await apiRequest("/api/auth/forgot-password", {
        method: "POST",
        body: { email: els.forgotEmail.value.trim() },
      });
      const tone = res.data.email_configured ? "success" : "warning";
      setAlertBanner(els.forgotFeedback, res.data.message, tone);
    } catch (err) {
      setAlertBanner(els.forgotFeedback, err.message, "error");
    } finally {
      els.forgotSubmitBtn.disabled = false;
      els.forgotSubmitBtn.textContent = "Send Reset Link";
    }
  });

  els.resetForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlertBanner(els.resetFeedback, "");
    els.resetSubmitBtn.disabled = true;
    els.resetSubmitBtn.textContent = "Updating...";
    try {
      const res = await apiRequest("/api/auth/reset-password", {
        method: "POST",
        body: {
          token: els.resetToken.value.trim(),
          new_password: els.resetNewPassword.value,
          confirm_password: els.resetConfirmPassword.value,
        },
      });
      els.resetNewPassword.value = "";
      els.resetConfirmPassword.value = "";
      setAlertBanner(els.resetFeedback, res.data.message, "success");
    } catch (err) {
      setAlertBanner(els.resetFeedback, err.message, "error");
    } finally {
      els.resetSubmitBtn.disabled = false;
      els.resetSubmitBtn.textContent = "Update Password";
    }
  });

  // Topbar & Navigation
  els.tabChannels.addEventListener("click", () => navigateTo("/channels"));
  els.tabTriage.addEventListener("click", () => navigateTo("/triage"));

  [els.tabChannels, els.tabTriage].forEach((tabEl) => {
    tabEl.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        const nextRoute = appState.authView === "channels" ? "/triage" : "/channels";
        navigateTo(nextRoute);
        (nextRoute === "/channels" ? els.tabChannels : els.tabTriage).focus();
      }
    });
  });

  els.notificationsBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = els.notificationsPopover.hidden;
    closePopovers();
    els.notificationsPopover.hidden = !open;
    els.notificationsBtn.setAttribute("aria-expanded", String(open));
  });

  els.profileMenuBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = els.profileDropdown.hidden;
    closePopovers();
    els.profileDropdown.hidden = !open;
    els.profileMenuBtn.setAttribute("aria-expanded", String(open));
  });

  els.menuDashboardBtn.addEventListener("click", () => navigateTo("/dashboard"));
  els.menuProfileBtn.addEventListener("click", () => navigateTo("/profile"));

  async function performLogout() {
    closePopovers();
    stopPollTimer();
    try {
      await apiRequest("/api/auth/logout", { method: "POST", body: {} });
    } catch {
      // Clear local session regardless
    }
    appState.authenticated = false;
    appState.user = null;
    appState.csrfToken = "";
    appState.etag = "";
    appState.lastSyncSnapshot = "";
    renderShellVisibility();
    navigateTo("/login", { replace: true });
  }

  els.menuLogoutBtn.addEventListener("click", performLogout);
  els.profileLogoutBtn.addEventListener("click", performLogout);
  els.profileBackDashBtn.addEventListener("click", () => navigateTo("/dashboard"));

  els.dashOpenChannelsBtn.addEventListener("click", () => navigateTo("/channels"));
  els.cardGotoChannelsBtn.addEventListener("click", () => navigateTo("/channels"));
  els.dashOpenTriageBtn.addEventListener("click", () => navigateTo("/triage"));
  els.cardGotoTriageBtn.addEventListener("click", () => navigateTo("/triage"));

  // Mobile sidebar drawer
  els.mobileChannelsToggle.addEventListener("click", openMobileSidebar);
  els.sidebarCloseBtn.addEventListener("click", closeMobileSidebar);
  els.sidebarBackdrop.addEventListener("click", closeMobileSidebar);

  // Channel keyboard navigation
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
  els.exportJsonBtn.addEventListener("click", () => exportCurrentChannel("json"));
  els.exportTxtBtn.addEventListener("click", () => exportCurrentChannel("txt"));

  els.messageForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (appState.isSendingMessage) return;
    hideChannelError();

    const content = els.messageInput.value.trim();
    if (!content) return;

    appState.isSendingMessage = true;
    els.sendMessageBtn.disabled = true;
    try {
      await apiRequest("/api/messages", {
        method: "POST",
        body: {
          channel_id: appState.activeChannelId,
          author: els.messageAuthor.value.trim(),
          content,
          client_request_id: generateClientRequestId(),
        },
      });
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

  // Triage Intake & Filters
  els.ticketLanguage.addEventListener("change", () => {
    applyTicketLanguageDirection();
    updateRoutingPreview();
  });
  els.ticketDescription.addEventListener("input", updateRoutingPreview);

  els.priorityFilterPills.forEach((pill) => {
    pill.addEventListener("click", () => {
      appState.priorityFilter = pill.dataset.priorityFilter || "All";
      els.priorityFilterPills.forEach((p) => p.classList.toggle("is-active", p === pill));
      renderTriageDashboard();
    });
  });

  els.queueCategoryFilter.addEventListener("change", () => {
    appState.categoryFilter = els.queueCategoryFilter.value;
    renderTriageDashboard();
  });

  els.queueStatusFilter.addEventListener("change", () => {
    appState.statusFilter = els.queueStatusFilter.value;
    renderTriageDashboard();
  });

  els.queueSearchInput.addEventListener("input", () => {
    appState.searchQuery = els.queueSearchInput.value;
    renderTriageDashboard();
  });

  els.ticketForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (appState.isSubmittingTicket) return;

    const description = els.ticketDescription.value.trim();
    const language = els.ticketLanguage.value || "en";
    if (!description) return;

    appState.isSubmittingTicket = true;
    els.submitTicketBtn.disabled = true;
    els.submitTicketBtn.textContent = "Triaging & Posting...";

    try {
      const res = await apiRequest("/api/tickets", {
        method: "POST",
        body: {
          author: els.ticketAuthor.value.trim(),
          language,
          description,
          client_request_id: generateClientRequestId(),
        },
      });
      const ticket = res.data.ticket;
      els.ticketDescription.value = "";
      updateRoutingPreview();
      await refreshState(true);

      const oncallNote = ticket.priority === "High" ? " with <strong>@oncall</strong> alert" : "";
      showFeedback(
        `<div>Created <strong>${escapeHtml(ticket.ticket_id)}</strong> (${escapeHtml(ticket.priority)} &middot; ${escapeHtml(ticket.category)} &middot; ${escapeHtml((ticket.language || "en").toUpperCase())}) and published notification in <strong>#${escapeHtml(ticket.channel_id)}</strong>${oncallNote}.</div>
         <button type="button" class="btn-jump-channel" id="feedback-jump-btn">Open #${escapeHtml(ticket.channel_id)} in Channels (7A)</button>`
      );

      const jumpBtn = document.getElementById("feedback-jump-btn");
      if (jumpBtn) {
        jumpBtn.addEventListener("click", () => {
          navigateTo("/channels");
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

  // Profile & Admin Governance
  els.profileForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlertBanner(els.profileFeedback, "");
    els.saveProfileBtn.disabled = true;
    try {
      const res = await apiRequest("/api/profile", {
        method: "PATCH",
        body: {
          full_name: els.profileFullname.value.trim(),
          job_title: els.profileJobTitle.value.trim(),
          department: els.profileDepartment.value.trim(),
          preferred_language: els.profileLanguage.value,
          notify_mentions: els.profileNotifyMentions.checked,
          notify_retention: els.profileNotifyRetention.checked,
        },
      });
      appState.user = res.data.user;
      syncUserIdentityFields();
      renderProfileView();
      setAlertBanner(els.profileFeedback, "Profile and account settings saved.", "success");
    } catch (err) {
      setAlertBanner(els.profileFeedback, err.message, "error");
    } finally {
      els.saveProfileBtn.disabled = false;
    }
  });

  els.changePasswordForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    setAlertBanner(els.passwordFeedback, "");
    els.changePasswordBtn.disabled = true;
    try {
      const res = await apiRequest("/api/profile/password", {
        method: "POST",
        body: {
          current_password: els.cpCurrent.value,
          new_password: els.cpNew.value,
          confirm_password: els.cpConfirm.value,
        },
      });
      els.cpCurrent.value = "";
      els.cpNew.value = "";
      els.cpConfirm.value = "";
      setAlertBanner(els.passwordFeedback, res.data.message, "success");
    } catch (err) {
      setAlertBanner(els.passwordFeedback, err.message, "error");
    } finally {
      els.changePasswordBtn.disabled = false;
    }
  });

  els.adminPurgeBtn.addEventListener("click", async () => {
    setAlertBanner(els.adminFeedback, "");
    els.adminPurgeBtn.disabled = true;
    try {
      const res = await apiRequest("/api/admin/retention/purge", { method: "POST", body: {} });
      setAlertBanner(
        els.adminFeedback,
        `Retention check complete: deleted ${res.data.deleted_count} message(s) older than ${res.data.retention_days} days.`,
        "success"
      );
      await refreshState(true);
      await loadAdminGovernanceData();
    } catch (err) {
      setAlertBanner(els.adminFeedback, err.message, "error");
    } finally {
      els.adminPurgeBtn.disabled = false;
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && appState.authenticated) {
      refreshState(false);
    }
  });

  // =========================================================================
  // BOOTSTRAP
  // =========================================================================
  async function bootstrap() {
    if (window.location.protocol === "file:") {
      renderShellVisibility();
      showPublicPage("login");
      setAlertBanner(
        els.loginError,
        "Run the Python backend (python server.py) and open http://127.0.0.1:8000 to use live authentication and database storage.",
        "warning"
      );
      return;
    }

    try {
      const res = await apiRequest("/api/auth/session");
      appState.emailConfigured = Boolean(res.data.email_configured);
      if (res.data.authenticated && res.data.user) {
        await onAuthenticatedSession(res.data);
      } else {
        appState.authenticated = false;
      }
    } catch {
      appState.authenticated = false;
    }

    const currentUrl = new URL(window.location.href);
    if (!appState.authenticated && PROTECTED_ROUTES.has(currentUrl.pathname)) {
      navigateTo("/login", { replace: true });
    } else if (appState.authenticated && PUBLIC_ROUTES.has(currentUrl.pathname)) {
      navigateTo("/dashboard", { replace: true });
    } else {
      applyRoute(currentUrl.pathname, currentUrl.searchParams);
    }
  }

  bootstrap();
})();
