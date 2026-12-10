# AutoBlog — 맛집 블로그 반자동 초안 생성기

사진과 메모를 넣으면 **네이버 블로그에 붙여넣을 맛집 후기 초안**을 만들어 주는 Streamlit 앱입니다.
발행은 사람이 직접 합니다. 네이버는 자동 발행 API가 없고, 매크로를 쓰면 계정이 위험해지기 때문이에요.

## 할 수 있는 것

| 기능 | 설명 |
|---|---|
| ✍️ 초안 작성 | 사진 20장 + 메모 → 제목 후보 3개, 본문(소제목·사진 위치 포함), 태그, 올리기 전 확인 목록 |
| 📷 사진 정리 | 회전 보정, 1200px로 축소, **위치정보(GPS) 제거**, 글에 나오는 순서대로 `01.jpg, 02.jpg…` 이름 붙여 zip으로 받기 |
| 📈 SEO 점검 | 제목 길이, 제목 앞 키워드, 본문 키워드 횟수, 글자 수, 과장 문구, AI 같은 말투, 남은 [확인필요], 지난 글과 제목 겹침을 매번 같은 기준으로 검사. 버튼 하나로 자동 수정 |
| 📚 내 블로그 학습 | 발행한 글을 RSS로 가져와서 **말투 예시를 자동으로 만들고**, AI 초안과 최종본을 비교해 **매번 고치는 부분을 규칙으로 학습**. 쓸수록 초안이 내 글에 가까워짐 |
| 🔗 지난 글 연결 | 같은 동네·메뉴의 지난 글을 찾아 본문 끝 '함께 보면 좋은 글'에 넣음 |
| 🔎 키워드 데이터 | 네이버 검색광고 API로 **실제 월간 검색량**, 검색 API로 **블로그 문서 수**를 가져와 "검색은 많은데 경쟁 글은 적은" 키워드를 추천 |
| 👫 둘이 같이 쓰기 | 사람별 프로필(말투·학습 기록 따로), 같이 간 사람의 한줄평을 '둘의 한줄평'으로 따로 정리 |
| 🔒 비밀번호 | 배포했을 때 비밀번호를 아는 사람만 사용 |

사실이 아닌 내용은 지어내지 않고 `[확인필요: ...]`로 표시하도록 되어 있어요.

## 로컬에서 실행

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
$env:ANTHROPIC_API_KEY="sk-ant-..."    # 또는 ant auth login
.\run.bat                               # 내 PC에서만 접속되게 실행
```

API 없이 화면만 보려면 사이드바에서 **dry-run**을 켜세요 (비용 0원).

로컬에서는 데이터(프로필, 말투, 초안 기록)가 `data/` 폴더에, 결과물은 `posts/날짜_이름_가게/out/`에 저장돼요.

## 사용 순서

1. 사이드바에서 **프로필 만들기** (예: 나, 여자친구)
2. **내 블로그 학습** 페이지에서 네이버 블로그 주소 저장 → "최근 글로 말투 예시 만들기"
   - 블로그 관리 → 기본 설정에서 **RSS 공개**가 켜져 있어야 해요
3. **초안 만들기**: 사진 올리기 → 메모 채우기 → (선택) 키워드 고르기 → 초안 만들기
4. **SEO 점검** 탭 확인 → 필요하면 "점검에서 나온 문제 고치기"
5. **붙여넣기용** 탭에서 제목·본문·태그 복사, 사진 zip 받기 → 스마트에디터에 붙여넣기
   - `■` 줄은 '본문' 드롭다운에서 '소제목'으로, `[사진 01]` 자리에 01.jpg 넣고 표시 줄 삭제, 📍장소로 지도 추가
6. 두세 줄 직접 손보고 발행
7. 글이 2편 이상 쌓이면 **내 블로그 학습 → 고친 패턴 학습하기**

## 배포 (Streamlit Community Cloud)

1. 이 레포를 **비공개(Private)** 로 유지 (말투 예시에 직접 쓴 글이 들어감)
2. [share.streamlit.io](https://share.streamlit.io) → Create app → 이 레포, branch `main`, main file `app.py`
3. Advanced settings → Python 3.12, **Secrets**:

```toml
APP_PASSWORD = "같이 쓸 비밀번호"
ANTHROPIC_API_KEY = "sk-ant-..."

# 데이터 저장 (권장) — 서버는 재시작하면 파일이 사라지므로 레포의 data 브랜치에 저장
GITHUB_TOKEN = "github_pat_..."   # Fine-grained token: 이 레포만, Contents 읽기/쓰기
GITHUB_REPO = "hoji920/AutoBlog"

# 선택
KAKAO_REST_KEY = "..."            # 주소·전화 자동입력
NAVER_AD_API_KEY = "..."          # 키워드 검색량
NAVER_AD_SECRET = "..."
NAVER_AD_CUSTOMER_ID = "..."
NAVER_CLIENT_ID = "..."           # 블로그 문서 수
NAVER_CLIENT_SECRET = "..."
```

`GITHUB_TOKEN`을 넣으면 데이터가 `data` 브랜치에 저장돼요. `main`이 아니라서 저장할 때마다 앱이 재배포되지는 않아요.

## API 키 발급

| 키 | 어디서 | 비용 |
|---|---|---|
| `ANTHROPIC_API_KEY` | [platform.claude.com](https://platform.claude.com) → API Keys (claude.ai 구독과 결제가 따로예요) | 글 한 편 100~200원 정도 |
| `KAKAO_REST_KEY` | [developers.kakao.com](https://developers.kakao.com) → 내 애플리케이션 → 앱 키 → REST API 키 | 무료 |
| `NAVER_AD_*` | [searchad.naver.com](https://searchad.naver.com) 광고주 가입 → 도구 → API 사용 관리 (광고비를 쓰지 않아도 발급 가능) | 무료 |
| `NAVER_CLIENT_*` | [developers.naver.com](https://developers.naver.com) → 애플리케이션 등록 → 검색 API | 무료 |
| `GITHUB_TOKEN` | GitHub → Settings → Developer settings → Fine-grained tokens → 이 레포만, Contents: Read and write | 무료 |

Claude API는 Console에서 **월 사용 한도**를 걸어 두는 걸 추천해요.

## CLI

화면 없이 폴더 단위로도 쓸 수 있어요.

```powershell
.venv\Scripts\python blog_draft.py posts\20261210_돈까스집 --who 나   # 폴더 안 사진 + memo.txt
.venv\Scripts\python blog_draft.py posts\20261210_돈까스집 --dry-run
.venv\Scripts\python blog_draft.py posts\20261210_돈까스집 --rerender # 저장된 결과로 출력물만 다시
```

## 파일 구성

| 파일 | 역할 |
|---|---|
| `app.py` | Streamlit 화면 (초안 만들기 / 내 블로그 학습) |
| `blog_draft.py` | 사진 처리, 프롬프트, Claude 호출(structured outputs), 출력물 생성, CLI |
| `blog_memory.py` | 프로필·말투, 초안 기록, RSS 수집, 지난 글 연결, 고친 패턴 학습 |
| `seo_check.py` | SEO 점검 규칙 |
| `keywords.py` | 네이버 검색광고·검색 API |
| `storage.py` | 저장소 (로컬 `data/` 또는 GitHub `data` 브랜치) |

## 설정 (환경변수)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `BLOG_MODEL` | `claude-sonnet-5-5` | 글 쓰는 모델 |
| `BLOG_EFFORT` | `medium` | `low`/`medium`/`high` — 높을수록 꼼꼼하지만 느리고 비쌈 |
