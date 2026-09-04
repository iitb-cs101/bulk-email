let quill;
let token = null;
let rowCount = 0;
let headers = [];
let currentPreviews = [];
let statusTimer = null;

document.addEventListener("DOMContentLoaded", () => {
  quill = new Quill("#editor", {
    theme: "snow",
    modules: { toolbar: "#toolbar" },
    placeholder: "Write your email here..."
  });

  document.getElementById("uploadBtn").onclick = uploadCsv;
  document.getElementById("validateBtn").onclick = validate;
  document.getElementById("previewBtn").onclick = preview;
  document.getElementById("testBtn").onclick = testEmail;
  document.getElementById("sendBtn").onclick = confirmSend;
  document.getElementById("cancelBtn").onclick = cancelSend;
  document.getElementById("closeModal").onclick = closeModal;

  quill.on("text-change", () => {
    document.getElementById("validation").innerHTML = "";
    updateSummary();
  });
  document.getElementById("subject").addEventListener("input", updateSummary);
});

function bodyHtml() {
  return quill.root.innerHTML;
}

async function uploadCsv() {
  const input = document.getElementById("csvFile");
  if (!input.files.length) return showStatus("csvInfo", "Choose a CSV file first.", "error");

  const form = new FormData();
  form.append("csv", input.files[0]);

  showStatus("csvInfo", "Uploading and reading CSV...", "");
  const res = await fetch("/api/upload", {method: "POST", body: form});
  const data = await res.json();

  if (!res.ok) return showStatus("csvInfo", data.error || "Upload failed.", "error");

  token = data.token;
  headers = data.headers;
  rowCount = data.row_count;

  showStatus("csvInfo",
    `✓ ${data.filename} loaded — ${rowCount} data row(s), ${headers.length} column(s).`,
    "success"
  );

  renderCsvPreview(data.preview);
  renderVariables();
  populateTestRows();
  updateSummary();
}

function renderCsvPreview(rows) {
  const area = document.getElementById("csvPreview");
  if (!rows.length) {
    area.innerHTML = "<p class='warning'>The CSV has headers but no data rows.</p>";
    return;
  }

  let html = "<h3>First " + rows.length + " row(s) for reference</h3><div class='table-wrap'><table class='csv-table'><thead><tr>";
  headers.forEach(h => html += `<th>${escapeHtml(h)}</th>`);
  html += "</tr></thead><tbody>";
  rows.forEach(row => {
    html += "<tr>";
    headers.forEach(h => html += `<td>${escapeHtml(row[h] || "")}</td>`);
    html += "</tr>";
  });
  html += "</tbody></table></div>";
  area.innerHTML = html;
}

function renderVariables() {
  const area = document.getElementById("variables");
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
  document.getElementById("variableHint").textContent =
    "Click a variable to insert it at the cursor.";
}

function insertVariable(name) {
  const range = quill.getSelection(true);
  const text = `{{${name}}}`;
  quill.insertText(range ? range.index : quill.getLength() - 1, text);
  quill.setSelection((range ? range.index : quill.getLength() - 1) + text.length);
}

function populateTestRows() {
  const select = document.getElementById("testRow");
  select.innerHTML = "";
  Math.min(rowCount, 10);
  for (let i = 0; i < Math.min(rowCount, 10); i++) {
    const opt = document.createElement("option");
    opt.value = i;
    opt.textContent = `CSV row ${i + 1}`;
    select.appendChild(opt);
  }
}

async function validate() {
  if (!token) return showValidation("Upload a CSV first.", "error");

  const res = await fetch("/api/validate", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      token, body: bodyHtml(), subject: document.getElementById("subject").value
    })
  });
  const data = await res.json();

  if (!res.ok) return showValidation(data.error || "Validation failed.", "error");

  let messages = [];
  if (!data.subject_present) messages.push("Subject is blank.");
  if (data.missing_variables.length)
    messages.push("Unknown variables: " + data.missing_variables.join(", "));
  if (data.empty_email_count)
    messages.push(`${data.empty_email_count} row(s) have a blank Email field.`);

  if (!messages.length) {
    showValidation(`✓ Valid. ${data.row_count} email(s) ready to send.`, "success");
    document.getElementById("sendBtn").disabled = false;
  } else {
    showValidation("⚠ " + messages.join("<br>"), "error");
    document.getElementById("sendBtn").disabled = true;
  }
  updateSummary();
}

async function preview() {
  if (!token) return showValidation("Upload a CSV first.", "error");

  const res = await fetch("/api/preview", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      token, body: bodyHtml(), subject: document.getElementById("subject").value
    })
  });
  const data = await res.json();
  if (!res.ok) return showValidation(data.error, "error");

  currentPreviews = data.previews;
  renderPreviewModal();
}

function renderPreviewModal() {
  const tabs = document.getElementById("previewTabs");
  tabs.innerHTML = "";
  currentPreviews.forEach((p, i) => {
    const b = document.createElement("button");
    b.className = "tab" + (i === 0 ? " active" : "");
    b.textContent = `Row ${i + 1}`;
    b.onclick = () => showPreview(i);
    tabs.appendChild(b);
  });
  showPreview(0);
  document.getElementById("previewModal").classList.remove("hidden");
}

function showPreview(index) {
  document.querySelectorAll(".tab").forEach((b, i) => b.classList.toggle("active", i === index));
  const p = currentPreviews[index];
  document.getElementById("previewContent").innerHTML = `
    <div class="preview-box">
      <div class="preview-meta">
        <strong>To:</strong> ${escapeHtml(p.to)}<br>
        <strong>Subject:</strong> ${escapeHtml(p.subject)}
      </div>
      <div>${p.body}</div>
    </div>`;
}

function closeModal() {
  document.getElementById("previewModal").classList.add("hidden");
}

async function testEmail() {
  if (!token) return showStatus("testResult", "Upload a CSV first.", "error");

  const address = document.getElementById("testAddress").value.trim();
  if (!address) return showStatus("testResult", "Enter your test email address.", "error");

  showStatus("testResult", "Sending test email...", "");
  const res = await fetch("/api/test-email", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      token,
      body: bodyHtml(),
      subject: document.getElementById("subject").value,
      test_address: address,
      row_index: Number(document.getElementById("testRow").value || 0)
    })
  });
  const data = await res.json();
  showStatus("testResult", res.ok ? "✓ " + data.message : "✗ " + data.error,
             res.ok ? "success" : "error");
}

async function confirmSend() {
  const validation = await fetch("/api/validate", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      token, body: bodyHtml(), subject: document.getElementById("subject").value
    })
  });
  const v = await validation.json();
  if (!validation.ok || !v.valid) {
    showValidation("Please fix the validation errors before sending.", "error");
    if (v.missing_variables?.length)
      showValidation("Unknown variables: " + v.missing_variables.join(", "), "error");
    return;
  }

  const ok = confirm(
    `You are about to send ${rowCount} email(s).\n\n` +
    `Please make sure you have already sent a test email and checked the preview.\n\n` +
    `Send now?`
  );
  if (!ok) return;

  const res = await fetch("/api/send", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      token, body: bodyHtml(), subject: document.getElementById("subject").value
    })
  });
  const data = await res.json();
  if (!res.ok) return showValidation(data.error, "error");

  document.getElementById("sendBtn").disabled = true;
  document.getElementById("progressArea").classList.remove("hidden");
  pollStatus(data.job_id);
}

async function pollStatus(jobId) {
  const res = await fetch("/api/status/" + jobId);
  const data = await res.json();
  if (!res.ok) return;

  const pct = data.total ? Math.round((data.processed / data.total) * 100) : 0;
  document.getElementById("progressBar").style.width = pct + "%";
  document.getElementById("progressText").textContent =
    `${data.processed} / ${data.total} processed — ` +
    `${data.sent} sent, ${data.failed} failed — ${data.status}`;

  if (data.finished) {
    if (data.log_file) {
      const link = document.getElementById("logLink");
      link.href = "/api/log/" + jobId;
      link.classList.remove("hidden");
    }
    document.getElementById("cancelBtn").disabled = true;
    return;
  }
  statusTimer = setTimeout(() => pollStatus(jobId), 1000);
}

async function cancelSend() {
  const ok = confirm("Stop sending after the current email finishes?");
  if (!ok) return;
  const jobId = findCurrentJobId();
  if (!jobId) return;
  const res = await fetch("/api/cancel/" + jobId, {method: "POST"});
  const data = await res.json();
  showStatus("progressText", data.message || data.error, res.ok ? "warning" : "error");
}

let currentJobId = null;
const originalPoll = pollStatus;
pollStatus = async function(jobId) {
  currentJobId = jobId;
  return originalPoll(jobId);
};
function findCurrentJobId() { return currentJobId; }

function updateSummary() {
  const el = document.getElementById("sendSummary");
  if (!token) {
    el.textContent = "Upload a CSV and validate the template first.";
    return;
  }
  el.textContent = `${rowCount} email(s) will be sent. Use Preview and Send test email before the final send.`;
}

function showValidation(message, type) {
  const el = document.getElementById("validation");
  el.innerHTML = message;
  el.className = "validation " + type;
}

function showStatus(id, message, type) {
  const el = document.getElementById(id);
  el.innerHTML = message;
  el.className = "status " + type;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({
    "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#039;"
  }[c]));
}
