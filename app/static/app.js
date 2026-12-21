"use strict";
const view = document.getElementById("view");
const message = document.getElementById("message");
const logoutButton = document.getElementById("logout");
let timerId = null;

// Build elements with textContent only, so no data is parsed as HTML.
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

async function api(path, body) {
  const res = await fetch("/api/" + path, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) {
    const error = new Error(typeof data.detail === "string" ? data.detail
      : "Check your input: username 3+ letters, digits or _; password 8+ characters.");
    error.status = res.status;
    throw error;
  }
  return data;
}

const guard = (fn) => async (...args) => {
  message.textContent = "";
  try { await fn(...args); }
  catch (e) {
    if (e.status === 401) showLogin();
    message.textContent = e.message;
  }
};

function show(...nodes) {
  clearInterval(timerId);
  view.replaceChildren(...nodes);
  window.scrollTo(0, 0);
}

function showLogin() {
  logoutButton.hidden = true;
  const user = el("input", { placeholder: "Username", autocomplete: "username", ariaLabel: "Username" });
  const pass = el("input", { placeholder: "Password (8+ characters)", type: "password", autocomplete: "current-password", ariaLabel: "Password" });
  const send = (path) => guard(async () => {
    await api(path, { username: user.value, password: pass.value });
    await showDashboard();
  });
  const form = el("form", { className: "card stack" }, el("h2", {}, "Log in or register"), user, pass,
    el("button", { type: "submit" }, "Log in"),
    el("button", { type: "button", className: "secondary", onclick: send("register") }, "Register"));
  form.onsubmit = (e) => { e.preventDefault(); send("login")(); };
  const intro = el("div", {}, el("h2", { className: "headline" }, "Practise GATE under exam conditions"),
    el("p", {}, "Take timed tests, see which topics are weakest and revise the questions that are due."));
  show(el("div", { className: "home" }, intro, form));
}

async function showDashboard() {
  const [data, topics] = await Promise.all([api("dashboard"), api("topics")]);
  logoutButton.hidden = false;

  const topic = el("select", { ariaLabel: "Topic" }, el("option", { value: "" }, "All topics"),
    ...topics.map((t) => el("option", { value: t.topic }, `${t.topic} (${t.count})`)));
  const count = el("select", { ariaLabel: "Number of questions" },
    ...[5, 10, 20].map((n) => el("option", { value: n }, `${n} questions`)));
  count.value = 10;
  const begin = (revision) => guard(async () => {
    showTest(await api("tests", { topic: topic.value || null, count: Number(count.value), revision }));
  });

  const cards = [
    el("section", { className: "card" }, el("h2", {}, "Start a timed test"),
      el("div", { className: "row" }, topic, count, el("button", { onclick: begin(false) }, "Start"))),
    el("section", { className: "card" }, el("h2", {}, "Revision"),
      el("p", {}, data.due ? `${data.due} question(s) due for revision.` : "Nothing due today."),
      ...(data.due ? [el("button", { onclick: begin(true) }, "Revise now")] : [])),
  ];

  const accuracy = el("section", { className: "card" }, el("h2", {}, "Accuracy by topic (weakest first)"));
  if (!data.topics.length) accuracy.append(el("p", { className: "muted" }, "Take a test to see your analytics."));
  for (const t of data.topics) {
    accuracy.append(el("div", {}, `${t.topic}: ${t.accuracy}% (${t.correct}/${t.seen})`),
      el("progress", { max: 100, value: t.accuracy }));
  }
  cards.push(accuracy);

  if (data.history.length) {
    cards.push(el("section", { className: "card" }, el("h2", {}, "Recent tests"),
      el("table", {}, el("tr", {}, el("th", {}, "Date"), el("th", {}, "Score")),
        ...data.history.map((h) => el("tr", {},
          el("td", {}, new Date(h.submitted * 1000).toLocaleString()),
          el("td", {}, `${Number(h.score.toFixed(2))} / ${h.max_score}`))))));
  }
  cards[2].classList.add("wide");
  if (cards[3]) cards[3].classList.add("wide");
  show(el("div", { className: "dashboard" }, ...cards));
}

function showTest(test) {
  const total = test.questions.length;
  const readers = [], cards = [], keys = [];
  const marked = new Set(), visited = new Set();
  let current = 0;

  const answered = (i) => {
    const v = readers[i]();
    return v !== null && !(Array.isArray(v) && !v.length);
  };
  const summary = el("p", { className: "muted" });
  const paint = () => {
    keys.forEach((key, i) => {
      const state = answered(i) ? "done" : visited.has(i) ? "seen" : "new";
      key.className = `key ${state}${marked.has(i) ? " marked" : ""}${i === current ? " current" : ""}`;
      key.ariaLabel = `Question ${i + 1}, ${answered(i) ? "answered" : "not answered"}${marked.has(i) ? ", marked for review" : ""}`;
    });
    summary.textContent = `${readers.filter((_, i) => answered(i)).length} of ${total} answered, ${marked.size} marked`;
  };
  const go = (i) => {
    current = Math.min(total - 1, Math.max(0, i));
    visited.add(current);
    cards.forEach((c, n) => (c.hidden = n !== current));
    previous.disabled = current === 0;
    next.disabled = current === total - 1;
    paint();
  };

  test.questions.forEach((q, i) => {
    const card = el("section", { className: "card question" },
      el("div", { className: "muted" }, `Question ${i + 1} of ${total}, ${q.topic}, ${q.type}, ${q.marks} mark(s)`),
      el("p", {}, q.text));
    if (q.type === "NAT") {
      const input = el("input", { type: "number", step: "any", ariaLabel: "Answer", placeholder: "Type a number" });
      card.append(input);
      readers.push(() => (input.value === "" ? null : Number(input.value)));
    } else {
      const inputs = q.options.map((text, index) => {
        const input = el("input", { type: q.type === "MCQ" ? "radio" : "checkbox", name: "q" + q.id, value: index });
        card.append(el("label", { className: "option" }, input, " " + text));
        return input;
      });
      readers.push(() => {
        const picked = inputs.filter((x) => x.checked).map((x) => Number(x.value));
        return q.type === "MCQ" ? (picked.length ? picked[0] : null) : picked;
      });
    }
    card.oninput = paint;
    cards.push(card);
    keys.push(el("button", { type: "button", onclick: () => go(i) }, String(i + 1)));
  });

  const clear = () => {
    cards[current].querySelectorAll("input").forEach((x) => {
      if (x.type === "number") x.value = "";
      else x.checked = false;
    });
    paint();
  };
  const previous = el("button", { className: "secondary", onclick: () => go(current - 1) }, "Previous");
  const next = el("button", { onclick: () => go(current + 1) }, "Save and next");
  const mark = el("button", { className: "secondary", onclick: () => {
    if (!marked.delete(current)) marked.add(current);
    paint();
  } }, "Mark for review");

  const submit = guard(async () => {
    const responses = Object.fromEntries(test.questions.map((q, i) => [q.id, readers[i]()]));
    button.disabled = yes.disabled = true;
    try { showResult(await api(`tests/${test.attempt_id}/submit`, { responses })); }
    finally { button.disabled = yes.disabled = false; }
  });
  const yes = el("button", { onclick: submit }, "Yes, submit");
  const confirmBox = el("div", { className: "row", hidden: true }, el("span", {}, "Submit the test now?"), yes,
    el("button", { className: "secondary", onclick: () => (confirmBox.hidden = true) }, "Keep working"));
  const button = el("button", { onclick: () => (confirmBox.hidden = false) }, "Submit test");
  const clock = el("div", { className: "timer" });

  show(clock, el("div", { className: "exam" },
    el("div", {}, ...cards, el("div", { className: "row" }, previous, mark,
      el("button", { className: "secondary", onclick: clear }, "Clear answer"), next)),
    el("aside", { className: "card stack" }, el("div", { className: "palette" }, ...keys), summary,
      el("p", { className: "muted" }, "Green: answered. Red: seen, not answered. Purple ring: marked."),
      button, confirmBox)));
  go(0);

  const end = Date.now() + test.duration * 1000;
  const tick = () => {
    const left = Math.max(0, Math.round((end - Date.now()) / 1000));
    clock.textContent = `Time left ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
    clock.classList.toggle("bad", left <= 60);
    if (left === 0) { clearInterval(timerId); submit(); }
  };
  timerId = setInterval(tick, 1000);
  tick();
}

function describe(q, value) {
  if (value === null || (Array.isArray(value) && !value.length)) return "Not answered";
  if (q.type === "NAT") {
    if (!Array.isArray(value)) return String(value);
    return value[0] === value[1] ? String(value[0]) : `${value[0]} to ${value[1]}`;
  }
  return [].concat(value).map((i) => q.options[i]).join(", ");
}

function showResult(result) {
  show(
    el("section", { className: "card" }, el("h2", {}, `Score: ${result.score} / ${result.max_score}`),
      ...(result.late ? [el("p", { className: "bad" }, "Submitted after the time limit, so answers were not counted.")] : []),
      el("button", { onclick: guard(showDashboard) }, "Back to dashboard")),
    ...result.review.map((q) => el("section", { className: "card" },
      el("p", {}, q.text),
      el("div", { className: q.correct ? "good" : "bad" },
        `${q.correct ? "Correct" : "Not correct"} (${q.score} marks)`),
      el("div", {}, "Your answer: " + describe(q, q.response)),
      el("div", {}, "Correct answer: " + describe(q, q.answer)),
      el("p", { className: "muted" }, q.explanation))));
}

logoutButton.onclick = guard(async () => { await api("logout", {}); showLogin(); });
guard(showDashboard)().then(() => { message.textContent = ""; });
