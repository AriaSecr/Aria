"""Web search and page fetching. Uses only the standard library for fetching, so it can't break when an HTTP
package is renamed (your install has httpx2, not httpx). Redirects are followed one hop at a time and every
hop is checked BEFORE it is requested, so a public-looking page can't bounce us into localhost or your LAN."""
import asyncio
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from registry import tool, AUTO
from util import clip, url_ok


def _search(q):
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS
    res = DDGS().text(q, max_results=6)
    return "\n\n".join(f"{r['title']}\n{r['href']}\n{clip(r.get('body', ''), 240)}" for r in res) or "No results."


@tool("web", AUTO, desc="Search the web (DuckDuckGo). Returns titles, URLs and short snippets.",
      params={"query": "Search query"}, untrusted=True)
async def web_search(query: str):
    return await asyncio.to_thread(_search, query)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None            # we follow redirects ourselves, one checked hop at a time


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "head"}

    def __init__(self):
        super().__init__()
        self.parts, self.depth = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if not self.depth and data.strip():
            self.parts.append(data.strip())


def _fetch(url):
    opener = urllib.request.build_opener(_NoRedirect)
    current = url
    for _ in range(6):
        ok, why = url_ok(current)
        if not ok:
            return f"ERROR: {why} ({'redirected to a blocked address' if current != url else 'blocked'})"
        req = urllib.request.Request(current, headers={"User-Agent": "Mozilla/5.0 AriaBot"})
        try:
            resp = opener.open(req, timeout=15)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                current = urllib.parse.urljoin(current, e.headers["Location"])
                continue
            return f"ERROR: the site returned HTTP {e.code}."
        except Exception as e:
            return f"ERROR: could not fetch the page: {e}"
        with resp:
            ok, why = url_ok(resp.geturl())
            if not ok:
                return f"ERROR: {why} (final destination blocked)"
            raw = resp.read(2_000_000)
            charset = resp.headers.get_content_charset() or "utf-8"
        parser = _Text()
        parser.feed(raw.decode(charset, errors="replace"))
        return f"{current}\n{' '.join(parser.parts)}"
    return "ERROR: too many redirects."


@tool("web", AUTO, desc="Fetch a web page's readable text (no interaction). Use browser tools to click or fill things in.",
      params={"url": "Full http(s) URL"}, untrusted=True)
async def fetch_page(url: str):
    return await asyncio.to_thread(_fetch, url)
