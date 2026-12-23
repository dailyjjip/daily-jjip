"""인스타 토큰 자동 연장 (대표 지시 2026-12-23: "토큰 교체도 너가 알아서 제때제때 해").

- 매주 한 번 Meta 공식 연장 API를 불러 만료일을 60일 뒤로 미룬다.
- Actions는 GitHub 시크릿을 고칠 수 없으므로 연장된 토큰은 ig_token.json 에 암호화해 저장한다.
  열쇠는 시크릿 IG_ACCESS_TOKEN 에서 만들기 때문에 시크릿이 없으면 풀 수 없다.
- 대표가 시크릿을 새 토큰으로 바꾸면 옛 파일은 풀리지 않고, 자동으로 새 시크릿을 쓴다.
- 비밀번호 변경·보안 조치로 무효가 된 토큰은 연장할 수 없다(사람이 다시 발급해야 함).
"""
import base64, datetime, json, os, sys

FILE = "ig_token.json"
API = "https://graph.instagram.com"
ACCOUNT = "daily.jjip"


def _box(secret):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"daily-jjip ig token v1").derive(secret.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def _mask(token):
    if token and os.getenv("GITHUB_ACTIONS") == "true":
        print(f"::add-mask::{token}", flush=True)  # 실행 기록에 토큰이 찍히지 않게


def load():
    """지금 쓸 토큰. 연장된 토큰이 있고 기한이 남았으면 그것, 아니면 시크릿"""
    secret = (os.getenv("IG_ACCESS_TOKEN") or "").strip()
    if not secret or not os.path.exists(FILE):
        return secret or None
    try:
        d = json.load(open(FILE, encoding="utf-8"))
        if d["expires"] <= datetime.datetime.utcnow().strftime("%Y-%m-%d"):
            return secret
        t = _box(secret).decrypt(d["token"].encode()).decode()
        _mask(t)
        return t
    except Exception:  # 시크릿이 새로 바뀐 경우 등
        return secret


def scrub(text):
    """공개 저장소에 남는 오류 기록에서 토큰 지우기"""
    for t in {os.getenv("IG_ACCESS_TOKEN") or "", os.getenv("FB_ACCESS_TOKEN") or "", load() or ""}:
        if len(t) > 20:
            text = text.replace(t, "***")
    return text


def refresh():
    import requests
    secret = (os.getenv("IG_ACCESS_TOKEN") or "").strip()
    if not secret:
        sys.exit("IG_ACCESS_TOKEN 없음")

    def call(path, **p):
        try:
            return requests.get(f"{API}/{path}", params=p, timeout=30).json()
        except Exception as e:
            return {"error": {"message": type(e).__name__}}  # 주소에 토큰이 들어 있어 원문을 남기지 않음

    r, last = {}, ""
    for old in dict.fromkeys([load(), secret]):  # 저장본이 막히면 시크릿으로 한 번 더
        r = call("refresh_access_token", grant_type="ig_refresh_token", access_token=old)
        if r.get("access_token"):
            break
        last = scrub(str((r.get("error") or {}).get("message", r)))[:200]
    new = r.get("access_token")
    if new:
        _mask(new)
        me = call("v21.0/me", fields="username", access_token=new)
        if me.get("username") != ACCOUNT:
            new, last = None, "연장된 토큰으로 계정 확인 실패"
    import main as M
    if not new:
        M.health_event("token_refresh_fail", last)
        sys.exit(f"토큰 연장 실패: {last}")
    now = datetime.datetime.utcnow()
    exp = (now + datetime.timedelta(seconds=int(r.get("expires_in", 0)))).strftime("%Y-%m-%d")
    json.dump({"refreshed": now.strftime("%Y-%m-%d"), "expires": exp, "token": _box(secret).encrypt(new.encode()).decode()},
              open(FILE, "w", encoding="utf-8"), indent=1)
    print("토큰 연장 완료. 새 만료일:", exp)


if __name__ == "__main__":
    refresh()
