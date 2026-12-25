"use strict";

const state = {
  // Always kept sorted alphabetically by name (case-insensitive).
  participants: [],
  // Map of `${giverKey}\0${recipientKey}` -> true when EXCLUDED (false/0).
  // Absence means ALLOWED (true/1). Diagonal is always locked as excluded.
  blockedEdges: new Set(),
  savedHistory: [],
  nextId: 1,
  lastAddedId: null,
};

const els = {
  addForm: document.getElementById("add-name-form"),
  nameInput: document.getElementById("participant-name"),
  nameError: document.getElementById("name-error"),
  nameErrorText: document.getElementById("name-error-text"),
  participantList: document.getElementById("participant-list"),
  emptyRoster: document.getElementById("empty-roster"),
  rosterBadge: document.getElementById("roster-badge"),
  statCount: document.getElementById("stat-count"),
  statMatrixSize: document.getElementById("stat-matrix-size"),
  statBlocked: document.getElementById("stat-blocked"),

  assignmentForm: document.getElementById("assignment-form"),
  matrixSizeBadge: document.getElementById("matrix-size-badge"),
  matrixEmpty: document.getElementById("matrix-empty"),
  matrixWrapper: document.getElementById("matrix-wrapper"),
  matrixHead: document.getElementById("matrix-head"),
  matrixBody: document.getElementById("matrix-body"),
  resetMatrixBtn: document.getElementById("reset-matrix-btn"),

  loadSampleBtn: document.getElementById("load-sample-btn"),
  clearAllBtn: document.getElementById("clear-all-btn"),

  historyBadge: document.getElementById("history-badge"),
  useSavedHistory: document.getElementById("use-saved-history"),
  clearHistoryBtn: document.getElementById("clear-history-btn"),
  savedHistoryList: document.getElementById("saved-history-list"),
  manualHistoryText: document.getElementById("manual-history-text"),
  manualHistoryYear: document.getElementById("manual-history-year"),
  saveManualHistoryBtn: document.getElementById("save-manual-history-btn"),
  historyFeedback: document.getElementById("history-feedback"),

  dryRunCheckbox: document.getElementById("dry-run-checkbox"),
  saveHistoryCheckbox: document.getElementById("save-history-checkbox"),
  submitBtn: document.getElementById("submit-btn"),

  resultSection: document.getElementById("result-section"),
  resultBanner: document.getElementById("result-banner"),
  resultDetails: document.getElementById("result-details"),

  announcer: document.getElementById("live-announcer"),
};

const edgeKey = (giverId, recipientId) => `${giverId}\0${recipientId}`;

const nameCollator = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });

function compareParticipants(a, b) {
  return nameCollator.compare(a.name, b.name);
}

function announce(message) {
  els.announcer.textContent = "";
  requestAnimationFrame(() => {
    els.announcer.textContent = message;
  });
}

/* ---------- ARIA & :user-invalid synchronization ---------- */
const flaggedInvalid = new WeakSet();
const announcedInvalid = new WeakSet();
let announceTimer = null;
let announcedField = null;

function linkError(el, shown) {
  const errorId = el.dataset.error;
  if (!errorId) return;
  const ids = (el.getAttribute("aria-describedby") || "")
    .split(/\s+/)
    .filter((id) => id && id !== errorId);
  if (shown) ids.push(errorId);
  if (ids.length) el.setAttribute("aria-describedby", ids.join(" "));
  else el.removeAttribute("aria-describedby");
}

function supportsUserInvalid() {
  return typeof CSS !== "undefined" && CSS.supports("selector(:user-invalid)");
}

function syncAria(el, shouldAnnounce = false) {
  if (!el || !el.matches?.("input, select, textarea")) return;
  const invalid = supportsUserInvalid()
    ? el.matches(":user-invalid")
    : el.classList.contains("user-invalid-fallback");
  if (invalid) {
    if (shouldAnnounce && !announcedInvalid.has(el)) {
      const errorEl = el.dataset.error ? document.getElementById(el.dataset.error) : null;
      if (errorEl) {
        const label = el.labels?.[0]?.textContent?.trim() || "";
        clearTimeout(announceTimer);
        announcedField = el;
        announceTimer = setTimeout(() => {
          announce(`${label ? `${label}: ` : ""}${errorEl.textContent.trim()}`);
        }, 450);
        announcedInvalid.add(el);
      }
    }
    el.setAttribute("aria-invalid", "true");
    linkError(el, true);
    flaggedInvalid.add(el);
  } else if (flaggedInvalid.has(el) || el.getAttribute("aria-invalid") !== "true") {
    el.setAttribute("aria-invalid", "false");
    linkError(el, false);
    flaggedInvalid.delete(el);
    announcedInvalid.delete(el);
    if (announcedField === el) {
      clearTimeout(announceTimer);
      els.announcer.textContent = "";
    }
  }
}

document.addEventListener(
  "blur",
  (e) => {
    const target = e.target;
    if (target.matches?.(".email-wrap input") && !supportsUserInvalid()) {
      const isValid = target.validity.valid;
      target.classList.toggle("user-invalid-fallback", !isValid);
    }
    syncAria(target, true);
  },
  true
);

document.addEventListener("input", (e) => {
  const target = e.target;
  if (target.matches?.(".email-wrap input") && !supportsUserInvalid()) {
    target.classList.toggle("user-invalid-fallback", !target.validity.valid);
  }
  if (target.hasAttribute("aria-invalid")) {
    syncAria(target);
  }
});

document.addEventListener(
  "invalid",
  (e) => {
    const target = e.target;
    if (!supportsUserInvalid()) {
      target.classList.add("user-invalid-fallback");
    }
    announcedInvalid.add(target);
    syncAria(target);
  },
  true
);

/* ---------- Participant management ---------- */
function setNameError(message) {
  if (!message) {
    els.nameError.hidden = true;
    els.nameInput.setAttribute("aria-invalid", "false");
    linkError(els.nameInput, false);
    return;
  }
  els.nameErrorText.textContent = message;
  els.nameError.hidden = false;
  els.nameInput.setAttribute("aria-invalid", "true");
  linkError(els.nameInput, true);
  announce(message);
}

function addParticipant(rawName, email = "") {
  const name = rawName.trim();
  if (!name) {
    setNameError("Enter a name before adding.");
    els.nameInput.focus();
    return false;
  }
  const duplicate = state.participants.some(
    (p) => p.name.toLocaleLowerCase() === name.toLocaleLowerCase()
  );
  if (duplicate) {
    setNameError(`"${name}" is already in the list. Each participant needs a unique name.`);
    els.nameInput.focus();
    els.nameInput.select();
    return false;
  }

  const participant = {
    id: state.nextId++,
    name,
    email: email.trim(),
  };
  state.participants.push(participant);
  state.participants.sort(compareParticipants);
  state.lastAddedId = participant.id;
  setNameError("");
  renderAll();
  announce(`Added ${name}. ${state.participants.length} participants in alphabetical order.`);
  return true;
}

function removeParticipant(id) {
  const target = state.participants.find((p) => p.id === id);
  if (!target) return;
  state.participants = state.participants.filter((p) => p.id !== id);
  // Clean up any blocked edges referencing this participant.
  for (const key of Array.from(state.blockedEdges)) {
    const [g, r] = key.split("\0").map(Number);
    if (g === id || r === id) {
      state.blockedEdges.delete(key);
    }
  }
  state.lastAddedId = null;
  renderAll();
  announce(`Removed ${target.name}.`);
  els.nameInput.focus();
}

function countBlockedOffDiagonal() {
  let count = 0;
  const ids = new Set(state.participants.map((p) => p.id));
  for (const key of state.blockedEdges) {
    const [g, r] = key.split("\0").map(Number);
    if (g !== r && ids.has(g) && ids.has(r)) {
      count += 1;
    }
  }
  return count;
}

/* ---------- Rendering ---------- */
function renderStats() {
  const n = state.participants.length;
  const blocked = countBlockedOffDiagonal();
  els.statCount.textContent = String(n);
  els.statMatrixSize.textContent = `${n + 1} × ${n + 1}`;
  els.statBlocked.textContent = String(blocked);
  els.rosterBadge.textContent = `${n} ${n === 1 ? "name" : "names"}`;
  els.matrixSizeBadge.textContent = `${n + 1} × ${n + 1}`;
  els.clearAllBtn.hidden = n === 0;
  els.resetMatrixBtn.hidden = blocked === 0;
}

function renderParticipantList() {
  const list = els.participantList;
  const n = state.participants.length;
  els.emptyRoster.hidden = n > 0;
  list.hidden = n === 0;

  list.replaceChildren();
  state.participants.forEach((p, idx) => {
    const li = document.createElement("li");
    li.className = "participant-row";
    if (p.id === state.lastAddedId) {
      li.classList.add("is-new");
    }

    const nameCell = document.createElement("div");
    nameCell.className = "participant-name-cell";

    const indexPill = document.createElement("span");
    indexPill.className = "participant-index";
    indexPill.textContent = String(idx + 1);
    indexPill.setAttribute("aria-hidden", "true");

    const nameText = document.createElement("span");
    nameText.id = `pname-${p.id}`;
    nameText.textContent = p.name;

    nameCell.append(indexPill, nameText);

    const emailWrap = document.createElement("div");
    emailWrap.className = "email-wrap";

    const emailLabel = document.createElement("label");
    emailLabel.className = "visually-hidden";
    emailLabel.htmlFor = `email-${p.id}`;
    emailLabel.textContent = `Email address for ${p.name}`;

    const emailInput = document.createElement("input");
    emailInput.type = "email";
    emailInput.id = `email-${p.id}`;
    emailInput.name = `email_${p.id}`;
    emailInput.value = p.email;
    emailInput.required = true;
    emailInput.placeholder = `${p.name.toLowerCase().replace(/\s+/g, ".")}@example.com`;
    emailInput.autocomplete = "off";
    emailInput.setAttribute("autocorrect", "off");
    emailInput.setAttribute("autocapitalize", "none");
    emailInput.setAttribute("spellcheck", "false");
    emailInput.setAttribute("aria-invalid", "false");
    emailInput.dataset.error = `email-error-${p.id}`;

    emailInput.addEventListener("input", () => {
      p.email = emailInput.value;
    });

    const emailError = document.createElement("div");
    emailError.id = `email-error-${p.id}`;
    emailError.className = "error-msg";
    const errIcon = document.createElement("span");
    errIcon.setAttribute("role", "img");
    errIcon.setAttribute("aria-label", "Error");
    errIcon.textContent = "!";
    const errText = document.createElement("span");
    errText.textContent = `Enter a valid email address for ${p.name}.`;
    emailError.append(errIcon, errText);

    emailWrap.append(emailLabel, emailInput, emailError);

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "remove-btn";
    removeBtn.textContent = "X";
    removeBtn.setAttribute("aria-label", `Remove ${p.name}`);
    removeBtn.title = `Remove ${p.name}`;
    removeBtn.addEventListener("click", () => removeParticipant(p.id));

    li.append(nameCell, emailWrap, removeBtn);
    list.append(li);
  });
}

function updateMatrixButtonVisual(btn, giver, recipient, locked, blocked) {
  if (locked) {
    btn.className = "matrix-cell-btn is-locked";
    btn.textContent = "✕";
    btn.disabled = true;
    btn.setAttribute("aria-label", `${giver.name} cannot be their own Secret Santa (locked).`);
    return;
  }
  btn.disabled = false;
  btn.setAttribute("aria-pressed", blocked ? "true" : "false");
  if (blocked) {
    btn.className = "matrix-cell-btn is-blocked";
    btn.textContent = "✕";
    btn.setAttribute("aria-label", `${giver.name} will not gift to ${recipient.name}. Click to allow.`);
    btn.title = `${giver.name} → ${recipient.name}: Excluded`;
  } else {
    btn.className = "matrix-cell-btn is-allowed";
    btn.textContent = "✓";
    btn.setAttribute("aria-label", `${giver.name} can gift to ${recipient.name}. Click to exclude.`);
    btn.title = `${giver.name} → ${recipient.name}: Allowed`;
  }
}

function highlightHeaders(rowIdx, colIdx) {
  els.matrixHead.querySelectorAll("th.is-highlight").forEach((el) => el.classList.remove("is-highlight"));
  els.matrixBody.querySelectorAll("th.is-highlight").forEach((el) => el.classList.remove("is-highlight"));
  if (rowIdx === null || colIdx === null) return;
  const colHeader = els.matrixHead.querySelector(`th[data-col="${colIdx}"]`);
  const rowHeader = els.matrixBody.querySelector(`th[data-row="${rowIdx}"]`);
  if (colHeader) colHeader.classList.add("is-highlight");
  if (rowHeader) rowHeader.classList.add("is-highlight");
}

function renderMatrix() {
  const n = state.participants.length;
  els.matrixEmpty.hidden = n >= 2;
  els.matrixWrapper.hidden = n < 2;

  els.matrixHead.replaceChildren();
  els.matrixBody.replaceChildren();

  if (n < 2) return;

  // Header row: top-left blank corner + N names alphabetically (recipients)
  const headRow = document.createElement("tr");
  const corner = document.createElement("th");
  corner.scope = "col";
  corner.className = "corner-cell";
  const cornerHidden = document.createElement("span");
  cornerHidden.className = "visually-hidden";
  cornerHidden.textContent = "Gift giver (rows) to recipient (columns)";
  corner.append(cornerHidden);
  headRow.append(corner);

  state.participants.forEach((recipient, colIdx) => {
    const th = document.createElement("th");
    th.scope = "col";
    th.dataset.col = String(colIdx);
    th.textContent = recipient.name;
    th.title = `Recipient: ${recipient.name}`;
    headRow.append(th);
  });
  els.matrixHead.append(headRow);

  // Body rows: N rows, each starts with giver name + N toggle cells
  state.participants.forEach((giver, rowIdx) => {
    const tr = document.createElement("tr");
    const rowHeader = document.createElement("th");
    rowHeader.scope = "row";
    rowHeader.dataset.row = String(rowIdx);
    rowHeader.textContent = giver.name;
    rowHeader.title = `Giver: ${giver.name}`;
    tr.append(rowHeader);

    state.participants.forEach((recipient, colIdx) => {
      const td = document.createElement("td");
      const btn = document.createElement("button");
      btn.type = "button";
      const isLocked = rowIdx === colIdx;
      const key = edgeKey(giver.id, recipient.id);
      const isBlocked = isLocked || state.blockedEdges.has(key);

      updateMatrixButtonVisual(btn, giver, recipient, isLocked, isBlocked);

      if (!isLocked) {
        btn.addEventListener("click", () => {
          const currentlyBlocked = state.blockedEdges.has(key);
          if (currentlyBlocked) {
            state.blockedEdges.delete(key);
          } else {
            state.blockedEdges.add(key);
          }
          const nowBlocked = !currentlyBlocked;
          updateMatrixButtonVisual(btn, giver, recipient, false, nowBlocked);
          renderStats();
          announce(
            nowBlocked
              ? `Excluded ${giver.name} gifting to ${recipient.name}.`
              : `Allowed ${giver.name} gifting to ${recipient.name}.`
          );
        });
      }

      btn.addEventListener("pointerenter", () => highlightHeaders(rowIdx, colIdx));
      btn.addEventListener("focus", () => highlightHeaders(rowIdx, colIdx));
      btn.addEventListener("blur", () => highlightHeaders(null, null));

      td.append(btn);
      tr.append(td);
    });

    els.matrixBody.append(tr);
  });
}

els.matrixBody.addEventListener("pointerleave", () => highlightHeaders(null, null));

function renderHistory() {
  const count = state.savedHistory.length;
  els.historyBadge.textContent = `${count} saved`;
  els.clearHistoryBtn.hidden = count === 0;
  els.savedHistoryList.replaceChildren();

  if (count === 0) {
    const p = document.createElement("p");
    p.className = "card-note";
    p.textContent = "No saved draws yet.";
    els.savedHistoryList.append(p);
    return;
  }

  state.savedHistory.forEach((entry) => {
    const row = document.createElement("div");
    row.className = "history-entry";
    const yearEl = document.createElement("strong");
    yearEl.textContent = entry.year ? `${entry.year}` : "Past draw";
    const pairsEl = document.createElement("span");
    pairsEl.className = "history-pairs";
    const mapping = entry.mapping || {};
    pairsEl.textContent = Object.entries(mapping)
      .map(([g, r]) => `${g} → ${r}`)
      .join(", ");
    row.append(yearEl, pairsEl);
    els.savedHistoryList.append(row);
  });
}

function renderAll() {
  renderStats();
  renderParticipantList();
  renderMatrix();
}

/* ---------- History helpers ---------- */
function parseManualHistory(text) {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (lines.length === 0) return { mapping: {}, error: null };

  const mapping = {};
  for (let i = 0; i < lines.length; i += 1) {
    const match = lines[i].match(/^(.+?)\s*(?:->|→|=>|,)\s*(.+)$/);
    if (!match) {
      return {
        mapping: null,
        error: `Line ${i + 1} ("${lines[i]}") should look like "Alice -> Bob".`,
      };
    }
    const giver = match[1].trim();
    const recipient = match[2].trim();
    if (!giver || !recipient) {
      return { mapping: null, error: `Line ${i + 1} has an empty name.` };
    }
    if (giver.toLocaleLowerCase() === recipient.toLocaleLowerCase()) {
      return { mapping: null, error: `Line ${i + 1}: ${giver} cannot gift to themselves.` };
    }
    mapping[giver] = recipient;
  }
  return { mapping, error: null };
}

function setHistoryFeedback(message, isError = false) {
  els.historyFeedback.textContent = message;
  els.historyFeedback.classList.toggle("is-error", isError);
}

async function fetchHistory() {
  try {
    const res = await fetch("/api/history");
    if (!res.ok) return;
    const data = await res.json();
    if (data.ok && Array.isArray(data.history)) {
      state.savedHistory = data.history;
      renderHistory();
    }
  } catch {
    // Server may be offline; leave local history empty.
  }
}

/* ---------- Results rendering ---------- */
function showErrorResult(message, flagged = false) {
  els.resultSection.hidden = false;
  els.resultBanner.className = "result-banner is-error";
  els.resultBanner.textContent = flagged ? `Flagged — Impossible: ${message}` : `Error: ${message}`;
  els.resultDetails.replaceChildren();
  els.resultSection.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function showSuccessResult(data) {
  els.resultSection.hidden = false;
  els.resultBanner.className = "result-banner is-success";
  const delivery = data.delivery || {};
  const isLogged = delivery.mode === "logged";

  els.resultBanner.textContent = isLogged
    ? `Test mode complete — ${delivery.logged_count} email message(s) logged (no real emails sent).`
    : `Success — ${delivery.sent_count} Secret Santa email(s) sent.`;

  els.resultDetails.replaceChildren();

  if (Array.isArray(data.blocked_previous_edges) && data.blocked_previous_edges.length > 0) {
    const note = document.createElement("p");
    note.className = "blocked-note";
    note.textContent = `Excluded ${data.blocked_previous_edges.length} match(es) from previous years.`;
    els.resultDetails.append(note);
  }

  if (isLogged && Array.isArray(data.cycle)) {
    const cycleHeading = document.createElement("h3");
    cycleHeading.className = "card-title";
    cycleHeading.textContent = "Monocyclic Assignment Graph";
    const cycleBox = document.createElement("div");
    cycleBox.className = "cycle-pill";
    cycleBox.textContent = data.cycle.join(" → ");
    els.resultDetails.append(cycleHeading, cycleBox);
  }

  if (isLogged && Array.isArray(delivery.messages)) {
    const msgHeading = document.createElement("h3");
    msgHeading.className = "card-title";
    msgHeading.textContent = "Logged Email Payloads";
    const grid = document.createElement("div");
    grid.className = "email-log-grid";

    delivery.messages.forEach((msg) => {
      const item = document.createElement("article");
      item.className = "email-log-item";

      const meta = document.createElement("div");
      meta.className = "email-log-meta";

      const toSpan = document.createElement("span");
      const toStrong = document.createElement("strong");
      toStrong.textContent = "To: ";
      toSpan.append(toStrong, `${msg.giver} <${msg.to}>`);

      const subjSpan = document.createElement("span");
      const subjStrong = document.createElement("strong");
      subjStrong.textContent = "Subject: ";
      subjSpan.append(subjStrong, msg.subject);

      meta.append(toSpan, subjSpan);

      const body = document.createElement("pre");
      body.className = "email-log-body";
      body.textContent = msg.body;

      item.append(meta, body);
      grid.append(item);
    });

    els.resultDetails.append(msgHeading, grid);
  }

  els.resultSection.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/* ---------- Events ---------- */
els.addForm.addEventListener("submit", (event) => {
  event.preventDefault();
  if (addParticipant(els.nameInput.value)) {
    els.nameInput.value = "";
    els.nameInput.focus();
  }
});

els.nameInput.addEventListener("input", () => {
  if (!els.nameError.hidden) {
    setNameError("");
  }
});

els.resetMatrixBtn.addEventListener("click", () => {
  state.blockedEdges.clear();
  renderStats();
  renderMatrix();
  announce("Cleared all manual exclusions.");
});

els.loadSampleBtn.addEventListener("click", () => {
  state.participants = [];
  state.blockedEdges.clear();
  state.nextId = 1;
  state.lastAddedId = null;
  const sample = [
    ["Maya", "maya@example.com"],
    ["Alex", "alex@example.com"],
    ["Sam", "sam@example.com"],
    ["Elena", "elena@example.com"],
    ["Devon", "devon@example.com"],
  ];
  sample.forEach(([name, email]) => {
    state.participants.push({ id: state.nextId++, name, email });
  });
  state.participants.sort(compareParticipants);
  els.resultSection.hidden = true;
  renderAll();
  announce("Loaded 5 sample participants in alphabetical order.");
});

els.clearAllBtn.addEventListener("click", () => {
  state.participants = [];
  state.blockedEdges.clear();
  state.lastAddedId = null;
  els.resultSection.hidden = true;
  renderAll();
  announce("Cleared all participants.");
  els.nameInput.focus();
});

els.saveManualHistoryBtn.addEventListener("click", async () => {
  const { mapping, error } = parseManualHistory(els.manualHistoryText.value);
  if (error) {
    setHistoryFeedback(error, true);
    els.manualHistoryText.focus();
    return;
  }
  if (!mapping || Object.keys(mapping).length === 0) {
    setHistoryFeedback("Enter at least one pairing before saving.", true);
    els.manualHistoryText.focus();
    return;
  }
  try {
    const yearVal = els.manualHistoryYear.value.trim();
    const res = await fetch("/api/history", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mapping, year: yearVal || undefined }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      setHistoryFeedback(data.error || "Could not save history entry.", true);
      return;
    }
    state.savedHistory = data.history;
    els.manualHistoryText.value = "";
    renderHistory();
    setHistoryFeedback(`Saved ${Object.keys(mapping).length} pairing(s) to history.`);
  } catch {
    setHistoryFeedback("Could not reach the server to save history.", true);
  }
});

els.clearHistoryBtn.addEventListener("click", async () => {
  try {
    const res = await fetch("/api/history", { method: "DELETE" });
    const data = await res.json();
    if (res.ok && data.ok) {
      state.savedHistory = [];
      renderHistory();
      setHistoryFeedback("Cleared saved previous-years history.");
    }
  } catch {
    setHistoryFeedback("Could not reach the server to clear history.", true);
  }
});

els.assignmentForm.addEventListener("submit", async (event) => {
  event.preventDefault();

  if (state.participants.length < 2) {
    showErrorResult("Add at least 2 participants before assigning Secret Santas.");
    els.nameInput.focus();
    return;
  }

  // Validate all participant email inputs before submitting.
  const emailInputs = Array.from(els.participantList.querySelectorAll('input[type="email"]'));
  for (const input of emailInputs) {
    if (!input.checkValidity()) {
      input.reportValidity?.();
      if (!supportsUserInvalid()) {
        input.classList.add("user-invalid-fallback");
      }
      syncAria(input);
      input.focus();
      return;
    }
  }

  const { mapping: extraMapping, error: manualError } = parseManualHistory(
    els.manualHistoryText.value
  );
  if (manualError) {
    showErrorResult(manualError);
    document.getElementById("history-details").open = true;
    els.manualHistoryText.focus();
    return;
  }

  // Build N x N matrix: true = allowed, false = excluded (diagonal always false).
  const matrix = state.participants.map((giver, i) =>
    state.participants.map((recipient, j) => {
      if (i === j) return false;
      return !state.blockedEdges.has(edgeKey(giver.id, recipient.id));
    })
  );

  const payload = {
    participants: state.participants.map((p) => ({
      name: p.name,
      email: p.email.trim(),
    })),
    matrix,
    use_saved_history: els.useSavedHistory.checked,
    extra_previous_years: extraMapping && Object.keys(extraMapping).length ? [extraMapping] : [],
    dry_run: els.dryRunCheckbox.checked,
    save_to_history: els.saveHistoryCheckbox.checked,
  };

  const originalLabel = els.submitBtn.textContent;
  els.submitBtn.disabled = true;
  els.submitBtn.textContent = "Assigning…";

  try {
    const res = await fetch("/api/assign", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      showErrorResult(data.error || "Could not create Secret Santa assignment.", Boolean(data.flagged));
      return;
    }
    if (Array.isArray(data.history)) {
      state.savedHistory = data.history;
      renderHistory();
    }
    showSuccessResult(data);
  } catch {
    showErrorResult(
      "Could not reach the backend server. Start it with `python3 server.py` and open http://127.0.0.1:8000."
    );
  } finally {
    els.submitBtn.disabled = false;
    els.submitBtn.textContent = originalLabel;
  }
});

// Initial render
renderAll();
fetchHistory();
