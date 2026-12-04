"""Resolve playback-page links and scope mkdocs-video to marked content."""

import re
from html import escape
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

from markdown.extensions import Extension
from markdown.treeprocessors import Treeprocessor


def _start_seconds(timestamp):
    if re.fullmatch(r"[0-9]{1,8}", timestamp):
        return int(timestamp)
    parts = re.fullmatch(
        r"(?:(?P<h>[0-9]{1,5})h)?(?:(?P<m>[0-9]{1,5})m)?(?:(?P<s>[0-9]{1,5})s)?", timestamp
    )
    if parts and timestamp:
        return sum(int(parts[name] or 0) * factor for name, factor in (("h", 3600), ("m", 60), ("s", 1)))
    return 0


def player_url(url):
    try:
        link = urlsplit(url)
    except ValueError:
        return url
    if link.scheme not in {"http", "https"}:
        return url

    host = link.hostname
    if host == "open.douyin.com" and link.path == "/player/video":
        params = dict(parse_qsl(link.query, keep_blank_values=True))
        if not re.fullmatch(r"[0-9]+", params.get("vid", "")):
            return None
        params["mode"] = "pc"
        return link._replace(scheme="https", query=urlencode(params)).geturl()

    if host == "v.douyin.com":
        return None

    if host not in {
        "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
        "douyin.com", "www.douyin.com", "m.douyin.com",
        "bilibili.com", "www.bilibili.com", "m.bilibili.com",
    }:
        return url

    path = link.path.strip("/").split("/")
    params = parse_qs(link.query)

    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}:
        if host == "youtu.be" and len(path) == 1:
            video_id = path[0]
        elif path == ["watch"]:
            video_id = params.get("v", [""])[0]
        elif len(path) == 2 and path[0] in {"shorts", "live"}:
            video_id = path[1]
        else:
            return url
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            fragment_time = parse_qs(link.fragment).get("t", [""])
            timestamp = params.get("t", params.get("start", fragment_time))[0]
            seconds = _start_seconds(timestamp)
            player = f"https://www.youtube.com/embed/{video_id}"
            return f"{player}?start={seconds}" if seconds else player

    elif host in {"douyin.com", "www.douyin.com", "m.douyin.com"}:
        if len(path) == 2 and path[0] == "video":
            video_id = path[1]
        else:
            video_id = params.get("modal_id", [""])[0]
        if re.fullmatch(r"[0-9]+", video_id):
            return f"https://open.douyin.com/player/video?vid={video_id}&autoplay=0&mode=pc"
        return None

    elif len(path) == 2 and path[0] == "video":
        video_id = path[1]
        if re.fullmatch(r"BV[0-9A-Za-z]{10}", video_id):
            player_params = {"bvid": video_id}
        elif re.fullmatch(r"av[0-9]+", video_id):
            player_params = {"aid": video_id[2:]}
        else:
            return url
        player_params["autoplay"] = "0"
        for key in ("p", "t"):
            value = params.get(key, [""])[0]
            if re.fullmatch(r"[0-9]+", value):
                player_params[key] = value
        return f"https://player.bilibili.com/player.html?{urlencode(player_params)}"

    return url


class VideoURLs(Treeprocessor):
    def __init__(self, md, marker):
        super().__init__(md)
        self.marker = marker

    def run(self, root):
        for parent in root.iter():
            for image in parent.findall("img"):
                src = image.get("src")
                if not src or image.get("alt") != self.marker:
                    continue

                destination = player_url(src)
                if destination is not None:
                    image.set("src", destination)
                    continue

                image.text = image.get("title") or "在抖音打开"
                image.attrib.clear()
                if parent.tag == "a":
                    image.tag = "span"
                else:
                    image.tag = "a"
                    image.set("href", src)


class VideoURLExtension(Extension):
    def __init__(self, marker):
        super().__init__()
        self.marker = marker

    def extendMarkdown(self, md):
        # Run after Markdown has created image and attribute nodes.
        md.treeprocessors.register(VideoURLs(md, self.marker), "video_urls", 6)


def on_config(config):
    plugin = config.plugins.get("mkdocs-video")
    if plugin is None:
        return

    render_video = plugin.on_page_content
    handlers = config.plugins.events["page_content"]
    if render_video not in handlers:
        return

    video_marker = plugin.config["mark"]
    config.markdown_extensions.append(VideoURLExtension(video_marker))

    # mkdocs-video 1.5.0 tries to parse empty pages and rewrites unrelated HTML.
    marker = f'alt="{escape(video_marker)}"'

    def render_if_video(html, **kwargs):
        if marker not in html:
            return html
        return render_video(html, **kwargs)

    handlers[handlers.index(render_video)] = render_if_video
