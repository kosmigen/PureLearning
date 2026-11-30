"""Publish an RSS feed from the Material blog's published posts."""

from email.utils import format_datetime
from html import escape
from html.parser import HTMLParser
from urllib.parse import urljoin
from xml.etree.ElementTree import Element, SubElement, register_namespace, tostring

from markdown import markdown
from mkdocs.structure.files import File


_FEED_PATH = "feed_rss.xml"
_ATOM = "http://www.w3.org/2005/Atom"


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


def _summary(post, separator):
    # An unchanged post may have no rendered HTML in a dirty preview build.
    content = post.content if post.content is not None else markdown(post.markdown)
    excerpt, has_separator, _ = content.partition(separator)
    parser = _SummaryText()
    parser.feed(excerpt)
    parser.close()
    text = " ".join("".join(parser.parts).split())
    if not has_separator and len(text) > 150:
        text = text[:150].rstrip() + "…"
    return escape(text or post.title, quote=False)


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

    for post in posts:
        article_url = urljoin(config.site_url, post.url)
        item = SubElement(channel, "item")
        SubElement(item, "title").text = post.title
        SubElement(item, "link").text = article_url
        SubElement(item, "guid").text = article_url
        SubElement(item, "pubDate").text = format_datetime(post.config.date.created)
        SubElement(item, "description").text = _summary(post, blog.config.post_excerpt_separator)
        for category in post.config.categories:
            SubElement(item, "category").text = category

    files.append(File.generated(
        config, _FEED_PATH, content=tostring(rss, encoding="utf-8", xml_declaration=True),
    ))
    env.globals["blog_feed_path"] = _FEED_PATH
