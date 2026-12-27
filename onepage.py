"""찝프레스 '한 장 정리표' (12/28 대표 지시: 릴스 대신 피드 사진 게시물, 광고 장표는 맨 뒤, 하루 1~2개).

make    : onepage_queue 의 원고 1개 → 표 1장 렌더 → 4초 영상 (유료 AI 호출 없음)
          ONEPAGE_PAID=true 일 때만 원고가 없으면 API로 직접 취재·재확인
publish : 공개 URL에 올라간 영상을 릴스로 게시(프로필 목록에도 노출)
render  : python onepage.py render spec.json 출력폴더  (AI 없이 표만 그려 보기)
예산·일시정지·하루 한도·중복 방지는 main.py의 안전장치를 그대로 쓴다.
"""
import base64, datetime, glob, json, os, subprocess, sys, traceback
from PIL import Image, ImageDraw
import main as M

BG, YELLOW, WHITE, GRAY = "#111111", "#FFE000", "#FFFFFF", "#A8A8A8"
W, H, L, R = 1080, 1920, 64, 1016
BLACK = M.FONT_BLACK
PENDING = "onepage_pending.json"
HIST = "reels_history.json"
SEC = 6
PAID = os.getenv("ONEPAGE_PAID", "false") == "true"  # 대표 지시 12/23: 예산 지원 없음 → 유료 AI 호출 금지가 기본


# ---------- 규칙 검사 ----------
def check_spec(d):
    """형식 오류 목록. 비어 있으면 통과"""
    e = []
    for k in ("headline", "title1", "title2", "sub", "columns", "rows", "note", "source", "caption", "hashtags", "topic_key"):
        if not d.get(k):
            e.append(f"{k} 없음")
    if e:
        return e
    n = len(d["columns"])
    if n not in (2, 3):
        e.append("columns는 2~3개")
    if not 5 <= len(d["rows"]) <= 10:
        e.append("rows는 5~10줄")
    if not 80 <= len(d["caption"]) <= 900:
        e.append("caption은 80~900자")
    if len(clean_tags(d["hashtags"])) < 3:
        e.append("hashtags 3개 이상")
    if any(len(r) != n for r in d["rows"]):
        e.append("rows의 칸 수가 columns와 다름")
    if d.get("pin") and len(d["pin"]) > 12:
        e.append("pin 12자 이내")
    for k, lim in (("title1", 14), ("title2", 11), ("sub", 38), ("note", 38), ("source", 44)):
        if len(d[k]) > lim:
            e.append(f"{k} {len(d[k])}자 → {lim}자 이내")
    for r in d["rows"]:
        for i, c in enumerate(r):
            lim = 28 if (n == 2 and i == 0) else 16 if n == 2 else 13
            if len(str(c)) > lim:
                e.append(f"'{c}' → {lim}자 이내")
    return e


# ---------- 그리기 ----------
def fit(dr, text, path, size, width, low=22):
    while size > low and dr.textlength(text, font=M.font(path, size)) > width:
        size -= 2
    return M.font(path, size)


def sticker(im, text, box_right, y_center, avoid_left):
    """찝 스티커: 살짝 기운 노란 딱지에 한 줄(사람 손으로 붙인 느낌). 자리가 없으면 False"""
    for size in (40, 36, 32, 30):
        f = M.font(BLACK, size)
        tw = ImageDraw.Draw(im).textlength(text, font=f)
        w, h = int(tw + 48), int(size * 1.95)
        if box_right - avoid_left >= w * 0.97 + 10:
            break
    else:
        return False
    tag = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    td = ImageDraw.Draw(tag)
    td.rounded_rectangle((0, 0, w - 1, h - 1), radius=14, fill="#FFFFFF", outline="#111111", width=4)
    td.text((w / 2, h / 2 + 1), text, font=f, fill="#E8002D", anchor="mm")
    tag = tag.rotate(6, expand=True, resample=Image.BICUBIC)
    im.paste(tag, (int(box_right - tag.width), int(y_center - tag.height / 2)), tag)
    return True


def render(d, path, show_highlight=True):
    """1080x1920. 인스타 버튼·캡션에 가리지 않게 y 240~1600 안에만 그린다."""
    im = Image.new("RGB", (W, H), BG)
    dr = ImageDraw.Draw(im)

    def t(x, y, s, f, c, a="lm"):
        dr.text((x, y), s, font=f, fill=c, anchor=a)

    t(L, 262, "DAILY JJIP", M.font(M.SANS_B, 32), WHITE)
    t(R, 262, M.HANDLE, M.font(M.SANS_B, 32), YELLOW, "rm")
    t(L, 362, d["title1"], fit(dr, d["title1"], BLACK, 80, R - L), WHITE)
    f2 = fit(dr, d["title2"], BLACK, 98, R - L - 30)
    dr.rectangle((L - 10, 418, L + dr.textlength(d["title2"], font=f2) + 28, 532), fill=YELLOW)
    t(L + 8, 473, d["title2"], f2, BG)
    t(L, 584, d["sub"], fit(dr, d["sub"], M.SANS_B, 34, R - L), "#DDDDDD")
    if d.get("pin"):  # 원고의 '찝 포인트' 한 마디(12자 안팎) — 제목 오른쪽 빈자리에
        f1 = fit(dr, d["title1"], BLACK, 80, R - L)
        (sticker(im, d["pin"], R + 10, 475, L + dr.textlength(d["title2"], font=f2) + 40)
         or sticker(im, d["pin"], R + 10, 362, L + dr.textlength(d["title1"], font=f1) + 30))
        dr = ImageDraw.Draw(im)

    rows, cols, n = d["rows"], d["columns"], len(d["columns"])
    y0, head, bottom = 628, 62, 1412
    rh = min(104, (bottom - y0 - head) / len(rows))
    # 칸 위치: 첫 칸 왼쪽 정렬, 나머지 오른쪽 정렬. 폭은 실제 글자 길이에 맞춰 나눔
    xs = [L + 28, R - 28] if n == 2 else [L + 28, 700, R - 28]
    ws = [560, 330] if n == 2 else [330, 300, 280]
    dr.rectangle((L, y0, R, y0 + head), fill="#2B2B2B")
    for i, c in enumerate(cols):
        t(xs[i], y0 + head / 2, c, fit(dr, c, M.SANS_B, 32, ws[i]), "#CFCFCF", "lm" if i == 0 else "rm")

    def col_font(i, size, face):  # 같은 칸은 모든 줄이 같은 크기
        s = min(fit(dr, str(r[i]), face, size, ws[i]).size for r in rows)
        return M.font(face, s)

    big = 46 if rh >= 76 else 40
    fonts = [col_font(0, big - 4, M.SANS_B), col_font(1, big, BLACK)]
    if n == 3:
        fonts.append(col_font(2, big - 6, M.SANS_B))
    y, hl = y0 + head, d.get("highlight", -1) if show_highlight else -1
    for k, r in enumerate(rows):
        on = k == hl
        if on:
            dr.rectangle((L, y, R, y + rh), fill=YELLOW)
        for i, c in enumerate(r):
            color = BG if on else YELLOW if i == 1 else WHITE
            t(xs[i], y + rh / 2, str(c), fonts[i], color, "lm" if i == 0 else "rm")
        y += rh
        dr.line((L, y, R, y), fill="#3A3A3A", width=2)
    t(L, y + 48, d["note"], fit(dr, d["note"], M.SANS_B, 34, R - L), WHITE)
    src = "출처: " + d["source"]
    t(L, y + 98, src, fit(dr, src, M.SANS_R, 27, R - L), GRAY)
    im.save(path, quality=95)


# ---------- 피드 게시물(4:5) + 광고 장표 ----------
FEED_BOX = (0, 200, 1080, 1550)  # 표 영역(y 240~1530)을 1080x1350(인스타 피드 4:5)으로 자름
ADS = "ads.json"  # 대표가 넣는 광고 목록(쿠팡 파트너스 등). 비어 있으면 광고 장표 없이 표 1장만 게시
AD_NOTICE = "이 게시물은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."


def feed_image(png, out):
    Image.open(png).convert("RGB").crop(FEED_BOX).save(out, quality=95)


MIX = os.getenv("ONEPAGE_MIX", "mix")  # mix: 하루 사진 게시물 1 + 릴스 1 (대표 12/28) / feed: 게시물만 / reel: 릴스만


def post_kind():
    """오늘(한국시간) 이미 올린 종류를 보고 이번 회차 종류를 정함. mix면 게시물 먼저, 다음은 릴스"""
    if MIX in ("feed", "reel"):
        return MIX
    kst = lambda s: datetime.datetime.strptime(s, "%Y%m%d_%H%M") + datetime.timedelta(hours=9)
    today = (datetime.datetime.utcnow() + datetime.timedelta(hours=9)).date()
    rh = json.load(open(HIST, encoding="utf-8")) if os.path.exists(HIST) else []
    done = [x.get("kind", "reel") for x in rh if x.get("format") == "onepage" and kst(x["date"]).date() == today]
    return "reel" if "feed" in done else "feed"


def pick_ad(d):
    """원고에 ad가 있으면 그것, 없으면 ads.json에서 주제 키워드가 겹치는 것 → 없으면 순서대로 돌려 씀"""
    if d.get("ad"):
        return d["ad"]
    try:
        ads = [a for a in json.load(open(ADS, encoding="utf-8")).get("ads", []) if a.get("link") and a.get("title")]
    except Exception:
        return None
    if not ads:
        return None
    words = set(str(d.get("topic_key", "")).split())
    hit = [a for a in ads if words & set(a.get("keywords", []))]
    n = len(json.load(open(HIST, encoding="utf-8"))) if os.path.exists(HIST) else 0
    return (hit or ads)[n % len(hit or ads)]


def render_ad(ad, path):
    """광고 장표(1080x1350). 광고임을 맨 위에 크게 표시(표시광고법·공정위 추천보증 심사지침)"""
    w, h = 1080, 1350
    im = Image.new("RGB", (w, h), BG)
    dr = ImageDraw.Draw(im)
    t = lambda x, y, s, f, c, a="lm": dr.text((x, y), s, font=f, fill=c, anchor=a)
    tag = ad.get("label") or "광고 · 쿠팡 파트너스"
    f = M.font(M.SANS_B, 34)
    dr.rectangle((L - 10, 70, L + dr.textlength(tag, font=f) + 30, 130), fill=YELLOW)
    t(L + 10, 100, tag, f, BG)
    t(R, 100, M.HANDLE, M.font(M.SANS_B, 30), YELLOW, "rm")
    if ad.get("image") and os.path.exists(ad["image"]):  # 쿠팡이 제공하는 상품 이미지만(대표가 넣은 파일)
        p = Image.open(ad["image"]).convert("RGB")
        p.thumbnail((R - L, 640))
        im.paste(p, ((w - p.width) // 2, 170 + (640 - p.height) // 2))
        y = 860
    else:
        y = 520
    t(L, y, ad["title"], fit(dr, ad["title"], BLACK, 72, R - L), WHITE)
    if ad.get("desc"):
        t(L, y + 90, ad["desc"], fit(dr, ad["desc"], M.SANS_B, 40, R - L), "#DDDDDD")
    btn = "프로필 링크에서 보기"
    fb = M.font(BLACK, 48)
    dr.rectangle((L, y + 160, L + dr.textlength(btn, font=fb) + 60, y + 260), fill=YELLOW)
    t(L + 30, y + 210, btn, fb, BG)
    notice = ad.get("notice") or AD_NOTICE
    t(L, h - 70, notice, fit(dr, notice, M.SANS_R, 26, R - L), GRAY)
    im.save(path, quality=95)


def update_links(ad, d):
    """프로필 링크용 페이지(links/index.html): 최근 광고 링크를 쌓아 둠. 대표가 프로필 링크를 이 주소로 한 번만 설정"""
    os.makedirs("links", exist_ok=True)
    p = "links/ads_log.json"
    log = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []
    log = [x for x in log if x["link"] != ad["link"]]
    log.insert(0, {"title": ad["title"], "link": ad["link"], "post": d["headline"], "label": ad.get("label") or "광고 · 쿠팡 파트너스"})
    log = log[:20]
    json.dump(log, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    import html
    items = "\n".join(f'<a class="b" href="{html.escape(x["link"])}" rel="sponsored nofollow">'
                      f'<small>{html.escape(x["label"])}</small><b>{html.escape(x["title"])}</b>'
                      f'<span>{html.escape(x["post"])}</span></a>' for x in log)
    open("links/index.html", "w", encoding="utf-8").write(f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>데일리찝 링크</title>
<style>body{{background:#111;color:#fff;font-family:sans-serif;max-width:560px;margin:0 auto;padding:24px}}
h1{{color:#FFE000;font-size:22px}}.b{{display:block;background:#222;border-radius:10px;padding:14px;margin:10px 0;color:#fff;text-decoration:none}}
.b small{{color:#FFE000;display:block}}.b span{{color:#aaa;font-size:13px}}p{{color:#888;font-size:12px}}</style></head>
<body><h1>@daily.jjip 게시물 속 링크</h1>{items}<p>{AD_NOTICE}</p></body></html>""")


def make_video(png, out, d=None):
    """6초: 처음 1.2초는 강조 없이 → 강조 줄이 켜지고 화면이 천천히 다가감(정지 화면보다 끝까지 보게)"""
    first = png
    if d is not None and d.get("highlight", -1) >= 0:
        first = png.replace(".jpg", "_a.jpg")
        render(d, first, show_highlight=False)
    zoom = ("zoompan=z='min(1+0.0005*on,1.06)':d=1:x='iw/2-(iw/zoom/2)':y='(ih*0.42)-(ih/zoom*0.42)'"
            ":s=1080x1920:fps=30")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-loop", "1", "-t", "1.2", "-i", first, "-loop", "1", "-t", str(SEC - 1.2), "-i", png,
                    "-f", "lavfi", "-t", str(SEC), "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                    "-filter_complex", f"[0:v][1:v]concat=n=2:v=1[c];[c]fps=30,{zoom},format=yuv420p[v]",
                    "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                    "-c:a", "aac", "-shortest", "-movflags", "+faststart", out], check=True)
    if first != png and os.path.exists(first):
        os.remove(first)


# ---------- 성과 학습 ----------
def performance():
    """최근 통계에서 정리표 릴스의 잘 된 것·안 된 것 (다음 주제 선정에 반영)"""
    files = sorted(glob.glob("stats/2*.json"))
    if not files or not os.path.exists(HIST):
        return ""
    media = {m["id"]: m for m in json.load(open(files[-1], encoding="utf-8"))["media"]}
    rows = [(media[h["reel_id"]].get("views") or 0, media[h["reel_id"]].get("saved") or 0,
             media[h["reel_id"]].get("shares") or 0, h["headline"])
            for h in json.load(open(HIST, encoding="utf-8"))
            if h.get("format") == "onepage" and h.get("reel_id") in media]
    if len(rows) < 6:
        return ""
    rows.sort(reverse=True)
    line = lambda r: f"- 조회 {r[0]}, 저장 {r[1]}, 공유 {r[2]}: {r[3]}"
    return ("\n우리 계정 실제 성과. 잘 된 쪽의 소재와 제목 방식을 더 쓰고, 안 된 쪽은 피하세요.\n[잘 됨]\n"
            + "\n".join(map(line, rows[:5])) + "\n[안 됨]\n" + "\n".join(map(line, rows[-4:])) + "\n")


# ---------- 요즘 유행 ----------
def trends():
    """한국 급상승 검색어와 관련 기사 제목(무료 RSS). 못 받으면 빈 값으로 진행"""
    try:
        r = M.requests.get("https://trends.google.com/trending/rss?geo=KR", timeout=20)
        r.raise_for_status()
        out = []
        for e in M.feedparser.parse(r.content).entries[:20]:
            out.append(f"- {e.title} ({e.get('ht_approx_traffic', '')}) {e.get('ht_news_item_title', '')[:60]}")
        return "\n".join(out)
    except Exception as e:
        print("급상승 검색어 못 받음:", e)
        return ""


def clean_tags(tags):
    """# 하나로 통일, 공백·특수문자 제거, 중복 제거, 최대 5개"""
    out = []
    for t in tags:
        t = "#" + "".join(ch for ch in str(t) if ch.isalnum() or ch == "_")
        if len(t) > 1 and t not in out:
            out.append(t)
    return out[:5]


# ---------- 취재 ----------
def ask(client, model, prompt, searches, purpose, key):
    messages = [{"role": "user", "content": prompt}]
    tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": searches}]
    for _ in range(4):
        msg = client.messages.create(model=model, max_tokens=8000, tools=tools, messages=messages)
        M.log_cost(msg, purpose)
        messages.append({"role": "assistant", "content": msg.content})
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        dec, found = json.JSONDecoder(), None
        for i, ch in enumerate(text):
            if ch == "{":
                try:
                    o, _ = dec.raw_decode(text[i:])
                    if isinstance(o, dict) and key in o:
                        found = o
                except ValueError:
                    pass
        if found:
            return found
        if msg.stop_reason != "pause_turn":
            messages.append({"role": "user", "content": "확인한 내용으로 요청한 JSON만 출력하세요."})
    raise ValueError("JSON을 받지 못했습니다")


def plan_prompt(avoid, extra=""):
    today = (datetime.datetime.utcnow() + datetime.timedelta(hours=9)).strftime("%Y-%m-%d (%a)")
    news = "\n".join("- " + x["title"] for x in M.fetch_news()[:45])
    return f"""오늘은 {today}. 인스타 @daily.jjip 의 '한 장 정리표' 4초 릴스 1개를 기획하세요.
표 한 장에 정보가 빽빽해서 보는 사람이 멈춰 읽고, 저장하고, 친구에게 보내는 콘텐츠입니다.

주제 고르기
- 한국 직장인·자취생·부모가 "내 얘기네" 하고 자기 줄을 찾아보게 되는 돈·생활 정보. 월급·세금·보험·지원금·청약·대출·물가·요금·연휴·환급·기한·생활 꿀팁 비교.
- 요즘 유행 반영: 아래 급상승 검색어와 헤드라인, 지금 계절·이벤트 중 돈·생활 표로 바꿀 수 있는 것을 먼저 검토하세요.
  화제가 정치·사고·연예인 사생활이면 쓰지 말고, 억지로 끼워 맞추지 마세요. 마땅한 게 없으면 검색 수요가 꾸준한 주제로.
- 지금 볼 이유가 있어야 함: 곧 바뀌는 제도, 이번 달 마감, 제철, 오늘 화제의 숫자.
- 남들이 놓친 한 지점을 찝을 것(예: 14시간과 15시간의 주급 차이). 단순 뉴스 요약 금지.
- 금지: 정치·선거·집회, 사망·참사, 의학적 효능 주장, 종목 추천·수익 예측, 특정 브랜드 홍보나 근거 없는 등급 매기기, 혐오.
- 다른 계정 게시물의 문구나 표를 베끼지 말 것.
지금 급상승 검색어:
{trends() or '(못 받음)'}
오늘 헤드라인(참고용):
{news}

최근 다룬 주제(같은 소재 금지):
{avoid or '(없음)'}
{performance()}{extra}
사실 확인
- 웹 검색으로 표의 모든 숫자를 확인. 정부·공공기관·법령 등 1차 출처 우선. 확인 안 된 줄은 빼기.
- 아직 확정이 아닌 것은 표에 '예정'이나 '정부안'이라고 적기. 계산한 값은 조건을 note에 적기.

JSON만 출력:
{{"headline": "주제 한 줄(내부 기록용)", "topic_key": "핵심어 3~4개", "category": "MONEY 또는 LIFE",
 "title1": "제목 윗줄 14자 이내", "title2": "강조되는 아랫줄 11자 이내(결론이나 궁금증)", "sub": "한 줄 설명 38자 이내",
 "columns": ["칸 제목 2~3개"], "rows": [["칸 수에 맞춘 값"], "5~10줄. 3칸이면 칸마다 13자, 2칸이면 첫 칸 28자·둘째 칸 16자 이내"],
 "highlight": 가장 많은 사람에게 해당하는 줄 번호(0부터, 없으면 -1),
 "note": "계산 조건이나 꼭 알아야 할 예외 38자 이내", "source": "기관명과 날짜 44자 이내",
 "source_urls": ["확인한 주소 1~4개"],
 "pin": "제목 옆 손글씨 스티커 한 마디 12자 이내(가장 놀라운 지점·함정·대상, 예: '종각역 패스', '64년생 내년!')",
 "caption": "친구가 단톡에 알려 주듯 쓰기. 첫 줄은 '누가 지금 뭘 해야/알아야 하는지' 한 줄 훅(손해·마감·내 위치). 짧은 줄과 빈 줄로 끊고, 표에 없는 함정이나 헷갈리는 포인트 1개를 꼭 찝기. 말투는 '~요/~예요' 구어, 문장 길이를 섞고 매번 같은 구조·같은 끝맺음 금지. '~하는 편이 좋습니다', '다만', 줄표(—), '정리해 드립니다', '알아보겠습니다' 같은 AI 말투 금지. 이모지는 없거나 1개. 끝은 보낼 사람을 구체적으로(가족 단톡, 알바하는 친구 등). 숫자는 표와 똑같이",
 "hashtags": ["#태그 5개: 주제 핵심어 2개, 해당되는 사람 1개(예: #직장인), 분야 1개(예: #재테크), 시기나 화제 1개. 내용과 무관한 인기 태그 금지"]}}"""


def fact_check(client, d):
    body = {k: d.get(k) for k in ("title1", "title2", "sub", "columns", "rows", "note", "source", "source_urls", "caption")}
    return ask(client, M.REVIEW_MODEL, f"""게시 전 사실 확인 담당입니다. 작성자를 믿지 말고 웹 검색으로 직접 확인하세요.
오늘: {(datetime.datetime.utcnow() + datetime.timedelta(hours=9)).strftime('%Y-%m-%d')}
{json.dumps(body, ensure_ascii=False)}

확인: 표의 숫자·날짜·대상이 맞는가 / 계산이 맞는가 / 확정과 예정을 구분했는가 / 제목이 표 내용과 맞는가 / 정치·참사·효능 주장·종목 추천이 아닌가.
맞다고 확인하지 못한 숫자가 하나라도 있으면 ok는 false. 문체나 취향은 지적하지 말 것.
JSON만: {{"ok": true, "banned_topic": false, "issues": ["틀린 곳과 올바른 값, 근거 주소"]}}""", 5, "onepage_check", "ok")


def look_check(client, png):
    im = Image.open(png).convert("RGB"); im.thumbnail((720, 1280))
    import io
    b = io.BytesIO(); im.save(b, "JPEG", quality=85)
    msg = client.messages.create(model=M.REVIEW_MODEL, max_tokens=4000, messages=[{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(b.getvalue()).decode()}},
        {"type": "text", "text": '글자가 겹치거나 화면 밖으로 잘렸거나 네모로 깨진 곳이 있는지만 보세요. JSON만: {"ok": true, "issues": []}'}]}])
    M.log_cost(msg, "onepage_look")
    s = "".join(x.text for x in msg.content if getattr(x, "type", "") == "text")
    return json.loads(s[s.index("{"): s.rindex("}") + 1])


def make():
    if os.path.exists(PENDING):
        os.remove(PENDING)
    # GitHub 예약 실행은 몇 시간씩 밀려 한꺼번에 몰릴 수 있음 → 직전 게시 후 MIN_GAP_MIN분 안이면 이번 회차는 건너뜀
    # 12/25: GitHub 지연으로 01:54·04:31(한국시간)에 올라간 릴스 조회가 21·76회로 낮음 → 새벽에는 게시하지 않음
    qa, qb = (int(x) for x in os.getenv("QUIET_HOURS_KST", "0-6").split("-"))
    kst_hour = (datetime.datetime.utcnow() + datetime.timedelta(hours=9)).hour
    if qa <= kst_hour <= qb:
        print(f"한국시간 {kst_hour}시는 새벽 휴식 시간({qa}~{qb}시) → 이번 회차 건너뜀")
        return
    gap = int(os.getenv("MIN_GAP_MIN", "150"))
    rh = json.load(open(HIST, encoding="utf-8")) if os.path.exists(HIST) else []
    last = max((x["date"] for x in rh if x.get("format") == "onepage"), default=None)
    if last and datetime.datetime.utcnow() - datetime.datetime.strptime(last, "%Y%m%d_%H%M") < datetime.timedelta(minutes=gap):
        print(f"직전 게시({last} UTC) 후 {gap}분이 안 됨 → 이번 회차 건너뜀")
        return
    if not M.guard_ok("onepage"):
        return
    client = None
    if PAID:
        from anthropic import Anthropic
        client = Anthropic()
    recents = M.recent_topics(hours=24 * 14)
    avoid = "\n".join(f"- [{t.get('topic_key') or '-'}] {t['headline']}" for t in recents[-80:])
    # 원고(onepage_queue/*.json)는 Claude 예약 작업이 취재·재확인까지 끝내고 넣어 둔다 → API 비용 0원
    d, extra = None, ""
    today = (datetime.datetime.utcnow() + datetime.timedelta(hours=9)).strftime("%Y%m%d")
    for path in sorted(glob.glob("onepage_queue/*.json")):
        c = json.load(open(path, encoding="utf-8"))
        os.remove(path)
        if c.get("use_by") and c["use_by"] < today:
            print("기한 지난 원고 버림:", c.get("headline"))
        elif check_spec(c):
            M.health_event("review_reject", f"onepage 원고 형식 {check_spec(c)}")
        else:
            d = c
            break
    if d is None and not PAID:
        M.health_event("queue_empty", "onepage 원고 없음 → 게시 건너뜀")
        return
    for attempt in range(0 if d else 3):
        c = ask(client, M.MODEL, plan_prompt(avoid, extra), 4, "onepage", "headline")
        bad = check_spec(c)
        dup = None if bad else M.is_duplicate({"topic_key": c["topic_key"], "headline": c["headline"]}, recents)
        if dup:
            bad = [f"최근 주제와 겹침: {dup['headline']}. 다른 소재로"]
        if not bad:
            v = fact_check(client, c)
            if v.get("banned_topic"):
                bad = ["금지 주제. 다른 소재로"]
            elif not v.get("ok"):
                bad = v.get("issues") or ["숫자 확인 실패"]
        if not bad:
            d = c
            break
        print("다시 작성:", bad)
        extra = ("\n방금 쓴 초안이 반려됐습니다. 지적을 고치거나, 확인이 안 되면 다른 주제로 쓰세요.\n초안: "
                 + json.dumps(c, ensure_ascii=False)[:2500] + "\n지적: " + json.dumps(bad, ensure_ascii=False)[:1200] + "\n")
    if d is None:
        M.health_event("review_reject", f"onepage {extra[-250:]}")
        print("검수 불합격 → 이번 회차 게시 안 함")
        return
    stamp = datetime.datetime.utcnow().strftime("%Y%m%d_%H%M")
    d["stamp"], d["format"] = stamp, "onepage"
    out = os.path.join("reels", stamp)
    os.makedirs(out, exist_ok=True)
    img = os.path.join(out, "01.jpg")
    render(d, img)
    M.record_topic(d, "onepage")
    v = look_check(client, img) if PAID else {"ok": True}  # 무료 모드는 원고를 넣을 때 그림을 확인함
    json.dump(d, open(os.path.join(out, "data.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if not v.get("ok"):
        M.health_event("review_reject", f"onepage 화면 {v.get('issues')}")
        return
    make_video(img, os.path.join(out, "reel.mp4"), d)
    feed_image(img, os.path.join(out, "feed.jpg"))
    d["post_kind"] = post_kind()
    ad = pick_ad(d) if d["post_kind"] == "feed" else None  # 광고 장표는 사진 게시물에만(릴스엔 붙일 수 없음)
    json.dump(d, open(os.path.join(out, "data.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if ad:
        render_ad(ad, os.path.join(out, "ad.jpg"))
        update_links(ad, d)
        d["ad_used"] = ad
        json.dump(d, open(os.path.join(out, "data.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    rh = json.load(open(HIST, encoding="utf-8")) if os.path.exists(HIST) else []
    rh.append({"date": stamp, "format": "onepage", "kind": d["post_kind"], "headline": d["headline"], "topic_key": d["topic_key"]})
    json.dump(rh, open(HIST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump({"stamp": stamp}, open(PENDING, "w"))
    print("완성:", d["headline"])


def caption(d):
    ad = d.get("ad_used")
    head = f"[광고] {ad.get('notice') or AD_NOTICE}\n\n" if ad else ""  # 광고 표시는 캡션 첫 줄(더보기 전에 보이게)
    tail = f"\n\n🛒 {ad['title']}: 프로필 링크에서 보기" if ad else ""
    return (f"{head}{d['caption'].strip()}{tail}\n\n(출처 {d['source']})"
            f"\n\n{' '.join(clean_tags(d['hashtags']))}")


def ig_publish_image(url, cap):
    """사진 1장 피드 게시물"""
    base = f"https://graph.instagram.com/v21.0/{M.IG_USER_ID or 'me'}"
    r = M.create_container(base, {"image_url": url, "caption": cap, "access_token": M.IG_TOKEN})
    if "id" not in r:
        raise RuntimeError(f"사진 게시물 생성 실패: {r}")
    M.time.sleep(15)
    r2 = M.requests.post(f"{base}/media_publish", data={"creation_id": r["id"], "access_token": M.IG_TOKEN}).json()
    if "id" not in r2:
        raise RuntimeError(f"사진 게시 실패: {r2}")
    return r2["id"]


def publish():
    stamp = json.load(open(PENDING))["stamp"]
    d = json.load(open(f"reels/{stamp}/data.json", encoding="utf-8"))
    base = M.IMAGE_BASE_URL.rsplit("/posts", 1)[0] + f"/reels/{stamp}"
    os.remove(PENDING)  # 성공·실패와 무관하게 비움 → 오래된 게시물이 나중에 올라가지 않음
    if M.DRY_RUN:
        print("DRY_RUN → 게시 생략")
        return
    try:
        if d.get("post_kind", "reel") == "reel":
            rid = None
            if M.FB_TOKEN:
                try:
                    rid, _ = M.ig_publish_reel_music(f"{base}/reel.mp4", caption(d), f"{base}/01.jpg")
                except Exception as e:
                    M.health_event("music_fail", e)
            rid = rid or M.ig_publish_reel(f"{base}/reel.mp4", caption(d), f"{base}/01.jpg")
        elif d.get("ad_used"):  # 표 → 맨 뒤 광고 장표, 넘겨보기 게시물
            rid = M.ig_publish([f"{base}/feed.jpg", f"{base}/ad.jpg"], caption(d))
        else:
            rid = ig_publish_image(f"{base}/feed.jpg", caption(d))
    except Exception as e:
        h = M.health_event("publish_fail", f"onepage {e}")
        cut = (datetime.datetime.utcnow() - datetime.timedelta(hours=24)).isoformat()
        n = sum(x["kind"] == "publish_fail" and x["at"] >= cut for x in h["events"])
        if n >= 2:
            h["paused_until"] = (datetime.datetime.utcnow() + datetime.timedelta(hours=24)).isoformat(timespec="seconds")
            h["pause_reason"] = f"24시간 내 게시 실패 {n}회: {str(e)[:120]}"
            json.dump(h, open(M.HEALTH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        raise
    rh = json.load(open(HIST, encoding="utf-8"))
    for x in rh:
        if x.get("date") == stamp:
            x["reel_id"] = rid
    json.dump(rh, open(HIST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("게시 완료:", rid)


if __name__ == "__main__":
    try:
        if sys.argv[1] == "render":
            spec = json.load(open(sys.argv[2], encoding="utf-8"))
            assert not check_spec(spec), check_spec(spec)
            os.makedirs(sys.argv[3], exist_ok=True)
            render(spec, os.path.join(sys.argv[3], "01.jpg"))
            make_video(os.path.join(sys.argv[3], "01.jpg"), os.path.join(sys.argv[3], "reel.mp4"), spec)
            feed_image(os.path.join(sys.argv[3], "01.jpg"), os.path.join(sys.argv[3], "feed.jpg"))
            ad = pick_ad(spec)
            if ad:
                render_ad(ad, os.path.join(sys.argv[3], "ad.jpg"))
        else:
            {"make": make, "publish": publish}[sys.argv[1]]()
    except Exception:
        open("last_error.txt", "w", encoding="utf-8").write(M.ig_token.scrub(traceback.format_exc()))
        raise
