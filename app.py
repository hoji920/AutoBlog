"""맛집 블로그 초안 화면.  실행: streamlit run app.py  (로컬은 run.bat)"""
import hmac
import json
import os
from datetime import date, datetime

import streamlit as st

import blog_draft as bd
import blog_memory as bm
import keywords as kw
import seo_check
from storage import LocalStorage, get_storage

st.set_page_config(page_title="맛집 블로그 초안", page_icon="🍜", layout="wide")
ss = st.session_state
KEYS = ("ANTHROPIC_API_KEY", "KAKAO_REST_KEY", "NAVER_AD_API_KEY", "NAVER_AD_SECRET", "NAVER_AD_CUSTOMER_ID",
        "NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET")


def secret(key: str):
    """배포 서버의 Secrets 값. 로컬에 secrets.toml이 없으면 None."""
    try:
        return st.secrets.get(key)
    except Exception:
        return None


for k in KEYS:
    if secret(k) and not os.environ.get(k):
        os.environ[k] = str(secret(k))

DEPLOYED = bool(secret("APP_PASSWORD"))

# ---------------------------------------------------------------- 비밀번호 (배포 시에만)
if DEPLOYED and not ss.get("authed"):
    st.title("🍜 맛집 블로그 초안")
    pw = st.text_input("비밀번호", type="password")
    if pw:
        if hmac.compare_digest(pw.encode(), str(secret("APP_PASSWORD")).encode()):
            ss.authed = True
            st.rerun()
        st.error("비밀번호가 달라요")
    st.stop()


# ---------------------------------------------------------------- 저장소·캐시
@st.cache_resource
def get_store():
    return get_storage(secret("GITHUB_TOKEN"), secret("GITHUB_REPO"))


try:
    store = get_store()
except Exception as e:
    st.error(f"GitHub 저장소에 연결하지 못해서 임시로 서버 폴더에 저장해요 (재시작하면 사라짐): {e}")
    store = LocalStorage(bd.HERE / "data")


@st.cache_data(ttl=3600, show_spinner="내 블로그 글 불러오는 중...")
def cached_posts(blog_id: str) -> list[dict]:
    return bm.fetch_posts(blog_id)


def my_posts(blog_id: str | None) -> list[dict]:
    if not blog_id:
        return []
    try:
        return cached_posts(blog_id)
    except Exception:
        return []


# ---------------------------------------------------------------- 사이드바: 프로필·설정
NEW = "+ 새로 만들기"
profiles = bm.load_profiles(store)
names = sorted(profiles)
with st.sidebar:
    st.header("누가 쓰나요?")
    who = st.selectbox("프로필", names + [NEW], label_visibility="collapsed")
    if who == NEW:
        who = st.text_input("이름 (예: 나, 여자친구)").strip()
        if who and st.button("프로필 만들기", width="stretch"):
            profiles[who] = {"blog_id": ""}
            bm.save_profiles(store, profiles)
            st.rerun()
        who = who if who in profiles else ""

    if who:
        with st.expander("말투 예시 (직접 넣기)", expanded=not bm.load_style(store, who)):
            st.caption("직접 쓴 블로그 글 2~3문단. '내 블로그 학습' 페이지에서 발행글로 자동으로 만들 수도 있어요.")
            style_text = st.text_area("말투 예시", value=bm.load_style(store, who) or "", height=200,
                                      label_visibility="collapsed", key=f"style_{who}")
            if st.button("저장", width="stretch"):
                bm.save_style(store, who, "manual", style_text)
                st.success("저장했어요")

    st.divider()
    st.header("설정")
    dry = st.toggle("API 없이 테스트 (dry-run)", value=False, help="사진 처리와 화면 흐름만 확인. 비용 0원")
    st.caption(f"모델 `{bd.MODEL}` · effort `{bd.EFFORT}` · 저장소: {store.kind}")
    ok = lambda k: bool(os.environ.get(k))
    st.caption(("✅" if ok("ANTHROPIC_API_KEY") else "⚠️") + " Claude API 키")
    st.caption(("✅" if ok("KAKAO_REST_KEY") else "➖") + " 카카오 (주소 자동입력)")
    st.caption(("✅" if kw.ad_available() else "➖") + " 네이버 검색광고 (키워드 검색량)")
    st.caption(("✅" if kw.search_available() else "➖") + " 네이버 검색 (블로그 문서 수)")

ss.who, ss.dry = who, dry
profile = profiles.get(who, {})


# ================================================================ 페이지 1: 초안 만들기
def save_current_draft():
    o = bd.build_outputs(ss.result, ss.photos)
    memo_str = {k: v for k, v in ss.memo.items() if isinstance(v, str)}
    bm.save_draft(store, ss.draft_id, {
        "saved_at": datetime.now().isoformat(timespec="seconds"), "profile": ss.who_at_draft, "memo": memo_str,
        "titles": ss.result["titles"], "main_keyword": ss.result["main_keyword"], "body": o["body"]})


def do_revise(request: str):
    with st.spinner(f"고치는 중: {request[:60]}"):
        try:
            ss.result = ss.drafter.revise(request)
        except Exception as e:
            st.error(f"{type(e).__name__}: {e}")
            return
    ss.history.append(request)
    bd.write_outputs(ss.result, ss.photos, ss.place, ss.out)
    try:
        save_current_draft()
    except Exception as e:
        st.warning(f"초안 기록 저장 실패 (학습에만 영향): {e}")
    st.rerun()


def page_draft():
    st.title("🍜 맛집 블로그 초안 만들기")
    if not who:
        st.info("왼쪽에서 프로필을 먼저 만들어 주세요. 사람마다 말투와 학습 기록이 따로 쌓여요.")
        st.stop()

    left, right = st.columns([1, 1], gap="large")
    with left:
        st.subheader("1. 사진")
        uploads = st.file_uploader("사진을 한 번에 끌어다 놓으세요 (최대 20장, 촬영시간순 정렬)",
                                   type=sorted(e.lstrip(".") for e in bd.IMG_EXT), accept_multiple_files=True)
        if uploads:
            st.caption(f"{len(uploads)}장 선택됨")
    with right:
        st.subheader("2. 메모")
        st.caption("빈 칸은 그냥 두세요. 지어내지 않고 [확인필요]로 표시해요.")
        memo = {}
        for key, hint in bd.MEMO_FIELDS:
            if key in ("맛", "방문", "장단점", "기타"):
                memo[key] = st.text_area(key, placeholder=hint, height=90, key=f"memo_{key}")
            else:
                memo[key] = st.text_input(key, placeholder=hint, key=f"memo_{key}")

        if st.toggle("👫 같이 간 사람 평가도 넣기", key="together"):
            others = [n for n in names if n != who]
            pname = st.text_input("같이 간 사람", value=others[0] if others else "", key="p_name")
            label = pname or "같이 간 사람"
            p_one = st.text_input(f"{label} 한줄평", key="p_one")
            p_taste = st.text_area(f"{label} 맛 평가", height=80, key="p_taste")
            if p_one or p_taste:
                memo["같이 간 사람"] = {"이름": label, "한줄평": p_one, "맛 평가": p_taste}

    # ---------- 키워드
    kw_plan = None
    with st.expander("🔎 3. 키워드 고르기 (선택 · 실제 검색량 데이터)", expanded=False):
        if not kw.ad_available():
            st.caption("네이버 검색광고 API 키를 넣으면 '지역+메뉴' 키워드의 실제 월간 검색량과 블로그 문서 수를 비교해서 "
                       "제목 키워드를 고를 수 있어요. 설정 방법은 README 참고.")
        else:
            hints = st.text_input("조사할 키워드 (쉼표로 구분, 비우면 메모의 지역·메뉴로 자동)", key="kw_hints")
            if st.button("검색량 조사", disabled=not (memo["지역"] or hints)):
                try:
                    ss.kw_rows = kw.keyword_table(memo, None, [h.strip() for h in hints.split(",") if h.strip()])
                except Exception as e:
                    st.error(f"키워드 조사 실패: {e}")
            rows = ss.get("kw_rows") or []
            if rows:
                st.dataframe(rows, hide_index=True, width="stretch")
                st.caption("기회점수 = 월간검색 ÷ 블로그문서 × 100. 높을수록 검색은 많은데 경쟁 글이 적어요.")
                opts = [r["키워드"] for r in rows]
                main = st.selectbox("핵심 키워드 (제목 맨 앞에 들어가요)", opts, index=kw.recommend(rows))
                subs = st.multiselect("보조 키워드 (본문에 1~2회씩)", [o for o in opts if o != main], max_selections=3)
                kw_plan = {"main": main, "sub": subs, "volumes": {r["키워드"]: r["월간검색"] for r in rows}}

    ready = bool(uploads) and bool(memo["가게"].strip())
    if st.button("✍️ 초안 만들기", type="primary", disabled=not ready, width="stretch"):
        with st.status("초안 만드는 중...", expanded=True) as status:
            st.write("사진 정리 중 (회전 보정, 크기 줄이기, 촬영시간순 정렬)")
            photos, warns = bd.load_photos([(f.name, f.getvalue()) for f in uploads])
            for w in warns:
                st.warning(w)
            if not photos:
                status.update(label="사진을 하나도 열지 못했어요", state="error")
                st.stop()

            draft_id = f"{date.today():%Y%m%d}_{bd.safe_name(who)}_{bd.safe_name(memo['가게'])}"
            out = bd.POSTS_DIR / draft_id / "out"
            out.mkdir(parents=True, exist_ok=True)

            place = None
            if not dry:
                try:
                    place = bd.kakao_place(memo["가게"], memo["지역"])
                    st.write(f"가게 정보: {place['주소']} ({place['이름']})" if place else "가게 정보: 카카오 검색 안 함/못 찾음")
                except Exception as e:
                    st.write(f"카카오 검색 실패: {e}")

            posts = my_posts(profile.get("blog_id"))
            related = bm.related_posts(posts, memo, (kw_plan or {}).get("main", ""), place)
            if related:
                st.write(f"연결할 지난 글 {len(related)}개: " + ", ".join(r["title"] for r in related))
            extras = {"keywords": kw_plan, "related": related, "rules": bm.load_style(store, who, "rules")}

            try:
                if dry:
                    drafter, result = None, bd.dry_run_result(memo, photos)
                else:
                    st.write(f"{bd.MODEL}가 사진 {len(photos)}장을 보고 글 쓰는 중 (1~2분)")
                    drafter = bd.Drafter(memo, place, photos, bm.style_for_prompt(store, who), out, extras)
                    result = drafter.run()
            except bd.DraftError as e:
                status.update(label="실패했어요", state="error")
                st.error(str(e))
                st.stop()
            except Exception as e:  # 인증 실패, 네트워크 오류 등
                status.update(label="API 호출 실패", state="error")
                st.error(f"{type(e).__name__}: {e}")
                st.stop()

            ss.update(photos=photos, place=place, drafter=drafter, result=result, out=out, history=[],
                      memo=memo, draft_id=draft_id, who_at_draft=who, posts=posts, related=related)
            bd.write_outputs(result, photos, place, out)
            if not dry:
                try:
                    save_current_draft()
                except Exception as e:
                    st.warning(f"초안 기록 저장 실패 (학습에만 영향): {e}")
            status.update(label="완료!", state="complete", expanded=False)

    # ---------- 결과
    if "result" not in ss:
        st.info("사진을 올리고 '가게' 칸을 채우면 초안을 만들 수 있어요.")
        st.stop()

    result, photos = ss.result, ss.photos
    st.divider()
    st.subheader("4. 결과")
    title = st.radio("제목 (골라주세요)", result["titles"] or ["(제목 없음)"])
    o = bd.build_outputs(result, photos, title)
    issues = seo_check.check(o, result, [p["title"] for p in ss.get("posts", [])])
    bad = [i for i in issues if not i["ok"]]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("본문 글자 수", f"{o['chars']:,}자", help="네이버 권장 1,500~2,500자")
    c2.metric("들어간 사진", f"{len(o['renum'])}장")
    c3.metric("SEO 점검", f"{len(issues) - len(bad)}/{len(issues)} 통과")
    c4.metric("확인할 것", f"{len(result['check_list'])}개")

    tab_prev, tab_copy, tab_seo, tab_check = st.tabs(["👀 미리보기", "📋 붙여넣기용", "📈 SEO 점검", "✅ 올리기 전 확인"])

    with tab_prev:
        _, mid, _ = st.columns([1, 3, 1])
        with mid:
            st.markdown(f"## {title}")
            for b in result["blocks"]:
                if b["type"] == "heading":
                    st.markdown(f"#### ■ {b['text']}")
                elif b["type"] == "text":
                    st.markdown(b["text"].replace("\n", "  \n"))
                elif b["type"] == "photo":
                    k = o["renum"][b["index"]]
                    st.image(photos[b["index"] - 1]["image"], caption=f"[사진 {k:02d}] {b.get('caption') or ''}",
                             width="stretch")

    with tab_copy:
        st.caption("스마트에디터: ① 제목 → ② 본문 붙여넣기 → ③ ■ 줄은 '본문' 드롭다운에서 '소제목'으로 → "
                   "④ [사진 01] 자리마다 📷사진으로 넣고 표시 줄 지우기 → ⑤ 📍장소로 지도 → ⑥ 두세 줄 직접 손보기 → ⑦ 발행 창에서 태그")
        st.markdown("**제목**")
        st.code(title, language=None)
        st.markdown("**본문** (오른쪽 위 아이콘으로 복사)")
        st.code(o["body"], language=None, wrap_lines=True)
        st.markdown("**태그**")
        st.code(o["tags"], language=None, wrap_lines=True)
        st.download_button("📦 사진 받기 (01.jpg~, 위치정보 제거됨)", bd.photos_zip(photos, o["renum"]),
                           file_name=f"{ss.draft_id}_photos.zip", mime="application/zip", width="stretch")
        if not DEPLOYED:
            st.caption(f"파일로도 저장돼 있어요: `{ss.out}`")

    with tab_seo:
        for i in issues:
            st.markdown(f"{'✅' if i['ok'] else '⚠️'} **{i['item']}** — {i['detail']}")
        req = seo_check.fix_request(issues)
        if req and ss.drafter is not None:
            if st.button("🔧 점검에서 나온 문제 고치기", type="primary"):
                do_revise(req)
        elif req:
            st.caption("dry-run에서는 자동 고치기를 쓸 수 없어요.")
        elif bad:
            st.caption("남은 항목은 직접 확인해야 하는 것들이에요.")

    with tab_check:
        for i, c in enumerate(result["check_list"]):
            st.checkbox(c, key=f"chk_{i}_{c}")
        if o["unused"]:
            st.markdown("**글에 안 들어간 사진**")
            cols = st.columns(4)
            for j, u in enumerate(o["unused"]):
                with cols[j % 4]:
                    st.image(photos[u["index"] - 1]["image"], width="stretch")
                    st.caption(f"{u['name']} — {u['reason']}")
        if ss.get("related"):
            st.markdown("**연결한 지난 글**")
            for r in ss.related:
                st.markdown(f"- [{r['title']}]({r['link']})")
        if ss.place:
            st.markdown("**카카오맵 검색 결과** (같은 이름의 다른 지점일 수 있어요)")
            st.json(ss.place)

    # ---------- 고치기
    st.divider()
    st.subheader("5. 고치기")
    if ss.drafter is None:
        st.caption("dry-run에서는 고치기를 쓸 수 없어요.")
        st.stop()
    QUICK = {
        "더 짧게": "본문을 지금보다 30% 정도 짧게. 핵심 정보는 유지.",
        "내 말투로 더": "말투 예시의 어미, 감탄 표현, 문장 길이를 더 적극적으로 따라 써줘.",
        "도입부 다시": "도입부를 더 자연스럽고 개인적인 방문 계기로 다시 써줘.",
        "총평 더 솔직하게": "총평에서 아쉬운 점도 메모에 있는 만큼 분명하게 써줘.",
    }
    request = None
    for col, (label, req) in zip(st.columns(len(QUICK)), QUICK.items()):
        if col.button(label, width="stretch"):
            request = req
    request = st.chat_input("직접 요청하기 (예: 메뉴판 사진을 위치정보 다음으로 옮겨줘)") or request
    for h in ss.history:
        st.caption(f"✔ 반영됨: {h[:80]}")
    if request:
        do_revise(request)


# ================================================================ 페이지 2: 내 블로그 학습
def page_learn():
    if not who:
        st.info("왼쪽에서 프로필을 먼저 만들어 주세요.")
        st.stop()
    st.title(f"📚 {who}의 블로그 학습")
    st.caption("발행한 글(직접 고친 최종본)을 가져와서 ① 말투 예시를 자동으로 만들고 ② AI 초안과 비교해 매번 고치는 부분을 규칙으로 배워요. "
               "쓸수록 초안이 내 글에 가까워져요. 지난 글은 새 글의 '함께 보면 좋은 글'과 제목 중복 검사에도 쓰여요.")

    blog_in = st.text_input("네이버 블로그 주소 또는 아이디", value=profile.get("blog_id", ""),
                            placeholder="https://blog.naver.com/아이디")
    if st.button("블로그 저장"):
        profiles[who] = {**profile, "blog_id": bm.parse_blog_id(blog_in)}
        bm.save_profiles(store, profiles)
        st.rerun()
    bid = profile.get("blog_id")
    if not bid:
        st.stop()

    if st.button("🔄 블로그 글 다시 불러오기"):
        cached_posts.clear()
    try:
        posts = cached_posts(bid)
    except Exception as e:
        st.error(f"RSS를 불러오지 못했어요: {e}\n\n블로그 관리 → 기본 설정 → 'RSS 공개'가 켜져 있는지 확인해 주세요.")
        st.stop()
    st.success(f"발행글 {len(posts)}개를 불러왔어요 (RSS는 최근 글만 제공해요)")
    with st.expander("불러온 글 보기"):
        for p in posts:
            st.markdown(f"- [{p['title']}]({p['link']}) · {p['date'][:10]} · {len(p['text']):,}자")

    st.subheader("① 말투 예시 자동 만들기")
    st.caption("최근 발행글 3편으로 말투 예시를 만들어요. 사이드바에서 직접 넣은 말투 예시와 함께 쓰여요.")
    if st.button("최근 글로 말투 예시 만들기", disabled=not posts):
        bm.save_style(store, who, "auto", bm.auto_style(posts))
        st.success("만들었어요. 다음 초안부터 적용돼요.")
    auto = bm.load_style(store, who, "auto")
    if auto:
        with st.expander("지금 쓰이는 자동 말투 예시"):
            st.text(auto)

    st.subheader("② 내가 매번 고치는 것 학습")
    drafts = bm.load_drafts(store, who)
    pairs = bm.match_drafts(drafts, posts)
    st.caption(f"이 프로그램으로 만든 AI 초안 {len(drafts)}개 중 실제 발행글과 짝지어진 것 {len(pairs)}개. "
               "짝이 2개 이상이면 학습할 수 있어요.")
    if pairs:
        with st.expander("짝지어진 글"):
            for pr in pairs:
                st.markdown(f"- 초안 '{pr['draft']['titles'][0] if pr['draft'].get('titles') else '?'}' → "
                            f"발행 [{pr['post']['title']}]({pr['post']['link']}) (유사도 {pr['score']})")
    rules = bm.load_style(store, who, "rules") or ""
    if st.button("고친 패턴 학습하기", type="primary", disabled=len(pairs) < 2 or dry):
        with st.spinner("초안과 최종본 비교 중..."):
            try:
                rules = bm.learn_rules(pairs, rules)
                bm.save_style(store, who, "rules", rules)
                st.success("학습했어요. 다음 초안부터 이 규칙대로 써요.")
            except Exception as e:
                st.error(f"{type(e).__name__}: {e}")
    edited = st.text_area("학습된 규칙 (직접 고치거나 추가해도 돼요)", value=rules, height=220)
    if st.button("규칙 저장"):
        bm.save_style(store, who, "rules", edited)
        st.success("저장했어요")


st.navigation([st.Page(page_draft, title="초안 만들기", icon="✍️", default=True),
               st.Page(page_learn, title="내 블로그 학습", icon="📚", url_path="learn")]).run()
