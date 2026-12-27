// The demo's screens. All data comes from `api`: the real backend when it is
// running in test mode on this computer, otherwise the sample data in mock.js.
{
  const BACKEND = "http://localhost:8000";
  const $ = selector => document.querySelector(selector);
  const store = {   // storage can be blocked; the demo works without it
    get(key) { try { return sessionStorage.getItem(key); } catch { return null; } },
    set(key, value) { try { sessionStorage.setItem(key, value); } catch { /* not saved */ } },
  };

  let api, live = false, notice = "";
  let token = store.get("eh-token") || "dev-alice";
  const state = {
    user: null, models: [], packs: [], courses: [], chats: [],
    view: "home",              // home | course | general | credits
    courseId: null, tab: "chat", chatId: null, busy: false,
    model: store.get("eh-model"), currency: "usd",
    turns: {}, materials: {}, results: {}, uploads: {},
  };
  const TABS = { chat: "Chat", problems: "Practice", recap: "Recap", materials: "Materials" };
  const SAMPLES = {
    course: ["Explain Bayes' theorem", "How are expectation and variance related?"],
    general: ["Explain Bayes' theorem", "What is the difference between a PMF and a PDF?"],
  };

  // --- Small helpers ---------------------------------------------------------

  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
  const num = n => Number(n).toLocaleString("en");
  const plural = (n, word) => `${num(n)} ${word}${n === 1 ? "" : "s"}`;
  const newId = () => crypto.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const course = () => state.courses.find(c => c.id === state.courseId);
  const money = (amount, currency) => new Intl.NumberFormat("en", { style: "currency", currency }).format(amount / 100);

  // "2027-01-15" would be read as UTC by new Date(); build a local date instead.
  const localDate = text => { const [y, m, d] = text.split("-").map(Number); return new Date(y, m - 1, d); };
  function daysLeft(examDate) {
    const today = new Date(); today.setHours(0, 0, 0, 0);
    return Math.round((localDate(examDate) - today) / 86400000);
  }
  function daysText(examDate) {
    if (!examDate) return "No exam date";
    const n = daysLeft(examDate);
    return n < 0 ? "Exam has passed" : n === 0 ? "Exam is today" : n === 1 ? "Exam is tomorrow" : `${n} days left`;
  }

  // One line-icon set, drawn on a 24px grid.
  const ICONS = {
    home: "M3 11l9-7 9 7M5.5 9.5V20h13V9.5M10 20v-6h4v6",
    chat: "M4 5h16v11H10l-5 4v-4H4z",
    plus: "M12 5v14M5 12h14",
    coins: "M12 3.5a8.5 8.5 0 100 17 8.5 8.5 0 000-17zM14.8 9.3a3.8 3.8 0 100 5.4",
    user: "M12 12a4 4 0 100-8 4 4 0 000 8zM4.5 20.5c.8-4 3.6-6 7.5-6s6.700 2 7.500 6",
    file: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
    hint: "M12 3l2.700 5.700 6.300.8-4.600 4.300 1.200 6.200-5.600-3.100L6.400 20l1.200-6.200L3 9.500l6.300-.8z",
    bin: "M4 7h16M9 7V4h6v3M6.500 7l1 13h9l1-13M10 11v5M14 11v5",
    send: "M12 19V5M6 11l6-6 6 6",
    next: "M9 5l7 7-7 7",
    moon: "M20 14.500A8.500 8.500 0 019.500 4a8.500 8.500 0 1010.500 10.500z",
    sun: "M12 8a4 4 0 100 8 4 4 0 000-8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.400 1.400M17.600 17.600L19 19M19 5l-1.400 1.400M6.400 17.600L5 19",
    menu: "M4 7h16M4 12h16M4 17h16",
    copy: "M9 9h11v11H9zM5 15H4V4h11v1",
    upload: "M12 16V4M7 9l5-5 5 5M4 16v4h16v-4",
  };
  const icon = name => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[name]}"/></svg>`;
  // A scalloped badge, used for the logo and the countdown.
  const SCALLOP = `M${Array.from({ length: 181 }, (_, i) => {
    const angle = i * Math.PI / 90, r = 45.5 + 3.5 * Math.cos(12 * angle);
    return `${(50 + r * Math.cos(angle)).toFixed(1)} ${(50 + r * Math.sin(angle)).toFixed(1)}`;
  }).join("L")}Z`;
  const BRAND = `<div class="brand"><svg viewBox="0 0 100 100" aria-hidden="true"><path d="${SCALLOP}" fill="#ffe03a"/>
    <path d="M30 52l14 14 27-31" fill="none" stroke="#17151f" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/></svg>ExamHelper</div>`;
  const letter = c => `<span class="letter ${c ? colour(c.id) : ""}" aria-hidden="true">${esc(c ? [...c.name.trim()][0].toUpperCase() : "?")}</span>`;

  const isDark = () => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";

  // Colours go by the order courses were created, so they stay put when sorted.
  function colour(courseId) {
    const ids = [...state.courses].sort((a, b) => a.createdAt.localeCompare(b.createdAt) || a.id.localeCompare(b.id)).map(c => c.id);
    return `c${Math.max(0, ids.indexOf(courseId)) % 5}`;
  }
  // Soonest exam first, then courses without a date, then past exams.
  function byExam() {
    const rank = c => !c.examDate ? 1e6 : daysLeft(c.examDate) < 0 ? 2e6 : daysLeft(c.examDate);
    return [...state.courses].sort((a, b) => rank(a) - rank(b));
  }

  let toastTimer;
  function toast(text) {
    $("#toast").textContent = text;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { $("#toast").textContent = ""; }, 4000);
  }

  // Markdown + LaTeX -> safe HTML. Math is taken out first so Markdown can't
  // mangle it, and put back after the HTML has been cleaned.
  function markdown(text) {
    if (!window.marked || !window.DOMPurify || !window.katex) return `<p style="white-space:pre-wrap">${esc(text)}</p>`;
    const math = [];
    const keep = (tex, displayMode) => {
      math.push(displayMode
        ? `<div class="math-block">${katex.renderToString(tex, { displayMode, throwOnError: false })}</div>`
        : katex.renderToString(tex, { throwOnError: false }));
      return `@@MATH${math.length - 1}@@`;
    };
    const plain = text
      .replace(/\$\$([\s\S]+?)\$\$/g, (_, tex) => `\n\n${keep(tex, true)}\n\n`)
      .replace(/\$(?!\s)([^$\n]+?)(?<!\s)\$(?!\d)/g, (_, tex) => keep(tex, false));
    const html = DOMPurify.sanitize(marked.parse(plain), { FORBID_TAGS: ["style", "img", "form", "input"], FORBID_ATTR: ["style"] });
    return html.replace(/<p>@@MATH(\d+)@@<\/p>/g, (_, i) => math[i]).replace(/@@MATH(\d+)@@/g, (_, i) => math[i] ?? "");
  }

  function errorBox(error, retry) {
    const buy = error.code === "INSUFFICIENT_CREDITS";
    const need = buy && error.details ? ` This needs up to ${plural(error.details.required, "credit")} and you have ${num(error.details.balance)}.` : "";
    return `<div class="error" role="alert"><span>${esc(error.message)}${need}</span>
      ${buy ? `<button class="primary" data-act="credits">Buy credits</button>` : retry ? `<button data-act="${retry}">Try again</button>` : ""}</div>`;
  }

  const origin = (sources, grounded) => `<div class="origin">${grounded
    ? `<span>From your material:</span>${sources.map(s => `<span class="hl">${esc(s.file)}, page ${esc(s.page)}</span>`).join("")}`
    : `<span class="soft">General knowledge, not from your material</span>`}</div>`;

  const modelPicker = () => `<select id="model" aria-label="AI model">${state.models.map(m =>
    `<option value="${esc(m.id)}" ${m.id === state.model ? "selected" : ""}>${esc(m.name)}, about ${plural(m.typicalCredits, "credit")}</option>`).join("")}</select>`;

  function setBalance(balance) { state.user.balance = balance; drawRail(); }

  // --- Sidebar -----------------------------------------------------------------

  function drawRail() {
    const current = on => on ? `aria-current="page"` : "";
    const due = c => {
      if (!c.examDate) return "";
      const n = daysLeft(c.examDate);
      return n < 0 ? "Done" : n === 0 ? "Today" : plural(n, "day");
    };
    $("#bar").innerHTML = `<button class="bare" data-act="menu" aria-label="Open menu">${icon("menu")}</button>${BRAND}
      <button class="bare" data-act="credits" aria-label="${plural(state.user.balance, "credit")}">${icon("coins")}${num(state.user.balance)}</button>`;
    $("#rail").innerHTML = `${BRAND}
      <button data-act="home" ${current(state.view === "home")}>${icon("home")}Home</button>
      <button data-act="general" ${current(state.view === "general")}>${icon("chat")}General questions</button>
      <h2>Courses</h2>
      ${byExam().map(c => `<button data-act="course" data-id="${esc(c.id)}" ${current(state.view === "course" && c.id === state.courseId)}>
        ${letter(c)}<span class="name">${esc(c.name)}</span><span class="due">${due(c)}</span></button>`).join("")}
      <button data-act="new-course">${icon("plus")}Add a course</button>
      <div class="end">
        <button data-act="credits" ${current(state.view === "credits")}>${icon("coins")}${plural(state.user.balance, "credit")}</button>
        ${live ? `<button data-act="account">${icon("user")}${esc(state.user.id)}</button>` : ""}
        <button data-act="theme">${icon(isDark() ? "sun" : "moon")}${isDark() ? "Light mode" : "Dark mode"}</button>
        <p class="status small">${live ? "Connected to your backend in test mode" : esc(notice || "Sample data, resets on reload")}</p>
      </div>`;
  }

  // --- Home --------------------------------------------------------------------

  function calendar() {
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const monday = (today.getDay() + 6) % 7;          // days since Monday
    const upcoming = state.courses.filter(c => c.examDate && daysLeft(c.examDate) >= 0);
    const last = Math.max(0, ...upcoming.map(c => daysLeft(c.examDate)).filter(n => n <= 38));
    const weeks = Math.min(6, Math.max(5, Math.ceil((last + monday + 1) / 7)));
    const day = i => new Date(today.getFullYear(), today.getMonth(), today.getDate() - monday + i);
    const month = d => d.toLocaleDateString("en", { month: "long" });
    const first = month(day(monday)), final = month(day(weeks * 7 - 1));
    const cell = i => {
      const d = day(i), offset = i - monday;
      const exam = upcoming.find(c => daysLeft(c.examDate) === offset);
      return `<td class="${offset < 0 ? "past" : offset === 0 ? "today" : ""}" ${offset === 0 ? `aria-current="date"` : ""}>${exam
        ? `<button class="${colour(exam.id)}" data-act="course" data-id="${esc(exam.id)}" title="${esc(exam.name)} exam" aria-label="${d.getDate()}, ${esc(exam.name)} exam">${d.getDate()}</button>`
        : `<span class="day">${d.getDate()}</span>`}</td>`;
    };
    return `<h2>${first === final ? first : `${first} to ${final}`}</h2><table class="calendar">
      <thead><tr>${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map(d => `<th scope="col">${d}</th>`).join("")}</tr></thead>
      <tbody>${Array.from({ length: weeks }, (_, w) => `<tr>${Array.from({ length: 7 }, (_, d) => cell(w * 7 + d)).join("")}</tr>`).join("")}</tbody></table>`;
  }

  function homeView() {
    if (!state.courses.length) return `<div class="card first"><h1>What are you studying for?</h1>
      <ol><li>Add a course and its exam date.</li><li>Upload your notes, slides and past papers.</li><li>Ask questions, practise and make recap sheets from them.</li></ol>
      <button class="primary" data-act="new-course">${icon("plus")}Add a course</button></div>`;
    const next = byExam()[0];
    const n = next.examDate ? daysLeft(next.examDate) : -1;
    const dateOf = c => c.examDate ? localDate(c.examDate).toLocaleDateString("en", { weekday: "long", day: "numeric", month: "long" }) : "No exam date";
    const quick = (tab, label, main) => `<button ${main ? `class="primary"` : ""} data-act="quick" data-id="${esc(next.id)}:${tab}">${label}</button>`;
    const hero = n < 0 ? `<div class="card hero"><div class="say"><h1>No exams coming up</h1><p class="lede">Add an exam date to start a countdown.</p>
        <div class="go"><button class="primary" data-act="new-course">Add a course</button></div></div></div>`
      : `<div class="card hero ${colour(next.id)}"><div class="say"><h1>${esc(next.name)}</h1><p class="lede">Your next exam is ${n === 0 ? "today" : n === 1 ? "tomorrow" : `on ${dateOf(next)}`}.</p></div>
        <div class="badge"><svg viewBox="0 0 100 100" aria-hidden="true"><path d="${SCALLOP}"/></svg><span>${n}<small>${n === 1 ? "day left" : "days left"}</small></span></div>
        <div class="go">${quick("problems", "Practise now", true)}${quick("chat", "Ask a question")}${quick("recap", "Make a recap")}</div></div>`;
    return `<div class="top">${hero}<div class="card">${calendar()}</div></div>
      <div class="tiles">${byExam().map(c => `<button class="tile ${colour(c.id)}" data-act="course" data-id="${esc(c.id)}"><b>${esc(c.name)}</b>
        <span>${daysText(c.examDate)}${icon("next")}</span></button>`).join("")}
        <button class="tile add" data-act="new-course"><b>Add a course</b><span>${icon("plus")}</span></button></div>
      ${state.chats.length ? `<div class="card"><div class="titlebar"><h2>Recent questions</h2></div>
        <ul class="list">${state.chats.slice(0, 4).map(c => { const from = state.courses.find(x => x.id === c.courseId); return `<li><button data-act="open-chat" data-id="${esc(c.id)}">${letter(from)}
          <span class="text">${esc(c.title || "Untitled")}<small>${esc(from?.name || "General")}</small></span>${icon("next")}</button></li>`; }).join("")}</ul></div>` : ""}`;
  }

  // --- Page frame --------------------------------------------------------------

  function draw() {
    drawRail();
    const main = $("#main");
    if (state.view === "course" && !course()) state.view = "home";
    main.className = state.view === "course" ? colour(state.courseId) : "";
    if (state.view === "home") { main.innerHTML = homeView(); return; }
    if (state.view === "credits") { main.innerHTML = creditsView(); return; }
    if (state.view === "general") {
      main.innerHTML = `<div class="band" style="padding-bottom:28px"><h1>General questions</h1>
        <p class="lede">Ask about any subject. Answers here don't use your uploaded files.</p></div>
        <div class="cols one"><section class="card">${chatView()}</section></div>`;
      return;
    }
    const c = course();
    const n = c.examDate ? daysLeft(c.examDate) : null;
    const date = c.examDate && localDate(c.examDate).toLocaleDateString("en", { weekday: "long", day: "numeric", month: "long" });
    main.innerHTML = `<header class="band"><div class="line"><h1>${esc(c.name)}</h1>
        <div class="when">${n === null || n < 0 ? daysText(c.examDate) : `${daysText(c.examDate)}<small>${esc(date)}</small>`}</div></div>
        <div class="tabs"><div role="tablist">${Object.entries(TABS).map(([key, name]) =>
          `<button role="tab" data-act="tab" data-id="${key}" aria-selected="${state.tab === key}">${name}</button>`).join("")}</div></div></header>
      <div class="cols"><section class="card" role="tabpanel" aria-label="${TABS[state.tab]}">${{ chat: chatView, problems: studyView, recap: studyView, materials: materialsView }[state.tab]()}</section>
        <aside id="panel" class="card" aria-label="Course material"></aside></div>`;
    drawPanel();
  }

  function drawPanel() {
    const panel = $("#panel");
    if (!panel) return;
    if (state.tab === "materials") {
      panel.innerHTML = `<h2>What to upload</h2><ul>
        <li>${icon("hint")}<span>Past papers and teacher's hints<small>Mark them as such, so they stand out from your notes.</small></span></li>
        <li>${icon("file")}<span>Notes, slides and textbooks<small>PDFs need selectable text. Scanned PDFs can't be read yet.</small></span></li>
        <li>${icon("upload")}<span>Photos of notes<small>Clear, straight and well lit works best.</small></span></li></ul>`;
      return;
    }
    const files = state.materials[state.courseId] || [];
    panel.innerHTML = `<h2>Your material</h2>${files.length ? `<ul>${files.slice(0, 6).map(m => `<li>${icon(m.type === "exam_hint" ? "hint" : "file")}<span>${esc(m.filename)}
        <small>${m.status === "ready" ? plural(m.pageCount, "page") : m.status === "failed" ? "Couldn't be read" : "Reading…"}</small></span></li>`).join("")}</ul>
        ${files.length > 6 ? `<small class="soft">and ${files.length - 6} more</small>` : ""}` : `<p class="small soft">Nothing here yet. Upload notes or past papers so answers can use them.</p>`}
      <button data-act="tab" data-id="materials">${icon("plus")}Add files</button>`;
  }

  // --- Chat ----------------------------------------------------------------------

  const chatScope = () => state.view === "general" ? null : state.courseId;
  const scopedChats = () => state.chats.filter(c => (c.courseId || null) === chatScope());

  function turnHtml(t) {
    const asked = `<div class="asked">${esc(t.content)}</div>`;
    if (t.error) return `${asked}<div class="reply">${errorBox(t.error, "retry")}</div>`;
    if (!t.reply) return `${asked}<div class="reply md" id="streaming" aria-live="off">${t.partial ? markdown(t.partial) : `<p class="soft">Thinking…</p>`}</div>`;
    const r = t.reply;
    const model = state.models.find(m => m.id === r.model)?.name;
    return `${asked}<article class="reply">${r.kind === "answer" ? origin(r.sources, r.grounded) : ""}
      <div class="md ${r.grounded ? "grounded" : ""}">${markdown(r.content)}</div>
      <p class="meta small soft">${r.kind === "answer" ? `${model ? `${esc(model)}, ` : ""}${plural(r.creditsUsed, "credit")}` : "Free"}</p></article>`;
  }

  function chatView() {
    const chats = scopedChats();
    const turns = state.turns[state.chatId] || [];
    const samples = SAMPLES[state.view === "general" ? "general" : "course"];
    const draft = store.get("eh-draft") || "";
    return `${chats.length ? `<div class="chats"><select id="chat-picker" aria-label="Conversation"><option value="">New conversation</option>${chats.map(c =>
          `<option value="${esc(c.id)}" ${c.id === state.chatId ? "selected" : ""}>${esc(c.title || "Untitled")}</option>`).join("")}</select>
        ${state.chatId ? `<button data-act="new-chat">${icon("plus")}New</button>
          <button class="bare danger" data-act="delete-chat" aria-label="Delete conversation" title="Delete conversation">${icon("bin")}</button>` : ""}</div>` : ""}
      ${turns.length ? `<div class="thread" id="thread">${turns.map(turnHtml).join("")}</div>` : `<div class="starter" id="thread">
        <h2>Ask anything you're stuck on</h2>
        ${state.view === "course" ? `<p>Answers use your uploaded material when it fits. Those parts are marked in <span class="hl">yellow</span>.</p>` : ""}
        <div class="try">${samples.map(x => `<button data-act="sample">${esc(x)}${icon("next")}</button>`).join("")}</div></div>`}
      <form class="composer" id="ask-form"><div><textarea id="question" rows="2" maxlength="4000" aria-label="Your question" placeholder="Ask a question">${esc(draft)}</textarea>
        <div class="foot">${modelPicker()}<button class="primary send" ${state.busy ? "disabled" : ""}>Ask${icon("send")}</button></div></div></form>`;
  }

  async function openChat(chatId) {
    state.chatId = chatId || null;
    if (chatId && !state.turns[chatId]) {
      const { data } = await api.request("GET", `/v1/chats/${chatId}/messages?pageSize=100`);
      state.turns[chatId] = data.reverse();   // the API sends newest first
    }
    if (state.chatId === (chatId || null)) draw();
  }

  async function ask(content) {
    if (state.busy || !content.trim()) return;
    state.busy = true;
    try {
      if (!state.chatId) {
        const chat = await api.request("POST", "/v1/chats", { courseId: chatScope() });
        state.chats.unshift(chat);
        state.turns[chat.id] = [];
        state.chatId = chat.id;
      }
      store.set("eh-draft", "");
      const t = { content: content.trim(), clientMessageId: newId(), partial: "" };
      state.turns[state.chatId].push(t);
      await sendTurn(state.chatId, t);
    } catch (e) {
      toast(e.message);
    } finally {
      state.busy = false;
      draw();
      if (state.view !== "credits" && (state.view === "general" || state.tab === "chat")) $("#question")?.focus({ preventScroll: true });
    }
  }

  async function sendTurn(chatId, t) {
    delete t.error;
    t.partial = "";
    draw();
    $("#thread")?.lastElementChild?.scrollIntoView({ block: "nearest" });
    let queued = false;
    try {
      const done = await api.stream(`/v1/chats/${chatId}/messages/stream`,
        { content: t.content, model: state.model, clientMessageId: t.clientMessageId },
        text => {
          t.partial += text;
          if (queued) return;   // redraw at most once per frame
          queued = true;
          requestAnimationFrame(() => {
            queued = false;
            const box = $("#streaming");
            if (box && state.chatId === chatId && !t.reply) box.innerHTML = markdown(t.partial);
          });
        });
      Object.assign(t, done);
      setBalance(done.balance);
      const chat = state.chats.find(c => c.id === chatId);
      if (chat) chat.title ||= t.content.slice(0, 80);
    } catch (e) {
      t.error = e;
    }
  }

  async function retry() {
    const t = state.turns[state.chatId]?.at(-1);
    if (state.busy || !t?.error) return;
    state.busy = true;
    await sendTurn(state.chatId, t);   // same clientMessageId, so never charged twice
    state.busy = false;
    draw();
  }

  // --- Practice and recap ----------------------------------------------------------

  // The prompt asks for "Problem N: ... Solution: ...". If a model answers in
  // another layout, return null and show the text as it came.
  function splitProblems(text) {
    const parts = text.split(/^\W*Problem\s+\d+\W*/gim).slice(1).map(p => p.split(/^\W*Solution\W*?[:\n]\W*?(?=[\w$(\[*-]|$)/im));
    return parts.length && parts.every(p => p.length === 2) ? parts : null;
  }

  function resultHtml(tab, r, topic) {
    const footer = `<p class="meta small soft">${plural(r.creditsUsed, "credit")}. Not saved: it disappears when you reload.</p>`;
    const from = origin(r.sources, r.sources.length > 0);
    if (tab === "recap") return `<article class="sheet"><div class="titlebar"><h2>${esc(topic)}</h2>
        <button data-act="copy-recap">${icon("copy")}Copy</button></div>${from}<div class="md grounded">${markdown(r.markdown)}</div></article>${footer}`;
    const problems = splitProblems(r.markdown);
    return `${from}${problems ? `<ol class="problems">${problems.map(([question, solution], i) => `<li><span class="no" aria-hidden="true">${i + 1}</span>
        <div><div class="md question">${markdown(question)}</div><details><summary><span class="shut">Show solution</span><span class="open">Hide solution</span></summary><div class="md">${markdown(solution)}</div></details></div></li>`).join("")}</ol>`
      : `<div class="md reply grounded">${markdown(r.markdown)}</div>`}${footer}`;
  }

  function studyView() {
    const tab = state.tab;
    const r = state.results[`${state.courseId}:${tab}`] || {};
    const isProblems = tab === "problems";
    return `<form id="study-form" class="request">
        <label class="topic">${isProblems ? "What do you want to practise?" : "What do you want a recap of?"}<input id="topic" maxlength="300" required value="${esc(r.topic || "")}" placeholder="Probability density functions"></label>
        ${isProblems ? `<label class="short">Problems<input id="count" type="number" min="1" max="10" value="${r.count || 3}"></label>` : ""}
        <label>AI model${modelPicker()}</label>
        <button class="primary" ${r.loading ? "disabled" : ""}>${isProblems ? "Write problems" : "Write recap"}</button></form>
      <div class="output" aria-live="polite">${r.loading ? `<p class="soft">${isProblems ? "Writing your problems…" : "Writing your recap…"}</p>`
        : r.error ? errorBox(r.error) : r.data ? resultHtml(tab, r.data, r.topic)
        : `<p class="soft">${isProblems ? "Get exam-style problems from your own material. Solutions stay hidden until you open them."
          : "Get a one-page summary of a topic: key ideas, formulas, common mistakes and likely exam questions."}</p>`}</div>`;
  }

  async function study() {
    const { courseId, tab } = state;
    const key = `${courseId}:${tab}`;
    const topic = $("#topic").value.trim();
    if (!topic) return;
    const count = Number($("#count")?.value) || 3;
    const body = { topic, model: state.model, ...(tab === "problems" ? { count } : {}) };
    state.results[key] = { topic, count, loading: true };
    draw();
    try {
      const data = await api.request("POST", `/v1/courses/${courseId}/${tab}`, body);
      state.results[key] = { topic, count, data };
      setBalance(data.balance);
    } catch (error) {
      state.results[key] = { topic, count, error };
    }
    if (state.view === "course" && state.courseId === courseId && state.tab === tab) draw();
  }

  // --- Materials -------------------------------------------------------------------

  function materialsView() {
    const files = state.materials[state.courseId];
    return `<div class="drop" id="drop">${icon("upload")}<div><h2>Drop a file here</h2>
        <p class="soft">PDF, TXT, MD, PNG or JPG, up to 25 MB</p></div>
        <div class="request"><label>What is it?<select id="material-type">
          <option value="normal">Notes, slides or a textbook</option>
          <option value="exam_hint">Past paper or teacher's hint</option></select></label>
          <button class="primary" data-act="choose-file">Choose a file</button></div>
        <input type="file" id="file" hidden accept=".pdf,.txt,.md,.png,.jpg,.jpeg"></div>
      <div class="files"><div class="titlebar"><h2>Your files</h2>${files?.length ? `<span class="soft">${num(files.length)}</span>` : ""}</div>
        ${!files ? `<p class="soft">Loading files…</p>` : !files.length ? `<p class="soft">No files yet. Practice problems and recaps need at least one.</p>`
        : files.map(m => {
          const progress = state.uploads[m.id];
          const hint = m.type === "exam_hint";
          return `<div class="file ${hint ? "hint" : ""}">${icon(hint ? "hint" : "file")}<div><strong>${esc(m.filename)}</strong><small>${hint ? "Past paper or hint" : "Notes"}${
            m.status === "ready" ? `, ${plural(m.pageCount, "page")}` : ""}</small></div>
            ${m.status === "processing" ? `<span class="small soft">Reading…</span>` : `<button class="bare danger" data-act="delete-material" data-id="${esc(m.id)}" aria-label="Delete ${esc(m.filename)}" title="Delete">${icon("bin")}</button>`}
            ${m.status === "processing" ? `<progress class="full" max="1" ${progress == null ? "" : `value="${progress}"`} aria-label="Reading ${esc(m.filename)}"></progress>` : ""}
            ${m.status === "failed" ? `<p class="small full" style="color:var(--red)">${esc(m.error)}</p>` : ""}</div>`;
        }).join("")}</div>
      <div style="margin-top:34px"><button class="danger" data-act="delete-course">${icon("bin")}Delete this course</button></div>`;
  }

  async function loadMaterials(courseId) {
    const { data } = await api.request("GET", `/v1/courses/${courseId}/materials?pageSize=100`);
    state.materials[courseId] = data;
    redrawMaterials(courseId);
  }
  function redrawMaterials(courseId) {
    if (state.view !== "course" || state.courseId !== courseId) return;
    if (state.tab !== "materials") { drawPanel(); return; }   // don't disturb what is being typed
    const type = $("#material-type")?.value;
    draw();
    if (type) $("#material-type").value = type;
  }

  async function upload(file) {
    const courseId = state.courseId;
    try {
      const { material, jobId } = await api.upload(courseId, file, $("#material-type").value);
      (state.materials[courseId] ||= []).unshift(material);
      redrawMaterials(courseId);
      while (true) {
        const job = await api.request("GET", `/v1/jobs/${jobId}`);
        state.uploads[material.id] = job.progress;
        if (job.status === "succeeded" || job.status === "failed") break;
        redrawMaterials(courseId);
        await new Promise(r => setTimeout(r, 1000));
      }
      await loadMaterials(courseId);
    } catch (e) {
      toast(e.message);
    }
  }

  // --- Credits -----------------------------------------------------------------------

  function creditsView() {
    const purchases = state.purchases || [];
    const status = { pending: "Not paid", paid: "Paid", expired: "Expired", failed: "Failed", partially_refunded: "Partly refunded", refunded: "Refunded", disputed: "Disputed" };
    const model = state.models.find(m => m.id === state.model);
    const answers = credits => `About ${num(Math.floor(credits / model.typicalCredits))} answers`;
    return `<div class="card"><h1>${plural(state.user.balance, "credit")} left</h1>
      <p class="lede">${answers(state.user.balance)} with ${esc(model.name)}. Longer answers and stronger models use more.</p></div>
      <div class="card"><div class="titlebar"><h2>Buy credits</h2><select id="currency" aria-label="Currency" style="width:auto">${["usd", "gbp", "eur", "aud"].map(c =>
        `<option value="${c}" ${c === state.currency ? "selected" : ""}>${c.toUpperCase()}</option>`).join("")}</select></div>
      <div class="packs">${state.packs.map((p, i) => `<div class="pack c${i}"><h3>${esc(p.name)}</h3><b>${num(p.credits)}</b><span>${answers(p.credits)}</span>
        <button class="primary" data-act="buy" data-id="${esc(p.id)}">Buy for ${money(p.prices[state.currency], state.currency)}</button></div>`).join("")}</div>
      <p class="small soft" style="margin-top:14px">Demo prices. No real money moves.</p></div>
      ${purchases.length ? `<div class="card ledger"><div class="titlebar"><h2>Your purchases</h2></div>${purchases.map(p => `<div class="file"><strong>${num(p.credits)} credits
        <small>${money(p.amount, p.currency)}, ${new Date(p.createdAt).toLocaleDateString("en", { day: "numeric", month: "long", year: "numeric" })}</small></strong>
        <span>${status[p.status] || esc(p.status)}</span></div>`).join("")}</div>` : ""}`;
  }

  async function openCredits() {
    state.view = "credits";
    draw();
    const [me, purchases] = await Promise.all([api.request("GET", "/v1/me"), api.request("GET", "/v1/purchases?pageSize=100")]);
    state.user = me;
    state.purchases = purchases.data;
    if (state.view === "credits") draw(); else drawRail();
  }

  async function buy(packId) {
    const { purchase, checkoutUrl } = await api.request("POST", "/v1/purchases", { packId, currency: state.currency });
    if (checkoutUrl) { location.href = checkoutUrl; return; }
    openDialog(`<div class="stack"><h2 id="dialog-title">Test checkout</h2>
      <p>This stands in for the payment page. ${num(purchase.credits)} credits for ${money(purchase.amount, purchase.currency)}.</p>
      <div class="row"><button data-act="close">Cancel</button><button class="primary" data-act="pay" data-id="${esc(purchase.id)}">Pay</button></div></div>`);
  }

  // Back from the checkout page (see credits/success and credits/cancelled).
  async function finishCheckout(purchaseId, result) {
    history.replaceState(null, "", location.pathname);
    state.view = "credits";
    if (result === "success") {
      for (let i = 0; i < 10; i++) {   // the payment can arrive after the student does
        const purchase = await api.request("GET", `/v1/purchases/${encodeURIComponent(purchaseId)}`);
        if (purchase.status === "paid") { toast(`${num(purchase.credits)} credits added`); break; }
        if (purchase.status !== "pending" || i === 9) { toast("The payment isn't confirmed yet. Check back in a few minutes."); break; }
        await new Promise(r => setTimeout(r, 1500));
      }
    } else toast("Payment cancelled. Nothing was charged.");
    await openCredits();
  }

  // --- Dialogs -------------------------------------------------------------------------

  function openDialog(html) { $("#dialog").innerHTML = html; $("#dialog").showModal(); }

  const courseDialog = () => openDialog(`<form id="course-form"><h2 id="dialog-title">Add a course</h2>
    <label>Course name<input id="course-name" maxlength="200" required placeholder="Linear algebra"></label>
    <label>Exam date, if you know it<input id="course-date" type="date"></label>
    <div class="row"><button type="button" data-act="close">Cancel</button><button class="primary">Add course</button></div></form>`);

  const accountDialog = () => openDialog(`<form id="account-form"><h2 id="dialog-title">Switch test student</h2>
    <p>Test mode has no passwords. Each name is a separate student: "broke" has no credits, "teen" is 16, and "new" hasn't given a birth date yet.</p>
    <label>Name<input id="account-name" required pattern="[a-z0-9_\\-]{1,40}" title="Lowercase letters, numbers, - and _" value="${esc(token.replace(/^dev-/, ""))}"></label>
    <div class="row"><button type="button" data-act="close">Cancel</button><button class="primary">Switch</button></div></form>`);

  const confirmDialog = (title, text, action, id) => openDialog(`<div class="stack"><h2 id="dialog-title">${esc(title)}</h2><p>${esc(text)}</p>
    <div class="row"><button data-act="close">Keep it</button><button class="danger" data-act="${action}" data-id="${esc(id)}">Delete</button></div></div>`);

  // Shown instead of the app until the student has a birth date. The backend refuses everything else before that.
  function birthDateView() {
    const today = new Date().toISOString().slice(0, 10);
    return `<form class="card" id="birth-form"><h1>When were you born?</h1>
      <p>ExamHelper is for students aged 14 or over. You can only enter this once, so check it before you continue.</p>
      <label>Birth date<input id="birth-date" type="date" required min="1900-01-01" max="${today}" autocomplete="bday"></label>
      <div id="birth-error" role="alert"></div>
      <div class="row">${live ? `<button type="button" data-act="account">Switch test student</button>` : ""}<button class="primary">Continue</button></div></form>`;
  }

  // --- Navigation and events ---------------------------------------------------------------

  async function openScope(view, courseId) {
    state.view = view;
    if (courseId) state.courseId = courseId;
    state.chatId = scopedChats()[0]?.id || null;
    draw();
    await Promise.all([openChat(state.chatId), view === "course" && state.courseId && loadMaterials(state.courseId)]);
  }

  function goHome() { state.view = "home"; draw(); }

  const actions = {
    home: goHome,
    quick(id) { const [courseId, tab] = id.split(":"); state.tab = tab; return openScope("course", courseId); },
    theme() {
      const theme = isDark() ? "light" : "dark";
      document.documentElement.dataset.theme = theme;
      try { localStorage.setItem("eh-theme", theme); } catch { /* not remembered */ }
      drawRail();
    },
    menu: () => { document.body.classList.add("menu"); $("#rail button").focus(); },
    "close-menu": () => {},   // every click on a control closes the menu, see below
    async "open-chat"(id) {
      const chat = state.chats.find(c => c.id === id);
      state.tab = "chat";
      await openScope(chat.courseId ? "course" : "general", chat.courseId);
      await openChat(id);
    },
    course: id => { state.tab = "chat"; return openScope("course", id); },
    general: () => openScope("general"),
    credits: openCredits,
    tab: id => { state.tab = id; draw(); $(`[data-act=tab][data-id=${id}]`)?.focus(); },
    "new-course": courseDialog,
    account: accountDialog,
    close: () => $("#dialog").close(),
    "new-chat": () => openChat(null),
    sample: (_, button) => ask(button.textContent),
    retry,
    buy,
    async pay(id) { api.finishPurchase(id, true); $("#dialog").close(); toast("Credits added"); await openCredits(); },
    "choose-file": () => $("#file").click(),
    async "copy-recap"() {
      try { await navigator.clipboard.writeText(state.results[`${state.courseId}:recap`].data.markdown); toast("Recap copied"); }
      catch { toast("Your browser blocked copying. Select the text instead."); }
    },
    "delete-chat": () => confirmDialog("Delete this conversation?", "Its questions and answers can't be brought back.", "delete-chat-now", state.chatId),
    async "delete-chat-now"(id) {
      $("#dialog").close();
      await api.request("DELETE", `/v1/chats/${id}`);
      state.chats = state.chats.filter(c => c.id !== id);
      await openChat(scopedChats()[0]?.id);
    },
    "delete-material": id => confirmDialog("Delete this file?", "Answers will stop using it. You can upload it again later.", "delete-material-now", id),
    async "delete-material-now"(id) {
      $("#dialog").close();
      await api.request("DELETE", `/v1/courses/${state.courseId}/materials/${id}`);
      await loadMaterials(state.courseId);
    },
    "delete-course": () => confirmDialog(`Delete ${course().name}?`, "This also deletes its uploaded files.", "delete-course-now", state.courseId),
    async "delete-course-now"(id) {
      $("#dialog").close();
      await api.request("DELETE", `/v1/courses/${id}`);
      state.courses = state.courses.filter(c => c.id !== id);
      state.chats = (await api.request("GET", "/v1/chats?pageSize=100")).data;
      state.courseId = null;
      goHome();
    },
  };

  const guard = async work => { try { await work(); } catch (e) { console.error(e); toast(e.message); } };

  document.addEventListener("click", e => {
    const button = e.target.closest("[data-act]");
    if (!button) return;
    document.body.classList.remove("menu");
    const page = [state.view, state.courseId, state.tab].join();
    guard(() => actions[button.dataset.act](button.dataset.id, button));
    if (page !== [state.view, state.courseId, state.tab].join()) scrollTo(0, 0);
  });

  document.addEventListener("submit", e => {
    e.preventDefault();
    guard(async () => {
      if (e.target.id === "ask-form") await ask($("#question").value);
      if (e.target.id === "study-form") await study();
      if (e.target.id === "course-form") {
        const name = $("#course-name").value.trim();
        if (!name) return toast("Give the course a name.");
        const added = await api.request("POST", "/v1/courses", { name, examDate: $("#course-date").value || null });
        $("#dialog").close();
        state.courses.unshift(added);
        state.tab = "materials";   // the next thing a new course needs
        await openScope("course", added.id);
      }
      if (e.target.id === "birth-form") {
        try { await api.request("PATCH", "/v1/me", { birthDate: $("#birth-date").value }); }
        catch (error) { $("#birth-error").innerHTML = errorBox(error); return; }
        location.reload();
      }
      if (e.target.id === "account-form") {
        store.set("eh-token", `dev-${$("#account-name").value}`);
        location.reload();
      }
    });
  });

  document.addEventListener("change", e => {
    if (e.target.id === "model") { state.model = e.target.value; store.set("eh-model", state.model); }
    if (e.target.id === "chat-picker") guard(() => openChat(e.target.value));
    if (e.target.id === "currency") { state.currency = e.target.value; draw(); $("#currency").focus(); }
    if (e.target.id === "file" && e.target.files[0]) upload(e.target.files[0]);
  });
  document.addEventListener("input", e => { if (e.target.id === "question") store.set("eh-draft", e.target.value); });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") document.body.classList.remove("menu");
    if (e.target.id === "question" && e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); e.target.form.requestSubmit(); }
  });
  for (const type of ["dragover", "dragleave", "drop"]) document.addEventListener(type, e => {
    const drop = e.target.closest?.("#drop");
    if (!drop) return;
    e.preventDefault();
    drop.classList.toggle("over", type === "dragover");
    if (type === "drop" && e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]);
  });

  // --- Start -----------------------------------------------------------------------------

  async function connect() {
    if (location.hostname === "localhost" && !new URLSearchParams(location.search).has("sample")) {
      try {
        const health = await (await fetch(`${BACKEND}/v1/health`, { signal: AbortSignal.timeout(2500) })).json();
        if (health.fakeServices) { live = true; return liveApi(BACKEND, () => token); }
        notice = "Sample data: the backend is running without FAKE_SERVICES, and this demo has no real login";
      } catch { /* no backend: use sample data */ }
    }
    return mockApi();
  }

  async function start() {
    try {
      const theme = localStorage.getItem("eh-theme");
      if (theme) document.documentElement.dataset.theme = theme;
    } catch { /* follow the device */ }
    const query = new URLSearchParams(location.search);
    api = await connect();
    const get = path => api.request("GET", path);
    const user = await get("/v1/me");
    if (!user.birthDate) { $("#main").innerHTML = birthDateView(); return; }
    const [models, packs, courses, chats] = await Promise.all([
      get("/v1/models"), get("/v1/credit-packs"), get("/v1/courses?pageSize=100"), get("/v1/chats?pageSize=100")]);
    Object.assign(state, { user, models: models.data, packs: packs.data, courses: courses.data, chats: chats.data });
    if (!state.models.some(m => m.id === state.model)) state.model = state.models.find(m => m.isDefault).id;
    if (live && query.get("purchaseId")) await finishCheckout(query.get("purchaseId"), query.get("result"));
    else goHome();
  }

  start().catch(e => {
    console.error(e);
    $("#main").innerHTML = `<div class="card"><h1>The demo couldn't start</h1><p>${esc(e.message)}</p></div>`;
  });
}
