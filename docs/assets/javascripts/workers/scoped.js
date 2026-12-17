// Adapt Material's worker protocol without replacing Lunr, its renderer or lazy loading.
(() => {
  const url = new URL(self.location.href);
  const engine = url.searchParams.get("engine");
  if (!/^search\.[\da-f]+\.min\.js$/.test(engine)) throw new Error("Missing Material search worker");
  const channel = new BroadcastChannel(url.hash.slice(1));
  const names = { blog: "博客", notes: "技术文档", projects: "项目", now: "Now", about: "关于" };
  const segmenter = typeof Intl.Segmenter === "function"
    ? new Intl.Segmenter("zh", { granularity: "word" }) : null;
  // Keep terms that dictionary segmenters often split into individual characters.
  const vocabulary = /(泛型|多态|封装|编程|并发|线程|进程|接口|继承|定投|理财|时空|预测|科研|擦除|数据库|向量库|向量存储)/u;
  function segment(text) {
    return text.replace(/\p{Script=Han}+/gu, run => {
      const words = run.split(vocabulary).flatMap((part, i) => {
        if (!part) return [];
        if (i % 2) return [part];
        if (!segmenter) return [...part];
        return Array.from(segmenter.segment(part), entry => entry.segment);
      });
      return "\u200b" + words.join("\u200b") + "\u200b";
    });
  }

  // Material 9.7.7 SearchMessageType. Keep its native result renderer and
  // suggestions. The small title lookup stays responsive while Lunr starts.
  const SETUP = 0, READY = 1, QUERY = 2, RESULT = 3;
  const synonyms = [
    ["向量数据库", "向量库", "向量存储"],
    ["检索增强生成", "RAG"],
    ["大语言模型", "LLM"],
    ["自然语言处理", "NLP"],
  ];
  // Avoid matching short aliases inside words such as "storage" or "Bellman".
  const acronyms = new Map([["RAG", /\brag\b/], ["LLM", /\bllms?\b/], ["NLP", /\bnlp\b/]]);
  const prose = new Map();
  let scope = "all";
  let result;
  let query = "";
  let titles;
  let full;
  let ready = false;
  let pending;

  function aliases(term) {
    return synonyms.find(group => group.some(word => word.toLowerCase() === term.toLowerCase()));
  }

  function contains(text, word) {
    return acronyms.get(word)?.test(text) ?? text.includes(word.toLowerCase());
  }

  function render(data = result) {
    if (!data) return;
    result = data;
    const items = scope === "all" ? data.items :
      data.items.filter(group => group[0].location.startsWith(scope + "/"));
    self.postMessage({ type: RESULT, data: { items, suggest: scope === "all" ? data.suggest : [] } });
  }

  channel.onmessage = ({ data }) => {
    if (!["all", "blog", "notes"].includes(data)) return;
    scope = data;
    render();
  };

  function section(location) {
    return names[location.split("/")[0]] || "首页";
  }

  async function preview(term) {
    channel.postMessage(term ? "indexing" : "idle");
    render({ items: [] });
    if (!term) return;
    titles ??= fetch("../../../search/titles.json")
      .then(response => response.json()).catch(() => []);
    const entries = await titles;
    if (ready || term !== query) return;
    const words = aliases(term) || [term];
    const items = [];
    for (const [location, title] of entries) {
      const lower = title.toLowerCase();
      const word = words.find(value => contains(lower, value));
      if (!word) continue;
      const score = lower === word.toLowerCase() ? 2 : 1;
      items.push([{ location, title, score, terms: { [word]: true }, text: "", tags: [section(location)] }]);
    }
    render({ items: items.sort((a, b) => b[0].score - a[0].score) });
  }

  function search() {
    if (!ready) return preview(query);
    if (pending !== undefined) return;
    pending = query;
    full.postMessage({ type: QUERY, data: aliases(query)?.join(" ") || query });
  }

  function showFullResults(data) {
    // Keep complete Chinese phrases, or any equivalent term for an alias query.
    const words = aliases(query);
    const phrases = /^[\p{L}\p{N}\s]+$/u.test(query) ? query.match(/\p{Script=Han}{2,}/gu) || [] : [];
    if (words || phrases.length) {
      data.items = data.items.flatMap(group => {
        const matches = [];
        for (const doc of group) {
          const text = prose.get(doc.location);
          const terms = words ? words.filter(word => contains(text, word)) : phrases;
          if (words ? !terms.length : !terms.every(term => text.includes(term))) continue;
          // Highlight the spelling used by this article, including in ?h= links.
          if (words) doc.terms = {};
          for (const key of Object.keys(doc.terms)) {
            if (phrases.some(term => term.includes(key))) delete doc.terms[key];
          }
          for (const term of terms) doc.terms[term] = true;
          matches.push(doc);
        }
        if (!matches.length) return [];
        const parent = group.find(doc => !doc.location.includes("#"));
        if (parent && !matches.includes(parent)) {
          // The page link should highlight the matched section, not a partial token.
          matches.push({ ...parent, terms: matches[0].terms, score: 0 });
        }
        return [matches];
      });
      data.items.sort((a, b) => b[0].score - a[0].score);
      if (words) data.suggest = [];
    }
    for (const group of data.items) {
      const parent = group.find(doc => !doc.location.includes("#"));
      if (parent) parent.tags = [section(parent.location), ...parent.tags || []];
    }
    channel.postMessage("idle");
    render(data);
  }

  self.onmessage = ({ data: message }) => {
    if (message.type === QUERY) {
      query = message.data.trim();
      search();
    } else if (message.type === SETUP) {
      full = new Worker("./" + engine);
      full.onmessage = ({ data }) => {
        if (data.type === READY) {
          ready = true;
          titles = undefined;
          search();
        } else if (data.type === RESULT) {
          const current = pending === query;
          pending = undefined;
          if (current) showFullResults(data.data);
          else search();
        }
      };
      for (const doc of message.data.docs) {
        const text = [doc.title, doc.text, ...(doc.tags || [])].join(" ");
        prose.set(doc.location, text.replace(/<[^>]+>|\u200b/g, "").toLowerCase());
        doc.title = segment(doc.title);
        doc.text = segment(doc.text);
      }
      full.postMessage(message);
    }
  };

  // Receive queries even before the lazy full-text index has arrived.
  self.postMessage({ type: READY });
})();
