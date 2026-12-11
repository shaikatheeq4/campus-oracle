const get = (id) => document.getElementById(id);
const base = "/api/pyq/admin";
const text = (name, value) => {
  const element = document.createElement(name);
  element.textContent = value;
  return element;
};
let token = "";
let activeReview;
let selectedPaper;
let subjects = new Map();
const reviewForm = get("review-form");

async function api(path, options = {}, raw = false) {
  const headers = new Headers(options.headers);
  headers.set("Authorization", "Bearer " + token);
  const response = await fetch(base + path, { ...options, headers, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = body.detail;
    throw new Error(typeof detail === "string" ? detail
      : Array.isArray(detail) ? detail.map(entry => entry.msg).join(" ")
      : detail?.message || "Request failed (" + response.status + ").");
  }
  return raw ? response.blob() : response.status === 204 ? null : response.json();
}

function json(method, data) {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) };
}

function button(label, handler) {
  const item = text("button", label);
  item.type = "button";
  item.addEventListener("click", async () => {
    item.disabled = true;
    try { await handler(); } catch (error) { get("admin-status").textContent = error.message; }
    finally { item.disabled = false; }
  });
  return item;
}

function formAction(id, handler, statusId = "admin-status") {
  get(id).addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = event.submitter;
    const form = event.currentTarget;
    if (submit) submit.disabled = true;
    get(statusId).textContent = "Working…";
    try { get(statusId).textContent = await handler(form); }
    catch (error) { get(statusId).textContent = error.message; }
    finally { if (submit) submit.disabled = false; }
  });
}

function listing(id, records, empty, render) {
  get(id).replaceChildren(...(records.length ? records.map(render) : [text("li", empty)]));
}

function record(label, ...actions) {
  const item = text("li", label);
  if (actions.length) {
    const area = document.createElement("div");
    area.append(...actions);
    item.append(area);
  }
  return item;
}

function selectArchivePaper(item) {
  activeReview = item.id;
  reviewForm.reset();
  const metadata = item.metadata;
  const fill = { ...metadata, university: metadata.university || "JNTUH",
    university_code: "JNTUH", branch_code: metadata.branch || "",
    branch: metadata.branch === "CSE" ? "Computer Science and Engineering" : metadata.branch || "",
    semester: metadata.term === "I-I" ? 1 : "", original_url: item.original_url || "" };
  for (const [field, value] of Object.entries(fill)) {
    const control = reviewForm.elements.namedItem(field);
    if (control && value != null) control.value = value;
  }
  get("review-status").textContent = "";
  get("review-kind").textContent = "Confirm the details against the official PDF before publishing its link.";
  get("review-dialog").showModal();
}

async function queues() {
  const [archive, requests, runs, entries, mappings] = await Promise.all([
    api("/sources/jntuh/candidates"), api("/requests"), api("/sources/jntuh/runs"),
    api("/subjects"), api("/subject-mappings"),
  ]);
  if (!token) return;
  listing("archive-papers", archive, "No discovered papers.", (item) => {
    const link = Object.assign(text("a", "Open official PDF ↗"), { href: item.original_url, target: "_blank", rel: "noopener" });
    const actions = item.paper_id ? [link] : [link, button("Verify link", () => selectArchivePaper(item))];
    return record([item.metadata.subject, item.metadata.exam_session, item.paper_id && "Published as paper " + item.paper_id]
      .filter(Boolean).join(" · "), ...actions);
  });
  listing("student-requests", requests, "No student requests.", item =>
    record([item.subject, item.university, item.exam_year || "", item.requested_at].filter(Boolean).join(" · ")));
  listing("archive-runs", runs, "No sync runs yet.", item => record(
    "Run " + item.id + " · " + item.status + " · " + item.started_at,
    button("View log", async () => {
      const run = await api("/sources/jntuh/runs/" + item.id);
      const lines = run.events.map(event => [event.outcome, event.stage, event.detail, event.original_url].filter(Boolean).join(" · "));
      get("run-details").textContent = lines.join("\n") || "No events reported.";
      get("run-details").hidden = false;
    }),
  ));
  subjects = new Map(entries.map(item => [item.id, [item.university, item.regulation, item.name].filter(Boolean).join(" · ")]));
  for (const name of ["left_subject_id", "right_subject_id"]) {
    const select = get("map-subjects").elements[name];
    const current = select.value;
    select.replaceChildren(new Option("Choose a subject", ""), ...[...subjects].map(([id, name]) => new Option(name, id)));
    select.value = subjects.has(Number(current)) ? current : "";
  }
  listing("subject-mappings", mappings, "No mappings reviewed.", item => record(
    [subjects.get(item.left_subject_id), subjects.get(item.right_subject_id), item.relationship, item.verification_status,
      item.evidence_notes].filter(Boolean).join(" · "),
  ));
}

formAction("admin-connect", async (form) => {
  token = form.elements.token.value;
  form.reset();
  try { await queues(); }
  catch (error) { token = ""; throw error; }
  get("admin-workspace").hidden = false;
  form.hidden = true;
  return "Workspace unlocked.";
}, "connection-status");

get("admin-lock").addEventListener("click", () => location.reload());

formAction("admin-sync", async (form) => {
  const run = await api("/sources/jntuh/sync", json("POST", Object.fromEntries(new FormData(form))));
  await queues();
  return "Sync " + run.status + " · " + run.new_links + " new links · " + run.failed + " failures.";
});

const numeric = new Set(["exam_year", "semester", "maximum_marks", "duration_minutes"]);
function metadata(form, includeNull = false) {
  const values = {};
  for (const [key, value] of new FormData(form)) {
    if (!value && !includeNull) continue;
    values[key] = !value ? null : numeric.has(key) ? Number(value)
      : key === "solved" ? value === "true" : value.trim();
  }
  return values;
}

formAction("review-form", async (form) => {
  const data = metadata(form);
  const { branch, branch_code: branchCode, semester, ...review } = data;
  if (Boolean(branch) !== Boolean(branchCode) || (semester && !branch)) throw new Error("Enter both the branch name and branch code.");
  if (branch) review.offerings = [{ branch, branch_code: branchCode, semester, academic_year: semester ? Math.ceil(semester / 2) : undefined }];
  const result = await api("/sources/candidates/" + activeReview + "/publish", json("POST", review));
  get("review-dialog").close();
  await queues();
  get("admin-status").textContent = "Verified as catalog paper " + result.paper_id + ".";
  return "";
}, "review-status");

formAction("load-paper", async (form) => {
  const response = await fetch("/api/pyq/papers/" + encodeURIComponent(form.elements.id.value), { cache: "no-store" });
  if (!response.ok) throw new Error("Verified paper not found.");
  selectedPaper = await response.json();
  const editor = get("correct-paper");
  for (const input of editor.elements) if (input.name) input.value = selectedPaper[input.name] ?? "";
  get("correction-title").textContent = selectedPaper.subject + " · Paper " + selectedPaper.id;
  get("ocr-paper").disabled = !selectedPaper.analysis_available;
  get("ocr-page").value = "";
  get("ocr-result").textContent = "";
  get("ocr-review").hidden = !selectedPaper.analysis_available;
  get("question-review-status").textContent = "";
  get("extracted-questions").replaceChildren();
  editor.hidden = false;
  return "Paper loaded.";
});

formAction("correct-paper", async (form) => {
  await api("/papers/" + selectedPaper.id, json("PATCH", metadata(form, true)));
  return "Paper metadata updated.";
});

get("ocr-paper").addEventListener("click", async (event) => {
  const status = get("ocr-result");
  const control = event.currentTarget;
  control.disabled = true;
  const paperId = selectedPaper.id;
  status.textContent = "Reading scanned pages…";
  try {
    const pageInput = get("ocr-page");
    if (!pageInput.reportValidity()) return;
    const query = pageInput.value ? "?pages=" + encodeURIComponent(pageInput.value) : "";
    const report = await api("/papers/" + paperId + "/ocr" + query, { method: "POST" });
    if (selectedPaper.id !== paperId) return;
    get("extracted-questions").replaceChildren();
    get("question-review-status").textContent = "";
    status.textContent = (report.ocr_pages.length ? "OCR pages " + report.ocr_pages.join(", ") + ". " : "")
      + report.question_count + " extracted questions. " + report.remaining.length + " textless pages remain."
      + (report.unattempted.length ? " " + report.unattempted.length + " have not been tried." : "")
      + (report.errors.length ? " " + report.errors.map(e => "PDF page " + e.page + ": " + e.error).join(" ") : "");
  } catch (error) { if (selectedPaper.id === paperId) status.textContent = error.message; }
  finally { control.disabled = !selectedPaper.analysis_available; }
});

get("review-questions").addEventListener("click", async (event) => {
  const paper = selectedPaper;
  const control = event.currentTarget;
  const status = get("question-review-status");
  const list = get("extracted-questions");
  control.disabled = true;
  status.textContent = "Loading extracted questions…";
  try {
    const response = await fetch("/api/pyq/papers/" + paper.id + "/questions", { cache: "no-store" });
    if (!response.ok) throw new Error("The extracted questions could not be loaded.");
    const questions = await response.json();
    if (selectedPaper !== paper) return;
    list.replaceChildren(...questions.map(question => {
      const entry = document.createElement("li");
      const pages = question.page_start === question.page_end ? "PDF page " + question.page_start
        : "PDF pages " + question.page_start + "–" + question.page_end;
      const details = [pages];
      if (question.marks != null) details.push(question.marks + " marks");
      if (question.unit_number != null) details.push("Unit " + question.unit_number);
      if (paper.pdf_url) {
        const link = text("a", details.join(" · "));
        link.href = paper.pdf_url + "#page=" + question.page_start;
        link.target = "_blank";
        link.rel = "noopener";
        entry.append(link);
      } else {
        entry.append(text("strong", details.join(" · ")));
      }
      entry.append(text("p", question.question_number + ". " + question.text));
      return entry;
    }));
    status.textContent = questions.length ? questions.length + " extracted questions."
      : "No numbered questions were extracted. Check the original PDF.";
  } catch (error) {
    if (selectedPaper === paper) status.textContent = error.message;
  } finally {
    control.disabled = false;
  }
});

formAction("map-subjects", async (form) => {
  const data = Object.fromEntries(new FormData(form));
  for (const key of ["left_subject_id", "right_subject_id", "confidence"]) data[key] = Number(data[key]);
  await api("/subject-mappings", json("PUT", data));
  await queues();
  return "Subject mapping saved.";
});
