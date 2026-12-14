"""Inspect the public sitemap with an optional short-lived Search Console token."""
import json
import os
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree


def urls(xml, origin):
    namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    root = ElementTree.fromstring(xml)
    return sorted({node.text for node in root.iter(namespace + "loc")
                   if node.text and node.text.startswith(origin)})


def inspect(url, site, token):
    request = Request(
        "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
        data=json.dumps({"inspectionUrl": url, "siteUrl": site, "languageCode": "zh-CN"}).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=20) as response:
        return json.load(response)["inspectionResult"]["indexStatusResult"]


def main():
    site = os.environ["GSC_PROPERTY"]
    token = os.environ["GSC_ACCESS_TOKEN"]
    origin = os.environ["SITE_ORIGIN"].rstrip("/") + "/"
    if urlsplit(origin).scheme != "https":
        raise ValueError("Expected an HTTPS origin")
    with urlopen(origin + "sitemap.xml", timeout=20) as response:
        pages = urls(response.read(), origin)
    if not pages:
        raise ValueError("No public URLs in sitemap")
    pending = []
    for url in pages:
        status = inspect(url, site, token)
        if status.get("verdict") != "PASS":
            pending.append((url, status.get("coverageState", "未确认")))
    print(f"已检查 {len(pages)} 个网址，{len(pending)} 个需要复核。")
    for url, state in pending:
        print(f"::warning::{url} — {state}")


if __name__ == "__main__":
    main()
