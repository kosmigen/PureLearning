const platform = navigator.userAgentData?.platform || navigator.platform;
document.documentElement.classList.toggle("kb-platform-mac", /Mac|iPhone|iPad/i.test(platform));

const scopes = document.querySelector(".kb-search-scopes");
if (scopes?.dataset.channel) {
  const channel = new BroadcastChannel(scopes.dataset.channel);
  const buttons = [...scopes.querySelectorAll("button")];
  const query = document.querySelector('[data-md-component="search-query"]');
  const toggle = document.getElementById("__search");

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

  const input = document.querySelector('[data-md-component="search-query"]');
  const toggle = document.getElementById("__search");
  if (!input || !toggle) return;
  event.preventDefault();
  toggle.checked = true;
  toggle.dispatchEvent(new Event("change", { bubbles: true }));
  input.focus();
});
