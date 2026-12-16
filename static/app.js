"use strict";

const state = {
  user: null,
  csrf: "",
  page: "overview",
  budgets: [],
  dimensions: [],
  range: null,
  forecast: null,
  variancePeriodView: "month",
};

const app = document.querySelector("#app");
const currentMonth = new Date().toISOString().slice(0, 7);
const currentYear = currentMonth.slice(0, 4);
const previousMonthDate = new Date();
previousMonthDate.setMonth(previousMonthDate.getMonth() - 5);
const chartStart = previousMonthDate.toISOString().slice(0, 7);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
}

function money(value) {
  const currency = state.user?.currency || "USD";
  return new Intl.NumberFormat(undefined, {
    style: "currency", currency, maximumFractionDigits: 0,
  }).format(Number(value || 0));
}

function monthLabel(value) {
  const [year, month] = value.split("-").map(Number);
  return new Date(year, month - 1, 1).toLocaleString(undefined, { month: "short" });
}

async function request(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (options.body && typeof options.body !== "string") {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(options.body);
  }
  if (options.method && options.method !== "GET" && state.csrf) {
    headers["X-CSRF-Token"] = state.csrf;
  }
  let response;
  try {
    response = await fetch(path, { ...options, headers, credentials: "same-origin" });
  } catch {
    throw new Error("Unable to reach the server. Check your connection and try again.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || `Request failed (${response.status}).`);
  }
  const contentType = response.headers.get("content-type") || "";
  return contentType.includes("application/json") ? response.json() : response;
}

function toast(message) {
  const element = document.createElement("div");
  element.className = "toast";
  element.textContent = message;
  document.body.append(element);
  window.setTimeout(() => element.remove(), 3500);
}

function showAuth(register = false, error = "", inviteToken = state.inviteToken || "") {
  state.inviteToken = inviteToken;
  app.innerHTML = `
    <main class="auth">
      <section class="auth-story">
        <div class="brand"><span class="brand-mark small">L</span> ledgerly</div>
        <div class="auth-copy">
          <p class="eyebrow inverse">Financial clarity, together</p>
          <h1>Make every budget a better business decision.</h1>
          <p>Bring plans, actuals, and forward-looking risk into one calm, clear workspace. See what is changing before it changes your year.</p>
        </div>
        <div class="auth-quote">Plan confidently. Adapt early. Grow intentionally.</div>
      </section>
      <section class="auth-panel">
        <form class="auth-form" id="auth-form">
          <h2>${inviteToken ? "Join your workspace" : register ? "Set up your workspace" : "Welcome back"}</h2>
          <p>${inviteToken ? "Accept your invitation to collaborate on financial plans." : register ? "Create your business workspace to start planning with clarity." : "Sign in to pick up where your team left off."}</p>
          ${error ? `<div class="notice error" role="alert">${esc(error)}</div>` : ""}
          ${register && !inviteToken ? `
            <div class="field"><label for="business">Business name</label><input id="business" name="businessName" required maxlength="120" autocomplete="organization"></div>
            <div class="field"><label for="currency">Reporting currency</label><select id="currency" name="currency"><option value="USD">USD — US Dollar</option><option value="CAD">CAD — Canadian Dollar</option><option value="EUR">EUR — Euro</option><option value="GBP">GBP — British Pound</option><option value="AUD">AUD — Australian Dollar</option></select></div>
          ` : ""}
          <div class="field"><label for="email">Work email</label><input id="email" name="email" type="email" required maxlength="254" autocomplete="email"></div>
          <div class="field"><label for="password">Password</label><input id="password" name="password" type="password" required minlength="${register ? 12 : 1}" maxlength="256" autocomplete="${register ? "new-password" : "current-password"}">${register ? '<small class="subtitle">Use at least 12 characters.</small>' : ""}</div>
          <button class="button auth-submit" type="submit">${register ? "Create workspace" : "Sign in"}</button>
          ${inviteToken ? `<p class="auth-toggle">${register ? "Already have an account?" : "New to this workspace?"} <button type="button" id="auth-switch">${register ? "Sign in to accept" : "Create account"}</button></p>` : `<p class="auth-toggle">${register ? "Already have a workspace?" : "New to Ledgerly?"} <button type="button" id="auth-switch">${register ? "Sign in" : "Create an account"}</button></p>`}
        </form>
      </section>
    </main>`;
  document.querySelector("#auth-switch").addEventListener("click", () => showAuth(!register, "", inviteToken));
  document.querySelector("#auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      const form = Object.fromEntries(new FormData(event.currentTarget).entries());
      let result;
      if (inviteToken && register) {
        result = await request("/api/invitations/accept", { method: "POST", body: { ...form, token: inviteToken } });
      } else {
        result = await request(register ? "/api/register" : "/api/login", { method: "POST", body: form });
        if (inviteToken) {
          state.csrf = result.csrfToken;
          result = await request("/api/invitations/accept", { method: "POST", body: { email: form.email, password: form.password, token: inviteToken } });
        }
      }
      state.csrf = result.csrfToken;
      state.user = await request("/api/me");
      state.page = "overview";
      await loadApp();
    } catch (requestError) {
      showAuth(register, requestError.message);
    }
  });
}

const pageMeta = {
  overview: ["Overview", "Your financial plan at a glance"],
  budgets: ["Budgets", "Build, organize, and approve your plans"],
  actuals: ["Actuals", "Record spending and understand variance"],
  forecast: ["Forecast", "Explore projected costs and risk"],
  integrations: ["Data & integrations", "Bring your financial data into one place"],
  people: ["People & access", "Manage who can see and update financial plans"],
};

function shell() {
  const nav = [
    ["overview", "◫", "Overview"],
    ["budgets", "▤", "Budgets"],
    ["actuals", "↗", "Actuals & variance"],
    ["forecast", "⌁", "Forecast & risk"],
    ["integrations", "⇅", "Data & integrations"],
    ["people", "♙", "People & access"],
  ];
  const [heading, subheading] = pageMeta[state.page];
  const initials = (state.user?.email || "L").slice(0, 1).toUpperCase();
  app.innerHTML = `
    <div class="shell">
      <aside class="sidebar">
        <div class="brand"><span class="brand-mark small">L</span> ledgerly</div>
        <div class="tenant-switch"><div class="tenant-icon">${esc((state.user?.tenant_name || "B").slice(0, 1).toUpperCase())}</div><div class="tenant-info"><strong>${esc(state.user?.tenant_name)}</strong><span>${esc(state.user?.currency)} · ${esc(state.user?.role)}</span></div><span class="subtitle">⌄</span></div>
        <div class="nav-label">WORKSPACE</div>
        <nav class="nav" aria-label="Main navigation">${nav.map(([key, icon, label]) => `<button type="button" data-page="${key}" class="${state.page === key ? "active" : ""}"><span class="nav-icon">${icon}</span>${label}</button>`).join("")}</nav>
        <div class="sidebar-spacer"></div>
        <div class="help-box"><strong>A clearer financial picture</strong><p>Keep plans connected to reality, and give your team room to make better decisions.</p><a href="#forecast" data-page="forecast">Explore forecasting →</a></div>
        <div class="account"><div class="avatar">${esc(initials)}</div><div class="account-meta"><strong>${esc(state.user?.email)}</strong><span>${esc(state.user?.role)} account</span></div><button class="icon-button" id="logout" title="Sign out" aria-label="Sign out">↗</button></div>
      </aside>
      <main class="main">
        <header class="topbar"><button class="mobile-menu" id="mobile-menu" aria-label="Open menu">☰</button><div class="breadcrumb">Workspace <span class="breadcrumb-separator">/</span> ${esc(heading)}</div><div class="top-actions"><select class="period-select" id="year-select" aria-label="Fiscal year">${yearOptions()}</select>${["owner", "admin", "planner"].includes(state.user?.role) ? '<button class="button secondary small" type="button" id="quick-add">＋ Quick add</button>' : ""}</div></header>
        <section class="page-heading"><div><p class="eyebrow">Financial workspace</p><h1>${esc(heading)}</h1><p class="subtitle">${esc(subheading)}</p></div>${state.page === "budgets" ? '<button class="button" id="create-budget">＋ New budget</button>' : state.page === "actuals" ? '<button class="button" id="add-actual">＋ Record actual</button>' : state.page === "forecast" ? '<button class="button" id="run-forecast">↻ Refresh forecast</button>' : ""}</section>
        <div id="notice"></div>
        <section class="page-content" id="content"><div class="card empty">Loading your financial workspace…</div></section>
      </main>
    </div>`;
  document.querySelectorAll("[data-page]").forEach((button) => button.addEventListener("click", (event) => {
    event.preventDefault();
    goTo(button.dataset.page);
  }));
  document.querySelector("#logout").addEventListener("click", signOut);
  document.querySelector("#year-select").addEventListener("change", renderPage);
  document.querySelector("#quick-add")?.addEventListener("click", () => state.page === "budgets" ? showBudgetModal() : showActualModal());
  document.querySelector("#mobile-menu").addEventListener("click", showMobileMenu);
  document.querySelector("#create-budget")?.addEventListener("click", showBudgetModal);
  document.querySelector("#add-actual")?.addEventListener("click", showActualModal);
  document.querySelector("#run-forecast")?.addEventListener("click", renderPage);
}

function yearOptions() {
  const now = new Date().getFullYear();
  return [now - 1, now, now + 1].map((year) => `<option value="${year}" ${year === now ? "selected" : ""}>FY ${year}</option>`).join("");
}

function selectedYear() {
  return Number(document.querySelector("#year-select")?.value || new Date().getFullYear());
}

function setNotice(text, type = "success") {
  const target = document.querySelector("#notice");
  if (target) target.innerHTML = text ? `<div class="notice ${type}" role="status">${esc(text)}</div>` : "";
}

function goTo(page) {
  if (!pageMeta[page]) return;
  state.page = page;
  shell();
  renderPage();
}

async function loadApp() {
  shell();
  try {
    state.user = await request("/api/me");
    state.csrf = state.user.csrf_token || state.csrf;
    state.dimensions = state.user.dimensions || [];
    await renderPage();
  } catch (error) {
    state.user = null;
    showAuth(false, error.message === "Please sign in." ? "" : error.message);
  }
}

async function renderPage() {
  const content = document.querySelector("#content");
  if (!content) return;
  content.innerHTML = '<div class="card empty">Loading your financial workspace…</div>';
  try {
    const year = selectedYear();
    if (state.page === "overview") await renderOverview(year, content);
    if (state.page === "budgets") await renderBudgets(year, content);
    if (state.page === "actuals") await renderActuals(year, content);
    if (state.page === "forecast") await renderForecast(year, content);
    if (state.page === "integrations") renderIntegrations(content);
    if (state.page === "people") await renderPeople(content);
  } catch (error) {
    content.innerHTML = `<div class="card empty"><strong>Could not load this view</strong>${esc(error.message)}</div>`;
  }
}

async function getVariance(year, start = `${year}-01`, end = `${year}-12`) {
  return request(`/api/variance?start=${start}&end=${end}`);
}

async function renderOverview(year, content) {
  const [variance, budgets, forecast, chart] = await Promise.all([
    getVariance(year),
    request("/api/budgets"),
    request(`/api/forecast?start=${year}-01&end=${year}-12&contingency=10`),
    getVariance(year, chartStart, currentMonth),
  ]);
  state.budgets = budgets;
  state.forecast = forecast;
  const currentBudget = budgets.filter((item) => item.fiscalYear === year);
  const approvedPlan = currentBudget.filter((item) => item.status === "approved").reduce((sum, item) => sum + item.total, 0);
  const recentActual = variance.actual;
  const totalVariance = variance.variance;
  const categories = [...new Set(forecast.rows.map((row) => row.category))];
  const riskCards = categories.slice(0, 3).map((category) => {
    const data = forecast.rows.filter((row) => row.category === category);
    const risk = Math.round(data.reduce((sum, row) => sum + row.riskScore, 0) / (data.length || 1));
    const detail = data[0];
    return `<div class="risk-item"><div><strong>${esc(category)}</strong><p>${esc(detail.method)} · ${detail.historicalMonths} months of actuals</p></div><span class="risk-pill ${risk < 35 ? "low" : ""}">${risk < 35 ? "Low" : risk < 65 ? "Moderate" : "Elevated"}</span><div class="risk-meter"><i class="risk-level-${Math.round(risk / 5) * 5} ${risk < 35 ? "low" : ""}"></i></div></div>`;
  }).join("");
  content.innerHTML = `
    <div class="metrics">
      <article class="card metric"><div class="metric-top">Approved annual plan <span class="metric-icon">▤</span></div><div class="metric-value">${money(approvedPlan)}</div><div class="metric-foot">${currentBudget.filter((item) => item.status === "approved").length} approved ${currentBudget.length === 1 ? "budget" : "budgets"}</div></article>
      <article class="card metric"><div class="metric-top">Actual spend to date <span class="metric-icon">↗</span></div><div class="metric-value">${money(recentActual)}</div><div class="metric-foot">Recorded actuals in selected year</div></article>
      <article class="card metric"><div class="metric-top">Plan variance <span class="metric-icon">⌁</span></div><div class="metric-value ${totalVariance > 0 ? "negative" : "positive"}">${money(Math.abs(totalVariance))}</div><div class="metric-foot">${totalVariance > 0 ? "Over" : "Under"} plan · ${variance.variancePercent ?? 0}%</div></article>
      <article class="card metric"><div class="metric-top">Year-end forecast <span class="metric-icon">◷</span></div><div class="metric-value">${money(forecast.forecast)}</div><div class="metric-foot">Base case · includes 10% contingency</div></article>
    </div>
    <div class="dashboard-grid">
      <article class="card panel">
        <div class="panel-heading"><div><h2>Budget vs. actuals</h2><p>Monthly spend across the last six periods</p></div><button class="text-link" data-page="actuals">View variance →</button></div>
        ${chartMarkup(chart)}
        <div class="legend"><span><i class="legend-dot"></i> Budget</span><span><i class="legend-dot actual"></i> Actuals</span></div>
      </article>
      <article class="card panel">
        <div class="panel-heading"><div><h2>Risk signals</h2><p>Categories to keep in view</p></div><button class="text-link" data-page="forecast">View forecast →</button></div>
        <div class="risk-list">${riskCards || '<div class="empty">Add budget items or actuals to surface risks.</div>'}</div>
      </article>
    </div>
    <article class="card panel section-spacer">
      <div class="panel-heading"><div><h2>Recent budget plans</h2><p>Plans across the business</p></div><button class="text-link" data-page="budgets">All budgets →</button></div>
      ${budgetTable(currentBudget.slice(0, 5))}
    </article>`;
  bindPageLinks(content);
}

function chartMarkup(report) {
  const periods = Array.from({ length: 6 }, (_, index) => {
    const total = new Date();
    total.setMonth(total.getMonth() - (5 - index));
    return total.toISOString().slice(0, 7);
  });
  const byPeriod = Object.groupBy ? Object.groupBy(report.rows, (row) => row.period) : periods.reduce((acc, p) => {
    acc[p] = report.rows.filter((row) => row.period === p);
    return acc;
  }, {});
  const values = periods.map((period) => {
    const rows = byPeriod[period] || [];
    return {
      period,
      budget: rows.reduce((sum, row) => sum + row.budget, 0),
      actual: rows.reduce((sum, row) => sum + row.actual, 0),
    };
  });
  const max = Math.max(1, ...values.flatMap((item) => [item.budget, item.actual]));
  return `<div class="chart" role="img" aria-label="Monthly budget and actual spending chart">${values.map((item) => `
    <div class="chart-month" title="${esc(item.period)} · ${money(item.budget)} budget · ${money(item.actual)} actuals">
      <i class="bar level-${Math.max(5, Math.round(item.budget / max * 20) * 5)}"></i><i class="bar actual level-${Math.max(5, Math.round(item.actual / max * 20) * 5)}"></i><span class="month-label">${monthLabel(item.period)}</span>
    </div>`).join("")}</div>`;
}

function budgetTable(budgets) {
  if (!budgets.length) return '<div class="empty"><strong>No budgets yet</strong>Create a budget to begin planning by period and category.</div>';
  return `<div class="table-wrap"><table><thead><tr><th>Budget</th><th>Fiscal year</th><th>Status</th><th>Line items</th><th class="right">Total</th><th></th></tr></thead><tbody>${budgets.map((item) => `<tr><td><strong>${esc(item.name)}</strong></td><td>FY ${item.fiscalYear}</td><td><span class="tag ${item.status}">${esc(item.status)}</span></td><td>${item.itemCount}</td><td class="right">${money(item.total)}</td><td class="right">${item.status === "draft" && ["owner", "admin"].includes(state.user.role) ? `<button class="button secondary small" data-approve="${esc(item.id)}">Approve</button>` : ""}</td></tr>`).join("")}</tbody></table></div>`;
}

async function renderBudgets(year, content) {
  const budgets = await request("/api/budgets");
  state.budgets = budgets;
  const filtered = budgets.filter((budget) => budget.fiscalYear === year);
  content.innerHTML = `<div class="metrics"><article class="card metric"><div class="metric-top">Planned budgets <span class="metric-icon">▤</span></div><div class="metric-value">${filtered.length}</div><div class="metric-foot">For fiscal year ${year}</div></article><article class="card metric"><div class="metric-top">Approved plan <span class="metric-icon">✓</span></div><div class="metric-value">${money(filtered.filter((item) => item.status === "approved").reduce((sum, item) => sum + item.total, 0))}</div><div class="metric-foot">Locked for variance tracking</div></article><article class="card metric"><div class="metric-top">Drafts <span class="metric-icon">✎</span></div><div class="metric-value">${filtered.filter((item) => item.status === "draft").length}</div><div class="metric-foot">Ready for review</div></article><article class="card metric"><div class="metric-top">Currencies <span class="metric-icon">◎</span></div><div class="metric-value">${esc(state.user.currency)}</div><div class="metric-foot">Single reporting currency</div></article></div>
    <article class="card panel"><div class="panel-heading"><div><h2>Budget register</h2><p>Budgets can be planned for business units, projects, and teams</p></div></div>${budgetTable(filtered)}</article>`;
  content.querySelectorAll("[data-approve]").forEach((button) => button.addEventListener("click", async () => {
    try {
      await request("/api/budgets/approve", { method: "POST", body: { budgetId: button.dataset.approve } });
      toast("Budget approved and locked.");
      renderPage();
    } catch (error) { setNotice(error.message, "error"); }
  }));
}

async function renderActuals(year, content) {
  const report = await getVariance(year);
  state.range = report;
  const rolledUp = rollupVariance(report, state.variancePeriodView);
  const rolledOverspend = rolledUp.rows.filter((row) => row.variance > 0).length;
  const rolledUnder = rolledUp.rows.filter((row) => row.variance < 0).length;
  content.innerHTML = `<div class="metrics"><article class="card metric"><div class="metric-top">Budgeted <span class="metric-icon">▤</span></div><div class="metric-value">${money(report.budget)}</div><div class="metric-foot">Approved plans · FY ${year}</div></article><article class="card metric"><div class="metric-top">Actuals <span class="metric-icon">↗</span></div><div class="metric-value">${money(report.actual)}</div><div class="metric-foot">Recorded spend · FY ${year}</div></article><article class="card metric"><div class="metric-top">Over plan <span class="metric-icon">↑</span></div><div class="metric-value ${rolledOverspend ? "negative" : ""}">${rolledOverspend}</div><div class="metric-foot">${state.variancePeriodView}-level scope groups</div></article><article class="card metric"><div class="metric-top">Under plan <span class="metric-icon">↓</span></div><div class="metric-value positive">${rolledUnder}</div><div class="metric-foot">${state.variancePeriodView}-level scope groups</div></article></div>
    <article class="card panel"><div class="panel-heading"><div><h2>Variance detail</h2><p>Actuals compared with approved budget by category and scope</p></div><div class="toolbar"><label class="subtitle" for="variance-view">Period</label><select class="period-select" id="variance-view"><option value="month" ${state.variancePeriodView === "month" ? "selected" : ""}>Monthly</option><option value="quarter" ${state.variancePeriodView === "quarter" ? "selected" : ""}>Quarterly</option><option value="year" ${state.variancePeriodView === "year" ? "selected" : ""}>Annual</option></select></div></div>${varianceTable(rolledUp)}</article>`;
  document.querySelector("#variance-view").addEventListener("change", (event) => {
    state.variancePeriodView = event.target.value;
    renderPage();
  });
}

function rollupVariance(report, granularity) {
  const groups = new Map();
  for (const row of report.rows) {
    let period = row.period;
    if (granularity === "quarter") {
      const quarter = Math.ceil(Number(period.slice(5, 7)) / 3);
      period = `${period.slice(0, 4)}-Q${quarter}`;
    } else if (granularity === "year") {
      period = period.slice(0, 4);
    }
    const key = [row.category, row.dimensionKind, row.dimensionId || "", period].join("|");
    const aggregate = groups.get(key) || { ...row, period, budget: 0, actual: 0 };
    aggregate.budget += row.budget;
    aggregate.actual += row.actual;
    groups.set(key, aggregate);
  }
  const rows = [...groups.values()].map((row) => {
    row.budget = Math.round(row.budget * 100) / 100;
    row.actual = Math.round(row.actual * 100) / 100;
    row.variance = Math.round((row.actual - row.budget) * 100) / 100;
    row.variancePercent = row.budget ? Math.round(row.variance / row.budget * 1000) / 10 : null;
    return row;
  }).sort((a, b) => a.period.localeCompare(b.period) || a.category.localeCompare(b.category));
  return { ...report, rows };
}

function displayPeriod(period) {
  if (period.includes("-Q")) return `Q${period.slice(-1)} FY ${period.slice(0, 4)}`;
  if (/^\d{4}$/.test(period)) return `FY ${period}`;
  return `${monthLabel(period)} ${period.slice(0, 4)}`;
}

function varianceTable(report) {
  if (!report.rows.length) return '<div class="empty"><strong>No budget or actual data for this period</strong>Approve a budget and record actuals to see variance.</div>';
  return `<div class="table-wrap"><table><thead><tr><th>Period</th><th>Category</th><th>Scope</th><th class="right">Budget</th><th class="right">Actual</th><th class="right">Variance</th><th class="right">Variance %</th></tr></thead><tbody>${report.rows.map((row) => `<tr><td>${displayPeriod(row.period)}</td><td><strong>${esc(row.category)}</strong></td><td><span class="scope-label">${esc(row.dimensionName)}</span></td><td class="right">${money(row.budget)}</td><td class="right">${money(row.actual)}</td><td class="right ${row.variance > 0 ? "negative" : "positive"}">${money(row.variance)}</td><td class="right">${row.variancePercent == null ? "—" : `${row.variancePercent}%`}</td></tr>`).join("")}</tbody></table></div>`;
}

async function renderForecast(year, content) {
  const forecast = await request(`/api/forecast?start=${year}-01&end=${year}-12&contingency=10`);
  state.forecast = forecast;
  const risks = forecast.rows.filter((row) => row.riskScore >= 35).sort((a, b) => b.riskScore - a.riskScore).slice(0, 5);
  content.innerHTML = `<div class="metrics"><article class="card metric"><div class="metric-top">Approved budget <span class="metric-icon">▤</span></div><div class="metric-value">${money(forecast.budget)}</div><div class="metric-foot">Selected fiscal year</div></article><article class="card metric"><div class="metric-top">Base forecast <span class="metric-icon">⌁</span></div><div class="metric-value">${money(forecast.forecast)}</div><div class="metric-foot">Historical average or approved plan + assumptions</div></article><article class="card metric"><div class="metric-top">Upside case <span class="metric-icon">↓</span></div><div class="metric-value positive">${money(forecast.upside)}</div><div class="metric-foot">Lower-cost sensitivity case</div></article><article class="card metric"><div class="metric-top">Downside case <span class="metric-icon">↑</span></div><div class="metric-value negative">${money(forecast.downside)}</div><div class="metric-foot">Higher-cost sensitivity case</div></article></div>
    <article class="card panel"><div class="panel-heading"><div><h2>Forecast assumptions</h2><p>Scenario assumptions are explicit and can be adjusted for sensitivity analysis.</p></div><button class="button secondary small" id="assumptions">Adjust assumptions</button></div><div class="notice success">Base case applies ${forecast.assumptions.inflationPercent}% inflation and ${forecast.assumptions.contingencyPercent}% contingency. Upside/downside ranges use category-level historical volatility when available; otherwise a conservative 10% swing is used.</div>${forecastTable(forecast)}</article>
    <article class="card panel"><div class="panel-heading"><div><h2>Risk watchlist</h2><p>Volatility and contingency exposure by category</p></div></div>${riskTable(risks)}</article>`;
  document.querySelector("#assumptions").addEventListener("click", async () => {
    const inflation = window.prompt("Annual cost inflation assumption (percent)", String(forecast.assumptions.inflationPercent));
    if (inflation === null) return;
    const contingency = window.prompt("Contingency assumption (percent)", String(forecast.assumptions.contingencyPercent));
    if (contingency === null) return;
    try {
      const updated = await request(`/api/forecast?start=${year}-01&end=${year}-12&inflation=${encodeURIComponent(inflation)}&contingency=${encodeURIComponent(contingency)}`);
      state.forecast = updated;
      renderPage();
    } catch (error) { setNotice(error.message, "error"); }
  });
}

function forecastTable(forecast) {
  if (!forecast.rows.length) return '<div class="empty"><strong>Nothing to forecast yet</strong>Create an approved budget or add actuals to build a baseline.</div>';
  return `<div class="table-wrap"><table><thead><tr><th>Period</th><th>Category</th><th>Baseline</th><th class="right">Budget</th><th class="right">Base case</th><th class="right">Range</th><th class="right">Risk</th></tr></thead><tbody>${forecast.rows.map((row) => `<tr><td>${monthLabel(row.period)} ${row.period.slice(0, 4)}</td><td><strong>${esc(row.category)}</strong></td><td>${esc(row.method)}</td><td class="right">${money(row.budget)}</td><td class="right">${money(row.forecast)}</td><td class="right">${money(row.upside)} – ${money(row.downside)}</td><td class="right"><span class="risk-pill ${row.riskScore < 35 ? "low" : ""}">${row.riskScore}</span></td></tr>`).join("")}</tbody></table></div>`;
}

function riskTable(risks) {
  if (!risks.length) return '<div class="empty"><strong>No elevated risks detected</strong>Risk estimates will improve as actuals build up over time.</div>';
  return `<div class="risk-list">${risks.map((row) => `<div class="risk-item"><div><strong>${esc(row.category)} · ${monthLabel(row.period)} ${row.period.slice(0, 4)}</strong><p>${esc(row.method)} · ${row.historicalMonths} months of history · ${money(row.downside - row.forecast)} downside exposure</p></div><span class="risk-pill">${row.riskScore} risk</span><div class="risk-meter"><i class="risk-level-${Math.round(row.riskScore / 5) * 5}"></i></div></div>`).join("")}</div>`;
}

function renderIntegrations(content) {
  content.innerHTML = `<div class="metrics"><article class="card metric"><div class="metric-top">Connected systems <span class="metric-icon">⇄</span></div><div class="metric-value">0</div><div class="metric-foot">Provider connectors are ready for future adapters</div></article><article class="card metric"><div class="metric-top">Import limit <span class="metric-icon">↑</span></div><div class="metric-value">5,000</div><div class="metric-foot">Rows per CSV import</div></article><article class="card metric"><div class="metric-top">Export format <span class="metric-icon">↓</span></div><div class="metric-value">CSV</div><div class="metric-foot">Budget plans by fiscal year</div></article><article class="card metric"><div class="metric-top">Accounting systems <span class="metric-icon">◎</span></div><div class="metric-value">Coming next</div><div class="metric-foot">Integration-provider framework</div></article></div>
    <div class="dashboard-grid">
      <article class="card panel"><div class="panel-heading"><div><h2>Import actuals</h2><p>Upload transactions in CSV format to include them in variance and forecast analysis.</p></div></div><div class="notice success">Required columns: <strong>category, period, amount</strong> (YYYY-MM). Optional: description. Imports are recorded as business-wide actuals.</div><div class="field"><label for="csv-file">Actuals CSV</label><input id="csv-file" type="file" accept=".csv,text/csv"></div><div class="form-actions"><button class="button" id="import-csv">Import actuals</button></div></article>
      <article class="card panel"><div class="panel-heading"><div><h2>Export budgets</h2><p>Download detailed line items for a fiscal year.</p></div></div><div class="field"><label for="export-year">Fiscal year</label><select id="export-year">${yearOptions()}</select></div><div class="form-actions"><button class="button secondary" id="export-csv">Download CSV</button></div><div class="section-spacer subtitle">Financial data remains isolated to this business workspace.</div></article>
    </div>
    <article class="card panel"><div class="panel-heading"><div><h2>Organize your workspace</h2><p>Create units, projects, and teams that can receive their own budgets and actuals.</p></div></div><form id="dimension-form" class="toolbar"><select id="dimension-kind" class="period-select" aria-label="Dimension type"><option value="unit">Business unit</option><option value="project">Project</option><option value="team">Team</option></select><input id="dimension-name" class="period-select" aria-label="Dimension name" placeholder="Name" maxlength="120" required><button class="button small" type="submit">Add dimension</button></form><div class="dimension-list">${state.dimensions.length ? state.dimensions.map((item) => `<span class="tag">${esc(item.kind)} · ${esc(item.name)}</span>`).join(" ") : '<div class="empty">No business units, projects, or teams yet.</div>'}</div></article>`;
  document.querySelector("#import-csv").addEventListener("click", async () => {
    const file = document.querySelector("#csv-file").files[0];
    if (!file) return setNotice("Choose a CSV file first.", "error");
    if (file.size > 2 * 1024 * 1024) return setNotice("CSV must be under 2 MB.", "error");
    try {
      const result = await request("/api/import/actuals", { method: "POST", body: { csv: await file.text() } });
      toast(`${result.imported} actuals imported.`);
      document.querySelector("#csv-file").value = "";
    } catch (error) { setNotice(error.message, "error"); }
  });
  document.querySelector("#export-csv").addEventListener("click", async () => {
    try {
      const response = await fetch(`/api/export?year=${document.querySelector("#export-year").value}`, { credentials: "same-origin" });
      if (!response.ok) throw new Error("Could not export budgets.");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `budget-${document.querySelector("#export-year").value}.csv`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) { setNotice(error.message, "error"); }
  });
  document.querySelector("#dimension-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const dimension = await request("/api/dimensions", { method: "POST", body: {
        kind: document.querySelector("#dimension-kind").value,
        name: document.querySelector("#dimension-name").value,
      } });
      state.dimensions.push(dimension);
      toast("Workspace dimension added.");
      renderPage();
    } catch (error) { setNotice(error.message, "error"); }
  });
}

async function renderPeople(content) {
  if (!["owner", "admin"].includes(state.user.role)) {
    content.innerHTML = '<div class="card empty"><strong>Access is restricted</strong>Only an owner or admin can manage workspace access.</div>';
    return;
  }
  const data = await request("/api/members");
  content.innerHTML = `<div class="dashboard-grid">
    <article class="card panel"><div class="panel-heading"><div><h2>Invite a teammate</h2><p>Give people the access they need to plan and track spend.</p></div></div><form id="invite-form" class="form-grid"><div class="field full"><label for="invite-email">Work email</label><input id="invite-email" name="email" type="email" required maxlength="254"></div><div class="field full"><label for="invite-role">Workspace role</label><select id="invite-role" name="role"><option value="planner">Planner — create and update plans</option><option value="viewer">Viewer — review plans and reports</option>${state.user.role === "owner" ? '<option value="admin">Admin — manage workspace and access</option>' : ""}</select></div><div class="form-actions"><button class="button" type="submit">Create invitation link</button></div></form><div id="invite-result"></div></article>
    <article class="card panel"><div class="panel-heading"><div><h2>Workspace roles</h2><p>Owners control admins; planners can make changes; viewers are read-only.</p></div></div><div class="risk-list"><div class="risk-item"><strong>Owner</strong><p>Full access, approval, and role administration</p></div><div class="risk-item"><strong>Admin</strong><p>Manage members, budgets, and workspace data</p></div><div class="risk-item"><strong>Planner</strong><p>Create and update budgets, actuals, and dimensions</p></div><div class="risk-item"><strong>Viewer</strong><p>Read plans, variance, and forecasts</p></div></div></article>
  </div>
  <article class="card panel"><div class="panel-heading"><div><h2>Workspace members</h2><p>${data.members.length} ${data.members.length === 1 ? "person" : "people"} currently have access</p></div></div><div class="table-wrap"><table><thead><tr><th>Member</th><th>Role</th><th>Joined</th><th></th></tr></thead><tbody>${data.members.map((member) => `<tr><td><strong>${esc(member.email)}</strong></td><td>${member.role === "owner" ? '<span class="tag">Owner</span>' : `<select class="period-select member-role" data-email="${esc(member.email)}" aria-label="Role for ${esc(member.email)}">${["admin", "planner", "viewer"].map((role) => `<option value="${role}" ${role === member.role ? "selected" : ""} ${role === "admin" && state.user.role !== "owner" ? "disabled" : ""}>${role}</option>`).join("")}</select>`}</td><td>${new Date(member.joinedAt).toLocaleDateString()}</td><td></td></tr>`).join("") || '<tr><td colspan="4" class="empty">No members found.</td></tr>'}</tbody></table></div></article>
  <article class="card panel"><div class="panel-heading"><div><h2>Pending invitations</h2><p>Invitation links expire after seven days.</p></div></div>${data.invitations.length ? `<div class="table-wrap"><table><thead><tr><th>Email</th><th>Role</th><th>Expires</th></tr></thead><tbody>${data.invitations.map((invite) => `<tr><td>${esc(invite.email)}</td><td><span class="tag">${esc(invite.role)}</span></td><td>${new Date(invite.expiresAt * 1000).toLocaleDateString()}</td></tr>`).join("")}</tbody></table></div>` : '<div class="empty">No pending invitations.</div>'}</article>`;
  document.querySelector("#invite-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const result = document.querySelector("#invite-result");
    try {
      const invite = await request("/api/members/invitations", { method: "POST", body: {
        email: document.querySelector("#invite-email").value,
        role: document.querySelector("#invite-role").value,
      } });
      await renderPeople(content);
      document.querySelector("#invite-result").innerHTML = `<div class="notice success">Share this one-time invitation link with ${esc(invite.email)}: <a href="${esc(invite.invitationUrl)}">${esc(new URL(invite.invitationUrl, location.origin).href)}</a></div>`;
    } catch (error) { result.innerHTML = `<div class="notice error">${esc(error.message)}</div>`; }
  });
  document.querySelectorAll(".member-role").forEach((select) => select.addEventListener("change", async () => {
    try {
      await request("/api/members/role", { method: "POST", body: { email: select.dataset.email, role: select.value } });
      toast("Member access updated.");
    } catch (error) {
      setNotice(error.message, "error");
      renderPage();
    }
  }));
}

function dimensionOptions() {
  const options = ['<option value="business">Business-wide</option>'];
  for (const kind of ["unit", "project", "team"]) {
    const items = state.dimensions.filter((item) => item.kind === kind);
    if (items.length) options.push(`<optgroup label="${kind === "unit" ? "Business units" : kind === "project" ? "Projects" : "Teams"}">${items.map((item) => `<option value="${kind}:${esc(item.id)}">${esc(item.name)}</option>`).join("")}</optgroup>`);
  }
  return options.join("");
}

function dimensionFormField() {
  return `<div class="field full"><label for="scope">Budget scope</label><select id="scope" name="scope">${dimensionOptions()}</select><small class="subtitle">Add units, projects, or teams from the overview to assign scope.</small></div>`;
}

function showBudgetModal() {
  const modal = document.createElement("div");
  modal.className = "modal-backdrop";
  modal.innerHTML = `<form class="modal" id="budget-form"><h2>Create a budget</h2><p>Start a new annual plan. You can add monthly category line items after creating it.</p><div class="form-grid"><div class="field full"><label for="budget-name">Budget name</label><input id="budget-name" name="name" required maxlength="120" placeholder="Operating plan"></div><div class="field full"><label for="budget-year">Fiscal year</label><input id="budget-year" name="fiscalYear" type="number" min="2000" max="2200" required value="${selectedYear()}"></div><div class="form-actions"><button class="button secondary" type="button" data-close>Cancel</button><button class="button" type="submit">Create draft</button></div></div></form>`;
  document.body.append(modal);
  modal.querySelector("[data-close]").addEventListener("click", () => modal.remove());
  modal.addEventListener("click", (event) => { if (event.target === modal) modal.remove(); });
  modal.querySelector("form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.currentTarget).entries());
    form.fiscalYear = Number(form.fiscalYear);
    try {
      await request("/api/budgets", { method: "POST", body: form });
      modal.remove();
      toast("Budget draft created.");
      state.page = "budgets";
      shell();
      renderPage();
    } catch (error) { setNotice(error.message, "error"); }
  });
}

async function showActualModal() {
  const budgets = await request("/api/budgets");
  state.budgets = budgets;
  const draftOptions = budgets.filter((item) => item.status === "draft").map((item) => `<option value="${esc(item.id)}">${esc(item.name)} · FY ${item.fiscalYear}</option>`).join("");
  const modal = document.createElement("div");
  modal.className = "modal-backdrop";
  modal.innerHTML = `<form class="modal" id="actual-form"><h2>Add a financial entry</h2><p>Record an actual or add a budget line item to a draft plan.</p><div class="field"><label for="entry-type">Entry type</label><select id="entry-type"><option value="actual">Actual spend</option><option value="budget" ${draftOptions ? "" : "disabled"}>Budget line item</option></select></div><div id="entry-fields" class="form-grid section-spacer"></div><div class="form-actions"><button class="button secondary" type="button" data-close>Cancel</button><button class="button" type="submit">Save entry</button></div></form>`;
  document.body.append(modal);
  const type = modal.querySelector("#entry-type");
  const fields = modal.querySelector("#entry-fields");
  function drawFields() {
    fields.innerHTML = `${type.value === "budget" ? `<div class="field full"><label for="budget-id">Draft budget</label><select id="budget-id">${draftOptions}</select></div>` : ""}<div class="field"><label for="category">Category</label><input id="category" required maxlength="120" placeholder="Payroll"></div><div class="field"><label for="amount">Amount (${esc(state.user.currency)})</label><input id="amount" type="number" min="0" step="0.01" required></div><div class="field"><label for="period">Period</label><input id="period" type="month" required value="${currentMonth}"></div><div class="field"><label for="description">Description</label><input id="description" maxlength="500" placeholder="Optional detail"></div>${dimensionFormField()}`;
  }
  drawFields();
  type.addEventListener("change", drawFields);
  modal.querySelector("[data-close]").addEventListener("click", () => modal.remove());
  modal.addEventListener("click", (event) => { if (event.target === modal) modal.remove(); });
  modal.querySelector("form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const selected = modal.querySelector("#scope").value.split(":");
    const payload = {
      category: modal.querySelector("#category").value,
      amount: Number(modal.querySelector("#amount").value),
      period: modal.querySelector("#period").value,
      description: modal.querySelector("#description").value,
      dimensionKind: selected[0],
      ...(selected[1] ? { dimensionId: selected[1] } : {}),
    };
    const endpoint = type.value === "budget" ? "/api/budget-items" : "/api/actuals";
    if (type.value === "budget") payload.budgetId = modal.querySelector("#budget-id").value;
    try {
      await request(endpoint, { method: "POST", body: payload });
      modal.remove();
      toast(type.value === "budget" ? "Budget line item saved." : "Actual recorded.");
      renderPage();
    } catch (error) { setNotice(error.message, "error"); }
  });
}

function showMobileMenu() {
  const existing = document.querySelector(".mobile-nav");
  if (existing) return existing.remove();
  const menu = document.createElement("div");
  menu.className = "mobile-nav open";
  menu.innerHTML = `<div class="nav">${Object.entries(pageMeta).map(([key, value]) => `<button type="button" data-mobile-page="${key}">${esc(value[0])}</button>`).join("")}</div>`;
  document.body.append(menu);
  menu.querySelectorAll("[data-mobile-page]").forEach((button) => button.addEventListener("click", () => { menu.remove(); goTo(button.dataset.mobilePage); }));
}

function bindPageLinks(container) {
  container.querySelectorAll("[data-page]").forEach((button) => button.addEventListener("click", () => goTo(button.dataset.page)));
}

async function signOut() {
  try { await request("/api/logout", { method: "POST", body: {} }); } catch { /* Clear local state even if the session has expired. */ }
  state.user = null;
  state.csrf = "";
  showAuth();
}

async function initialize() {
  const inviteToken = new URLSearchParams(location.search).get("invite");
  if (inviteToken) state.inviteToken = inviteToken;
  if (inviteToken) {
    try {
      state.user = await request("/api/me");
      state.csrf = state.user.csrf_token;
      state.dimensions = state.user.dimensions || [];
      showAuth(true, "", inviteToken);
      return;
    } catch {
      // Continue with the unauthenticated invitation flow below.
    }
  }
  try {
    state.user = await request("/api/me");
    state.csrf = state.user.csrf_token;
    state.dimensions = state.user.dimensions || [];
    await loadApp();
  } catch {
    showAuth(Boolean(inviteToken), "", inviteToken || "");
  }
}

initialize();
