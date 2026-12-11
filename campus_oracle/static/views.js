const views = {
  ask: document.querySelector("#ask-campus-oracle"),
  papers: document.querySelector("#previous-year-papers"),
};
const navigation = document.querySelectorAll(".masthead-nav [data-view]");

function showView(focusHeading = false) {
  const previousPaperLink = location.hash === "#previous-year-papers";
  const active = location.pathname === "/papers" || previousPaperLink ? "papers" : "ask";
  if (previousPaperLink) history.replaceState(null, "", "/papers");
  for (const [name, panel] of Object.entries(views)) panel.hidden = name !== active;
  for (const link of navigation) {
    if (link.dataset.view === active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.title = active === "papers" ? "Exam Papers | Campus Oracle" : "Campus Oracle";
  if (focusHeading) {
    views[active].querySelector("h1").focus({ preventScroll: true });
    window.scrollTo({ top: 0, behavior: "instant" });
  }
}

for (const link of navigation) {
  link.addEventListener("click", (event) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    if (location.pathname !== link.pathname || location.hash) history.pushState(null, "", link.pathname);
    showView(true);
  });
}
window.addEventListener("popstate", () => showView());
window.addEventListener("hashchange", () => showView());
showView();
