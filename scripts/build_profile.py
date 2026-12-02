#!/usr/bin/env python3
"""Build the GitHub profile README assets from config/profile.json and the public GitHub API.

Standard library only. Safe to run repeatedly: output changes only when the data changes.
On any API error the previous files are kept and the script exits 0.

Usage:
    python scripts/build_profile.py            # fetch from API and rebuild
    python scripts/build_profile.py --offline  # rebuild static cards only (no network)

Environment:
    GITHUB_TOKEN  optional; enables the 12-month contribution count (GraphQL) and higher rate limits.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
import xml.dom.minidom
from html import escape as _esc
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "profile.json"
README = ROOT / "README.md"
CARDS = ROOT / "assets" / "cards"
BANNERS = ROOT / "assets" / "banners"
ANALYTICS = ROOT / "assets" / "analytics"
PROJECTS = ROOT / "assets" / "projects"
STATE = ANALYTICS / "state.json"
API = "https://api.github.com"

THEMES = {
    "dark": dict(bg="#0D1117", card="#161B22", elev="#21262D", border="#30363D",
                 text="#F0F6FC", muted="#8B949E", accent="#58A6FF"),
    "light": dict(bg="#FFFFFF", card="#F6F8FA", elev="#EAEEF2", border="#D0D7DE",
                  text="#1F2328", muted="#59636E", accent="#0969DA"),
}
SANS = "Inter, 'Segoe UI', -apple-system, BlinkMacSystemFont, Helvetica, Arial, sans-serif"
MONO = "'JetBrains Mono', Consolas, 'SFMono-Regular', Menlo, monospace"

LANG_COLORS = {
    "C#": "#178600", "Python": "#3572A5", "JavaScript": "#F1E05A", "TypeScript": "#3178C6",
    "HTML": "#E34C26", "CSS": "#663399", "Java": "#B07219", "Dart": "#00B4AB",
    "Kotlin": "#A97BFF", "Go": "#00ADD8", "PHP": "#4F5D95", "Shell": "#89E051",
    "PowerShell": "#012456", "SCSS": "#C6538C", "Vue": "#41B883", "C++": "#F34B7D",
    "C": "#555555", "Jupyter Notebook": "#DA5B0B", "TSQL": "#E38C00", "Other": "#8B949E",
}
BOT_RE = re.compile(r"(\[bot\]$|-bot$|^github-actions)", re.I)


# ---------------------------------------------------------------- helpers
def x(s) -> str:
    """Escape text for SVG/XML."""
    return _esc(str(s), quote=True)


def md(s) -> str:
    """Escape text for Markdown/HTML in README."""
    s = _esc(str(s), quote=True)
    return re.sub(r"([\\`*_\[\]|#])", r"\\\1", s)


def safe_url(u: str) -> str:
    return u if isinstance(u, str) and u.startswith("https://") else ""


def text_width(s: str, size: float, mono: bool = False, spacing: float = 0.0) -> float:
    per = 0.61 if mono else 0.56
    narrow = sum(1 for c in s if c in "iljtf.,:;'|!I ")
    wide = sum(1 for c in s if c in "mwMW@")
    w = (len(s) - narrow * 0.45 + wide * 0.35) * per * size
    return w + spacing * max(len(s) - 1, 0)


def wrap(s: str, size: float, max_w: float, max_lines: int) -> list[str]:
    words, lines, cur = str(s).split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if text_width(trial, size) <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
        if len(lines) == max_lines:
            break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines and " ".join(lines) != " ".join(words):
        last = lines[-1]
        while last and text_width(last + "...", size) > max_w:
            last = last[:-1]
        lines[-1] = last.rstrip() + "..."
    return lines


def write_atomic(path: Path, data: str) -> bool:
    """Write only if content changed. Returns True when the file was (re)written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == data:
        return False
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(data)
    os.replace(tmp, path)
    return True


def svg_doc(w: int, h: int, body: str, title: str) -> str:
    doc = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
           f'viewBox="0 0 {w} {h}" role="img" aria-label="{x(title)}">\n'
           f'<title>{x(title)}</title>\n{body}\n</svg>\n')
    xml.dom.minidom.parseString(doc)  # raises on invalid XML -> never written
    return doc


def frame(w: int, h: int, t: dict) -> str:
    return (f'<rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="10" '
            f'fill="{t["card"]}" stroke="{t["border"]}"/>')


def label(xp, yp, s, t, size=11, color=None, anchor="start", weight=600, spacing=1.2):
    return (f'<text x="{xp}" y="{yp}" font-family="{SANS}" font-size="{size}" font-weight="{weight}" '
            f'letter-spacing="{spacing}" fill="{color or t["muted"]}" text-anchor="{anchor}">{x(s.upper())}</text>')


def txt(xp, yp, s, size, color, weight=400, family=SANS, anchor="start"):
    return (f'<text x="{xp}" y="{yp}" font-family="{family}" font-size="{size}" font-weight="{weight}" '
            f'fill="{color}" text-anchor="{anchor}">{x(s)}</text>')


def picture(base: str, width, alt: str) -> str:
    w = f' width="{width}"' if width else ""
    return (f'<picture><source media="(prefers-color-scheme: dark)" srcset="{base}-dark.svg">'
            f'<img src="{base}-light.svg"{w} alt="{_esc(alt, quote=True)}"></picture>')


def both(path_base: Path, builder, *args) -> None:
    for name, t in THEMES.items():
        write_atomic(path_base.with_name(f"{path_base.name}-{name}.svg"), builder(t, *args))


# ---------------------------------------------------------------- API
class ApiError(Exception):
    pass


def api_get(path: str, token: str | None):
    req = urllib.request.Request(API + path, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "profile-builder",
        "X-GitHub-Api-Version": "2022-11-28", **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise ApiError(f"{path}: {e}") from e


def api_graphql(query: str, variables: dict, token: str):
    body = json.dumps({"query": query, "variables": variables}).encode()
    req = urllib.request.Request(API + "/graphql", data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "User-Agent": "profile-builder", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise ApiError(f"graphql: {e}") from e
    if "errors" in data:
        raise ApiError(f"graphql: {data['errors']}")
    return data["data"]


def fetch(cfg: dict, token: str | None) -> dict:
    user = cfg["username"]
    owners = {o.lower() for o in cfg.get("owners", [user])}
    profile = api_get(f"/users/{user}", token)
    repos = api_get(f"/users/{user}/repos?per_page=100&type=owner&sort=pushed", token)
    own = [r for r in repos if not r["fork"] and r["owner"]["login"].lower() in owners]
    content = [r for r in own if r["name"].lower() != user.lower()]
    langs: dict[str, int] = {}
    for r in content:
        for k, v in api_get(f"/repos/{r['full_name']}/languages", token).items():
            langs[k] = langs.get(k, 0) + v
    releases = []
    for r in content:
        for rel in api_get(f"/repos/{r['full_name']}/releases?per_page=5", token):
            if not rel.get("draft") and not rel.get("prerelease"):
                releases.append(dict(repo=r["name"], tag=rel["tag_name"], name=rel.get("name") or rel["tag_name"],
                                     date=(rel.get("published_at") or "")[:10], url=rel["html_url"]))
    releases.sort(key=lambda z: z["date"], reverse=True)
    events = api_get(f"/users/{user}/events/public?per_page=100", token)
    fork_names = {r["full_name"].lower() for r in repos if r["fork"]}
    activity, seen = [], set()
    kinds = {"PushEvent": "Pushed to", "CreateEvent": "Created", "ReleaseEvent": "Released in",
             "PullRequestEvent": "Pull request in", "IssuesEvent": "Issue in"}
    for e in events:
        repo = e["repo"]["name"]
        owner, _, name = repo.partition("/")
        if (e["type"] not in kinds or owner.lower() not in owners or name.lower() == user.lower()
                or repo.lower() in fork_names or BOT_RE.search(e["actor"]["login"])):
            continue
        day = e["created_at"][:10]
        if (repo, day) in seen:
            continue
        seen.add((repo, day))
        activity.append(dict(repo=repo, name=name, day=day, what=kinds[e["type"]]))
        if len(activity) == 5:
            break
    contributions = None
    if token:
        try:
            q = "query($u:String!){user(login:$u){contributionsCollection{contributionCalendar{totalContributions}}}}"
            contributions = api_graphql(q, {"u": user}, token)["user"]["contributionsCollection"][
                "contributionCalendar"]["totalContributions"]
        except ApiError as e:
            print(f"note: contributions unavailable ({e})", file=sys.stderr)
    return dict(
        followers=profile.get("followers", 0),
        public_repos=profile.get("public_repos", 0),
        stars=sum(r["stargazers_count"] for r in own),
        contributions=contributions,
        languages=langs,
        repos={r["name"]: dict(name=r["name"], url=r["html_url"], desc=r.get("description") or "",
                               lang=r.get("language") or "", stars=r["stargazers_count"],
                               pushed=r["pushed_at"][:10]) for r in content},
        last_push=max((r["pushed_at"][:10] for r in content), default=""),
        releases=releases[:5],
        activity=activity,
    )


# ---------------------------------------------------------------- static cards
def banner(t: dict, cfg: dict) -> str:
    w, h = 831, 277
    grid = "".join(f'<line x1="{i}" y1="0" x2="{i}" y2="{h}" stroke="{t["border"]}" stroke-opacity="0.45"/>'
                   for i in range(431, w, 40))
    grid += "".join(f'<line x1="431" y1="{j}" x2="{w}" y2="{j}" stroke="{t["border"]}" stroke-opacity="0.45"/>'
                    for j in range(17, h, 40))
    tag = wrap(cfg["tagline"], 15, 470, 2)
    body = [f'<defs><linearGradient id="fade" x1="0" x2="1"><stop offset="0" stop-color="{t["card"]}"/>'
            f'<stop offset="1" stop-color="{t["card"]}" stop-opacity="0"/></linearGradient>'
            f'<clipPath id="c"><rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="10"/></clipPath></defs>',
            frame(w, h, t), f'<g clip-path="url(#c)">{grid}',
            f'<rect x="431" y="0" width="240" height="{h}" fill="url(#fade)"/>',
            f'<rect x="0" y="0" width="6" height="{h}" fill="{t["accent"]}"/></g>',
            label(44, 74, cfg["role"], t, size=12, color=t["accent"], spacing=1.6),
            txt(44, 124, cfg["name"], 34, t["text"], weight=700)]
    for i, line in enumerate(tag):
        body.append(txt(44, 162 + i * 22, line, 15, t["muted"]))
    body.append(txt(44, 232, f'{cfg["location"]}  /  github.com/{cfg["username"]}', 13, t["muted"], family=MONO))
    for i, (cx, cy) in enumerate([(651, 97), (731, 137), (611, 177), (771, 217)]):
        body.append(f'<circle cx="{cx}" cy="{cy}" r="{5 if i % 2 else 4}" fill="{t["accent"]}" '
                    f'fill-opacity="{0.9 - i * 0.15:.2f}"/>')
    return svg_doc(w, h, "\n".join(body), f'{cfg["name"]}, {cfg["role"]}')


def focus_card(t: dict, item: dict, idx: int) -> str:
    w, h = 410, 132
    lines = wrap(item["body"], 14, w - 48, 3)
    body = [frame(w, h, t), label(24, 34, f"0{idx + 1}", t, color=t["accent"]),
            txt(24, 62, item["title"], 17, t["text"], weight=600)]
    body += [txt(24, 88 + i * 20, ln, 14, t["muted"]) for i, ln in enumerate(lines)]
    return svg_doc(w, h, "\n".join(body), item["title"])


def chips_card(t: dict, groups: list, title: str) -> str:
    w, pad, rows, y = 831, 24, [], 0
    for g in groups:
        x0, line_items = 170, [[]]
        for it in g["items"]:
            cw = text_width(it, 13) + 26
            if x0 + cw > w - pad:
                line_items.append([])
                x0 = 170
            line_items[-1].append((x0, it, cw))
            x0 += cw + 8
        rows.append((g["group"], line_items))
    h = 60 + sum(len(li) * 38 for _, li in rows) + 10
    body, y = [frame(w, h, t), label(pad, 36, title, t)], 62
    for group, line_items in rows:
        body.append(txt(pad, y + 20, group, 14, t["text"], weight=600))
        for li in line_items:
            for (cx, it, cw) in li:
                body.append(f'<rect x="{cx:.0f}" y="{y}" width="{cw:.0f}" height="28" rx="14" '
                            f'fill="{t["elev"]}" stroke="{t["border"]}"/>')
                body.append(txt(f"{cx + cw / 2:.0f}", y + 19, it, 13, t["text"], anchor="middle"))
            y += 38
    return svg_doc(w, h, "\n".join(body), title)


ICONS = ROOT / "assets" / "icons" / "tech-src"


def icon_uri(slug: str, theme: str) -> str | None:
    import base64
    for p in ([ICONS / f"{slug}-dark.svg"] if theme == "dark" else []) + [ICONS / f"{slug}.svg"]:
        if p.exists():
            return "data:image/svg+xml;base64," + base64.b64encode(p.read_bytes()).decode()
    return None


def logo_card(t: dict, groups: list, title: str, theme: str) -> str:
    """Full-width card: one row per group, brand logos in rounded tiles (no text names)."""
    w, pad, tile, gap, lab_w = 831, 24, 60, 14, 190
    h = 64 + len(groups) * (tile + 18) + 6
    body = [frame(w, h, t), label(pad, 38, title, t, size=10.5)]
    defs, y = [], 60
    for gi, g in enumerate(groups):
        if gi:
            body.append(f'<line x1="{pad}" y1="{y - 9}" x2="{w - pad}" y2="{y - 9}" stroke="{t["border"]}" stroke-opacity="0.6"/>')
        body.append(txt(pad, y + tile / 2 + 5, g["group"], 14, t["text"], weight=600))
        x0 = pad + lab_w
        for it in g["items"]:
            name, slug, color = it["name"], it.get("icon", ""), it.get("color", t["accent"])
            gid = f"glow-{gi}-{re.sub(r'[^a-z0-9]', '', name.lower())}"
            defs.append(f'<radialGradient id="{gid}" cx="50%" cy="50%" r="60%">'
                        f'<stop offset="0" stop-color="{color}" stop-opacity="{0.28 if theme == "dark" else 0.16}"/>'
                        f'<stop offset="1" stop-color="{color}" stop-opacity="0"/></radialGradient>')
            body.append(f'<g><title>{x(name)}</title>'
                        f'<rect x="{x0}" y="{y}" width="{tile}" height="{tile}" rx="16" fill="{t["elev"]}"/>'
                        f'<rect x="{x0}" y="{y}" width="{tile}" height="{tile}" rx="16" fill="url(#{gid})" '
                        f'stroke="{t["border"]}"/>')
            uri = icon_uri(slug, theme) if slug else None
            if uri:
                s = 34
                body.append(f'<image x="{x0 + (tile - s) / 2:.0f}" y="{y + (tile - s) / 2:.0f}" width="{s}" height="{s}" href="{uri}"/>')
            else:  # monogram tile for tools without a published logo
                mono = it.get("monogram", name[:4]).upper()
                body.append(f'<rect x="{x0 + 8}" y="{y + 8}" width="{tile - 16}" height="{tile - 16}" rx="11" fill="{color}"/>')
                body.append(txt(x0 + tile / 2, y + tile / 2 + 4.5, mono, 12, "#FFFFFF", weight=700, family=MONO, anchor="middle"))
            body.append("</g>")
            x0 += tile + gap
        y += tile + 18
    return svg_doc(w, h, f'<defs>{"".join(defs)}</defs>\n' + "\n".join(body), title)


def contact_button(t: dict, lab: str) -> str:
    w = int(text_width(lab, 14) + 40)
    body = (f'<rect x="0.5" y="0.5" width="{w - 1}" height="35" rx="8" fill="{t["card"]}" stroke="{t["border"]}"/>'
            + txt(w / 2, 23, lab, 14, t["text"], weight=600, anchor="middle"))
    return svg_doc(w, 36, body, lab)


# ---------------------------------------------------------------- dynamic cards
def status_card(t: dict, cfg: dict, d: dict) -> str:
    w, h = 831, 104
    building = cfg.get("building") or []
    phase = f'{building[0]["name"]} ({building[0]["phase"]})' if building else "Not set"
    rel = d["releases"][0] if d["releases"] else None
    cols = [("Focus", cfg.get("focus_now", "")), ("Current project", phase),
            ("Last public push", d["last_push"] or "None"),
            ("Latest release", f'{rel["repo"]} {rel["tag"]}' if rel else "None yet")]
    cw = (w - 48) / 4
    body = [frame(w, h, t)]
    for i, (k, v) in enumerate(cols):
        x0 = 24 + i * cw
        if i:
            body.append(f'<line x1="{x0 - 12:.0f}" y1="24" x2="{x0 - 12:.0f}" y2="{h - 24}" stroke="{t["border"]}"/>')
        body.append(label(f"{x0:.0f}", 40, k, t, size=10.5))
        for j, ln in enumerate(wrap(v, 14, cw - 24, 2)):
            body.append(txt(f"{x0:.0f}", 66 + j * 19, ln, 14, t["text"], weight=600))
    return svg_doc(w, h, "\n".join(body), "Profile status")


def stats_card(t: dict, d: dict) -> str:
    w, h = 831, 120
    tiles = [("Public repos", d["public_repos"], "includes profile repo"),
             ("Stars on my repos", d["stars"], "own, non-fork repos"),
             ("Followers", d["followers"], "on GitHub")]
    if d.get("contributions") is not None:
        tiles.append(("Contributions", d["contributions"], "last 12 months"))
    cw = (w - 48) / len(tiles)
    body = [frame(w, h, t)]
    for i, (k, v, sub) in enumerate(tiles):
        x0 = 24 + i * cw
        if i:
            body.append(f'<line x1="{x0 - 12:.0f}" y1="24" x2="{x0 - 12:.0f}" y2="{h - 24}" stroke="{t["border"]}"/>')
        body.append(label(f"{x0:.0f}", 38, k, t, size=10.5))
        body.append(txt(f"{x0:.0f}", 76, f"{v:,}", 30, t["text"], weight=700, family=MONO))
        body.append(txt(f"{x0:.0f}", 98, sub, 12, t["muted"]))
    return svg_doc(w, h, "\n".join(body), "GitHub statistics")


def languages_card(t: dict, d: dict) -> str:
    w = 831
    langs = sorted(d["languages"].items(), key=lambda kv: (-kv[1], kv[0]))
    total = sum(v for _, v in langs) or 1
    top = langs[:6]
    rest = sum(v for _, v in langs[6:])
    if rest:
        top.append(("Other", rest))
    rows = (len(top) + 2) // 3
    h = 92 + rows * 28
    body = [frame(w, h, t), label(24, 36, "Languages in my public repos (by bytes)", t, size=10.5)]
    if not top:
        body.append(txt(24, 70, "No language data yet", 14, t["muted"]))
        return svg_doc(w, 100, "\n".join([frame(w, 100, t)] + body[1:]), "Languages")
    body.append(f'<clipPath id="bar"><rect x="24" y="52" width="{w - 48}" height="10" rx="5"/></clipPath><g clip-path="url(#bar)">')
    x0 = 24.0
    for name, v in top:
        bw = (w - 48) * v / total
        body.append(f'<rect x="{x0:.2f}" y="52" width="{bw:.2f}" height="10" fill="{LANG_COLORS.get(name, "#8B949E")}"/>')
        x0 += bw
    body.append("</g>")
    cw = (w - 48) / 3
    for i, (name, v) in enumerate(top):
        cx, cy = 24 + (i % 3) * cw, 92 + (i // 3) * 28
        body.append(f'<circle cx="{cx + 5:.0f}" cy="{cy - 5}" r="5" fill="{LANG_COLORS.get(name, "#8B949E")}"/>')
        body.append(txt(f"{cx + 18:.0f}", cy, name, 14, t["text"], weight=600))
        body.append(txt(f"{cx + cw - 24:.0f}", cy, f"{100 * v / total:.1f}%", 13, t["muted"], family=MONO, anchor="end"))
    return svg_doc(w, h, "\n".join(body), "Languages used in public repositories")


def project_card(t: dict, r: dict, status: str) -> str:
    w, h = 410, 150
    desc = r["desc"] or "No description yet."
    body = [frame(w, h, t), label(24, 34, "Repository", t, size=10.5)]
    if status:
        sw = text_width(status.upper(), 10.5, spacing=1.2) + 20
        body.append(f'<rect x="{w - 24 - sw:.0f}" y="20" width="{sw:.0f}" height="22" rx="11" fill="none" stroke="{t["accent"]}"/>')
        body.append(label(f"{w - 24 - sw / 2:.0f}", 35, status, t, size=10.5, color=t["accent"], anchor="middle"))
    name = r["name"]
    while text_width(name, 17, mono=True) > w - 48 and len(name) > 4:
        name = name[:-2]
    if name != r["name"]:
        name = name.rstrip() + "..."
    body.append(txt(24, 62, name, 17, t["text"], weight=600, family=MONO))
    for i, ln in enumerate(wrap(desc, 14, w - 48, 2)):
        body.append(txt(24, 88 + i * 20, ln, 14, t["muted"]))
    meta_x = 24
    if r["lang"]:
        body.append(f'<circle cx="{meta_x + 5}" cy="{h - 25}" r="5" fill="{LANG_COLORS.get(r["lang"], "#8B949E")}"/>')
        body.append(txt(meta_x + 16, h - 20, r["lang"], 13, t["text"]))
        meta_x += int(text_width(r["lang"], 13)) + 34
    body.append(txt(meta_x, h - 20, f'{r["stars"]} stars', 13, t["muted"]))
    body.append(txt(w - 24, h - 20, f'last push {r["pushed"]}', 12, t["muted"], family=MONO, anchor="end"))
    return svg_doc(w, h, "\n".join(body), f'{r["name"]} repository')


# ---------------------------------------------------------------- README blocks
def replace_block(readme: str, key: str, content: str) -> str:
    pat = re.compile(rf"(<!-- PROFILE:{key}:START -->)(.*?)(<!-- PROFILE:{key}:END -->)", re.S)
    if not pat.search(readme):
        print(f"warning: marker PROFILE:{key} missing in README", file=sys.stderr)
        return readme
    return pat.sub(lambda m: f"{m.group(1)}\n{content}\n{m.group(3)}" if content else f"{m.group(1)}\n{m.group(3)}",
                   readme)


def block_contacts(cfg: dict) -> str:
    items = []
    for c in cfg.get("contacts", []):
        url = safe_url(c.get("url", ""))
        if not url:
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", c["label"].lower()).strip("-")
        items.append(f'<a href="{_esc(url, quote=True)}">{picture(f"assets/cards/contact-{slug}", "", c["label"])}</a>')
    return '<p align="center">\n' + "\n".join(items) + "\n</p>" if items else ""


def block_featured(cfg: dict, d: dict | None) -> str:
    cards = []
    for f in cfg.get("featured", []):
        repo = f["repo"]
        if (PROJECTS / f"{repo}-dark.svg").exists():
            url = f"https://github.com/{cfg['username']}/{repo}"
            pic = picture(f"assets/projects/{repo}", 410, repo + " repository")
            cards.append(f'<a href="{url}">{pic}</a>')
    if not cards:
        return ""
    return "## Featured projects\n\n<p>\n" + "\n".join(cards) + "\n</p>"


def block_building(cfg: dict) -> str:
    b, l = cfg.get("building") or [], cfg.get("learning") or []
    if not b and not l:
        return ""
    out = ["## Building and learning", ""]
    if b:
        out += ["| Project | Phase | Notes |", "|---|---|---|"]
        out += [f'| {md(p["name"])} | {md(p["phase"])} | {md(p.get("notes", ""))} |' for p in b]
        out.append("")
    if l:
        out.append("**Learning:** " + ", ".join(md(s) for s in l))
    return "\n".join(out).rstrip()


def block_activity(d: dict) -> str:
    if not d["activity"]:
        return "_No public activity in the last 90 days._"
    return "\n".join(f'- `{a["day"]}` {a["what"]} [{md(a["name"])}](https://github.com/{a["repo"]})'
                     for a in d["activity"])


def block_recent(d: dict) -> str:
    rs = sorted(d["repos"].values(), key=lambda r: (r["pushed"], r["name"]), reverse=True)[:5]
    if not rs:
        return ""
    rows = ["| Repository | Language | Last push |", "|---|---|---|"]
    rows += [f'| [{md(r["name"])}]({r["url"]}) | {md(r["lang"] or "-")} | {r["pushed"]} |' for r in rs]
    return "\n".join(rows)


def block_releases(d: dict) -> str:
    if not d["releases"]:
        return ""
    out = ["## Latest releases", ""]
    out += [f'- [{md(r["repo"])} {md(r["tag"])}]({safe_url(r["url"])}) ({r["date"]})' for r in d["releases"]]
    return "\n".join(out)


def block_articles(cfg: dict) -> str:
    arts = [a for a in cfg.get("articles", []) if safe_url(a.get("url", ""))]
    if not arts:
        return ""
    return "## Articles\n\n" + "\n".join(f'- [{md(a["title"])}]({a["url"]})' for a in arts[:5])


# ---------------------------------------------------------------- main
def build_static(cfg: dict) -> None:
    both(BANNERS / "profile-banner", banner, cfg)
    for i, item in enumerate(cfg.get("focus", [])):
        both(CARDS / f"focus-{i + 1}", focus_card, item, i)
    for name, t in THEMES.items():
        write_atomic(CARDS / f"stack-used-{name}.svg", logo_card(t, cfg["stack"]["used"], "Used in real work", name))
        if cfg["stack"].get("exploring"):
            write_atomic(CARDS / f"stack-exploring-{name}.svg",
                         logo_card(t, [{"group": "Exploring", "items": cfg["stack"]["exploring"]}],
                                   "Currently exploring", name))
    for c in cfg.get("contacts", []):
        slug = re.sub(r"[^a-z0-9]+", "-", c["label"].lower()).strip("-")
        both(CARDS / f"contact-{slug}", contact_button, c["label"])


def main() -> int:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    build_static(cfg)
    readme = README.read_text(encoding="utf-8")
    readme = replace_block(readme, "CONTACTS", block_contacts(cfg))
    readme = replace_block(readme, "BUILDING", block_building(cfg))
    readme = replace_block(readme, "ARTICLES", block_articles(cfg))

    if "--offline" in sys.argv:
        write_atomic(README, readme)
        return 0
    try:
        d = fetch(cfg, os.environ.get("GITHUB_TOKEN"))
    except ApiError as e:
        print(f"API error, keeping previous files: {e}", file=sys.stderr)
        write_atomic(README, readme)
        return 0

    status_by_repo = {f["repo"]: f.get("status", "") for f in cfg.get("featured", [])}
    dyn: dict[Path, str] = {}
    for name, t in THEMES.items():
        dyn[ANALYTICS / f"status-{name}.svg"] = status_card(t, cfg, d)
        dyn[ANALYTICS / f"stats-{name}.svg"] = stats_card(t, d)
        dyn[ANALYTICS / f"languages-{name}.svg"] = languages_card(t, d)
        for repo, st in status_by_repo.items():
            if repo in d["repos"]:
                dyn[PROJECTS / f"{repo}-{name}.svg"] = project_card(t, d["repos"][repo], st)

    blocks = {"ACTIVITY": block_activity(d), "RECENT_PROJECTS": block_recent(d),
              "RELEASES": block_releases(d)}
    digest = hashlib.sha256(("".join(dyn[k] for k in sorted(dyn)) + json.dumps(blocks, sort_keys=True)
                             + json.dumps(cfg, sort_keys=True)).encode()).hexdigest()
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if state.get("hash") != digest:
        state = {"hash": digest, "last_changed": dt.date.today().isoformat()}
        write_atomic(STATE, json.dumps(state, indent=2) + "\n")

    for p, s in dyn.items():
        write_atomic(p, s)
    readme = replace_block(readme, "FEATURED", block_featured(cfg, d))
    for k, v in blocks.items():
        readme = replace_block(readme, k, v)
    readme = replace_block(readme, "STAMP", f'<sub>Data from the public GitHub API. Last changed {state["last_changed"]}. '
                                            f'Refreshed daily by GitHub Actions.</sub>')
    write_atomic(README, readme)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # never break the workflow on unexpected data
        print(f"unexpected error, keeping previous files: {e!r}", file=sys.stderr)
        sys.exit(0)
