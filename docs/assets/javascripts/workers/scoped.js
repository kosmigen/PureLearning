// Adapt Material's worker protocol without replacing Lunr, its renderer or lazy loading.
(() => {
  const url = new URL(self.location.href);
  const engine = url.searchParams.get("engine");
  if (!/^search\.[\da-f]+\.min\.js$/.test(engine)) throw new Error("Missing Material search worker");
  const channel = new BroadcastChannel(url.hash.slice(1));
  const send = self.postMessage.bind(self);
  const names = { blog: "博客", notes: "技术文档", projects: "项目", now: "Now", about: "关于" };
  const segmenter = typeof Intl.Segmenter === "function"
    ? new Intl.Segmenter("zh", { granularity: "word" }) : null;
  // Keep terms that dictionary segmenters often split into individual characters.
  const vocabulary = /(泛型|多态|封装|编程|并发|线程|进程|接口|继承|定投|理财|时空|预测|科研|擦除|数据库)/u;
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

  let scope = "all";
  let result;
  let phrases = [];
  const prose = new Map();
  function render() {
    if (!result) return;
    const items = scope === "all" ? result.data.items :
      result.data.items.filter(group => group[0].location.startsWith(scope + "/"));
    send({ ...result, data: { ...result.data, items,
      suggest: scope === "all" ? result.data.suggest : [] } });
  }
  channel.onmessage = ({ data }) => {
    if (!["all", "blog", "notes"].includes(data)) return;
    scope = data;
    render();
  };

  // Run before Material's SETUP listener builds the index. These separators are
  // the same zero-width spaces that Material uses for Chinese word boundaries.
  self.addEventListener("message", ({ data }) => {
    if (typeof data.data === "string") {
      // Lunr can reduce a two-character query to its first character. Check
      // complete Chinese phrases against the original section, not the teaser.
      const query = data.data.trim();
      phrases = /^[\p{L}\p{N}\s]+$/u.test(query) ? query.match(/\p{Script=Han}{2,}/gu) || [] : [];
      return;
    }
    if (!data.data?.docs) return;
    prose.clear();
    for (const doc of data.data.docs) {
      const text = [doc.title, doc.text, ...(doc.tags || [])].join(" ");
      prose.set(doc.location, text.replace(/<[^>]+>|\u200b/g, ""));
      doc.title = segment(doc.title);
      doc.text = segment(doc.text);
    }
  });
  self.postMessage = message => {
    if (!message.data?.items) return send(message);
    result = message;
    if (phrases.length) {
      result.data.items = result.data.items.flatMap(group => {
        const matches = group.filter(doc => phrases.every(term => prose.get(doc.location)?.includes(term)));
        if (!matches.length) return [];
        // Preserve full query words in Material's ?h= links to the result page.
        for (const doc of matches) {
          for (const key of Object.keys(doc.terms)) {
            if (phrases.some(term => term.includes(key))) delete doc.terms[key];
          }
          for (const term of phrases) doc.terms[term] = true;
        }
        const parent = group.find(doc => !doc.location.includes("#"));
        if (parent && !matches.includes(parent)) matches.push({ ...parent, score: 0 });
        return [matches];
      });
      result.data.items.sort((a, b) => b[0].score - a[0].score);
    }
    for (const group of message.data.items) {
      const parent = group.find(doc => !doc.location.includes("#"));
      if (!parent) continue;
      const section = names[parent.location.split("/")[0]] || "首页";
      parent.tags = [section, ...parent.tags || []];
    }
    render();
  };
  // The first message is SETUP. Load Lunr only once it has data to index.
  self.addEventListener("message", event => {
    event.stopImmediatePropagation();
    importScripts("./" + engine);
    self.dispatchEvent(new MessageEvent("message", { data: event.data }));
  }, { once: true, capture: true });
})();
