"""
Daily German News Source Fetcher (Phase 3 ready).
Pulls live headlines & summaries from Tagesschau API and Deutsche Welle (DW) RSS feeds
for automated daily A2->B1 episode generation.
"""
from __future__ import annotations

import json
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any


TAGESSCHAU_API = "https://www.tagesschau.de/api2u/news/?regions=2"  # Bayern (Munich) + national
DW_RSS_DE = "https://rss.dw.com/rdf/rss-de-all"


@dataclass
class NewsItem:
    source: str
    title: str
    summary: str
    url: str
    date: str


def fetch_tagesschau(limit: int = 5) -> list[NewsItem]:
    req = urllib.request.Request(TAGESSCHAU_API, headers={"User-Agent": "DePodcastStudio/1.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
    items: list[NewsItem] = []
    for entry in data.get("news", [])[:limit]:
        items.append(
            NewsItem(
                source="Tagesschau",
                title=entry.get("title", ""),
                summary=entry.get("firstSentence", ""),
                url=entry.get("detailsweb", ""),
                date=entry.get("date", ""),
            )
        )
    return items


def fetch_dw_rss(limit: int = 5) -> list[NewsItem]:
    req = urllib.request.Request(DW_RSS_DE, headers={"User-Agent": "DePodcastStudio/1.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        xml_bytes = resp.read()
    root = ET.fromstring(xml_bytes)
    ns = {"rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#", "rss": "http://purl.org/rss/1.0/", "dc": "http://purl.org/dc/elements/1.1/"}
    items: list[NewsItem] = []
    for item in root.findall(".//rss:item", ns)[:limit]:
        title = (item.findtext("rss:title", default="", namespaces=ns) or "").strip()
        desc = (item.findtext("rss:description", default="", namespaces=ns) or "").strip()
        link = (item.findtext("rss:link", default="", namespaces=ns) or "").strip()
        date = (item.findtext("dc:date", default="", namespaces=ns) or "").strip()
        items.append(NewsItem(source="DW", title=title, summary=desc, url=link, date=date))
    return items


if __name__ == "__main__":
    for fn in (fetch_tagesschau, fetch_dw_rss):
        try:
            for ni in fn(3):
                print(f"[{ni.source}] {ni.title}\n  {ni.summary}\n  {ni.url}\n")
        except Exception as e:
            print(f"Fetch failed ({fn.__name__}): {e}")
