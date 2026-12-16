# 릭의 공부 노트

어학·자격증·국비지원을 직접 확인해 정리하는 블로그입니다. 정적 HTML을 저장소 루트에 그대로 두고 Cloudflare Pages로 배포합니다. 빌드 명령이 필요 없는 구조입니다.

- 작성자: 릭 (RICK)
- 문의: gunship0903@gmail.com
- 기본 주소: `https://rick-study-note.pages.dev`

> `study-note.pages.dev`는 2026-12-16 확인 시 **다른 Cloudflare 계정의 사이트(중국어 「科学笔记」)가 이미 서빙 중**이라 이 저장소의 주소로 쓸 수 없습니다. 그래서 `content/site.json`의 `base_url`을 `https://rick-study-note.pages.dev`로 두었습니다. Cloudflare Pages 프로젝트 이름을 `rick-study-note`로 만들면 주소가 그대로 맞고, 다른 이름이 나오면 `base_url` 한 줄만 고치고 다시 빌드해 push하면 됩니다.

## 구조

```
content/site.json      사이트 설정 (제목, 설명, base_url, 카테고리 슬러그, 검색 소유확인 태그)
content/posts/*.md     글 원본 (frontmatter + markdown)
assets/css/style.css   스타일 (네이비·인디고)
assets/images/         대표·본문 이미지 (WebP 100KB 이하, 16:9)
scripts/build.py       빌드 — 루트에 HTML·sitemap·rss·robots 생성
scripts/seo-check.py   산출물 점검 (title 길이, OG, JSON-LD, sitemap/rss, 이미지 용량, 실명 노출)
```

`index.html`, `posts/`, `category/`, `page/`, `sitemap.xml`, `rss.xml`, `robots.txt`, `404.html`은 `scripts/build.py`가 만드는 산출물입니다. 직접 고치지 말고 원본을 고친 뒤 다시 빌드하세요.

## 글 쓰기

`content/posts/YYYY-MM-DD-slug.md` 파일을 만들고 아래 frontmatter를 채웁니다.

```yaml
---
title: 글 제목 (검색어를 자연스럽게 포함, 60자 이내)
date: 2026-12-16 07:30
category: 국비지원
tags: 태그1, 태그2
excerpt: 목록과 OG 설명에 쓰이는 2~3문장. 첫 150자 안에 핵심 키워드와 숫자.
image: assets/images/파일명.webp
image_alt: 이미지를 설명하는 문장
---
```

카테고리는 `국비지원`, `자격증`, `어학`, `공부법` 네 개를 씁니다. 슬러그는 `content/site.json`의 `category_slugs`에 있습니다.

본문 이미지는 아래 형식으로 넣습니다. 대표 이미지 1장에 본문 이미지 2장 이상이 있어야 `seo-check.py`를 통과합니다.

```html
<figure class="post-figure">
  <img src="/assets/images/파일명.webp" alt="설명" width="1600" height="900" loading="lazy" decoding="async">
  <figcaption>한 줄 설명</figcaption>
</figure>
```

## 빌드와 검증

```bash
python3 scripts/build.py      # 루트에 정적 HTML 생성
python3 scripts/seo-check.py  # 통과해야 push
```

`seo-check.py`는 결과물에 실명이나 다른 블로그의 주소가 섞였는지도 함께 검사합니다.

## 배포

Cloudflare Pages에서 이 저장소(`gunship93/study-note`)를 연결하고 아래처럼 설정합니다.

- Framework preset: **None**
- Build command: **비움**
- Build output directory: **/**
- 프로젝트 이름: **rick-study-note** (주소가 `base_url`과 같아짐)

이후 `main`에 push하면 자동으로 다시 배포됩니다.
