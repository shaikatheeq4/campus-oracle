const form = document.querySelector("#paper-search");
const rows = document.querySelector("#paper-results");
const heading = document.querySelector("#paper-results-title");
const message = document.querySelector("#paper-message");
const count = document.querySelector("#paper-count");
const pagination = document.querySelector("#paper-pagination");
const previous = document.querySelector("#previous-papers");
const next = document.querySelector("#next-papers");
const retry = document.querySelector("#retry-papers");
const viewer = document.querySelector("#paper-viewer");
const frame = document.querySelector("#viewer-frame");
const viewerOpen = document.querySelector("#viewer-open");
const pageSize = 12;
let currentPage = 1;
let filters = new URLSearchParams({ university: form.elements.university.value });
let controller;
let visiblePapers = [];
const suggestions = document.querySelector("#paper-suggestions");
const requestPaper = document.querySelector("#request-paper");
const requestStatus = document.querySelector("#paper-request-status");
const uploadDialog = document.querySelector("#paper-upload");
const analysisDialog = document.querySelector("#paper-analysis");
const directoryBranch = document.querySelector("#directory-branch");
const directoryRegulation = document.querySelector("#directory-regulation");
const directorySemester = document.querySelector("#directory-semester");
const directoryStatus = document.querySelector("#directory-status");
const directoryCourses = document.querySelector("#directory-courses");
const paperTabs = [...document.querySelectorAll(".paper-tabs [role=tab]")];
let directoryRequest;
let coursesByBranch = [];
let selectedPaper;

function selectPaperTab(selected, focus = false) {
  for (const tab of paperTabs) {
    const active = tab === selected;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    document.getElementById(tab.getAttribute("aria-controls")).hidden = !active;
  }
  document.querySelector("#paper-results-panel").hidden = selected !== paperTabs[0];
  if (focus) selected.focus();
}

for (const tab of paperTabs) {
  tab.addEventListener("click", () => selectPaperTab(tab));
  tab.addEventListener("keydown", (event) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const index = event.key === "Home" ? 0 : event.key === "End" ? 1 : 1 - paperTabs.indexOf(tab);
    selectPaperTab(paperTabs[index], true);
  });
}

function node(tag, text, className) {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function action(label, url) {
  const link = node("a", label, "paper-button");
  const target = new URL(url, location.href);
  if (["https:", "http:"].includes(target.protocol)) link.href = target.href;
  return link;
}

function sessionLabel(paper) {
  if (paper.exam_session) return paper.exam_session;
  if (!paper.exam_year) return "Exam date unavailable";
  if (!paper.exam_month) return String(paper.exam_year);
  return new Intl.DateTimeFormat("en-IN", { month: "long", year: "numeric", timeZone: "UTC" })
    .format(new Date(Date.UTC(paper.exam_year, paper.exam_month - 1)));
}

function originalPaperUrl(source) {
  const url = new URL(source.original_url);
  if (source.source_page) url.hash = "page=" + source.source_page;
  return url.href;
}

function contextLabel(paper) {
  const atAnnamacharya = paper.university_code === "AU" || /^Annamacharya University\b/i.test(paper.university);
  return atAnnamacharya ? "" : "Reference paper · different university";
}

function showPdf(paper) {
  document.querySelector("#viewer-title").textContent = paper.subject;
  frame.src = paper.pdf_url;
  viewerOpen.href = paper.pdf_url;
  viewer.showModal();
}

function renderPapers() {
  rows.replaceChildren();
  for (const paper of visiblePapers) {
    const card = node("li", "", "paper-card");
    const offerings = paper.offerings.map((entry) => [
      entry.branch_code, entry.semester ? "Sem " + entry.semester : "",
    ].filter(Boolean).join(" · ")).filter(Boolean);
    const cardTop = node("div", "", "paper-card-top");
    const code = [paper.subject_code, [...new Set(offerings)].join(" / ")].filter(Boolean).join(" · ");
    if (code) cardTop.append(node("p", code, "paper-code"));
    const solutions = paper.solved ? "Solved" : paper.solved === false ? "Unsolved" : "Question paper";
    cardTop.append(node("span", solutions, paper.solved ? "paper-badge solved" : "paper-badge"));
    card.append(cardTop, node("h3", paper.subject));
    const context = contextLabel(paper);
    if (context) card.append(node("p", context, "paper-context"));
    const examType = { regular: "Regular", supplementary: "Supplementary" }[paper.exam_type];
    card.append(node("p", [paper.regulation, sessionLabel(paper), examType, paper.degree].filter(Boolean).join(" · ")));
    const source = paper.sources.find((entry) => entry.original_url);
    const primarySource = source || paper.sources[0];
    const provenance = [primarySource?.name,
      primarySource?.source_page && (primarySource.kind === "third_party" ? "Packet page " : "PDF page ")
        + primarySource.source_page].filter(Boolean);
    const attribution = paper.verification_status === "community"
      ? "Community upload · Details supplied by uploader" : provenance.join(" · ") || paper.university;
    card.append(node("p", attribution, "paper-provenance"));

    const actions = node("div", "", "paper-actions");
    if (paper.pdf_url) {
      const view = node("button", "View PDF", "paper-button primary");
      view.type = "button";
      view.addEventListener("click", () => showPdf(paper));
      actions.append(view);
    }
    if (paper.download_url) actions.append(action("Download PDF", paper.download_url));
    if (source) {
      const original = action(source.kind === "third_party" ? "Open archive ↗" : "Open original ↗", originalPaperUrl(source));
      original.target = "_blank";
      original.rel = "noopener";
      actions.append(original);
    }
    if (!actions.children.length) card.append(node("p", "PDF access is currently unavailable."));
    if (paper.analysis_available) {
      const analysis = node("button", "Analyze with Oracle", "paper-button");
      analysis.type = "button";
      analysis.addEventListener("click", () => openAnalysis(paper));
      actions.append(analysis);
    }
    card.append(actions);
    rows.append(card);
  }
}

async function jsonRequest(url, options) {
  const response = await fetch(url, options);
  const value = await response.json();
  if (!response.ok) throw new Error(typeof value.detail === "string" ? value.detail : "The request could not be completed.");
  return value;
}

async function showDiscovery() {
  controller?.abort();
  const request = new AbortController();
  controller = request;
  heading.textContent = "Exam papers";
  message.textContent = "Loading papers…";
  message.hidden = false;
  count.textContent = "";
  requestPaper.hidden = true;
  requestStatus.textContent = "";
  pagination.hidden = true;
  retry.hidden = true;
  visiblePapers = [];
  renderPapers();
  suggestions.replaceChildren();
  try {
    const result = await jsonRequest("/api/pyq/discover", { signal: request.signal });
    if (request.signal.aborted) return;
    visiblePapers = result.papers;
    if (visiblePapers.length) {
      heading.textContent = "Recently added papers";
      renderPapers();
      message.hidden = true;
      return;
    }
    message.textContent = result.subjects.length
      ? "Explore subjects found in official archives. You can also publish a paper you have permission to share."
      : "No papers are published yet. Upload a paper you have permission to share.";
    for (const subject of result.subjects) {
      const button = node("button", subject.name + " · " + subject.discovered + " archive links", "paper-button");
      button.type = "button";
      button.addEventListener("click", () => {
        form.elements.q.value = subject.name;
        form.elements.university.value = "";
        form.requestSubmit();
      });
      suggestions.append(button);
    }
  } catch {
    if (request.signal.aborted) return;
    message.textContent = "The paper catalog couldn’t be loaded. Try again.";
    retry.hidden = false;
    retry.onclick = showDiscovery;
  }
}

async function loadFilterOptions() {
  const warning = document.querySelector("#filter-warning");
  try {
    const response = await fetch("/api/pyq/papers/filters");
    if (!response.ok) throw new Error();
    const groups = await response.json();
    for (const [field, options] of Object.entries(groups)) {
      const select = form.elements.namedItem(field);
      if (!select) continue;
      const selection = select.value;
      const isUniversity = field === "university";
      select.length = isUniversity ? 2 : 1;
      for (const { label, value } of options) {
        if (!isUniversity || value !== "AU") select.add(new Option(label, value));
      }
      select.value = selection;
    }
    for (const field of ["university", "branch"]) {
      const select = uploadForm.elements[field];
      const selection = select.value;
      select.length = 1;
      for (const { label, value } of groups[field] || []) {
        if (field !== "university" || value !== "AU") select.add(new Option(label, value));
      }
      select.value = selection;
    }
    const currentBranch = directoryBranch.value;
    directoryBranch.length = 1;
    for (const { label, value } of groups.branch || []) directoryBranch.add(new Option(label, value));
    directoryBranch.value = currentBranch;
    warning.hidden = true;
  } catch {
    warning.hidden = false;
  }
}

function renderDirectory() {
  const matches = coursesByBranch.filter(course =>
    (!directoryRegulation.value || course.regulation === directoryRegulation.value)
    && (!directorySemester.value || course.semester === Number(directorySemester.value)));
  directoryCourses.replaceChildren();
  directoryStatus.textContent = matches.length
    ? matches.length + (matches.length === 1 ? " subject offering" : " subject offerings")
    : "No published course tables match this selection.";
  for (const course of matches) {
    const row = node("li");
    const summary = node("div");
    summary.append(node("strong", course.name), node("p", [
      course.code, course.regulation, "Semester " + course.semester,
    ].join(" · ")));
    if (!course.paper_count) summary.append(node("p", "No paper on file"));
    const actions = node("div", "", "paper-actions");
    const syllabus = action("Syllabus · PDF p. " + course.source_page, course.source_url + "#page=" + course.source_page);
    syllabus.target = "_blank";
    syllabus.rel = "noopener";
    actions.append(syllabus);
    if (course.paper_count) {
      const button = node("button", course.paper_count + (course.paper_count === 1 ? " paper" : " papers"), "paper-button");
      button.type = "button";
      button.addEventListener("click", () => {
        selectPaperTab(paperTabs[0]);
        form.reset();
        for (const [key, value] of Object.entries({
          q: course.code, university: "AU", regulation: course.regulation, branch: course.branch,
          semester: String(course.semester),
        })) form.elements.namedItem(key).value = value;
        filters = new URLSearchParams(new FormData(form));
        for (const [key, value] of [...filters]) if (!value) filters.delete(key);
        searchPapers(1, true);
        heading.scrollIntoView({ block: "start" });
      });
      actions.append(button);
    }
    row.append(summary, actions);
    directoryCourses.append(row);
  }
}

directoryBranch.addEventListener("change", async () => {
  directoryRequest?.abort();
  coursesByBranch = [];
  directoryCourses.replaceChildren();
  directoryRegulation.length = directorySemester.length = 1;
  directoryRegulation.value = directorySemester.value = "";
  directoryRegulation.disabled = directorySemester.disabled = true;
  if (!directoryBranch.value) {
    directoryStatus.textContent = "Choose a branch to see its published subjects.";
    return;
  }
  const request = new AbortController();
  directoryRequest = request;
  directoryStatus.textContent = "Loading subjects…";
  try {
    const entries = await jsonRequest("/api/pyq/curriculum?branch=" + encodeURIComponent(directoryBranch.value),
                                      { signal: request.signal });
    if (request.signal.aborted) return;
    coursesByBranch = entries;
    for (const regulation of [...new Set(entries.map(course => course.regulation))].sort()) {
      directoryRegulation.add(new Option(regulation, regulation));
    }
    directoryRegulation.disabled = entries.length === 0;
    updateDirectorySemesters();
  } catch {
    if (!request.signal.aborted) directoryStatus.textContent = "The subject directory is unavailable. Try again.";
  }
});

function updateDirectorySemesters() {
  const selected = directorySemester.value;
  const terms = new Set(coursesByBranch.filter(course => !directoryRegulation.value || course.regulation === directoryRegulation.value)
    .map(course => course.semester));
  directorySemester.length = 1;
  for (const semester of [...terms].sort((a, b) => a - b)) directorySemester.add(new Option("Semester " + semester, semester));
  directorySemester.value = terms.has(Number(selected)) ? selected : "";
  directorySemester.disabled = terms.size === 0;
  renderDirectory();
}

directoryRegulation.addEventListener("change", updateDirectorySemesters);
directorySemester.addEventListener("change", renderDirectory);

async function showPracticeReferences(request) {
  const query = filters.get("q");
  const university = filters.get("university");
  if (!query || !university) return;
  const params = new URLSearchParams({ q: query, university });
  if (filters.has("regulation")) params.set("regulation", filters.get("regulation"));
  try {
    const papers = await jsonRequest("/api/pyq/references?" + params, { signal: request.signal });
    if (request.signal.aborted || !papers.length) return;
    heading.textContent = "Related practice papers";
    message.textContent = "No papers match your filters. These papers are from another university with overlapping syllabus topics. Their regulation and exam details may differ.";
    visiblePapers = papers;
    renderPapers();
  } catch { /* The search result and request action remain available. */ }
}

async function searchPapers(page = 1, moveFocus = false) {
  controller?.abort();
  const request = new AbortController();
  controller = request;
  const params = new URLSearchParams(filters);
  params.set("page", page);
  params.set("page_size", pageSize);
  heading.textContent = "Exam papers";
  suggestions.replaceChildren();
  requestPaper.hidden = true;
  requestStatus.textContent = "";
  message.textContent = "Loading papers…";
  message.hidden = false;
  count.textContent = "";
  rows.replaceChildren();
  visiblePapers = [];
  pagination.hidden = true;
  retry.hidden = true;
  try {
    const response = await fetch("/api/pyq/papers?" + params, { signal: request.signal });
    if (!response.ok) throw new Error();
    const result = await response.json();
    if (request.signal.aborted) return;
    currentPage = result.page;
    visiblePapers = result.items;
    renderPapers();
    const lastPage = Math.min(10_000, Math.ceil(result.total / pageSize));
    count.textContent = result.total ? result.total + (result.total === 1 ? " paper" : " papers") : "";
    pagination.hidden = lastPage <= 1;
    document.querySelector("#paper-page").textContent = "Page " + currentPage + " of " + lastPage;
    previous.disabled = currentPage <= 1;
    next.disabled = currentPage >= lastPage;
    message.hidden = result.items.length > 0;
    if (!message.hidden) {
      const narrowed = [...filters.keys()].some((key) => key !== "sort");
      message.textContent = narrowed
        ? "No papers match these filters."
        : "No papers are published yet.";
      requestPaper.hidden = !filters.get("q");
      requestPaper.disabled = false;
      if (page === 1 && !result.total) await showPracticeReferences(request);
    }
    if (moveFocus && !request.signal.aborted) heading.focus();
  } catch {
    if (request.signal.aborted) return;
    message.textContent = "The paper catalog couldn’t be loaded. Try again.";
    retry.hidden = false;
    retry.onclick = () => {
      loadFilterOptions();
      searchPapers(page, moveFocus);
    };
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  filters = new URLSearchParams();
  for (const [name, value] of new FormData(form)) {
    if (value.trim()) filters.set(name, value.trim());
  }
  searchPapers();
});
document.querySelector("#clear-papers").addEventListener("click", () => {
  form.reset();
  showDiscovery();
});
previous.addEventListener("click", () => searchPapers(currentPage - 1, true));
next.addEventListener("click", () => searchPapers(currentPage + 1, true));
viewer.addEventListener("close", () => {
  frame.removeAttribute("src");
  viewerOpen.removeAttribute("href");
});
if (window.matchMedia("(max-width: 36rem)").matches) {
}
let suggestionTimer;
let suggestionRequest;
form.elements.q.addEventListener("input", () => {
  clearTimeout(suggestionTimer);
  suggestionRequest?.abort();
  const query = form.elements.q.value.trim();
  const list = document.querySelector("#paper-subjects");
  list.replaceChildren();
  if (query.length < 2) return;
  suggestionTimer = setTimeout(async () => {
    suggestionRequest = new AbortController();
    try {
      const matches = await jsonRequest("/api/pyq/subjects?q=" + encodeURIComponent(query), { signal: suggestionRequest.signal });
      if (form.elements.q.value.trim() !== query) return;
      for (const match of matches) {
        const option = node("option");
        option.value = match.code || match.name;
        if (match.code) option.label = match.name;
        list.append(option);
      }
    } catch { /* Search remains available without suggestions. */ }
  }, 180);
});

requestPaper.addEventListener("click", async () => {
  requestPaper.disabled = true;
  const request = { subject: filters.get("q"), university: filters.get("university"),
                    exam_year: filters.has("exam_year") ? Number(filters.get("exam_year")) : null };
  try {
    await jsonRequest("/api/pyq/requests", { method: "POST", headers: { "Content-Type": "application/json" },
                                             body: JSON.stringify(request) });
    requestStatus.textContent = "Paper request received.";
  } catch (error) {
    requestStatus.textContent = error.message;
    requestPaper.disabled = false;
  }
});

const uploadForm = document.querySelector("#paper-upload-form");
document.querySelector("#open-paper-upload")?.addEventListener("click", () => uploadDialog.showModal());
uploadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  const status = document.querySelector("#paper-upload-status");
  const data = new FormData(uploadForm);
  const file = data.get("pdf");
  const tags = new URLSearchParams();
  for (const [name, value] of data) {
    if (name !== "pdf" && value.trim()) tags.set(name, value.trim());
  }
  button.disabled = true;
  status.textContent = "Validating and publishing the PDF…";
  try {
    const result = await jsonRequest("/api/pyq/submissions?" + tags, { method: "POST",
      headers: { "Content-Type": "application/pdf" }, body: file });
    status.replaceChildren("Paper published. ", action("Open PDF", "/api/pyq/papers/" + result.paper_id + "/pdf"));
    uploadForm.reset();
    await loadFilterOptions();
    showDiscovery();
  } catch (error) { status.textContent = error.message; }
  finally { button.disabled = false; }
});

async function openAnalysis(paper) {
  selectedPaper = paper;
  document.querySelector("#paper-analysis-title").textContent = paper.subject;
  const stats = document.querySelector("#paper-frequency");
  stats.textContent = "Checking repeated questions…";
  document.querySelector("#paper-analysis-answer").replaceChildren();
  document.querySelector("#paper-analysis-form").reset();
  analysisDialog.showModal();
  try {
    const data = await jsonRequest("/api/pyq/papers/" + paper.id + "/frequency");
    if (selectedPaper !== paper) return;
    stats.replaceChildren();
    stats.append(node("p", data.paper_count < 2 ? "There aren’t enough searchable papers to show repetition yet."
      : data.paper_count + " searchable papers · " + data.from_year + "–" + data.to_year));
    if (data.topics?.length && data.paper_count > 0) {
      stats.append(node("h3", "Verified syllabus topics"));
      for (const topic of data.topics) {
        const label = node("p", topic.label + " · Unit " + topic.unit + " · " + topic.count + "/" + data.paper_count + " papers");
        const bar = node("progress");
        bar.max = data.paper_count;
        bar.value = topic.count;
        bar.setAttribute("aria-label", label.textContent);
        const syllabus = new URL(topic.syllabus_url);
        syllabus.hash = "page=" + topic.syllabus_page;
        const source = action("Syllabus PDF page " + topic.syllabus_page, syllabus.href);
        source.target = "_blank";
        source.rel = "noopener";
        stats.append(label, bar, source);
        if (topic.citations.length) stats.append(node("p", topic.citations.map(c => c.exam_year + " p. " + c.page).join(", ")));
      }
    }
    for (const entry of data.units || []) {
      const tag = node("span", "Printed Unit " + entry.unit + " · " + entry.count + "/" + data.paper_count + " papers", "paper-badge");
      stats.append(tag);
    }
    if (data.repeated.length) {
      const repeated = node("details");
      repeated.append(node("summary", "Exact repeated questions"));
      const list = node("ul");
      for (const row of data.repeated) list.append(node("li", row.question + " · " + row.count + "/" + data.paper_count
        + " papers (" + row.citations.map(c => c.exam_year + " p. " + c.page).join(", ") + ")"));
      repeated.append(list);
      stats.append(repeated);
    } else if (data.paper_count >= 2) {
      stats.append(node("p", "No exact repeats were found in the extracted numbered questions."));
    }
  } catch {
    if (selectedPaper === paper) stats.textContent = "Question frequencies are currently unavailable.";
  }
}

document.querySelector("#paper-analysis-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const paper = selectedPaper;
  const answer = document.querySelector("#paper-analysis-answer");
  const button = event.submitter;
  button.disabled = true;
  answer.textContent = "Checking the paper…";
  try {
    const reply = await jsonRequest("/api/pyq/papers/" + paper.id + "/analyze", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: event.currentTarget.elements.question.value,
                             scope: event.currentTarget.elements.scope.value }) });
    if (selectedPaper !== paper) return;
    answer.replaceChildren();
    if (reply.message) answer.append(node("p", reply.message));
    for (const claim of reply.claims) {
      answer.append(node("p", claim.text));
      for (const cite of claim.citations) {
        const source = reply.sources?.[cite.source_filename];
        const url = source ? source.pdf_url : paper.pdf_url;
        const label = [source?.exam_year ?? reply.exam_year, "PDF page " + cite.page_number].filter(Boolean).join(" · ");
        const citation = url ? action(label, url + "#page=" + cite.page_number) : node("p", label);
        if (url) { citation.target = "_blank"; citation.rel = "noopener"; }
        answer.append(citation);
        if (source?.ocr_pages?.includes(cite.page_number)) answer.append(node("small", "OCR transcription"));
        answer.append(node("blockquote", cite.quote));
      }
    }
  } catch (error) {
    if (selectedPaper === paper) answer.textContent = error.message;
  } finally { button.disabled = false; }
});

loadFilterOptions();
showDiscovery();
