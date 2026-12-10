"""키워드 데이터: 네이버 검색광고 API(월간 검색량) + 네이버 검색 API(블로그 문서 수).

필요한 키 (없으면 이 기능만 꺼짐)
  NAVER_AD_API_KEY, NAVER_AD_SECRET, NAVER_AD_CUSTOMER_ID  — searchad.naver.com > 도구 > API 사용 관리
  NAVER_CLIENT_ID, NAVER_CLIENT_SECRET                      — developers.naver.com 애플리케이션 (검색 API), 선택
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import time

import requests


def ad_available() -> bool:
    return all(os.environ.get(k) for k in ("NAVER_AD_API_KEY", "NAVER_AD_SECRET", "NAVER_AD_CUSTOMER_ID"))


def search_available() -> bool:
    return all(os.environ.get(k) for k in ("NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET"))


def _num(v) -> int:
    """검색량이 적으면 '< 10' 같은 문자열로 옴."""
    return 5 if isinstance(v, str) else int(v or 0)


def related_keywords(hints: list[str]) -> list[dict]:
    uri = "/keywordstool"
    ts = str(int(time.time() * 1000))
    sig = base64.b64encode(hmac.new(os.environ["NAVER_AD_SECRET"].encode(), f"{ts}.GET.{uri}".encode(),
                                    hashlib.sha256).digest()).decode()
    r = requests.get(
        "https://api.searchad.naver.com" + uri,
        params={"hintKeywords": ",".join(h.replace(" ", "") for h in hints[:5]), "showDetail": "1"},
        headers={"X-Timestamp": ts, "X-API-KEY": os.environ["NAVER_AD_API_KEY"],
                 "X-Customer": os.environ["NAVER_AD_CUSTOMER_ID"], "X-Signature": sig},
        timeout=15,
    )
    r.raise_for_status()
    return [{"키워드": k["relKeyword"],
             "월간검색": _num(k.get("monthlyPcQcCnt")) + _num(k.get("monthlyMobileQcCnt")),
             "모바일": _num(k.get("monthlyMobileQcCnt")),
             "광고경쟁": k.get("compIdx", "")}
            for k in r.json().get("keywordList", [])]


def blog_doc_count(query: str) -> int | None:
    if not search_available():
        return None
    r = requests.get("https://openapi.naver.com/v1/search/blog.json", params={"query": query, "display": 1},
                     headers={"X-Naver-Client-Id": os.environ["NAVER_CLIENT_ID"],
                              "X-Naver-Client-Secret": os.environ["NAVER_CLIENT_SECRET"]}, timeout=10)
    return r.json().get("total") if r.ok else None


def candidate_hints(memo: dict, place: dict | None = None) -> list[str]:
    """메모(지역·메뉴)와 카카오 분류로 조사할 키워드 후보 만들기."""
    regions = [w for w in memo.get("지역", "").replace("/", " ").split() if len(w) >= 2]
    foods = []
    if place and place.get("분류"):
        foods += [w.strip() for w in place["분류"].split(">")[-1].split(",") if w.strip()]  # '일식 > 돈까스,우동' → 돈까스, 우동
    foods += [w for w in re.findall(r"[가-힣]{2,}", memo.get("메뉴", "")) if w not in foods][:2]
    hints = []
    for r in regions[-2:] or [""]:
        hints.append(f"{r}맛집")
        hints += [f"{r}{f}" for f in foods[:2]]
    return list(dict.fromkeys(h for h in hints if h))[:5]


def keyword_table(memo: dict, place: dict | None = None, extra_hints: list[str] = (), top: int = 15) -> list[dict]:
    """관련 키워드를 검색량순으로. 블로그 문서 수를 알면 '검색량 대비 경쟁' 점수도."""
    hints = list(dict.fromkeys([*extra_hints, *candidate_hints(memo, place)]))[:5]
    if not hints:
        return []
    regions = [w.replace(" ", "") for w in memo.get("지역", "").split() if len(w) >= 2]
    hint_set = {h.replace(" ", "") for h in hints}
    rows = [r for r in related_keywords(hints)
            if r["키워드"] in hint_set or any(g in r["키워드"] for g in regions)]
    rows.sort(key=lambda r: -r["월간검색"])
    rows = rows[:top]
    for r in rows[:10]:
        docs = blog_doc_count(r["키워드"])
        r["블로그문서"] = docs
        r["기회점수"] = round(r["월간검색"] / max(docs, 1) * 100, 1) if docs is not None else None
    return rows


def recommend(rows: list[dict]) -> int:
    """추천 키워드 위치: 검색량 100 이상 중 기회점수 최고, 없으면 검색량 최고."""
    scored = [(r.get("기회점수") or 0, i) for i, r in enumerate(rows) if r["월간검색"] >= 100 and r.get("기회점수")]
    return max(scored)[1] if scored else 0
