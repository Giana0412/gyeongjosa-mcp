"""경조사 비서 규칙 — LLM 없이 같은 입력이면 언제나 같은 결과.

단위는 만 원. 규칙 값과 문구는 rules.json · templates.json 에 있다.
장부(ledger)는 서버에 저장하지 않는다. 부르는 쪽(Agent)이 대화에 들고 있다가 인자로 넘긴다.
장부 한 줄 = {"이름", "날짜"(YYYY-MM-DD), "행사", "방향"("받음"|"보냄"), "금액"(만 원)}
"""
import datetime as dt
import json
import re
from pathlib import Path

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
def make_card(행사, 대상, 관계, 참석, 문자="", 장부=None, 날짜시간="", 장소="", 발인="", 지금="", 이동분=0, 상세=""):
    """규칙을 모두 돌려 결정 카드 글자를 만든다. 같은 입력이면 같은 카드."""
    if 행사 not in EVENTS:
        raise ValueError(f"행사는 {EVENTS} 중 하나여야 해요: {행사}")
    lines = []
    kind, warn = link_check(문자)
    if kind == "warn":
        lines.append(f"⚠️ {warn}")
    head = " · ".join(x for x in [대상, 상세 or 행사, 날짜시간, 장소] if x)
    lines.append(head)

    if 행사 == "부고" and 발인:
        now = dt.datetime.fromisoformat(지금) if 지금 else dt.datetime.now(KST).replace(tzinfo=None)
        plan = funeral_plan(now, dt.datetime.fromisoformat(발인), 이동분)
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
    return {
        "카드": "\n".join(lines),
        "금액": amount,
        "이유": reason,
        "링크": kind,
        "문구": messages(행사, 대상, 참석),
    }
