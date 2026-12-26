(() => {
  let user = null;
  let loginRole = "staff";
  let ws = null;
  let inbox = [];
  let records = [];
  let rounds = [];
  let activeRound = null;
  let selectedRound = null;
  let takenSet = new Set();
  let searchedFreeNum = null;
  let selectedInboxId = null;
  let bankSmsItems = [];
  let bankSmsSuggestionItems = [];
  let selectedBankSmsReference = null;
  let bankSmsSearchTimer = null;
  let currentTicket = null;
  let lang = localStorage.getItem("luckyone_lang") || "en";

  const I18N = {
    en: {
      role_staff: "Staff", role_admin: "Admin", btn_enter: "Enter",
      ph_name_opt: "Your name (optional)", ph_pin: "PIN", ph_optional: "Optional",
      ph_check_num: "Check free #...", ph_search: "Search phone, name, #, ref...", ph_note: "Extra note (optional)",
      stat_joined: "Joined", empty_title: "No receipts waiting",
      empty_sub: "New receipts will appear here automatically.",
      btn_refresh: "Refresh", lbl_waiting: "Waiting", btn_back: "← Back",
      title_give_num: "Give Lucky Number", lbl_round: "Round", lbl_phone: "Phone *",
      lbl_name: "Name", lbl_bank: "Bank", lbl_amount: "Amount (ETB) *",
      lbl_ref: "Transaction No. *", btn_add: "Add", btn_random: "Random",
      lbl_lucky: "Lucky Number(s) *", btn_confirm: "Confirm & Give Number",
      nav_desk: "Desk", nav_list: "List", nav_stats: "Stats", nav_rounds: "Rounds", nav_sheet: "Sheet",
      title_ticket: "Ticket Card", btn_send_tg: "Send on Telegram", btn_download: "Download", btn_copy: "Copy Text",
      title_reject: "Reject Receipt", lbl_reason: "Reason",
      lbl_send_caution: "Send caution to participant on Telegram", btn_reject_send: "Reject & Send Caution",
      th_round: "Round", th_phone: "Phone", th_name: "Name", th_lucky: "Lucky #", th_amount: "Amount", th_ref: "Ref",
      btn_give: "Give Number", btn_reject: "Reject", btn_card: "Card",
      free_suffix: "free", toggle_label: "ትግ", login_toggle: "ትግርኛ",
    },
    ti: {
      role_staff: "ሰራሕተኛ", role_admin: "ኣመሓዳሪ", btn_enter: "እቶ",
      ph_name_opt: "ሽምካ (ኣየገድድን)", ph_pin: "PIN", ph_optional: "ኣየገድድን",
      ph_check_num: "ዝተረፈ ቁጽሪ ርኣይ...", ph_search: "ስልኪ፣ ሽም፣ ቁጽሪ ድለ...", ph_note: "ተወሳኺ መግለጺ (ኣየገድድን)",
      stat_joined: "ዝተመዝገቡ", empty_title: "ዝጽበዩ ደረሰኛታት የለዉን",
      empty_sub: "ሓደሽቲ ደረሰኛታት ብቐጥታ ኣብዚ ክመጹ እዮም።",
      btn_refresh: "ኣሐድስ", lbl_waiting: "ዝጽበዩ", btn_back: "← ተመለስ",
      title_give_num: "ቁጽሪ ዕድል ሃብ", lbl_round: "ዙር", lbl_phone: "ስልኪ *",
      lbl_name: "ሽም", lbl_bank: "ባንክ", lbl_amount: "መጠን (ብር) *",
      lbl_ref: "ቁጽሪ መወከሲ *", btn_add: "ወስኽ", btn_random: "ብዕድል",
      lbl_lucky: "ቁጽሪ ዕድል *", btn_confirm: "ኣረጋግጽን ቁጽሪ ሃብን",
      nav_desk: "መዝገብ", nav_list: "ዝርዝር", nav_stats: "ሓበሬታ", nav_rounds: "ዙራት", nav_sheet: "Sheet",
      title_ticket: "ካርድ ዕድል", btn_send_tg: "ብቴሌግራም ስደድ", btn_download: "ኣውርድ", btn_copy: "ጽሑፍ ቅዳሕ",
      title_reject: "ደረሰኛ ንጸግ", lbl_reason: "ምኽንያት",
      lbl_send_caution: "መጠንቀቕታ ብቴሌግራም ስደድ", btn_reject_send: "ንጸግን መጠንቀቕታ ስደድን",
      th_round: "ዙር", th_phone: "ስልኪ", th_name: "ሽም", th_lucky: "ቁጽሪ", th_amount: "መጠን", th_ref: "መወከሲ",
      btn_give: "ቁጽሪ ሃብ", btn_reject: "ንጸግ", btn_card: "ካርድ",
      free_suffix: "ነጻ", toggle_label: "EN", login_toggle: "English",
    },
  };

  const t = (k) => (I18N[lang] && I18N[lang][k]) || I18N.en[k] || k;

  function applyLang() {
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
    document.querySelectorAll("[data-i18n-ph]").forEach((el) => {
      el.placeholder = t(el.dataset.i18nPh);
    });
    const hb = $("header-lang-btn");
    if (hb) hb.textContent = t("toggle_label");
    const lb = $("login-lang-btn");
    if (lb) lb.textContent = t("login_toggle");
    if (selectedRound) $("picker-free-pill").textContent = `${selectedRound.free_count} ${t("free_suffix")}`;
    renderDeskState();
  }

  function toggleLang() {
    lang = lang === "en" ? "ti" : "en";
    localStorage.setItem("luckyone_lang", lang);
    applyLang();
  }

  const $ = (id) => document.getElementById(id);

  const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const money = (n) => Number(n || 0).toLocaleString("en-US", { maximumFractionDigits: 2 });
  const pad = (n) => (Number(n) < 10 ? `0${Number(n)}` : String(n));
  const shortTime = (iso) => {
    if (!iso) return "";
    const d = new Date(iso);
    return isNaN(d) ? "" : d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  };

  function toast(msg) {
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    $("toast-container").appendChild(el);
    setTimeout(() => el.remove(), 3500);
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      credentials: "same-origin",
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || data.message || "Error");
    return data;
  }

  // ---------- AUTH ----------
  document.querySelectorAll(".seg-btn").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      loginRole = b.dataset.role;
    });
  });

  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("login-error").classList.add("hidden");
    try {
      const res = await api("/api/login", {
        method: "POST",
        body: JSON.stringify({ role: loginRole, pin: $("login-pin").value, name: $("login-name").value }),
      });
      user = { role: res.role, label: res.label };
      $("login-pin").value = "";
      enterApp();
    } catch (err) {
      $("login-error").textContent = err.message;
      $("login-error").classList.remove("hidden");
    }
  });

  $("header-logout-btn").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" }).catch(() => { });
    if (ws) ws.close();
    user = null;
    $("app-view").classList.add("hidden");
    $("login-view").classList.remove("hidden");
  });

  async function checkSession() {
    const tg = window.Telegram?.WebApp;
    if (tg) {
      try { tg.ready(); tg.expand(); } catch (_) { }
      if (tg.initData) {
        try {
          const res = await api("/api/auth/telegram", { method: "POST", body: JSON.stringify({ init_data: tg.initData }) });
          user = { role: res.role, label: res.label };
          enterApp();
          return;
        } catch (err) {
          $("login-error").textContent = err.message;
          $("login-error").classList.remove("hidden");
        }
      }
    }
    try {
      user = await api("/api/me");
      enterApp();
    } catch (_) {
      $("login-view").classList.remove("hidden");
    }
  }

  function enterApp() {
    $("login-view").classList.add("hidden");
    $("app-view").classList.remove("hidden");
    const isAdmin = user.role === "admin";
    document.querySelectorAll(".admin-only").forEach((el) => el.classList.toggle("hidden", !isAdmin));
    document.querySelectorAll(".staff-only").forEach((el) => el.classList.toggle("hidden", isAdmin));
    switchTab(isAdmin ? "admin" : "staff");
    connectWS();
    refreshAll();
  }

  // ---------- NAV ----------
  function switchTab(name) {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("hidden", p.id !== `tab-${name}`));
    if (name === "records") loadRecords();
    if (name === "rounds") loadRounds();
    if (name === "sheet") loadSheet();
    if (name === "admin") loadBankSms();
  }
  document.querySelectorAll(".nav-btn").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));

  // ---------- STATS ----------
  function updateStats(s) {
    if (!s) return;
    const waitCount = Number(s.pending_receipts ?? 0);
    $("live-participant-count").textContent = s.total_participants ?? 0;
    const badge = $("nav-wait-badge");
    if (badge) {
      badge.textContent = waitCount > 99 ? "99+" : String(waitCount);
      badge.classList.toggle("hidden", waitCount === 0);
    }
    $("kpi-participants").textContent = s.total_participants ?? 0;
    $("kpi-amount").textContent = money(s.total_amount);
    $("kpi-numbers").textContent = s.total_lucky_numbers ?? 0;
    $("kpi-pending").textContent = s.pending_receipts ?? 0;

    const banks = s.by_bank || [];
    const maxAmt = Math.max(...banks.map((b) => Number(b.total_amount || 0)), 1);
    $("bank-breakdown").innerHTML = banks.length
      ? banks.map((b) => {
        const pct = Math.max(4, Math.round((Number(b.total_amount || 0) / maxAmt) * 100));
        return `<div class="bank-row"><div class="bank-top"><span>${esc(b.bank_type)} (${b.count})</span><b>${money(b.total_amount)} ETB</b></div><div class="bar"><div style="width:${pct}%"></div></div></div>`;
      }).join("")
      : `<div style="color:var(--muted);font-size:13px;">No entries yet.</div>`;
  }

  // ---------- MULTI-ROUNDS ----------
  async function loadRounds() {
    try {
      const data = await api("/api/rounds");
      rounds = data.rounds || [];
      activeRound = data.active || rounds[0] || null;
      if (activeRound) {
        $("header-round-badge").textContent = activeRound.round_name;
      }
      renderRoundSelect();
      renderRoundsList();
      if (selectedRound) {
        const match = rounds.find((r) => r.id === selectedRound.id);
        selectedRound = match || activeRound;
      } else {
        selectedRound = activeRound;
      }
      if (selectedRound) await loadRoundNumbers(selectedRound.id);
    } catch (_) { }
  }

  function renderRoundSelect() {
    const sel = $("f-round");
    const curVal = sel.value ? Number(sel.value) : activeRound?.id;
    sel.innerHTML = rounds
      .map((r) => `<option value="${r.id}" ${r.id === curVal ? "selected" : ""}>${esc(r.round_name)} · ${money(r.ticket_price)} ETB (${r.free_count} free)</option>`)
      .join("");
  }

  async function loadRoundNumbers(roundId) {
    if (!roundId) return;
    const data = await api(`/api/lottery/numbers?round_id=${roundId}`);
    selectedRound = data;
    takenSet = new Set((data.taken || []).map(Number));
    $("picker-free-pill").textContent = `${data.free_count} free`;
    $("range-badge").textContent = `(${data.minimum_number}–${data.maximum_number})`;
    $("form-round-title").textContent = data.round_name;
    updateSearchCheck();
  }

  $("f-round").addEventListener("change", () => loadRoundNumbers(Number($("f-round").value)));

  function renderRoundsList() {
    const wrap = $("rounds-list");
    if (!rounds.length) {
      wrap.innerHTML = "";
      return;
    }
    wrap.innerHTML = rounds
      .map((r) => `
        <div class="round-item ${r.is_active ? "active" : ""}">
          <div class="round-info">
            <strong>${esc(r.round_name)} ${r.is_active ? "· Active" : ""}</strong>
            <span>#${r.minimum_number}–${r.maximum_number} · ${money(r.ticket_price)} ETB · ${r.free_count} free / ${r.taken_count} taken</span>
          </div>
          <div class="round-actions">
            ${!r.is_active ? `<button type="button" class="btn btn-primary btn-sm" data-activate="${r.id}">Activate</button>` : ""}
            <button type="button" class="btn btn-quiet btn-sm" data-edit-round="${r.id}">Edit</button>
          </div>
        </div>
      `)
      .join("");

    wrap.querySelectorAll("[data-activate]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/rounds/${btn.dataset.activate}/activate`, { method: "POST" });
          toast("Active round switched.");
          await loadRounds();
        } catch (err) {
          toast(err.message);
        }
      });
    });

    wrap.querySelectorAll("[data-edit-round]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const r = rounds.find((x) => x.id === Number(btn.dataset.editRound));
        if (!r) return;
        $("edit-round-id").value = String(r.id);
        $("r-name").value = r.round_name;
        $("r-min").value = r.minimum_number;
        $("r-max").value = r.maximum_number;
        $("r-total").value = r.total_numbers;
        $("r-price").value = r.ticket_price;
        $("round-form-title").textContent = `Edit ${r.round_name}`;
        $("round-save-btn").textContent = "Save Changes";
        $("cancel-edit-round-btn").classList.remove("hidden");
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
    });
  }

  function resetRoundForm() {
    $("edit-round-id").value = "";
    $("round-form").reset();
    $("round-form-title").textContent = "New Round";
    $("round-save-btn").textContent = "Create & Activate Round";
    $("cancel-edit-round-btn").classList.add("hidden");
  }
  $("cancel-edit-round-btn").addEventListener("click", resetRoundForm);

  function syncRoundTotal() {
    const min = Number($("r-min").value || 1);
    const max = Number($("r-max").value || min);
    if (max >= min) $("r-total").value = max - min + 1;
  }
  $("r-min").addEventListener("input", syncRoundTotal);
  $("r-max").addEventListener("input", syncRoundTotal);
  $("r-total").addEventListener("input", () => {
    const min = Number($("r-min").value || 1);
    const tot = Number($("r-total").value || 1);
    if (tot >= 1) $("r-max").value = min + tot - 1;
  });

  $("round-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fb = $("round-feedback");
    fb.classList.add("hidden");
    const editId = $("edit-round-id").value;
    const payload = {
      round_name: $("r-name").value.trim(),
      minimum_number: Number($("r-min").value),
      maximum_number: Number($("r-max").value),
      ticket_price: Number($("r-price").value),
      is_active: true,
    };
    try {
      if (editId) {
        await api(`/api/rounds/${editId}`, { method: "PUT", body: JSON.stringify(payload) });
        fb.textContent = "Round updated.";
      } else {
        await api("/api/rounds", { method: "POST", body: JSON.stringify(payload) });
        fb.textContent = "Round created & activated.";
      }
      fb.className = "msg msg-ok";
      fb.classList.remove("hidden");
      resetRoundForm();
      await loadRounds();
    } catch (err) {
      fb.className = "msg msg-err";
      fb.textContent = err.message;
      fb.classList.remove("hidden");
    }
  });

  // ---------- SEARCH-ONLY LUCKY CHECK ----------
  function getTypedNums() {
    return ($("f-lucky").value || "").split(/[\s,;]+/).map((s) => s.trim()).filter((s) => /^\d+$/.test(s)).map(Number);
  }
  function setTypedNums(nums) {
    const u = [...new Set(nums)].sort((a, b) => a - b);
    $("f-lucky").value = u.map(pad).join(", ");
    const price = Number(selectedRound?.ticket_price || 0);
    if (price > 0 && u.length > 0) $("f-amount").value = (u.length * price).toFixed(2).replace(/\.00$/, "");
  }

  function updateSearchCheck() {
    const val = $("picker-search").value.trim();
    const el = $("picker-check-result");
    const addBtn = $("add-searched-btn");
    searchedFreeNum = null;
    if (!val || !/^\d+$/.test(val) || !selectedRound) {
      el.classList.add("hidden");
      addBtn.disabled = true;
      return;
    }
    const n = Number(val);
    if (n < selectedRound.minimum_number || n > selectedRound.maximum_number) {
      el.className = "check-msg taken";
      el.textContent = `#${pad(n)} outside ${selectedRound.minimum_number}–${selectedRound.maximum_number}`;
      addBtn.disabled = true;
    } else if (takenSet.has(n)) {
      el.className = "check-msg taken";
      el.textContent = `#${pad(n)} already taken`;
      addBtn.disabled = true;
    } else {
      searchedFreeNum = n;
      el.className = "check-msg free";
      el.textContent = `#${pad(n)} is free!`;
      addBtn.disabled = false;
    }
    el.classList.remove("hidden");
  }

  $("picker-search").addEventListener("input", updateSearchCheck);
  $("add-searched-btn").addEventListener("click", () => {
    if (searchedFreeNum === null) return;
    setTypedNums([...getTypedNums(), searchedFreeNum]);
    $("picker-search").value = "";
    updateSearchCheck();
  });
  $("pick-random-btn").addEventListener("click", () => {
    if (!selectedRound) return;
    const sel = new Set(getTypedNums());
    const free = [];
    for (let n = selectedRound.minimum_number; n <= selectedRound.maximum_number && free.length < 5000; n++) {
      if (!takenSet.has(n) && !sel.has(n)) free.push(n);
    }
    if (!free.length) return toast("No free numbers left!");
    const choice = free[Math.floor(Math.random() * free.length)];
    setTypedNums([...sel, choice]);
    toast(`Picked #${pad(choice)}`);
  });

  // ---------- STAFF DESK: CONDITIONAL FORM ----------
  function renderDeskState() {
    const empty = $("desk-empty");
    const listWrap = $("desk-list-wrap");
    const formWrap = $("desk-form-wrap");

    if (selectedInboxId !== null) {
      empty.classList.add("hidden");
      listWrap.classList.add("hidden");
      formWrap.classList.remove("hidden");
      return;
    }

    formWrap.classList.add("hidden");
    if (!inbox.length) {
      empty.classList.remove("hidden");
      listWrap.classList.add("hidden");
      return;
    }

    empty.classList.add("hidden");
    listWrap.classList.remove("hidden");
    $("waiting-list-count").textContent = inbox.length;

    const list = $("inbox-list");
    list.innerHTML = inbox
      .map((item) => {
        const img = item.receipt_filename
          ? `<img class="rc-thumb" data-zoom="/api/receipt-image/${encodeURIComponent(item.receipt_filename)}" src="/api/receipt-image/${encodeURIComponent(item.receipt_filename)}" alt="Receipt" />`
          : `<div class="rc-thumb">Text</div>`;
        const hints = [];
        if (item.detected_bank) hints.push(`<span class="hint">${esc(item.detected_bank)}</span>`);
        if (item.detected_reference) hints.push(`<span class="hint">${esc(item.detected_reference)}</span>`);
        if (item.detected_amount) hints.push(`<span class="hint">${money(item.detected_amount)} ETB</span>`);
        const showCaption = item.caption && !hints.length;
        return `
          <div class="receipt-card">
            ${img}
            <div class="rc-body">
              <div class="rc-top">
                <span class="rc-name">${esc(item.sender_name || "Participant")}</span>
                <span class="rc-time">${shortTime(item.created_at)}</span>
              </div>
              ${showCaption ? `<div class="rc-text">${esc(item.caption)}</div>` : ""}
              ${hints.length ? `<div class="rc-hints">${hints.join("")}</div>` : ""}
              <div class="rc-actions">
                <button type="button" class="btn btn-primary btn-sm" data-give="${item.id}">${esc(t("btn_give"))}</button>
                <button type="button" class="btn btn-danger btn-sm" data-reject="${item.id}">${esc(t("btn_reject"))}</button>
              </div>
            </div>
          </div>
        `;
      })
      .join("");

    list.querySelectorAll("[data-give]").forEach((b) => {
      b.addEventListener("click", () => {
        const item = inbox.find((i) => i.id === Number(b.dataset.give));
        if (item) openIssueForm(item);
      });
    });
    list.querySelectorAll("[data-reject]").forEach((b) => {
      b.addEventListener("click", () => {
        const item = inbox.find((i) => i.id === Number(b.dataset.reject));
        if (item) openRejectModal(item);
      });
    });
    list.querySelectorAll("[data-zoom]").forEach((img) => {
      img.addEventListener("click", () => openLightbox(img.dataset.zoom));
    });
  }

  function openIssueForm(item) {
    selectedInboxId = item.id;
    $("record-form").reset();
    $("record-feedback").classList.add("hidden");
    selectedBankSmsReference = null;
    $("bank-sms-suggestions").classList.add("hidden");
    $("f-inbox-id").value = String(item.id);
    if (activeRound) {
      $("f-round").value = String(activeRound.id);
      loadRoundNumbers(activeRound.id);
    }
    if (item.detected_name) $("f-name").value = item.detected_name;
    else if (item.sender_name && item.sender_name !== "Telegram User" && !item.sender_name.startsWith("[")) {
      $("f-name").value = item.sender_name;
    }
    if (item.sender_phone) $("f-phone").value = item.sender_phone;
    if (item.detected_bank) $("f-bank").value = item.detected_bank;
    if (item.detected_reference) $("f-ref").value = item.detected_reference;
    setTimeout(fillFromFt, 0);
    if (item.detected_amount) $("f-amount").value = item.detected_amount;

    $("preview-sender").textContent = item.sender_name || "Participant";
    $("preview-caption").textContent = item.caption || "";
    if (item.receipt_filename) {
      const url = `/api/receipt-image/${encodeURIComponent(item.receipt_filename)}`;
      $("preview-img").src = url;
      $("preview-img").classList.remove("hidden");
      $("preview-img").onclick = () => openLightbox(url);
    } else {
      $("preview-img").classList.add("hidden");
    }
    renderDeskState();
  }

  $("back-to-list-btn").addEventListener("click", () => {
    selectedInboxId = null;
    renderDeskState();
  });

  async function loadInbox() {
    const res = await api("/api/inbox?status=pending");
    inbox = res.items || [];
    if (selectedInboxId && !inbox.some((i) => i.id === selectedInboxId)) {
      selectedInboxId = null;
    }
    renderDeskState();
  }

  $("refresh-inbox-btn").addEventListener("click", loadInbox);

  $("upload-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const files = Array.from($("u-files").files);
    const phone = $("u-phone").value.trim();
    if (!files.length || !phone) return;
    const fields = { channel: $("u-channel").value, sender_phone: phone, sender_name: $("u-name").value.trim() };
    $("u-submit").disabled = true;
    let done = 0;
    try {
      for (const file of files) {
        $("u-submit").textContent = `Uploading ${done + 1}/${files.length}...`;
        const body = new FormData();
        body.append("file", file);
        Object.entries(fields).forEach(([key, value]) => body.append(key, value));
        const res = await fetch("/api/inbox/upload", { method: "POST", body, credentials: "same-origin" });
        if (!res.ok) throw new Error(`Upload failed: ${file.name}`);
        done += 1;
      }
      $("upload-form").reset();
      toast(`${done} receipt(s) uploaded`);
    } catch (err) {
      // the file list is cleared so finished files are not sent twice
      $("u-files").value = "";
      toast(`${err.message}. ${done} of ${files.length} uploaded`);
    } finally {
      $("u-submit").disabled = false;
      $("u-submit").textContent = "Upload";
      loadInbox();
    }
  });
  $("refresh-inbox-btn-2").addEventListener("click", loadInbox);

  // ---------- BANK SMS REFERENCE SUGGESTIONS ----------
  async function loadBankSmsSuggestions(search = "") {
    const list = $("bank-sms-suggestions");
    if (!list) return;
    try {
      const params = new URLSearchParams({ search: search.trim() });
      const amount = Number($("f-amount").value);
      if (Number.isFinite(amount) && amount > 0) params.set("amount", String(amount));
      const res = await api(`/api/bank-sms/available?${params}`);
      bankSmsSuggestionItems = res.items || [];
      renderBankSmsSuggestions();
    } catch (err) {
      bankSmsSuggestionItems = [];
      list.innerHTML = `<div class="sms-ref-empty">Could not load unused bank SMS.</div>`;
      list.classList.remove("hidden");
      toast(err.message);
    }
  }

  function renderBankSmsSuggestions() {
    const list = $("bank-sms-suggestions");
    if (!list) return;
    if (!bankSmsSuggestionItems.length) {
      list.innerHTML = `<div class="sms-ref-empty">No unused bank SMS matches.</div>`;
      list.classList.remove("hidden");
      return;
    }

    list.innerHTML = bankSmsSuggestionItems.map((item) => `
      <article class="sms-ref-entry">
        <div class="sms-ref-head">
          <strong>${esc(item.sender || "Unknown sender")}</strong>
          <span>${shortTime(item.created_at)}</span>
        </div>
        <div class="sms-ref-meta">
          ${item.detected_bank ? `<span>${esc(item.detected_bank)}</span>` : ""}
          ${item.detected_amount ? `<span>${money(item.detected_amount)} ETB</span>` : ""}
          ${item.amount_matches ? `<span class="sms-match-badge">Amount matches screenshot</span>` : ""}
        </div>
        <div class="sms-ref-message">${esc(item.message)}</div>
        <div class="sms-ref-options">
          ${item.reference_options.map((option, index) => {
            const preview = option.value.length > 110 ? `${option.value.slice(0, 107)}...` : option.value;
            return `<button type="button" class="btn btn-quiet btn-sm" data-sms-id="${item.id}" data-ref-index="${index}" title="${esc(option.value)}">
              ${esc(option.label)}: ${esc(preview)}
            </button>`;
          }).join("")}
        </div>
      </article>
    `).join("");
    list.classList.remove("hidden");

    list.querySelectorAll("[data-sms-id]").forEach((button) => {
      button.addEventListener("mousedown", (event) => event.preventDefault());
      button.addEventListener("click", () => {
        const item = bankSmsSuggestionItems.find((sms) => sms.id === Number(button.dataset.smsId));
        const option = item?.reference_options[Number(button.dataset.refIndex)];
        if (!item || !option) return;
        $("f-ref").value = option.value;
        $("f-bank-sms-id").value = String(item.id);
        if (item.detected_bank) $("f-bank").value = item.detected_bank;
        if (item.detected_amount) $("f-amount").value = item.detected_amount;
        if (!String($("f-name").value).trim() && item.detected_name) {
          $("f-name").value = item.detected_name;
        }
        selectedBankSmsReference = option.value;
        list.classList.add("hidden");
      });
    });
  }

  let locked = null;

  async function fillFromFt() {
    const ft = $("f-ref").value.trim().toUpperCase();
    if (locked && locked.ft !== ft) {
      // the FT number changed: drop the amount that belonged to the old one
      if ($("f-amount").value === locked.amount) $("f-amount").value = "";
      if ($("f-bank-sms-id").value === locked.smsId) $("f-bank-sms-id").value = "";
      $("f-amount").readOnly = false;
      locked = null;
    }
    if (!/^FT[A-Z0-9]{10}$/.test(ft)) return;
    try {
      const res = await api(`/api/ft/${ft}`);
      if ($("f-ref").value.trim().toUpperCase() !== ft) return;
      if (!res.found) return toast("No CBE payment with this FT number yet");
      if (res.used) return toast("This payment is already used");
      $("f-ref").value = ft;
      $("f-amount").value = res.amount;
      $("f-bank-sms-id").value = String(res.sms_id);
      selectedBankSmsReference = ft;
      $("f-amount").readOnly = true;
      locked = { ft, amount: $("f-amount").value, smsId: $("f-bank-sms-id").value };
      if (!$("f-name").value.trim()) $("f-name").value = res.payer;
      $("bank-sms-suggestions").classList.add("hidden");
      toast(`Paid ${res.amount} ETB on ${res.paid_at}`);
    } catch (err) {
      toast(err.message);
    }
  }

  $("f-ref").addEventListener("input", () => setTimeout(fillFromFt, 0));
  $("f-ref").addEventListener("focus", () => loadBankSmsSuggestions($("f-ref").value));
  $("f-amount").addEventListener("input", () => {
    if (!$("bank-sms-suggestions").classList.contains("hidden")) {
      clearTimeout(bankSmsSearchTimer);
      bankSmsSearchTimer = setTimeout(() => loadBankSmsSuggestions($("f-ref").value), 180);
    }
  });
  $("f-ref").addEventListener("input", () => {
    const value = $("f-ref").value;
    if (selectedBankSmsReference !== null && value !== selectedBankSmsReference) {
      $("f-bank-sms-id").value = "";
      selectedBankSmsReference = null;
    }
    clearTimeout(bankSmsSearchTimer);
    bankSmsSearchTimer = setTimeout(() => loadBankSmsSuggestions(value), 180);
  });
  $("f-ref").addEventListener("keydown", (event) => {
    if (event.key === "Escape") $("bank-sms-suggestions").classList.add("hidden");
  });

  // ---------- BANK SMS INBOX ----------
  async function loadBankSms() {
    if (user?.role !== "admin") return;
    const res = await api("/api/admin/bank-sms");
    bankSmsItems = res.items || [];
    renderBankSms();
  }

  function renderBankSms() {
    const list = $("bank-sms-list");
    if (!list) return;
    if (!bankSmsItems.length) {
      list.innerHTML = `<div class="sms-empty">No bank SMS received.</div>`;
      return;
    }
    list.innerHTML = bankSmsItems.map((item) => `
      <article class="sms-card ${item.status === "dismissed" ? "sms-dismissed" : ""}">
        <div class="sms-head">
          <strong>${esc(item.sender || "Unknown sender")}</strong>
          <span>${shortTime(item.created_at)}</span>
        </div>
        ${item.sim ? `<div class="sms-meta">SIM: ${esc(item.sim)}</div>` : ""}
        <pre class="sms-message">${esc(item.message)}</pre>
        ${item.status === "pending" ? `
          <button type="button" class="btn btn-quiet btn-sm" data-dismiss-sms="${item.id}">
            Dismiss
          </button>
        ` : `<span class="sms-status">${item.status === "recorded" ? "Used in filing" : "Dismissed"}</span>`}
      </article>
    `).join("");

    list.querySelectorAll("[data-dismiss-sms]").forEach((button) => {
      button.addEventListener("click", async () => {
        const smsId = Number(button.dataset.dismissSms);
        try {
          const res = await api(`/api/admin/bank-sms/${smsId}/dismiss`, { method: "POST" });
          if (res.stats) updateStats(res.stats);
          await loadBankSms();
          toast("SMS dismissed.");
        } catch (err) {
          toast(err.message);
        }
      });
    });
  }

  $("refresh-bank-sms-btn")?.addEventListener("click", loadBankSms);

  // ---------- SUBMIT RECORD ----------
  $("record-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fb = $("record-feedback");
    const btn = $("submit-record-btn");
    fb.classList.add("hidden");
    btn.disabled = true;
    btn.textContent = "Saving…";

    try {
      const payload = {
        participant_name: $("f-name").value.trim(),
        participant_phone: $("f-phone").value.trim(),
        bank_type: $("f-bank").value,
        transaction_reference: $("f-ref").value.trim(),
        bank_sms_id: Number($("f-bank-sms-id").value) || null,
        amount_received: Number($("f-amount").value),
        lucky_numbers: $("f-lucky").value.trim(),
        source: "telegram_personal",
        inbox_id: Number($("f-inbox-id").value),
        round_id: Number($("f-round").value || activeRound?.id),
      };
      const res = await api("/api/records", { method: "POST", body: JSON.stringify(payload) });
      selectedInboxId = null;
      selectedBankSmsReference = null;
      inbox = inbox.filter((i) => i.id !== payload.inbox_id);
      if (res.stats) updateStats(res.stats);
      await Promise.all([loadRounds(), loadRecords()]);
      renderDeskState();
      openTicketModal(res.record);
      toast("Saved! Tap Send on Telegram.");
    } catch (err) {
      fb.className = "msg msg-err";
      fb.textContent = err.message;
      fb.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Confirm & Give Number";
    }
  });

  // ---------- PARTICIPANTS LIST ----------
  async function loadRecords() {
    const q = encodeURIComponent($("records-search").value.trim());
    const res = await api(`/api/records?search=${q}`);
    records = res.records || [];
    const tbody = $("records-tbody");
    if (!records.length) {
      tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:var(--muted);padding:20px;">No records yet.</td></tr>`;
      return;
    }
    const isAdmin = user?.role === "admin";
    tbody.innerHTML = records
      .map((r) => `
        <tr>
          <td><span class="round-pill">${esc(r.round_name || "Round 1")}</span></td>
          <td><b>${esc(r.participant_phone)}</b></td>
          <td>${esc(r.participant_name || "—")}</td>
          <td><span class="lucky-badge">${esc((r.lucky_numbers || []).join(", "))}</span></td>
          <td>${money(r.amount_received)}</td>
          <td>${esc(r.transaction_reference)}</td>
          <td>
            <button type="button" class="btn btn-soft btn-sm" data-card="${r.id}">${esc(t("btn_card"))}</button>
            ${isAdmin ? `<button type="button" class="btn btn-danger btn-sm" data-del="${r.id}">✕</button>` : ""}
          </td>
        </tr>
      `)
      .join("");

    tbody.querySelectorAll("[data-card]").forEach((b) => {
      b.addEventListener("click", () => {
        const rec = records.find((x) => x.id === Number(b.dataset.card));
        if (rec) openTicketModal(rec);
      });
    });
    tbody.querySelectorAll("[data-del]").forEach((b) => {
      b.addEventListener("click", async () => {
        if (!confirm(`Delete #${b.dataset.del}?`)) return;
        const res = await api(`/api/records/${b.dataset.del}`, { method: "DELETE" });
        updateStats(res.stats);
        await Promise.all([loadRecords(), loadRounds()]);
      });
    });
  }

  $("records-search").addEventListener("input", () => {
    clearTimeout(window._st);
    window._st = setTimeout(loadRecords, 220);
  });

  $("export-csv-btn").addEventListener("click", () => {
    if (!records.length) return toast("Nothing to export.");
    const head = ["ID", "Round", "Phone", "Name", "Bank", "Ref", "Amount", "Lucky #", "Date"];
    const rows = records.map((r) => [r.id, r.round_name || "Round 1", r.participant_phone, r.participant_name || "", r.bank_type, r.transaction_reference, r.amount_received, (r.lucky_numbers || []).join(" "), r.created_at]);
    const csv = [head, ...rows].map((l) => l.map((c) => `"${String(c ?? "").replace(/"/g, '""')}"`).join(",")).join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = `luckyone-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
  });

  // ---------- TICKET CARD MODAL ----------
  function tigrignaRound(rn) {
    const raw = String(rn || "Round 1").trim();
    const numMatch = raw.match(/^round\s*(.+)$/i);
    return numMatch ? `ዙር ${numMatch[1]}` : raw;
  }

  function drawTicket(rec) {
    const c = $("ticket-canvas");
    const ctx = c.getContext("2d");
    const w = c.width, h = c.height;
    const rn = tigrignaRound(rec.round_name || activeRound?.round_name || "Round 1");
    const ethFont = '"Noto Sans Ethiopic", "Abyssinica SIL", "Ebrima", system-ui, sans-serif';

    const bg = ctx.createLinearGradient(0, 0, w, h);
    bg.addColorStop(0, "#064e3b");
    bg.addColorStop(1, "#0f172a");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    ctx.fillStyle = "#10b981";
    ctx.fillRect(0, 0, w, 10);

    // Round pill (top right)
    ctx.fillStyle = "rgba(16,185,129,0.22)";
    ctx.strokeStyle = "#34d399";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.roundRect(w - 220, 42, 174, 44, 22);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#a7f3d0";
    ctx.font = `bold 21px ${ethFont}`;
    ctx.textAlign = "center";
    ctx.fillText(rn, w - 133, 71);
    ctx.textAlign = "left";

    ctx.fillStyle = "#ffffff";
    ctx.font = `800 32px ${ethFont}`;
    ctx.fillText("ዕድለኛ ሎተሪ", 46, 72);
    ctx.fillStyle = "#94a3b8";
    ctx.font = `17px ${ethFont}`;
    ctx.fillText(shortTime(rec.created_at), 46, 104);

    // Lucky Number box
    ctx.fillStyle = "rgba(255,255,255,0.08)";
    ctx.strokeStyle = "#34d399";
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.roundRect(46, 134, w - 92, 124, 16);
    ctx.fill();
    ctx.stroke();

    ctx.fillStyle = "#6ee7b7";
    ctx.font = `bold 18px ${ethFont}`;
    ctx.fillText("ቁጽሪ ዕድል", 72, 168);

    const nums = (rec.lucky_numbers || []).join(", ");
    ctx.fillStyle = "#ffffff";
    ctx.font = nums.length > 14 ? `800 42px ${ethFont}` : `800 66px ${ethFont}`;
    ctx.fillText(nums, 72, 232);

    const rows = [
      ["ዙር", rn],
      ["ሽም", rec.participant_name || "—"],
      ["ስልኪ", rec.participant_phone || "—"],
      ["ዝተኸፍለ", `${money(rec.amount_received)} ብር · ${rec.bank_type || ""}`],
      ["መወከሲ", rec.transaction_reference || "—"],
    ];
    let y = 300;
    rows.forEach(([k, v]) => {
      ctx.fillStyle = "#94a3b8";
      ctx.font = `17px ${ethFont}`;
      ctx.fillText(k, 46, y);
      ctx.fillStyle = "#f8fafc";
      ctx.font = `bold 19px ${ethFont}`;
      ctx.fillText(String(v), 170, y);
      y += 30;
    });

    ctx.fillStyle = "#6ee7b7";
    ctx.font = `16px ${ethFont}`;
    ctx.fillText("ጽቡቕ ዕድል! ነዚ ካርድ ብጥንቃቐ ዓቅቦ።", 46, h - 22);
  }

  function ticketCaption(rec) {
    const rn = tigrignaRound(rec.round_name || activeRound?.round_name || "Round 1");
    const nameLine = rec.participant_name ? `ሽም: ${rec.participant_name}\n` : "";
    return (
      `ዕድለኛ ሎተሪ\n` +
      `ዙር: ${rn}\n` +
      `ቁጽሪ ዕድል: ${(rec.lucky_numbers || []).join(", ")}\n` +
      `${nameLine}` +
      `ስልኪ: ${rec.participant_phone}\n` +
      `ዝተኸፍለ: ${money(rec.amount_received)} ብር\n` +
      `መወከሲ: ${rec.transaction_reference}\n` +
      `ጽቡቕ ዕድል!`
    );
  }

  function openTicketModal(rec) {
    currentTicket = rec;
    drawTicket(rec);
    const hasTg = Boolean(rec.telegram_sender_id && /^-?\d+$/.test(String(rec.telegram_sender_id)));
    $("ticket-send-tg-btn").classList.toggle("hidden", !hasTg);
    $("ticket-tg-feedback").classList.add("hidden");
    $("ticket-modal").classList.remove("hidden");
  }

  $("ticket-send-tg-btn").addEventListener("click", async () => {
    if (!currentTicket) return;
    const btn = $("ticket-send-tg-btn");
    const fb = $("ticket-tg-feedback");
    btn.disabled = true;
    btn.textContent = "Sending…";
    fb.classList.add("hidden");
    try {
      const res = await api(`/api/records/${currentTicket.id}/send-telegram-card`, {
        method: "POST",
        body: JSON.stringify({ image_data_url: $("ticket-canvas").toDataURL("image/png"), caption: ticketCaption(currentTicket) }),
      });
      fb.className = "msg msg-ok";
      fb.textContent = res.message || "Sent!";
      fb.classList.remove("hidden");
      toast("Ticket sent!");
    } catch (err) {
      fb.className = "msg msg-err";
      fb.textContent = err.message;
      fb.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Send on Telegram";
    }
  });

  $("ticket-download-btn").addEventListener("click", () => {
    if (!currentTicket) return;
    const a = document.createElement("a");
    a.download = `luckyone-ticket-${currentTicket.id}.png`;
    a.href = $("ticket-canvas").toDataURL("image/png");
    a.click();
  });

  $("ticket-copy-btn").addEventListener("click", async () => {
    if (!currentTicket) return;
    await navigator.clipboard.writeText(ticketCaption(currentTicket)).catch(() => { });
    toast("Copied!");
  });

  $("ticket-modal-close").addEventListener("click", () => $("ticket-modal").classList.add("hidden"));
  $("ticket-modal").addEventListener("click", (e) => { if (e.target === $("ticket-modal")) $("ticket-modal").classList.add("hidden"); });

  // ---------- REJECT ----------
  function cautionText() {
    const r = $("reject-reason").value;
    const n = $("reject-note").value.trim();
    return `PAYMENT CAUTION\nYour receipt was rejected.\nReason: ${r}${n ? `\nNote: ${n}` : ""}\nPlease send a valid receipt.`;
  }

  function openRejectModal(item) {
    $("reject-inbox-id").value = String(item.id);
    $("reject-note").value = "";
    $("reject-message").value = cautionText();
    const hasTg = Boolean(item.sender_id && /^-?\d+$/.test(String(item.sender_id)));
    $("reject-notify").checked = hasTg;
    $("reject-notify").disabled = !hasTg;
    $("reject-feedback").classList.add("hidden");
    $("reject-modal").classList.remove("hidden");
  }

  $("reject-reason").addEventListener("change", () => { $("reject-message").value = cautionText(); });
  $("reject-note").addEventListener("input", () => { $("reject-message").value = cautionText(); });
  $("reject-modal-close").addEventListener("click", () => $("reject-modal").classList.add("hidden"));
  $("reject-modal").addEventListener("click", (e) => { if (e.target === $("reject-modal")) $("reject-modal").classList.add("hidden"); });

  $("reject-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = Number($("reject-inbox-id").value);
    const btn = $("reject-submit-btn");
    btn.disabled = true;
    try {
      const res = await api(`/api/inbox/${id}/reject`, {
        method: "POST",
        body: JSON.stringify({
          reason: $("reject-reason").value,
          note: $("reject-note").value.trim(),
          notify_participant: $("reject-notify").checked,
          custom_message: $("reject-message").value.trim(),
        }),
      });
      inbox = inbox.filter((i) => i.id !== id);
      if (selectedInboxId === id) selectedInboxId = null;
      renderDeskState();
      if (res.stats) updateStats(res.stats);
      $("reject-modal").classList.add("hidden");
      toast(res.notified ? "Rejected & caution sent." : "Rejected.");
    } catch (err) {
      $("reject-feedback").className = "msg msg-err";
      $("reject-feedback").textContent = err.message;
      $("reject-feedback").classList.remove("hidden");
    } finally {
      btn.disabled = false;
    }
  });

  // ---------- SHEET ----------
  async function loadSheet() {
    const msg = $("sheet-message");
    msg.classList.add("hidden");
    try {
      const d = await api("/api/sheet/records");
      if (d.sheet_url) { $("open-sheet-link").href = d.sheet_url; $("open-sheet-link").classList.remove("hidden"); }
      if (!d.connected) {
        msg.className = "msg msg-warn";
        msg.textContent = d.message || "Google Sheet not connected.";
        msg.classList.remove("hidden");
        $("sheet-thead").innerHTML = "";
        $("sheet-tbody").innerHTML = "";
        return;
      }
      const h = d.headers || [];
      $("sheet-thead").innerHTML = `<tr>${h.map((x) => `<th>${esc(x)}</th>`).join("")}</tr>`;
      $("sheet-tbody").innerHTML = (d.rows || []).map((r) => `<tr>${h.map((x) => `<td>${esc(r[x] ?? "")}</td>`).join("")}</tr>`).join("");
    } catch (err) {
      msg.className = "msg msg-err";
      msg.textContent = err.message;
      msg.classList.remove("hidden");
    }
  }
  $("refresh-sheet-btn").addEventListener("click", loadSheet);
  $("sheet-sync-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/sheet/sync", { method: "POST" });
      toast(res.message);
      loadSheet();
    } catch (err) {
      toast(err.message);
    }
  });

  // ---------- LIGHTBOX ----------
  function openLightbox(src) { $("lightbox-img").src = src; $("lightbox").classList.remove("hidden"); }
  $("lightbox-close").addEventListener("click", () => $("lightbox").classList.add("hidden"));
  $("lightbox").addEventListener("click", (e) => { if (e.target === $("lightbox")) $("lightbox").classList.add("hidden"); });

  // ---------- WEBSOCKET ----------
  function connectWS() {
    if (ws) ws.close();
    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
    ws.onmessage = (ev) => {
      try {
        const m = JSON.parse(ev.data);
        if (m.event === "connected") updateStats(m.data.stats);
        else if (m.event === "new_receipt") {
          if (!inbox.some((i) => i.id === m.data.item.id)) inbox.unshift(m.data.item);
          updateStats(m.data.stats);
          renderDeskState();
          toast("New receipt arrived!");
        } else if (m.event === "new_bank_sms") {
          updateStats(m.data.stats);
          if (user?.role === "admin") {
            if (!bankSmsItems.some((i) => i.id === m.data.item.id)) {
              bankSmsItems.unshift(m.data.item);
              renderBankSms();
            }
            toast("New bank SMS arrived!");
          }
          if (!$("bank-sms-suggestions").classList.contains("hidden")) {
            loadBankSmsSuggestions($("f-ref").value);
          }
        } else if (m.event === "bank_sms_updated") {
          updateStats(m.data.stats);
          if (user?.role === "admin") loadBankSms();
          if (!$("bank-sms-suggestions").classList.contains("hidden")) {
            loadBankSmsSuggestions($("f-ref").value);
          }
        } else if (m.event === "record_added" || m.event === "record_deleted") {
          updateStats(m.data.stats);
          if (m.data.inbox_id) inbox = inbox.filter((i) => i.id !== m.data.inbox_id);
          renderDeskState();
          loadRounds();
          loadRecords();
        } else if (m.event === "inbox_updated") {
          updateStats(m.data.stats);
          loadInbox();
        } else if (m.event === "lottery_config_updated") {
          loadRounds();
        }
      } catch (_) { }
    };
    ws.onclose = () => { if (user) setTimeout(connectWS, 3000); };
  }

  async function refreshAll() {
    const [s] = await Promise.all([
      api("/api/stats").catch(() => null),
      loadInbox().catch(() => { }),
      loadRounds().catch(() => { }),
      loadRecords().catch(() => { }),
      loadBankSms().catch(() => { }),
    ]);
    if (s) updateStats(s);
  }

  $("header-lang-btn")?.addEventListener("click", toggleLang);
  $("login-lang-btn")?.addEventListener("click", toggleLang);
  applyLang();
  checkSession();
})();
