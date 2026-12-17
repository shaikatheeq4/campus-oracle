const form = document.querySelector("#ask-form");
const questionInput = document.querySelector("#question");
const clearButton = document.querySelector("#clear-question");
const submitButton = document.querySelector("#submit");
const submitLabel = document.querySelector("#submit-label");
const scopeField = document.querySelector("#scope-field");
const scopeToggle = document.querySelector("#scope-toggle");
const scopeValue = document.querySelector("#scope-value");
const scopePanel = document.querySelector("#scope-panel");
const scopeOptions = document.querySelector("#scope-options");
const exampleButtons = document.querySelectorAll(".example");
const activeSummary = document.querySelector("#active-summary");
const formFeedback = document.querySelector("#form-feedback");
const result = document.querySelector("#result");
const resultTitle = document.querySelector("#result-title");
const statusMessage = document.querySelector("#status");
const claims = document.querySelector("#claims");
const loader = document.querySelector("#search-loader");
const browseButton = document.querySelector("#browse-sources");
const sourceDialog = document.querySelector("#source-dialog");
const documentList = document.querySelector("#document-list");
const sourceFilter = document.querySelector("#source-filter");
const libraryEmpty = document.querySelector("#library-empty");

const sources = new Map();
let selectedSource = null;
if (/Mac/i.test(navigator.platform)) {
  document.querySelector("#shortcut-key").textContent = "Cmd";
}

function updateClearButton() {
  clearButton.hidden = questionInput.value.length === 0;
}

function setLoading(loading) {
  form.setAttribute("aria-busy", String(loading));
  submitButton.disabled = loading || sources.size === 0;
  scopeToggle.disabled = loading;
  if (loading) {
    closeScopePanel();
  }
  browseButton.disabled = loading || sources.size === 0;
  clearButton.disabled = loading;
  questionInput.readOnly = loading;
  for (const button of exampleButtons) {
    button.disabled = loading;
  }
  submitLabel.textContent = loading ? "Searching…" : "Ask question";
}

function clearValidation() {
  questionInput.removeAttribute("aria-invalid");
  formFeedback.hidden = true;
  formFeedback.textContent = "";
}

function resetResult() {
  result.hidden = true;
  statusMessage.textContent = "";
  claims.replaceChildren();
}

function closeScopePanel() {
  scopePanel.hidden = true;
  scopeToggle.setAttribute("aria-expanded", "false");
}

function selectScope(source) {
  selectedSource = source;
  scopeValue.textContent = source?.title || "All sources";
  scopeToggle.title = scopeValue.textContent;
  for (const option of scopeOptions.children) {
    option.setAttribute("aria-pressed", String(option.dataset.source === (source?.source_filename || "")));
  }
  closeScopePanel();
  resetResult();
}

function addScopeOption(label, source = null) {
  const option = document.createElement("button");
  option.type = "button";
  option.className = "scope-option";
  option.dataset.source = source?.source_filename || "";
  option.setAttribute("aria-pressed", String(!source));
  option.textContent = label;
  option.addEventListener("click", () => {
    selectScope(source);
    scopeToggle.focus();
  });
  scopeOptions.append(option);
}

function addSourceRow(source) {
  const item = document.createElement("li");
  const info = document.createElement("div");
  info.className = "document-info";
  const title = document.createElement(source.pdf_url ? "a" : "span");
  title.className = "document-title";
  title.textContent = source.title;
  const website = source.source_format === "web";
  if (source.pdf_url) {
    title.href = source.pdf_url;
    title.target = "_blank";
    title.rel = "noopener";
    const arrow = document.createElement("span");
    arrow.setAttribute("aria-hidden", "true");
    arrow.textContent = " ↗";
    title.append(arrow);
  }
  const details = document.createElement("small");
  const format = website ? "Webpage" : `PDF · ${source.page_count} ${source.page_count === 1 ? "page" : "pages"}`;
  details.textContent = format + (source.regulation ? " · " + source.regulation : "");
  info.append(title, details);

  const use = document.createElement("button");
  use.type = "button";
  use.className = "document-use";
  use.textContent = "Search only";
  use.setAttribute("aria-label", "Search only " + source.title);
  use.addEventListener("click", () => {
    selectScope(source);
    sourceDialog.close();
    questionInput.focus();
  });
  item.dataset.terms = [source.title, source.regulation, format].join(" ").toLowerCase();
  item.append(info, use);
  documentList.append(item);
}

function filterSourceLibrary() {
  const terms = sourceFilter.value.trim().toLowerCase().split(/\s+/);
  let matches = 0;
  for (const item of documentList.children) {
    item.hidden = !terms.every((term) => item.dataset.terms.includes(term));
    matches += Number(!item.hidden);
  }
  libraryEmpty.textContent = matches ? "" : "No sources match. Try a course name or regulation.";
}

function showResult(kind, title, message = "") {
  result.dataset.kind = kind;
  resultTitle.textContent = title;
  statusMessage.textContent = message;
  statusMessage.hidden = !message;
  loader.hidden = kind !== "loading";
  result.hidden = false;
}

function createSourceLink(citation) {
  const source = sources.get(citation.source_filename);
  const website = source?.source_format === "web";
  const link = document.createElement(source?.pdf_url ? "a" : "span");
  link.className = "citation";
  link.title = citation.source_filename;
  link.textContent = (source?.title || citation.source_filename) + " · "
    + (website ? "Official webpage" : "PDF page " + citation.page_number);
  if (source?.pdf_url) {
    const url = new URL(source.pdf_url, window.location.href);
    if (!website) {
      url.hash = "page=" + citation.page_number;
    }
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener";
  }
  return link;
}

function showProviderProblem(title, message, passages = []) {
  showResult("error", title, message);
  if (!passages.length) return;

  const details = document.createElement("details");
  details.className = "syllabus-page";
  const summary = document.createElement("summary");
  summary.textContent = "Review related source excerpts";
  details.append(summary);
  for (const passage of passages) {
    const excerpt = document.createElement("div");
    excerpt.className = "syllabus-text";
    const text = document.createElement("p");
    text.textContent = passage.text;
    excerpt.append(createSourceLink(passage), text);
    details.append(excerpt);
  }
  claims.append(details);
}

function showAnswer(answer) {
  // Older running servers still serve the new frontend while returning the original page claims.
  const fullSyllabus = answer.full_syllabus ?? answer.claims.every((claim) =>
    claim.citations.length === 1 && claim.text.endsWith(" | PDF page " + claim.citations[0].page_number));
  showResult("answered", fullSyllabus ? "Course syllabus" : "Answer");
  for (const [index, claim] of answer.claims.entries()) {
    const article = document.createElement("article");
    article.className = "claim";
    if (fullSyllabus) {
      const section = document.createElement("details");
      section.className = "syllabus-page";
      section.open = index === 0;
      const summary = document.createElement("summary");
      summary.textContent = claim.text.replace(" | ", " · ");
      const page = document.createElement("p");
      page.className = "syllabus-text";
      page.textContent = claim.citations[0].quote;
      section.append(summary, page);
      article.append(section);
    } else {
      const paragraph = document.createElement("p");
      paragraph.textContent = claim.text;
      article.append(paragraph);
    }

    const citations = document.createElement("div");
    citations.className = "citations";
    for (const citation of claim.citations) {
      citations.append(createSourceLink(citation));
    }
    article.append(citations);
    claims.append(article);
  }
}

function showNoMatch(answer, question) {
  let message = "There’s not enough information in the selected university sources to verify an answer.";
  if (answer.message?.includes("requested regulation")) {
    message = "The selected sources don’t cover that regulation. Check the source library or change your search scope.";
  } else if (/\b(?:fees?|deadline|last date)\b/i.test(question)) {
    message += " Include your program, semester, and exam session when asking about fees or deadlines.";
  } else if (selectedSource) {
    message += " Try searching all sources.";
  }
  const title = answer.passages?.length ? "No verified answer found" : "No relevant information found";
  showResult("empty", title, message);
}

async function loadDocuments() {
  try {
    const response = await fetch("/documents");
    if (!response.ok) {
      throw new Error("Document list unavailable");
    }
    const documents = await response.json();
    if (!documents.length) {
      activeSummary.textContent = "No university sources are loaded.";
      return;
    }

    for (const source of documents) {
      sources.set(source.source_filename, source);
      addSourceRow(source);
    }
    addScopeOption("All sources");
    const quickScopes = [
      ["B.Tech CSE syllabus", /^B\.Tech CSE\b.*Syllabus$/i],
      ["AU24 B.Tech regulations", /^AU\s*24 B\.Tech Regulations$/i],
    ];
    for (const [label, titlePattern] of quickScopes) {
      const source = documents.find((entry) => titlePattern.test(entry.title));
      if (source) {
        addScopeOption(label, source);
      }
    }
    const webpages = documents.filter((source) => source.source_format === "web").length;
    const pdfs = documents.length - webpages;
    document.querySelector("#source-count").textContent = documents.length;
    activeSummary.textContent = [
      pdfs ? pdfs + (pdfs === 1 ? " PDF" : " PDFs") : "",
      webpages ? webpages + (webpages === 1 ? " webpage" : " webpages") : "",
    ].filter(Boolean).join(" · ");
    scopeField.hidden = documents.length < 2;
    setLoading(false);
  } catch {
    activeSummary.textContent = "Could not load the source library. Refresh the page to retry.";
  }
}

scopeToggle.addEventListener("click", () => {
  if (!scopePanel.hidden) {
    closeScopePanel();
    return;
  }
  const trigger = scopeToggle.getBoundingClientRect();
  const below = window.innerHeight - trigger.bottom;
  const above = trigger.top;
  const opensAbove = below < 226 && above > below;
  scopePanel.classList.toggle("opens-above", opensAbove);
  scopePanel.style.setProperty("--scope-room", `${Math.max(92, (opensAbove ? above : below) - 14)}px`);
  scopePanel.hidden = false;
  scopeToggle.setAttribute("aria-expanded", "true");
});
scopeField.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !scopePanel.hidden) {
    event.preventDefault();
    closeScopePanel();
    scopeToggle.focus();
  }
});
scopeField.addEventListener("focusout", (event) => {
  if (event.relatedTarget && !scopeField.contains(event.relatedTarget)) {
    closeScopePanel();
  }
});
document.addEventListener("click", (event) => {
  if (!scopeField.contains(event.target)) {
    closeScopePanel();
  }
});
document.querySelector("#browse-scopes").addEventListener("click", () => {
  closeScopePanel();
  scopeToggle.focus();
  sourceDialog.showModal();
});
browseButton.addEventListener("click", () => sourceDialog.showModal());
sourceFilter.addEventListener("input", filterSourceLibrary);
sourceFilter.addEventListener("keydown", (event) => {
  // The browser's search field otherwise uses Escape to clear itself before the dialog can close.
  if (event.key === "Escape" && !event.isComposing) {
    event.preventDefault();
    sourceDialog.close();
  }
});
for (const button of exampleButtons) {
  button.title = button.dataset.question;
  button.addEventListener("click", () => {
    selectScope(null);
    questionInput.value = button.dataset.question;
    clearValidation();
    updateClearButton();
    questionInput.focus();
  });
}

questionInput.addEventListener("input", () => {
  clearValidation();
  updateClearButton();
});

questionInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.isComposing) {
    event.preventDefault();
    if (!event.repeat && !submitButton.disabled) {
      form.requestSubmit();
    }
  }
});

clearButton.addEventListener("click", () => {
  questionInput.value = "";
  clearValidation();
  updateClearButton();
  resetResult();
  questionInput.focus();
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submitButton.disabled) {
    return;
  }

  const question = questionInput.value.trim();
  resetResult();
  if (!question) {
    questionInput.setAttribute("aria-invalid", "true");
    formFeedback.textContent = "Enter a question about the university.";
    formFeedback.hidden = false;
    questionInput.focus();
    return;
  }

  setLoading(true);
  showResult("loading", "Searching university sources");
  try {
    const response = await fetch("/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, source_filename: selectedSource?.source_filename || null }),
    });
    const answer = await response.json();
    if (!response.ok) {
      const message = typeof answer.detail === "string"
        ? answer.detail : "Check your question and try again.";
      showProviderProblem("Couldn’t get an answer", message, answer.passages);
    } else if (answer.status === "answered") {
      showAnswer(answer);
    } else if (answer.status === "provider_timeout") {
      showProviderProblem("The answer service timed out", answer.message, answer.passages);
    } else {
      showNoMatch(answer, question);
    }
  } catch {
    showResult("error", "Couldn’t reach Campus Oracle", "Check that the server is running and try again.");
  } finally {
    setLoading(false);
    resultTitle.focus({ preventScroll: true });
    result.scrollIntoView({ block: "nearest" });
  }
});

loadDocuments();
