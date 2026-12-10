/**
 * options.js - Settings & Diagnostics Controller
 * Portable across Chromium and Firefox.
 */

const browserAPI = globalThis.browser || globalThis.chrome;

const DEFAULT_DB_PATH = "/home/wgn/WORKING/Projects-Srcs/Projects-Srcs-Desktop/fzl-emacs/bookmarks/bookmarks.db";
const DEFAULT_BUKU_BIN = "/home/wgn/.local/bin/buku";
const DEFAULT_EMACSCLIENT_BIN = "/home/wgn/WORKING/Progsativos/ides/emacs/bin/emacsclient";

// Form Elements
const dbPath = document.getElementById("dbPath");
const btnResetDb = document.getElementById("btnResetDb");
const bukuBin = document.getElementById("bukuBin");
const emacsclientBin = document.getElementById("emacsclientBin");
const commMode = document.getElementById("commMode");
const defaultTag = document.getElementById("defaultTag");
const quickSaveTag = document.getElementById("quickSaveTag");
const themeSelect = document.getElementById("themeSelect");
const gdriveRcloneDest = document.getElementById("gdriveRcloneDest");
const btnDetectRclone = document.getElementById("btnDetectRclone");
const rcloneDetectHint = document.getElementById("rcloneDetectHint");
const pdfGdriveMode = document.getElementById("pdfGdriveMode");
const pdfAutoTag = document.getElementById("pdfAutoTag");
const rcloneBin = document.getElementById("rcloneBin");
const pdfSaveDriveLink = document.getElementById("pdfSaveDriveLink");
const telegramBotToken = document.getElementById("telegramBotToken");
const telegramChatId = document.getElementById("telegramChatId");
const btnDetectTelegram = document.getElementById("btnDetectTelegram");
const telegramDetectHint = document.getElementById("telegramDetectHint");
const telegramTriggerTag = document.getElementById("telegramTriggerTag");
const telegramAutoSend = document.getElementById("telegramAutoSend");

// Buttons & Feedback
const btnSaveTop = document.getElementById("btnSaveTop");
const btnSaveBottom = document.getElementById("btnSaveBottom");
const btnRunDiagnostics = document.getElementById("btnRunDiagnostics");
const diagnosticsOutput = document.getElementById("diagnosticsOutput");
const statusToast = document.getElementById("statusToast");

function showToast(message, type = "success") {
  statusToast.className = `toast ${type}`;
  statusToast.textContent = message;
  statusToast.classList.remove("hidden");
  setTimeout(() => {
    statusToast.classList.add("hidden");
  }, 3500);
}

function loadSettings() {
  browserAPI.storage.local.get(
    {
      dbPath: DEFAULT_DB_PATH,
      bukuBin: DEFAULT_BUKU_BIN,
      emacsclientBin: DEFAULT_EMACSCLIENT_BIN,
      commMode: "auto",
      defaultTag: "general",
      quickSaveTag: "staging",
      theme: "dark",
      rcloneBin: "rclone",
      gdriveRcloneDest: "",
      pdfGdriveMode: "auto",
      pdfAutoTag: "pdf",
      pdfSaveDriveLink: true,
      telegramBotToken: "",
      telegramChatId: "",
      telegramTriggerTag: "ler",
      telegramAutoSend: true,
    },
    (items) => {
      dbPath.value = items.dbPath;
      bukuBin.value = items.bukuBin;
      emacsclientBin.value = items.emacsclientBin;
      commMode.value = items.commMode;
      defaultTag.value = items.defaultTag;
      quickSaveTag.value = items.quickSaveTag;
      themeSelect.value = items.theme;
      if (rcloneBin) rcloneBin.value = items.rcloneBin || "rclone";
      if (gdriveRcloneDest) gdriveRcloneDest.value = items.gdriveRcloneDest || "";
      if (pdfGdriveMode) pdfGdriveMode.value = items.pdfGdriveMode || "auto";
      if (pdfAutoTag) pdfAutoTag.value = items.pdfAutoTag ?? "pdf";
      if (pdfSaveDriveLink) pdfSaveDriveLink.checked = items.pdfSaveDriveLink !== false;
      if (telegramBotToken) telegramBotToken.value = items.telegramBotToken || "";
      if (telegramChatId) telegramChatId.value = items.telegramChatId || "";
      if (telegramTriggerTag) telegramTriggerTag.value = items.telegramTriggerTag || "ler";
      if (telegramAutoSend) telegramAutoSend.checked = items.telegramAutoSend !== false;

      applyTheme(items.theme);
    }
  );
}

function applyTheme(theme) {
  if (theme === "light") {
    document.body.className = "theme-light";
  } else {
    document.body.className = "theme-dark";
  }
}

function saveSettings() {
  const newSettings = {
    dbPath: dbPath.value.trim() || DEFAULT_DB_PATH,
    bukuBin: bukuBin.value.trim() || DEFAULT_BUKU_BIN,
    emacsclientBin: emacsclientBin.value.trim() || DEFAULT_EMACSCLIENT_BIN,
    commMode: commMode.value,
    defaultTag: defaultTag.value.trim() || "general",
    quickSaveTag: quickSaveTag.value.trim() || "staging",
    theme: themeSelect.value,
    rcloneBin: rcloneBin ? (rcloneBin.value.trim() || "rclone") : "rclone",
    gdriveRcloneDest: gdriveRcloneDest ? gdriveRcloneDest.value.trim() : "",
    pdfGdriveMode: pdfGdriveMode ? pdfGdriveMode.value : "auto",
    pdfAutoTag: pdfAutoTag ? pdfAutoTag.value.trim() : "pdf",
    pdfSaveDriveLink: pdfSaveDriveLink ? pdfSaveDriveLink.checked : true,
    telegramBotToken: telegramBotToken ? telegramBotToken.value.trim() : "",
    telegramChatId: telegramChatId ? telegramChatId.value.trim() : "",
    telegramTriggerTag: telegramTriggerTag ? (telegramTriggerTag.value.trim() || "ler") : "ler",
    telegramAutoSend: telegramAutoSend ? telegramAutoSend.checked : true,
  };

  browserAPI.storage.local.set(newSettings, () => {
    applyTheme(newSettings.theme);
    showToast("✓ Preferences saved successfully!", "success");
  });
}

function sendToBackend(action, data = {}) {
  return new Promise((resolve, reject) => {
    browserAPI.runtime.sendMessage(
      { type: "DISPATCH_BACKEND", action, data },
      (response) => {
        const err = browserAPI.runtime.lastError;
        if (err) {
          reject(new Error(err.message));
        } else if (response && response.error && !response.success) {
          reject(new Error(response.error));
        } else {
          resolve(response);
        }
      }
    );
  });
}

async function runDiagnostics() {
  diagnosticsOutput.innerHTML = `<p class="diag-placeholder">Running self-test diagnostics...</p>`;
  btnRunDiagnostics.disabled = true;

  try {
    const res = await sendToBackend("ping", {
      db_path: dbPath.value.trim(),
      buku_bin: bukuBin.value.trim(),
      emacsclient_bin: emacsclientBin.value.trim(),
    });

    diagnosticsOutput.innerHTML = "";

    // Item 1: Backend Driver
    const mode = res._fallback ? "Local HTTP Bridge (Fallback)" : "Native Messaging Host";
    diagnosticsOutput.appendChild(createDiagItem("Backend Driver", mode, "ok"));

    // Item 2: Database
    if (res.db_exists) {
      diagnosticsOutput.appendChild(
        createDiagItem(
          `SQLite Database (${res.total_bookmarks} bookmarks, ${res.total_tags} tags)`,
          res.db_path,
          "ok"
        )
      );
    } else {
      diagnosticsOutput.appendChild(
        createDiagItem("SQLite Database", `Not found at: ${res.db_path}`, "err")
      );
    }

    // Item 3: Buku CLI
    if (res.buku_available) {
      diagnosticsOutput.appendChild(
        createDiagItem("Buku CLI Executable", res.buku_bin, "ok")
      );
    } else {
      diagnosticsOutput.appendChild(
        createDiagItem("Buku CLI Executable", `Not found: ${res.buku_bin}`, "err")
      );
    }

    // Item 4: Emacs Server
    if (res.emacs_server_active) {
      diagnosticsOutput.appendChild(
        createDiagItem("Emacs Server (emacsclient)", "Connected & Active", "ok")
      );
    } else {
      diagnosticsOutput.appendChild(
        createDiagItem(
          "Emacs Server (emacsclient)",
          "Offline (Run 'M-x server-start' in Emacs to connect)",
          "warn"
        )
      );
    }

    showToast("Diagnostics completed!", "success");
  } catch (err) {
    diagnosticsOutput.innerHTML = `
      <div class="diag-item">
        <span>Backend Status</span>
        <span class="diag-status err">Failed</span>
      </div>
      <p style="margin-top: 8px; color: var(--danger);">${err.message}</p>
    `;
    showToast("Diagnostics failed: " + err.message, "error");
  } finally {
    btnRunDiagnostics.disabled = false;
  }
}

function createDiagItem(label, value, statusClass) {
  const item = document.createElement("div");
  item.className = "diag-item";

  const labelSpan = document.createElement("span");
  labelSpan.textContent = label;

  const valueSpan = document.createElement("span");
  valueSpan.className = `diag-status ${statusClass}`;
  valueSpan.textContent = value;
  valueSpan.title = value;

  item.appendChild(labelSpan);
  item.appendChild(valueSpan);
  return item;
}

// Event Listeners
btnResetDb.addEventListener("click", () => {
  dbPath.value = DEFAULT_DB_PATH;
  showToast("Reset DB path to fzl-emacs default", "success");
});

btnSaveTop.addEventListener("click", saveSettings);
btnSaveBottom.addEventListener("click", saveSettings);
btnRunDiagnostics.addEventListener("click", runDiagnostics);

if (btnDetectRclone) {
  btnDetectRclone.addEventListener("click", async () => {
    btnDetectRclone.disabled = true;
    try {
      const res = await sendToBackend("rclone_status", {
        rclone_bin: rcloneBin ? rcloneBin.value.trim() : "rclone",
      });
      if (!res.rclone_available) {
        rcloneDetectHint.textContent = `rclone not found at '${res.rclone_bin}'. Install rclone and run 'rclone config'.`;
        showToast("rclone binary not found", "error");
      } else if (res.remotes && res.remotes.length > 0) {
        rcloneDetectHint.textContent = `Detected remotes: ${res.remotes.join(", ")}`;
        if (!gdriveRcloneDest.value.trim()) {
          gdriveRcloneDest.value = `${res.remotes[0]}:`;
        }
        showToast(`Found ${res.remotes.length} rclone remote(s)!`, "success");
      } else {
        rcloneDetectHint.textContent = "rclone installed, but no remotes configured yet. Run 'rclone config' in terminal.";
        showToast("No rclone remotes configured yet", "error");
      }
    } catch (err) {
      showToast("rclone check failed: " + err.message, "error");
    } finally {
      btnDetectRclone.disabled = false;
    }
  });
}

if (btnDetectTelegram) {
  btnDetectTelegram.addEventListener("click", async () => {
    const token = telegramBotToken ? telegramBotToken.value.trim() : "";
    if (!token) {
      showToast("Enter your Telegram Bot Token first!", "error");
      return;
    }
    btnDetectTelegram.disabled = true;
    try {
      const res = await sendToBackend("telegram_detect_chats", {
        bot_token: token,
        target_group_name: "Ler",
      });
      if (res.recommended_chat) {
        telegramChatId.value = res.recommended_chat.id;
        const summary = (res.chats || [])
          .map((c) => `${c.title} (${c.id})`)
          .join(", ");
        telegramDetectHint.textContent = `Selected: ${res.recommended_chat.title} (${res.recommended_chat.id}). Found: ${summary}`;
        showToast(`Detected Telegram group: ${res.recommended_chat.title}`, "success");
      } else {
        telegramDetectHint.textContent = "No chats found yet. Send a message in your 'Ler' group and click Detect again.";
        showToast("No recent group messages found for this bot", "error");
      }
    } catch (err) {
      showToast("Telegram detect failed: " + err.message, "error");
    } finally {
      btnDetectTelegram.disabled = false;
    }
  });
}

themeSelect.addEventListener("change", () => {
  applyTheme(themeSelect.value);
});

document.addEventListener("DOMContentLoaded", loadSettings);
