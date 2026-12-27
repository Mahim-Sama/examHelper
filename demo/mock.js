// Sample data that behaves like the backend, so the demo runs with no server.
// Shapes follow src/api/schemas.py; prices and models follow config.py.
// Everything lives in memory and resets when the page reloads.

function mockApi() {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const id = prefix => `${prefix}_${Math.random().toString(16).slice(2, 12)}`;
  const now = () => new Date().toISOString();
  const inDays = n => {
    const d = new Date();
    d.setDate(d.getDate() + n);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  };
  const fail = (status, code, message, details) => { throw new ApiError(status, { code, message, details }); };
  const page = rows => ({ data: rows, pagination: { page: 1, pageSize: 100, totalItems: rows.length, totalPages: rows.length ? 1 : 0 } });

  const user = { id: "dev-alice", email: "dev-alice@example.com", balance: 1000, createdAt: now(), birthDate: "2001-01-01" };

  const models = [
    ["claude-mini", "Claude Haiku 5.5", 1], ["claude", "Claude Sonnet 5.6", 17], ["chatgpt", "GPT-6.2 Sol", 17],
    ["gemini", "Gemini 4 Hydrogen", 13], ["qwen", "Qwen4 Max", 9], ["kimi", "Kimi K3.1 Pro", 11], ["glm", "GLM 5.4", 9],
  ].map(([mid, name, typicalCredits]) => ({ id: mid, name, typicalCredits, isDefault: mid === "claude-mini" }));

  const packs = [
    { id: "starter", name: "Starter", credits: 5000, prices: { aud: 800, gbp: 400, usd: 500, eur: 500 } },
    { id: "standard", name: "Standard", credits: 10000, prices: { aud: 1600, gbp: 800, usd: 1000, eur: 1000 } },
    { id: "large", name: "Large", credits: 25000, prices: { aud: 3900, gbp: 2000, usd: 2500, eur: 2500 } },
  ];

  const courses = [
    { id: "crs_prob", name: "Probability & Statistics", examDate: inDays(9), createdAt: "2026-12-02T09:00:00Z" },
    { id: "crs_algo", name: "Algorithms", examDate: inDays(16), createdAt: "2026-12-01T09:00:00Z" },
    { id: "crs_chem", name: "Organic chemistry", examDate: inDays(24), createdAt: "2026-12-03T09:00:00Z" },
  ];
  const material = (courseId, filename, type, pageCount, chunkCount) =>
    ({ id: id("mat"), courseId, filename, type, status: "ready", pageCount, chunkCount, error: null, createdAt: now() });
  const materials = [
    material("crs_prob", "lecture-notes-weeks-1-6.pdf", "normal", 84, 312),
    material("crs_prob", "past-paper-2025.pdf", "exam_hint", 6, 21),
    material("crs_prob", "revision-tips.jpg", "exam_hint", 1, 3),
    material("crs_algo", "graphs-and-trees.pdf", "normal", 41, 150),
  ];
  const jobs = {}, purchases = [], chats = [], turns = {};

  const NOTES = [{ file: "lecture-notes-weeks-1-6.pdf", page: 31, materialId: null }, { file: "past-paper-2025.pdf", page: 2, materialId: null }];

  const ANSWERS = [
    [/bayes/i, `**Bayes' theorem** turns a conditional probability around:

$$P(A \\mid B) = \\frac{P(B \\mid A)\\,P(A)}{P(B)}$$

- $P(A)$ is the **prior**: what you believed before seeing $B$.
- $P(B \\mid A)$ is the **likelihood** of the evidence.
- $P(B)$ usually comes from the law of total probability.

Example: a test catches 99% of cases and gives 5% false alarms. If 1% of people have the condition, then

$$P(\\text{ill} \\mid +) = \\frac{0.99 \\times 0.01}{0.99 \\times 0.01 + 0.05 \\times 0.99} \\approx 0.17$$

A positive result still means only about a 17% chance.`],
    [/\b(pmf|pdf|mass|density)\b/i, `A **PMF** is for discrete variables and a **PDF** is for continuous ones.

| | PMF | PDF |
|---|---|---|
| Variable | discrete | continuous |
| Value at $x$ | a probability | a density |
| Adds up by | $\\sum_x p(x) = 1$ | $\\int f(x)\\,dx = 1$ |

The usual trap: $f(x)$ **can be greater than 1**, because it isn't a probability. For a continuous variable, $P(X = x) = 0$, and only areas count:

$$P(a \\le X \\le b) = \\int_a^b f(x)\\,dx$$`],
    [/variance|expect|mean/i, `**Expectation** is the long-run average and **variance** is the average squared distance from it.

$$\\operatorname{Var}(X) = E[X^2] - (E[X])^2$$

Two rules worth knowing by heart:

- $E[aX + b] = aE[X] + b$
- $\\operatorname{Var}(aX + b) = a^2\\operatorname{Var}(X)$, so the shift $b$ disappears`],
  ];
  const GENERAL = `This demo runs on sample data, so there is no AI model behind this reply. Connect the backend to get real answers.

Until then, try one of these, which have a written sample answer:

- Explain Bayes' theorem
- What is the difference between a PMF and a PDF?
- How are expectation and variance related?`;

  const SUPPORT = "That sounds really hard, and you don't have to handle it alone. Please talk to someone you trust, or to your university's student support service. If you might be in danger, contact your local emergency number now.\n\nWhenever you want to come back to studying, we can take one small topic at a time.";

  const PROBLEMS = [
    ["A bag holds 3 red and 5 blue balls. Two are drawn without replacement. Find the probability that both are red.",
      "$$P = \\frac{3}{8} \\times \\frac{2}{7} = \\frac{6}{56} = \\frac{3}{28} \\approx 0.107$$"],
    ["Let $f(x) = cx^2$ for $0 \\le x \\le 2$ and $0$ elsewhere. Find $c$, then $P(X > 1)$.",
      "The density must integrate to 1:\n\n$$\\int_0^2 cx^2\\,dx = \\frac{8c}{3} = 1 \\Rightarrow c = \\frac{3}{8}$$\n\nThen\n\n$$P(X > 1) = \\int_1^2 \\frac{3}{8}x^2\\,dx = \\frac{7}{8}$$"],
    ["Explain why $f(x)$ may be greater than 1 while a PMF value may not.",
      "A PMF value is itself a probability, so it can't exceed 1. A density is probability per unit length. On $[0, 0.5]$ the uniform density is $2$, yet the total area is still $2 \\times 0.5 = 1$."],
    ["$X$ has $E[X] = 4$ and $E[X^2] = 25$. Find $\\operatorname{Var}(2X - 3)$.",
      "$\\operatorname{Var}(X) = 25 - 16 = 9$, so $\\operatorname{Var}(2X - 3) = 2^2 \\times 9 = 36$."],
    ["A fair coin is tossed 5 times. Find the probability of exactly 3 heads.",
      "$$\\binom{5}{3}\\left(\\tfrac12\\right)^5 = \\frac{10}{32} = 0.3125$$"],
  ];

  const recapText = topic => `## Core concept

Sample recap requested for "${topic.replace(/[<>*_`$\\[\]]/g, "")}". The sample text covers random variables. A **random variable** assigns a number to each outcome. Discrete ones use a PMF, continuous ones use a PDF, and both have a CDF.

## Definitions and formulas

- CDF: $F(x) = P(X \\le x)$, and $f(x) = F'(x)$ where the derivative exists
- Expectation: $E[X] = \\sum_x x\\,p(x)$ or $\\int x f(x)\\,dx$
- Variance: $\\operatorname{Var}(X) = E[X^2] - (E[X])^2$

## Watch out for

- $f(x)$ is not a probability and can be greater than 1
- $P(X = x) = 0$ for every single value of a continuous variable
- Zero correlation does not mean independence

## Likely exam angles

1. Find the constant that makes $f$ a valid density
2. Go from a CDF to a PDF and back
3. Calculate $E[X]$ and $\\operatorname{Var}(X)$ for a piecewise density`;

  const turn = (content, reply, clientMessageId = id("cli")) =>
    ({ id: id("msg"), clientMessageId, content, reply, createdAt: now() });
  const addChat = (courseId, title) => {
    const chat = { id: id("cht"), courseId: courseId || null, title: title || null, createdAt: now(), updatedAt: now() };
    chats.unshift(chat);
    turns[chat.id] = [];
    return chat;
  };

  // Open mid-use, with one answered question.
  const first = addChat("crs_prob", "What is the difference between a PMF and a PDF?");
  turns[first.id].push(turn(first.title, { kind: "answer", content: ANSWERS[1][1], grounded: true, sources: NOTES, model: "claude-mini", creditsUsed: 1 }));

  function charge(modelId) {
    const model = models.find(m => m.id === (modelId || "claude-mini"));
    if (user.balance < model.typicalCredits)
      fail(402, "INSUFFICIENT_CREDITS", "You don't have enough credits for this. Buy more or choose a cheaper model.",
        { balance: user.balance, required: model.typicalCredits });
    user.balance -= model.typicalCredits;
    return { creditsUsed: model.typicalCredits, balance: user.balance };
  }
  const ready = courseId => materials.filter(m => m.courseId === courseId && m.status === "ready");
  const sourcesOf = courseId => {
    if (courseId === "crs_prob") return NOTES;
    return ready(courseId).slice(0, 2).map(m => ({ file: m.filename, page: 1, materialId: m.id }));
  };
  const needMaterial = courseId => {
    if (!ready(courseId).length)
      fail(409, "NO_MATERIALS", "This course has no processed material yet. Upload a file and wait for it to finish.");
  };

  const routes = [
    ["GET", /^\/v1\/me$/, () => ({ ...user })],
    ["GET", /^\/v1\/models$/, () => ({ data: models })],
    ["GET", /^\/v1\/credit-packs$/, () => ({ data: packs })],
    ["GET", /^\/v1\/courses$/, () => page(courses)],
    ["POST", /^\/v1\/courses$/, (_, body) => {
      const course = { id: id("crs"), name: body.name, examDate: body.examDate || null, createdAt: now() };
      courses.unshift(course);
      return course;
    }],
    ["DELETE", /^\/v1\/courses\/(\w+)$/, ([cid]) => {
      if (materials.some(m => m.courseId === cid && m.status === "processing"))
        fail(409, "COURSE_BUSY", "A file in this course is still processing. Try again when it finishes.");
      courses.splice(courses.findIndex(c => c.id === cid), 1);
      for (let i = materials.length; i--;) if (materials[i].courseId === cid) materials.splice(i, 1);
      return null;
    }],
    ["GET", /^\/v1\/courses\/(\w+)\/materials$/, ([cid]) => page(materials.filter(m => m.courseId === cid).map(m => ({ ...m })))],
    ["DELETE", /^\/v1\/courses\/\w+\/materials\/(\w+)$/, ([mid]) => {
      materials.splice(materials.findIndex(m => m.id === mid), 1);
      return null;
    }],
    ["GET", /^\/v1\/jobs\/(\w+)$/, ([jid]) => {
      const { job, material, startedAt } = jobs[jid];
      job.progress = Math.min(1, (Date.now() - startedAt) / 2500);
      job.status = job.progress < 1 ? "running" : "succeeded";
      if (job.progress === 1) Object.assign(material, { status: "ready", pageCount: material.pageCount || 1, chunkCount: material.chunkCount || 4 });
      return { ...job };
    }],
    ["POST", /^\/v1\/courses\/(\w+)\/problems$/, async ([cid], body) => {
      needMaterial(cid);
      await wait(900);
      const paid = charge(body.model);
      const markdown = Array.from({ length: body.count }, (_, i) => {
        const [question, solution] = PROBLEMS[i % PROBLEMS.length];
        return `Problem ${i + 1}: ${question}\n\nSolution: ${solution}`;
      }).join("\n\n");
      return { markdown, sources: sourcesOf(cid), ...paid };
    }],
    ["POST", /^\/v1\/courses\/(\w+)\/recap$/, async ([cid], body) => {
      needMaterial(cid);
      await wait(900);
      return { ...charge(body.model), markdown: recapText(body.topic), sources: sourcesOf(cid) };
    }],
    ["GET", /^\/v1\/chats$/, () => page(chats)],
    ["POST", /^\/v1\/chats$/, (_, body) => addChat(body.courseId, body.title)],
    ["DELETE", /^\/v1\/chats\/(\w+)$/, ([cid]) => { chats.splice(chats.findIndex(c => c.id === cid), 1); return null; }],
    ["GET", /^\/v1\/chats\/(\w+)\/messages$/, ([cid]) => page([...turns[cid]].reverse())],
    ["GET", /^\/v1\/purchases$/, () => page(purchases)],
    ["GET", /^\/v1\/purchases\/(\w+)$/, ([pid]) => purchases.find(p => p.id === pid)],
    ["POST", /^\/v1\/purchases$/, (_, body) => {
      const pack = packs.find(p => p.id === body.packId);
      const purchase = { id: id("pur"), packId: pack.id, credits: pack.credits, currency: body.currency,
        amount: pack.prices[body.currency], status: "pending", createdAt: now(), paidAt: null };
      purchases.unshift(purchase);
      return { purchase, checkoutUrl: null };
    }],
  ];

  return {
    async request(method, path, body) {
      await wait(60);
      const clean = path.split("?")[0];
      for (const [m, pattern, run] of routes) {
        const match = m === method && clean.match(pattern);
        if (match) return run(match.slice(1), body);
      }
      fail(404, "NOT_FOUND", "Not Found");
    },

    async upload(courseId, file, type) {
      await wait(200);
      if (!/\.(pdf|txt|md|png|jpe?g)$/i.test(file.name))
        fail(415, "UNSUPPORTED_FILE_TYPE", `'${file.name.split(".").pop()}' files are not supported.`);
      if (file.size > 25 * 1024 * 1024) fail(413, "FILE_TOO_LARGE", "Files can be at most 25 MB.");
      if (!file.size) fail(422, "EMPTY_FILE", "The uploaded file is empty.");
      const added = { ...material(courseId, file.name, type, null, null), status: "processing" };
      materials.unshift(added);
      const job = { id: id("job"), kind: "ingest", status: "queued", progress: 0, materialId: added.id, error: null, createdAt: now(), updatedAt: now() };
      jobs[job.id] = { job, material: added, startedAt: Date.now() };
      return { material: { ...added }, jobId: job.id };
    },

    async stream(path, body, onText) {
      const chat = chats.find(c => path.includes(c.id));
      await wait(500);
      const text = body.content.toLowerCase();
      let kind = "answer", content, sources = [], paid = { creditsUsed: 0, balance: user.balance };
      if (text.includes("hopeless")) [kind, content] = ["support", SUPPORT];
      else if (/movie|football|recipe|shopping/.test(text))
        [kind, content] = ["redirect", "I can only help with studying. Is there a topic from your course you'd like to go over?"];
      else {
        paid = charge(body.model);
        const known = ANSWERS.find(([pattern]) => pattern.test(text));
        content = known ? known[1] : GENERAL;
        if (known && chat.courseId === "crs_prob" && ready(chat.courseId).length) sources = NOTES;
      }
      for (let i = 0; i < content.length; i += 14) { onText(content.slice(i, i + 14)); await wait(18); }
      const reply = { kind, content, grounded: sources.length > 0, sources, model: kind === "answer" ? body.model : null, creditsUsed: paid.creditsUsed };
      const saved = turn(body.content, reply, body.clientMessageId);
      turns[chat.id].push(saved);
      chat.title ||= body.content.slice(0, 80);
      return { ...saved, balance: paid.balance };
    },

    // Stands in for the payment page.
    finishPurchase(purchaseId, paid) {
      const purchase = purchases.find(p => p.id === purchaseId);
      if (!paid || purchase.status === "paid") return;
      Object.assign(purchase, { status: "paid", paidAt: now() });
      user.balance += purchase.credits;
    },
  };
}
