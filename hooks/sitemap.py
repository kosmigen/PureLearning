"""Use source changes instead of the deployment date in sitemap.xml."""

import logging
import subprocess


log = logging.getLogger("mkdocs.hooks.sitemap")


def _git_dates(docs_dir):
    def git(*args):
        return subprocess.check_output(
            ["git", *args], cwd=docs_dir, stderr=subprocess.PIPE, text=True, errors="replace"
        )

    try:
        shallow = git("rev-parse", "--is-shallow-repository").strip() == "true"
        # A shallow boundary looks like a commit adding every file in the tree.
        options = ["--min-parents=1"] if shallow else []
        history = git("log", "--relative", "--name-only", "--no-renames", "-z",
                      "--format=:%cs", *options, "--", ".")
    except (OSError, subprocess.CalledProcessError):
        log.info("无法读取 Git 记录，站点地图仅使用已知的内容日期。")
        return {}

    dates = {}
    day = None
    for entry in history.split("\0"):
        if entry.startswith(":") and len(entry) == 11:
            day = entry[1:]
        elif day and entry.endswith(".md"):
            dates.setdefault(entry.removeprefix("\n"), day)
    return dates


def on_template_context(context, *, template_name, config):
    if template_name != "sitemap.xml":
        return

    dates = _git_dates(config.docs_dir)
    blog = config.plugins.get("material/blog")
    if blog and blog.config.enabled:
        posts = [post for post in blog.blog.posts if not post.config.draft]
        for post in posts:
            date = post.config.date.updated or post.config.date.created
            dates.setdefault(post.file.src_uri, date.date().isoformat())

        # Blog views are generated from their own page of published posts.
        for view in [blog.blog, *blog.blog.views]:
            view_date = dates.get(view.file.src_uri, "")
            per_page = blog.config.pagination_per_page
            for index, page in enumerate(view.pages or [view]):
                start = index * per_page
                visible = view.posts[start:start + per_page] if view.pages else view.posts
                changes = [dates.get(post.file.src_uri, "") for post in visible]
                dates[page.file.src_uri] = max([view_date, *changes])
        dates["blog/tags.md"] = max(
            [dates.get("blog/tags.md", ""), *(dates[post.file.src_uri] for post in posts)]
        )

    entries = config.extra.get("_now_entries", [])
    for entry in entries:
        dates.setdefault(entry["source"], entry["date"])
    if entries:
        latest = entries[0]
        for path in ("now/index.md", "now/archive.md"):
            sources = entries if path == "now/archive.md" else [latest]
            dates[path] = max(dates.get(path, ""), *(dates[item["source"]] for item in sources))

    context["sitemap_dates"] = dates
