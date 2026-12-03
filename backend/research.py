"""Research tools: web search and GitHub repo reading (no API keys needed).

The agent uses these to ground its answers in real sources instead of
guessing: search the web for a topic, read a public GitHub repo (README +
file list), and trace a website link back to its GitHub repo. Everything
here uses only the Python standard library (urllib + re + json), so there
is nothing extra to install and no paid search API is required.

Public GitHub repos need no token. Private repos return a clear error
instead of a guessed answer.
"""

import base64
import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from tools import _log

_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
_HTTP_TIMEOUT = 20
_GITHUB_API = "https://api.github.com"


def _fetch_text(url: str, accept: str = "*/*") -> str:
    """Fetch a URL and return its text, or an empty string on failure."""
    request = urllib.request.Request(
        url, headers={"User-Agent": _USER_AGENT, "Accept": accept}
    )
    try:
        with urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT) as response:
            return response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        _log("research FETCH FAIL", f"{url} -> HTTP {error.code}")
        return ""
    except Exception as error:  # noqa: BLE001 - report any fetch failure plainly
        _log("research FETCH FAIL", f"{url} -> {error}")
        return ""


def _fetch_json(url: str):
    """Fetch a URL and parse it as JSON; returns None on failure.

    For GitHub API URLs, sends a GITHUB_TOKEN (from the .env) when one
    is set: unauthenticated GitHub calls are limited to 60/hour per IP
    (shared IPs hit it fast), while an authenticated call gets
    5,000/hour. Without a token the call still works, just with the
    lower limit. A classic personal access token with no scopes is
    enough for public repos.
    """
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "application/vnd.github+json",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token and url.startswith(_GITHUB_API):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as error:
        _log("research JSON FAIL", f"{url} -> HTTP {error.code}")
        return None
    except Exception as error:  # noqa: BLE001 - report any fetch failure plainly
        _log("research JSON FAIL", f"{url} -> {error}")
        return None


def web_search(query: str, max_results: int = 5) -> str:
    """Search the web (free, no key) and return top results.

    Tries DuckDuckGo HTML, then DuckDuckGo Lite, then Bing HTML, and
    returns the first source that yields results. Each result is one
    line: title - URL, plus a snippet when present. Datacenter IPs are
    sometimes bot-checked by DuckDuckGo; Bing is the fallback for that.
    """
    encoded = urllib.parse.quote_plus(query)
    sources = (
        (
            f"https://html.duckduckgo.com/html/?q={encoded}",
            re.compile(
                r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>'
                r".{0,600}?class=\"result__snippet\"[^>]*>(.*?)</a>",
                re.DOTALL,
            ),
        ),
        (
            f"https://lite.duckduckgo.com/lite/?q={encoded}",
            re.compile(
                r'class="result-link"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                re.DOTALL,
            ),
        ),
        (
            f"https://www.bing.com/search?q={encoded}",
            re.compile(
                r'<h2><a[^>]*href="([^"]+)"[^>]*>(.*?)</a></h2>',
                re.DOTALL,
            ),
        ),
    )
    for endpoint, pattern in sources:
        page = _fetch_text(endpoint, accept="text/html")
        if not page:
            continue
        found = pattern.findall(page)
        if not found:
            continue
        lines = [f"Web search results for {query!r}:"]
        for item in found[:max_results]:
            href = item[0]
            title = html.unescape(re.sub(r"<[^>]+>", "", item[1])).strip()
            snippet = ""
            if len(item) > 2:
                snippet = html.unescape(
                    re.sub(r"<[^>]+>", "", item[2])
                ).strip()
            url = urllib.parse.unquote(href)
            lines.append(f"- {title} — {url}")
            if snippet:
                lines.append(f"  {snippet}")
        _log("web_search", f"{query!r} -> {min(len(found), max_results)} results")
        return "\n".join(lines)
    return (
        f"Web search for {query!r} returned no results "
        "(all search sources were unreachable or blocked)."
    )


def _parse_repo(repo: str):
    """Turn a repo URL or 'owner/repo' slug into (owner, repo), or None."""
    repo = repo.strip()
    match = re.search(
        r"github\.com/([^/\s?#]+)/([^/\s?#.]+)", repo, flags=re.IGNORECASE
    )
    if match:
        return match.group(1), match.group(2)
    match = re.fullmatch(r"([^/\s]+)/([^/\s]+)", repo)
    if match:
        return match.group(1), match.group(2)
    return None


def read_github_repo(repo: str, max_files: int = 20) -> str:
    """Read a PUBLIC GitHub repo: its README plus its top-level file list.

    Takes a repo URL (https://github.com/owner/repo) or an owner/repo slug.
    Uses the public GitHub API with no token. Private or missing repos
    return a clear error instead of a guessed answer.
    """
    parsed = _parse_repo(repo)
    if parsed is None:
        return (
            f"Could not understand the repo {repo!r}. "
            "Give a GitHub URL or an owner/repo slug."
        )
    owner, name = parsed
    base = f"{_GITHUB_API}/repos/{owner}/{name}"
    info = _fetch_json(base)
    if info is None:
        return (
            f"Could not read the GitHub repo {owner}/{name}: it may be "
            "private, missing, or GitHub is unreachable. Do not guess."
        )
    lines = [
        f"GitHub repo: {owner}/{name}",
        f"Description: {info.get('description') or '(none)'}",
        f"Stars: {info.get('stargazers_count')}, Language: "
        f"{info.get('language') or '(none)'}, "
        f"Default branch: {info.get('default_branch')}",
        f"Homepage: {info.get('homepage') or '(none)'}",
    ]
    readme = _fetch_json(f"{base}/readme")
    if readme and readme.get("content"):
        try:
            text = base64.b64decode(readme["content"]).decode(
                "utf-8", errors="replace"
            )
        except Exception:  # noqa: BLE001 - a bad README is not fatal
            text = ""
        if text:
            lines.append("README (first 4000 characters):")
            lines.append(text[:4000])
    contents = _fetch_json(f"{base}/contents")
    if isinstance(contents, list) and contents:
        names = [item.get("name", "") for item in contents[:max_files]]
        lines.append("Top-level files: " + ", ".join(names))
    _log("read_github_repo", f"{owner}/{name}")
    return "\n".join(lines)


def latest_github_release(repo: str) -> str:
    """Return the LATEST release of a PUBLIC GitHub repo: tag + date + link.

    Takes a repo URL (https://github.com/owner/repo) or an owner/repo
    slug. Uses the public GitHub releases API with no token — this is
    the exact version number, not a web-search guess, so use it whenever
    a task asks for the latest version of a tool or project that lives
    on GitHub (for example "latest Ollama version" -> ollama/ollama).
    A repo with no releases, or a private/missing repo, returns a clear
    error instead of a guessed version.
    """
    parsed = _parse_repo(repo)
    if parsed is None:
        return (
            f"Could not understand the repo {repo!r}. "
            "Give a GitHub URL or an owner/repo slug."
        )
    owner, name = parsed
    data = _fetch_json(
        f"{_GITHUB_API}/repos/{owner}/{name}/releases/latest"
    )
    if not data or not isinstance(data, dict) or not data.get("tag_name"):
        return (
            f"Could not find a latest release for GitHub repo "
            f"{owner}/{name}: it may have no releases, or be private, "
            f"missing, or GitHub is unreachable. Do not guess a version."
        )
    lines = [
        f"Latest release of {owner}/{name}: {data['tag_name']}",
        f"Release name: {data.get('name') or '(none)'}",
        f"Published: {data.get('published_at') or '(unknown date)'}",
        f"URL: {data.get('html_url') or ''}",
    ]
    _log("latest_github_release", f"{owner}/{name} -> {data['tag_name']}")
    return "\n".join(lines)


def find_github_link(page_url: str) -> str:
    """Fetch a web page and return the GitHub repo (or owner profile) in it.

    Looks at hrefs (footer, "Source", "GitHub" buttons). A repo link
    (owner/repo) is returned directly. A profile-only link (owner) is
    also useful: the owner's public repos are listed so the project repo
    can be picked from them. Returns a clear "none found" message when
    the page has no github.com link at all.
    """
    page = _fetch_text(page_url, accept="text/html")
    if not page:
        return f"Could not fetch {page_url} to look for a GitHub link."
    links = re.findall(
        r'href="(https?://github\.com/[^"\s?#]+)',
        page,
        flags=re.IGNORECASE,
    )
    # Prefer a repo link (owner/repo); skip settings/orgs/search pages.
    for link in links:
        path = urllib.parse.urlparse(link).path.strip("/").split("/")
        if len(path) == 2 and path[0] not in ("settings", "orgs", "search"):
            clean = f"https://github.com/{path[0]}/{path[1]}"
            _log("find_github_link", f"{page_url} -> {clean}")
            return f"GitHub repo linked from {page_url}: {clean}"
    # Fallback: a profile-only link (owner). List that user's public repos
    # so the project repo can be found from them.
    for link in links:
        path = urllib.parse.urlparse(link).path.strip("/").split("/")
        if len(path) == 1 and path[0] not in ("settings", "orgs", "search"):
            owner = path[0]
            profile = f"https://github.com/{owner}"
            repos = list_github_repos(owner)
            _log("find_github_link", f"{page_url} -> profile {profile}")
            return (
                f"GitHub profile linked from {page_url}: {profile}\n"
                f"(no direct repo link on the page, so here are that "
                f"user's public repos — pick the one matching the site):\n"
                f"{repos}"
            )
    if links:
        return (
            f"Found GitHub links on {page_url} but none looked like a repo "
            f"or a profile (first: {links[0]})."
        )
    return f"No GitHub link found on {page_url}."


def list_github_repos(username: str, max_repos: int = 30) -> str:
    """List a GitHub user's PUBLIC repos (name, description, stars, homepage).

    Uses the public GitHub API with no token. Use it when a website links
    to a GitHub profile instead of a repo: the project repo is one of the
    user's repos. Pick the repo whose name/description/homepage matches
    the site you are tracing.
    """
    username = username.strip().strip("/")
    url = (
        f"{_GITHUB_API}/users/{urllib.parse.quote(username)}/repos"
        f"?per_page={max_repos}&sort=updated"
    )
    data = _fetch_json(url)
    if not data:
        return (
            f"Could not list public repos for GitHub user {username!r}: "
            "the user may not exist or GitHub is unreachable."
        )
    if isinstance(data, dict) and data.get("message"):
        return f"GitHub API error for user {username!r}: {data['message']}"
    if not isinstance(data, list) or not data:
        return f"GitHub user {username!r} has no public repos."
    lines = [f"Public repos of {username} ({len(data)} shown):"]
    for item in data:
        name = item.get("name", "")
        desc = (item.get("description") or "").strip()
        stars = item.get("stargazers_count", 0)
        homepage = item.get("homepage") or ""
        lines.append(f"- {username}/{name} ({stars} stars)")
        if desc:
            lines.append(f"  {desc}")
        if homepage:
            lines.append(f"  Homepage: {homepage}")
    _log("list_github_repos", username)
    return "\n".join(lines)


def _top_repo_for_query(query: str):
    """Best-matching public GitHub repo slug for a query, or None.

    Strips question scaffolding ("what is the latest ... version? tell
    me just the number") down to the project keywords first. Tokens are
    stripped of trailing punctuation — "number." is the word "number",
    not a keyword (audit retest 3 Dec 2026: the dot survived, the search
    became "ollama number." and returned a junk repo). Then prefers an
    exact repo-name match, else the most-starred name match, else the
    top hit — never a repo whose name merely contains a keyword when an
    exact match exists.
    """
    stopwords = {
        "what", "whats", "what's", "is", "are", "was", "were", "the",
        "a", "an", "tell", "me", "just", "number", "please", "give",
        "show", "how", "do", "does", "can", "you", "your", "latest",
        "newest", "current", "version", "release", "releases", "update",
        "of", "for", "and", "in", "on", "with", "to", "i", "want",
        "know", "get", "find", "check", "it", "its", "this", "that",
        "there", "here", "one", "or",
    }
    words = []
    for token in re.findall(r"[A-Za-z0-9]+(?:[._\-][A-Za-z0-9]+)*",
                            query.lower()):
        token = token.strip("._-")
        if token and token not in stopwords and not token.isdigit():
            words.append(token)
    if not words:
        return None
    cleaned = " ".join(words)
    url = (
        f"{_GITHUB_API}/search/repositories?q="
        f"{urllib.parse.quote_plus(cleaned)}&per_page=5"
    )
    data = _fetch_json(url)
    items = (data or {}).get("items") or []
    if not items:
        return None
    keywords = [w for w in words if len(w) >= 3]
    for item in items:
        if (item.get("name") or "").lower() in keywords:
            return item.get("full_name") or None
    matches = []
    for item in items:
        name = (item.get("name") or "").lower()
        if any(k in name for k in keywords):
            matches.append(item)
    if matches:
        best = max(matches, key=lambda i: i.get("stargazers_count", 0))
        return best.get("full_name") or None
    return items[0].get("full_name") or None


def search_github_repos(query: str, max_results: int = 5) -> str:
    """Search GitHub for public repos matching keywords (public, no key).

    Uses the public GitHub Search API. Use it when a website has no
    GitHub link at all: search for the project name, the site name, or
    distinctive words from the site. Results are ranked by best match;
    check each candidate's description and homepage against the site.
    """
    url = (
        f"{_GITHUB_API}/search/repositories?q="
        f"{urllib.parse.quote_plus(query)}&per_page={max_results}"
    )
    data = _fetch_json(url)
    if not data or not data.get("items"):
        return f"No GitHub repos found matching {query!r}."
    lines = [f"GitHub repos matching {query!r} (total {data.get('total_count')}):"]
    for item in data["items"][:max_results]:
        full = item.get("full_name", "")
        desc = (item.get("description") or "").strip()
        stars = item.get("stargazers_count", 0)
        homepage = item.get("homepage") or ""
        lines.append(f"- {full} ({stars} stars)")
        if desc:
            lines.append(f"  {desc}")
        if homepage:
            lines.append(f"  Homepage: {homepage}")
    _log("search_github_repos", query)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# More sources: Docker Hub, PyPI, npm, Hugging Face, Stack Overflow.
# All are public, no-key APIs. The agent searches them on its own so it
# does not have to guess about packages, images, models, or errors.
# ---------------------------------------------------------------------------

_DOCKER_API = "https://hub.docker.com/v2"
_PYPI_API = "https://pypi.org/pypi"
_NPM_API = "https://registry.npmjs.org"
_HF_API = "https://huggingface.co/api"
_SO_API = "https://api.stackexchange.com/2.3"


def search_docker_hub(query: str, max_results: int = 5) -> str:
    """Search Docker Hub for images matching the query (public, no key)."""
    url = (
        f"{_DOCKER_API}/search/repositories/?"
        f"query={urllib.parse.quote_plus(query)}&page_size={max_results}"
    )
    data = _fetch_json(url)
    if not data or not data.get("results"):
        return f"No Docker Hub images found for {query!r}."
    lines = [f"Docker Hub images for {query!r}:"]
    for item in data["results"][:max_results]:
        name = item.get("repo_name", "")
        desc = (item.get("short_description") or "").strip()
        pulls = item.get("pull_count", 0)
        stars = item.get("star_count", 0)
        official = "official" if item.get("is_official") else "community"
        lines.append(f"- {name} ({official}, {stars} stars, {pulls} pulls)")
        if desc:
            lines.append(f"  {desc}")
    _log("search_docker_hub", f"{query!r} -> {len(data['results'])} images")
    return "\n".join(lines)


def search_pypi(package: str) -> str:
    """Look up a Python package on PyPI (public, no key)."""
    url = f"{_PYPI_API}/{urllib.parse.quote(package)}/json"
    data = _fetch_json(url)
    if not data or "info" not in data:
        return f"No PyPI package found named {package!r}."
    info = data["info"]
    lines = [
        f"PyPI package: {info.get('name')}",
        f"Version: {info.get('version')}",
        f"Summary: {info.get('summary') or '(none)'}",
        f"Requires Python: {info.get('requires_python') or '(any)'}",
        f"Homepage: {info.get('home_page') or info.get('project_url') or '(none)'}",
    ]
    _log("search_pypi", package)
    return "\n".join(lines)


def search_npm(package: str) -> str:
    """Look up a Node package on npm (public, no key)."""
    url = f"{_NPM_API}/{urllib.parse.quote(package)}"
    data = _fetch_json(url)
    if not data or "name" not in data:
        return f"No npm package found named {package!r}."
    latest = (data.get("dist-tags") or {}).get("latest", "")
    version_info = (data.get("versions") or {}).get(latest, {})
    lines = [
        f"npm package: {data.get('name')}",
        f"Latest version: {latest}",
        f"Description: {version_info.get('description') or '(none)'}",
        f"Homepage: {(version_info.get('homepage') or '') or '(none)'}",
    ]
    _log("search_npm", package)
    return "\n".join(lines)


def search_huggingface(query: str, max_results: int = 5) -> str:
    """Search Hugging Face for models matching the query (public, no key)."""
    url = (
        f"{_HF_API}/models?search={urllib.parse.quote_plus(query)}"
        f"&limit={max_results}&sort=downloads&direction=-1"
    )
    data = _fetch_json(url)
    if not data:
        return f"No Hugging Face models found for {query!r}."
    lines = [f"Hugging Face models for {query!r}:"]
    for item in data[:max_results]:
        model_id = item.get("id", "")
        downloads = item.get("downloads", 0)
        likes = item.get("likes", 0)
        pipeline = (item.get("pipeline_tag") or "") or "model"
        lines.append(f"- {model_id} ({pipeline}, {downloads} downloads, {likes} likes)")
    _log("search_huggingface", f"{query!r} -> {len(data)} models")
    return "\n".join(lines)


def search_stackoverflow(query: str, max_results: int = 5) -> str:
    """Search Stack Overflow for questions matching the query (public, no key)."""
    url = (
        f"{_SO_API}/search/advanced?order=desc&sort=relevance"
        f"&q={urllib.parse.quote_plus(query)}&site=stackoverflow"
        f"&pagesize={max_results}"
    )
    data = _fetch_json(url)
    if not data or not data.get("items"):
        return f"No Stack Overflow questions found for {query!r}."
    lines = [f"Stack Overflow questions for {query!r}:"]
    for item in data["items"][:max_results]:
        title = html.unescape(item.get("title", ""))
        link = item.get("link", "")
        answered = "answered" if item.get("is_answered") else "unanswered"
        score = item.get("score", 0)
        lines.append(f"- {title} ({answered}, score {score}) — {link}")
    _log("search_stackoverflow", f"{query!r} -> {len(data['items'])} questions")
    return "\n".join(lines)


def research_all(query: str) -> str:
    """Search EVERYWHERE at once and combine the findings.

    Runs web search + GitHub repo read (when the query looks like a repo)
    + Docker Hub + PyPI + npm + Hugging Face + Stack Overflow, and returns
    all the findings in one block. Any source that fails is skipped
    quietly; a source that returns nothing says so in one line.
    """
    parts = []
    parts.append(web_search(query, max_results=3))
    # "Latest version/release" questions: web snippets rarely carry the
    # exact version, so ask the GitHub releases API directly. If the
    # query names a repo, use it; otherwise search GitHub for the
    # project and use the top hit.
    lowered = query.lower()
    if "latest" in lowered and ("version" in lowered or "release" in lowered):
        slug = None
        if _parse_repo(query) is not None:
            owner, name = _parse_repo(query)
            slug = f"{owner}/{name}"
        else:
            slug = _top_repo_for_query(query)
        if slug:
            parts.append(latest_github_release(slug))
    if _parse_repo(query) is not None or "github" in query.lower():
        parts.append(read_github_repo(query))
        parts.append(latest_github_release(query))
    parts.append(search_github_repos(query, max_results=3))
    parts.append(search_docker_hub(query, max_results=3))
    parts.append(search_huggingface(query, max_results=3))
    parts.append(search_stackoverflow(query, max_results=3))
    # PyPI / npm only make sense for a single package name, not a sentence.
    if re.fullmatch(r"[A-Za-z0-9_.\-]+", query.strip()):
        parts.append(search_pypi(query.strip()))
        parts.append(search_npm(query.strip()))
    return "\n\n".join(parts)
