const platform = navigator.userAgentData?.platform || navigator.platform;
document.documentElement.classList.toggle("kb-platform-mac", /Mac|iPhone|iPad/i.test(platform));

const query = document.querySelector('[data-md-component="search-query"]');
if (query) {
  // Material 9.7.7 reads changes on keyup and deduplicates identical values.
  // Forward paste, dictation and committed IME text without bubbling a key.
  let composing = false;
  const sync = () => query.dispatchEvent(new Event("keyup"));
  query.addEventListener("compositionstart", () => { composing = true; });
  query.addEventListener("compositionend", () => { composing = false; sync(); });
  query.addEventListener("input", event => {
    if (!composing && !event.isComposing) sync();
  });
  query.addEventListener("keyup", event => {
    if (composing || event.isComposing) event.stopImmediatePropagation();
  }, true);
  query.form.addEventListener("reset", () => queueMicrotask(sync));
}

const scopes = document.querySelector(".kb-search-scopes");
if (scopes?.dataset.channel) {
  const channel = new BroadcastChannel(scopes.dataset.channel);
  const buttons = [...scopes.querySelectorAll("button")];
  const toggle = document.getElementById("__search");
  const results = document.querySelector('[data-md-component="search-result"]');
  const status = document.querySelector(".kb-search-loading");
  channel.onmessage = event => {
    const busy = event.data === "indexing";
    results.setAttribute("aria-busy", String(busy));
    status.hidden = !busy;
  };

  function select(button) {
    for (const item of buttons) item.setAttribute("aria-pressed", String(item === button));
    scopes.parentElement.scrollTop = 0;
    channel.postMessage(button.dataset.scope);
    query.focus({ preventScroll: true });
  }
  scopes.hidden = false;
  for (const button of buttons) {
    button.addEventListener("mousedown", event => event.preventDefault());
    button.addEventListener("click", () => select(button));
  }
  document.addEventListener("keydown", event => {
    if (!toggle.checked || !event.altKey || !/^Digit[123]$/.test(event.code)) return;
    event.preventDefault();
    select(buttons[Number(event.code.slice(-1)) - 1]);
  });
}

document.addEventListener("keydown", (event) => {
  if (event.defaultPrevented || event.isComposing || event.altKey
    || !(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "k") return;

  const toggle = document.getElementById("__search");
  if (!query || !toggle) return;
  event.preventDefault();
  toggle.checked = true;
  toggle.dispatchEvent(new Event("change", { bubbles: true }));
  query.focus();
});
