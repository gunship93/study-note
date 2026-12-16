#!/usr/bin/env python3
"""빌드된 HTML 을 검색엔진이 보는 방식으로 점검한다.

사용법: python3 scripts/seo-check.py
종료 코드 0 이면 통과, 1 이면 문제 있음.
"""
from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 검색엔진 소유권 확인 파일(루트의 google*.html)은 지정된 한 줄만 담은 파일이라
# 사이트 페이지가 아니다. SEO 점검 대상에서 뺀다.
PAGES = sorted(
    p for p in ROOT.rglob("*.html")
    if ".git" not in p.parts and "404.html" not in p.name
    and not (p.parent == ROOT and p.name.startswith("google"))
) + [ROOT / "404.html"]

# 실명과 다른 블로그 주소는 결과물에 남으면 안 된다. 소스에 그대로 적지 않으려고
# 코드포인트로 만들어 둔다(공개 저장소에 파일이 올라가기 때문).
FORBIDDEN = [
    "\uac74\uc12d",              # 사용자 실명 (성 제외)
    "\uc774\uac74\uc12d",       # 사용자 성명
    "gunship93" + "@gmail.com",   # 다른 블로그 문의 주소
    "gunship0903" + "@blogger.com",
]

problems: list[str] = []
notes: list[str] = []


def attr(html: str, pattern: str) -> list[str]:
    return re.findall(pattern, html, flags=re.I | re.S)


def check(path: Path) -> None:
    rel = str(path.relative_to(ROOT))
    html = path.read_text(encoding="utf-8")
    is_404 = path.name == "404.html"

    def need(cond: bool, msg: str) -> None:
        if not cond:
            problems.append(f"{rel}: {msg}")

    need(bool(attr(html, r'<html[^>]+lang="[a-z]{2}"')), "html lang 없음")
    need(bool(attr(html, r'<meta name="viewport"')), "viewport 없음")
    title = attr(html, r"<title>(.*?)</title>")
    need(len(title) == 1 and 0 < len(title[0]) <= 70, f"title 길이/개수 문제: {title}")
    desc = attr(html, r'<meta name="description" content="(.*?)"')
    if is_404:
        need(len(desc) == 1, "description 없음")
    else:
        need(len(desc) == 1 and 20 <= len(desc[0]) <= 300, f"description 문제: {len(desc)}개")
    canon = attr(html, r'<link rel="canonical" href="(.*?)"')
    need(len(canon) == 1 and canon[0].startswith("https://"), "canonical 없음/형식 오류")
    need(len(attr(html, r"<h1[ >]")) == 1, f"h1 {len(attr(html, r'<h1[ >]'))}개")
    for prop in ("og:type", "og:title", "og:description", "og:url", "og:image",
                 "og:site_name", "og:locale"):
        need(bool(attr(html, rf'property="{prop}" content="[^"]+"')), f"{prop} 없음")
    for name in ("twitter:card", "twitter:title", "twitter:image"):
        need(bool(attr(html, rf'name="{name}" content="[^"]+"')), f"{name} 없음")
    robots = attr(html, r'<meta name="robots" content="(.*?)"')
    if is_404:
        need(bool(robots) and "noindex" in robots[0], "404 에 noindex 없음")
    else:
        need(bool(robots) and robots[0].startswith("index"), "robots 색인 허용 아님")

    for img in attr(html, r"<img\b[^>]*>"):
        need("alt=" in img, f"alt 없는 img: {img[:70]}")
        if "src=\"/assets/images/" in img:
            need('width=' in img and 'height=' in img,
                 f"width/height 없는 본문 이미지(CLS): {img[:80]}")

    blocks = attr(html, r'<script type="application/ld\+json">(.*?)</script>')
    if not is_404:
        need(bool(blocks), "JSON-LD 없음")
    for block in blocks:
        try:
            data = json.loads(block.replace("<\\/", "</"))
        except json.JSONDecodeError as exc:
            problems.append(f"{rel}: JSON-LD 파싱 실패 ({exc})")
            continue
        nodes = data.get("@graph", [data]) if isinstance(data, dict) else data
        types = {n.get("@type") for n in nodes if isinstance(n, dict)}
        if is_404:
            continue
        need("WebSite" in types, "JSON-LD WebSite 없음")
        if "/posts/" in rel:
            need("Article" in types, "JSON-LD Article 없음")
            need("BreadcrumbList" in types, "JSON-LD BreadcrumbList 없음")
            for node in nodes:
                if node.get("@type") == "Article":
                    need(bool(node.get("publisher", {}).get("logo")), "publisher.logo 없음")
                    need(bool(node.get("author")), "author 없음")
                    need(bool(node.get("datePublished")), "datePublished 없음")
                    need(bool(node.get("image")), "Article image 없음")
            pics = len(attr(html, r'<img\b[^>]*src="/assets/images/'))
            need(pics >= 3, f"본문 이미지가 {pics}장 — 대표 1장 + 본문 2장 이상 필요")


for page in PAGES:
    if page.exists():
        check(page)

# 이미지 용량/형식
for img in sorted((ROOT / "assets/images").glob("*")):
    if img.suffix.lower() == ".webp":
        kb = img.stat().st_size / 1024
        if kb > 100:
            problems.append(f"assets/images/{img.name}: {kb:.1f}KB — 100KB 초과")
        else:
            notes.append(f"이미지 {img.name}: {kb:.1f}KB")

sm = ROOT / "sitemap.xml"
try:
    tree = ET.parse(sm)
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    urls = tree.getroot().findall("s:url", ns)
    if not urls:
        problems.append("sitemap.xml: url 없음")
    for url in urls:
        if url.find("s:loc", ns) is None:
            problems.append("sitemap.xml: loc 없는 항목")
        if url.find("s:lastmod", ns) is None:
            problems.append("sitemap.xml: lastmod 없는 항목")
except Exception as exc:  # noqa: BLE001
    problems.append(f"sitemap.xml 파싱 실패: {exc}")

robots = (ROOT / "robots.txt").read_text(encoding="utf-8")
if "Sitemap: https://" not in robots:
    problems.append("robots.txt: Sitemap 지시 없음")

try:
    ET.parse(ROOT / "rss.xml")
except Exception as exc:  # noqa: BLE001
    problems.append(f"rss.xml 파싱 실패: {exc}")
else:
    rss_text = (ROOT / "rss.xml").read_text(encoding="utf-8")
    if "<content:encoded>" not in rss_text:
        problems.append("rss.xml: content:encoded 없음")

# 실명 노출 점검 (작성자 페르소나는 릭)
for path in list(PAGES) + [ROOT / "rss.xml", ROOT / "sitemap.xml", ROOT / "content/site.json"]:
    if not path.exists():
        continue
    text = path.read_text(encoding="utf-8")
    for bad in FORBIDDEN:
        if bad in text:
            problems.append(f"{path.relative_to(ROOT)}: 금지 문자열 '{bad}' 포함")

if problems:
    print(f"문제 {len(problems)}건")
    for msg in problems:
        print(" -", msg)
    sys.exit(1)
print(f"통과: HTML {len(PAGES)}쪽, sitemap/rss/robots 정상")
for note in notes:
    print(" ·", note)
