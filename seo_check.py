"""네이버 블로그 SEO 점검. 모델과 달리 매번 같은 기준으로 검사한다."""
from __future__ import annotations

from difflib import SequenceMatcher

HYPE = ["인생 맛집", "인생맛집", "무조건", "강력 추천", "강력추천", "강추", "역대급", "최고의 맛집",
        "꼭 가보세요", "꼭 가보시길", "후회 안", "미쳤", "존맛탱"]
AI_ISH = ["것이 특징", "특징입니다", "결론적으로", "한마디로 말하자면", "총평하자면", "인상적이었습니다",
          "매력적인", "완벽한 조화", "어우러져", "풍미가 일품", "잊을 수 없는", "어떨까요", "마무리하며",
          "다양한 메뉴", "만족스러운 식사", "선사합니다", "자랑합니다", "돋보였습니다", "느낄 수 있었습니다"]


def _nospace(s: str) -> str:
    return "".join(s.split())


def _item(ok: bool, item: str, detail: str, fix: str | None = None) -> dict:
    return {"ok": ok, "item": item, "detail": detail, "fix": None if ok else fix}


def check(o: dict, result: dict, past_titles: list[str] = ()) -> list[dict]:
    """o: blog_draft.build_outputs 결과, result: 모델 결과.
    반환: [{ok, item, detail, fix}] — fix는 모델에게 맡길 수 있는 수정 지시 (사람이 해야 하면 None)"""
    title, body = o["title"], o["body"]
    kw = result.get("main_keyword", "").strip()
    out = []

    n = len(title)
    out.append(_item(25 <= n <= 35, "제목 길이", f"{n}자 (권장 25~35자)",
                     f"제목을 25~35자로 맞춰줘 (지금 {n}자)."))

    if kw:
        toks = kw.split()
        in_title = all(t in title for t in toks)
        front = in_title and title.find(toks[0]) <= 12
        out.append(_item(front, "제목 앞쪽 키워드", f"'{kw}' " + ("앞쪽에 있음" if front else "제목 앞쪽에 없음"),
                         f"핵심 키워드 '{kw}'를 제목 앞쪽에 넣어줘."))
        cnt = _nospace(body).count(_nospace(kw))
        out.append(_item(3 <= cnt <= 6, "본문 키워드 횟수", f"'{kw}' {cnt}회 (권장 3~5회)",
                         f"본문에서 '{kw}'가 {cnt}회 나와. 자연스럽게 3~5회로 맞춰줘."))

    c = o["chars"]
    out.append(_item(1500 <= c <= 2500, "본문 글자 수", f"{c:,}자 (권장 1,500~2,500자)",
                     f"본문이 {c:,}자야. 메모에 있는 사실만으로 1,500~2,500자로 맞춰줘. 지어내서 늘리지는 마."))

    hype = [w for w in HYPE if w in body or w in title]
    out.append(_item(not hype, "과장 문구", ", ".join(hype) if hype else "없음",
                     f"과장 문구({', '.join(hype)})를 솔직한 표현으로 바꿔줘."))

    ai = [w for w in AI_ISH if w in body]
    out.append(_item(len(ai) <= 1, "AI 같은 말투", ", ".join(ai) if ai else "없음",
                     f"AI가 쓴 티가 나는 표현({', '.join(ai)})을 말투 예시처럼 자연스럽게 바꿔줘."))

    todo = body.count("[확인필요")
    out.append(_item(todo == 0, "[확인필요] 남은 것", f"{todo}개 — 직접 채우거나 지우세요" if todo else "없음"))

    photos = len(o["renum"])
    out.append(_item(photos >= 5, "사진 수", f"{photos}장 (5장 이상 권장)"))

    run, max_run, orphan = 0, 0, 0
    blocks = result["blocks"]
    for i, b in enumerate(blocks):
        run = run + 1 if b["type"] == "photo" else 0
        max_run = max(max_run, run)
        nxt = blocks[i + 1]["type"] if i + 1 < len(blocks) else None
        if b["type"] == "photo" and nxt != "photo" and nxt != "text":  # 사진(묶음) 뒤에 설명 없이 소제목이나 글 끝
            orphan += 1
    layout_ok = photos == 0 or (max_run <= 2 and orphan == 0)
    detail = "사진마다 아래에 설명이 있음" if layout_ok else \
        f"연달아 붙은 사진 최대 {max_run}장, 설명 없이 끝나는 사진 묶음 {orphan}곳"
    out.append(_item(layout_ok, "사진 배치", detail,
                     "사진을 구성에 맞게 글 사이사이로 나눠 배치하고, 모든 사진 바로 아래에 그 사진을 설명하는 1~3문장을 넣어줘. "
                     "메뉴판 사진 아래에는 메뉴 구성과 가격을 정리해줘. 사진을 2장 넘게 연달아 두지 마."))

    long_ = [b for b in result["blocks"] if b["type"] == "text" and len(b["text"]) > 250 and b["text"].count("\n") < 2]
    out.append(_item(not long_, "모바일 가독성", f"줄바꿈 없는 긴 문단 {len(long_)}개" if long_ else "괜찮음",
                     "줄바꿈 없이 긴 문단을 1~2문장마다 줄바꿈해줘."))

    tags = len(result.get("tags", []))
    out.append(_item(5 <= tags <= 30, "태그 수", f"{tags}개 (10~15개 권장)",
                     "태그를 10~15개로 맞춰줘."))

    dup = max(((SequenceMatcher(None, title, t).ratio(), t) for t in past_titles), default=(0, ""))
    out.append(_item(dup[0] < 0.7, "지난 글과 제목 겹침",
                     f"'{dup[1]}'와 {dup[0]:.0%} 비슷함" if dup[0] >= 0.7 else "괜찮음",
                     f"지난 글 제목 '{dup[1]}'와 너무 비슷해. 다른 특징을 살려 제목을 바꿔줘."))
    return out


def fix_request(issues: list[dict]) -> str | None:
    fixes = [i["fix"] for i in issues if i["fix"]]
    return ("SEO 점검에서 나온 문제를 고쳐줘:\n- " + "\n- ".join(fixes)) if fixes else None
