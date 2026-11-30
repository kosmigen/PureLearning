"""Publish dated snapshots, their archive, and the latest Now page."""

from datetime import date
from pathlib import PurePosixPath
import posixpath
import re
from urllib.parse import urlsplit, urlunsplit

from markdown.extensions import Extension
from markdown.treeprocessors import Treeprocessor

from mkdocs.exceptions import ConfigurationError
from mkdocs.plugins import event_priority
from mkdocs.utils.meta import get_data


_NOW_INDEX = "now/index.md"
_NOW_ARCHIVE = "now/archive.md"
_RECENT_COUNT = 3


class NowRelativeLinks(Treeprocessor):
    def __init__(self, md, source, target):
        super().__init__(md)
        self.source = posixpath.dirname(source)
        self.target = posixpath.dirname(target)

    def run(self, root):
        for element in root.iter():
            key = "href" if element.tag == "a" else "src" if element.tag == "img" else None
            url = element.get(key) if key else None
            if not url:
                continue
            parts = urlsplit(url)
            if parts.scheme or parts.netloc or not parts.path or url.startswith(("/", "\\")):
                continue
            path = posixpath.relpath(posixpath.join(self.source, parts.path), self.target)
            element.set(key, urlunsplit(parts._replace(path=path)))


class NowLinksExtension(Extension):
    def __init__(self, config):
        super().__init__()
        self.site_config = config

    def extendMarkdown(self, md):
        page = self.site_config._current_page
        entry = page.meta.get("now_entry") if page else None
        if page and page.meta.get("now_is_index") and entry:
            # Resolve copied Markdown from its original directory before MkDocs
            # validates links and converts them to published URLs (priority 0).
            md.treeprocessors.register(
                NowRelativeLinks(md, entry["source"], page.file.src_uri), "now_links", 1
            )


def on_config(config):
    config.markdown_extensions.append(NowLinksExtension(config))


@event_priority(100)
def on_files(files, *, config):
    entries = []
    dates = {}
    for file in list(files):
        path = PurePosixPath(file.src_uri)
        if not path.is_relative_to("now") or not file.is_documentation_page() or file.src_uri in (_NOW_INDEX, _NOW_ARCHIVE):
            continue

        try:
            match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", path.stem)
            if not match:
                raise ValueError
            published = date(*(int(part) for part in match.groups()))
        except ValueError as error:
            raise ConfigurationError(f"{file.src_uri}: Now 文件请使用 YYYY-MM-DD.md 命名。") from error

        markdown, metadata = get_data(file.content_string)
        draft = metadata.get("draft", False)
        if not isinstance(draft, bool):
            raise ConfigurationError(f"{file.src_uri}: draft 必须是 true 或 false。")
        if draft:
            # Remove drafts before navigation, search and output are generated.
            files.remove(file)
            continue

        if published in dates:
            raise ConfigurationError(
                f"Now 日期重复：{dates[published]} 与 {file.src_uri} 都是 {published.isoformat()}。"
            )
        dates[published] = file.src_uri

        title = metadata.get("title", published.isoformat())
        if not isinstance(title, str) or not title.strip():
            raise ConfigurationError(f"{file.src_uri}: title 必须是非空文本。")
        entries.append({
            "source": file.src_uri,
            "url": file.url,
            "date": published.isoformat(),
            "title": title,
            "markdown": markdown,
        })

    # Recreate this list on every build so serving also picks up deletions/drafts.
    config.extra["_now_entries"] = sorted(entries, key=lambda entry: entry["date"], reverse=True)


@event_priority(100)
def on_page_markdown(markdown, *, page, config, files):
    source = page.file.src_uri
    if not PurePosixPath(source).is_relative_to("now"):
        return

    entries = config.extra["_now_entries"]
    page.meta["hide"] = ["navigation", "toc"]
    if source == _NOW_ARCHIVE:
        years = {}
        for entry in entries:
            year, month, _ = entry["date"].split("-")
            years.setdefault(year, {}).setdefault(month, []).append(entry)
        page.meta.update(template="now-archive.html", now_archive_years=years)
        return

    archive = files.get_file_from_path(_NOW_ARCHIVE)
    page.meta.update({
        "template": "now.html",
        "now_archive_url": archive.url if archive else None,
        "now_is_index": source == _NOW_INDEX,
        "now_total": len(entries),
    })
    if source == _NOW_INDEX:
        if entries:
            page.meta.update(now_entry=entries[0], now_recent=entries[1:_RECENT_COUNT + 1])
            return entries[0]["markdown"]
        return

    current = next(entry for entry in entries if entry["source"] == source)
    page.meta.update(now_entry=current, now_recent=entries[:_RECENT_COUNT])
    if current == entries[0]:
        # The latest entry is searchable at /now/ and also keeps its permalink.
        search = page.meta.get("search") or {}
        page.meta["search"] = {**search, "exclude": True}
