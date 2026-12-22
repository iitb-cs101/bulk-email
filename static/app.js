let quill;
let templateQuill;
let contactCsvHeaders = [];
let token = null;
let rowCount = 0;
let headers = [];
let currentPreviews = [];
let currentJobId = null;
let quickSendJobId = null;
let quickSendRunFinished = false;
let pollStatusTimer = null;
let liveSendState = null;
let validated = false;
let attachmentsDirty = false;
let reviewBlocked = false;
let currentCampaignId = null;
let editingTemplateId = null;
let historyDetailsRunId = null;
let historyDetailsRecipients = [];
let historyDetailsSortKey = "row";
let historyDetailsSortDirection = "asc";
let historyRunCards = new Map();
let historyRunPolls = new Set();
let historyStopRequests = new Set();
let confirmActionResolve = null;
let confirmActionOpener = null;
let emailProfiles = [];
let defaultEmailProfileId = "";
let selectedEmailProfileId = "";
let editingEmailProfileId = "";
let isCreatingNewProfile = false;
let previousEditingProfileId = "";
const MEBIBYTE = 1024 * 1024;

const $ = id => document.getElementById(id);

document.addEventListener("DOMContentLoaded", () => {
  [
    ["csvFile", "recipientCsvDropzone", "recipientCsvSelection"],
    ["additionalCsvFile", "additionalCsvDropzone", "additionalCsvSelection"],
    ["commonFiles", "commonFilesDropzone", "commonFilesSelection"],
    ["archiveFiles", "archiveFilesDropzone", "archiveFilesSelection"]
  ].forEach(([inputId, zoneId, selectionId]) => setupFilePicker(inputId, zoneId, selectionId));

  const editorFormats = [
    "bold", "italic", "underline", "strike",
    "header", "list", "indent", "link", "blockquote"
  ];
  quill = new Quill("#editor", {
    theme: "snow",
    formats: editorFormats,
    modules: { toolbar: "#toolbar", clipboard: { matchVisual: false } },
    placeholder: "Write your email here..."
  });
  templateQuill = new Quill("#templateEditor", {
    theme: "snow",
    formats: editorFormats,
    modules: { toolbar: "#templateToolbar", clipboard: { matchVisual: false } },
    placeholder: "Write the reusable email message here..."
  });
  $("editor").addEventListener("click", event => {
    if (event.target === $("editor")) quill.focus();
  });
  $("templateEditor").addEventListener("click", event => {
    if (event.target === $("templateEditor")) templateQuill.focus();
  });

  $("csvFile").addEventListener("change", () => {
    if ($("csvFile").files.length) uploadCsv();
  });
  $("additionalCsvFile").addEventListener("change", previewAdditionalCsvHeaders);
  $("mergeAdditionalBtn").onclick = mergeAdditionalData;
  $("processAttachmentsBtn").onclick = processAttachments;
  $("clearAttachmentsBtn").onclick = clearAttachments;
  $("validateBtn").onclick = validate;
  $("previewBtn").onclick = preview;
  $("testBtn").onclick = testEmail;
  $("confirmReviewSend").onclick = sendEmails;
  $("confirmReview").onchange = updateConfirmSendButton;
  ["commonFiles", "archiveFiles"].forEach(id => $(id).addEventListener("change", () => {
    attachmentsDirty = true;
    invalidateValidation();
    showStatus("attachmentStatus", "Files changed. Click Process attachments before reviewing recipients.", "warning");
  }));
  $("identifierColumn").addEventListener("change", () => {
    if ($("archiveFiles").files.length) {
      attachmentsDirty = true;
      invalidateValidation();
      showStatus("attachmentStatus", "Identifier changed. Reprocess the archive before reviewing recipients.", "warning");
    }
  });
  $("cancelBtn").onclick = cancelSend;
  $("pauseBtn").onclick = pauseSend;
  $("resumeBtn").onclick = () => controlRun("resume");
  $("retryBtn").onclick = () => controlRun("retry");
  $("retrySelectedBtn").onclick = retrySelectedFailures;
  $("startNewSendBtn").onclick = resetQuickSend;
  $("closeModal").onclick = closeModal;
  $("closeHistoryDetailsModal").onclick = closeHistoryDetailsModal;
  $("historyDetailsModal").addEventListener("click", event => {
    if (event.target === $("historyDetailsModal")) closeHistoryDetailsModal();
  });
  $("closeConfirmAction").onclick = () => finishConfirmation(false);
  $("cancelConfirmAction").onclick = () => finishConfirmation(false);
  $("confirmActionButton").onclick = () => finishConfirmation(true);
  $("confirmActionModal").addEventListener("click", event => {
    if (event.target === $("confirmActionModal")) finishConfirmation(false);
  });
  document.addEventListener("keydown", event => {
    const modal = $("confirmActionModal");
    if (modal.classList.contains("hidden")) return;
    if (event.key === "Escape") {
      event.preventDefault();
      finishConfirmation(false);
    } else if (event.key === "Tab") {
      const focusable = [...modal.querySelectorAll("button:not(:disabled)")];
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  });
  $("historyDetailsSearch").addEventListener("input", renderHistoryRecipientDetails);
  $("emailProfileSelect").addEventListener("change", () => {
    const selected = $("emailProfileSelect").value;
    if (selected === "__new__") return;
    renderEmailProfile(selected);
  });
  $("testProfileSelect").addEventListener("change", event => selectSendingProfile(event.target.value));
  $("sendProfileSelect").addEventListener("change", event => selectSendingProfile(event.target.value));
  $("addEmailProfileBtn").onclick = startNewEmailProfile;
  $("cancelNewProfileBtn").onclick = cancelNewEmailProfile;
  $("setDefaultEmailProfileBtn").onclick = setDefaultEmailProfile;
  $("deleteEmailProfileBtn").onclick = deleteEmailProfile;
  $("useCustomCredentials").addEventListener("change", event => {
    setCustomCredentialsMode(event.target.checked, {sync: true});
  });
  $("testConnectionBtn").onclick = testSettingsConnection;
  $("sendSelfTestBtn").onclick = sendSelfTestEmail;

  quill.on("text-change", invalidateValidation);
  $("subject").addEventListener("input", invalidateValidation);

  // Application navigation: the redesigned sidebar is a single-page workspace.
  document.querySelectorAll("[data-page]").forEach(button => {
    button.addEventListener("click", () => navigateTo(button.dataset.page));
  });
  document.querySelectorAll("[data-go]").forEach(button => {
    button.addEventListener("click", () => navigateTo(button.dataset.go));
  });
  document.querySelectorAll("[data-step-target]").forEach((button, index) => {
    button.addEventListener("click", () => goToStep(index));
  });
  $("stepBack").onclick = () => showStep(Math.max(0, activeStep - 1));
  $("stepNext").onclick = () => {
    if (activeStep < 3) goToStep(activeStep + 1);
  };
  $("mobileMenu").onclick = () => document.body.classList.toggle("sidebar-open");
  $("liveSendPill").onclick = handleLiveSendPillClick;
  window.addEventListener("hashchange", () => {
    const page = location.hash.replace(/^#\/?/, "");
    if (page && document.getElementById(`page-${page}`)) navigateTo(page, false);
  });
  $("saveCampaignBtn").onclick = saveCampaign;
  $("refreshCampaignsBtn").onclick = loadCampaigns;
  $("refreshHistoryBtn").onclick = loadSendHistory;
  loadCampaigns();
  loadSendHistory();
  $("refreshTemplatesBtn").onclick = loadTemplates;
  $("saveTemplateBtn").onclick = saveCurrentTemplate;
  $("applyTemplateBtn").onclick = applySelectedTemplate;
  $("newTemplateBtn").onclick = () => openTemplateEditor();
  $("cancelTemplateEditBtn").onclick = closeTemplateEditor;
  $("refreshContactsBtn").onclick = loadContactGroups;
  $("previewContactsBtn").onclick = previewContactCsv;
  $("importContactsBtn").onclick = importContactGroup;
  $("contactCsv").addEventListener("change", () => {
    contactCsvHeaders = [];
    $("contactCsvMapping").classList.add("hidden");
    showStatus("contactStatus", "Click Preview CSV to inspect the file before importing.", "");
  });
  $("refreshAnalyticsBtn").onclick = loadAnalytics;
  $("envSettingsForm").addEventListener("submit", saveAppSettings);
  loadEmailProfiles().catch(error => showStatus("settingsSaveStatus", error.message, "error"));
  loadTemplates(); loadContactGroups(); loadAnalytics();
  loadDashboardRecent();
  const initialPage = location.hash.replace(/^#\/?/, "");
  if (initialPage && PAGE_META[initialPage]) navigateTo(initialPage, false);
  else showStep(0);
});

const PAGE_META = {
  dashboard: ["Dashboard", "A clear overview of your email activity."],
  "quick-send": ["Quick Send", "Send a one-time email without saving a campaign or contact list."],
  campaigns: ["Campaigns", "Reopen, duplicate and review previous email campaigns."],
  contacts: ["Contacts & Groups", "Manage reusable recipient lists for any course or activity."],
  templates: ["Email Templates", "Create and reuse consistent email messages."],
  reports: ["Reports", "Review sending activity and campaign performance."],
  settings: ["Settings", "Application configuration and operational information."]
};
let activeStep = 0;
let activePage = "dashboard";

function resetQuickSend() {
  if (pollStatusTimer) {
    clearTimeout(pollStatusTimer);
    pollStatusTimer = null;
  }
  token = null;
  rowCount = 0;
  headers = [];
  currentPreviews = [];
  currentJobId = null;
  if (liveSendState && liveSendState.finished && liveSendState.runId === quickSendJobId) {
    hideLiveSendPill();
  }
  quickSendJobId = null;
  quickSendRunFinished = false;
  validated = false;
  attachmentsDirty = false;
  reviewBlocked = false;
  currentCampaignId = null;

  $("csvFile").value = "";
  renderFileSelection("csvFile", "recipientCsvSelection");
  showStatus("csvInfo", "", "");
  $("csvEmailWarnings").innerHTML = "";
  $("csvPreview").innerHTML = "";
  resetAdditionalRecipientData(false);
  $("additionalBaseKey").innerHTML = '<option value="">Upload recipients first</option>';
  $("additionalBaseKey").disabled = true;

  $("commonFiles").value = "";
  $("archiveFiles").value = "";
  renderFileSelection("commonFiles", "commonFilesSelection");
  renderFileSelection("archiveFiles", "archiveFilesSelection");
  $("identifierColumn").innerHTML = '<option value="">Upload a CSV first</option>';
  $("identifierColumn").disabled = true;
  $("processAttachmentsBtn").disabled = true;
  $("clearAttachmentsBtn").disabled = true;
  showStatus("attachmentStatus", "", "");
  $("attachmentReport").innerHTML = "";

  $("subject").value = "";
  quill.setContents([]);
  $("variableHint").textContent = "Upload a CSV first.";
  $("variables").innerHTML = "";
  $("campaignName").value = "";
  $("saveCampaignBtn").disabled = true;
  showStatus("campaignSaveStatus", "", "");
  showValidation("", "");
  $("testAddress").value = "";
  $("testRow").innerHTML = "";
  showStatus("testResult", "", "");

  if (defaultEmailProfileId) selectSendingProfile(defaultEmailProfileId);
  clearInlineReview();
  $("progressArea").classList.add("hidden");
  $("progressBar").style.width = "0%";
  showStatus("progressText", "", "");
  $("progressTiming").textContent = "";
  $("progressTiming").className = "progress-timing hidden";
  $("progressStats").innerHTML = "";
  $("progressStats").classList.add("hidden");
  $("recipientStatusDetails").innerHTML = "";
  $("retrySelectedBtn").classList.add("hidden");
  $("pauseBtn").classList.remove("hidden");
  $("resumeBtn").classList.add("hidden");
  $("retryBtn").classList.add("hidden");
  $("cancelBtn").disabled = false;
  $("logLink").href = "#";
  $("logLink").classList.add("hidden");
  $("startNewSendBtn").classList.add("hidden");
  closeModal();
  updateSummary();
  showStep(0);
}

function navigateTo(page, updateHash = true) {
  if (!PAGE_META[page]) return;
  const previousPage = activePage;
  if (quickSendRunFinished && (previousPage === "quick-send" || page === "quick-send")) {
    resetQuickSend();
  }
  activePage = page;
  document.querySelectorAll(".page-view").forEach(view => view.classList.toggle("active", view.id === `page-${page}`));
  document.querySelectorAll(".nav-item[data-page]").forEach(item => item.classList.toggle("active", item.dataset.page === page));
  const [title, subtitle] = PAGE_META[page];
  $("pageTitle").textContent = title;
  $("pageCrumb").textContent = title;
  $("pageSubtitle").textContent = subtitle;
  $("sidebar").classList.remove("sidebar-open");
  document.body.classList.remove("sidebar-open");
  if (updateHash && location.hash !== `#${page}`) history.replaceState(null, "", `#${page}`);
  if (page === "dashboard") { loadAnalytics(); loadDashboardRecent(); }
  if (page === "campaigns") loadCampaigns();
  if (page === "contacts") loadContactGroups();
  if (page === "templates") loadTemplates();
  if (page === "reports") {
    loadAnalytics(); loadSendHistory();
    if (liveSendState && liveSendState.finished) hideLiveSendPill();
  }
  if (page === "settings") loadAppSettings();
  if (page === "quick-send") showStep(activeStep);
}

function updateProfileOptions(select, selectedId) {
  select.innerHTML = "";
  emailProfiles.forEach(profile => {
    const option = document.createElement("option");
    option.value = profile.id;
    option.textContent = profile.id === defaultEmailProfileId ? `${profile.name} (default)` : profile.name;
    select.append(option);
  });
  if (emailProfiles.some(profile => profile.id === selectedId)) select.value = selectedId;
}

function splitFromAddress(value) {
  const raw = (value || "").trim();
  const match = raw.match(/^(.*?)\s*<([^<>]+)>$/);
  if (match) {
    let displayName = match[1].trim();
    if (displayName.length >= 2 && displayName.startsWith('"') && displayName.endsWith('"')) {
      displayName = displayName.slice(1, -1).replace(/\\(["\\])/g, "$1");
    }
    return {displayName, email: match[2].trim()};
  }
  return {displayName: "", email: raw};
}

function formatFromAddress(displayName, email) {
  const cleanEmail = (email || "").trim();
  const cleanName = (displayName || "").trim();
  if (!cleanEmail) return "";
  if (!cleanName) return cleanEmail;
  const needsQuotes = /[",;<>()@:\\[\]]/.test(cleanName);
  const safeName = needsQuotes ? `"${cleanName.replace(/([\\"])/g, "\\$1")}"` : cleanName;
  return `${safeName} <${cleanEmail}>`;
}

function profileUsesCustomCredentials(profile) {
  const smtpUser = (profile.smtp_username || "").trim();
  const parsedFrom = splitFromAddress(profile.from_address);
  const fromEmail = parsedFrom.email;
  const imapUser = (profile.imap_username || "").trim();
  const emailsDiffer = smtpUser !== fromEmail || smtpUser !== imapUser;
  const passwordsDiffer = Boolean(profile.smtp_password_set) !== Boolean(profile.imap_password_set);
  return emailsDiffer || passwordsDiffer;
}

function setCustomCredentialsMode(useCustom, {sync = false} = {}) {
  $("useCustomCredentials").checked = Boolean(useCustom);
  if (sync) {
    if (useCustom) {
      const displayName = $("accountDisplayName").value;
      const email = $("accountEmail").value;
      const password = $("accountPassword").value;
      const clearPassword = $("clearAccountPassword").checked;
      $("smtpUsername").value = email;
      $("fromAddress").value = formatFromAddress(displayName, email);
      $("imapUsername").value = email;
      if (password) {
        $("smtpPassword").value = password;
        $("imapPassword").value = password;
      }
      $("clearSmtpPassword").checked = clearPassword;
      $("clearImapPassword").checked = clearPassword;
    } else {
      const parsedFrom = splitFromAddress($("fromAddress").value);
      $("accountDisplayName").value = parsedFrom.displayName;
      $("accountEmail").value = $("smtpUsername").value || parsedFrom.email || $("imapUsername").value;
      $("accountPassword").value = $("smtpPassword").value || $("imapPassword").value;
      $("clearAccountPassword").checked = $("clearSmtpPassword").checked && $("clearImapPassword").checked;
    }
  }
  $("accountSimpleCredentials").classList.toggle("hidden", Boolean(useCustom));
  $("smtpCustomCredentials").classList.toggle("hidden", !useCustom);
  $("imapCustomCredentials").classList.toggle("hidden", !useCustom);
  $("smtpUsingAccountNote").classList.toggle("hidden", Boolean(useCustom));
  $("imapUsingAccountNote").classList.toggle("hidden", Boolean(useCustom));
}

function removeNewProfileOption() {
  const opt = $("emailProfileSelect").querySelector('option[value="__new__"]');
  if (opt) opt.remove();
}

function renderEmailProfile(profileId) {
  const profile = emailProfiles.find(item => item.id === profileId);
  if (!profile) return;
  isCreatingNewProfile = false;
  removeNewProfileOption();
  $("newProfileBanner").classList.add("hidden");
  $("addEmailProfileBtn").disabled = false;
  $("saveEnvSettingsBtn").textContent = "Save settings";
  $("accountPassword").placeholder = "Leave blank to keep the saved password";
  $("smtpPassword").placeholder = "Leave blank to keep the saved password";
  $("imapPassword").placeholder = "Leave blank to keep the saved password";
  $("emailProfileName").placeholder = "";
  editingEmailProfileId = profile.id;
  $("emailProfileSelect").value = profile.id;
  $("emailProfileName").value = profile.name;
  const fields = {
    smtpHost: "smtp_host", smtpPort: "smtp_port", smtpUsername: "smtp_username", fromAddress: "from_address",
    imapHost: "imap_host", imapPort: "imap_port", imapSecurity: "imap_security", imapUsername: "imap_username",
    imapMailbox: "imap_mailbox", imapPollSeconds: "imap_poll_seconds"
  };
  Object.entries(fields).forEach(([id, key]) => { $(id).value = profile[key]; });
  $("smtpUseTls").checked = Boolean(profile.smtp_use_tls);
  const parsedFrom = splitFromAddress(profile.from_address);
  $("accountDisplayName").value = parsedFrom.displayName;
  $("accountEmail").value = profile.smtp_username || parsedFrom.email || profile.imap_username || "";
  $("accountPassword").value = "";
  $("clearAccountPassword").checked = false;
  $("smtpPassword").value = "";
  $("imapPassword").value = "";
  $("clearSmtpPassword").checked = false;
  $("clearImapPassword").checked = false;
  if (profile.smtp_password_set && profile.imap_password_set) {
    $("accountPasswordConfigured").textContent = "A password is saved. Leave this blank to keep it.";
  } else if (profile.smtp_password_set || profile.imap_password_set) {
    $("accountPasswordConfigured").textContent = "A partial password is saved. Enter a password to use for both SMTP and IMAP, or leave blank to keep current.";
  } else {
    $("accountPasswordConfigured").textContent = "No password is saved.";
  }
  $("smtpPasswordConfigured").textContent = profile.smtp_password_set
    ? "A password is saved. Leave this blank to keep it."
    : "No password is saved.";
  $("imapPasswordConfigured").textContent = profile.imap_password_set
    ? "A password is saved. Leave this blank to keep it."
    : "No password is saved.";
  setCustomCredentialsMode(profileUsesCustomCredentials(profile));
  $("connectionTestResults").classList.add("hidden");
  $("connectionTestResults").innerHTML = "";
  $("defaultEmailProfileLabel").textContent = profile.id === defaultEmailProfileId ? "Default for new sends" : "";
  $("setDefaultEmailProfileBtn").disabled = profile.id === defaultEmailProfileId;
  $("deleteEmailProfileBtn").disabled = emailProfiles.length <= 1;
}

function startNewEmailProfile() {
  previousEditingProfileId = editingEmailProfileId || defaultEmailProfileId;
  isCreatingNewProfile = true;
  removeNewProfileOption();
  const newOpt = document.createElement("option");
  newOpt.value = "__new__";
  newOpt.textContent = "New profile (unsaved)";
  $("emailProfileSelect").prepend(newOpt);
  $("emailProfileSelect").value = "__new__";

  $("newProfileBanner").classList.remove("hidden");
  $("addEmailProfileBtn").disabled = true;
  $("setDefaultEmailProfileBtn").disabled = true;
  $("deleteEmailProfileBtn").disabled = true;
  $("defaultEmailProfileLabel").textContent = "";
  $("saveEnvSettingsBtn").textContent = "Create profile";

  $("emailProfileName").value = "";
  $("emailProfileName").placeholder = "e.g. CS101 Course Staff";
  $("accountDisplayName").value = "";
  $("accountEmail").value = "";
  $("accountPassword").value = "";
  $("accountPassword").placeholder = "Enter account password";
  $("clearAccountPassword").checked = false;
  $("accountPasswordConfigured").textContent = "Enter the password for this new profile.";

  $("smtpHost").value = "smtp.cse.iitb.ac.in";
  $("smtpPort").value = "25";
  $("smtpUseTls").checked = true;
  $("smtpUsername").value = "";
  $("smtpPassword").value = "";
  $("smtpPassword").placeholder = "Enter SMTP password";
  $("clearSmtpPassword").checked = false;
  $("smtpPasswordConfigured").textContent = "No password is saved.";
  $("fromAddress").value = "";

  $("imapHost").value = "imap.cse.iitb.ac.in";
  $("imapPort").value = "993";
  $("imapSecurity").value = "SSL_TLS";
  $("imapUsername").value = "";
  $("imapPassword").value = "";
  $("imapPassword").placeholder = "Enter IMAP password";
  $("clearImapPassword").checked = false;
  $("imapPasswordConfigured").textContent = "No password is saved.";
  $("imapMailbox").value = "INBOX";
  $("imapPollSeconds").value = "60";

  setCustomCredentialsMode(false);
  $("connectionTestResults").classList.add("hidden");
  $("connectionTestResults").innerHTML = "";
  showStatus("settingsSaveStatus", "", "");
  $("emailProfileName").focus();
}

function cancelNewEmailProfile() {
  isCreatingNewProfile = false;
  removeNewProfileOption();
  const restoreId = emailProfiles.some(item => item.id === previousEditingProfileId)
    ? previousEditingProfileId
    : (defaultEmailProfileId || (emailProfiles[0] && emailProfiles[0].id));
  if (restoreId) renderEmailProfile(restoreId);
  showStatus("settingsSaveStatus", "", "");
}

function selectSendingProfile(profileId) {
  if (!emailProfiles.some(profile => profile.id === profileId)) return;
  selectedEmailProfileId = profileId;
  $("sendProfileSelect").value = profileId;
  $("testProfileSelect").value = profileId;
  if (activeStep === 3 && token && !quickSendJobId) loadInlineRecipientReview();
}

async function loadEmailProfiles(editorProfileId = editingEmailProfileId) {
  const response = await fetch("/api/profiles");
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Could not load email profiles.");
  emailProfiles = data.profiles || [];
  defaultEmailProfileId = data.default_profile_id || "";
  updateProfileOptions($("emailProfileSelect"), editorProfileId || defaultEmailProfileId);
  const editorId = $("emailProfileSelect").value;
  updateProfileOptions($("sendProfileSelect"), selectedEmailProfileId || defaultEmailProfileId);
  updateProfileOptions($("testProfileSelect"), selectedEmailProfileId || defaultEmailProfileId);
  selectSendingProfile($("sendProfileSelect").value);
  renderEmailProfile(editorId);
}

async function setDefaultEmailProfile() {
  const profileId = $("emailProfileSelect").value;
  try {
    const response = await fetch(`/api/profiles/${encodeURIComponent(profileId)}/default`, {method: "PUT"});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not set the default profile.");
    defaultEmailProfileId = data.default_profile_id;
    selectedEmailProfileId = defaultEmailProfileId;
    await loadEmailProfiles(profileId);
    showStatus("settingsSaveStatus", data.message, "success");
  } catch (error) {
    showStatus("settingsSaveStatus", error.message, "error");
  }
}

async function deleteEmailProfile() {
  const profile = emailProfiles.find(item => item.id === $("emailProfileSelect").value);
  if (!profile || !await confirmAction("Delete email profile?", `Delete “${profile.name}”? Existing send history will remain.`)) return;
  try {
    const response = await fetch(`/api/profiles/${encodeURIComponent(profile.id)}`, {method: "DELETE"});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not delete the email profile.");
    selectedEmailProfileId = data.default_profile_id;
    await loadEmailProfiles(data.default_profile_id);
    showStatus("settingsSaveStatus", data.message, "success");
  } catch (error) {
    showStatus("settingsSaveStatus", error.message, "error");
  }
}

async function loadAppSettings() {
  try {
    const response = await fetch("/api/settings");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not load application settings.");
    const settings = data.settings;
    await loadEmailProfiles();
    const fields = {sendDelaySeconds: "send_delay_seconds", batchSize: "batch_size", batchPauseSeconds: "batch_pause_seconds"};
    Object.entries(fields).forEach(([id, key]) => { $(id).value = settings[key]; });
    const uploadSizeMib = Number(settings.max_upload_bytes) / MEBIBYTE;
    $("maxUploadMib").value = Number.isFinite(uploadSizeMib) ? String(Number(uploadSizeMib.toFixed(7))) : "";
  } catch (error) {
    showStatus("settingsSaveStatus", error.message, "error");
  }
}

function buildProfileFormPayload() {
  const useCustom = $("useCustomCredentials").checked;
  const simpleDisplayName = $("accountDisplayName").value;
  const simpleEmail = $("accountEmail").value;
  const simpleFrom = formatFromAddress(simpleDisplayName, simpleEmail);
  const simplePassword = $("accountPassword").value;
  const clearSimplePassword = $("clearAccountPassword").checked;
  return {
    name: $("emailProfileName").value,
    smtp_host: $("smtpHost").value, smtp_port: $("smtpPort").value,
    smtp_use_tls: $("smtpUseTls").checked,
    smtp_username: useCustom ? $("smtpUsername").value : simpleEmail,
    smtp_password: useCustom ? $("smtpPassword").value : simplePassword,
    clear_smtp_password: useCustom ? $("clearSmtpPassword").checked : clearSimplePassword,
    from_address: useCustom ? $("fromAddress").value : simpleFrom,
    imap_host: $("imapHost").value,
    imap_port: $("imapPort").value, imap_security: $("imapSecurity").value,
    imap_username: useCustom ? $("imapUsername").value : simpleEmail,
    imap_password: useCustom ? $("imapPassword").value : simplePassword,
    clear_imap_password: useCustom ? $("clearImapPassword").checked : clearSimplePassword,
    imap_mailbox: $("imapMailbox").value,
    imap_poll_seconds: $("imapPollSeconds").value
  };
}

function renderConnectionTestResults(results) {
  const box = $("connectionTestResults");
  box.innerHTML = "";
  results.forEach(item => {
    const line = document.createElement("div");
    const status = item.status || (item.ok ? "ok" : "error");
    line.className = `connection-test-line ${status}`;
    const icon = status === "ok" ? "✓" : (status === "skipped" ? "•" : "✗");
    line.textContent = `${icon} ${item.message}`;
    box.append(line);
  });
  box.classList.remove("hidden");
}

async function testSettingsConnection() {
  const button = $("testConnectionBtn");
  button.disabled = true;
  button.textContent = "Testing…";
  showStatus("settingsSaveStatus", "", "");
  renderConnectionTestResults([{status: "skipped", message: "Testing SMTP and IMAP connections…"}]);
  try {
    const response = await fetch("/api/settings/test-connection", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        ...buildProfileFormPayload(),
        profile_id: isCreatingNewProfile ? "" : editingEmailProfileId
      })
    });
    const data = await response.json();
    if (!response.ok) {
      renderConnectionTestResults([{status: "error", message: data.error || "Could not test connection."}]);
      return;
    }
    renderConnectionTestResults([data.smtp, data.imap].filter(Boolean));
  } catch (error) {
    renderConnectionTestResults([{status: "error", message: `Could not test connection: ${error.message}`}]);
  } finally {
    button.disabled = false;
    button.textContent = "Test connection";
  }
}

async function sendSelfTestEmail() {
  const button = $("sendSelfTestBtn");
  button.disabled = true;
  button.textContent = "Sending test…";
  showStatus("settingsSaveStatus", "Sending test email to your own address…", "");
  try {
    const response = await fetch("/api/settings/test-email", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        ...buildProfileFormPayload(),
        profile_id: isCreatingNewProfile ? "" : editingEmailProfileId
      })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not send test email.");
    showStatus("settingsSaveStatus", `✓ ${data.message}`, "success");
  } catch (error) {
    showStatus("settingsSaveStatus", `✗ ${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = "Send test email to myself";
  }
}

async function saveAppSettings(event) {
  event.preventDefault();
  const creating = isCreatingNewProfile;
  const button = $("saveEnvSettingsBtn");
  button.disabled = true;
  button.textContent = creating ? "Creating…" : "Saving…";
  showStatus("settingsSaveStatus", creating ? "Creating email profile…" : "Saving application settings…", "");
  let profileSaved = false;
  const profilePayload = buildProfileFormPayload();
  const settingsPayload = {
    send_delay_seconds: $("sendDelaySeconds").value,
    batch_size: $("batchSize").value, batch_pause_seconds: $("batchPauseSeconds").value,
    max_upload_bytes: String(Math.round(Number($("maxUploadMib").value) * MEBIBYTE))
  };
  try {
    const profileUrl = creating
      ? "/api/profiles"
      : `/api/profiles/${encodeURIComponent(editingEmailProfileId)}`;
    const profileResponse = await fetch(profileUrl, {
      method: creating ? "POST" : "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(profilePayload)
    });
    const profileData = await profileResponse.json();
    if (!profileResponse.ok) throw new Error(profileData.error || (creating ? "Could not create the email profile." : "Could not save the email profile."));
    profileSaved = true;
    if (creating && profileData.profile && profileData.profile.id) {
      editingEmailProfileId = profileData.profile.id;
      isCreatingNewProfile = false;
    }
    const response = await fetch("/api/settings", {
      method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(settingsPayload)
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not save sending controls.");
    await loadAppSettings();
    showStatus("settingsSaveStatus", creating
      ? `Profile “${profileData.profile.name}” created and saved.`
      : "Email profile and sending controls saved.", "success");
  } catch (error) {
    showStatus("settingsSaveStatus", profileSaved
      ? `Email profile saved, but sending controls could not be saved: ${error.message}`
      : error.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = isCreatingNewProfile ? "Create profile" : "Save settings";
  }
}

function showStep(index) {
  activeStep = Math.max(0, Math.min(3, Number(index) || 0));
  const names = ["recipients", "attachments", "compose", "send"];
  document.querySelectorAll(".step-section").forEach((section, i) => section.classList.toggle("active", i === activeStep));
  document.querySelectorAll(".step-link").forEach((link, i) => {
    link.classList.toggle("active", i === activeStep);
    link.classList.toggle("complete", i < activeStep);
    link.setAttribute("aria-current", i === activeStep ? "step" : "false");
  });
  $("stepBack").disabled = activeStep === 0;
  $("stepNext").classList.toggle("hidden", activeStep === 3);
  $("stepNext").textContent = "Continue →";
  if (activeStep === 3) {
    updateSummary();
    loadInlineRecipientReview();
  }
}

function renderRetryState(area, heading, message, retry) {
  area.innerHTML = `<div class="dashboard-state dashboard-state-error" role="status"><span aria-hidden="true" class="dashboard-state-icon">!</span><div><strong>${escapeHtml(heading)}</strong><p>${escapeHtml(message)}</p><button class="text-button" type="button">Try again</button></div></div>`;
  area.querySelector("button").addEventListener("click", retry);
}

function createDownloadLink(href, label) {
  const link = document.createElement("a");
  link.href = href;
  link.className = "download-link";
  const icon = document.createElement("span");
  icon.className = "download-link-icon";
  icon.textContent = "↓";
  icon.setAttribute("aria-hidden", "true");
  const text = document.createElement("span");
  text.textContent = label;
  link.append(icon, text);
  return link;
}

async function loadDashboardRecent() {
  const area = $("dashboardRecent");
  if (!area) return;
  area.innerHTML = '<div aria-label="Loading recent activity" class="dashboard-state dashboard-state-loading" role="status"><span></span><span></span><span></span></div>';
  try {
    const response = await fetch("/api/history");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not load recent activity.");
    area.innerHTML = "";
    const runs = (data.runs || []).slice(0, 5);
    if (!runs.length) {
      area.innerHTML = '<div class="dashboard-state"><span aria-hidden="true" class="dashboard-state-icon">↗</span><div><strong>No sending activity yet</strong><p>Your recent email runs will appear here.</p></div></div>';
      return;
    }
    runs.forEach(run => {
      const item = document.createElement("div"); item.className = "management-item";
      const main = document.createElement("div"); main.className = "management-item-main";
      const title = document.createElement("strong"); title.textContent = historyRunTitle(run);
      const state = createStatusBadge(run.status, humanRunStatus(run.status));
      const meta = document.createElement("div"); meta.className = "management-item-meta";
      meta.textContent = `${new Date(run.started_at).toLocaleString()} · ${run.sent || 0} accepted · ${run.bounced || 0} bounced · ${run.failed || 0} failed${run.profile_name ? ` · via ${run.profile_name}` : ""}`;
      main.append(title, state, meta); item.append(main); area.append(item);
    });
  } catch (error) {
    renderRetryState(area, "Recent activity couldn’t load", error.message, loadDashboardRecent);
  }
}

function bodyHtml() { return quill.root.innerHTML; }

function formatFileSize(bytes) {
  if (bytes < 1000) return `${bytes} B`;
  if (bytes < 1000000) return `${(bytes / 1000).toFixed(1)} KB`;
  return `${(bytes / 1000000).toFixed(1)} MB`;
}

function setupFilePicker(inputId, zoneId, selectionId) {
  const input = $(inputId);
  const zone = $(zoneId);
  const browseButton = zone.querySelector(`[data-file-trigger="${inputId}"]`);
  browseButton.addEventListener("click", () => {
    if (inputId === "csvFile") input.value = "";
    input.click();
  });
  input.addEventListener("change", () => renderFileSelection(inputId, selectionId));
  ["dragenter", "dragover"].forEach(type => zone.addEventListener(type, event => {
    event.preventDefault();
    zone.classList.add("is-dragging");
  }));
  ["dragleave", "drop"].forEach(type => zone.addEventListener(type, event => {
    event.preventDefault();
    if (type === "dragleave" && zone.contains(event.relatedTarget)) return;
    if (type === "drop" && event.dataTransfer?.files.length) {
      input.files = event.dataTransfer.files;
      input.dispatchEvent(new Event("change", {bubbles: true}));
    }
    zone.classList.remove("is-dragging");
  }));
  renderFileSelection(inputId, selectionId);
}

function renderFileSelection(inputId, selectionId) {
  const files = Array.from($(inputId).files);
  const selection = $(selectionId);
  selection.replaceChildren();
  selection.classList.toggle("hidden", files.length === 0);
  if (!files.length) return;

  const icon = document.createElement("span");
  icon.className = "file-selection-icon";
  icon.textContent = "✓";
  icon.setAttribute("aria-hidden", "true");
  const copy = document.createElement("span");
  copy.className = "file-selection-copy";
  const title = document.createElement("strong");
  title.textContent = files.length === 1 ? files[0].name : `${files.length} files selected`;
  const detail = document.createElement("small");
  detail.textContent = files.length === 1
    ? formatFileSize(files[0].size)
    : `${files.map(file => file.name).join(", ")} · ${formatFileSize(files.reduce((total, file) => total + file.size, 0))} total`;
  copy.append(title, detail);
  selection.append(icon, copy);
}

function invalidateValidation() {
  validated = false;
  $("validation").innerHTML = "";
  $("confirmReview").checked = false;
  $("confirmReviewSend").disabled = true;
  updateSummary();
}

async function uploadCsv({fromContactGroup = false} = {}) {
  const input = $("csvFile");
  if (!input.files.length) return showStatus("csvInfo", "Choose a CSV file first.", "error");
  const form = new FormData();
  form.append("csv", input.files[0]);
  const button = $("uploadBtn");
  button.disabled = true;
  button.textContent = "Uploading…";
  showStatus("csvInfo", "Uploading and reading CSV...", "");
  try {
    const res = await fetch("/api/upload", {method: "POST", body: form});
    const data = await res.json();
    if (!res.ok) return showStatus("csvInfo", data.error || "Upload failed.", "error");
    token = data.token;
    currentCampaignId = null;
    $("campaignName").value = "";
    $("saveCampaignBtn").disabled = false;
    $("commonFiles").value = "";
    $("archiveFiles").value = "";
    renderFileSelection("commonFiles", "commonFilesSelection");
    renderFileSelection("archiveFiles", "archiveFilesSelection");
    $("attachmentReport").innerHTML = "";
    $("attachmentStatus").innerHTML = "";
    headers = data.headers;
    rowCount = data.row_count;
    resetAdditionalRecipientData(fromContactGroup);
    populateAdditionalBaseKeys();
    showStatus("csvInfo", `✓ ${data.filename} loaded — ${rowCount} data row(s), ${headers.length} column(s).`, "success");
    renderCsvEmailWarnings(data.email_check);
    renderCsvPreview(data.preview);
    renderVariables();
    populateTestRows();
    populateIdentifierColumns();
    attachmentsDirty = false;
    $("processAttachmentsBtn").disabled = false;
    $("clearAttachmentsBtn").disabled = false;
    clearInlineReview();
    updateSummary();
  } catch (err) {
    showStatus("csvInfo", `Upload failed: ${err.message}`, "error");
    $("csvEmailWarnings").innerHTML = "";
  } finally {
    button.disabled = false;
    button.textContent = "Upload CSV";
  }
}

function resetAdditionalRecipientData(showPanel) {
  $("additionalRecipientDataPanel").classList.toggle("hidden", !showPanel);
  $("additionalCsvFile").value = "";
  renderFileSelection("additionalCsvFile", "additionalCsvSelection");
  $("additionalExtraKey").innerHTML = '<option value="">Choose additional CSV first</option>';
  $("additionalExtraKey").disabled = true;
  $("mergeAdditionalBtn").disabled = true;
  $("additionalDataReport").innerHTML = "";
  $("additionalDataStatus").innerHTML = "";
}

function populateIdentifierColumns() {
  const select = $("identifierColumn");
  select.innerHTML = "";
  const preferred = ["RollNumber", "Roll Number", "Roll No", "RollNo", "ApplicationNumber", "Application Number", "CandidateID", "Candidate ID", "ID"];
  const sorted = [...headers].sort((a, b) => {
    const ai = preferred.findIndex(x => x.toLowerCase() === a.toLowerCase());
    const bi = preferred.findIndex(x => x.toLowerCase() === b.toLowerCase());
    return (ai < 0 ? 999 : ai) - (bi < 0 ? 999 : bi);
  });
  sorted.forEach(h => {
    const option = document.createElement("option");
    option.value = h;
    option.textContent = h;
    select.appendChild(option);
  });
  const best = preferred.find(p => headers.some(h => h.toLowerCase() === p.toLowerCase()));
  if (best) select.value = headers.find(h => h.toLowerCase() === best.toLowerCase());
  select.disabled = false;
}

function populateAdditionalBaseKeys() {
  const select = $("additionalBaseKey");
  select.innerHTML = "";
  const preferred = ["Roll", "RollNumber", "Roll Number", "Roll No", "ApplicationNumber", "Application Number", "CandidateID", "Candidate ID", "Email", "Email Address", "ID"];
  const sorted = [...headers].sort((a,b) => {
    const ai = preferred.findIndex(x => x.toLowerCase() === a.toLowerCase());
    const bi = preferred.findIndex(x => x.toLowerCase() === b.toLowerCase());
    return (ai < 0 ? 999 : ai) - (bi < 0 ? 999 : bi);
  });
  sorted.forEach(h => { const o=document.createElement("option"); o.value=h; o.textContent=h; select.append(o); });
  const best = preferred.find(p => headers.some(h => h.toLowerCase() === p.toLowerCase()));
  if (best) select.value = headers.find(h => h.toLowerCase() === best.toLowerCase());
  select.disabled = !headers.length;
}

async function previewAdditionalCsvHeaders() {
  const file = $("additionalCsvFile").files[0];
  const extra = $("additionalExtraKey"); extra.innerHTML = "";
  if (!file) { extra.disabled = true; $("mergeAdditionalBtn").disabled = true; return; }
  const form = new FormData(); form.append("csv", file);
  showStatus("additionalDataStatus", "Reading additional CSV…", "");
  try {
    const res = await fetch("/api/contact-groups/preview", {method:"POST", body:form});
    const data = await res.json(); if (!res.ok) throw new Error(data.error || "Could not read CSV.");
    (data.headers || []).forEach(h => { const o=document.createElement("option"); o.value=h; o.textContent=h; extra.append(o); });
    const preferred = [$("additionalBaseKey").value, "Roll", "RollNumber", "Roll Number", "ApplicationNumber", "Application Number", "CandidateID", "Candidate ID", "Email"];
    const best = preferred.find(p => data.headers.some(h => h.toLowerCase() === String(p).toLowerCase()));
    if (best) extra.value = data.headers.find(h => h.toLowerCase() === String(best).toLowerCase());
    extra.disabled = false; $("mergeAdditionalBtn").disabled = !token;
    showStatus("additionalDataStatus", `${data.total} additional row(s) found. Choose the matching column, then merge.`, "success");
  } catch (err) { showStatus("additionalDataStatus", err.message, "error"); }
}

async function mergeAdditionalData() {
  if (!token) return showStatus("additionalDataStatus", "Upload a recipient CSV or load a saved contact group first.", "error");
  const file = $("additionalCsvFile").files[0];
  if (!file) return showStatus("additionalDataStatus", "Choose an additional CSV file first.", "error");
  if (!$("additionalBaseKey").value || !$("additionalExtraKey").value) return showStatus("additionalDataStatus", "Choose the matching column in both CSV files.", "error");
  const form = new FormData(); form.append("token", token); form.append("csv", file);
  form.append("base_key", $("additionalBaseKey").value); form.append("extra_key", $("additionalExtraKey").value);
  const button = $("mergeAdditionalBtn"); button.disabled = true;
  showStatus("additionalDataStatus", "Matching records and merging additional information…", "");
  try {
    const res = await fetch("/api/additional-data", {method:"POST", body:form});
    const data = await res.json(); if (!res.ok) throw new Error(data.error || "Could not merge additional data.");
    const previousAttachmentKey = $("identifierColumn").value;
    headers = data.headers; rowCount = data.row_count;
    renderCsvEmailWarnings(data.email_check);
    renderCsvPreview(data.preview); renderVariables(); populateTestRows(); populateIdentifierColumns(); populateAdditionalBaseKeys();
    if (headers.includes(previousAttachmentKey)) $("identifierColumn").value = previousAttachmentKey;
    const r = data.report;
    let html = `<div class="merge-result"><strong>Additional data merged.</strong><div class="merge-stats"><span><b>${r.matched}</b> matched</span><span><b>${r.missing_count}</b> recipients without a matching record</span><span><b>${r.extra_record_count}</b> extra CSV records</span></div><p>Added columns: ${r.columns_added.map(escapeHtml).join(", ") || "None"}</p>`;
    if (r.missing_count) html += `<div class="warning">Some recipients have no matching additional record. If your email uses a blank field, validation will identify those recipients.</div>`;
    if (r.extra_record_count) html += `<p class="help-text">Some rows in the additional CSV did not match any recipient. They were not used.</p>`;
    html += `</div>`; $("additionalDataReport").innerHTML = html;
    showStatus("additionalDataStatus", `Merged ${r.matched} of ${r.recipient_count} recipients using ${r.base_key} ↔ ${r.additional_key}.`, r.missing_count ? "warning" : "success");
    invalidateValidation(); updateSummary();
  } catch (err) { showStatus("additionalDataStatus", err.message, "error"); }
  finally { button.disabled = false; }
}

function renderCsvEmailWarnings(emailCheck) {
  const area = $("csvEmailWarnings");
  area.innerHTML = "";
  if (!emailCheck) return;
  const blankRows = emailCheck.blank_rows || [];
  const invalid = emailCheck.invalid || [];
  const duplicates = emailCheck.duplicates || [];
  const blocks = [];

  if (blankRows.length) {
    const shown = blankRows.slice(0, 6).map(r => `row ${r}`).join(", ");
    const extra = blankRows.length > 6 ? ` (+${blankRows.length - 6} more)` : "";
    blocks.push(`<div class="error"><strong>Blank email address (${blankRows.length}):</strong> Missing in ${shown}${extra}. Fix these rows before sending.</div>`);
  }
  if (invalid.length) {
    const shown = invalid.slice(0, 5).map(item => `row ${item.row}: <code>${escapeHtml(item.email)}</code>`).join(", ");
    const extra = invalid.length > 5 ? ` (+${invalid.length - 5} more)` : "";
    blocks.push(`<div class="error"><strong>Invalid email format (${invalid.length}):</strong> Check ${shown}${extra}.</div>`);
  }
  if (duplicates.length) {
    const shown = duplicates.slice(0, 5).map(item => `<code>${escapeHtml(item.email)}</code> (rows ${item.rows.join(", ")})`).join("; ");
    const extra = duplicates.length > 5 ? ` (+${duplicates.length - 5} more)` : "";
    blocks.push(`<div class="warning"><strong>Duplicate email addresses (${duplicates.length}):</strong> ${shown}${extra}. Each matching row will receive an email unless removed.</div>`);
  }

  if (blocks.length) {
    area.innerHTML = `<div class="csv-email-warnings">${blocks.join("")}</div>`;
  }
}

function renderCsvPreview(rows) {
  const area = $("csvPreview");
  if (!rows.length) { area.innerHTML = "<p class='warning'>The CSV has headers but no data rows.</p>"; return; }
  let html = `<h3>First ${rows.length} row(s) for reference</h3><div class="table-wrap"><table class="csv-table"><thead><tr>`;
  headers.forEach(h => html += `<th>${escapeHtml(h)}</th>`);
  html += "</tr></thead><tbody>";
  rows.forEach(row => { html += "<tr>"; headers.forEach(h => html += `<td>${escapeHtml(row[h] || "")}</td>`); html += "</tr>"; });
  area.innerHTML = html + "</tbody></table></div>";
}

function renderVariables() {
  const area = $("variables");
  area.innerHTML = "";
  headers.forEach(h => {
    if (!h) return;
    const span = document.createElement("span");
    span.className = "variable";
    span.textContent = `{{${h}}}`;
    span.title = "Click to insert at cursor";
    span.onclick = () => insertVariable(h);
    area.appendChild(span);
  });
  $("variableHint").textContent = "Click a variable to insert it at the cursor.";
}

function insertVariable(name) {
  const range = quill.getSelection(true);
  const text = `{{${name}}}`;
  const index = range ? range.index : quill.getLength() - 1;
  quill.insertText(index, text);
  quill.setSelection(index + text.length);
}

function populateTestRows() {
  const select = $("testRow");
  select.innerHTML = "";
  for (let i = 0; i < Math.min(rowCount, 10); i++) {
    const opt = document.createElement("option");
    opt.value = i;
    opt.textContent = `CSV row ${i + 1}`;
    select.appendChild(opt);
  }
}

async function processAttachments() {
  if (!token) return showStatus("attachmentStatus", "Upload a CSV first.", "error");
  const archives = [...$("archiveFiles").files];
  const common = [...$("commonFiles").files];
  if (!archives.length && !common.length) return showStatus("attachmentStatus", "Choose at least one common file or archive.", "warning");
  const form = new FormData();
  form.append("token", token);
  form.append("identifier_column", $("identifierColumn").value || "");
  archives.forEach(f => form.append("archives", f));
  common.forEach(f => form.append("common_files", f));
  showStatus("attachmentStatus", "Processing files and matching recipients...", "");
  try {
    const res = await fetch("/api/attachments", {method: "POST", body: form});
    const data = await res.json();
    if (!res.ok) return showStatus("attachmentStatus", data.error || "Attachment processing failed.", "error");
    showStatus("attachmentStatus", `✓ ${data.common_count} common file(s), ${data.personalised_file_count} personalised file(s), matched to ${data.matched_recipients} recipient(s).`, "success");
    renderAttachmentReport(data);
    attachmentsDirty = false;
    invalidateValidation();
  } catch (err) {
    showStatus("attachmentStatus", `Attachment processing failed: ${err.message}`, "error");
  }
}

async function clearAttachments() {
  if (!token) return;
  const form = new FormData();
  form.append("token", token);
  form.append("identifier_column", $("identifierColumn").value || "");
  const res = await fetch("/api/attachments", {method: "POST", body: form});
  const data = await res.json();
  if (!res.ok) return showStatus("attachmentStatus", data.error, "error");
  $("commonFiles").value = "";
  $("archiveFiles").value = "";
  renderFileSelection("commonFiles", "commonFilesSelection");
  renderFileSelection("archiveFiles", "archiveFilesSelection");
  $("attachmentReport").innerHTML = "";
  attachmentsDirty = false;
  showStatus("attachmentStatus", "Attachments cleared. Emails will be sent without attachments.", "success");
  invalidateValidation();
}

function renderAttachmentReport(data) {
  let html = `<div class="attachment-summary"><strong>Attachment check</strong><ul>`;
  html += `<li>${data.common_count} common attachment(s)</li>`;
  html += `<li>${data.personalised_file_count} file(s) found in archives</li>`;
  html += `<li>${data.matched_recipients} recipient(s) have personalised attachments</li>`;
  html += `<li>${data.recipients_without_personalised_attachment} recipient(s) have no personalised attachment</li>`;
  html += `</ul></div>`;
  if (data.unmatched.length) html += `<div class="warning"><strong>Unmatched archive files (${data.unmatched.length}):</strong><br>${data.unmatched.map(escapeHtml).join(", ")}</div>`;
  if (data.ambiguous.length) html += `<div class="error"><strong>Ambiguous matches:</strong><br>${data.ambiguous.map(x => `${escapeHtml(x.filename)} (CSV rows ${x.rows.join(", ")})`).join("<br>")}</div>`;
  $("attachmentReport").innerHTML = html;
}

async function goToStep(targetIndex) {
  const next = Math.max(0, Math.min(3, Number(targetIndex) || 0));
  if (next === 3 && !quickSendJobId && !validated && (token || activeStep === 2)) {
    const ok = await validate();
    if (!ok) {
      showStep(2);
      $("validation").scrollIntoView({behavior: "smooth", block: "nearest"});
      return;
    }
  }
  showStep(next);
}

async function validate() {
  if (!token) {
    showValidation("Upload a CSV first.", "error");
    return false;
  }
  if (attachmentsDirty) {
    showValidation("You changed attachment files or the identifier column. Process attachments before validating.", "error");
    return false;
  }
  const res = await fetch("/api/validate", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({token, body: bodyHtml(), subject: $("subject").value})
  });
  const data = await res.json();
  if (!res.ok) {
    showValidation(data.error || "Validation failed.", "error");
    return false;
  }
  const messages = [];
  if (!data.subject_present) messages.push("Subject is blank.");
  if (data.missing_variables.length) messages.push("Unknown variables: " + data.missing_variables.join(", "));
  if (data.missing_value_count) {
    const examples = (data.missing_values || []).slice(0, 5).map(x => `${x.email || `row ${x.row}`} – ${x.field}`).join("; ");
    messages.push(`${data.missing_value_count} recipient field value(s) are blank for variables used in the email. Examples: ${examples}. Check the additional CSV and recipient data.`);
  }
  if (data.empty_email_count) messages.push(`${data.empty_email_count} row(s) have a blank Email field.`);
  if (!messages.length) {
    validated = true;
    showValidation(`✓ Valid. ${data.row_count} email(s) ready for review and sending.`, "success");
  } else {
    validated = false;
    showValidation("⚠ " + messages.join("<br>"), "error");
  }
  updateSummary();
  if (activeStep === 3 && !quickSendJobId) loadInlineRecipientReview();
  return validated;
}

async function preview() {
  if (!token) return showValidation("Upload a CSV first.", "error");
  const res = await fetch("/api/preview", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({token, body: bodyHtml(), subject: $("subject").value})
  });
  const data = await res.json();
  if (!res.ok) return showValidation(data.error, "error");
  currentPreviews = data.previews;
  renderPreviewModal();
}

function renderPreviewModal() {
  const tabs = $("previewTabs");
  tabs.innerHTML = "";
  currentPreviews.forEach((p, i) => {
    const b = document.createElement("button");
    b.className = "tab" + (i === 0 ? " active" : "");
    b.textContent = `Row ${i + 1}`;
    b.onclick = () => showPreview(i);
    tabs.appendChild(b);
  });
  showPreview(0);
  $("previewModal").classList.remove("hidden");
}

function showPreview(index) {
  document.querySelectorAll(".tab").forEach((b, i) => b.classList.toggle("active", i === index));
  const p = currentPreviews[index];
  const box = document.createElement("div");
  box.className = "preview-box";
  const meta = document.createElement("div");
  meta.className = "preview-meta";
  meta.innerHTML = `<strong>To:</strong> ${escapeHtml(p.to)}<br><strong>Subject:</strong> ${escapeHtml(p.subject)}`;
  const frame = document.createElement("iframe");
  frame.className = "email-preview-frame";
  frame.title = "Email body preview";
  frame.setAttribute("sandbox", "");
  frame.referrerPolicy = "no-referrer";
  frame.srcdoc = `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:"><style>body{font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#202124;}p{margin:0;}ul,ol{margin:0.4em 0;padding-left:1.5em;}blockquote{margin:0.5em 0;padding-left:1em;border-left:3px solid #d0d7de;color:#57606a;}</style></head><body>${p.body}</body></html>`;
  box.append(meta, frame);
  $("previewContent").replaceChildren(box);
}
function closeModal() { $("previewModal").classList.add("hidden"); }

function clearInlineReview() {
  reviewBlocked = false;
  $("reviewSummary").innerHTML = "";
  $("reviewWarnings").innerHTML = "";
  $("reviewRows").innerHTML = "";
  $("confirmReview").checked = false;
  $("confirmReview").disabled = true;
  $("confirmReviewSend").disabled = true;
  $("inlineReviewArea").classList.add("hidden");
}

function updateConfirmSendButton() {
  const sendingProfile = emailProfiles.find(profile => profile.id === selectedEmailProfileId);
  const canConfirm = Boolean(validated && !attachmentsDirty && !reviewBlocked && sendingProfile);
  $("confirmReview").disabled = !canConfirm;
  if (!canConfirm) $("confirmReview").checked = false;
  $("confirmReviewSend").disabled = !canConfirm || !$("confirmReview").checked;
}

async function testEmail() {
  if (!token) return showStatus("testResult", "Upload a CSV first.", "error");
  if (attachmentsDirty) return showStatus("testResult", "Process the changed attachments before sending a test email.", "error");
  const address = $("testAddress").value.trim();
  if (!address) return showStatus("testResult", "Enter your test email address.", "error");
  showStatus("testResult", "Sending test email...", "");
  const res = await fetch("/api/test-email", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({token, body: bodyHtml(), subject: $("subject").value,
      test_address: address, row_index: Number($("testRow").value || 0), profile_id: selectedEmailProfileId})
  });
  const data = await res.json();
  showStatus("testResult", res.ok ? "✓ " + data.message : "✗ " + data.error, res.ok ? "success" : "error");
}

async function loadInlineRecipientReview() {
  if (!token || quickSendJobId) {
    clearInlineReview();
    return;
  }
  const activeToken = token;
  const sendingProfile = emailProfiles.find(profile => profile.id === selectedEmailProfileId);
  let data;
  try {
    const res = await fetch(`/api/review/${activeToken}`);
    data = await res.json();
    if (token !== activeToken || quickSendJobId) return;
    if (!res.ok) {
      $("inlineReviewArea").classList.remove("hidden");
      $("reviewSummary").innerHTML = "";
      $("reviewRows").innerHTML = "";
      $("reviewWarnings").innerHTML = `<div class="error">${escapeHtml(data.error || "Could not load recipient review.")}</div>`;
      reviewBlocked = true;
      updateConfirmSendButton();
      return;
    }
  } catch (err) {
    if (token !== activeToken || quickSendJobId) return;
    $("inlineReviewArea").classList.remove("hidden");
    $("reviewWarnings").innerHTML = `<div class="error">${escapeHtml(err.message || "Could not load recipient review.")}</div>`;
    reviewBlocked = true;
    updateConfirmSendButton();
    return;
  }

  reviewBlocked = data.ambiguous.length > 0;
  const warnings = [];
  if (!validated) {
    warnings.push(`<div class="warning">Validate your email content on <strong>Step 3 (Compose)</strong> before confirming and sending.</div>`);
  }
  if (attachmentsDirty) {
    warnings.push(`<div class="warning">Attachment files or identifier changed. Click <strong>Process attachments</strong> on Step 2 before sending.</div>`);
  }
  if (!sendingProfile) {
    warnings.push(`<div class="error">Select a sending profile before sending.</div>`);
  }
  if (reviewBlocked) {
    warnings.push(`<div class="error"><strong>Sending is blocked:</strong> duplicate identifiers make these attachments ambiguous.<br>${data.ambiguous.map(x => escapeHtml(x.filename)).join(", ")}</div>`);
  }
  if (data.unmatched.length) {
    warnings.push(`<div class="warning"><strong>Unmatched files (${data.unmatched.length})</strong>: ${data.unmatched.map(escapeHtml).join(", ")}. These files will not be sent.</div>`);
  }
  $("reviewWarnings").innerHTML = warnings.join("");

  const common = data.common_attachments.length ? data.common_attachments.map(escapeHtml).join(", ") : "None";
  const profileLine = sendingProfile
    ? `<p><strong>Sending profile:</strong> ${escapeHtml(sendingProfile.name)} (${escapeHtml(sendingProfile.from_address || sendingProfile.smtp_username)})</p>`
    : "";
  const planHtml = data.send_stats ? renderSendStatsHtml(data.send_stats, {showEstimate: true}) : "";
  $("reviewSummary").innerHTML = `${profileLine}<p><strong>${data.recipient_count}</strong> recipients · <strong>${data.common_attachments.length}</strong> common attachment(s) · <strong>${data.personalised_file_count}</strong> personalised file(s)</p><p class="help-text">Common files: ${common}</p>${planHtml}`;

  const tbody = $("reviewRows");
  tbody.innerHTML = "";
  data.recipients.forEach(r => {
    const tr = document.createElement("tr");
    const attachmentText = r.attachments.length ? r.attachments.map(escapeHtml).join("<br>") : "<span class='muted'>No attachments</span>";
    tr.innerHTML = `<td>${r.row_number}</td><td>${escapeHtml(r.identifier || "—")}</td><td>${escapeHtml(r.name || r.email)}<br><span class="muted">${escapeHtml(r.email)}</span></td><td>${attachmentText}</td>`;
    tbody.appendChild(tr);
  });

  $("confirmReview").checked = false;
  updateConfirmSendButton();
  $("inlineReviewArea").classList.remove("hidden");
}

function formatDuration(seconds, {approximate = false} = {}) {
  if (seconds == null || !Number.isFinite(Number(seconds))) return "";
  const value = Math.max(0, Number(seconds));
  if (value < 1) return approximate ? "~1s" : "< 1s";
  const rounded = Math.round(value);
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const secs = rounded % 60;
  let label;
  if (hours > 0) {
    label = `${hours}h ${minutes}m ${secs}s`;
  } else if (minutes > 0) {
    label = secs > 0 ? `${minutes}m ${secs}s` : `${minutes}m`;
  } else {
    label = `${secs}s`;
  }
  return approximate ? `~${label}` : label;
}

function formatSecondsCompact(seconds) {
  const num = Number(seconds);
  if (!Number.isFinite(num)) return "0s";
  return `${Number(num.toFixed(2))}s`;
}

function renderSendStatsHtml(stats, {showEstimate = false} = {}) {
  if (!stats) return "";
  const cards = [
    ["Total emails", Number(stats.total_emails || 0).toLocaleString()],
    ["Batches", `${stats.batch_count || 0} (${stats.batch_size || 0}/batch)`],
    ["Delay per email", formatSecondsCompact(stats.send_delay_seconds)],
    ["Delay per batch", formatSecondsCompact(stats.batch_pause_seconds)],
  ];
  if (showEstimate && stats.estimated_total_seconds != null) {
    cards.push(["Est. total time", formatDuration(stats.estimated_total_seconds, {approximate: true})]);
  }
  return `<div class="send-stats-grid">${cards.map(([label, val]) => `<div class="send-stat-card"><span>${escapeHtml(label)}</span><strong>${escapeHtml(val)}</strong></div>`).join("")}</div>`;
}

function renderProgressStats(stats) {
  const el = $("progressStats");
  if (!el) return;
  if (!stats) {
    el.innerHTML = "";
    el.classList.add("hidden");
    return;
  }
  const cards = [
    ["Total emails", Number(stats.total_emails || 0).toLocaleString()],
    ["Batches", `${stats.batch_count || 0} (${stats.batch_size || 0}/batch)`],
    ["Delay per email", formatSecondsCompact(stats.send_delay_seconds)],
    ["Delay per batch", formatSecondsCompact(stats.batch_pause_seconds)],
  ];
  el.innerHTML = cards.map(([label, val]) => `<div class="send-stat-card"><span>${escapeHtml(label)}</span><strong>${escapeHtml(val)}</strong></div>`).join("");
  el.classList.remove("hidden");
}

function renderProgressTiming(data) {
  const el = $("progressTiming");
  if (!el) return;
  const elapsed = data.elapsed_seconds;
  const eta = data.eta_seconds;
  el.classList.remove("is-done");
  if (data.finished) {
    if (elapsed == null) {
      el.classList.add("hidden");
      return;
    }
    el.textContent = `Total time taken: ${formatDuration(elapsed)}`;
    el.classList.add("is-done");
    el.classList.remove("hidden");
    return;
  }
  const parts = [];
  if (elapsed != null) parts.push(`Elapsed: ${formatDuration(elapsed)}`);
  if (data.status === "paused") {
    parts.push("Paused");
  } else if (eta != null) {
    parts.push(`Est. time remaining: ${formatDuration(eta, {approximate: true})}`);
  }
  if (!parts.length) {
    el.classList.add("hidden");
    return;
  }
  el.textContent = parts.join(" · ");
  el.classList.remove("hidden");
}

function hideLiveSendPill() {
  liveSendState = null;
  const pill = $("liveSendPill");
  if (!pill) return;
  pill.classList.add("hidden");
  pill.classList.remove("is-active", "is-done", "is-warning");
}

function updateLiveSendPill(runId, data) {
  const pill = $("liveSendPill");
  const text = $("liveSendPillText");
  if (!pill || !text) return;
  const status = data.status || "";
  const processed = data.processed ?? ((data.sent || 0) + (data.bounced || 0) + (data.failed || 0));
  const total = data.total || 0;
  const active = isHistoryRunActive(status);
  const finished = Boolean(data.finished) || ["completed", "completed_with_errors", "cancelled", "failed"].includes(status);

  liveSendState = {runId, status, processed, total, finished};
  pill.classList.remove("is-active", "is-done", "is-warning");

  if (active) {
    pill.classList.add("is-active");
    const etaLabel = data.eta_seconds != null ? ` · ${formatDuration(data.eta_seconds, {approximate: true})} left` : "";
    if (status === "pausing") {
      text.textContent = `Pausing ${processed} / ${total}…`;
    } else if (status === "queued" && processed === 0) {
      text.textContent = total ? `Starting send (0 / ${total})${etaLabel}` : "Starting send…";
    } else {
      text.textContent = `Sending ${processed} / ${total}${etaLabel}`;
    }
    pill.title = "View live sending progress";
    pill.classList.remove("hidden");
    return;
  }

  if (status === "paused") {
    pill.classList.add("is-warning");
    text.textContent = `Send paused (${processed} / ${total})`;
    pill.title = "View paused send run";
    pill.classList.remove("hidden");
    return;
  }

  if (finished) {
    const viewingThisRun =
      (activePage === "quick-send" && activeStep === 3 && runId === quickSendJobId) ||
      activePage === "reports";
    if (viewingThisRun) {
      hideLiveSendPill();
      return;
    }
    const clean = status === "completed" && !(data.failed > 0);
    const totalTime = data.elapsed_seconds != null ? ` in ${formatDuration(data.elapsed_seconds)}` : "";
    pill.classList.add(clean ? "is-done" : "is-warning");
    text.textContent = clean
      ? `Sent ${processed} / ${total}${totalTime} — View reports`
      : `Send finished (${processed} / ${total}${totalTime}) — View reports`;
    pill.title = "Open Reports to view results";
    pill.classList.remove("hidden");
    return;
  }

  hideLiveSendPill();
}

function handleLiveSendPillClick() {
  if (!liveSendState) return;
  if (!liveSendState.finished && liveSendState.runId === quickSendJobId) {
    navigateTo("quick-send");
    showStep(3);
    return;
  }
  if (liveSendState.finished) hideLiveSendPill();
  navigateTo("reports");
}

async function sendEmails() {
  if (!$("confirmReview").checked || reviewBlocked || !validated || attachmentsDirty) return;
  $("confirmReviewSend").disabled = true;
  const res = await fetch("/api/send", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({token, body: bodyHtml(), subject: $("subject").value,
      profile_id: selectedEmailProfileId})
  });
  const data = await res.json();
  if (!res.ok) {
    $("reviewWarnings").innerHTML = `<div class="error">${escapeHtml(data.error || "Could not start sending.")}</div>`;
    updateConfirmSendButton();
    return;
  }
  quickSendJobId = data.job_id;
  quickSendRunFinished = false;
  $("inlineReviewArea").classList.add("hidden");
  $("cancelBtn").disabled = false;
  $("logLink").classList.add("hidden");
  $("startNewSendBtn").classList.add("hidden");
  $("progressBar").style.width = "0%";
  $("progressTiming").textContent = "Estimating time remaining…";
  $("progressTiming").className = "progress-timing";
  $("progressArea").classList.remove("hidden");
  updateLiveSendPill(data.job_id, {status: "queued", processed: 0, total: rowCount, finished: false});
  loadSendHistory();
  pollStatus(data.job_id);
}

async function pollStatus(jobId) {
  if (pollStatusTimer) {
    clearTimeout(pollStatusTimer);
    pollStatusTimer = null;
  }
  currentJobId = jobId;
  const res = await fetch("/api/status/" + jobId);
  const data = await res.json();
  if (!res.ok || currentJobId !== jobId) return;
  const pct = data.total ? Math.round((data.processed / data.total) * 100) : 0;
  $("progressBar").style.width = pct + "%";
  $("progressText").textContent = `${data.processed} / ${data.total} processed — ${data.sent} accepted by mail server, ${data.bounced || 0} bounced, ${data.failed} sending failed, ${data.pending} waiting — ${humanRunStatus(data.status)}`;
  renderProgressTiming(data);
  renderProgressStats(data.send_stats);
  renderRecipientStatuses(data.recipients || []);
  updateLiveSendPill(jobId, data);
  $("pauseBtn").classList.toggle("hidden", data.finished || data.status === "paused" || data.status === "pausing");
  $("resumeBtn").classList.toggle("hidden", data.pending === 0 || !["paused", "pausing", "cancelled", "failed"].includes(data.status));
  $("retryBtn").classList.toggle("hidden", data.failed === 0 || data.pending > 0 || !["completed_with_errors", "paused", "cancelled", "failed"].includes(data.status));
  if (data.finished) {
    if (jobId === quickSendJobId) quickSendRunFinished = true;
    if (data.log_file) { $("logLink").href = "/api/log/" + jobId; $("logLink").classList.remove("hidden"); }
    $("cancelBtn").disabled = true;
    $("pauseBtn").classList.add("hidden");
    $("startNewSendBtn").classList.remove("hidden");
    loadSendHistory();
    return;
  }
  if (jobId === quickSendJobId) quickSendRunFinished = false;
  $("startNewSendBtn").classList.add("hidden");
  if (data.status !== "paused") pollStatusTimer = setTimeout(() => pollStatus(jobId), 1000);
  else { loadSendHistory(); }
}

async function cancelSend() {
  if (!confirm("Stop sending after the current email finishes?")) return;
  if (!currentJobId) return;
  const res = await fetch("/api/cancel/" + currentJobId, {method: "POST"});
  const data = await res.json();
  showStatus("progressText", data.message || data.error, res.ok ? "warning" : "error");
}

function renderRecipientStatuses(recipients) {
  const area = $("recipientStatusDetails");
  area.innerHTML = "";
  if (!recipients.length) return;
  const table = document.createElement("table"); table.className = "csv-table";
  const head = document.createElement("thead");
  head.innerHTML = "<tr><th>Retry</th><th>Row</th><th>Email</th><th>Status</th><th>Attempts</th><th>Details</th></tr>";
  table.append(head);
  const body = document.createElement("tbody");
  recipients.forEach(r => {
    const tr = document.createElement("tr");
    const selectCell = document.createElement("td");
    if (r.status === "failed") {
      const checkbox = document.createElement("input"); checkbox.type = "checkbox";
      checkbox.className = "retry-recipient"; checkbox.value = r.row_index;
      selectCell.append(checkbox);
    } else selectCell.textContent = "—";
    const values = [r.row_index + 2, r.email, humanRecipientStatus(r.status), r.attempts, r.last_error || (r.status === "sent" ? "The mail server accepted the email; delivery is not confirmed." : "—")];
    tr.append(selectCell);
    values.forEach((value, index) => {
      const td = document.createElement("td");
      if (index === 2) td.append(createStatusBadge(r.status, value));
      else td.textContent = String(value);
      tr.append(td);
    });
    body.append(tr);
  });
  table.append(body); area.append(table);
  const hasFailed = recipients.some(r => r.status === "failed");
  $("retrySelectedBtn").classList.toggle("hidden", !hasFailed || recipients.some(r => r.status === "pending"));
}

function humanRecipientStatus(status) {
  return ({pending: "Waiting to send", sent: "Sent to mail server", failed: "Sending failed", bounced: "Bounced"})[status] || status;
}

function humanRunStatus(status) {
  return ({queued: "waiting to start", sending: "sending", pausing: "pausing", paused: "paused", completed: "completed", completed_with_errors: "completed with issues", cancelled: "cancelled", failed: "stopped because of an application error"})[status] || status;
}

function statusTone(status) {
  return ({
    pending: "waiting",
    queued: "waiting",
    paused: "waiting",
    cancelled: "waiting",
    sending: "sending",
    pausing: "warning",
    sent: "accepted",
    completed: "accepted",
    bounced: "bounced",
    completed_with_errors: "warning",
    failed: "failed"
  })[status] || "neutral";
}

function createStatusBadge(status, label) {
  const badge = document.createElement("span");
  badge.className = `status-badge status-${statusTone(status)}`;
  badge.textContent = label;
  return badge;
}

async function retrySelectedFailures() {
  if (!currentJobId) return;
  const indices = [...document.querySelectorAll(".retry-recipient:checked")].map(el => Number(el.value));
  if (!indices.length) return alert("Select at least one failed recipient.");
  const res = await fetch("/api/retry/" + encodeURIComponent(currentJobId), {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({indices})
  });
  const data = await res.json();
  if (!res.ok) return alert(data.error || "Could not retry selected recipients.");
  quickSendRunFinished = false;
  $("startNewSendBtn").classList.add("hidden");
  $("cancelBtn").disabled = false;
  pollStatus(currentJobId); loadSendHistory();
}

async function pauseSend() {
  if (!currentJobId) return;
  const res = await fetch("/api/pause/" + encodeURIComponent(currentJobId), {method: "POST"});
  const data = await res.json();
  showStatus("progressText", data.message || data.error, res.ok ? "warning" : "error");
}

async function controlRun(action, runId = currentJobId) {
  if (!runId) return;
  const res = await fetch(`/api/${action}/${encodeURIComponent(runId)}`, {
    method: "POST", headers: {"Content-Type": "application/json"}, body: action === "retry" ? "{}" : undefined
  });
  const data = await res.json();
  if (!res.ok) return alert(data.error || `Could not ${action} sending.`);
  currentJobId = runId;
  if (runId === quickSendJobId) quickSendRunFinished = false;
  $("startNewSendBtn").classList.add("hidden");
  $("progressArea").classList.remove("hidden");
  $("cancelBtn").disabled = false;
  pollStatus(runId);
  loadSendHistory();
}

function updateSummary() {
  const el = $("sendSummary");
  if (!token) { el.textContent = "Upload a CSV and validate the template first."; return; }
  el.textContent = `${rowCount} email(s) will be sent. Review every recipient and attachment before confirming.`;
}
function showValidation(message, type) { $("validation").innerHTML = message; $("validation").className = "validation " + type; }
function showStatus(id, message, type) { $(id).innerHTML = message; $(id).className = "status " + type; }
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#039;"}[c]));
}


async function saveCampaign() {
  if (!token) return showStatus("campaignSaveStatus", "Upload a CSV before saving a campaign.", "error");
  const name = $("campaignName").value.trim();
  if (!name) return showStatus("campaignSaveStatus", "Enter a campaign name.", "error");
  const button = $("saveCampaignBtn");
  button.disabled = true;
  showStatus("campaignSaveStatus", "Saving campaign and attachments...", "");
  try {
    const res = await fetch("/api/campaigns", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({token, name, campaign_id: currentCampaignId,
        subject: $("subject").value, body: bodyHtml()})
    });
    const data = await res.json();
    if (!res.ok) return showStatus("campaignSaveStatus", data.error || "Could not save campaign.", "error");
    currentCampaignId = data.campaign_id;
    showStatus("campaignSaveStatus", "✓ " + data.message, "success");
    await loadCampaigns();
  } catch (err) {
    showStatus("campaignSaveStatus", "Could not save campaign: " + err.message, "error");
  } finally {
    button.disabled = !token;
  }
}

async function loadCampaigns() {
  const area = $("campaignList");
  try {
    const res = await fetch("/api/campaigns");
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not load campaigns.");
    area.innerHTML = "";
    if (!data.campaigns.length) {
      area.innerHTML = "<p class='muted'>No saved campaigns yet. You can still use Quick Send without saving.</p>";
      return;
    }
    data.campaigns.forEach(c => {
      const item = document.createElement("div");
      item.className = "management-item";
      const main = document.createElement("div"); main.className = "management-item-main";
      const title = document.createElement("strong"); title.textContent = c.name;
      const meta = document.createElement("div"); meta.className = "management-item-meta";
      meta.textContent = `${c.recipient_count} recipients · Updated ${new Date(c.updated_at).toLocaleString()} · ${c.send_count} send run(s)${c.last_status ? ` · Last status: ${c.last_status}` : ""}`;
      main.append(title, meta);
      const actions = document.createElement("div"); actions.className = "management-item-actions";
      const load = document.createElement("button"); load.className = "secondary"; load.textContent = "Open";
      load.onclick = () => openCampaign(c.id);
      const duplicate = document.createElement("button"); duplicate.className = "secondary"; duplicate.textContent = "Duplicate";
      duplicate.onclick = async () => { const name=prompt("Name for the copied campaign:",`${c.name} (Copy)`); if(!name)return; const r=await fetch(`/api/campaigns/${encodeURIComponent(c.id)}/duplicate`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({name})}); const d=await r.json(); if(!r.ok)return alert(d.error||"Could not duplicate campaign."); await loadCampaigns(); };
      const del = document.createElement("button"); del.className = "secondary"; del.textContent = "Delete";
      del.onclick = () => removeCampaign(c.id, c.name);
      actions.append(load, duplicate, del); item.append(main, actions); area.appendChild(item);
    });
  } catch (err) { area.innerHTML = `<p class='error'>${escapeHtml(err.message)}</p>`; }
}

async function openCampaign(id) {
  if (quickSendRunFinished) resetQuickSend();
  if (token && !confirm("Opening a saved campaign will replace the current Quick Send data. Continue?")) return;
  const res = await fetch("/api/campaigns/" + encodeURIComponent(id));
  const data = await res.json();
  if (!res.ok) return showStatus("campaignSaveStatus", data.error || "Could not open campaign.", "error");
  token = data.token; currentCampaignId = data.campaign.id;
  headers = data.headers; rowCount = data.row_count;
  resetAdditionalRecipientData(false);
  $("campaignName").value = data.campaign.name || "";
  $("saveCampaignBtn").disabled = false;
  $("subject").value = data.campaign.subject || "";
  quill.root.innerHTML = data.campaign.body || "<p><br></p>";
  $("csvFile").value = ""; $("commonFiles").value = ""; $("archiveFiles").value = "";
  renderFileSelection("csvFile", "recipientCsvSelection");
  renderFileSelection("commonFiles", "commonFilesSelection");
  renderFileSelection("archiveFiles", "archiveFilesSelection");
  showStatus("csvInfo", `✓ Saved campaign loaded — ${rowCount} recipient(s), ${headers.length} column(s).`, "success");
  renderCsvEmailWarnings(data.email_check);
  renderCsvPreview(data.preview); renderVariables(); populateTestRows(); populateIdentifierColumns(); populateAdditionalBaseKeys();
  if (data.attachment_identifier) $("identifierColumn").value = data.attachment_identifier;
  attachmentsDirty = false; validated = false;
  $("processAttachmentsBtn").disabled = false; $("clearAttachmentsBtn").disabled = false;
  clearInlineReview();
  const common = data.common_attachments.length ? data.common_attachments.join(", ") : "None";
  showStatus("attachmentStatus", `${data.common_attachments.length} common attachment(s), ${data.personalised_file_count} personalised file(s) loaded.`, "success");
  renderAttachmentReport({common_count: data.common_attachments.length,
    personalised_file_count: data.personalised_file_count,
    matched_recipients: data.matched_recipients, recipients_without_personalised_attachment: data.recipients_without_personalised_attachment,
    unmatched: (data.attachment_report || {}).unmatched || [],
    ambiguous: (data.attachment_report || {}).ambiguous || []});
  if ((data.additional_data_reports || []).length) {
    const reports = data.additional_data_reports;
    $("additionalDataReport").innerHTML = `<div class="merge-result"><strong>Saved additional recipient data</strong>${reports.map(r => `<p>${escapeHtml(r.filename)}: ${r.matched} matched, ${r.missing_count} recipients without a matching record. Added: ${r.columns_added.map(escapeHtml).join(", ")}</p>`).join("")}</div>`;
    showStatus("additionalDataStatus", `${reports.length} additional CSV file(s) were included in this saved campaign.`, "success");
  }
  updateSummary();
  showStatus("campaignSaveStatus", `Opened campaign: ${data.campaign.name}`, "success");
  navigateTo("quick-send"); showStep(0);
}

function confirmAction(title, message, confirmLabel = "Delete") {
  if (confirmActionResolve) finishConfirmation(false);
  $("confirmActionTitle").textContent = title;
  $("confirmActionMessage").textContent = message;
  $("confirmActionButton").textContent = confirmLabel;
  confirmActionOpener = document.activeElement;
  $("confirmActionModal").classList.remove("hidden");
  $("cancelConfirmAction").focus();
  return new Promise(resolve => { confirmActionResolve = resolve; });
}

function finishConfirmation(confirmed) {
  const resolve = confirmActionResolve;
  confirmActionResolve = null;
  $("confirmActionModal").classList.add("hidden");
  if (confirmActionOpener && confirmActionOpener.isConnected) confirmActionOpener.focus();
  confirmActionOpener = null;
  if (resolve) resolve(confirmed);
}

function historyRunTitle(run) {
  const campaignName = (run.campaign_name || "").trim();
  const subject = (run.subject || "").trim();
  return !campaignName || campaignName.toLowerCase() === "quick send"
    ? subject || "Quick Send"
    : campaignName;
}

async function removeCampaign(id, name) {
  if (!await confirmAction("Delete saved campaign?", `Delete “${name}”? Its existing send-history records will be kept.`)) return;
  try {
    const res = await fetch("/api/campaigns/" + encodeURIComponent(id), {method: "DELETE"});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not delete campaign.");
    if (currentCampaignId === id) currentCampaignId = null;
    showStatus("campaignActionStatus", "Saved campaign deleted.", "success");
    await loadCampaigns(); await loadSendHistory();
  } catch (err) {
    showStatus("campaignActionStatus", err.message, "error");
  }
}

async function loadSendHistory() {
  const area = $("sendHistory");
  try {
    const res = await fetch("/api/history"); const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not load send history.");
    area.innerHTML = "";
    historyRunCards.clear();
    if (!data.runs.length) { area.innerHTML = "<p class='muted'>No send history yet.</p>"; return; }
    data.runs.forEach(r => {
      const item = document.createElement("div"); item.className = "management-item";
      const main = document.createElement("div"); main.className = "management-item-main";
      const title = document.createElement("strong"); title.textContent = historyRunTitle(r);
      const state = createStatusBadge(r.status, humanRunStatus(r.status));
      const meta = document.createElement("div"); meta.className = "management-item-meta";
      meta.textContent = `${new Date(r.started_at).toLocaleString()} · ${r.sent} accepted by mail server · ${r.bounced || 0} bounced · ${r.failed} sending failed${r.profile_name ? ` · via ${r.profile_name}` : ""}`;
      const progress = document.createElement("div"); progress.className = "history-run-progress hidden";
      const progressBar = document.createElement("progress"); progressBar.max = 100; progressBar.value = 0;
      progressBar.setAttribute("aria-label", "Send progress");
      const progressText = document.createElement("div"); progressText.className = "management-item-meta";
      progress.append(progressText, progressBar);
      main.append(title, state, meta, progress); item.append(main);
      if (r.has_log) {
        item.append(createDownloadLink("/api/history/" + encodeURIComponent(r.id) + "/log", "Download log"));
      }
      const actions = document.createElement("div"); actions.className = "button-row";
      const details = document.createElement("button"); details.className = "secondary"; details.textContent = "View recipient details";
      details.onclick = () => openHistoryDetails(r);
      actions.append(details);
      const stop = document.createElement("button"); stop.className = "secondary"; stop.textContent = "Stop sending";
      stop.onclick = () => stopHistoryRun(r.id);
      actions.append(stop);
      const resume = document.createElement("button"); resume.className = "secondary"; resume.textContent = "Resume pending";
      resume.onclick = () => resumeHistoryRun(r.id, resume);
      actions.append(resume);
      const retry = document.createElement("button"); retry.className = "secondary"; retry.textContent = "Retry failed";
      retry.onclick = () => controlRun("retry", r.id);
      actions.append(retry);
      const deleteButton = document.createElement("button"); deleteButton.className = "danger-outline"; deleteButton.textContent = "Delete";
      deleteButton.onclick = () => deleteHistoryRun(r, deleteButton);
      actions.append(deleteButton);
      historyRunCards.set(r.id, {meta, state, progress, progressBar, progressText, stop, resume, retry, deleteButton,
        startedAt: r.started_at, recoverable: r.recoverable});
      item.append(actions);
      area.appendChild(item);
      updateHistoryRunCard(r.id, r);
      if (isHistoryRunActive(r.status)) {
        updateLiveSendPill(r.id, r);
        pollHistoryRun(r.id);
      }
    });
  } catch (err) { area.innerHTML = `<p class='error'>${escapeHtml(err.message)}</p>`; }
}

function isHistoryRunActive(status) {
  return ["queued", "sending", "pausing"].includes(status);
}

function updateHistoryRunCard(runId, data) {
  const card = historyRunCards.get(runId);
  if (!card) return;
  const active = isHistoryRunActive(data.status);
  const processed = data.processed ?? ((data.sent || 0) + (data.bounced || 0) + (data.failed || 0));
  const total = data.total || 0;
  const finished = !active && data.status !== "paused" && data.elapsed_seconds != null;
  const durationSuffix = finished ? ` · Total time: ${formatDuration(data.elapsed_seconds)}` : "";
  card.meta.textContent = `${new Date(data.started_at || card.startedAt).toLocaleString()} · ${data.sent || 0} accepted by mail server · ${data.bounced || 0} bounced · ${data.failed || 0} sending failed${data.profile_name ? ` · via ${data.profile_name}` : ""}${durationSuffix}`;
  card.state.className = `status-badge status-${statusTone(data.status)}`;
  card.state.textContent = humanRunStatus(data.status);
  const etaSuffix = active && data.eta_seconds != null ? ` · Est. remaining: ${formatDuration(data.eta_seconds, {approximate: true})}` : "";
  card.progressText.textContent = `${processed} / ${total} processed — ${data.sent || 0} accepted by mail server, ${data.bounced || 0} bounced, ${data.failed || 0} sending failed, ${data.pending || 0} waiting${historyStopRequests.has(runId) ? " — stopping after the current email" : ` — ${humanRunStatus(data.status)}`}${etaSuffix}`;
  card.progressBar.value = total ? Math.round((processed / total) * 100) : 0;
  card.progress.classList.toggle("hidden", !active);
  card.stop.classList.toggle("hidden", !active);
  card.deleteButton.classList.toggle("hidden", active);
  card.stop.disabled = historyStopRequests.has(runId);
  card.stop.textContent = historyStopRequests.has(runId) ? "Stopping…" : "Stop sending";
  const canResume = (data.recoverable ?? card.recoverable) && data.pending > 0 && ["paused", "cancelled", "failed"].includes(data.status);
  card.resume.classList.toggle("hidden", !canResume);
  const canRetry = (data.recoverable ?? card.recoverable) && data.failed > 0 && data.pending === 0 && ["completed_with_errors", "paused", "cancelled", "failed"].includes(data.status);
  card.retry.classList.toggle("hidden", !canRetry);
}

async function deleteHistoryRun(run, button) {
  if (!await confirmAction(
    "Delete send history?",
    `Delete the send history for “${historyRunTitle(run)}”, including its recipient details and stored log? Saved campaigns will not be deleted.`
  )) return;
  button.disabled = true;
  try {
    const res = await fetch(`/api/history/${encodeURIComponent(run.id)}`, {method: "DELETE"});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not delete send history.");
    historyStopRequests.delete(run.id);
    showStatus("historyActionStatus", "Send history deleted.", "success");
    await loadSendHistory();
    await loadAnalytics();
    await loadDashboardRecent();
  } catch (err) {
    button.disabled = false;
    showStatus("historyActionStatus", err.message, "error");
  }
}

async function resumeHistoryRun(runId, button) {
  button.disabled = true;
  button.textContent = "Resuming…";
  try {
    const res = await fetch(`/api/resume/${encodeURIComponent(runId)}`, {method: "POST"});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not resume sending.");
    await loadSendHistory();
  } catch (err) {
    button.disabled = false;
    button.textContent = "Resume pending";
    alert(err.message);
  }
}

async function stopHistoryRun(runId) {
  const card = historyRunCards.get(runId);
  if (card) {
    card.stop.disabled = true;
    card.stop.textContent = "Stopping…";
  }
  try {
    const res = await fetch(`/api/cancel/${encodeURIComponent(runId)}`, {method: "POST"});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not stop sending.");
    historyStopRequests.add(runId);
    if (card) card.progressText.textContent = data.message;
    pollHistoryRun(runId);
  } catch (err) {
    if (card) {
      card.stop.disabled = false;
      card.stop.textContent = "Stop sending";
    }
    alert(err.message);
  }
}

async function pollHistoryRun(runId) {
  if (historyRunPolls.has(runId)) return;
  historyRunPolls.add(runId);
  let shouldContinue = false;
  let shouldReload = false;
  try {
    const res = await fetch("/api/status/" + encodeURIComponent(runId));
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not load send progress.");
    updateHistoryRunCard(runId, data);
    updateLiveSendPill(runId, data);
    if (data.finished || data.status === "paused") {
      historyStopRequests.delete(runId);
      shouldReload = true;
    } else {
      shouldContinue = true;
    }
  } catch (err) {
    const card = historyRunCards.get(runId);
    if (card) card.progressText.textContent = `Could not load send progress: ${err.message}`;
    shouldContinue = true;
  } finally {
    historyRunPolls.delete(runId);
  }
  if (shouldReload) await loadSendHistory();
  else if (shouldContinue) setTimeout(() => pollHistoryRun(runId), 1000);
}

async function openHistoryDetails(run) {
  historyDetailsRunId = run.id;
  historyDetailsRecipients = [];
  historyDetailsSortKey = "row";
  historyDetailsSortDirection = "asc";
  $("historyDetailsSearch").value = "";
  $("historyDetailsTitle").textContent = `${historyRunTitle(run)} — recipient details`;
  $("historyDetailsSummary").textContent = `${new Date(run.started_at).toLocaleString()} · Loading recipient status…`;
  $("historyDetailsResultCount").textContent = "";
  $("historyDetailsTable").innerHTML = "<p class='muted'>Loading recipient details…</p>";
  $("historyDetailsModal").classList.remove("hidden");
  try {
    const res = await fetch("/api/status/" + encodeURIComponent(run.id));
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not load recipient details.");
    if (historyDetailsRunId !== run.id) return;
    $("historyDetailsSummary").textContent = `${data.total} recipients · ${data.sent} accepted by mail server · ${data.bounced || 0} bounced · ${data.failed} sending failed · ${data.pending} waiting`;
    historyDetailsRecipients = data.recipients || [];
    renderHistoryRecipientDetails();
  } catch (err) {
    if (historyDetailsRunId === run.id) $("historyDetailsTable").innerHTML = `<p class="error">${escapeHtml(err.message)}</p>`;
  }
}

const historyDetailsColumns = [
  {key: "row", label: "Row"},
  {key: "email", label: "Email"},
  {key: "status", label: "Status"},
  {key: "attempts", label: "Attempts"},
  {key: "details", label: "Details"}
];

function historyDetailsValues(recipient) {
  return {
    row: recipient.row_index + 2,
    email: recipient.email,
    status: humanRecipientStatus(recipient.status),
    attempts: recipient.attempts,
    details: recipient.last_error || (recipient.status === "sent" ? "The mail server accepted the email; delivery is not confirmed." : "—")
  };
}

function renderHistoryRecipientDetails() {
  const area = $("historyDetailsTable");
  area.innerHTML = "";
  if (!historyDetailsRecipients.length) {
    area.innerHTML = "<p class='muted'>No recipient details are available for this send run.</p>";
    $("historyDetailsResultCount").textContent = "";
    return;
  }

  const query = $("historyDetailsSearch").value.trim().toLocaleLowerCase();
  const filtered = historyDetailsRecipients.filter(recipient => {
    const values = historyDetailsValues(recipient);
    return [...Object.values(values), recipient.status]
      .some(value => String(value).toLocaleLowerCase().includes(query));
  });
  const collator = new Intl.Collator(undefined, {numeric: true, sensitivity: "base"});
  filtered.sort((left, right) => {
    const leftValue = historyDetailsValues(left)[historyDetailsSortKey];
    const rightValue = historyDetailsValues(right)[historyDetailsSortKey];
    const comparison = typeof leftValue === "number" && typeof rightValue === "number"
      ? leftValue - rightValue
      : collator.compare(String(leftValue), String(rightValue));
    return historyDetailsSortDirection === "asc" ? comparison : -comparison;
  });
  $("historyDetailsResultCount").textContent = query
    ? `Showing ${filtered.length} of ${historyDetailsRecipients.length} recipients`
    : `${historyDetailsRecipients.length} recipients`;

  const table = document.createElement("table");
  table.className = "csv-table";
  const head = document.createElement("thead");
  const headerRow = document.createElement("tr");
  historyDetailsColumns.forEach(column => {
    const header = document.createElement("th");
    header.scope = "col";
    header.setAttribute("aria-sort", column.key === historyDetailsSortKey
      ? (historyDetailsSortDirection === "asc" ? "ascending" : "descending")
      : "none");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "history-details-sort";
    button.textContent = `${column.label}${column.key === historyDetailsSortKey ? (historyDetailsSortDirection === "asc" ? " ↑" : " ↓") : ""}`;
    button.onclick = () => {
      if (historyDetailsSortKey === column.key) {
        historyDetailsSortDirection = historyDetailsSortDirection === "asc" ? "desc" : "asc";
      } else {
        historyDetailsSortKey = column.key;
        historyDetailsSortDirection = "asc";
      }
      renderHistoryRecipientDetails();
    };
    header.append(button);
    headerRow.append(header);
  });
  head.append(headerRow);
  table.append(head);
  const body = document.createElement("tbody");
  if (!filtered.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = historyDetailsColumns.length;
    cell.className = "muted";
    cell.textContent = "No recipients match this filter.";
    row.append(cell);
    body.append(row);
  } else filtered.forEach(recipient => {
    const row = document.createElement("tr");
    const values = historyDetailsValues(recipient);
    historyDetailsColumns.forEach(column => {
      const cell = document.createElement("td");
      if (column.key === "status") cell.append(createStatusBadge(recipient.status, values[column.key]));
      else cell.textContent = String(values[column.key]);
      row.append(cell);
    });
    body.append(row);
  });
  table.append(body);
  area.append(table);
}

function closeHistoryDetailsModal() {
  historyDetailsRunId = null;
  $("historyDetailsModal").classList.add("hidden");
}


// Phase 4: standalone reusable email templates. The template editor is independent
// of Quick Send so users can create a template without a CSV or campaign.
function openTemplateEditor(template = null) {
  editingTemplateId = template ? template.id : null;
  $("templateName").value = template ? template.name : "";
  $("templateCategory").value = template ? (template.category || "") : "";
  $("templateSubject").value = template ? (template.subject || "") : "";
  templateQuill.root.innerHTML = template ? (template.body || "<p><br></p>") : "<p><br></p>";
  $("saveTemplateBtn").textContent = template ? "Update template" : "Save template";
  $("templateEditorPanel").classList.remove("hidden");
  showStatus("templateStatus", template ? `Editing “${template.name}”. Make changes and select Update template.` : "Write your subject and message, then select Save template.", "");
  templateQuill.focus();
  $("templateEditorPanel").scrollIntoView({behavior:"smooth",block:"start"});
}
function closeTemplateEditor() {
  editingTemplateId = null;
  $("templateName").value = "";
  $("templateCategory").value = "";
  $("templateSubject").value = "";
  templateQuill.root.innerHTML = "<p><br></p>";
  $("saveTemplateBtn").textContent = "Save template";
  $("templateEditorPanel").classList.add("hidden");
  showStatus("templateStatus", "", "");
}
async function loadTemplates() {
  try {
    const res = await fetch("/api/templates"), data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not load templates.");
    const select = $("templateSelect"); select.innerHTML = '<option value="">Choose a saved template</option>';
    const area = $("templateList"); area.innerHTML = "";
    data.templates.forEach(t => {
      const opt = document.createElement("option"); opt.value = t.id;
      opt.textContent = t.category ? `${t.name} (${t.category})` : t.name; select.append(opt);
      const item = document.createElement("div"); item.className = "management-item";
      const main = document.createElement("div"); main.className = "management-item-main";
      const title = document.createElement("strong"); title.textContent = t.name;
      const meta = document.createElement("div"); meta.className = "management-item-meta";
      meta.textContent = `${t.category || "Uncategorised"} · Subject: ${t.subject || "(no subject)"} · Updated ${new Date(t.updated_at).toLocaleString()}`;
      main.append(title, meta);
      const actions = document.createElement("div"); actions.className = "management-item-actions";
      const use = document.createElement("button"); use.className = "secondary"; use.textContent = "Use in Quick Send";
      use.onclick = () => { select.value = t.id; applySelectedTemplate(); };
      const edit = document.createElement("button"); edit.className = "secondary"; edit.textContent = "Edit"; edit.onclick = () => openTemplateEditor(t);
      const del = document.createElement("button"); del.className = "secondary"; del.textContent = "Delete";
      del.onclick = async () => {
        if (!await confirmAction("Delete template?", `Delete “${t.name}”?`)) return;
        try {
          const r = await fetch(`/api/templates/${encodeURIComponent(t.id)}`, {method:"DELETE"});
          const d = await r.json();
          if (!r.ok) throw new Error(d.error || "Could not delete template.");
          if (editingTemplateId === t.id) closeTemplateEditor();
          showStatus("templateStatus", "Template deleted.", "success");
          await loadTemplates();
        } catch (err) {
          showStatus("templateStatus", err.message, "error");
        }
      };
      actions.append(use, edit, del); item.append(main, actions); area.append(item);
    });
    if (!data.templates.length) area.innerHTML = '<p class="muted">No templates saved yet. Select “New template” to create your first one.</p>';
  } catch (err) { $("templateList").textContent = err.message; }
}
async function saveCurrentTemplate() {
  const name = $("templateName").value.trim();
  const subject = $("templateSubject").value.trim();
  const body = templateQuill.root.innerHTML;
  if (!name) return showStatus("templateStatus", "Enter a name for this template.", "error");
  if (!subject) return showStatus("templateStatus", "Enter an email subject.", "error");
  if (!templateQuill.getText().trim()) return showStatus("templateStatus", "Write the email message before saving.", "error");
  const res = await fetch("/api/templates", {method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({id:editingTemplateId,name,category:$("templateCategory").value,subject,body})});
  const data = await res.json();
  if (!res.ok) return showStatus("templateStatus", data.error || "Could not save template.", "error");
  await loadTemplates(); $("templateSelect").value = data.id;
  showStatus("templateStatus", editingTemplateId ? "Template updated successfully." : "Template saved successfully.", "success");
  editingTemplateId = data.id; $("saveTemplateBtn").textContent = "Update template";
}
async function applySelectedTemplate() {
  const id = $("templateSelect").value;
  if (!id) return alert("Choose a saved template first.");
  const res = await fetch("/api/templates"), data = await res.json();
  const t = (data.templates || []).find(x => x.id === id);
  if (!t) return alert("Template not found.");
  if (quickSendRunFinished) resetQuickSend();
  if ((token || $("subject").value || quill.getText().trim()) && !confirm("Applying this template will replace the current subject and message in Quick Send. Continue?")) return;
  $("subject").value = t.subject || ""; quill.root.innerHTML = t.body || "<p><br></p>";
  invalidateValidation(); navigateTo("quick-send"); showStep(2);
}

// Phase 5: preview and map CSV columns before saving a reusable contact group.
async function previewContactCsv() {
  const file = $("contactCsv").files[0];
  if (!file) return showStatus("contactStatus", "Choose a CSV file first.", "error");
  const form = new FormData(); form.append("csv", file);
  showStatus("contactStatus", "Reading CSV and preparing preview…", "");
  try {
    const res = await fetch("/api/contact-groups/preview", {method:"POST",body:form});
    const data = await res.json(); if (!res.ok) return showStatus("contactStatus", data.error || "Could not preview CSV.", "error");
    contactCsvHeaders = data.headers || [];
    const select = $("contactEmailColumn"); select.innerHTML = "";
    contactCsvHeaders.forEach(h => { const option = document.createElement("option"); option.value = h; option.textContent = h; select.append(option); });
    if (data.suggested_email_column) select.value = data.suggested_email_column;
    const area = $("contactCsvPreview"); area.innerHTML = "";
    const table = document.createElement("table"); table.className = "csv-table";
    const thead = document.createElement("thead"), hr = document.createElement("tr");
    contactCsvHeaders.forEach(h => { const th = document.createElement("th"); th.textContent = h; hr.append(th); });
    thead.append(hr); table.append(thead);
    const tbody = document.createElement("tbody");
    (data.preview || []).forEach(row => { const tr = document.createElement("tr"); contactCsvHeaders.forEach(h => { const td = document.createElement("td"); td.textContent = row[h] || ""; tr.append(td); }); tbody.append(tr); });
    table.append(tbody); area.append(table);
    $("contactCsvMapping").classList.remove("hidden");
    showStatus("contactStatus", `${data.total} rows found. Check the preview and confirm which column contains email addresses.`, "success");
  } catch (err) { showStatus("contactStatus", err.message, "error"); }
}
async function importContactGroup() {
  const file = $("contactCsv").files[0], name = $("contactGroupName").value.trim();
  if (!file) return showStatus("contactStatus", "Choose a CSV file first.", "error");
  if (!name) return showStatus("contactStatus", "Enter a group name.", "error");
  if (!contactCsvHeaders.length) return showStatus("contactStatus", "Preview the CSV before saving contacts.", "warning");
  const form = new FormData(); form.append("csv",file); form.append("name",name);
  form.append("description",$("contactGroupDescription").value); form.append("email_column",$("contactEmailColumn").value);
  showStatus("contactStatus", "Saving contacts…", "");
  const res = await fetch("/api/contact-groups/import", {method:"POST",body:form}), data = await res.json();
  if (!res.ok) return showStatus("contactStatus", data.error || "Import failed.", "error");
  showStatus("contactStatus", `Saved ${data.members} contacts in “${name}”. ${data.imported} new, ${data.updated} updated, ${data.skipped} skipped.`, "success");
  $("contactCsv").value = ""; $("contactCsvMapping").classList.add("hidden"); contactCsvHeaders = [];
  await loadContactGroups(); await loadAnalytics();
}
async function loadContactGroups() {
  const area = $("contactGroups");
  try {
    const res = await fetch("/api/contact-groups"), data = await res.json();
    if (!res.ok) throw new Error(data.error || "Could not load groups.");
    area.innerHTML = "";
    data.groups.forEach(g => {
      const item = document.createElement("div"); item.className = "management-item";
      const main = document.createElement("div"); main.className = "management-item-main";
      const title = document.createElement("strong"); title.textContent = g.name;
      const meta = document.createElement("div"); meta.className = "management-item-meta"; meta.textContent = `${g.member_count} contacts${g.description ? ` · ${g.description}` : ""}`;
      main.append(title, meta);
      const actions = document.createElement("div"); actions.className = "management-item-actions";
      const load = document.createElement("button"); load.className = "secondary"; load.textContent = "Use in Quick Send"; load.onclick = () => loadGroupIntoQuickSend(g.id,g.name);
      const exp = createDownloadLink(`/api/contact-groups/${encodeURIComponent(g.id)}/csv`, "Download CSV");
      const del = document.createElement("button"); del.className = "secondary"; del.textContent = "Delete group";
      del.onclick = async () => {
        if (!await confirmAction("Delete contact group?", `Delete “${g.name}”? The contacts themselves will be retained.`)) return;
        try {
          const r = await fetch(`/api/contact-groups/${encodeURIComponent(g.id)}`, {method:"DELETE"});
          const d = await r.json();
          if (!r.ok) throw new Error(d.error || "Could not delete contact group.");
          showStatus("contactStatus", "Contact group deleted.", "success");
          await loadContactGroups(); await loadAnalytics();
        } catch (err) {
          showStatus("contactStatus", err.message, "error");
        }
      };
      actions.append(load,exp,del); item.append(main,actions); area.append(item);
    });
    if (!data.groups.length) area.innerHTML = '<p class="muted">No contact groups yet. Import a CSV above to create one.</p>';
  } catch (err) { area.textContent = err.message; }
}
async function loadGroupIntoQuickSend(id,name) {
  if (quickSendRunFinished) resetQuickSend();
  if (token && !confirm("Loading this group replaces the current Quick Send recipient data. Continue?")) return;
  const res = await fetch(`/api/contact-groups/${encodeURIComponent(id)}/csv`); if (!res.ok) return alert("Could not load this contact group.");
  const blob = await res.blob(); const file = new File([blob],`${name.replace(/[^A-Za-z0-9_-]/g,"_")}.csv`,{type:"text/csv"});
  const dt = new DataTransfer(); dt.items.add(file); $("csvFile").files = dt.files;
  renderFileSelection("csvFile", "recipientCsvSelection");
  await uploadCsv({fromContactGroup:true}); navigateTo("quick-send"); showStep(0);
}

// Phase 6: reporting. SMTP acceptance is deliberately labelled separately from delivery.
async function loadAnalytics() {
  const area=$("analyticsDashboard"), campaigns=$("analyticsCampaigns");
  area.innerHTML = Array.from({length: 4}, () => '<div class="analytics-card analytics-card-loading"><span></span><span></span></div>').join("");
  campaigns.innerHTML = '<p class="muted">Loading campaign analytics…</p>';
  try {
    const res=await fetch("/api/analytics"),data=await res.json(); if(!res.ok)throw new Error(data.error||"Could not load analytics.");
    const t=data.totals||{}; const cards=[
      ["Send runs",t.runs||0],["Recipients processed",t.recipients||0],["Accepted by mail server",t.accepted||0],
      ["Bounced",t.bounced||0],["Sending failures",t.failed||0],["Saved contacts",data.contacts||0],
      ["Contact groups",data.contact_groups||0],["Email templates",data.templates||0]
    ];
    area.innerHTML=""; cards.forEach(([label,value])=>{const card=document.createElement("div");card.className="analytics-card";const strong=document.createElement("strong");strong.textContent=Number(value).toLocaleString();const caption=document.createElement("span");caption.textContent=label;card.append(strong,caption);area.append(card);});
    campaigns.innerHTML="<h3>Campaign performance</h3>";
    campaigns.append(createDownloadLink("/api/analytics/export.csv", "Download analytics CSV"));
    if(!data.campaigns.length){campaigns.innerHTML+='<p class="muted">No saved campaign activity yet.</p>';return;}
    const table=document.createElement("table");table.className="csv-table";table.innerHTML="<thead><tr><th>Campaign</th><th>Runs</th><th>Recipients</th><th>Accepted</th><th>Bounced</th><th>Failed</th></tr></thead>";
    const body=document.createElement("tbody"); data.campaigns.forEach(c=>{const tr=document.createElement("tr");[c.name,c.runs,c.recipients,c.accepted,c.bounced,c.failed].forEach(v=>{const td=document.createElement("td");td.textContent=String(v??"");tr.append(td);});body.append(tr);});table.append(body);campaigns.append(table);
  } catch(err) {
    renderRetryState(area, "Analytics couldn’t load", err.message, loadAnalytics);
    renderRetryState(campaigns, "Campaign analytics couldn’t load", err.message, loadAnalytics);
  }
}
