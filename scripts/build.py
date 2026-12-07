#!/usr/bin/env python3
"""Prints today's edition of The Karnik Times: every SVG in assets/paper/ plus README.md.

Each page is typeset here by hand: text is measured with the real font metrics, so lines wrap
and justify like newsprint. Fonts are subset to the characters a page uses and embedded in it,
because an SVG shown through <img> cannot load anything from outside itself.

Every page comes in two editions: "morning" (light) and "night" (dark), swapped by <picture>.

Runs every morning in .github/workflows/edition.yml.  Needs: pip install fonttools brotli pillow
Edit the copy in this file, never README.md: the build overwrites it.
"""
from __future__ import annotations

import base64
import datetime as dt
import html
import io
import json
import math
import os
import re
import urllib.request
from collections import defaultdict
from pathlib import Path

from fontTools import subset as ftsubset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from PIL import Image, ImageOps

USER = "kaustubh-karnik"
SITE = "https://kaustubhkarnik.dev"
REPO_URL = f"https://github.com/{USER}"
ROOT = Path(__file__).resolve().parent.parent
FONT_DIR = ROOT / "assets" / "fonts"
OUT = ROOT / "assets" / "paper"
DATA = ROOT / "data"
W = 880
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NOW = dt.datetime.now(IST)
TOKEN = os.environ.get("GITHUB_TOKEN")

THEMES = {
    "morning": dict(paper="#f3eee2", ink="#17191e", muted="#5f5a4f", faint="#d6cdb8",
                    accent="#e0501c", label="MORNING EDITION", grain="0", grain_a=".09"),
    "night": dict(paper="#10141b", ink="#ece5d3", muted="#9d988b", faint="#2c3442",
                  accent="#ff6a33", label="NIGHT EDITION", grain="1", grain_a=".05"),
}

# ---------------------------------------------------------------------------------------------
# Fonts: OFL-licensed, see assets/fonts/README.md
# ---------------------------------------------------------------------------------------------
FONT_SPECS = {
    "black": ("UnifrakturMaguntia-Book.ttf", None),                                   # masthead
    "display": ("newsreader-latin-opsz-normal.woff2", {"wght": 700, "opsz": 60}),     # headlines
    "serif": ("newsreader-latin-opsz-normal.woff2", {"wght": 430, "opsz": 14}),       # body copy
    "italic": ("newsreader-latin-opsz-italic.woff2", {"wght": 430, "opsz": 16}),      # decks, captions
    "sans": ("archivo-latin-wdth-normal.woff2", {"wght": 650, "wdth": 100}),          # labels
    "wide": ("archivo-latin-wdth-normal.woff2", {"wght": 900, "wdth": 125}),          # stamps, ticker
}
_font_bytes: dict[str, bytes] = {}
_metrics: dict[str, tuple] = {}
MISSING: dict[str, set] = defaultdict(set)


def font_bytes(key: str) -> bytes:
    if key not in _font_bytes:
        file, axes = FONT_SPECS[key]
        font = TTFont(FONT_DIR / file)
        if axes:
            font = instancer.instantiateVariableFont(font, axes)
        font.flavor = None
        buf = io.BytesIO()
        font.save(buf)
        _font_bytes[key] = buf.getvalue()
    return _font_bytes[key]


def measure(key: str, text: str, size: float, ls: float = 0) -> float:
    if key not in _metrics:
        f = TTFont(io.BytesIO(font_bytes(key)))
        _metrics[key] = (f.getBestCmap(), f["hmtx"].metrics, f["head"].unitsPerEm)
    cmap, hmtx, upm = _metrics[key]
    total = 0
    for ch in text:
        glyph = cmap.get(ord(ch))
        if glyph is None:
            MISSING[key].add(ch)
            glyph = ".notdef"
        total += hmtx[glyph][0]
    return total * size / upm + ls * len(text)


def font_face(key: str, chars: set[str]) -> str:
    font = TTFont(io.BytesIO(font_bytes(key)))
    sub = ftsubset.Subsetter(ftsubset.Options())
    sub.populate(text="".join(sorted(chars)) + " ")
    sub.subset(font)
    font.flavor = "woff2"
    buf = io.BytesIO()
    font.save(buf)
    return base64.b64encode(buf.getvalue()).decode()


# ---------------------------------------------------------------------------------------------
# A tiny SVG typesetter
# ---------------------------------------------------------------------------------------------
def esc(s: str) -> str:
    return html.escape(s, quote=True)


class Page:
    def __init__(self, theme: str, title: str, width: int = W, height: int = 0):
        self.theme, self.t, self.title = theme, THEMES[theme], title
        self.w, self.h = width, height
        self.body: list[str] = []
        self.chars: dict[str, set] = defaultdict(set)
        self.css: list[str] = []

    def c(self, name: str) -> str:
        return self.t.get(name, name)

    def add(self, s: str) -> None:
        self.body.append(s)

    def text(self, x, y, s, font, size, fill="ink", anchor="start", ls=0, attrs="") -> None:
        self.chars[font].update(s)
        extra = (f' text-anchor="{anchor}"' if anchor != "start" else "") + (f' letter-spacing="{ls}"' if ls else "")
        self.add(f'<text x="{x:.1f}" y="{y:.1f}" class="{font}" font-size="{size}" fill="{self.c(fill)}"{extra} {attrs}>{esc(s)}</text>')

    def rule(self, x1, y, x2, width=1.0, color="ink", dash="") -> None:
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<line x1="{x1}" y1="{y}" x2="{x2}" y2="{y}" stroke="{self.c(color)}" stroke-width="{width}"{d}/>')

    def vrule(self, x, y1, y2, width=1.0, color="ink") -> None:
        self.add(f'<line x1="{x}" y1="{y1}" x2="{x}" y2="{y2}" stroke="{self.c(color)}" stroke-width="{width}"/>')

    def render(self) -> str:
        faces = "".join(
            f"@font-face{{font-family:kt-{k};src:url(data:font/woff2;base64,{font_face(k, v)}) format('woff2')}}.{k}{{font-family:kt-{k}}}"
            for k, v in sorted(self.chars.items()) if v)
        css = faces + "".join(self.css) + "@media (prefers-reduced-motion:reduce){*{animation:none!important}}"
        g = self.t["grain"]
        grain = (f'<filter id="grain" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency=".85" numOctaves="2" stitchTiles="stitch"/>'
                 f'<feColorMatrix values="0 0 0 0 {g} 0 0 0 0 {g} 0 0 0 0 {g} 0 0 0 {self.t["grain_a"]} 0"/></filter>')
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}" height="{self.h}" role="img" aria-label="{esc(self.title)}">'
                f'<title>{esc(self.title)}</title><style>{css}</style><defs>{grain}</defs>'
                f'<rect width="100%" height="100%" fill="{self.c("paper")}"/>{"".join(self.body)}'
                f'<rect width="100%" height="100%" filter="url(#grain)"/></svg>')


def wrap(text: str, font: str, size: float, width, ls: float = 0) -> list[str]:
    width_of = width if callable(width) else (lambda i: width)
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and measure(font, trial, size, ls) > width_of(len(lines)):
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def set_lines(p: Page, lines, x, y, font, size, lh, fill="ink", width=None, justify=False, indent=None, anchor="start", ls=0) -> float:
    """Draws wrapped lines (justified like a newspaper column if asked) and returns the y after them."""
    for i, line in enumerate(lines):
        attrs = ""
        if justify and width and i < len(lines) - 1:
            target = width(i) if callable(width) else width
            spaces = line.count(" ")
            if spaces:
                extra = (target - measure(font, line, size, ls)) / spaces
                if 0 < extra < size * 0.8:
                    attrs = f'word-spacing="{extra:.2f}"'
        p.text(x + (indent(i) if indent else 0), y + i * lh, line, font, size, fill, anchor, ls, attrs)
    return y + len(lines) * lh


def fit(font: str, text: str, width: float, start: float, ls: float = 0) -> float:
    size = start
    while size > 6 and measure(font, text, size, ls) > width:
        size -= 0.5
    return size


def tri(p: Page, x, y, s, up=True, color="accent") -> None:
    pts = f"{x},{y} {x + s},{y} {x + s / 2},{y - s * 0.9}" if up else f"{x},{y - s * 0.9} {x + s},{y - s * 0.9} {x + s / 2},{y}"
    p.add(f'<polygon points="{pts}" fill="{p.c(color)}"/>')


def arrow(p: Page, x, y, length=16, color="accent") -> None:
    c = p.c(color)
    p.add(f'<path d="M{x} {y}h{length}m-5 -4.5 5 4.5-5 4.5" fill="none" stroke="{c}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>')


def section_head(p: Page, label: str, note: str, y: float = 18) -> float:
    p.add(f'<rect x="24" y="{y}" width="{W - 48}" height="5" fill="{p.c("ink")}"/>')
    p.text(24, y + 33, label, "wide", 21, ls=0.5)
    p.text(W - 24, y + 31, note, "italic", 13, "muted", anchor="end")
    p.rule(24, y + 45, W - 24, 1)
    return y + 45


def roman(n: int) -> str:
    out = ""
    for v, s in [(10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]:
        while n >= v:
            out += s
            n -= v
    return out


# ---------------------------------------------------------------------------------------------
# Live data: the contribution calendar (public HTML, no token needed) and repo languages
# ---------------------------------------------------------------------------------------------
def http(url: str, api: bool = False) -> bytes:
    headers = {"User-Agent": "the-karnik-times"}
    if api:
        headers["Accept"] = "application/vnd.github+json"
        if TOKEN:
            headers["Authorization"] = f"Bearer {TOKEN}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
        return r.read()


def contributions() -> list[tuple[dt.date, int]]:
    page = http(f"https://github.com/users/{USER}/contributions").decode()
    dates = {cid: d for d, cid in re.findall(r'data-date="(\d{4}-\d\d-\d\d)" id="(contribution-day-component-[\d-]+)"', page)}
    days = []
    for cid, tip in re.findall(r'<tool-tip[^>]*for="(contribution-day-component-[\d-]+)"[^>]*>([^<]*)<', page):
        m = re.match(r"\s*([\d,]+|No) contribution", tip)
        if cid in dates and m:
            days.append((dt.date.fromisoformat(dates[cid]), 0 if m[1] == "No" else int(m[1].replace(",", ""))))
    return sorted(d for d in days if d[0] <= NOW.date())


IGNORED_LANGS = {"CMake", "C++", "C", "Swift", "Objective-C", "Kotlin", "Ruby", "Dockerfile", "Batchfile",
                 "Shell", "PowerShell", "Procfile", "Makefile"}  # build scaffolding, not code I wrote


def languages() -> list[tuple[str, float]]:
    totals: dict[str, int] = defaultdict(int)
    for repo in json.loads(http(f"https://api.github.com/users/{USER}/repos?per_page=100&type=owner", api=True)):
        if repo["fork"] or repo["name"] == USER:
            continue
        for lang, size in json.loads(http(repo["languages_url"], api=True)).items():
            if lang not in IGNORED_LANGS:
                totals[lang] += size
    whole = sum(totals.values()) or 1
    return [(k, v * 100 / whole) for k, v in sorted(totals.items(), key=lambda kv: -kv[1])][:5]


def market_data() -> dict:
    data = dict(days=[], weeks=[], total=0, change=None, langs=[], ok=False)
    try:
        days = contributions()
        weeks: dict[dt.date, int] = defaultdict(int)
        for d, n in days:
            weeks[d - dt.timedelta(days=(d.weekday() + 1) % 7)] += n
        counts = [n for _, n in days]
        last, prior = sum(counts[-28:]), sum(counts[-56:-28])
        streak = best_streak = 0
        for n in counts:
            streak = streak + 1 if n else 0
            best_streak = max(best_streak, streak)
        current = 0
        for n in reversed(counts):
            if not n:
                break
            current += 1
        by_weekday: dict[int, int] = defaultdict(int)
        for d, n in days:
            by_weekday[d.weekday()] += n
        best_day = max(days, key=lambda dn: dn[1])
        data.update(days=days, weeks=sorted(weeks.items()), total=sum(counts), last=last, prior=prior,
                    change=((last - prior) * 100 / prior) if prior >= 15 else None,
                    best_streak=best_streak, current=current, best_day=best_day,
                    weekday=max(by_weekday, key=by_weekday.get) if by_weekday else 0, ok=True)
    except Exception as exc:  # the paper still goes out if GitHub is unreachable
        print("contributions unavailable:", exc)
    try:
        data["langs"] = languages()
    except Exception as exc:
        print("languages unavailable:", exc)
    return data


def avatar() -> Image.Image:
    try:
        raw = http(json.loads(http(f"https://api.github.com/users/{USER}", api=True))["avatar_url"] + "&s=200")
    except Exception as exc:
        print("avatar unavailable, using the saved copy:", exc)
        raw = (ROOT / "assets" / "avatar.png").read_bytes()
    return Image.open(io.BytesIO(raw)).convert("RGB")


# ---------------------------------------------------------------------------------------------
# Copy. Everything here comes from the résumé, the repos and their live sites.
# ---------------------------------------------------------------------------------------------
TICKER = [
    "RAG PIPELINE CUTS CROSS-DOCUMENT CONTAMINATION BY 40%",
    "SEVEN AI AGENTS TURN JIRA TICKETS INTO TESTED PATCHES",
    "POPREELS LIVE ON AWS GRAVITON, COMPUTE BILL DOWN ~30%",
    "TRACK WIN AT HACKTU 7.0, THAPAR UNIVERSITY",
    "TOP 5 AT SMART INDIA HACKATHON 2024",
    "FINAL-YEAR AI & DATA SCIENCE AT VESIT, CGPA 8.78",
    "KARNIK SEEKS ZERO-TO-ONE TEAM, INTERVIEWS OPEN",
]

LEAD = dict(
    kicker="EXCLUSIVE  ·  INDUSTRY",
    head="Local engineer teaches machines to read 10,000 financial documents",
    deck="At Thought Paradigm, a new retrieval pipeline cut cross-document contamination by 40%, and AI agents took over the bookkeeping.",
    byline="BY KAUSTUBH KARNIK  ·  SOFTWARE DEVELOPMENT INTERN, THOUGHT PARADIGM  ·  DEC 2025 – JUN 2026",
    body=("At Thought Paradigm, Karnik built KnowTrace, a production retrieval-augmented generation system "
          "that searches more than 10,000 financial documents with HuggingFace, PyTorch and pgvector. A "
          "multi-stage pipeline of BM25, reranking and MMR cut cross-document contamination by 40%. He then "
          "put LangGraph agents to work on the books: with fuzzy matching and human-in-the-loop checkpoints, "
          "they turn PDF, Excel and CSV files into double-entry records and Excel reports. Documents arrive "
          "through an async ingestion pipeline on Celery and Redis, deployed on GCP. To keep the bill honest, "
          "he benchmarked Groq, Cerebras and OpenRouter against open models including Qwen3, DeepSeek-R1 and Llama 4."),
    stack="FILED UNDER: RAG · LANGGRAPH · PGVECTOR · CELERY · REDIS · GCP",
    caption=("Our correspondent's preferred office: a campfire in the Sahyadris. He has led weekend treks "
             "for groups of 15–30 with Treks & Trails since 2023."),
    numbers=[("10k+", "DOCUMENTS INDEXED"), ("40%", "LESS CONTAMINATION"), ("8.78", "CGPA AT VESIT"), ("2027", "GRADUATING")],
)

STORIES = [
    dict(slug="mpm-build", url=f"{REPO_URL}/MPM-Build", section="TECHNOLOGY", art="agents",
         head="Seven AI agents fix bugs while their maker sleeps",
         deck="MPM Build reads Jira incident tickets and ships validated code patches, no human in the loop.",
         body=("Built for the Velora Hackathon at MIT Pune, where it finished in the top 12, the LangGraph system "
               "finds the right code through GitHub MCP, using repo profiling and symbol graphs. LLM calls fail over "
               "across Cerebras, OpenRouter and Groq, and every patch must pass a Docker sandbox of pytest, Jest "
               "and compile checks before it leaves."),
         tech="LANGGRAPH · GITHUB MCP · DOCKER · PYTHON", stamp=("TOP 12", "VELORA · MIT PUNE")),
    dict(slug="popreels", url="https://popreels.kaustubhkarnik.dev", section="CULTURE", art="reels",
         head="New short-video app shrinks clips before they leave your phone",
         deck="PopReels brings a snap-scrolling feed, likes, follows and live DMs, and runs on AWS for ~30% less.",
         body=("Messages arrive over Pusher WebSockets, complete with typing indicators, read receipts and presence. "
               "Videos are compressed in the browser with WebCodecs to 1080p H.264, about 19 MB a minute, and go "
               "straight to the ImageKit CDN. Deploys run through GitHub Actions with OIDC, health checks and "
               "automatic rollback onto EC2 Graviton."),
         tech="NEXT.JS 15 · REACT 19 · MONGODB · AWS", stamp=("LIVE", "TAP TO WATCH")),
    dict(slug="farmscan", url=f"{REPO_URL}/farmScan", section="AGRICULTURE", art="satellite",
         head="Satellites keep watch over small farms, warn of crop disease",
         deck="FarmScan, a top-8 finalist at Hackquinox 2.0, reads Sentinel Hub imagery so farmers can act early.",
         body=("The mobile-first PWA tracks NDVI, a satellite measure of plant health, and flags fields where it "
               "drops sharply. Live weather data adds context, and it installs on any phone straight from the "
               "browser, no app store needed."),
         tech="NEXT.JS · SUPABASE · SENTINEL HUB", stamp=("TOP 8", "HACKQUINOX 2.0")),
    dict(slug="vsm-forms", url="https://vsm-forms.vercel.app", section="COMMUNITY", art="forms",
         head="Volunteer builds sign-up site for a Dombivli NGO",
         deck="VSM Forms puts Vivekanand Seva Mandal's registrations and initiatives online, in one place.",
         body=("Karnik volunteered with the Mandal from 2023 to 2025, supporting technical education for "
               "underprivileged communities. The site, built with Next.js and TypeScript, gives the "
               "organisation, running since 1991, a single home for its forms."),
         tech="NEXT.JS · TYPESCRIPT · VERCEL", stamp=("LIVE", "ON VERCEL")),
]

RESULTS = [
    ("HackTU 7.0", "Thapar University", "TRACK WINNER", True),
    ("Smart India Hackathon 2024", "National finals", "TOP 5", False),
    ("Hackquinox 2.0", "FarmScan", "TOP 8", False),
    ("Velora Hackathon", "MIT Pune · MPM Build", "TOP 12", False),
    ("Neurathon", "Finals", "FINALIST", False),
    ("HackCrypt", "Finals", "FINALIST", False),
    ("Syrus Hackathon", "Finals, twice", "FINALIST ×2", False),
]
CERTS = ["GCP Cloud Foundations", "AWS Cloud Foundations", "AWS Cloud Developing"]

ADS = [
    ("WANTED", "Hard, zero-to-one problems. Seeks a team across AI engineering, backend, product and delivery. "
               "Available from May 2027. Apply at kaustubhkarnik.dev", True),
    ("LANGUAGES SPOKEN", "Python, TypeScript, JavaScript and SQL. Fluent. References on GitHub.", False),
    ("AI / ML, FOR HIRE", "PyTorch, HuggingFace, LangGraph, RAG, multi-agent systems and MCP. Will retrieve anything.", False),
    ("WEB & BACKEND", "Next.js, React, Node.js, Tailwind CSS, REST APIs, WebSockets and Celery. Ships same day.", False),
    ("DATA, STORED SAFELY", "PostgreSQL with pgvector, MongoDB and Redis. Vectors kept cool and dry.", False),
    ("CLOUD & DEVOPS", "AWS (EC2, ECR), GCP, Docker, Nginx, Cloudflare and GitHub Actions. Keys never stored.", False),
    ("COMMUNITY NOTICE", "Tech Council, AI Collegion @ VESIT (2024–26): AI/ML workshops and the council's events site.", False),
    ("LOST", "One weekend. Last seen on a Sahyadri trail with 15–30 trekkers. Do not return.", False),
]

COUPONS = [
    ("portfolio", SITE, "PORTFOLIO", "kaustubhkarnik.dev"),
    ("linkedin", "https://linkedin.com/in/kaustubh-karnik", "LINKEDIN", "in/kaustubh-karnik"),
    ("email", "mailto:kaustubhkarnik.dev@gmail.com", "EMAIL", "kaustubhkarnik.dev@gmail.com"),
    ("resume", f"{SITE}/Kaustubh_Karnik_Resume.pdf", "RÉSUMÉ", "one page, PDF"),
]


# ---------------------------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------------------------
def masthead(theme: str, ticker: list[str]) -> Page:
    p = Page(theme, "The Karnik Times: Kaustubh Karnik, AI/ML and backend engineer", height=262)
    issue = f"VOL. {roman(NOW.year - 2022)}  ·  NO. {NOW.timetuple().tm_yday}"
    date = f"{NOW:%A}, {NOW.day} {NOW:%B %Y}".upper()
    p.text(24, 30, issue, "sans", 10, "muted", ls=1.6)
    p.text(W / 2, 30, date, "sans", 10, "muted", "middle", 1.6)
    p.text(W - 24, 30, "MUMBAI, INDIA", "sans", 10, "muted", "end", 1.6)
    p.rule(24, 40, W - 24)

    # the "ears" either side of the nameplate
    for x in (24, W - 24 - 158):
        p.add(f'<rect x="{x}" y="54" width="158" height="96" fill="none" stroke="{p.c("ink")}"/>')
    p.text(103, 72, "MUMBAI WEATHER", "sans", 9, "accent", "middle", 1.6)
    p.text(103, 98, "100% chance", "italic", 17, anchor="middle")
    p.text(103, 118, "of shipping", "italic", 17, anchor="middle")
    p.text(103, 139, "Humidity high, morale higher", "italic", 10.5, "muted", "middle")
    rx = W - 24 - 158
    p.text(rx + 79, 72, "INSIDE TODAY", "sans", 9, "accent", "middle", 1.6)
    for i, (name, pg) in enumerate([("The lead", "A1"), ("Projects", "A2"), ("Markets", "B1"), ("Sports", "C1"), ("Classifieds", "D1")]):
        y = 89 + i * 13.5
        p.text(rx + 12, y, name, "serif", 11.5)
        p.text(rx + 146, y, pg, "sans", 9.5, "muted", "end")
        p.rule(rx + 14 + measure("serif", name, 11.5), y - 2, rx + 132 - measure("sans", pg, 9.5), 0.8, "faint", "1 2.5")

    title = "The Karnik Times"
    size = fit("black", title, 480, 86)
    p.text(W / 2, 124, title, "black", size, anchor="middle")
    p.text(W / 2, 148, "Retrieval, agents and full-stack dispatches, since 2023", "italic", 13, "muted", "middle")
    p.add(f'<rect x="24" y="161" width="{W - 48}" height="3" fill="{p.c("ink")}"/>')
    p.rule(24, 168.5, W - 24)
    p.text(24, 186, p.t["label"], "sans", 10, "accent", ls=1.6)
    p.text(W / 2, 186, "AI/ML  ·  BACKEND  ·  MULTI-AGENT SYSTEMS", "sans", 10, "ink", "middle", 1.6)
    p.text(W - 24, 186, "PRICE: ONE GITHUB STAR", "sans", 10, "muted", "end", 1.6)
    p.rule(24, 196, W - 24)

    # BREAKING ticker: two copies of the tape scroll left forever
    p.add(f'<rect x="24" y="206" width="{W - 48}" height="36" fill="{p.c("ink")}"/>')
    p.add(f'<rect x="24" y="206" width="112" height="36" fill="{p.c("accent")}"/>')
    p.text(80, 229, "BREAKING", "wide", 12, "paper", "middle", 0.8)
    tape = "   •   ".join(ticker) + "   •   "
    tape_w = measure("wide", tape, 12, 0.6)
    p.add('<clipPath id="tape"><rect x="144" y="206" width="704" height="36"/></clipPath><g clip-path="url(#tape)"><g class="tape">')
    for k in range(2):
        p.text(150 + k * tape_w, 229, tape, "wide", 12, "paper", ls=0.6)
    p.add("</g></g>")
    p.css.append(f".tape{{animation:tape {tape_w / 55:.1f}s linear infinite}}@keyframes tape{{to{{transform:translateX(-{tape_w:.1f}px)}}}}")
    p.rule(24, 252, W - 24)
    return p


def halftone(p: Page, img: Image.Image, x: float, y: float, size: float, cells: int = 58) -> None:
    """Newspaper halftone, always ink on newsprint (even in the night edition, like a real photo plate):
    a black screen for tone and an accent screen for the warm colours (the van, the fire)."""
    img = ImageOps.autocontrast(img.resize((cells, cells), Image.LANCZOS), cutoff=2)
    cell = size / cells
    ink, warm = [], []
    for j in range(cells):
        for i in range(cells):
            r, g, b = img.getpixel((i, j))
            lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255
            heat = (r - (g + b) / 2) / 255
            tone = (1 - lum) ** 1.35 * (0.45 if heat > 0.2 else 1)
            cx, cy = x + (i + 0.5) * cell, y + (j + 0.5) * cell
            rad = min(cell * 0.6, cell * 0.62 * math.sqrt(tone))
            if rad > 0.3:
                ink.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad:.2f}"/>')
            if heat > 0.14:
                warm.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{min(cell * .62, cell * .8 * math.sqrt(heat)):.2f}"/>')
    p.add(f'<rect x="{x}" y="{y}" width="{size}" height="{size}" fill="#efe9da"/>'
          f'<g fill="#17191e">{"".join(ink)}</g><g fill="#e0501c" style="mix-blend-mode:multiply">{"".join(warm)}</g>')


def lead(theme: str, portrait: Image.Image) -> Page:
    p = Page(theme, "Lead story: at Thought Paradigm, Kaustubh Karnik built a production RAG system over 10,000 financial documents")
    L, LW, R, RW = 24, 536, 604, 252
    p.text(L, 36, LEAD["kicker"], "sans", 10, "accent", ls=2)
    y = set_lines(p, wrap(LEAD["head"], "display", 36, LW), L, 78, "display", 36, 39)
    y = set_lines(p, wrap(LEAD["deck"], "italic", 17, LW), L, y + 6, "italic", 17, 23)
    y = set_lines(p, wrap(LEAD["byline"], "sans", 9, LW, 1.2), L, y + 8, "sans", 9, 14, "muted", ls=1.2)
    p.rule(L, y - 2, L + LW, 0.8, "faint")

    # body copy in two justified columns, with a drop cap
    gap, size, lh = 24, 13, 18.5
    colw = (LW - gap) / 2
    cap = LEAD["body"][0]
    capw = measure("display", cap, 64) + 6
    width_of = lambda i: colw - capw if i < 3 else colw
    lines = wrap(LEAD["body"][1:], "serif", size, width_of)
    split = max(4, math.ceil(len(lines) / 2))
    top = y + 20
    p.text(L - 2, top + 2 * lh + 3, cap, "display", 64, "accent")
    set_lines(p, lines[:split], L, top, "serif", size, lh, width=width_of, justify=True, indent=lambda i: capw if i < 3 else 0)
    rest = lines[split:]
    set_lines(p, rest, L + colw + gap, top, "serif", size, lh, width=colw, justify=True)
    p.vrule(L + colw + gap / 2, top - 12, top + split * lh - 10, 0.8, "faint")
    y = top + split * lh + 6
    p.text(L, y + 8, LEAD["stack"], "sans", 9, "muted", ls=1.2)
    left_end = y + 16

    # right column: halftone "photo", caption, numbers box
    p.vrule(R - 24, 26, left_end, 1, "faint")
    p.add(f'<rect x="{R}" y="26" width="{RW}" height="{RW}" fill="none" stroke="{p.c("ink")}"/>')
    halftone(p, portrait, R + 4, 30, RW - 8)
    yy = 26 + RW + 18
    p.text(R, yy, "OFF THE CLOCK", "sans", 9, "accent", ls=1.6)
    yy = set_lines(p, wrap(LEAD["caption"], "italic", 12, RW), R, yy + 17, "italic", 12, 16, "muted")
    p.add(f'<rect x="{R}" y="{yy + 4}" width="{RW}" height="3" fill="{p.c("ink")}"/>')
    p.text(R, yy + 22, "BY THE NUMBERS", "sans", 9, ls=1.6)
    for k, (num, label) in enumerate(LEAD["numbers"]):
        cx, cy = R + (k % 2) * (RW / 2), yy + 58 + (k // 2) * 52
        p.text(cx, cy, num, "display", 30, "accent" if k == 1 else "ink")
        p.text(cx, cy + 15, label, "sans", 8, "muted", ls=1)
    right_end = yy + 58 + 52 + 26
    p.h = math.ceil(max(left_end, right_end) + 14)
    return p


def stamp_width(big: str, small: str) -> float:
    return max(measure("wide", big, 20, 1), measure("sans", small, 8, 1.4)) + 26


def stamp(p: Page, cx, cy, big, small, rot=-8) -> None:
    bw = stamp_width(big, small)
    c = p.c("accent")
    p.add(f'<g transform="translate({cx} {cy}) rotate({rot})"><g class="stamp" opacity=".92">'
          f'<rect x="{-bw / 2}" y="-27" width="{bw}" height="50" rx="4" fill="{p.c("paper")}" stroke="{c}" stroke-width="2.5"/>'
          f'<rect x="{-bw / 2 + 4}" y="-23" width="{bw - 8}" height="42" rx="2" fill="none" stroke="{c}" stroke-width="1"/>')
    p.text(0, 1, big, "wide", 20, "accent", "middle", 1)
    p.text(0, 14, small, "sans", 8, "accent", "middle", 1.4)
    p.add("</g></g>")
    p.css.append(".stamp{transform-box:fill-box;transform-origin:center;animation:thud .6s cubic-bezier(.3,1.6,.5,1) 1.2s both}"
                 "@keyframes thud{from{opacity:0;transform:scale(2.2)}}")


def art(p: Page, kind: str, x, y, w, h) -> None:
    ink, acc, paper, faint = p.c("ink"), p.c("accent"), p.c("paper"), p.c("faint")
    sw = 'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"'
    a = p.add
    if kind == "agents":
        a(f'<rect x="{x + 6}" y="{y + 28}" width="64" height="76" rx="4" fill="{paper}" stroke="{ink}" {sw}/>')
        p.text(x + 38, y + 46, "BUG #482", "sans", 8, "accent", "middle", 1)
        for k in range(4):
            p.rule(x + 16, y + 60 + k * 10, x + 60 - (k % 2) * 14, 1.6, "faint")
        pts = [(x + 104 + k * 33, y + 66 + (-1) ** k * 22) for k in range(7)]
        path = f"M{x + 72} {y + 66} " + " ".join(f"L{px} {py}" for px, py in pts) + f" L{x + w - 74} {y + 66}"
        a(f'<path d="{path}" fill="none" stroke="{ink}" stroke-width="1.6" stroke-dasharray="5 5" class="flow"/>')
        p.css.append(".flow{animation:flow 1.2s linear infinite}@keyframes flow{to{stroke-dashoffset:-20}}")
        for k, (px, py) in enumerate(pts):
            last = k == 6
            a(f'<circle cx="{px}" cy="{py}" r="13" fill="{acc if last else paper}" stroke="{ink}" {sw}/>')
            p.text(px, py + 4, str(k + 1), "sans", 11, "paper" if last else "ink", "middle")
        fx = x + w - 70
        a(f'<path d="M{fx} {y + 28}h46l14 14v62h-60z" fill="{paper}" stroke="{ink}" {sw}/><path d="M{fx + 46} {y + 28}v14h14" fill="none" stroke="{ink}" {sw}/>')
        for k in range(3):
            p.rule(fx + 10, y + 54 + k * 10, fx + 46 - k * 8, 1.6, "faint")
        a(f'<circle cx="{fx + 44}" cy="{y + 92}" r="13" fill="{acc}"/><path d="M{fx + 37} {y + 92}l5 5 9-10" fill="none" stroke="{paper}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>')
        for lx, label in [(x + 38, "TICKET"), (x + w / 2, "7 AGENTS"), (fx + 30, "PATCH")]:
            p.text(lx, y + h - 4, label, "sans", 8, "muted", "middle", 1.2)
    elif kind == "reels":
        cx = x + w / 2
        for dx, rot, big in [(-92, -11, False), (92, 11, False), (0, 0, True)]:
            pw, ph = (62, 112) if big else (52, 94)
            a(f'<g transform="translate({cx + dx} {y + h / 2 + 2}) rotate({rot})">'
              f'<rect x="{-pw / 2}" y="{-ph / 2}" width="{pw}" height="{ph}" rx="9" fill="{acc if big else paper}" fill-opacity="{1 if big else 1}" stroke="{ink}" {sw}/>'
              f'<rect x="{-pw / 2 + 5}" y="{-ph / 2 + 9}" width="{pw - 10}" height="{ph - 18}" rx="3" fill="{paper if big else faint}" fill-opacity="{.25 if big else .7}"/>'
              f'<circle r="{13 if big else 10}" fill="{paper}" stroke="{ink}" {sw}/><path d="M{-4 if big else -3} {-6 if big else -5}l{11 if big else 9} {6 if big else 5}-{11 if big else 9} {6 if big else 5}z" fill="{ink}"/>'
              f'<rect x="{-pw / 2 + 8}" y="{ph / 2 - 16}" width="{pw - 16}" height="3" rx="1.5" fill="{paper}" opacity=".8"/></g>')
        heart = "M0 3C-4-3-11 0-7 5L0 11 7 5C11 0 4-3 0 3Z"
        for k, (hx, d) in enumerate([(cx + 40, 0), (cx + 52, .9), (cx + 34, 1.8)]):
            a(f'<path d="{heart}" fill="{acc}" stroke="{ink}" stroke-width="1" class="heart" style="animation-delay:{d}s" transform="translate({hx} {y + 92})"/>')
        p.css.append(".heart{transform-box:fill-box;animation:rise 2.7s ease-out infinite}@keyframes rise{0%{opacity:0;translate:0 0}20%{opacity:1}100%{opacity:0;translate:6px -70px}}")
        a(f'<rect x="{cx - 150}" y="{y + 20}" width="54" height="24" rx="12" fill="{paper}" stroke="{ink}" {sw}/>')
        for k in range(3):
            a(f'<circle cx="{cx - 136 + k * 13}" cy="{y + 32}" r="3" fill="{ink}" class="dot" style="animation-delay:{k * .2}s"/>')
        p.css.append(".dot{animation:blink 1.2s infinite}@keyframes blink{50%{opacity:.15}}")
    elif kind == "satellite":
        sx, sy = x + 52, y + 30
        a(f'<g transform="translate({sx} {sy}) rotate(-18)"><rect x="-12" y="-9" width="24" height="18" rx="2" fill="{acc}" stroke="{ink}" {sw}/>'
          f'<rect x="-46" y="-7" width="30" height="14" fill="{paper}" stroke="{ink}" {sw}/><rect x="16" y="-7" width="30" height="14" fill="{paper}" stroke="{ink}" {sw}/>'
          f'<path d="M-36 -7v14M-26 -7v14M26 -7v14M36 -7v14" stroke="{ink}" stroke-width="1"/></g>')
        # a field seen at an angle: rows of parallelogram plots, each row shifted left by k
        fx0, fy0, cols, rows, cw, chh, k = x + 112, y + 50, 9, 3, 28, 18, 9
        a(f'<path d="M{sx + 4} {sy + 12}L{fx0 + k * rows} {fy0}M{sx + 10} {sy + 10}L{fx0 + cols * cw + k * rows} {fy0}" stroke="{acc}" stroke-width="1.2" stroke-dasharray="3 4"/>')
        shades = [.12, .3, .45, .2, .5, .38, .15, .42, .28]
        for r in range(rows):
            for c in range(cols):
                px, py = fx0 + c * cw + k * (rows - r), fy0 + r * chh
                sick = (r, c) in {(1, 6), (2, 6), (1, 7)}
                fill, op = (acc, .85) if sick else (ink, shades[(r * 4 + c) % 9])
                a(f'<path d="M{px} {py}h{cw}l{-k} {chh}h{-cw}z" fill="{fill}" fill-opacity="{op}" stroke="{paper}" stroke-width="1.5"/>')
        a(f'<rect x="{fx0}" y="{fy0 - 2}" width="5" height="{rows * chh + 4}" fill="{acc}" opacity=".55" class="scan"/>')
        p.css.append(f".scan{{animation:scan 3.4s ease-in-out infinite alternate}}@keyframes scan{{to{{transform:translateX({cols * cw + k * rows - 5}px)}}}}")
        px, py = fx0 + 6.5 * cw + k * 2, fy0 - 6
        a(f'<path d="M{px} {py}c-9 0-12-8-12-12a12 12 0 0 1 24 0c0 4-3 12-12 12z" fill="{acc}" stroke="{ink}" {sw}/>')
        p.text(px, py - 9, "!", "wide", 12, "paper", "middle")
        p.text(x + 52, y + h - 4, "SENTINEL HUB", "sans", 8, "muted", "middle", 1.2)
        p.text(fx0 + cols * cw / 2 + k, y + h - 4, "NDVI BY FIELD  ·  RED = STRESS", "sans", 8, "muted", "middle", 1.2)
    elif kind == "forms":
        bx, by = x + 40, y + 8
        a(f'<rect x="{bx}" y="{by + 6}" width="104" height="{h - 18}" rx="6" fill="{paper}" stroke="{ink}" {sw}/>'
          f'<rect x="{bx + 32}" y="{by}" width="40" height="14" rx="4" fill="{acc}" stroke="{ink}" {sw}/>')
        for k in range(4):
            yy = by + 36 + k * 21
            a(f'<rect x="{bx + 12}" y="{yy - 9}" width="11" height="11" rx="2" fill="none" stroke="{ink}" stroke-width="1.5"/>')
            p.rule(bx + 30, yy - 3, bx + 90 - (k % 2) * 16, 1.6, "faint")
            if k < 2:
                a(f'<path d="M{bx + 14} {yy - 4}l3 3 6-7" fill="none" stroke="{acc}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>')
        a(f'<g transform="translate({bx + 120} {by + 70}) rotate(35)"><rect x="-4" y="-40" width="8" height="58" rx="2" fill="{ink}"/><path d="M-4 18l4 10 4-10z" fill="{acc}"/></g>')
        for k in range(4):
            px, py = x + 216 + k * 44, y + 70 + (k % 2) * 8
            fill = acc if k == 1 else paper
            a(f'<circle cx="{px}" cy="{py - 18}" r="11" fill="{fill}" stroke="{ink}" {sw}/><path d="M{px - 18} {py + 22}a18 18 0 0 1 36 0z" fill="{fill}" stroke="{ink}" {sw}/>')
        p.text(x + 288, y + h - 4, "SINCE 1991, NOW ONLINE", "sans", 8, "muted", "middle", 1.2)


def story(theme: str, s: dict, height: int | None = None) -> Page:
    SW, M = 430, 20
    IW = SW - 2 * M
    p = Page(theme, f'{s["section"].title()}: {s["head"]}', width=SW)
    p.add(f'<rect x="{M}" y="16" width="{IW}" height="4" fill="{p.c("ink")}"/>')
    p.text(M, 38, s["section"], "sans", 9.5, "accent", ls=2)
    big, small = s["stamp"]
    bw = stamp_width(big, small)
    first = lambda i: IW - bw - 8 if i == 0 else IW
    y = set_lines(p, wrap(s["head"], "display", 23, first), M, 68, "display", 23, 26)
    y = set_lines(p, wrap(s["deck"], "italic", 14, IW), M, y + 2, "italic", 14, 19, "muted")
    art(p, s["art"], M, y + 2, IW, 128)
    stamp(p, SW - M - bw / 2 + 2, 46, big, small, -6)
    y = set_lines(p, wrap(s["body"], "serif", 13, IW), M, y + 152, "serif", 13, 18, width=IW, justify=True)
    natural = y + 40
    p.h = height or math.ceil(natural)
    p.rule(M, p.h - 38, SW - M, 0.8, "faint")
    p.text(M, p.h - 18, s["tech"], "sans", 8.5, "muted", ls=1.1)
    p.text(SW - M - 22, p.h - 18, "READ MORE", "sans", 8.5, "accent", "end", 1.4)
    arrow(p, SW - M - 17, p.h - 21, 15)
    p.natural = natural
    return p


WEEKDAYS = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]


def markets(theme: str, m: dict) -> Page:
    p = Page(theme, "Markets: Kaustubh Karnik's GitHub contributions over the last 52 weeks, charted like a stock", height=352)
    section_head(p, "MARKETS", f"Data: GitHub contributions, closing {NOW.day} {NOW:%b %Y}")
    p.text(24, 102, "$KRNK", "wide", 26)
    p.text(24 + measure("wide", "$KRNK", 26) + 12, 100, "KARNIK COMMIT EXCHANGE  ·  52 WEEKS", "sans", 9, "muted", ls=1.4)
    total = f"{m['total']:,}"
    p.text(24, 146, total, "display", 42)
    tx = 24 + measure("display", total, 42) + 10
    p.text(tx, 146, "contributions", "italic", 14, "muted")
    tx += measure("italic", "contributions", 14) + 18
    if m.get("change") is not None:
        up = m["change"] >= 0
        tri(p, tx, 145, 11, up, "accent" if up else "ink")
        p.text(tx + 16, 145, f"{'+' if up else '−'}{abs(m['change']):.1f}% vs the 4 weeks before", "sans", 11, "accent" if up else "ink")
    elif m["ok"]:
        up = m["last"] >= m["prior"]
        tri(p, tx, 145, 11, up, "accent" if up else "ink")
        p.text(tx + 16, 145, f"{m['last']} in the last 4 weeks, {m['prior']} the 4 before", "sans", 11, "accent" if up else "ink")

    cx, cy, cw, ch = 24, 172, 556, 128
    weeks = m["weeks"]
    peak = max([n for _, n in weeks] + [1])
    for k in range(3):
        gy = cy + ch - ch * k / 2
        p.rule(cx, gy, cx + cw, 0.8, "faint", "" if k == 0 else "2 3")
        p.text(cx + cw + 6, gy + 3, f"{round(peak * k / 2)}", "sans", 8, "muted")
    if weeks:
        step = cw / max(len(weeks) - 1, 1)
        pts = [(cx + i * step, cy + ch - n / peak * ch * 0.92) for i, (_, n) in enumerate(weeks)]
        line = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f} {y:.1f}" for i, (x, y) in enumerate(pts))
        length = sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)) + 1
        p.add(f'<path d="{line} L{pts[-1][0]:.1f} {cy + ch} L{cx} {cy + ch}Z" fill="{p.c("accent")}" fill-opacity=".14"/>')
        p.add(f'<path d="{line}" fill="none" stroke="{p.c("accent")}" stroke-width="2.2" stroke-linejoin="round" class="draw"/>')
        p.css.append(f".draw{{stroke-dasharray:{length:.0f};animation:draw 2.4s ease-out both}}@keyframes draw{{from{{stroke-dashoffset:{length:.0f}}}}}")
        hi = max(range(len(weeks)), key=lambda i: weeks[i][1])
        hx, hy = pts[hi]
        p.add(f'<circle cx="{hx:.1f}" cy="{hy:.1f}" r="4" fill="{p.c("paper")}" stroke="{p.c("ink")}" stroke-width="1.6"/>')
        label = f"52-WK HIGH: {weeks[hi][1]}"
        lw = measure("sans", label, 8.5, 1)
        lx = min(max(hx - lw / 2, cx), cx + cw - lw)
        p.text(lx, max(hy - 10, cy - 2), label, "sans", 8.5, ls=1)
        last_month = None
        last_x = -99
        for i, (d, _) in enumerate(weeks):
            x = cx + i * step
            if d.month != last_month and x - last_x > 34:
                p.text(x, cy + ch + 16, d.strftime("%b").upper(), "sans", 8, "muted", ls=1)
                last_x = x
            last_month = d.month
    else:
        p.text(cx + cw / 2, cy + ch / 2, "Trading halted: GitHub data unavailable today", "italic", 14, "muted", "middle")

    R, RW = 624, 232
    p.vrule(R - 16, 82, 330, 1, "faint")
    p.text(R, 98, "TOP HOLDINGS", "sans", 9, "accent", ls=1.6)
    for i, (lang, pct) in enumerate(m["langs"]):
        y = 122 + i * 26
        p.text(R, y, lang, "serif", 13)
        p.text(R + RW, y, f"{pct:.1f}%", "sans", 10, "muted", "end")
        p.add(f'<rect x="{R}" y="{y + 6}" width="{RW}" height="4" fill="{p.c("faint")}"/><rect x="{R}" y="{y + 6}" width="{RW * pct / 100:.1f}" height="4" fill="{p.c("accent" if i == 0 else "ink")}"/>')
    if m["ok"]:
        p.text(R, 268, "MARKET STATS", "sans", 9, "accent", ls=1.6)
        bd, bn = m["best_day"]
        days = lambda n: f"{n} day" + ("" if n == 1 else "s")
        stats = [("Longest streak", days(m["best_streak"])), ("Current streak", days(m["current"])),
                 ("Busiest day", f"{bd.day} {bd:%b} ({bn})"), ("Trades most on", WEEKDAYS[m["weekday"]])]
        for i, (k, v) in enumerate(stats):
            y = 288 + i * 17
            p.text(R, y, k, "serif", 12, "muted")
            p.text(R + RW, y, v, "sans", 10.5, anchor="end")
    return p


def sports(theme: str) -> Page:
    p = Page(theme, "Sports: hackathon results. Track winner at HackTU 7.0, top 5 at Smart India Hackathon 2024, and five more finals", height=342)
    section_head(p, "SPORTS", "Hackathon league, season results")
    TX = 24
    for x, label in [(TX, "EVENT"), (TX + 250, "VENUE / ENTRY"), (TX + 556, "RESULT")]:
        p.text(x, 92, label, "sans", 8.5, "muted", "end" if label == "RESULT" else "start", 1.6)
    for i, (event, venue, result, win) in enumerate(RESULTS):
        y = 120 + i * 30
        p.rule(TX, y - 21, TX + 556, 0.8, "faint")
        p.text(TX, y, event, "display", 15)
        p.text(TX + 250, y, venue, "italic", 13, "muted")
        rw = measure("sans", result, 9, 1.2) + 16
        if win:
            p.add(f'<rect x="{TX + 556 - rw}" y="{y - 14}" width="{rw}" height="19" rx="2" fill="{p.c("accent")}"/>')
            p.text(TX + 556 - rw / 2, y - 1, result, "sans", 9, "paper", "middle", 1.2)
        else:
            p.add(f'<rect x="{TX + 556 - rw}" y="{y - 14}" width="{rw}" height="19" rx="2" fill="none" stroke="{p.c("ink")}"/>')
            p.text(TX + 556 - rw / 2, y - 1, result, "sans", 9, "ink", "middle", 1.2)
    R, RW = 624, 232
    p.vrule(R - 16, 82, 320, 1, "faint")
    p.text(R, 98, "SEASON RECORD", "sans", 9, "accent", ls=1.6)
    for k, (num, label) in enumerate([("1", "TRACK TITLE"), ("7", "FINALS")]):
        x = R + k * 118
        p.text(x, 158, num, "display", 60, "accent" if k == 0 else "ink")
        p.text(x, 176, label, "sans", 8.5, "muted", ls=1.4)
    p.add(f'<rect x="{R}" y="200" width="{RW}" height="3" fill="{p.c("ink")}"/>')
    p.text(R, 222, "CERTIFIED", "sans", 9, "accent", ls=1.6)
    for i, cert in enumerate(CERTS):
        y = 246 + i * 22
        p.add(f'<path d="M{R} {y - 4}l3.5 3.5 7-8" fill="none" stroke="{p.c("accent")}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>')
        p.text(R + 18, y, cert, "serif", 13)
    return p


def classifieds(theme: str) -> Page:
    p = Page(theme, "Classifieds: tech stack. Python, TypeScript, PyTorch, LangGraph, Next.js, PostgreSQL, AWS and more. Wanted: zero-to-one problems")
    top = section_head(p, "CLASSIFIEDS", "Skills, notices and one urgent want ad") + 16
    cols, gap = 4, 16
    colw = (W - 48 - gap * (cols - 1)) / cols
    heights = [top] * cols
    for head, body, hot in ADS:
        c = heights.index(min(heights))
        x, y = 24 + c * (colw + gap), heights[c]
        lines = wrap(body, "serif", 12, colw - 20)
        hlines = wrap(head, "sans", 10, colw - 20, 1)
        h = 14 + len(hlines) * 14 + 6 + len(lines) * 16 + 8
        if hot:
            p.add(f'<rect x="{x}" y="{y}" width="{colw}" height="{h}" fill="{p.c("accent")}" fill-opacity=".08" stroke="{p.c("accent")}" stroke-width="2.2"/>')
            p.add(f'<rect x="{x}" y="{y}" width="{colw}" height="{len(hlines) * 14 + 12}" fill="{p.c("accent")}"/>')
        else:
            p.add(f'<rect x="{x}" y="{y}" width="{colw}" height="{h}" fill="none" stroke="{p.c("ink")}" stroke-width=".9"/>')
        yy = set_lines(p, hlines, x + 10, y + 18, "sans", 10, 14, "paper" if hot else "ink", ls=1)
        set_lines(p, lines, x + 10, yy + 8, "serif", 12, 16, width=colw - 20, justify=True)
        heights[c] = y + h + 12
    p.h = math.ceil(max(heights) + 8)
    return p


def letters_head(theme: str) -> Page:
    p = Page(theme, "Letters to the editor", height=86)
    section_head(p, "LETTERS TO THE EDITOR", "Say hello, give feedback or pitch a story")
    p.text(24, 80, "Open an issue titled “Letter: …” and the press prints the latest five here, within a minute.", "italic", 13, "muted")
    return p


def coupon(theme: str, label: str, line: str) -> Page:
    p = Page(theme, f"{label}: {line}", width=210, height=74)
    p.add(f'<rect x="5" y="5" width="200" height="64" fill="none" stroke="{p.c("ink")}" stroke-width="1.4" stroke-dasharray="6 4"/>')
    p.text(105, 34, label, "wide", 14, anchor="middle", ls=1)
    p.text(105, 54, line, "italic", fit("italic", line, 180, 12), "muted", "middle")
    return p


def footer(theme: str) -> Page:
    p = Page(theme, "Printed in Mumbai. A new edition every morning.", height=56)
    p.add(f'<rect x="24" y="10" width="{W - 48}" height="3" fill="{p.c("ink")}"/>')
    p.rule(24, 17.5, W - 24)
    p.text(W / 2, 42, f"PRINTED IN MUMBAI  ·  EST. 2023  ·  THIS EDITION: {NOW.day} {NOW:%B %Y}".upper() + "  ·  REPRINTED EVERY MORNING BY GITHUB ACTIONS",
           "sans", 9, "muted", "middle", 1.4)
    return p


# ---------------------------------------------------------------------------------------------
# README and letters
# ---------------------------------------------------------------------------------------------
def picture(name: str, alt: str, width: str = "100%") -> str:
    return (f'<picture><source media="(prefers-color-scheme: dark)" srcset="assets/paper/{name}-night.svg" />'
            f'<img src="assets/paper/{name}-morning.svg" width="{width}" alt="{esc(alt)}" /></picture>')


def letters_md() -> str:
    path = DATA / "letters.json"
    letters = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    if not letters:
        return "> *No letters yet. Be the first to write in.*\n"
    out = []
    for l in letters[-5:][::-1]:
        out.append(f"> “{l['text']}”  \n> — **@{l['login']}**, {l['date']}\n")
    return "\n".join(out)


def write_readme(alts: dict[str, str]) -> None:
    new_letter = f"{REPO_URL}/{USER}/issues/new?title=Letter%3A%20&body=Dear%20editor%2C%0A%0A"
    stories = [f'<a href="{s["url"]}">{picture(s["slug"], alts[s["slug"]], "49%")}</a>' for s in STORIES]
    coupons = "".join(f'<a href="{href}">{picture(f"coupon-{slug}", f"{label}: {line}", "24%")}</a>' for slug, href, label, line in COUPONS)
    readme = f"""<!-- The Karnik Times. Generated by scripts/build.py every morning: edit the script, not this file. -->
<div align="center">

<a href="{SITE}">{picture("masthead", alts["masthead"])}</a>

{picture("lead", alts["lead"])}

{stories[0]}{stories[1]}

{stories[2]}{stories[3]}

{picture("markets", alts["markets"])}

{picture("sports", alts["sports"])}

{picture("classifieds", alts["classifieds"])}

{picture("letters", alts["letters"])}

</div>

{letters_md()}
<div align="center">

**[✉️ Write to the editor]({new_letter})**

{coupons}

{picture("footer", alts["footer"])}

</div>
"""
    (ROOT / "README.md").write_text(readme, encoding="utf-8")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    m = market_data()
    portrait = avatar()
    ticker = list(TICKER)
    if m["ok"]:
        ticker.insert(1, f"$KRNK CLOSES AT {m['total']:,} CONTRIBUTIONS FOR THE YEAR")
    alts: dict[str, str] = {}
    for theme in THEMES:
        pages = {
            "masthead": masthead(theme, ticker),
            "lead": lead(theme, portrait),
            "markets": markets(theme, m),
            "sports": sports(theme),
            "classifieds": classifieds(theme),
            "letters": letters_head(theme),
            "footer": footer(theme),
        }
        tallest = max(story(theme, s).natural for s in STORIES)
        for s in STORIES:
            pages[s["slug"]] = story(theme, s, math.ceil(tallest))
        for slug, _, label, line in COUPONS:
            pages[f"coupon-{slug}"] = coupon(theme, label, line)
        for name, page in pages.items():
            (OUT / f"{name}-{theme}.svg").write_text(page.render(), encoding="utf-8")
            alts[name] = page.title
    write_readme(alts)
    for key, chars in MISSING.items():
        print(f"warning: font '{key}' has no glyph for {''.join(sorted(chars))!r}")
    print(f"Printed the {NOW:%d %b %Y} edition: {len(list(OUT.glob('*.svg')))} pages.")


if __name__ == "__main__":
    main()
