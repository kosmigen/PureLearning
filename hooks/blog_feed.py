"""Publish an RSS feed from the Material blog's published posts."""

from email.utils import format_datetime
from html import escape
from html.parser import HTMLParser
from urllib.parse import urljoin
from xml.etree.ElementTree import Element, SubElement, register_namespace, tostring

from mkdocs.structure.files import File


_FEED_PATH = "feed_rss.xml"
_ATOM = "http://www.w3.org/2005/Atom"
_CONTENT = "http://purl.org/rss/1.0/modules/content/"
_URL_ATTRIBUTES = {"href", "src", "poster"}


class _SummaryText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = None

    def handle_starttag(self, tag, attrs):
        if tag in {"h1", "script", "style"}:
            self.hidden = tag
        elif tag == "br":
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None
        elif tag in {"p", "li", "pre", "blockquote"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if self.hidden is None:
            self.parts.append(data)


class _AbsoluteURLs(HTMLParser):
    def __init__(self, article_url):
        super().__init__(convert_charrefs=False)
        self.article_url = article_url
        self.parts = []

    def _write_tag(self, tag, attrs, ending):
        resolved = [
            (name, urljoin(self.article_url, value)) if name in _URL_ATTRIBUTES and value
            else (name, value)
            for name, value in attrs
        ]
        if resolved == attrs:
            self.parts.append(self.get_starttag_text())
            return
        attributes = "".join(
            f' {name}="{escape(value)}"' if value is not None else f" {name}"
            for name, value in resolved
        )
        self.parts.append(f"<{tag}{attributes}{ending}")

    def handle_starttag(self, tag, attrs):
        self._write_tag(tag, attrs, ">")

    def handle_startendtag(self, tag, attrs):
        self._write_tag(tag, attrs, " />")

    def handle_endtag(self, tag):
        self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        self.parts.append(data)

    def handle_entityref(self, name):
        self.parts.append(f"&{name};")

    def handle_charref(self, name):
        self.parts.append(f"&#{name};")

    def handle_comment(self, data):
        self.parts.append(f"<!--{data}-->")


def _summary(content, title, separator):
    excerpt, has_separator, _ = content.partition(separator)
    parser = _SummaryText()
    parser.feed(excerpt)
    parser.close()
    text = " ".join("".join(parser.parts).split())
    if not has_separator and len(text) > 150:
        text = text[:150].rstrip() + "…"
    return escape(text or title, quote=False)


def _full_content(post, article_url, site_url, separator):
    parser = _AbsoluteURLs(article_url)
    if cover := post.meta.get("image"):
        source = escape(urljoin(site_url, cover))
        alt = escape(post.meta.get("image_alt") or "")
        parser.parts.append(f'<p><img src="{source}" alt="{alt}"></p>\n')
    parser.feed(post.content.replace(separator, "", 1))
    parser.close()
    return "".join(parser.parts)


def on_env(env, *, config, files):
    blog = config.plugins.get("material/blog")
    if not config.site_url or not blog or not blog.config.enabled:
        return

    posts = sorted(
        (post for post in blog.blog.posts if not post.config.draft),
        key=lambda post: post.config.date.created,
        reverse=True,
    )[:20]

    register_namespace("atom", _ATOM)
    register_namespace("content", _CONTENT)
    rss = Element("rss", version="2.0")
    channel = SubElement(rss, "channel")
    SubElement(channel, "title").text = f"{config.site_name[0].upper() + config.site_name[1:]}"
    SubElement(channel, "link").text = urljoin(config.site_url, blog.blog.url)
    SubElement(channel, "description").text = "I too am not a bit tamed, I too am untranslatable, I sound my barbaric yawp over the roofs of the world."
    SubElement(channel, "language").text = config.theme["language"]
    SubElement(channel, f"{{{_ATOM}}}link", {
        "href": urljoin(config.site_url, _FEED_PATH),
        "rel": "self",
        "type": "application/rss+xml",
    })

    separator = blog.config.post_excerpt_separator
    for post in posts:
        # A dirty preview build may skip rendering an unchanged post.
        if post.content is None:
            post.render(config, files)
        article_url = urljoin(config.site_url, post.url)
        item = SubElement(channel, "item")
        SubElement(item, "title").text = post.title
        SubElement(item, "link").text = article_url
        SubElement(item, "guid").text = article_url
        SubElement(item, "pubDate").text = format_datetime(post.config.date.created)
        SubElement(item, "description").text = _summary(post.content, post.title, separator)
        SubElement(item, f"{{{_CONTENT}}}encoded").text = _full_content(
            post, article_url, config.site_url, separator,
        )
        for category in post.config.categories:
            SubElement(item, "category").text = category

    # Existing readers may still poll the original subscription URL.
    content = tostring(rss, encoding="utf-8", xml_declaration=True)
    for path in (_FEED_PATH, "feed_rss_created.xml"):
        files.append(File.generated(config, path, content=content))
    env.globals["blog_feed_path"] = _FEED_PATH
