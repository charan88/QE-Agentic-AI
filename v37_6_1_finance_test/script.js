(() => {
  "use strict";

  const STORAGE_KEY = "spendwise-transactions-v1";
  const THEME_KEY = "spendwise-theme";
  const BUDGET = 3200;
  const categories = ["Housing", "Food", "Transport", "Shopping", "Entertainment", "Health", "Utilities", "Salary", "Freelance", "Other"];
  const icons = { Housing: "⌂", Food: "●", Transport: "↗", Shopping: "▣", Entertainment: "♪", Health: "✚", Utilities: "ϟ", Salary: "↓", Freelance: "✦", Other: "•" };

  const $ = (selector) => document.querySelector(selector);
  const els = {
    monthTitle: $("#month-title"), balance: $("#balance-value"), income: $("#income-value"),
    expenses: $("#expenses-value"), savings: $("#savings-value"), budgetSpent: $("#budget-spent"),
    budgetTotal: $("#budget-total"), budgetRemaining: $("#budget-remaining"), budgetPercent: $("#budget-percent"),
    budgetProgress: $("#budget-progress"), budgetStatus: $("#budget-status"), progressTrack: $(".progress-track"),
    list: $("#transaction-list"), empty: $("#empty-state"), count: $("#transaction-count"),
    search: $("#search-input"), typeFilter: $("#type-filter"), categoryFilter: $("#category-filter"),
    dialog: $("#transaction-dialog"), form: $("#transaction-form"), description: $("#description"),
    amount: $("#amount"), type: $("#transaction-type"), category: $("#transaction-category"), date: $("#transaction-date"),
    themeToggle: $("#theme-toggle"), toastRegion: $("#toast-region")
  };

  const monthName = new Intl.DateTimeFormat(undefined, { month: "long", year: "numeric" });
  const dateFormat = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" });
  const money = new Intl.NumberFormat(undefined, { style: "currency", currency: "USD" });
  let transactions = loadTransactions();

  function pad(value) { return String(value).padStart(2, "0"); }
  function localDateString(date = new Date()) {
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }
  function dateOffset(days) {
    const date = new Date();
    date.setDate(date.getDate() - days);
    return localDateString(date);
  }
  function seedData() {
    return [
      { id: cryptoId(), description: "Monthly paycheck", category: "Salary", amount: 5200, date: dateOffset(2), type: "income" },
      { id: cryptoId(), description: "Apartment rent", category: "Housing", amount: 1450, date: dateOffset(4), type: "expense" },
      { id: cryptoId(), description: "Whole Foods Market", category: "Food", amount: 86.42, date: dateOffset(5), type: "expense" },
      { id: cryptoId(), description: "Freelance project", category: "Freelance", amount: 850, date: dateOffset(7), type: "income" },
      { id: cryptoId(), description: "Metro card refill", category: "Transport", amount: 45, date: dateOffset(8), type: "expense" },
      { id: cryptoId(), description: "Electric & internet", category: "Utilities", amount: 128.64, date: dateOffset(10), type: "expense" },
      { id: cryptoId(), description: "Dinner at Juniper", category: "Food", amount: 74.8, date: dateOffset(12), type: "expense" },
      { id: cryptoId(), description: "Streaming subscriptions", category: "Entertainment", amount: 36.97, date: dateOffset(14), type: "expense" },
      { id: cryptoId(), description: "New running shoes", category: "Shopping", amount: 118.5, date: dateOffset(16), type: "expense" }
    ];
  }
  function cryptoId() {
    return `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
  }
  function loadTransactions() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
      if (Array.isArray(saved)) return saved;
    } catch (_) {}
    const initial = seedData();
    localStorage.setItem(STORAGE_KEY, JSON.stringify(initial));
    return initial;
  }
  function save() { localStorage.setItem(STORAGE_KEY, JSON.stringify(transactions)); }
  function formatMoney(value) { return money.format(value); }
  function formatDate(value) {
    const date = new Date(`${value}T12:00:00`);
    return Number.isNaN(date.getTime()) ? value : dateFormat.format(date);
  }
  function currentMonthTransactions() {
    const now = new Date();
    return transactions.filter((item) => {
      const date = new Date(`${item.date}T12:00:00`);
      return date.getMonth() === now.getMonth() && date.getFullYear() === now.getFullYear();
    });
  }

  function render() {
    const monthTransactions = currentMonthTransactions();
    const income = monthTransactions.filter(t => t.type === "income").reduce((sum, t) => sum + Number(t.amount), 0);
    const expenses = monthTransactions.filter(t => t.type === "expense").reduce((sum, t) => sum + Number(t.amount), 0);
    const remaining = BUDGET - expenses;
    const used = Math.round((expenses / BUDGET) * 100);
    const progress = Math.min(100, Math.max(0, (expenses / BUDGET) * 100));
    els.monthTitle.textContent = monthName.format(new Date());
    els.balance.textContent = formatMoney(income - expenses);
    els.income.textContent = formatMoney(income);
    els.expenses.textContent = formatMoney(expenses);
    els.savings.textContent = `${income ? Math.round(((income - expenses) / income) * 100) : 0}%`;
    els.budgetSpent.textContent = formatMoney(expenses);
    els.budgetTotal.textContent = formatMoney(BUDGET);
    els.budgetRemaining.textContent = formatMoney(Math.max(0, remaining));
    els.budgetPercent.textContent = `${Math.max(0, used)}% used`;
    els.budgetProgress.style.width = `${progress}%`;
    els.progressTrack.setAttribute("aria-valuenow", String(Math.round(expenses)));
    els.progressTrack.setAttribute("aria-valuemax", String(BUDGET));
    els.budgetStatus.textContent = expenses > BUDGET ? "Over budget" : used >= 80 ? "Watch closely" : "On track";
    els.budgetStatus.classList.toggle("over", expenses > BUDGET || used >= 80);
    els.budgetProgress.classList.toggle("over", expenses > BUDGET);
    updateCategoryOptions();
    renderTransactions();
  }

  function updateCategoryOptions() {
    const selected = els.categoryFilter.value;
    const usedCategories = [...new Set(transactions.map(t => t.category))].sort();
    els.categoryFilter.innerHTML = `<option value="all">All categories</option>` +
      usedCategories.map(category => `<option value="${escapeHtml(category)}">${escapeHtml(category)}</option>`).join("");
    els.categoryFilter.value = usedCategories.includes(selected) ? selected : "all";
  }
  function filteredTransactions() {
    const query = els.search.value.trim().toLowerCase();
    const type = els.typeFilter.value;
    const category = els.categoryFilter.value;
    return [...transactions].filter((t) =>
      (!query || `${t.description} ${t.category}`.toLowerCase().includes(query)) &&
      (type === "all" || t.type === type) &&
      (category === "all" || t.category === category)
    ).sort((a, b) => b.date.localeCompare(a.date));
  }
  function renderTransactions() {
    const visible = filteredTransactions();
    els.list.innerHTML = visible.map((t) => `
      <tr>
        <td><div class="transaction-title"><span class="transaction-icon ${t.type}" aria-hidden="true">${icons[t.category] || icons.Other}</span><span>${escapeHtml(t.description)}</span></div></td>
        <td class="category">${escapeHtml(t.category)}</td>
        <td class="date">${formatDate(t.date)}</td>
        <td class="amount ${t.type}">${t.type === "income" ? "+" : "−"}${formatMoney(Number(t.amount))}</td>
        <td><button class="delete-button" type="button" data-delete="${escapeHtml(t.id)}" aria-label="Delete ${escapeHtml(t.description)}" title="Delete transaction">×</button></td>
      </tr>`).join("");
    els.empty.hidden = visible.length !== 0;
    els.count.textContent = `${visible.length} transaction${visible.length === 1 ? "" : "s"}`;
  }
  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" }[char]));
  }
  function showToast(message) {
    const toast = document.createElement("div");
    toast.className = "toast";
    toast.textContent = message;
    els.toastRegion.append(toast);
    setTimeout(() => toast.remove(), 3200);
  }

  function setTheme(theme) {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem(THEME_KEY, theme);
    const dark = theme === "dark";
    els.themeToggle.setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
    els.themeToggle.title = dark ? "Switch to light theme" : "Switch to dark theme";
    els.themeToggle.querySelector(".theme-icon").textContent = dark ? "☀" : "☾";
  }
  function openDialog() {
    els.form.reset();
    clearErrors();
    els.date.value = localDateString();
    els.dialog.showModal();
    setTimeout(() => els.description.focus(), 30);
  }
  function closeDialog() { els.dialog.close(); }
  function clearErrors() {
    document.querySelectorAll(".field-error").forEach(e => e.textContent = "");
    document.querySelectorAll(".invalid").forEach(e => e.classList.remove("invalid"));
  }
  function validate() {
    clearErrors();
    let valid = true;
    const fields = [
      [els.description, $("#description-error"), els.description.value.trim() ? "" : "Enter a description."],
      [els.amount, $("#amount-error"), !els.amount.value || Number(els.amount.value) <= 0 ? "Enter an amount greater than zero." : ""],
      [els.date, $("#date-error"), !els.date.value ? "Choose a date." : ""]
    ];
    fields.forEach(([input, error, message]) => {
      if (message) { input.classList.add("invalid"); error.textContent = message; valid = false; }
    });
    if (!valid) fields.find(([, , message]) => message)?.[0].focus();
    return valid;
  }

  document.addEventListener("DOMContentLoaded", () => {
    $("#copyright-year").textContent = new Date().getFullYear();
    const preferred = localStorage.getItem(THEME_KEY) || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    setTheme(preferred);
    render();

    $("#open-modal").addEventListener("click", openDialog);
    $("#open-modal-secondary").addEventListener("click", openDialog);
    $("#empty-add").addEventListener("click", openDialog);
    $("#close-dialog").addEventListener("click", closeDialog);
    $("#cancel-dialog").addEventListener("click", closeDialog);
    els.dialog.addEventListener("click", (event) => { if (event.target === els.dialog) closeDialog(); });
    els.themeToggle.addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
    [els.search, els.typeFilter, els.categoryFilter].forEach(input => input.addEventListener("input", renderTransactions));
    els.list.addEventListener("click", (event) => {
      const button = event.target.closest("[data-delete]");
      if (!button) return;
      const item = transactions.find(t => t.id === button.dataset.delete);
      if (item && confirm(`Delete “${item.description}”?`)) {
        transactions = transactions.filter(t => t.id !== item.id);
        save(); render(); showToast("Transaction deleted");
      }
    });
    $("#reset-data").addEventListener("click", () => {
      if (confirm("Reset all transactions to the original demo data?")) {
        transactions = seedData(); save(); els.search.value = ""; els.typeFilter.value = "all"; render(); showToast("Demo data restored");
      }
    });
    els.form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!validate()) return;
      transactions.push({
        id: cryptoId(), description: els.description.value.trim(), amount: Number(Number(els.amount.value).toFixed(2)),
        type: els.type.value, category: els.category.value, date: els.date.value
      });
      save(); render(); closeDialog(); showToast("Transaction added");
    });
  });
})(); 