"""경조사 비서 규칙 — LLM 없이 같은 입력이면 언제나 같은 결과.

단위는 만 원. 규칙 값과 문구는 rules.json · templates.json 에 있다.
장부(ledger)는 서버에 저장하지 않는다. 부르는 쪽(Agent)이 대화에 들고 있다가 인자로 넘긴다.
장부 한 줄 = {"이름", "날짜"(YYYY-MM-DD), "행사", "방향"("받음"|"보냄"), "금액"(만 원)}
"""
import datetime as dt
import json
import re
from pathlib import Path
from urllib.parse import urlencode

HERE = Path(__file__).parent
R = json.loads((HERE / "rules.json").read_text(encoding="utf-8"))
T = json.loads((HERE / "templates.json").read_text(encoding="utf-8"))
STEPS = R["steps"]
FMT = R["reason_format"]
RELATIONS = list(R["relations"].keys())  # 지인, 직장_일, 직장_친함, 친구, 가족
EVENTS = ["결혼", "부고", "돌", "개업"]
KST = dt.timezone(dt.timedelta(hours=9))


# ---------- 금액 ----------
def round_up(amount):
    return next((s for s in STEPS if s >= amount), STEPS[-1])


def step_down(amount):
    i = STEPS.index(amount)
    return STEPS[max(i - 1, 0)]


def latest_received(ledger, name):
    rows = [r for r in ledger or [] if r.get("이름") == name and r.get("방향", "받음") == "받음"]
    return max(rows, key=lambda r: r.get("날짜", "")) if rows else None


def suggest(ledger, name, relation, event, attending):
    """(금액 | [받은 만큼, 요즘 기준] | None, 이유)."""
    if relation not in R["relations"]:
        raise ValueError(f"관계는 {RELATIONS} 중 하나여야 해요: {relation}")
    rel = R["relations"][relation]
    rec = latest_received(ledger, name)
    default = rel["default"]
    absent_txt = "" if attending else FMT["absent_suffix"]
    now = None
    if default is not None:
        now = default if attending else step_down(default)
    if rec:
        amount = round_up(rec["금액"])
        if now is not None and now > amount:
            reason = FMT["record_both"].format(
                연도=rec["날짜"][:4], 받은행사=rec["행사"], 받은금액=rec["금액"], 제안=amount,
                관계label=rel["label"], 기본값=default, 유대문구="", 불참문구=absent_txt, 요즘=now)
            amount = [amount, now]
        else:
            ref = FMT["record_ref_plain"].format(기본값=default if default is not None else "없음")
            reason = FMT["record"].format(연도=rec["날짜"][:4], 받은행사=rec["행사"], 받은금액=rec["금액"],
                                          제안=amount, 참고=ref)
    elif default is None:
        return None, FMT["family"]
    else:
        amount = now
        reason = FMT["default"].format(관계label=rel["label"], 기본값=default, 유대문구="", 불참문구=absent_txt)
    if event in ("돌", "개업"):
        reason += " · 돌·개업은 참고 기준 없음, 조정 가능"
    return amount, reason


# ---------- 장부 읽기 (사진 글자·메모·엑셀 붙여 넣기) ----------
LINE = re.compile(r"^\s*(?:\d+[.)]\s*)?([가-힣A-Za-z]{2,10})\s*[/:,\-·]?\s*([\d,]+)\s*(만\s*원?|만|원)?\s*$")


def _to_manwon(num, unit):
    n = int(num.replace(",", ""))
    if unit and unit.startswith("만"):
        return n
    if n >= 1000:
        return n // 10000
    return n  # 숫자만 있으면 만 원(메모 관례)


def parse_ledger(text, 날짜, 행사, 방향="받음"):
    rows, skipped = [], []
    for raw in (text or "").splitlines():
        for part in [p for p in re.split(r"\s/\s", raw) if p.strip()]:
            m = LINE.match(part)
            if not m:
                skipped.append(part.strip())
                continue
            name, num, unit = m.groups()
            rows.append({"이름": name, "날짜": 날짜, "행사": 행사, "방향": 방향, "금액": _to_manwon(num, unit)})
    return rows, skipped


def merge_ledger(ledger, rows):
    """같은 (이름, 날짜, 행사, 방향) 은 다시 넣지 않는다. (합친 장부, 새로 넣은 줄, 이미 있던 줄)"""
    out = list(ledger or [])
    seen = {(r["이름"], r["날짜"], r["행사"], r.get("방향", "받음")) for r in out}
    added, dup = [], []
    for r in rows:
        k = (r["이름"], r["날짜"], r["행사"], r.get("방향", "받음"))
        (dup if k in seen else added).append(r)
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out, added, dup


def ledger_line(ledger):
    """대화에 남길 '장부:' 한 줄. 모델이 다시 쓰지 않도록 서버가 글자를 정한다 (금액 = 만 원 숫자)."""
    items = [f"{r['이름']} {r['날짜']} {r['행사']} {r.get('방향', '받음')} {r['금액']}" for r in (ledger or [])]
    return "장부: " + ", ".join(items)


def ledger_reply(merged, added, dup, skipped):
    """add_to_ledger 결과를 사용자에게 보여 줄 정해진 글자. 같은 입력이면 같은 글자."""
    lines = [f"{len(added)}줄 넣었어요"]
    if skipped:
        lines.append("못 읽은 줄: " + ", ".join(skipped))
    if dup:
        lines.append(f"이미 장부에 있던 줄: {len(dup)}줄 (다시 넣지 않음)")
    lines += ["", ledger_line(merged)]
    return "\n".join(lines)


# ---------- 장소 ----------
def venue_context(text):
    """장소 이름이나 지도 업종 글자 → ('hotel'|'hall'|'unknown', 한 줄)"""
    v = R["venue"]
    if not text:
        return "unknown", ""
    if any(k in text for k in v["hotel_keywords"]):
        return "hotel", v["hotel_line"]
    if any(k in text for k in v["hall_keywords"]):
        return "hall", v["hall_line"]
    return "unknown", ""


# ---------- 조문 ----------
def _floor10(t):
    return t - dt.timedelta(minutes=t.minute % 10, seconds=t.second, microseconds=t.microsecond)


def funeral_plan(now, 발인, travel_min=0):
    f = R["funeral"]
    lead = travel_min + (f["buffer_min"] if travel_min else 0)
    visit = dt.datetime.combine(발인.date() - dt.timedelta(days=1), dt.time(f["visit_hour"]))
    if visit - dt.timedelta(minutes=lead) < now:
        visit = _floor10(now + dt.timedelta(minutes=lead + 9))
        if visit >= 발인:
            return None
    depart = _floor10(visit - dt.timedelta(minutes=lead)) if travel_min else None
    return {"조문": visit, "출발": depart, "복장": f["dress"]}


# ---------- 사칭 링크 ----------
URL = re.compile(r"(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})(?:/\S*)?", re.I)


def link_check(message):
    c = R["link_check"]
    domains = [d.lower() for d in URL.findall(message or "") if not re.fullmatch(r"[\d.]+", d)]
    if not domains:
        return "none", ""
    for d in domains:
        if d in c["shorteners"] or not any(d == k or d.endswith("." + k) for k in c["known_domains"]):
            return "warn", c["warn_line"]
    return "ok", c["ok_line"]


# ---------- 마음 전하실 곳 (계좌) ----------
def accounts(message):
    """문자 속 '은행 번호 (예금주)' → ['국민 123-45-678901 김민수', ...]. 같은 줄은 한 번만."""
    banks = "|".join(sorted(map(re.escape, R["account"]["banks"]), key=len, reverse=True))
    pat = re.compile(rf"({banks})(?:은행|뱅크)?\s*:?\s*(\d[\d\- ]{{7,}}\d)\s*(?:\(?\s*(?:예금주|상주)?\s*:?\s*([가-힣]{{2,4}})\s*\)?)?")
    out = []
    for bank, num, holder in pat.findall(message or ""):
        num = re.sub(r"\s+", "", num)
        line = " ".join(x for x in [bank, num, holder] if x)
        if line not in out:
            out.append(line)
    return out


# ---------- 일정 링크 ----------
def calendar_link(title, start, minutes, location="", details=""):
    """구글 캘린더 '일정 만들기' 화면 링크. 저장은 사람이 누른다."""
    c = R["calendar"]
    end = start + dt.timedelta(minutes=minutes)
    q = {"action": "TEMPLATE", "text": title, "dates": f"{start:%Y%m%dT%H%M%S}/{end:%Y%m%dT%H%M%S}", "ctz": c["tz"]}
    if location:
        q["location"] = location
    if details:
        q["details"] = details
    return c["base"] + "?" + urlencode(q)


# ---------- 관계를 모를 때 ----------
def relation_probe(ledger, name, event, attending):
    """관계 후보마다 금액을 계산. (정한 관계 | None, 질문 글자, 번호별 관계)"""
    u = R["relation_unknown"]
    groups = {}
    for rel in u["candidates"]:
        amount, _ = suggest(ledger, name, rel, event, attending)
        groups.setdefault(json.dumps(amount), []).append(rel)
    if len(groups) == 1:
        return u["candidates"][0], "", {}
    lines, choices = [u["question"].format(대상=name)], {}
    for i, (amt, rels) in enumerate(groups.items(), 1):
        a = json.loads(amt)
        a_txt = f"{a[0]}만 / {a[1]}만 원" if isinstance(a, list) else f"{a}만 원"
        lines.append(f"{i} {' · '.join(u['short'][r] for r in rels)} → {a_txt}")
        choices[str(i)] = rels[0]
    return None, "\n".join(lines), choices


# ---------- 남들은 ----------
def peer_line(행사, 관계, 참석):
    lines = R["peer"]["lines"]
    return lines.get(f"{행사}_{관계}_{'참석' if 참석 else '불참'}") or lines.get(f"{행사}_*_*", "")


# ---------- 문구 ----------
def messages(행사, 이름, 참석):
    suffix = "" if 참석 else " " + T["absent_suffix"][행사]
    return {k: v.format(이름=이름) + suffix for k, v in T["messages"][행사].items()}


def envelope(행사):
    return T["envelope"][행사]["front"][0]


def thanks_drafts(text, 날짜, 행사, 고인=""):
    rows, skipped = parse_ledger(text, 날짜, f"내 {행사}")
    tpl = R["thanks"][행사]
    return [{"이름": r["이름"], "문구": tpl.format(이름=r["이름"], 고인=고인)} for r in rows], rows, skipped


# ---------- 결정 카드 ----------
def make_card(행사, 대상, 관계, 참석, 문자="", 장부=None, 날짜시간="", 장소="", 발인="", 지금="", 이동분=0, 상세="", 행사시각=""):
    """규칙을 모두 돌려 결정 카드 글자를 만든다. 같은 입력이면 같은 카드."""
    if 행사 not in EVENTS:
        raise ValueError(f"행사는 {EVENTS} 중 하나여야 해요: {행사}")
    same_line = ""
    if not 관계 or 관계 == "모름":
        관계, question, choices = relation_probe(장부, 대상, 행사, 참석)
        if 관계 is None:
            return {"카드": question, "질문": True, "번호별_관계": choices, "금액": None, "이유": "", "링크": link_check(문자)[0],
                    "문구": {}, "일정_링크": "", "계좌": accounts(문자)}
        same_line = R["relation_unknown"]["same_line"]
    lines = []
    kind, warn = link_check(문자)
    if kind == "warn":
        lines.append(f"⚠️ {warn}")
    # 부고는 발인에서 거꾸로 계산한 조문 시각을 따로 보여 주므로 첫 줄에 날짜 글자를 넣지 않는다(모델이 '발인:' 을 붙이든 말든 같은 카드)
    head = " · ".join(x for x in [대상, 상세 or 행사, "" if 행사 == "부고" else 날짜시간, 장소] if x)
    lines.append(head)

    plan, start = None, None
    if 행사 == "부고" and 발인:
        now = dt.datetime.fromisoformat(지금) if 지금 else dt.datetime.now(KST).replace(tzinfo=None)
        plan = funeral_plan(now, dt.datetime.fromisoformat(발인), 이동분)
        if plan and 참석:
            start = plan["조문"]
        if plan is None:
            lines.append("발인 전에 조문하기 어려워요 — 조의금만 보내는 쪽을 추천해요")
        elif 참석:
            dep = f" (출발 {plan['출발']:%H:%M})" if plan["출발"] else ""
            lines.append(f"조문 추천 {plan['조문']:%m-%d %H:%M}{dep} · {plan['복장']}")

    amount, reason = suggest(장부, 대상, 관계, 행사, 참석)
    if isinstance(amount, list):
        lines.append(f"금액 {amount[0]}만 / {amount[1]}만 원 중 — {reason}")
        choices = [f"1 {amount[0]}만 원", f"2 {amount[1]}만 원"]
    elif amount is None:
        lines.append(reason)
        choices = ["금액을 숫자로 적어 주세요 (예: 30)"]
    else:
        lines.append(f"추천 {amount}만 원 — {reason}")
        choices = ["1 이대로", "2 금액만 바꾸기"]
    if same_line:
        lines[-1] += f" ({same_line})"
    accs = accounts(문자)
    if accs:
        lines.append(R["account"]["line"].format(계좌=" / ".join(accs)))
    choices.append("3 못 가요" if 참석 else "3 갈 수 있게 됐어요")

    if 행사 == "결혼":
        _, vline = venue_context(장소)
        if vline:
            lines.append(vline)
    peer = peer_line(행사, 관계, 참석)
    if peer:
        lines.append(f"참고: {peer}")
    lines.append(f"봉투 앞면 {envelope(행사)} · 문구 {len(T['messages'][행사])}개 준비됨")
    lines.append(" / ".join(choices))
    if start is None and 행사 != "부고" and 행사시각 and 참석:
        start = dt.datetime.fromisoformat(행사시각)
    cal = ""
    if start is not None:
        title = f"{'조문' if 행사 == '부고' else 행사} · {대상}{' ' + 상세 if 상세 else ''}"
        cal = calendar_link(title, start, R["calendar"]["minutes"][행사], 장소, f"봉투 앞면 {envelope(행사)}")
    return {
        "카드": "\n".join(lines),
        "질문": False,
        "관계": 관계,
        "금액": amount,
        "이유": reason,
        "링크": kind,
        "문구": messages(행사, 대상, 참석),
        "일정_링크": cal,
        "계좌": accs,
    }
