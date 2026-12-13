"""Build cached WebP covers, footer thumbnails and responsive article images."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import blake2s
from html import unescape
from http.client import HTTPException
from io import BytesIO
import logging
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

from mkdocs.plugins import event_priority
from mkdocs.structure.files import File
from mkdocs.utils import get_relative_url
from PIL import Image, ImageOps


log = logging.getLogger("mkdocs.hooks.blog_thumbnails")
_MAX_DOWNLOAD = 20 * 1024 * 1024
# Match Markdown's serialized images only. Leave hand-sized and responsive tags alone.
_IMAGE = re.compile(r'<img\b(?![^>]*\s(?:width|height|srcset|sizes)=)[^>]*?\ssrc="(?P<src>[^"]+)"[^>]*>')
_FORMATS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def _image_key(src, page_url=""):
    url = urlsplit(unescape(src))
    if url.scheme not in ("", "https", "http") or Path(url.path).suffix.lower() not in _FORMATS:
        return None
    if url.netloc:
        return url._replace(scheme=url.scheme or "https", fragment="").geturl()
    return unquote(urljoin("/" + page_url, url.path)).lstrip("/")


def _download(url):
    request = Request(url, headers={"User-Agent": "kosmigen-site-builder/1.0"})
    with urlopen(request, timeout=15) as response:
        data = response.read(_MAX_DOWNLOAD + 1)
    if len(data) > _MAX_DOWNLOAD:
        raise ValueError("image exceeds 20 MiB")
    return data


def _encode(original, width, path):
    if width == 112:
        image = ImageOps.fit(original, (112, 112), Image.Resampling.LANCZOS)
    else:
        width = min(width, original.width)
        height = max(1, round(original.height * width / original.width))
        image = original.resize((width, height), Image.Resampling.LANCZOS)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            image.save(temp, format="WEBP", quality=85)
            temp.close()
            Path(temp.name).replace(path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def _variants(key, widths, cache, local):
    # A cache directory is keyed by URL for remote images and content for local ones.
    data = local.content_bytes if local else None
    digest = blake2s(data if data is not None else key.encode(), digest_size=16).hexdigest()
    folder = cache / digest
    folder.mkdir(parents=True, exist_ok=True)
    paths = {width: folder / f"{width}.webp" for width in widths}
    missing = [width for width, path in paths.items() if not path.exists()]
    if missing:
        if data is None:
            data = _download(key)
        with Image.open(BytesIO(data)) as original:
            if getattr(original, "is_animated", False):
                return {}
            # Downsample JPEGs in the decoder before allocating the full pixel buffer.
            original.draft("RGB", (max(widths), max(widths)))
            if original.width * original.height > 50_000_000:
                raise ValueError("image exceeds 50 megapixels after decoding")
            ImageOps.exif_transpose(original, in_place=True)
            for width in missing:
                _encode(original, width, paths[width])

    variants = {}
    for width, path in paths.items():
        with Image.open(path) as image:
            variants[width] = (path, image.width, image.height)
    return variants


def _prepare_images(requests, config, files):
    cache = Path(config.config_file_path).parent / ".cache" / "responsive-images" / "v1"
    local_files = {}
    for file in files.media_files():
        if file.inclusion.is_included():
            local_files[file.src_uri] = local_files[unquote(file.url)] = file

    def prepare(key):
        local = local_files.get(key)
        if local is None and not urlsplit(key).netloc:
            return {}
        try:
            return _variants(key, requests[key], cache, local)
        except (OSError, HTTPException, ValueError, Image.DecompressionBombError) as error:
            if isinstance(error, HTTPError):
                error.close()
            log.info("图片优化失败，保留原图 %s (%s)", key, error)
            return {}

    images = {}
    # Only the main thread modifies MkDocs' shared file collection.
    with ThreadPoolExecutor(max_workers=4) as pool:
        for key, variants in zip(requests, pool.map(prepare, requests)):
            if not variants:
                continue
            images[key] = {}
            for width, (path, actual_width, height) in variants.items():
                digest = blake2s(path.read_bytes(), digest_size=12).hexdigest()
                url = f"assets/images/responsive/{digest}.webp"
                if files.get_file_from_path(url) is None:
                    files.append(File.generated(config, url, abs_src_path=str(path)))
                images[key][width] = {"url": url, "width": actual_width, "height": height}
    return images


def _responsive_html(markup, page_url, images):
    def replace(match):
        src = match["src"]
        variants = images.get(_image_key(src, page_url))
        if not variants or 1440 not in variants:
            return match[0]
        large, mobile = variants[1440], variants[800]
        fragment = "#" + src.split("#", 1)[1] if "#" in src else ""
        large_url = get_relative_url(large["url"], page_url) + fragment
        attrs = f'src="{large_url}" width="{large["width"]}" height="{large["height"]}"'
        if mobile["width"] < large["width"]:
            mobile_url = get_relative_url(mobile["url"], page_url) + fragment
            attrs += f' srcset="{mobile_url} {mobile["width"]}w, {large_url} {large["width"]}w"'
            attrs += ' sizes="(max-width: 768px) calc(100vw - 48px), 800px"'
        return match[0].replace(f'src="{src}"', attrs, 1)

    return _IMAGE.sub(replace, markup)


@event_priority(-10)
def on_env(env, *, config, files):
    """Optimize published pages after creating RSS with the original full-size images."""
    blog = config.plugins.get("material/blog")
    posts = sorted(
        (post for post in blog.blog.posts if not post.config.draft),
        key=lambda post: post.config.date.created,
        reverse=True,
    ) if blog and blog.config.enabled else []
    requests = {}
    for index, post in enumerate(posts):
        key = _image_key(post.meta.get("image") or "")
        if key:
            widths = requests.setdefault(key, set())
            widths.update((640, 800, 1440))
            if index < 3 and not post.meta.get("thumbnail"):
                widths.add(112)

    pages = [file.page for file in files.documentation_pages()
             if file.page and file.page.content and "<img " in file.page.content]
    for page in pages:
        for match in _IMAGE.finditer(page.content):
            if key := _image_key(match["src"], page.url):
                requests.setdefault(key, set()).update((800, 1440))

    images = _prepare_images(requests, config, files)
    for page in pages:
        page.content = _responsive_html(page.content, page.url, images)
    # Material renders excerpts again relative to each archive or listing.
    env.filters["responsive_images"] = lambda markup, url: _responsive_html(markup, url, images)

    recent = []
    for index, post in enumerate(posts):
        src = post.meta.get("image")
        cover = images.get(_image_key(src or ""), {})
        post.meta["cover_sizes"] = cover
        if index < 3:
            thumbnail = post.meta.get("thumbnail") or cover.get(112, {}).get("url") or src
            recent.append((post, thumbnail))
    env.globals["footer_recent_posts"] = recent
