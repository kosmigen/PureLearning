const bundle = new URL("./vendor/mathjax/tex-svg.js", import.meta.url);
let loading;

function load() {
  if (!loading) {
    loading = new Promise((resolve, reject) => {
      window.MathJax = {
        tex: {
          inlineMath: [["\\(", "\\)"]],
          displayMath: [["\\[", "\\]"]],
          processEscapes: true,
          processEnvironments: true
        },
        options: {
          ignoreHtmlClass: ".*|",
          processHtmlClass: "arithmatex"
        },
        startup: { typeset: false }
      };
      const script = document.createElement("script");
      script.src = bundle.href;
      script.onload = () => resolve(window.MathJax);
      script.onerror = () => reject(new Error("MathJax failed to load"));
      document.head.append(script);
    });
  }
  return loading;
}

let observer;
let generation = 0;
async function typeset(id) {
  if (generation !== id) return;
  observer?.disconnect();
  try {
    const mathjax = await load();
    await mathjax.startup.promise;
    if (generation !== id) return;
    mathjax.typesetClear();
    mathjax.texReset();
    await mathjax.typesetPromise();
  } catch (error) {
    loading = undefined;
    console.error("Math typesetting failed", error);
  }
}

function mount() {
  const id = ++generation;
  observer?.disconnect();
  const formulas = document.querySelectorAll(".arithmatex");
  if (!formulas.length) return;
  if (loading || !window.IntersectionObserver || location.hash) return typeset(id);
  // Start well before a reader reaches the first formula on a long page.
  observer = new IntersectionObserver(entries => {
    if (entries.some(entry => entry.isIntersecting)) typeset(id);
  }, { rootMargin: "1800px 0px" });
  for (const formula of formulas) observer.observe(formula);
}

window.addEventListener("beforeprint", () => {
  if (!loading && document.querySelector(".arithmatex")) typeset(generation);
});
if (window.document$) window.document$.subscribe(mount);
else mount();
