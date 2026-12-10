"""데이터 저장소.

배포 서버(Streamlit Cloud)는 재시작하면 파일이 사라지므로, 말투·프로필·AI 초안 같은 데이터는
GitHub 레포의 `data` 브랜치에 저장한다. (main 브랜치가 아니라서 저장할 때마다 앱이 재배포되지 않음)
GITHUB_TOKEN이 없으면 로컬 `data/` 폴더에 저장.
"""
from __future__ import annotations

import base64
from pathlib import Path

import requests


class LocalStorage:
    kind = "로컬 폴더"

    def __init__(self, root: Path):
        self.root = root

    def read(self, path: str) -> str | None:
        p = self.root / path
        return p.read_text(encoding="utf-8") if p.exists() else None

    def write(self, path: str, text: str, message: str = "") -> None:
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def list(self, folder: str) -> list[str]:
        d = self.root / folder
        return sorted(x.name for x in d.iterdir() if x.is_file()) if d.exists() else []


class GitHubStorage:
    kind = "GitHub data 브랜치"
    API = "https://api.github.com"

    def __init__(self, repo: str, token: str, branch: str = "data"):
        self.repo, self.branch = repo, branch
        self.s = requests.Session()
        self.s.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        self._sha: dict[str, str] = {}
        self._ensure_branch()

    def _get(self, url, **kw):
        return self.s.get(url, timeout=15, **kw)

    def _ensure_branch(self):
        r = self._get(f"{self.API}/repos/{self.repo}/git/ref/heads/{self.branch}")
        if r.status_code == 200:
            return
        if r.status_code != 404:
            r.raise_for_status()
        info = self._get(f"{self.API}/repos/{self.repo}")
        info.raise_for_status()
        base = self._get(f"{self.API}/repos/{self.repo}/git/ref/heads/{info.json()['default_branch']}")
        base.raise_for_status()
        self.s.post(f"{self.API}/repos/{self.repo}/git/refs", timeout=15,
                    json={"ref": f"refs/heads/{self.branch}", "sha": base.json()["object"]["sha"]}).raise_for_status()

    def _url(self, path: str) -> str:
        return f"{self.API}/repos/{self.repo}/contents/data/{path}"

    def read(self, path: str) -> str | None:
        r = self._get(self._url(path), params={"ref": self.branch})
        if r.status_code == 404:
            return None
        r.raise_for_status()
        j = r.json()
        self._sha[path] = j["sha"]
        return base64.b64decode(j["content"]).decode("utf-8")

    def write(self, path: str, text: str, message: str = "") -> None:
        if path not in self._sha:
            self.read(path)  # 기존 파일이면 sha를 알아야 덮어쓸 수 있음
        for attempt in range(2):
            body = {"message": message or f"update {path}", "branch": self.branch,
                    "content": base64.b64encode(text.encode("utf-8")).decode()}
            if path in self._sha:
                body["sha"] = self._sha[path]
            r = self.s.put(self._url(path), json=body, timeout=20)
            if r.status_code in (409, 422) and attempt == 0:  # 그 사이 다른 사람이 저장함 → sha 다시 받아서 재시도
                self._sha.pop(path, None)
                self.read(path)
                continue
            r.raise_for_status()
            self._sha[path] = r.json()["content"]["sha"]
            return

    def list(self, folder: str) -> list[str]:
        r = self._get(self._url(folder), params={"ref": self.branch})
        if r.status_code == 404:
            return []
        r.raise_for_status()
        return sorted(x["name"] for x in r.json() if x["type"] == "file")


def get_storage(token: str | None = None, repo: str | None = None):
    if token and repo:
        return GitHubStorage(repo, token)
    return LocalStorage(Path(__file__).resolve().parent / "data")
