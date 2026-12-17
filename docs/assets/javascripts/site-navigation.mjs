// Material swaps the sidebar on instant navigation. Cache the shared markup,
// then resolve its root-relative links and current page for each new drawer.
const mobileTrees = new Map();
const siteBase = new URL("../../", import.meta.url);

async function expandMobileTree(nav) {
  const name = nav.dataset.mobileTree;
  if (!name || nav.hasAttribute("aria-busy")) return;
  nav.setAttribute("aria-busy", "true");
  try {
    if (!mobileTrees.has(name)) {
      mobileTrees.set(name, fetch(new URL("assets/" + name, siteBase)).then(response => {
        if (!response.ok) throw new Error(String(response.status));
        return response.json();
      }));
    }
    const branches = await mobileTrees.get(name);
    if (!nav.isConnected) return;
    for (const placeholder of nav.querySelectorAll("[data-mobile-branch]")) {
      const markup = branches[placeholder.dataset.mobileBranch];
      if (!markup) continue;
      const template = document.createElement("template");
      template.innerHTML = markup;
      for (const link of template.content.querySelectorAll("a[href]")) {
        const url = new URL(link.getAttribute("href"), siteBase);
        link.href = url.href;
        if (url.origin !== location.origin || url.pathname !== location.pathname) continue;
        link.classList.add("md-nav__link--active");
        link.setAttribute("aria-current", "page");
        for (let item = link.closest("li"); item; item = item.parentElement?.closest("li")) {
          item.classList.add("md-nav__item--active");
        }
      }
      placeholder.replaceWith(template.content);
    }
    delete nav.dataset.mobileTree;
  } catch {
    // Keep the static category links available and retry on the next open.
    mobileTrees.delete(name);
  } finally {
    nav.removeAttribute("aria-busy");
  }
}

document.addEventListener("change", event => {
  const toggle = event.target;
  if (!toggle.matches?.(".kb-navigation--mobile .md-nav__toggle")) return;
  const nav = toggle.parentElement.querySelector(":scope > nav");
  nav?.setAttribute("aria-expanded", String(toggle.checked));
  if (toggle.checked && nav?.dataset.mobileTree) expandMobileTree(nav);
});

function updateSiteNavigation() {
  // Back/forward navigation can restore a checkbox without a change event.
  for (const nav of document.querySelectorAll(".kb-navigation--mobile .md-nav__toggle:checked ~ nav[data-mobile-tree]")) {
    expandMobileTree(nav);
  }
  const navigation = document.querySelector(".kb-site-navigation");
  if (!navigation) return;

  const currentPath = window.location.pathname;
  const siteRoot = navigation.dataset.siteRoot || document.baseURI;
  const links = [...navigation.querySelectorAll("[data-site-section]")];
  const matches = links
    .flatMap((link) => {
      const paths = link.dataset.sitePaths?.split(/\s+/).filter(Boolean) || [link.href];
      return paths.map((path) => ({ link, path: new URL(path, siteRoot).pathname }));
    })
    .filter(({ path }) => currentPath.startsWith(path))
    .sort((a, b) => b.path.length - a.path.length);
  const activeLink = matches[0]?.link;

  links.forEach((link) => {
    const active = link === activeLink;
    link.classList.toggle("is-active", active);
    if (active) {
      link.setAttribute("aria-current", currentPath === new URL(link.href).pathname ? "page" : "true");
    } else {
      link.removeAttribute("aria-current");
    }
  });
}

if (window.document$?.subscribe) {
  window.document$.subscribe(updateSiteNavigation);
} else if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", updateSiteNavigation, { once: true });
} else {
  updateSiteNavigation();
}
window.addEventListener("popstate", updateSiteNavigation);
