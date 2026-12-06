#!/usr/bin/env python3
"""Reads local parish and venue websites each morning and saves their
Christmas music notices to notices/parish-notices.md.

Many parish sites are plain http, use a welcome ("enter site") page, or only
put events in a PDF newsletter, which Claude's own web reader can't open.
GitHub can, so this saves what they say, and the Monday/Thursday Claude update
reads the file from the repo and adds anything new to events.json.
"""
import datetime as dt
import html
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from html.parser import HTMLParser

OUT = "notices/parish-notices.md"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# Name, start page. Add sites here; plain http is fine.
SITES = [
    ("St Jude the Apostle, Templeogue (Willington)", "http://www.stjudesparish.net/"),
    ("St Pius X, Templeogue", "https://stpiusx.ie/"),
    ("Holy Spirit, Greenhills", "https://holyspiritparishgreenhills.ie/"),
    ("St Joseph's, Terenure", "https://stjosephsterenure.com/"),
    ("Kimmage Manor Parish", "https://www.kimmagemanorparish.org/"),
    ("Crumlin Parish (St Agnes)", "https://www.crumlinparish.ie/"),
    ("Holy Spirit, Ballyroan", "https://ballyroanparish.ie/"),
    ("Rathfarnham Parish", "https://www.rathfarnhamparish.ie/"),
    ("St Thérèse, Mount Merrion", "https://www.mountmerrionparish.ie/"),
    ("Rathgar Festivals", "https://rathgarfestivals.wordpress.com/"),
    ("Knocklyon Concert Band", "https://www.knocklyonconcertband.ie/"),
    ("Church of the Assumption, Walkinstown", "https://www.walkinstownparish.ie/"),
    ("Christ Church Rathgar (Presbyterian)", "https://christchurchrathgar.org/"),
    ("Rathgar Methodist Church", "https://rathgar.hubb.church/"),
]

KEYWORDS = re.compile(
    r"carol|christmas concert|christmas music|concert|nativity|choir|candlelight|"
    r"messiah|hallelujah|festive music|lessons and carols|christmas show|panto",
    re.I)
FOLLOW = re.compile(r"enter|christmas|carol|newsletter|bulletin|news|events?|what.?s.?on|notices", re.I)
MAX_FOLLOW = 6


class TextAndLinks(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "td", "h1", "h2", "h3", "h4", "h5", "h6",
             "section", "article", "table", "ul", "ol", "header", "footer"}

    def __init__(self):
        super().__init__()
        self.parts, self.links, self.skip = [], [], 0
        self._href, self._text = None, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        if tag in self.BLOCK:
            self.parts.append("\n")
        if tag in ("a", "area") and a.get("href"):
            self._href, self._text = a["href"], [a.get("alt") or ""]

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")
        if tag in ("a", "area") and self._href:
            self.links.append((self._href, " ".join(self._text).strip()))
            self._href = None

    def handle_startendtag(self, tag, attrs):
        a = dict(attrs)
        if tag == "area" and a.get("href"):
            self.links.append((a["href"], a.get("alt") or ""))
        if tag == "br":
            self.parts.append("\n")

    def handle_data(self, data):
        if self.skip:
            return
        self.parts.append(data)
        if self._href is not None:
            self._text.append(data)


def fetch(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-IE,en"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.geturl(), r.headers.get_content_type(), r.read(6_000_000)


def pdf_text(data: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        try:
            # Normal reading order (columns one after another), joined into paragraphs.
            raw = subprocess.run(["pdftotext", f.name, "-"], capture_output=True,
                                 text=True, timeout=60).stdout
            paras = [re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n", raw)]
            return "\n".join(p for p in paras if p)
        except Exception:
            return ""


def notices(text: str) -> list[str]:
    out = []
    for raw in re.split(r"\n\s*\n|\n", text):
        line = re.sub(r"\s+", " ", html.unescape(raw)).strip()
        if 20 <= len(line) <= 700 and KEYWORDS.search(line) \
                and (re.search(r"\d", line) or len(line) > 60):
            out.append(line)
    seen, unique = set(), []
    for line in out:
        if line not in seen:
            seen.add(line)
            unique.append(line)
    return unique


def read_page(url: str):
    final, ctype, body = fetch(url)
    if ctype == "application/pdf" or final.lower().endswith(".pdf"):
        return final, pdf_text(body), []
    p = TextAndLinks()
    p.feed(body.decode("utf-8", "ignore"))
    links = [(urllib.parse.urljoin(final, h), t) for h, t in p.links]
    return final, "".join(p.parts), links


def main() -> int:
    sections, status = [], []
    for name, start in SITES:
        host = urllib.parse.urlparse(start).netloc.replace("www.", "")
        try:
            final, text, links = read_page(start)
        except Exception as e:
            status.append(f"{name}: couldn't open ({type(e).__name__})")
            continue
        found = [(final, notices(text))]
        follow, seen = [], {final, start}
        for href, label in links:
            if urllib.parse.urlparse(href).netloc.replace("www.", "") != host or href in seen:
                continue
            if FOLLOW.search(label) or FOLLOW.search(urllib.parse.urlparse(href).path):
                seen.add(href)
                follow.append(href)
        pdfs = []
        for href in follow[:MAX_FOLLOW]:
            try:
                f2, t2, links2 = read_page(href)
                found.append((f2, notices(t2)))
                # Newsletter pages usually link this week's PDF: read the newest couple.
                for h2, label2 in links2:
                    if h2.lower().split("?")[0].endswith(".pdf") and h2 not in seen \
                            and re.search(r"newsletter|bulletin|weekend|sunday|advent|christmas|december|20\d\d", h2 + " " + label2, re.I):
                        seen.add(h2)
                        pdfs.append(h2)
            except Exception:
                pass
        # PDFs linked straight from the start page too.
        for href, label in links:
            if href.lower().split("?")[0].endswith(".pdf") and href not in seen \
                    and re.search(r"newsletter|bulletin|christmas|carol|december", href + " " + label, re.I):
                seen.add(href)
                pdfs.insert(0, href)
        for href in pdfs[:3]:
            try:
                f3, t3, _ = read_page(href)
                found.append((f3, notices(t3)))
            except Exception:
                pass
        lines = sum(len(n) for _, n in found)
        status.append(f"{name}: {lines} notice lines from {len(found)} pages")
        body = [f"## {name}"]
        for page, items in found:
            if items:
                body.append(f"\nFrom {page}")
                body.extend(f"- {i}" for i in items)
        if len(body) > 1:
            sections.append("\n".join(body))

    print("\n".join(status))
    content = ("# Parish and local venue notices\n\n"
               "Christmas music notices copied each morning by the link checker from local sites "
               "that Claude's web reader can't open. Read by the Monday/Thursday update.\n\n"
               + "\n\n".join(sections)
               + "\n\n## Sites checked\n" + "\n".join(f"- {s}" for s in status) + "\n")

    old = open(OUT, encoding="utf-8").read() if os.path.exists(OUT) else ""
    old_body = old.split("\n", 1)[1] if old.startswith("Updated:") else old
    if old_body != content:
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            f.write(f"Updated: {dt.date.today().isoformat()}\n" + content)
        print("Notices changed.")
    else:
        print("Notices unchanged.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
