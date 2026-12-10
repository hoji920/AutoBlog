"""쌓이는 데이터: 프로필·말투, AI 초안 기록, 내 블로그 발행글(RSS), 고친 패턴 학습, 지난 글 연결."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime

import requests

import blog_draft as bd

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AutoBlog/1.0"}
STOP = {"맛집", "후기", "내돈내산", "추천", "방문", "리뷰"}


# ---------------------------------------------------------------- 프로필·말투
def load_profiles(store) -> dict:
    return json.loads(store.read("profiles.json") or "{}")


def save_profiles(store, profiles: dict) -> None:
    store.write("profiles.json", json.dumps(profiles, ensure_ascii=False, indent=2), "update profiles")


def load_style(store, who: str, kind: str = "manual") -> str | None:
    """kind: manual(직접 넣은 말투) / auto(최근 발행글에서 자동) / rules(고친 패턴 학습 결과)"""
    if not who:
        return None
    suffix = "" if kind == "manual" else f"_{kind}"
    return store.read(f"styles/{bd.safe_name(who)}{suffix}.md")


def save_style(store, who: str, kind: str, text: str) -> None:
    suffix = "" if kind == "manual" else f"_{kind}"
    store.write(f"styles/{bd.safe_name(who)}{suffix}.md", text, f"style: {who} {kind}")


def style_for_prompt(store, who: str) -> str | None:
    parts = [s for s in (load_style(store, who, "manual"), load_style(store, who, "auto")) if s and s.strip()]
    return "\n\n".join(parts) or None


# ---------------------------------------------------------------- AI 초안 기록
def save_draft(store, draft_id: str, data: dict) -> None:
    store.write(f"drafts/{draft_id}.json", json.dumps(data, ensure_ascii=False, indent=2), f"draft: {draft_id}")


def load_drafts(store, who: str) -> list[dict]:
    prefix = f"_{bd.safe_name(who)}_"
    out = []
    for name in store.list("drafts"):
        if prefix in name:
            try:
                out.append(json.loads(store.read(f"drafts/{name}")))
            except (TypeError, json.JSONDecodeError):
                pass
    return out


# ---------------------------------------------------------------- 내 블로그 (RSS)
def parse_blog_id(s: str) -> str:
    s = s.strip()
    m = re.search(r"blog\.naver\.com/(?:PostList\.naver\?blogId=)?([A-Za-z0-9_-]+)", s)
    return m.group(1) if m else s


def _html_to_text(h: str) -> str:
    from bs4 import BeautifulSoup
    return BeautifulSoup(h or "", "html.parser").get_text("\n", strip=True)


def fetch_post_text(blog_id: str, log_no: str) -> str | None:
    """발행글 본문 텍스트 (스마트에디터 ONE 구조 기준). 못 읽으면 None."""
    from bs4 import BeautifulSoup
    r = requests.get("https://blog.naver.com/PostView.naver", params={"blogId": blog_id, "logNo": log_no},
                     headers=UA, timeout=15)
    if r.status_code != 200:
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    box = soup.select_one("div.se-main-container")
    if not box:
        return None
    paras = [p.get_text(" ", strip=True).replace("​", "").strip() for p in box.select(".se-text-paragraph")]
    text = "\n".join(p for p in paras if p)
    return text or None


def fetch_posts(blog_id: str, limit: int = 30, full_text: bool = True) -> list[dict]:
    """RSS로 최근 발행글 목록. 블로그 관리 > 기본 설정에서 RSS가 공개여야 함."""
    r = requests.get(f"https://rss.blog.naver.com/{blog_id}.xml", headers=UA, timeout=15)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    posts = []
    for item in list(root.iter("item"))[:limit]:
        g = lambda tag: (item.findtext(tag) or "").strip()
        link = g("link")
        m = re.search(r"/(\d{6,})", link)
        log_no = m.group(1) if m else ""
        try:
            pub = parsedate_to_datetime(g("pubDate")).isoformat()
        except (TypeError, ValueError):
            pub = ""
        text = (fetch_post_text(blog_id, log_no) if full_text and log_no else None) or _html_to_text(g("description"))
        posts.append({"title": g("title"), "link": link.split("?")[0], "date": pub, "category": g("category"),
                      "tags": [t.strip() for t in g("tag").split(",") if t.strip()], "text": text})
    return posts


def auto_style(posts: list[dict], n: int = 3, max_chars: int = 1200) -> str:
    """최근 발행글(=직접 고친 최종본) 몇 편으로 말투 예시 만들기."""
    picked = [p for p in posts if len(p["text"]) > 300][:n]
    return "\n\n".join(f"### {p['title']}\n{p['text'][:max_chars]}" for p in picked)


# ---------------------------------------------------------------- 지난 글 연결
def _keywords(memo: dict, main_keyword: str = "", place: dict | None = None) -> set[str]:
    words = set(memo.get("지역", "").split()) | set(main_keyword.split())
    if place and place.get("분류"):
        words |= {w.strip() for w in re.split(r"[>,]", place["분류"]) if w.strip()}
    words |= set(re.findall(r"[가-힣]{2,}", memo.get("메뉴", "")))
    return {w for w in words if len(w) >= 2 and w not in STOP and w != memo.get("가게", "")}


def related_posts(posts: list[dict], memo: dict, main_keyword: str = "", place: dict | None = None, n: int = 3) -> list[dict]:
    """같은 동네·메뉴의 지난 글. 같은 가게 글은 제외."""
    words = _keywords(memo, main_keyword, place)
    store_name = memo.get("가게", "").strip()
    scored = []
    for p in posts:
        if store_name and store_name in p["title"]:
            continue
        s = sum(2 * (w in p["title"]) + (w in p["text"][:2000]) + (w in p["tags"]) for w in words)
        if s >= 2:
            scored.append((s, p))
    scored.sort(key=lambda x: -x[0])
    return [{"title": p["title"], "link": p["link"]} for _, p in scored[:n]]


# ---------------------------------------------------------------- 고친 패턴 학습
def match_drafts(drafts: list[dict], posts: list[dict]) -> list[dict]:
    """AI 초안과 실제 발행글 짝짓기 (제목 또는 본문이 충분히 비슷하고, 초안 이후에 발행된 글)."""
    pairs, used = [], set()
    for d in sorted(drafts, key=lambda d: d.get("saved_at", ""), reverse=True):
        try:
            saved = datetime.fromisoformat(d["saved_at"]).replace(tzinfo=timezone.utc) - timedelta(days=1)
        except (KeyError, ValueError):
            continue
        best = None
        for p in posts:
            if p["link"] in used:
                continue
            try:
                if p["date"] and datetime.fromisoformat(p["date"]) < saved:
                    continue
            except ValueError:
                pass
            t = max((SequenceMatcher(None, x, p["title"]).ratio() for x in d.get("titles", [])), default=0)
            b = SequenceMatcher(None, d.get("body", "")[:800], p["text"][:800]).ratio()
            score = max(t, b * 1.4)
            if (t >= 0.5 or b >= 0.35) and (not best or score > best[0]):
                best = (score, p)
        if best:
            used.add(best[1]["link"])
            pairs.append({"draft": d, "post": best[1], "score": round(best[0], 2)})
    return pairs


LEARN_SYSTEM = """너는 블로그 글쓰기 코치다. AI가 쓴 맛집 후기 초안과, 블로그 주인이 그걸 직접 고쳐서 실제로 발행한 최종본을 비교한다.
블로그 주인이 반복해서 고치는 패턴(말투·어미, 문장 길이, 빼는 표현, 더하는 정보, 구성, 이모티콘, 줄바꿈)을 찾아서
다음 초안부터 처음부터 지킬 규칙으로 정리한다.

- 여러 글에서 반복되는 것만 규칙으로 만든다. 한 글에서만 보인 건 뺀다.
- 가게마다 다른 내용(메뉴, 가격)은 규칙이 아니다.
- 기존 규칙이 있으면 합쳐서 최신 목록만 남긴다. 최종본과 맞지 않게 된 기존 규칙은 지운다.
- '- '로 시작하는 한국어 규칙 목록만 출력한다. 10개 이내. 다른 설명은 쓰지 않는다."""


def learn_rules(pairs: list[dict], old_rules: str | None = None) -> str:
    import anthropic
    parts = []
    for i, pr in enumerate(pairs[:5], 1):
        parts.append(f"=== 글 {i} ===\n[AI 초안]\n{pr['draft'].get('body', '')[:2500]}\n\n[최종본]\n{pr['post']['text'][:2500]}")
    user = "\n\n".join(parts)
    if old_rules and old_rules.strip():
        user += f"\n\n=== 기존 규칙 ===\n{old_rules.strip()}"
    client = anthropic.Anthropic()
    with client.beta.messages.stream(
        model=bd.MODEL, max_tokens=16000, system=LEARN_SYSTEM,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": bd.EFFORT},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason in ("max_tokens", "refusal"):
        raise bd.DraftError(f"학습 응답이 완료되지 않았어요 ({msg.stop_reason}).")
    return "".join(b.text for b in msg.content if b.type == "text").strip()
