#!/usr/bin/env python3
"""맛집 블로그 반자동 초안 생성기 (네이버 블로그용) — 핵심 로직 + CLI

화면으로 쓰기:  streamlit run app.py
CLI로 쓰기:
    python blog_draft.py posts/20261210_돈까스집              # 폴더 안 사진 + memo.txt
    python blog_draft.py posts/20261210_돈까스집 --dry-run    # API 호출 없이 사진·구조만 확인
    python blog_draft.py posts/20261210_돈까스집 --rerender   # 저장된 result.json으로 출력물만 다시 만들기

출력: <폴더>/out/
    photos/01.jpg ...  글에 들어가는 순서대로 번호 매긴 사진 (위치정보 EXIF 제거됨)
    draft.txt          스마트에디터에 붙여넣을 본문 ([사진 01] 자리에 사진을 넣으면 됨)
    preview.html       사진까지 들어간 미리보기
    result.json        모델이 만든 결과 (--rerender 용)
    raw_*.json         API 원본 응답 (문제 생겼을 때 확인용)
    meta.json          제목 후보, 태그, 가게 정보, 사진 매핑
"""
from __future__ import annotations

import argparse
import base64
import html
import io
import json
import os
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

try:  # 아이폰 HEIC 지원 (선택)
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

HERE = Path(__file__).resolve().parent
POSTS_DIR = HERE / "posts"

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
BLOG_WIDTH = 1200   # 블로그 업로드용 최대 가로
LLM_WIDTH = 640     # 모델에 보낼 썸네일 가로 (비용 절감)
MAX_PHOTOS = 20
MODEL = os.environ.get("BLOG_MODEL", "claude-sonnet-5-5")
EFFORT = os.environ.get("BLOG_EFFORT", "medium")
MAX_TOKENS = 32000  # thinking 토큰도 여기서 빠지므로 넉넉하게 (스트리밍이라 타임아웃 걱정 없음)

# 메모 항목: (키, 입력 안내). 화면의 입력칸과 memo_template.txt가 이 목록을 따름
MEMO_FIELDS = [
    ("가게", "가게 이름"),
    ("지역", "예: 마포 신수동 / 홍대입구역"),
    ("방문", "언제, 누구랑, 왜 갔는지 (예: 평일 점심, 친구랑, 지나가다 줄 서 있어서)"),
    ("메뉴", "시킨 메뉴와 가격 (예: 로스카츠 13,000 / 히레카츠 15,000)"),
    ("맛", "메뉴별 맛을 최대한 구체적으로 (예: 튀김옷 얇고 바삭, 소스 덜 달아서 좋음, 밥은 좀 질었음)"),
    ("웨이팅", "예: 12시 도착, 20분 대기 / 테이블링 있음"),
    ("주차", "예: 건물 주차 1시간 무료 / 불가"),
    ("분위기", "좌석 수, 혼밥 가능 여부, 시끄러운지 등"),
    ("장단점", "좋았던 점 / 아쉬웠던 점"),
    ("재방문", "예: 있음, 다음엔 카레 먹어볼 듯"),
    ("협찬", "없음 / 있음 (무엇을 제공받았는지)"),
    ("기타", "그 밖에 남기고 싶은 것"),
]


class DraftError(Exception):
    pass


# ---------------------------------------------------------------- 메모
def parse_memo(text: str) -> dict:
    """'키: 값' 형식 메모 파싱. 키가 아닌 줄은 '기타'에 이어붙임.
    '11:30 도착', 'https://...' 처럼 콜론이 들어간 일반 문장은 키로 보지 않음."""
    memo, extra = {}, []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([^:：\d]{1,10})[:：]\s*(.*)$", line)
        if m and not m.group(2).startswith("//"):
            if m.group(2):
                memo[m.group(1).strip()] = m.group(2).strip()
        else:
            extra.append(line)
    if extra:
        memo["기타"] = (memo.get("기타", "") + " " + " ".join(extra)).strip()
    return memo


def memo_template() -> str:
    lines = ["# 빈 칸은 그냥 두면 돼요. '#'으로 시작하는 줄은 무시됩니다."]
    for key, hint in MEMO_FIELDS:
        lines += [f"# {hint}", f"{key}: "]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 사진
def _taken_at(img: Image.Image) -> datetime | None:
    exif = img.getexif()
    raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)  # DateTimeOriginal, DateTime
    if raw:
        try:
            return datetime.strptime(str(raw).strip(), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            pass
    return None


def _to_rgb(im: Image.Image) -> Image.Image:
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")  # 투명 배경이 검게 나오지 않게
        bg.paste(im, mask=im.getchannel("A"))
        return bg
    return im.convert("RGB")


def load_photos(sources) -> tuple[list[dict], list[str]]:
    """sources: Path 또는 (파일명, bytes) 목록. 블로그용 크기로 줄여서 메모리에 올림.
    반환: (촬영시간순 사진 목록, 경고 메시지 목록)"""
    photos, warns = [], []
    for order, src in enumerate(sources):
        name = src[0] if isinstance(src, tuple) else src.name
        try:
            with (Image.open(io.BytesIO(src[1])) if isinstance(src, tuple) else Image.open(src)) as im:
                t = _taken_at(im)
                if im.format == "JPEG":
                    im.draft("RGB", (BLOG_WIDTH, BLOG_WIDTH))  # 디코딩 단계에서 미리 축소 (빠르고 메모리 적게)
                im = ImageOps.exif_transpose(im)
                im.thumbnail((BLOG_WIDTH, BLOG_WIDTH * 10))
                im = _to_rgb(im)
        except Exception as e:
            warns.append(f"{name}: 열 수 없어서 건너뜀 ({e})")
            continue
        if t is None and isinstance(src, Path):
            t = datetime.fromtimestamp(src.stat().st_mtime)
        photos.append({"name": name, "time": t, "order": order, "image": im})

    photos.sort(key=lambda p: (p["time"] is None, p["time"] or datetime.min, p["order"]))
    if len(photos) > MAX_PHOTOS:
        n = len(photos)
        keep = sorted({round(i * (n - 1) / (MAX_PHOTOS - 1)) for i in range(MAX_PHOTOS)})
        dropped = [photos[i]["name"] for i in range(n) if i not in keep]
        warns.append(f"사진이 {n}장이라 시간순으로 고르게 {len(keep)}장만 사용. 빠진 사진: {', '.join(dropped)}")
        photos = [photos[i] for i in keep]
    return photos, warns


def photos_from_folder(folder: Path):
    return load_photos([p for p in sorted(folder.iterdir()) if p.suffix.lower() in IMG_EXT])


def to_jpeg_bytes(im: Image.Image, width: int, quality=85) -> bytes:
    im = im.copy()
    if im.width > width:
        im.thumbnail((width, width * 10))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality, optimize=True)  # EXIF(GPS 포함)는 저장 안 함
    return buf.getvalue()


# ---------------------------------------------------------------- 가게 정보
def kakao_place(name: str, region: str = "") -> dict | None:
    """카카오 로컬 검색. 결과 여러 개 중 메모의 지역명과 주소가 가장 많이 겹치는 곳을 고름."""
    key = os.environ.get("KAKAO_REST_KEY")
    if not key or not name:
        return None
    import requests
    r = requests.get(
        "https://dapi.kakao.com/v2/local/search/keyword.json",
        headers={"Authorization": f"KakaoAK {key}"},
        params={"query": f"{region} {name}".strip(), "size": 5},
        timeout=10,
    )
    r.raise_for_status()
    docs = r.json().get("documents", [])
    if not docs:
        return None
    toks = region.split()
    d = max(docs, key=lambda d: sum(t in f"{d.get('address_name', '')} {d.get('road_address_name', '')}" for t in toks))
    return {
        "이름": d["place_name"],
        "주소": d.get("road_address_name") or d.get("address_name"),
        "전화": d.get("phone") or None,
        "분류": d.get("category_name"),
        "카카오맵": d.get("place_url"),
        "검색결과수": len(docs),
    }


# ---------------------------------------------------------------- 프롬프트
SYSTEM = """너는 네이버 블로그 맛집 후기 작성을 돕는 에디터다.
블로그 주인이 직접 방문해서 남긴 메모와 사진을 바탕으로 초안을 쓴다.

[절대 규칙]
- 메모와 사진에서 확인되는 사실만 쓴다. 맛, 가격, 웨이팅, 주차 등을 지어내지 않는다.
- 확인할 수 없지만 필요한 정보는 [확인필요: ...]로 표시한다.
- 과장 광고 문구("인생 맛집", "무조건 가세요") 남발 금지. 솔직한 개인 후기 톤.
- 메모의 '협찬'이 '없음'이 아니면 본문 첫 text 블록 맨 앞에 협찬 사실(무엇을 제공받았는지)을 밝힌다.
- 카카오맵 가게정보는 같은 이름의 다른 지점일 수 있다. 메모와 맞지 않으면 쓰지 말고 check_list에 적는다.

[둘이 같이 간 글]
- 메모에 '같이 간 사람'이 있으면 총평 바로 앞에 '둘의 한줄평' 소제목을 두고, 블로그 주인과 같이 간 사람의 평가를 이름을 붙여 각각 따로 적는다.
- 두 사람 의견을 섞지 않는다. 같이 간 사람의 의견은 메모에 적힌 것만 쓴다.

[네이버 SEO]
- 제목: 핵심 키워드(지역 + 메뉴 + 맛집)를 앞쪽에, 가게명과 특징을 뒤에. 25~35자.
- '핵심 키워드(검색량 데이터)'가 주어지면 그 키워드를 main_keyword로 쓰고 제목 맨 앞쪽에 둔다. 보조 키워드는 본문에 1~2회씩만.
- '관련 지난 글'이 주어지면 본문 맨 끝에 '함께 보면 좋은 글' 소제목을 두고, text 블록에 글마다 제목과 링크를 한 줄씩 적는다.
- 본문 1,500~2,500자. 소제목으로 구간 나누기.
- 핵심 키워드는 본문에 자연스럽게 3~5회 정도만. 키워드 나열·반복 금지.
- 구성: 도입(방문 계기 한두 줄) → 위치·영업 정보 → 외관·분위기 → 메뉴판·가격 → 음식 후기 → 총평(장단점, 재방문 의사, 추천 대상).
- 사진 사이 텍스트는 짧게(1~4문장). 모바일에서 읽기 좋게 줄바꿈(\\n)을 자주.

[사진 배치 — 가장 중요]
- 사진마다 번호가 붙어 있다. 내용을 보고 구성에 맞는 구간(외관→분위기→메뉴판→음식)에 나눠 배치한다.
- 모든 photo 블록 바로 다음에는 그 사진을 설명하는 text 블록(1~3문장)을 둔다. 글은 '사진 → 그 사진 이야기 → 다음 사진 → 그 사진 이야기'로 흘러간다.
  · 음식 사진: 사진에 보이는 것(색감, 굽기, 단면, 양, 구성)을 묘사하고 메모에 있는 맛 평가를 붙인다. 예) "고기 때깔 보이시나요? 겉은 바싹 구워졌는데 속은 촉촉했어요."
  · 메뉴판 사진: 바로 아래에 메뉴 구성, 세트 메뉴, 가격, 추천 메뉴를 정리한다.
  · 외관·내부 사진: 찾아가는 길, 간판, 좌석, 분위기를 설명한다.
- 사진에 보이는 모습은 묘사해도 되지만, 맛·식감은 메모에 있는 것만 쓴다.
- 사진을 글 앞이나 끝에 몰아두지 않는다. photo 블록을 2개 넘게 연달아 두지 않는다 (비슷한 사진 2장을 붙일 때만 연달아 두고, 그 뒤에 설명).
- 흐리거나 중복인 사진은 빼도 되지만, 뺀 사진은 모두 unused_photos에 이유와 함께 적는다.

[출력 필드]
- titles: 제목 후보 3개
- main_keyword: 핵심 키워드
- tags: 태그 10~15개 (# 없이)
- blocks: 글 순서대로. heading/text 블록은 index=0, caption="". photo 블록은 text="", index=사진번호, caption=사진 아래 회색 글씨로 들어갈 아주 짧은 설명(예: "로스카츠 단면", 없으면 ""). 사진 이야기는 caption이 아니라 바로 다음 text 블록에 쓴다.
- unused_photos: 뺀 사진 번호와 이유
- check_list: 올리기 전 블로그 주인이 확인해야 할 것. 메뉴판 사진에서 읽은 가격, 카카오맵 주소·지점, [확인필요] 항목은 반드시 포함."""

SCHEMA = {
    "type": "object",
    "properties": {
        "titles": {"type": "array", "items": {"type": "string"}},
        "main_keyword": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "blocks": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": ["heading", "text", "photo"]},
                "text": {"type": "string"},
                "index": {"type": "integer"},
                "caption": {"type": "string"},
            },
            "required": ["type", "text", "index", "caption"],
            "additionalProperties": False,
        }},
        "unused_photos": {"type": "array", "items": {
            "type": "object",
            "properties": {"index": {"type": "integer"}, "reason": {"type": "string"}},
            "required": ["index", "reason"],
            "additionalProperties": False,
        }},
        "check_list": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["titles", "main_keyword", "tags", "blocks", "unused_photos", "check_list"],
    "additionalProperties": False,
}


def build_user_content(memo: dict, place: dict | None, photos: list[dict], style: str | None,
                       extras: dict | None = None) -> list:
    """extras: keywords={main, sub, volumes} / related=[{title, link}] / rules=블로그 주인이 매번 고치는 것"""
    extras = extras or {}
    info = {"메모": {k: v for k, v in memo.items() if v}}
    if place:
        info["가게정보(카카오맵 검색, 지점 확인 필요)"] = place
    text = "아래 정보로 맛집 후기 초안을 써줘.\n\n" + json.dumps(info, ensure_ascii=False, indent=2)
    kw = extras.get("keywords")
    if kw and kw.get("main"):
        vol = kw.get("volumes", {})
        text += f"\n\n[핵심 키워드(검색량 데이터)]\n{kw['main']} (월 검색 {vol.get(kw['main'], '?')})"
        if kw.get("sub"):
            text += "\n보조 키워드: " + ", ".join(f"{s} (월 {vol.get(s, '?')})" for s in kw["sub"])
    if extras.get("related"):
        text += "\n\n[관련 지난 글]\n" + "\n".join(f"- {r['title']} {r['link']}" for r in extras["related"])
    if extras.get("rules") and extras["rules"].strip():
        text += "\n\n[블로그 주인이 초안을 받으면 매번 고치는 것 — 처음부터 이렇게 써라]\n" + extras["rules"].strip()
    if style and style.strip():
        text += "\n\n[블로그 주인의 평소 말투 예시 — 이 톤을 따라라. 내용은 참고하지 마라]\n" + style.strip()
    content = [{"type": "text", "text": text}]
    for i, ph in enumerate(photos, 1):
        when = f"촬영 {ph['time']:%H:%M}" if ph["time"] else "촬영시간 없음"
        content.append({"type": "text", "text": f"사진 {i} ({when})"})
        content.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.b64encode(to_jpeg_bytes(ph["image"], LLM_WIDTH, 75)).decode(),
            },
        })
    return content


# ---------------------------------------------------------------- 모델 호출
def normalize(result: dict, n_photos: int) -> dict:
    """모델 출력 정리: 사진 번호를 정수로, 범위 밖 번호 제거."""
    blocks = []
    for b in result.get("blocks", []):
        if b.get("type") == "photo":
            try:
                b["index"] = int(b.get("index"))
            except (TypeError, ValueError):
                continue
            if not 1 <= b["index"] <= n_photos:
                continue
        blocks.append(b)
    result["blocks"] = blocks
    for k in ("titles", "tags", "unused_photos", "check_list"):
        result.setdefault(k, [])
    result.setdefault("main_keyword", "")
    return result


class Drafter:
    """초안 작성 + 대화로 고치기. 이전 대화를 이어가므로 고칠 때마다 처음부터 다시 쓰지 않음."""

    def __init__(self, memo: dict, place: dict | None, photos: list[dict], style: str | None, out: Path | None = None,
                 extras: dict | None = None):
        self.n_photos = len(photos)
        self.messages = [{"role": "user", "content": build_user_content(memo, place, photos, style, extras)}]
        self.out = out
        self.calls = 0

    def _call(self) -> dict:
        import anthropic
        client = anthropic.Anthropic()
        with client.beta.messages.stream(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=SYSTEM,
            messages=self.messages,
            output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": SCHEMA}},
            cache_control={"type": "ephemeral"},  # 고쳐쓰기 때 사진 부분은 캐시에서 읽음
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # 안전 필터가 잘못 거절하면 서버가 다른 모델로 이어서 처리
        ) as stream:
            msg = stream.get_final_message()

        self.calls += 1
        if self.out:
            self.out.mkdir(parents=True, exist_ok=True)
            (self.out / f"raw_{self.calls:02d}.json").write_text(msg.to_json(), encoding="utf-8")

        if msg.stop_reason == "max_tokens":
            raise DraftError("응답이 길이 제한에 걸려 잘렸어요. 다시 시도하거나 사진 수를 줄여 주세요.")
        if msg.stop_reason == "refusal":
            raise DraftError("모델이 요청을 거절했어요. 메모나 사진에 문제가 될 만한 내용이 있는지 확인해 주세요.")
        text = "".join(b.text for b in msg.content if b.type == "text")
        try:
            result = json.loads(text)
        except json.JSONDecodeError as e:
            raise DraftError(f"응답을 해석하지 못했어요 ({e}). 원본은 raw_{self.calls:02d}.json에 있어요.")
        self.messages.append({"role": "assistant", "content": msg.content})
        return normalize(result, self.n_photos)

    def run(self) -> dict:
        return self._call()

    def revise(self, request: str) -> dict:
        self.messages.append({"role": "user", "content":
                              f"수정 요청: {request}\n\n절대 규칙은 그대로 지키고, 같은 형식으로 글 전체를 다시 출력해."})
        try:
            return self._call()
        except Exception:
            self.messages.pop()  # 실패한 요청은 대화에서 빼서 다음 시도에 영향 없게
            raise


def dry_run_result(memo: dict, photos: list[dict]) -> dict:
    """API 없이 구조만 확인하는 더미 결과. 실제 결과처럼 '사진 → 설명'이 번갈아 나오게 만든다."""
    lines = [f"{k}: {v}" for k, v in memo.items() if v]
    blocks = [{"type": "heading", "text": "(dry-run) 실제로는 AI가 사진을 보고 글을 써요", "index": 0, "caption": ""},
              {"type": "text", "text": "dry-run은 화면 흐름 확인용이에요. 메모 내용을 사진 사이에 순서대로 넣었어요.",
               "index": 0, "caption": ""}]
    for i in range(1, len(photos) + 1):
        blocks.append({"type": "photo", "text": "", "index": i, "caption": photos[i - 1]["name"]})
        text = lines[i - 1] if i - 1 < len(lines) else "(여기에 이 사진 설명이 들어가요)"
        blocks.append({"type": "text", "text": text, "index": 0, "caption": ""})
    rest = lines[len(photos):]
    if rest:
        blocks.append({"type": "text", "text": "\n".join(rest), "index": 0, "caption": ""})
    return {"titles": ["(dry-run) 제목 후보 1", "(dry-run) 제목 후보 2"], "main_keyword": "", "tags": ["테스트", "드라이런"],
            "blocks": blocks, "unused_photos": [], "check_list": ["(dry-run) 실제 확인 항목은 API 호출 시 생성"]}


# ---------------------------------------------------------------- 출력
def build_outputs(result: dict, photos: list[dict], title: str | None = None) -> dict:
    """화면·파일 공용 출력물. 사진은 글에 처음 등장하는 순서대로 01, 02... 번호를 다시 매김."""
    renum: dict[int, int] = {}
    for b in result["blocks"]:
        if b["type"] == "photo" and b["index"] not in renum:
            renum[b["index"]] = len(renum) + 1

    lines = []
    for b in result["blocks"]:
        if b["type"] == "heading":
            lines.append(f"\n■ {b['text']}\n")
        elif b["type"] == "text":
            lines.append(b["text"] + "\n")
        elif b["type"] == "photo":
            k, cap = renum[b["index"]], b.get("caption") or ""
            lines.append(f"[사진 {k:02d}]" + (f" {cap}" if cap else "") + "\n")

    title = title or (result["titles"][0] if result["titles"] else "")
    tags = " ".join("#" + t.replace(" ", "").lstrip("#") for t in result["tags"])
    body = "\n".join(lines).strip()
    chars = sum(len(b["text"]) for b in result["blocks"] if b["type"] in ("text", "heading"))

    # 글에 안 쓰인 사진: 모델이 이유를 적었으면 그 이유, 아니면 '이유 없이 빠짐'
    reasons = {u["index"]: u["reason"] for u in result["unused_photos"]}
    unused = [{"index": i, "name": photos[i - 1]["name"], "reason": reasons.get(i, "모델이 이유 없이 뺌")}
              for i in range(1, len(photos) + 1) if i not in renum]

    return {"title": title, "body": body, "tags": tags, "chars": chars, "renum": renum, "unused": unused,
            "draft_text": f"{title}\n\n{body}\n\n{tags}\n"}


def photos_zip(photos: list[dict], renum: dict[int, int]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:  # JPEG라 압축해도 안 줄어듦
        for idx, k in sorted(renum.items(), key=lambda x: x[1]):
            z.writestr(f"{k:02d}.jpg", to_jpeg_bytes(photos[idx - 1]["image"], BLOG_WIDTH))
    return buf.getvalue()


def write_outputs(result: dict, photos: list[dict], place: dict | None, out: Path, title: str | None = None) -> dict:
    o = build_outputs(result, photos, title)
    (out / "photos").mkdir(parents=True, exist_ok=True)
    for old in (out / "photos").glob("*.jpg"):
        old.unlink()
    for idx, k in o["renum"].items():
        (out / "photos" / f"{k:02d}.jpg").write_bytes(to_jpeg_bytes(photos[idx - 1]["image"], BLOG_WIDTH))

    (out / "draft.txt").write_text(o["draft_text"], encoding="utf-8")
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    htm = []
    for b in result["blocks"]:
        if b["type"] == "heading":
            htm.append(f"<h3>{html.escape(b['text'])}</h3>")
        elif b["type"] == "text":
            htm.append("<p>" + html.escape(b["text"]).replace("\n", "<br>") + "</p>")
        elif b["type"] == "photo":
            k = o["renum"][b["index"]]
            htm.append(f'<figure><img src="photos/{k:02d}.jpg"><figcaption>{k:02d} {html.escape(b.get("caption") or "")}</figcaption></figure>')
    li = lambda xs: "".join(f"<li>{html.escape(x)}</li>" for x in xs)
    unused = li(f"{u['name']} — {u['reason']}" for u in o["unused"])
    (out / "preview.html").write_text(f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<title>{html.escape(o['title'])}</title><style>
body{{max-width:720px;margin:40px auto;padding:0 16px;font:16px/1.8 -apple-system,'Apple SD Gothic Neo','Malgun Gothic',sans-serif;color:#222}}
img{{width:100%;border-radius:6px}} figure{{margin:24px 0}} figcaption{{font-size:13px;color:#888}}
h3{{margin-top:40px;border-left:4px solid #03c75a;padding-left:10px}}
.box{{background:#f6f7f8;padding:12px 20px;border-radius:8px;font-size:14px}}
</style></head><body>
<div class="box"><b>제목 후보</b><ol>{li(result['titles'])}</ol><b>태그</b><p>{html.escape(o['tags'])}</p>
<b>본문 글자 수</b> {o['chars']:,}자<br><b>올리기 전 확인</b><ul>{li(result['check_list'])}</ul>
{f'<b>글에 안 들어간 사진</b><ul>{unused}</ul>' if unused else ''}</div>
<h1>{html.escape(o['title'])}</h1>{''.join(htm)}</body></html>""", encoding="utf-8")

    meta = {**result, "place": place,
            "photo_map": {f"{k:02d}": photos[idx - 1]["name"] for idx, k in o["renum"].items()}}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return o


def safe_name(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", s.strip()) or "untitled"


# ---------------------------------------------------------------- CLI
def main():
    for s in (sys.stdout, sys.stderr):  # 윈도우 콘솔·리다이렉트에서 한글/기호 깨짐 방지
        s.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(description="맛집 블로그 초안 생성")
    ap.add_argument("folder", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="API 호출 없이 사진·구조만 확인")
    ap.add_argument("--rerender", action="store_true", help="out/result.json으로 출력물만 다시 만들기")
    ap.add_argument("--who", help="프로필 이름 (화면에서 만든 프로필의 말투·학습 규칙 사용)")
    a = ap.parse_args()
    import blog_memory as bm
    from storage import get_storage
    store = get_storage()  # CLI는 로컬 data/ 폴더
    style = bm.style_for_prompt(store, a.who) if a.who else None
    extras = {"rules": bm.load_style(store, a.who, "rules")} if a.who else None

    memo_path = a.folder / "memo.txt"
    if not memo_path.exists():
        memo_path.write_text(memo_template(), encoding="utf-8")
        sys.exit(f"memo.txt가 없어서 템플릿을 만들었어요. 채운 뒤 다시 실행하세요: {memo_path}")
    memo = parse_memo(memo_path.read_text(encoding="utf-8"))
    photos, warns = photos_from_folder(a.folder)
    for w in warns:
        print("⚠", w, file=sys.stderr)
    if not photos:
        sys.exit("사진이 없어요.")
    print(f"사진 {len(photos)}장, 메모 항목 {len(memo)}개")

    out = a.folder / "out"
    out.mkdir(exist_ok=True)
    place = None
    if a.rerender:
        result = normalize(json.loads((out / "result.json").read_text(encoding="utf-8")), len(photos))
    elif a.dry_run:
        result = dry_run_result(memo, photos)
        content = build_user_content(memo, None, photos, style)
        (out / "prompt_preview.txt").write_text(
            SYSTEM + "\n\n---\n" + content[0]["text"] + f"\n\n(+ 사진 {len(photos)}장)", encoding="utf-8")
    else:
        try:
            place = kakao_place(memo.get("가게", ""), memo.get("지역", ""))
            print("가게 정보:", place["주소"] if place else "못 찾음 (KAKAO_REST_KEY 없거나 검색 결과 없음)")
        except Exception as e:
            print("카카오 검색 실패:", e, file=sys.stderr)
        print(f"{MODEL}로 초안 작성 중... (1~2분 걸릴 수 있어요)")
        try:
            result = Drafter(memo, place, photos, style, out, extras).run()
        except DraftError as e:
            sys.exit(str(e))

    o = write_outputs(result, photos, place, out)
    print(f"완료 → {out}  (본문 {o['chars']:,}자, 사진 {len(o['renum'])}장)")
    for u in o["unused"]:
        print(f"  안 쓴 사진: {u['name']} — {u['reason']}")
    for c in result["check_list"]:
        print("  확인:", c)


if __name__ == "__main__":
    main()
