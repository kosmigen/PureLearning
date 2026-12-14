"""Keep article excerpts and deployment metadata consistent."""

import re
from hashlib import blake2s
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from markupsafe import escape
from PIL import Image, ImageDraw, ImageFont
from mkdocs.plugins import CombinedEvent, event_priority


_HEADING_ID = re.compile(r'(<h[1-6]\b[^>]*?\s+id=")([^"]+)(")')
_LOCAL_LINK = re.compile(r'(<a\b[^>]*?\s+href="#)([^"]+)(")')


class _Paragraphs(HTMLParser):
    """Read prose from rendered Markdown, excluding code blocks and captions."""

    def __init__(self):
        super().__init__()
        self.paragraphs = []
        self.parts = None
        self.skip = None

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in {"pre", "script", "style", "figure", "table", "svg"}:
            self.skip = tag
        elif tag == "p" and "admonition-title" not in dict(attrs).get("class", "").split():
            self.parts = []
        elif tag == "br" and self.parts is not None:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = None
        elif tag == "p" and self.parts is not None:
            text = " ".join("".join(self.parts).split())
            if text:
                self.paragraphs.append(text)
            self.parts = None

    def handle_data(self, data):
        if self.parts is not None and not self.skip:
            self.parts.append(data)


def _description(content, separator=None):
    excerpt, boundary, remainder = content.partition(separator) if separator else (content, "", "")
    parser = _Paragraphs()
    parser.feed(excerpt)
    if boundary and not parser.paragraphs:
        return _description(remainder)
    paragraphs = parser.paragraphs if boundary else parser.paragraphs[:1]
    text = " ".join(paragraphs)
    return text if len(text) <= 160 else text[:159].rstrip() + "…"


def _scope_excerpt_ids(markup, path):
    namespace = "excerpt-" + blake2s(path.encode(), digest_size=8).hexdigest()
    anchors = {}

    def scope_heading(match):
        start, anchor, end = match.groups()
        scoped = f"{namespace}-{anchor}"
        anchors[anchor] = scoped
        return start + scoped + end

    markup = _HEADING_ID.sub(scope_heading, markup)

    def scope_link(match):
        start, anchor, end = match.groups()
        return start + anchors.get(anchor, anchor) + end

    return _LOCAL_LINK.sub(scope_link, markup)


def on_env(env, *, config, files):
    env.filters["scope_excerpt_ids"] = _scope_excerpt_ids
    return env


@event_priority(10)
def _before_search(context, *, page, config, nav):
    if page.meta.get("template") == "blog.html" or page.file.src_uri == "blog/tags.md":
        page.meta["search"] = {"exclude": True, **(page.meta.get("search") or {})}
    # Material removes its search attributes after indexing. Leave inline code searchable.
    if page.content:
        page.content = re.sub(r"<pre(?=[\s>])", '<pre data-search-exclude="true"', page.content)


def _post_card(page, config):
    """A share-only fallback for posts without artwork. No external font requests."""
    fonts = [
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/Supplemental/Songti.ttc",
        "C:/Windows/Fonts/simsun.ttc",
    ]
    face = next((font for font in fonts if Path(font).is_file()), None)
    date = page.config.date.created.strftime("%Y.%m.%d")
    # Minimal Linux workers may only have the bundled Latin fonts.
    title = str(page.title)
    if not face and not title.isascii():
        slug = unquote(page.url.rstrip("/").split("/")[-1]).replace("-", " ")
        title = slug.title() if slug.isascii() else f"{config.site_name} / Blog"
    canvas = Image.new("RGB", (1200, 630), "#f8f7f2")
    draw = ImageDraw.Draw(canvas)
    latin = ImageFont.load_default(size=35)
    draw.text((80, 70), config.site_name, font=latin, fill="#21252b")
    draw.text((1120, 70), date, font=latin, fill="#545e6e", anchor="ra")
    draw.line((80, 145, 1120, 145), fill="#c6c9ca", width=2)
    font = ImageFont.truetype(face, 64) if face else ImageFont.load_default(size=60)
    lines = [""]
    for char in title:
        if draw.textlength(lines[-1] + char, font=font) > 1020:
            if len(lines) == 4:
                lines[-1] = lines[-1][:-1] + "…"
                break
            lines.append("")
        lines[-1] += char
    draw.multiline_text((80, 358), "\n".join(lines), font=font, anchor="lm",
                        fill="#20252b", spacing=24)
    name = blake2s(canvas.tobytes(), digest_size=12).hexdigest()
    asset = f"assets/images/share/{name}.png"
    path = Path(config.site_dir) / asset
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path, optimize=True)
    return asset


def _structured_data(page, context, config, origin):
    url = page.canonical_url
    title = str(context.get("search_title") or page.meta.get("title") or page.title)
    author_url = urljoin(origin, "about/author/")
    author = {"@type": "Person", "@id": author_url + "#person",
              "name": config.site_author or config.site_name, "url": author_url}
    site = {"@type": "WebSite", "@id": origin + "#website",
            "name": config.site_name, "url": origin, "author": {"@id": author["@id"]}}
    current = {"@type": "WebPage", "@id": url + "#page", "url": url,
               "name": title, "description": unescape(str(page.meta["description"])),
               "isPartOf": {"@id": site["@id"]}, "inLanguage": "zh-CN"}
    graph = [site, author, current]
    if url == author_url:
        current.update({"@type": "ProfilePage", "mainEntity": {"@id": author["@id"]}})
        author["sameAs"] = [item["link"] for item in config.extra.get("social", [])]
    post = page.meta.get("template") == "blog-post.html"
    if post or page.file.src_uri.startswith("notes/"):
        article = {"@type": "BlogPosting" if post else "TechArticle", "@id": url + "#article",
                   "headline": title, "description": current["description"], "image": context["share_image"],
                   "author": {"@id": author["@id"]}, "mainEntityOfPage": {"@id": current["@id"]}}
        if post:
            dates = page.config.date
            article["datePublished"] = dates.created.isoformat()
            if dates.updated:
                article["dateModified"] = dates.updated.isoformat()
        graph.append(article)
    if page.url:
        trail = [("首页", origin)]
        for section in config.extra.get("site_navigation", []):
            if any(page.url.startswith(prefix) for prefix in section["paths"]):
                if section["url"] != page.url and section["id"] != "about":
                    trail.append((section["title"], urljoin(origin, section["url"])))
                break
        trail.append((title, url))
        current["breadcrumb"] = {"@id": url + "#breadcrumbs"}
        graph.append({"@type": "BreadcrumbList", "@id": url + "#breadcrumbs",
                      "itemListElement": [{"@type": "ListItem", "position": i, "name": label, "item": href}
                                          for i, (label, href) in enumerate(trail, 1)]})
    return {"@context": "https://schema.org", "@graph": graph}


@event_priority(-110)
def _page_metadata(context, *, page, config, nav):
    origin = config.extra.get("canonical_origin") or config.site_url
    if urlsplit(config.site_url or "").hostname == "kosmigen.github.io":
        page.canonical_url = urljoin(origin, page.url)

    # Blog lists render their optional hand-written introduction separately.
    description = str(page.meta.get("description") or "").strip()
    if page.meta.get("template") == "blog.html":
        context["blog_intro_description"] = description
        if not description:
            description = "、".join(post.post.title for post in context.get("posts", []))
    if not description and page.file.src_uri == "blog/tags.md":
        description = "按标签浏览 kosmigen 的博客文章。"
    if not description:
        blog = config.plugins.get("material/blog")
        separator = None
        if blog and page.meta.get("template") == "blog-post.html":
            separator = blog.config.post_excerpt_separator
        description = _description(page.content or "", separator)
    if context.get("pagination") and page is not page.pages[0]:
        number = page.pages.index(page) + 1
        context["search_title"] = f"{page.title} · 第 {number} 页"
        titles = "、".join(post.post.title for post in context.get("posts", []))
        description = f"{page.title} · 第 {number} 页　{titles or description}"[:160]
    # Material's base template interpolates this attribute without autoescaping.
    page.meta["description"] = escape(description or page.title)

    if page.title == "本章导读" and page.parent:
        context["search_title"] = f"{page.parent.title} · {page.title}"
    elif page.file.src_uri == "notes/overview.md":
        context["search_title"] = "技术文档"

    cover = page.meta.get("cover_sizes", {}).get(1440, {})
    image = cover.get("url") or page.meta.get("image")
    if not image and page.meta.get("template") == "blog-post.html":
        image = _post_card(page, config)
    if origin:
        context["share_image"] = urljoin(origin, image or "assets/images/share.png")
        context["structured_data"] = _structured_data(page, context, config, origin)
    return context


on_page_context = CombinedEvent(_before_search, _page_metadata)
