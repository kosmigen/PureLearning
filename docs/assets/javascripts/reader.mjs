import { mountViewer } from "./image-viewer.mjs";

let dispose;
function mountReader() {
  dispose?.();
  dispose = undefined;
  const template = document.querySelector("template[data-reader]");
  if (!template) return;

  const article = template.closest(".md-content__inner");
  const header = document.querySelector(".kb-site-header");
  if (!article || !header) return;

  const controller = new AbortController();
  const { signal } = controller;
  const content = article.querySelector(".kb-blog-post") || article;
  const controls = template.content.cloneNode(true);
  const progress = controls.querySelector(".kb-progress");
  const resume = controls.querySelector(".kb-resume");
  const viewer = controls.querySelector(".kb-viewer");
  header.append(progress);
  document.body.append(resume);
  mountViewer(content, viewer, signal);

  // Capture the old URL and position before Material replaces the current page.
  const path = location.pathname;
  const key = "kosmigen:reading:" + path;
  const navigation = content.querySelector(".kb-related, .kb-blog-post-nav");
  let range = 0;
  let frame, timer, pending;
  let saved;
  try {
    const record = JSON.parse(localStorage.getItem(key));
    if (record?.fraction > 0 && record.fraction < 1) saved = record;
  } catch { /* Private browsing may disable storage. */ }

  // Save a position inside the visible block, without storing any article text.
  // Code wrapping and late image loads can change the total height considerably.
  function bookmark(fraction) {
    const mark = { fraction };
    if (!content.isConnected || location.pathname !== path) return mark;
    const line = header.getBoundingClientRect().bottom + 12;
    const blocks = content.children;
    for (let i = 0; i < blocks.length; i++) {
      const rect = blocks[i].getBoundingClientRect();
      if (!rect.height || rect.bottom <= line) continue;
      mark.index = i;
      mark.tag = blocks[i].tagName;
      mark.offset = (line - rect.top) / rect.height;
      break;
    }
    return mark;
  }

  function flush() {
    clearTimeout(timer);
    if (pending === undefined) return;
    try {
      if (pending) localStorage.setItem(key, JSON.stringify(bookmark(pending)));
      else localStorage.removeItem(key);
    } catch { /* Progress and the gallery still work without storage. */ }
    pending = undefined;
  }

  function draw() {
    const fraction = range > 0 ? Math.min(1, Math.max(0, scrollY / range)) : 0;
    progress.hidden = range <= 0;
    progress.style.transform = "scaleX(" + fraction + ")";
    progress.setAttribute("aria-valuenow", Math.round(fraction * 100));
    return fraction;
  }

  function measure() {
    const end = navigation?.getBoundingClientRect().top ?? content.getBoundingClientRect().bottom;
    range = Math.round(end + scrollY - innerHeight);
    draw();
    resume.hidden = !(saved && range >= innerHeight &&
      scrollY < 24 && !location.hash && !location.search);
    if (!resume.hidden) {
      resume.querySelector("span").textContent = Math.max(1, Math.round(saved.fraction * 100)) + "%";
    }
  }

  function onScroll() {
    if (location.pathname !== path || !content.isConnected) return;
    const fraction = draw();
    if (scrollY > 24) {
      resume.hidden = true;
      saved = undefined;
    }
    // Ignore initial top-of-page events while a resume choice is pending.
    if (range < innerHeight || saved || (location.hash && scrollY < 24)) return;
    pending = scrollY >= 120 && fraction < .98 ? fraction : 0;
    clearTimeout(timer);
    timer = setTimeout(flush, 300);
  }

  resume.querySelector("[data-continue]").addEventListener("click", () => {
    if (!saved) return;
    const block = content.children[saved.index];
    let target = range * saved.fraction;
    if (block && block.tagName === saved.tag && Number.isFinite(saved.offset)) {
      const rect = block.getBoundingClientRect();
      if (rect.height) {
        target = scrollY + rect.top + rect.height * saved.offset - header.getBoundingClientRect().bottom - 12;
      }
    }
    saved = undefined;
    resume.hidden = true;
    window.scrollTo({ top: target, behavior: "instant" });
  }, { signal });
  resume.querySelector("[data-dismiss]").addEventListener("click", () => {
    saved = undefined;
    pending = 0;
    resume.hidden = true;
    flush();
  }, { signal });

  const observer = new ResizeObserver(measure);
  observer.observe(content);
  window.addEventListener("resize", measure, { signal });
  window.addEventListener("scroll", () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(onScroll);
  }, { signal, passive: true });
  window.addEventListener("pagehide", flush, { signal });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) flush();
  }, { signal });
  measure();

  dispose = () => {
    flush();
    controller.abort();
    observer.disconnect();
    cancelAnimationFrame(frame);
    progress.remove();
    resume.remove();
  };
}

if (window.document$?.subscribe) window.document$.subscribe(mountReader);
else mountReader();
