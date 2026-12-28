#!/usr/bin/env python3
"""릭의 공부 노트 — 정적 블로그 빌드 스크립트.

content/posts/*.md 를 읽어 저장소 루트(/)에 index.html, 글 페이지, 카테고리 페이지,
about/privacy/contact/404, sitemap.xml, robots.txt, rss.xml 을 만든다.
Cloudflare Pages 가 빌드 명령 없이 루트 폴더를 그대로 배포할 수 있는 구조다.
표준 라이브러리만 사용한다.

사용법:
    python3 scripts/build.py            # 빌드
    python3 scripts/build.py --check    # 파일을 쓰지 않고 검증만
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sys
import unicodedata
from datetime import date, datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTENT = ROOT / "content"
POSTS_DIR = CONTENT / "posts"
SITE_FILE = CONTENT / "site.json"

POSTS_PER_PAGE = 12
KST = timezone(timedelta(hours=9))

GENERATED = [
    "index.html",
    "about.html",
    "privacy.html",
    "contact.html",
    "404.html",
    "robots.txt",
    "sitemap.xml",
    "rss.xml",
    ".nojekyll",
    "posts",
    "category",
    "page",
]


# ---------------------------------------------------------------- 유틸

def die(msg: str) -> None:
    print(f"빌드 실패: {msg}", file=sys.stderr)
    sys.exit(1)


def e(text: str) -> str:
    return html.escape(text, quote=True)


def load_site() -> dict:
    if not SITE_FILE.exists():
        die(f"{SITE_FILE} 가 없습니다.")
    site = json.loads(SITE_FILE.read_text(encoding="utf-8"))
    for key in ("title", "description", "base_url"):
        if not site.get(key):
            die(f"content/site.json 에 '{key}' 값이 필요합니다.")
    site["base_url"] = site["base_url"].rstrip("/")
    site.setdefault("tagline", site["description"])
    site.setdefault("lang", "ko")
    site.setdefault("author", "")
    site.setdefault("github", "")
    site.setdefault("email", "")
    site.setdefault("adsense_client", "")
    return site


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFC", text).strip().lower()
    text = re.sub(r"[^0-9a-z가-힣]+", "-", text)
    return re.sub(r"-{2,}", "-", text).strip("-")


# ---------------------------------------------------------------- SEO 조각

MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
        ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml"}


def image_size(rel_path: str) -> tuple[int, int] | None:
    """og:image:width/height 와 publisher logo 크기를 위해 실제 픽셀을 읽는다."""
    if not rel_path:
        return None
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        with Image.open(ROOT / rel_path.lstrip("/")) as im:
            return im.size
    except Exception:
        return None


def jsonld(data: dict) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return ('<script type="application/ld+json">'
            + raw.replace("</", "<\\/") + "</script>\n")


def person_node(site: dict) -> dict:
    node = {
        "@type": "Person",
        "@id": f"{site['base_url']}/#person",
        "name": site.get("author") or site["title"],
        "url": f"{site['base_url']}/about.html",
        "description": site["tagline"],
    }
    if site.get("github"):
        node["sameAs"] = [f"https://github.com/{site['github']}"]
    return node


def publisher_node(site: dict) -> dict:
    node = {k: v for k, v in person_node(site).items() if k != "@id"}
    rel = (site.get("logo") or "assets/images/logo.png").lstrip("/")
    logo = {"@type": "ImageObject", "url": f"{site['base_url']}/{rel}"}
    size = image_size(rel)
    if size:
        logo["width"], logo["height"] = size
    node["logo"] = logo
    return node


def website_node(site: dict) -> dict:
    return {
        "@type": "WebSite",
        "@id": f"{site['base_url']}/#website",
        "url": f"{site['base_url']}/",
        "name": site["title"],
        "alternateName": site["tagline"],
        "description": site["description"],
        "inLanguage": site["lang"],
        "publisher": {"@id": f"{site['base_url']}/#person"},
    }


def breadcrumb_node(site: dict, trail: list[tuple[str, str]]) -> dict:
    return {
        "@type": "BreadcrumbList",
        "@id": f"{site['base_url']}{trail[-1][1]}#breadcrumb",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name,
             "item": f"{site['base_url']}{path}"}
            for i, (name, path) in enumerate(trail, start=1)
        ],
    }


def crumbs_html(trail: list[tuple[str, str]]) -> str:
    items = []
    for i, (name, path) in enumerate(trail):
        if i == len(trail) - 1:
            items.append(f'<span aria-current="page">{e(name)}</span>')
        else:
            items.append(f'<a href="{e(path)}">{e(name)}</a>')
    sep = '<span class="crumb-sep" aria-hidden="true">›</span>'
    return (f'<nav class="crumbs" aria-label="현재 위치">{sep.join(items)}</nav>'
            if len(trail) > 1 else "")


# ---------------------------------------------------------------- frontmatter

def parse_frontmatter(raw: str, path: Path) -> tuple[dict, str]:
    if not raw.startswith("---"):
        die(f"{path.name}: 파일이 '---' frontmatter로 시작해야 합니다.")
    parts = re.split(r"^---\s*$", raw, maxsplit=2, flags=re.MULTILINE)
    if len(parts) < 3:
        die(f"{path.name}: frontmatter 구분선('---')이 닫히지 않았습니다.")
    head, body = parts[1], parts[2]
    meta: dict = {}
    for line in head.splitlines():
        line = line.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            die(f"{path.name}: frontmatter 줄을 해석할 수 없습니다 -> {line!r}")
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key in ("tags", "categories"):
            meta[key] = [v.strip() for v in value.split(",") if v.strip()]
        elif key == "draft":
            meta[key] = value.lower() in ("true", "yes", "1")
        else:
            meta[key] = value
    return meta, body.lstrip("\n")


def parse_date(value: str, path: Path) -> datetime:
    raw = (value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw, fmt)
            return dt.replace(tzinfo=KST)
        except ValueError:
            continue
    die(f"{path.name}: date 형식이 잘못되었습니다 -> {value!r} (예: 2026-12-16 07:00)")


# ---------------------------------------------------------------- markdown

def inline(text: str) -> str:
    stash: list[str] = []

    def keep(fragment: str) -> str:
        stash.append(fragment)
        return f"\x00{len(stash) - 1}\x00"

    text = re.sub(r"`([^`]+)`", lambda m: keep(f"<code>{e(m.group(1))}</code>"), text)
    text = e(text)
    # text 는 위에서 이미 e() 로 이스케이프된 상태다. URL·alt·title 을 다시 e() 로 감싸면
    # '&' 가 '&amp;amp;' 처럼 이중 이스케이프되므로 그대로 사용한다.
    text = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)",
                  lambda m: keep(f'<img src="{m.group(2)}" alt="{m.group(1)}"'
                                 + (f' title="{m.group(3)}"' if m.group(3) else "")
                                 + ' loading="lazy" decoding="async">'), text)
    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)",
                  lambda m: keep(f'<a href="{m.group(2)}"'
                                 + (f' title="{m.group(3)}"' if m.group(3) else "")
                                 + f'>{m.group(1)}</a>'), text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", text)
    text = re.sub(r"~~([^~]+)~~", r"<del>\1</del>", text)
    text = re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], text)
    return text


def md_to_html(md: str) -> str:
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    n = len(lines)

    def flush_paragraph(buf: list[str]) -> None:
        if buf:
            joined = " ".join(s.strip() for s in buf)
            cls = ' class="lead-para"' if not out else ""
            out.append(f"<p{cls}>" + inline(joined) + "</p>")
            buf.clear()

    para: list[str] = []
    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            flush_paragraph(para)
            i += 1
            continue

        if stripped.startswith("```"):
            flush_paragraph(para)
            lang = stripped[3:].strip()
            i += 1
            code: list[str] = []
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            cls = f' class="language-{e(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>" + e("\n".join(code)) + "</code></pre>")
            continue

        if re.fullmatch(r"(\*\s*){3,}|(-\s*){3,}|(_\s*){3,}", stripped):
            flush_paragraph(para)
            out.append("<hr>")
            i += 1
            continue

        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            flush_paragraph(para)
            level = len(m.group(1))
            text = m.group(2).strip()
            aid = slugify(re.sub(r"[`*_~]", "", text))
            anchor = f' id="{e(aid)}"' if aid and level in (2, 3) else ""
            out.append(f"<h{level}{anchor}>{inline(text)}</h{level}>")
            i += 1
            continue

        if stripped.startswith("|") and i + 1 < n and re.match(r"^\|[\s:|-]+\|?$", lines[i + 1].strip()):
            flush_paragraph(para)
            header = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows: list[list[str]] = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            t = ['<div class="table-wrap"><table>', "<thead><tr>"]
            t += [f"<th>{inline(c)}</th>" for c in header]
            t.append("</tr></thead><tbody>")
            for row in rows:
                t.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>")
            t.append("</tbody></table></div>")
            out.append("".join(t))
            continue

        if stripped.startswith(">"):
            flush_paragraph(para)
            quote: list[str] = []
            while i < n and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            out.append(f"<blockquote>{md_to_html(chr(10).join(quote))}</blockquote>")
            continue

        if re.match(r"^([-*+]|\d+\.)\s+", stripped):
            flush_paragraph(para)
            ordered = bool(re.match(r"^\d+\.", stripped))
            items: list[str] = []
            while i < n:
                cur = lines[i]
                if not cur.strip():
                    if i + 1 < n and re.match(r"^\s*([-*+]|\d+\.)\s+", lines[i + 1]):
                        i += 1
                        continue
                    break
                mm = re.match(r"^\s*([-*+]|\d+\.)\s+(.*)$", cur)
                if not mm:
                    break
                items.append(inline(mm.group(2).strip()))
                i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{it}</li>" for it in items) + f"</{tag}>")
            continue

        # 직접 쓴 HTML 블록(figure, div 등)은 그대로 통과시킨다.
        if stripped.startswith("<") and re.match(r"^</?[a-zA-Z]", stripped):
            flush_paragraph(para)
            block: list[str] = []
            while i < n and lines[i].strip():
                block.append(lines[i])
                i += 1
            out.append("\n".join(block))
            continue

        para.append(line)
        i += 1

    flush_paragraph(para)
    return "\n".join(out)


# ---------------------------------------------------------------- 글 로딩

def load_posts(category_slugs: dict | None = None) -> list[dict]:
    if not POSTS_DIR.exists():
        die(f"{POSTS_DIR} 폴더가 없습니다.")
    category_slugs = category_slugs or {}
    posts: list[dict] = []
    for path in sorted(POSTS_DIR.glob("*.md")):
        meta, body = parse_frontmatter(path.read_text(encoding="utf-8"), path)
        if meta.get("draft"):
            continue
        title = (meta.get("title") or "").strip()
        if not title:
            die(f"{path.name}: 'title' 값이 필요합니다.")
        if not meta.get("date"):
            die(f"{path.name}: 'date' 값이 필요합니다.")
        published = parse_date(meta["date"], path)
        stem = path.stem
        slug = meta.get("slug") or re.sub(r"^\d{4}-\d{2}-\d{2}-", "", stem)
        slug = slugify(slug)
        category = (meta.get("category") or "").strip()
        tags = meta.get("tags") or []
        body_html = md_to_html(body)
        plain = re.sub(r"<[^>]+>", "", body_html)
        read_min = max(1, round(len(plain) / 500))
        excerpt = (meta.get("excerpt") or "").strip()
        if not excerpt:
            first = next((p for p in re.findall(r"<p[^>]*>(.*?)</p>", body_html) if p), "")
            excerpt = re.sub(r"<[^>]+>", "", first)[:160]
        image = (meta.get("image") or "").strip()
        thumb = (meta.get("thumb") or "").strip()
        if image and not thumb:
            candidate = image.rsplit(".", 1)[0] + "-thumb." + image.rsplit(".", 1)[1]
            if (ROOT / candidate).exists():
                thumb = candidate
        posts.append({
            "path": path,
            "slug": slug,
            "title": title,
            "date": published,
            "category": category,
            "category_slug": (category_slugs.get(category) or slugify(category)) if category else "",
            "tags": tags,
            "excerpt": excerpt,
            "body": body_html,
            "image": image,
            "thumb": thumb or image,
            "image_alt": (meta.get("image_alt") or title).strip(),
            "updated": meta.get("updated", ""),
            "read_min": read_min,
            "chars": len(plain),
            "url": f"/posts/{slug}/",
        })
    if not posts:
        die("content/posts/ 에 발행할 글이 하나도 없습니다.")
    posts.sort(key=lambda p: p["date"], reverse=True)
    seen: set[str] = set()
    for p in posts:
        if p["slug"] in seen:
            die(f"slug 중복: {p['slug']} ({p['path'].name})")
        seen.add(p["slug"])
    return posts


# ---------------------------------------------------------------- HTML 틀

def head(site: dict, *, title: str, description: str, canonical: str,
         image: str = "", page_type: str = "website", extra: str = "",
         og_title: str = "", og_description: str = "", image_alt: str = "",
         article: dict | None = None,
         robots: str = "index,follow,max-image-preview:large") -> str:
    page_url = site["base_url"] + canonical
    rel_image = (image or "assets/images/og-default.webp").lstrip("/")
    og_image = f"{site['base_url']}/{rel_image}"
    og_title = og_title or title
    og_description = og_description or description

    lines = [
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<title>{e(title)}</title>',
        f'<meta name="description" content="{e(description)}">',
        f'<meta name="robots" content="{e(robots)}">',
        f'<link rel="canonical" href="{e(page_url)}">',
    ]
    if site.get("author"):
        lines.append(f'<meta name="author" content="{e(site["author"])}">')
    for name, key in (("google-site-verification", "google_site_verification"),
                      ("naver-site-verification", "naver_site_verification"),
                      ("msvalidate.01", "bing_site_verification")):
        if site.get(key):
            lines.append(f'<meta name="{name}" content="{e(site[key])}">')

    lines += [
        f'<meta property="og:type" content="{e(page_type)}">',
        f'<meta property="og:site_name" content="{e(site["title"])}">',
        f'<meta property="og:title" content="{e(og_title)}">',
        f'<meta property="og:description" content="{e(og_description)}">',
        f'<meta property="og:url" content="{e(page_url)}">',
        f'<meta property="og:image" content="{e(og_image)}">',
    ]
    suffix = Path(rel_image).suffix.lower()
    if suffix in MIME:
        lines.append(f'<meta property="og:image:type" content="{MIME[suffix]}">')
    size = image_size(rel_image)
    if size:
        lines.append(f'<meta property="og:image:width" content="{size[0]}">')
        lines.append(f'<meta property="og:image:height" content="{size[1]}">')
    lines += [
        f'<meta property="og:image:alt" content="{e(image_alt or og_title)}">',
        '<meta property="og:locale" content="ko_KR">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{e(og_title)}">',
        f'<meta name="twitter:description" content="{e(og_description)}">',
        f'<meta name="twitter:image" content="{e(og_image)}">',
    ]
    if article:
        if article.get("published"):
            lines.append(f'<meta property="article:published_time" content="{e(article["published"])}">')
        if article.get("modified"):
            lines.append(f'<meta property="article:modified_time" content="{e(article["modified"])}">')
        if article.get("section"):
            lines.append(f'<meta property="article:section" content="{e(article["section"])}">')
        for tag in article.get("tags") or []:
            lines.append(f'<meta property="article:tag" content="{e(tag)}">')
    lines += [
        '<meta name="theme-color" content="#f5f6fb" media="(prefers-color-scheme: light)">',
        '<meta name="theme-color" content="#0f1220" media="(prefers-color-scheme: dark)">',
        '<link rel="icon" href="/assets/images/favicon.svg" type="image/svg+xml">',
        '<link rel="apple-touch-icon" href="/assets/images/apple-touch-icon.png">',
        f'<link rel="alternate" type="application/rss+xml" title="{e(site["title"])} RSS" href="/rss.xml">',
        '<link rel="stylesheet" href="/assets/css/style.css">',
    ]
    ads = ""
    if site.get("adsense_client"):
        ads = ('<script async src="https://pagead2.googlesyndication.com/pagead/js/'
               f'adsbygoogle.js?client={e(site["adsense_client"])}" crossorigin="anonymous"></script>\n')

    nl = '<span class="brand-mark" aria-hidden="true">공</span>'
    return ("<!DOCTYPE html>\n"
            f'<html lang="{e(site["lang"])}">\n<head>\n'
            + "\n".join(lines) + "\n"
            + ads + extra + "</head>\n<body>\n"
            + '<a class="skip" href="#main">본문으로 건너뛰기</a>\n'
            + f"""<header class="site-header">
  <div class="wrap header-inner">
    <a class="brand" href="/">{nl}<span class="brand-text">{e(site['title'])}</span></a>
    <nav class="site-nav" aria-label="주요 메뉴">
      <a href="/">글</a>
      <a href="/about.html">소개</a>
      <a href="/contact.html">문의</a>
      <a href="/rss.xml" class="nav-rss">RSS</a>
    </nav>
  </div>
</header>
""")


def foot(site: dict) -> str:
    year = date.today().year
    owner = site.get("author") or site["title"]
    email_line = ""
    if site.get("email"):
        email_line = (f'<a href="mailto:{e(site["email"])}">{e(site["email"])}</a>')
    return f"""<footer class="site-footer">
  <div class="wrap footer-inner">
    <div class="footer-brand">
      <p class="footer-title">{e(site['title'])}</p>
      <p class="footer-desc">{e(site['tagline'])}</p>
    </div>
    <nav class="footer-nav" aria-label="바닥글 메뉴">
      <a href="/about.html">소개</a>
      <a href="/privacy.html">개인정보처리방침</a>
      <a href="/contact.html">문의</a>
      <a href="/rss.xml">RSS</a>
    </nav>
    <div class="footer-meta">
      {email_line}
      <p>© {year} {e(owner)}</p>
      <p class="footer-note">글에 적은 제도와 숫자는 작성 시점의 공식 안내를 확인해 정리했습니다. 훈련 한도와 시험 일정은 바뀌니 신청 전에 고용24·큐넷 안내를 다시 확인하세요.</p>
    </div>
  </div>
</footer>
</body>
</html>
"""


def category_chips(site: dict, posts: list[dict], *, current: str = "") -> str:
    seen: dict[str, str] = {}
    for post in posts:
        if post["category"]:
            seen.setdefault(post["category"], post["category_slug"])
    order = list((site.get("category_slugs") or {}).keys())
    names = [n for n in order if n in seen] + [n for n in seen if n not in order]
    if not names:
        return ""
    chips = []
    for name in names:
        cls = "chip chip-on" if name == current else "chip"
        chips.append(f'<a class="{cls}" href="/category/{seen[name]}/">{e(name)}</a>')
    return '<nav class="chips" aria-label="카테고리">' + "".join(chips) + "</nav>"


def featured_card(post: dict) -> str:
    chip = (f'<a class="chip" href="/category/{post["category_slug"]}/">{e(post["category"])}</a>'
            if post["category"] else "")
    img = ""
    if post["thumb"]:
        img = (f'<a class="featured-thumb" href="{post["url"]}" tabindex="-1" aria-hidden="true">'
               f'<img src="/{e(post["thumb"])}" alt="" width="800" height="450" '
               'loading="eager" fetchpriority="high" decoding="async"></a>')
    return f"""<article class="featured">
  {img}
  <div class="featured-body">
    <p class="kicker">새로 올린 글</p>
    <div class="meta-line"><time datetime="{post['date'].date().isoformat()}">{post['date'].strftime('%Y. %m. %d.')}</time>{chip}<span class="dot" aria-hidden="true">·</span><span>{post['read_min']}분</span></div>
    <h2 class="featured-title"><a href="{post['url']}">{e(post['title'])}</a></h2>
    <p class="featured-excerpt">{e(post['excerpt'])}</p>
    <p class="more"><a href="{post['url']}">글 읽기 →</a></p>
  </div>
</article>"""


def post_row(post: dict) -> str:
    chip = (f'<a class="row-cat" href="/category/{post["category_slug"]}/">{e(post["category"])}</a>'
            if post["category"] else "")
    return f"""<li class="row">
  <div class="row-side">
    <time datetime="{post['date'].date().isoformat()}">{post['date'].strftime('%Y. %m. %d.')}</time>
    {chip}
  </div>
  <div class="row-body">
    <h2 class="row-title"><a href="{post['url']}">{e(post['title'])}</a></h2>
    <p class="row-excerpt">{e(post['excerpt'])}</p>
  </div>
</li>"""


def render_index(site: dict, posts: list[dict]) -> None:
    pages = [posts[i:i + POSTS_PER_PAGE] for i in range(0, len(posts), POSTS_PER_PAGE)]
    total = len(pages)

    for idx, chunk in enumerate(pages, start=1):
        canonical = "/" if idx == 1 else f"/page/{idx}/"
        page_title = site["title"] if idx == 1 else f"{site['title']} · {idx}페이지"
        hero = rows = ""
        if idx == 1:
            lead = chunk[0]
            rest = chunk[1:]
            hero = f"""<section class="hero">
  <p class="hero-kicker">{e(site['tagline'])}</p>
  <h1 class="hero-title">{e(site['title'])}</h1>
  <p class="hero-desc">{e(site['description'])}</p>
  {category_chips(site, posts)}
</section>
{featured_card(lead)}"""
            if rest:
                rows = ('<section class="rows" aria-label="지난 글">\n'
                        + '<h2 class="rows-head">지난 글</h2>\n<ol class="row-list">\n'
                        + "\n".join(post_row(p) for p in rest) + "\n</ol>\n</section>")
        else:
            hero = f"""<section class="hero">
  <p class="hero-kicker">{e(site['tagline'])}</p>
  <h1 class="hero-title">{e(site['title'])} · {idx}페이지</h1>
  <p class="hero-desc">지난 글 목록입니다.</p>
  {category_chips(site, posts)}
</section>"""
            rows = ('<section class="rows" aria-label="글 목록">\n'
                    + '<h2 class="rows-head">글 목록</h2>\n<ol class="row-list">\n'
                    + "\n".join(post_row(p) for p in chunk) + "\n</ol>\n</section>")

        pager = ""
        prev_link = next_link = ""
        if idx > 1:
            prev_link = f'<a class="pager-link" href="{"/" if idx == 2 else f"/page/{idx - 1}/"}">← 최근 글</a>'
        if idx < total:
            next_link = f'<a class="pager-link" href="/page/{idx + 1}/">지난 글 →</a>'
        if prev_link or next_link:
            pager = f'<nav class="pager" aria-label="글 목록 페이지">{prev_link}{next_link}</nav>'

        graph = [
            website_node(site),
            person_node(site),
            {
                "@type": "Blog",
                "@id": f"{site['base_url']}/#blog",
                "name": site["title"],
                "url": f"{site['base_url']}/",
                "description": site["description"],
                "inLanguage": site["lang"],
                "isPartOf": {"@id": f"{site['base_url']}/#website"},
                "publisher": {"@id": f"{site['base_url']}/#person"},
            },
        ]
        if idx > 1:
            graph.append({
                "@type": "CollectionPage",
                "@id": f"{site['base_url']}{canonical}#page",
                "url": f"{site['base_url']}{canonical}",
                "name": page_title,
                "isPartOf": {"@id": f"{site['base_url']}/#blog"},
            })
        ld = jsonld({"@context": "https://schema.org", "@graph": graph})

        page = (
            head(site, title=page_title, description=site["description"],
                 canonical=canonical, extra=ld)
            + '<main id="main">\n'
            + f'<div class="wrap">\n{hero}\n{rows}\n{pager}\n</div>\n</main>\n'
            + foot(site)
        )
        target = ROOT / "index.html" if idx == 1 else ROOT / f"page/{idx}/index.html"
        write(target, page)


def render_post(site: dict, post: dict, prev_post: dict | None, next_post: dict | None) -> None:
    chip = (f'<a class="chip" href="/category/{post["category_slug"]}/">{e(post["category"])}</a>'
            if post["category"] else "")
    tags = ""
    if post["tags"]:
        tags = ('<ul class="tags" aria-label="태그">'
                + "".join(f"<li>#{e(t)}</li>" for t in post["tags"]) + "</ul>")
    hero_img = ""
    if post["image"]:
        hero_img = (f'<figure class="post-hero"><img src="/{e(post["image"])}" '
                    f'alt="{e(post["image_alt"])}" width="1600" height="900" '
                    'fetchpriority="high" decoding="async"></figure>')
    updated = ""
    if post["updated"] and post["updated"] != post["date"].strftime("%Y-%m-%d"):
        updated = f'<span class="dot" aria-hidden="true">·</span><span>고침 {e(post["updated"])}</span>'

    modified = post["date"]
    if post["updated"]:
        try:
            modified = datetime.strptime(post["updated"], "%Y-%m-%d").replace(tzinfo=KST)
        except ValueError:
            modified = post["date"]

    trail = [("홈", "/")]
    if post["category"]:
        trail.append((post["category"], f"/category/{post['category_slug']}/"))
    trail.append((post["title"], post["url"]))

    article_node = {
        "@type": "Article",
        "@id": f"{site['base_url']}{post['url']}#article",
        "headline": post["title"],
        "description": post["excerpt"],
        "datePublished": post["date"].isoformat(),
        "dateModified": modified.isoformat(),
        "inLanguage": site["lang"],
        "url": site["base_url"] + post["url"],
        "mainEntityOfPage": {"@type": "WebPage", "@id": site["base_url"] + post["url"]},
        "author": person_node(site),
        "publisher": publisher_node(site),
        "isPartOf": {"@type": "Blog", "@id": f"{site['base_url']}/#blog",
                     "name": site["title"], "url": f"{site['base_url']}/"},
    }
    if post["category"]:
        article_node["articleSection"] = post["category"]
    if post["tags"]:
        article_node["keywords"] = ", ".join(post["tags"])
    if post["image"]:
        rel = post["image"].lstrip("/")
        img = {"@type": "ImageObject", "url": f"{site['base_url']}/{rel}"}
        size = image_size(rel)
        if size:
            img["width"], img["height"] = size
        article_node["image"] = img
    extra = jsonld({"@context": "https://schema.org",
                    "@graph": [website_node(site), person_node(site),
                               article_node, breadcrumb_node(site, trail)]})

    nav = ""
    links = []
    if prev_post:
        links.append(f'<a class="postnav-item" href="{prev_post["url"]}"><span class="postnav-label">이전 글</span>'
                     f'<span class="postnav-title">{e(prev_post["title"])}</span></a>')
    if next_post:
        links.append(f'<a class="postnav-item" href="{next_post["url"]}"><span class="postnav-label">다음 글</span>'
                     f'<span class="postnav-title">{e(next_post["title"])}</span></a>')
    if links:
        nav = '<nav class="postnav" aria-label="이웃 글">' + "".join(links) + "</nav>"

    page = (
        head(site, title=f"{post['title']} · {site['title']}", description=post["excerpt"],
             canonical=post["url"], page_type="article",
             image=post["image"], image_alt=post["image_alt"],
             og_title=post["title"], og_description=post["excerpt"],
             article={"published": post["date"].isoformat(),
                      "modified": modified.isoformat(),
                      "section": post["category"], "tags": post["tags"]},
             extra=extra)
        + '<main id="main">\n<article class="wrap post">\n'
        + crumbs_html(trail)
        + '<header class="post-head">\n'
        + f'<div class="meta-line"><time datetime="{post["date"].date().isoformat()}">{post["date"].strftime("%Y년 %m월 %d일")}</time>{chip}<span class="dot" aria-hidden="true">·</span><span>{post["read_min"]}분 읽기</span>{updated}</div>\n'
        + f'<h1 class="post-title">{e(post["title"])}</h1>\n'
        + f'<p class="post-lead">{e(post["excerpt"])}</p>\n'
        + "</header>\n"
        + hero_img
        + f'<div class="prose">\n{post["body"]}\n</div>\n'
        + tags
        + nav
        + "</article>\n</main>\n"
        + foot(site)
    )
    write(ROOT / f"posts/{post['slug']}/index.html", page)


def render_categories(site: dict, posts: list[dict]) -> list[str]:
    groups: dict[str, list[dict]] = {}
    for post in posts:
        if post["category"]:
            groups.setdefault(post["category"], []).append(post)
    for name, items in groups.items():
        slug = items[0]["category_slug"]
        listing = "\n".join(post_row(p) for p in items)
        desc = f"{name} 카테고리 글 {len(items)}편. {site['tagline']}"
        trail = [("홈", "/"), (name, f"/category/{slug}/")]
        ld = jsonld({"@context": "https://schema.org", "@graph": [
            website_node(site),
            person_node(site),
            {
                "@type": "CollectionPage",
                "@id": f"{site['base_url']}/category/{slug}/#page",
                "url": f"{site['base_url']}/category/{slug}/",
                "name": f"{name} · {site['title']}",
                "description": desc,
                "inLanguage": site["lang"],
                "isPartOf": {"@id": f"{site['base_url']}/#website"},
                "mainEntity": {
                    "@type": "ItemList",
                    "itemListElement": [
                        {"@type": "ListItem", "position": i,
                         "url": site["base_url"] + p["url"], "name": p["title"]}
                        for i, p in enumerate(items, start=1)],
                },
            },
            breadcrumb_node(site, trail),
        ]})
        page = (
            head(site, title=f"{name} · {site['title']}", description=desc,
                 canonical=f"/category/{slug}/", extra=ld)
            + '<main id="main">\n<div class="wrap">\n'
            + crumbs_html(trail)
            + f'<section class="hero hero-compact"><p class="hero-kicker">카테고리</p>'
              f'<h1 class="hero-title">{e(name)}</h1><p class="hero-desc">글 {len(items)}편</p></section>\n'
            + f'<section class="rows"><ol class="row-list">\n{listing}\n</ol></section>\n'
            + category_chips(site, posts, current=name)
            + '<p class="back-link"><a href="/">← 전체 글 보기</a></p>\n'
            + "</div>\n</main>\n" + foot(site)
        )
        write(ROOT / f"category/{slug}/index.html", page)
    return sorted(groups)


def simple_page(site: dict, *, path: str, title: str, description: str,
                heading: str, kicker: str, body: str,
                schema_type: str = "WebPage") -> None:
    page_url = f"{site['base_url']}{path}"
    trail = [("홈", "/"), (heading, path)]
    ld = jsonld({"@context": "https://schema.org", "@graph": [
        website_node(site),
        person_node(site),
        {
            "@type": schema_type,
            "@id": f"{page_url}#page",
            "url": page_url,
            "name": f"{title} · {site['title']}",
            "description": description,
            "inLanguage": site["lang"],
            "isPartOf": {"@id": f"{site['base_url']}/#website"},
            "publisher": {"@id": f"{site['base_url']}/#person"},
        },
        breadcrumb_node(site, trail),
    ]})
    page = (
        head(site, title=f"{title} · {site['title']}", description=description,
             canonical=path, extra=ld)
        + '<main id="main">\n<div class="wrap">\n'
        + '<article class="page">\n'
        + crumbs_html(trail)
        + f'<header class="post-head"><p class="hero-kicker">{e(kicker)}</p>'
          f'<h1 class="post-title">{e(heading)}</h1></header>\n'
        + f'<div class="prose">\n{md_to_html(body)}\n</div>\n</article>\n</div>\n</main>\n'
        + foot(site)
    )
    write(ROOT / path.lstrip("/"), page)


def render_about(site: dict) -> None:
    body = f"""자격증 하나를 따려고 알아보다 보면 같은 질문에 계속 부딪힙니다. 이 과정이 국비로 되는지, 내가 자부담으로 얼마를 내는지, 시험은 언제 접수하는지. 답은 늘 고용24나 큐넷 안내문 안에 있는데, 그 안내문이 조항마다 흩어져 있어서 매번 처음부터 다시 찾게 됩니다.

그때 확인한 것들을 여기에 남깁니다. 다음에 같은 걸 찾는 사람이, 그리고 몇 달 뒤의 제가 다시 보려고 씁니다.

## 무엇을 쓰나

- 국민내일배움카드와 국비지원 훈련 — **지원한도, 자부담률, 훈련장려금 조건**
- 국가기술자격(기능사·산업기사·기사·기술사) 응시자격과 시험 일정 확인 방법
- 어학시험 준비에서 실제로 걸리는 지점 — 응시료, 성적 유효기간, 훈련과정과의 차이
- 직장인으로 일하면서 공부할 때의 시간 배분

## 어떤 기준으로 쓰나

숫자를 먼저 확인합니다. 고용24(구 HRD-Net), 큐넷, 한국산업인력공단, 고용노동부 고시처럼 1차 자료에 적힌 한도와 요건을 기준으로 쓰고, 계산 예시는 제가 직접 넣어 본 금액으로 만듭니다. 제도가 바뀌면 글을 고치고 고친 날짜를 남깁니다.

확인하지 못한 것은 확인하지 못했다고 적습니다. "아마 될 겁니다"로 끝나는 글은 쓰지 않으려고 합니다.

## 누가 쓰나

릭입니다. 건설 현장에서 품질 업무를 하면서 자격증 공부를 이어가고 있습니다. 학원이나 컨설팅을 운영하지 않고, 합격을 보장하는 사람도 아닙니다. 응시자격 판정처럼 개인 사정이 걸린 문제는 큐넷이나 해당 기관에 직접 확인하시길 권합니다.

## 연락

틀린 숫자, 바뀐 일정, 다뤄 줬으면 하는 종목은 [문의 페이지](/contact.html)로 알려 주세요. 확인하고 글에 반영합니다.
"""
    simple_page(site, path="/about.html", title="소개",
                description=f"{site['title']} 소개 — 어학·자격증·국비지원을 정리하는 기준",
                heading="블로그 소개", kicker="About", body=body,
                schema_type="AboutPage")


def render_privacy(site: dict) -> None:
    today = date.today().strftime("%Y년 %m월 %d일")
    body = f"""이 블로그는 이용자의 개인정보를 소중하게 생각하며, 「개인정보 보호법」 등 관련 법령을 지키기 위해 아래와 같이 개인정보처리방침을 두고 있습니다. 시행일: {today}

## 1. 수집하는 개인정보 항목

이 블로그는 회원가입 기능이 없습니다. 글을 읽는 것만으로는 이름·전화번호·주소 같은 개인정보를 직접 수집하지 않습니다.

다만 서비스 운영과 통계를 위해 아래 정보가 자동으로 생성·수집될 수 있습니다.

| 구분 | 항목 | 목적 |
| --- | --- | --- |
| 접속 기록 | 접속 IP, 브라우저·기기 정보, 접속 일시, 방문 페이지 | 서비스 안정성 확인, 통계 |
| 쿠키 | 방문 기록, 광고 노출·클릭 관련 식별자 | 통계 분석, 광고 게재 |

문의를 위해 이메일로 연락하시면, 회신을 위해 보내주신 주소와 내용이 사용됩니다.

## 2. 쿠키의 사용과 거부 방법

이 블로그는 방문 통계 확인과 광고 게재를 위해 쿠키를 사용합니다. 쿠키는 브라우저에 저장되는 작은 텍스트 파일이며, 아래 방법으로 언제든지 거부하거나 삭제할 수 있습니다.

- Chrome: 설정 → 개인정보 및 보안 → 쿠키 및 기타 사이트 데이터
- Safari: 설정 → 개인정보 보호 → 쿠키 및 웹사이트 데이터 차단
- Edge: 설정 → 쿠키 및 사이트 권한 → 쿠키 및 사이트 데이터 관리

쿠키 저장을 거부해도 글을 읽는 데는 지장이 없습니다.

## 3. 제3자 광고(Google AdSense)와 쿠키

이 블로그는 Google AdSense를 통해 광고를 게재할 수 있습니다.

- Google을 포함한 제3자 판매자는 쿠키를 사용해 이용자가 이 사이트 또는 다른 사이트를 방문한 기록을 바탕으로 광고를 게재합니다.
- 이용자는 [Google 광고 설정](https://adssettings.google.com/)에서 맞춤 광고를 끌 수 있습니다.
- 제3자 판매자의 맞춤 광고를 한 번에 끄려면 [aboutads.info](https://www.aboutads.info/choices/)를 이용하실 수 있습니다.
- Google의 데이터 처리 방식은 [Google 개인정보처리방침](https://policies.google.com/privacy)에서 확인하실 수 있습니다.

## 4. 개인정보의 보유 및 이용 기간

자동 수집되는 접속 기록은 수집 목적을 달성하면 지체 없이 파기합니다. 다만 호스팅·통계 사업자(Cloudflare, Google)의 보관 정책에 따라 일정 기간 보관될 수 있으며, 기간과 절차는 각 사업자의 정책을 따릅니다. 문의로 받은 이메일은 회신이 끝난 뒤 필요 이상으로 보관하지 않습니다.

## 5. 개인정보의 제3자 제공

이 블로그는 이용자의 개인정보를 판매하거나 제3자에게 제공하지 않습니다. 다만 3항의 광고·통계 서비스는 각 사업자 정책에 따라 쿠키와 접속 정보를 처리합니다.

## 6. 이용자의 권리

이용자는 언제든지 쿠키 저장을 거부·삭제할 수 있고, 본인이 보낸 문의 내용의 열람·정정·삭제를 요청할 수 있습니다. 요청은 [문의 페이지](/contact.html)로 보내주시면 확인 후 처리하겠습니다.

## 7. 개인정보 보호를 위한 조치

이 블로그는 HTTPS 접속을 사용해 개인정보가 오가는 구간을 암호화합니다. 글 작성과 운영에 필요한 최소한의 정보만 다룹니다.

## 8. 고지의 의무

이 방침의 내용이 추가·삭제·수정되면 변경 사항을 이 페이지에 게시하고 시행일을 함께 표시합니다.

## 9. 문의처

개인정보 처리와 관련한 문의는 [문의 페이지](/contact.html)로 연락해 주세요.
"""
    simple_page(site, path="/privacy.html", title="개인정보처리방침",
                description=f"{site['title']} 개인정보처리방침 — 쿠키, Google AdSense, 제3자 광고 안내",
                heading="개인정보처리방침", kicker="Privacy", body=body)


def render_contact(site: dict) -> None:
    email_line = ""
    if site.get("email"):
        email_line = f"- 이메일: [{e(site['email'])}](mailto:{e(site['email'])})"
    body = f"""글에 대한 질문, 틀린 숫자 제보, 다뤄 줬으면 하는 시험이나 제도 제안 모두 환영합니다. 답장은 보통 2~3일 안에 드립니다.

## 연락 방법

{email_line}

## 이런 내용은 답장이 늦거나 어려울 수 있습니다

- 개별 응시자격 판정이나 서류 검토 대행 (큐넷 응시자격 안내와 해당 기관 확인이 정확합니다)
- 원서 접수·결제 대행
- 학원·인강 수강 권유나 제휴 제안 (직접 들어 보지 않은 과정은 소개하지 않습니다)
- 특정 자격증의 합격 보장이나 예상 점수

## 보내실 때 함께 적어 주시면 좋은 것

- 어떤 글을 보고 연락하셨는지 (글 제목이나 주소)
- 종목명과 시험 연도·회차 (예: 2027년 제1회 기사)
- 지금까지 확인한 내용과 막힌 지점

이렇게 적어 주시면 한 번에 답을 드릴 수 있습니다.

## 개인정보 관련 요청

쿠키, 광고, 개인정보 처리와 관련한 요청은 이메일 제목에 `개인정보`를 적어 보내 주세요. 처리 기준은 [개인정보처리방침](/privacy.html)에 정리해 두었습니다.
"""
    simple_page(site, path="/contact.html", title="문의",
                description=f"{site['title']} 문의 안내 — 시험·국비지원 질문과 제보를 이메일로 받습니다",
                heading="문의", kicker="Contact", body=body)


def render_404(site: dict) -> None:
    page = (
        head(site, title=f"페이지를 찾을 수 없습니다 · {site['title']}",
             description="요청한 페이지가 없습니다. 주소가 바뀌었거나 글이 내려갔을 수 있습니다.",
             canonical="/404.html", robots="noindex,follow")
        + """<main id="main">
<div class="wrap">
  <section class="hero hero-compact">
    <p class="hero-kicker">404</p>
    <h1 class="hero-title">페이지를 찾을 수 없습니다</h1>
    <p class="hero-desc">주소가 바뀌었거나 글이 내려갔을 수 있습니다.</p>
    <p class="back-link"><a href="/">← 글 목록으로</a></p>
  </section>
</div>
</main>
"""
        + foot(site)
    )
    write(ROOT / "404.html", page)


def render_feeds(site: dict, posts: list[dict]) -> None:
    write(ROOT / "robots.txt",
          "User-agent: *\nAllow: /\n\n"
          "User-agent: Googlebot\nAllow: /\n\n"
          "User-agent: Yeti\nAllow: /\n\n"
          "User-agent: Daum\nAllow: /\n\n"
          f"Sitemap: {site['base_url']}/sitemap.xml\n")

    today = date.today().isoformat()

    def modified_of(post: dict) -> str:
        return post["updated"] or post["date"].date().isoformat()

    entries: list[tuple[str, str]] = [
        ("/", posts[0]["date"].date().isoformat()),
        ("/about.html", today),
        ("/privacy.html", today),
        ("/contact.html", today),
    ]
    for post in posts:
        entries.append((post["url"], modified_of(post)))
    cat_last: dict[str, str] = {}
    for post in posts:
        if not post["category"]:
            continue
        slug = post["category_slug"]
        stamp = modified_of(post)
        if slug not in cat_last or stamp > cat_last[slug]:
            cat_last[slug] = stamp
    for slug, stamp in sorted(cat_last.items()):
        entries.append((f"/category/{slug}/", stamp))
    items = [f"  <url><loc>{e(site['base_url'] + path)}</loc>"
             f"<lastmod>{stamp}</lastmod></url>" for path, stamp in entries]
    sitemap = ('<?xml version="1.0" encoding="UTF-8"?>\n'
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
               + "\n".join(items) + "\n</urlset>\n")
    write(ROOT / "sitemap.xml", sitemap)

    def rfc822(dt: datetime) -> str:
        days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        return (f"{days[dt.weekday()]}, {dt.day:02d} {months[dt.month - 1]} {dt.year} "
                f"{dt:%H:%M:%S} +0900")

    entries = []
    for post in posts[:30]:
        link = site["base_url"] + post["url"]
        # RSS 리더는 상대 경로를 해석하지 못하므로 본문 안 이미지·링크를 절대 주소로 바꿉니다.
        body_abs = re.sub(r'(src|href)="/(?!/)',
                          lambda m: f'{m.group(1)}="{site["base_url"]}/', post["body"])
        entries.append(f"""  <item>
    <title>{e(post['title'])}</title>
    <link>{e(link)}</link>
    <guid isPermaLink="true">{e(link)}</guid>
    <pubDate>{rfc822(post['date'])}</pubDate>
    <category>{e(post['category'])}</category>
    <description>{e(post['excerpt'])}</description>
    <content:encoded><![CDATA[{body_abs}]]></content:encoded>
  </item>""")
    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel>
  <title>{e(site['title'])}</title>
  <link>{site['base_url']}/</link>
  <description>{e(site['description'])}</description>
  <language>{e(site['lang'])}</language>
  <atom:link href="{site['base_url']}/rss.xml" rel="self" type="application/rss+xml"/>
  <lastBuildDate>{rfc822(posts[0]['date'])}</lastBuildDate>
{chr(10).join(entries)}
</channel>
</rss>
"""
    write(ROOT / "rss.xml", rss)


# ---------------------------------------------------------------- 쓰기

def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if content.endswith("\n") else content + "\n", encoding="utf-8")


def clean() -> None:
    for name in GENERATED:
        target = ROOT / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description="릭의 공부 노트 빌드")
    parser.add_argument("--check", action="store_true", help="파일을 쓰지 않고 검증만")
    args = parser.parse_args()

    site = load_site()
    posts = load_posts(site.get("category_slugs") or {})

    if args.check:
        print(f"검증 완료: 글 {len(posts)}개, 사이트 '{site['title']}'")
        for p in posts:
            print(f"  - {p['date']:%Y-%m-%d} {p['slug']} ({p['chars']}자, {p['read_min']}분)")
        return

    clean()
    render_index(site, posts)
    for i, post in enumerate(posts):
        newer = posts[i - 1] if i > 0 else None
        older = posts[i + 1] if i + 1 < len(posts) else None
        render_post(site, post, newer, older)
    cats = render_categories(site, posts)
    render_about(site)
    render_privacy(site)
    render_contact(site)
    render_404(site)
    render_feeds(site, posts)
    write(ROOT / ".nojekyll", "")

    pages = max(1, -(-len(posts) // POSTS_PER_PAGE))
    print(f"빌드 완료: 글 {len(posts)}개, 목록 {pages}페이지, 카테고리 {len(cats)}개")
    for c in cats:
        print(f"  · {c}")


if __name__ == "__main__":
    main()
