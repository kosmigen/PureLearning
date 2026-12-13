"""Keep article excerpts and deployment metadata consistent."""

import re
from hashlib import blake2s
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from markupsafe import escape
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
    # Material's base template interpolates this attribute without autoescaping.
    page.meta["description"] = escape(description or page.title)

    if page.title == "本章导读" and page.parent:
        context["search_title"] = f"{page.parent.title} · {page.title}"
    elif page.file.src_uri == "notes/overview.md":
        context["search_title"] = "技术文档"
    elif context.get("pagination") and page is not page.pages[0]:
        context["search_title"] = f"{page.title} · 第 {page.pages.index(page) + 1} 页"

    cover = page.meta.get("cover_sizes", {}).get(1440, {})
    image = cover.get("url") or page.meta.get("image") or "assets/images/share.png"
    if origin:
        context["share_image"] = urljoin(origin, image)
    return context


on_page_context = CombinedEvent(_before_search, _page_metadata)
