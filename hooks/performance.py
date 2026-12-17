"""Publish cacheable assets without changing MkDocs source paths or article markup."""
from hashlib import blake2s
import json
from pathlib import Path
from urllib.parse import urlsplit
import re
import subprocess

from mkdocs.exceptions import ConfigurationError
from mkdocs.plugins import event_priority
from mkdocs.structure.files import File


def _lazy_search(script):
    # Material 9.7.7 subscribes twice (worker + highlight). Gate the shared,
    # replayable Observable, not XMLHttpRequest or the worker's message protocol.
    # Fail on incompatible upstream changes rather than ship a broken search.
    source = 'ze(new URL("search/search_index.json",Or.base))'
    if script.count(source) != 1:
        raise ConfigurationError("Material 搜索入口已变化，请检查延迟加载和搜索高亮。")
    deferred = """(source=>new source.constructor(observer=>{
      Promise.resolve(window.kbSearchReady).then(()=>{
        if (!observer.closed) source.subscribe(observer)
      })
    }))"""
    return script.replace(source, f"{deferred}({source})")


def _styles(root, assets):
    styles = assets / "stylesheets"
    entries = [p for p in styles.glob("*.css") if not p.name.startswith("v-") and ".min." not in p.name]
    if not entries:
        return
    # Keep the cascade, whitespace inside strings and existing external URL paths.
    subprocess.run([
        "node", "node_modules/esbuild/bin/esbuild", *entries, "--bundle",
        "--external:*.woff2", "--external:*.svg", "--external:*.webp",
        "--minify-whitespace", "--legal-comments=inline", "--log-level=warning",
        "--allow-overwrite", f"--outdir={styles}",
    ], cwd=root, check=True)


def _local_mermaid(script, filename):
    # Material 9.7.7 uses RxJS defer (H) in its script loader. Import the ESM
    # entry on subscription so only the required diagram types are downloaded.
    source = '_t("https://unpkg.com/mermaid@11/dist/mermaid.min.js")'
    if script.count(source) != 1 or 'function _t(e){let t=x("script",{src:e});return H(' not in script:
        raise ConfigurationError("Material 的 Mermaid 加载入口已变化，请检查本地图表。")
    loader = f'H(()=>import(new URL("assets/{filename}",Or.base).href).then(m=>{{window.mermaid=m.default}}))'
    return script.replace(source, loader)


def _publish(assets):
    versions = {}

    def version(path, content):
        digest = blake2s(content, digest_size=10).hexdigest()
        target = path.with_name(f"v-{digest}-{path.name}")
        target.write_bytes(content)
        versions[path] = target.name

    for font in (assets / "fonts").rglob("*.woff2"):
        if not font.name.startswith("v-"):
            version(font, font.read_bytes())
    for folder in (assets, assets / "stylesheets"):
        for css in folder.glob("*.css"):
            if css.name.startswith(("v-", "chunk-")) or ".min." in css.name:
                continue
            def font_url(match):
                path = Path(match[1])
                name = versions.get((folder / path).resolve())
                return str(path.with_name(name)) if name else match[1]
            text = re.sub(r'([\w./-]+[.]woff2)', font_url, css.read_text())
            version(css, text.encode())

    scripts = assets / "javascripts"
    mermaid = assets / "mermaid.js"
    version(mermaid, mermaid.read_bytes())
    for bundle in scripts.glob("bundle.*.min.js"):
        script = _local_mermaid(_lazy_search(bundle.read_text()), versions[mermaid])
        version(bundle, script.encode())
    # Process dependencies before their importers. The esbuild chunks already
    # carry a content hash. Preserve the directory for import.meta.url.
    math = scripts / "vendor/mathjax/tex-svg.js"
    if math.exists():
        version(math, math.read_bytes())

    visiting = set()

    def module(path):
        if path in visiting:
            raise ConfigurationError(f"资源版本依赖形成循环，请检查 {path.name}")
        visiting.add(path)
        def rewrite(match):
            dep = (path.parent / match[1]).resolve()
            if dep not in versions and (
                (dep.parent == scripts and dep.suffix == ".mjs")
                or (dep.parent == assets and dep.suffix == ".js" and not dep.name.startswith("chunk-"))
            ):
                module(dep)
            if dep not in versions:
                return match[0]
            return match[1].removesuffix(dep.name) + versions[dep]
        text = re.sub(r"""(?<=["'])([.]{1,2}/[\w./-]+[.](?:m?js|css))(?=["'])""", rewrite, path.read_text())
        version(path, text.encode())
        visiting.remove(path)

    for script in scripts.glob("*.mjs"):
        if not script.name.startswith("v-") and script not in versions:
            module(script)
    return {path.relative_to(assets).as_posix(): name for path, name in versions.items()}


@event_priority(-200)
def on_post_build(*, config):
    site = Path(config.site_dir).resolve()
    assets = site / "assets"
    if not (assets / "javascripts/page-features.mjs").is_file():
        return
    root = Path(config.config_file_path).parent
    _styles(root, assets)
    manifest = _publish(assets)
    # Do not touch code samples, article text, feeds or third-party domains.
    prefix = re.escape(urlsplit(config.site_url or "/").path)
    pattern = re.compile(
        r'(<(?:link rel="stylesheet" href|script src)="(?:[./]*|' + prefix + r')assets/)([\w./-]+)"'
    )

    def replace(match):
        path = match[2]
        if path not in manifest:
            return match[0]
        return match[1] + str(Path(path).with_name(manifest[path])) + '"'

    for page in site.rglob("*.html"):
        text = page.read_text()
        if 'data-md-component="container"' in text:
            page.write_text(pattern.sub(replace, text))
    index = site / "search/search_index.json"
    if index.is_file():
        data = json.loads(index.read_text())
        titles = [[doc["location"], doc["title"]] for doc in data["docs"] if "#" not in doc["location"]]
        index.with_name("titles.json").write_text(
            json.dumps(titles, ensure_ascii=False, separators=(",", ":"))
        )
        index.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def _mobile_trees(env, config, files):
    """Render deep branches once, with links relative to the deployment root."""
    trees = {}
    pages = {file.page.url: file.page for file in files.documentation_pages() if file.page}
    for index, section in enumerate(config.extra.get("site_navigation", []), 1):
        if not section.get("mobile_lazy"):
            continue
        landing = pages.get(section["url"])
        if not landing or not landing.parent:
            continue
        root = list(landing.ancestors)[-1]
        items = env.get_template("partials/nav-item.html").make_module({
            "config": config, "features": config.theme["features"], "page": None, "base_url": ".",
        })
        branches = {}
        for child_index, child in enumerate(root.children, 1):
            if not getattr(child, "children", None):
                continue
            path = f"__mobile_nav_{index}_{child_index}"
            markup = items.render(child, path, 2, root, expand_active=False)
            branches[path] = env.filters["compact_navigation"](markup).strip()
        if branches:
            data = json.dumps(branches, ensure_ascii=False, separators=(",", ":")).encode()
            digest = blake2s(data, digest_size=10).hexdigest()
            name = f"v-{digest}-mobile-{section['id']}.json"
            files.append(File.generated(config, f"assets/{name}", content=data))
            trees[section["id"]] = name
    return trees


def on_env(env, *, config, files):
    # Only trim whitespace between navigation elements. Preserve <pre>, inline
    # prose spacing, script contents and intentionally hard-wrapped Markdown.
    env.filters["compact_navigation"] = lambda s: re.sub(r">\s+<", "><", s)
    env.globals["mobile_trees"] = _mobile_trees(env, config, files)
    return env
