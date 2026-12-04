"""Caption standalone Markdown images and lazy-load remote images."""

from xml.etree import ElementTree as ET

from markdown.extensions import Extension
from markdown.treeprocessors import Treeprocessor


class ImageCaptions(Treeprocessor):
    def __init__(self, md, video_marker):
        super().__init__(md)
        self.video_marker = video_marker

    def run(self, root):
        def visit(parent, in_figure=False):
            for element in list(parent):
                if element.tag == "img" and element.get("src", "").lower().startswith(("https://", "http://", "//")):
                    element.attrib.setdefault("loading", "lazy")
                    element.attrib.setdefault("decoding", "async")

                if not in_figure and element.tag == "p" and len(element) == 1 and not (element.text or "").strip():
                    child = element[0]
                    image = child if child.tag == "img" else (
                        child[0] if child.tag == "a" and len(child) == 1
                        and not (child.text or "").strip() else None
                    )
                    if image is not None and image.tag == "img" and not (child.tail or "").strip() and not (image.tail or "").strip():
                        caption = image.get("alt", "").strip()
                        if caption and caption != self.video_marker and not image.get("align"):
                            element.tag = "figure"
                            element.set("class", (element.get("class", "") + " kb-image").strip())
                            ET.SubElement(element, "figcaption").text = caption
                visit(element, in_figure or element.tag == "figure")
        visit(root)


class CaptionExtension(Extension):
    def __init__(self, video_marker=None):
        super().__init__()
        self.video_marker = video_marker

    def extendMarkdown(self, md):
        md.treeprocessors.register(ImageCaptions(md, self.video_marker), "image_captions", 7)


def on_config(config):
    video_plugin = config.plugins.get("mkdocs-video")
    video_marker = video_plugin.config["mark"] if video_plugin is not None else None
    config.markdown_extensions.append(CaptionExtension(video_marker))
