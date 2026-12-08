"""기획서 테스트 시나리오 3개 + 규칙 검사. 각 검사를 두 번 돌려 같은 결과인지도 본다.

    python -m pytest -q
"""
import datetime as dt

from gyeongjosa import rules

MEMO = "결혼식 받은 거\n이모 30 / 고모 30 / 김민수 10\n박서연 20만원\n3. 최우진 50,000원\n(글씨 번짐)"


def twice(fn):
    a, b = fn(), fn()
    assert a == b, "재실행 결과가 다름"
    return a


def ledger():
    rows, _ = rules.parse_ledger(MEMO, "2023-05-20", "내 결혼식")
    return rules.merge_ledger([], rows)[0]


def test_scenario1_memo_to_ledger_no_dup():
    rows, skipped = twice(lambda: rules.parse_ledger(MEMO, "2023-05-20", "내 결혼식"))
    assert [(r["이름"], r["금액"]) for r in rows] == [("이모", 30), ("고모", 30), ("김민수", 10), ("박서연", 20), ("최우진", 5)]
    assert skipped == ["결혼식 받은 거", "(글씨 번짐)"]
    merged, added, dup = rules.merge_ledger(ledger(), rows)
    assert len(merged) == 5 and added == [] and len(dup) == 5


def test_scenario2_funeral_card():
    card = twice(lambda: rules.make_card(
        "부고", "김민수", "친구", True,
        문자="[부고] 김민수 님 부친께서 별세하셨기에 알려드립니다. 빈소: 서울OO병원 장례식장 3호실, 발인: 12월 21일 오전 7시",
        장부=ledger(), 장소="서울OO병원 장례식장 3호실", 발인="2026-12-21T07:00", 지금="2026-12-16T10:00", 상세="부친상"))
    assert card["금액"] == 10
    assert card["링크"] == "none"
    lines = card["카드"].splitlines()
    assert lines[0] == "김민수 · 부친상 · 서울OO병원 장례식장 3호실"
    assert lines[1].startswith("조문 추천 12-20 19:00 · ")
    assert "2023년 내 결혼식에 10만 원 받음 → 10만 원" in lines[2]
    assert lines[-1] == "1 이대로 / 2 금액만 바꾸기 / 3 못 가요"


def test_scenario3_hotel_shortlink_absent():
    card = twice(lambda: rules.make_card(
        "결혼", "이지영", "직장_일", False,
        문자="저희 결혼합니다. 이지영 ♥ 박OO, 2027년 1월 9일(토) 낮 12시 30분, OO호텔 그랜드볼룸. 청첩장 보기 bit.ly/3xYz",
        날짜시간="2027년 1월 9일(토) 낮 12시 30분", 장소="OO호텔 그랜드볼룸"))
    lines = card["카드"].splitlines()
    assert lines[0].startswith("⚠️ 처음 보는 링크")
    assert card["금액"] == 5
    assert card["이유"] == "기록 없음 · 일로 엮인 직장 동료·상사·거래처 기본 10만 원 · 불참 −1단계"
    assert any(l.startswith("호텔 예식이라") for l in lines)
    assert lines[-1] == "1 이대로 / 2 금액만 바꾸기 / 3 갈 수 있게 됐어요"


def test_received_less_than_now_shows_both():
    led = [{"이름": "정하늘", "날짜": "2023-03-01", "행사": "내 결혼식", "방향": "받음", "금액": 5}]
    amount, reason = rules.suggest(led, "정하늘", "친구", "결혼", True)
    assert amount == [5, 10]


def test_family_asks():
    assert rules.suggest([], "이모", "가족", "결혼", True)[0] is None


def test_funeral_too_late():
    assert rules.funeral_plan(dt.datetime(2026, 12, 21, 6, 50), dt.datetime(2026, 12, 21, 7, 0), 30) is None


def test_links():
    assert rules.link_check("링크 없음")[0] == "none"
    assert rules.link_check("http://wedding-invite.xyz/a")[0] == "warn"


def test_thanks_no_amount_in_text():
    drafts, rows, _ = rules.thanks_drafts("이모 30 / 김민수 10", "2026-12-20", "결혼")
    assert [d["이름"] for d in drafts] == ["이모", "김민수"] and len(rows) == 2
    assert not any("만 원" in d["문구"] for d in drafts)


def test_tool_arg_names_ascii():
    """Anthropic API 는 도구 인자 이름이 ^[a-zA-Z0-9_.-]{1,64}$ 여야 한다 (한글 이름이면 400)."""
    import asyncio
    import re

    import server
    pat = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")
    for t in asyncio.run(server.mcp.list_tools()):
        assert all(pat.match(k) for k in t.inputSchema.get("properties", {})), t.name


# ---------- 2026-12-07 자율화: 묻는 일은 결과가 바뀔 때만 · 일정 링크 · 계좌 ----------
WED = "저희 결혼합니다. 정하늘 ♥ 김OO, 2027년 2월 6일(토) 오후 1시, OO웨딩홀"


def test_relation_unknown_asks_only_when_amount_differs():
    # 기록 없음 + 참석: 지인 5 / 나머지 10 → 한 번 묻는다
    card = twice(lambda: rules.make_card("결혼", "정하늘", "", True, 문자=WED))
    assert card["질문"] is True and card["금액"] is None
    assert card["번호별_관계"] == {"1": "지인", "2": "직장_일"}
    assert card["카드"].splitlines()[1] == "1 가볍게 아는 사이 → 5만 원"
    # 불참이면 모두 5만 원 → 묻지 않는다
    card = twice(lambda: rules.make_card("결혼", "정하늘", "", False, 문자=WED))
    assert card["질문"] is False and card["금액"] == 5 and "관계를 몰라도 금액은 같아요" in card["카드"]


def test_relation_unknown_with_record_no_question():
    led = [{"이름": "정하늘", "날짜": "2023-03-01", "행사": "내 결혼식", "방향": "받음", "금액": 20}]
    card = twice(lambda: rules.make_card("결혼", "정하늘", "", True, 문자=WED, 장부=led))
    assert card["질문"] is False and card["금액"] == 20


def test_calendar_link_wedding_and_funeral():
    card = twice(lambda: rules.make_card("결혼", "정하늘", "친구", True, 문자=WED, 장소="OO웨딩홀", 행사시각="2027-02-06T13:00"))
    assert card["일정_링크"].startswith("https://calendar.google.com/calendar/render?action=TEMPLATE")
    assert "dates=20270206T130000%2F20270206T150000" in card["일정_링크"] and "ctz=Asia%2FSeoul" in card["일정_링크"]
    # 불참이면 일정 없음
    assert rules.make_card("결혼", "정하늘", "친구", False, 문자=WED, 행사시각="2027-02-06T13:00")["일정_링크"] == ""
    # 부고는 조문 추천 시각
    card = rules.make_card("부고", "김민수", "친구", True, 문자="발인 12월 21일 오전 7시", 장부=ledger(),
                           발인="2026-12-21T07:00", 지금="2026-12-16T10:00", 상세="부친상")
    assert "dates=20261220T190000%2F20261220T200000" in card["일정_링크"]


def test_account_line():
    msg = "[부고] 김민수 님 부친께서 별세. 마음 전하실 곳: 국민은행 123-45-678901 김민수"
    card = twice(lambda: rules.make_card("부고", "김민수", "친구", False, 문자=msg))
    assert card["계좌"] == ["국민 123-45-678901 김민수"]
    assert any(l.startswith("마음 전하실 곳 국민 123-45-678901 김민수") for l in card["카드"].splitlines())
    assert rules.accounts("계좌 없음") == []


def test_link_known_services():
    assert rules.link_check("청첩장 https://bojagicard.com/m/abc")[0] == "ok"
    assert rules.link_check("부고 https://bugo24.com/b/123")[0] == "ok"
    # 닮은 주소·단축 주소는 경고
    assert rules.link_check("https://bojagicard.com.wedding-xyz.top/a")[0] == "warn"
    assert rules.link_check("https://bojagicard-com.xyz/a")[0] == "warn"
    assert rules.link_check("bit.ly/3xYz")[0] == "warn"


# ---------- 2026-12-08 운영 엔드포인트 재실행에서 글자가 달라진 곳: 서버가 글자를 정한다 ----------
def test_ledger_reply_fixed_text():
    rows, skipped = rules.parse_ledger(MEMO, "2023-05-20", "내 결혼식")
    merged, added, dup = rules.merge_ledger([], rows)
    first = twice(lambda: rules.ledger_reply(merged, added, dup, skipped))
    assert first.splitlines()[0] == "5줄 넣었어요"
    assert first.splitlines()[-1] == "장부: 이모 2023-05-20 내 결혼식 받음 30, 고모 2023-05-20 내 결혼식 받음 30, 김민수 2023-05-20 내 결혼식 받음 10, 박서연 2023-05-20 내 결혼식 받음 20, 최우진 2023-05-20 내 결혼식 받음 5"
    merged2, added2, dup2 = rules.merge_ledger(merged, rows)
    again = rules.ledger_reply(merged2, added2, dup2, skipped)
    assert again.splitlines()[0] == "0줄 넣었어요" and "이미 장부에 있던 줄: 5줄" in again
    assert again.splitlines()[-1] == first.splitlines()[-1]


def test_funeral_head_ignores_datetime_text():
    kw = dict(문자="[부고] 김민수 님 부친께서 별세", 장부=ledger(), 장소="서울OO병원 장례식장 3호실",
              발인="2026-12-21T07:00", 지금="2026-12-16T10:00", 상세="부친상")
    heads = {rules.make_card("부고", "김민수", "친구", True, 날짜시간=d, **kw)["카드"].splitlines()[0]
             for d in ["", "발인: 12월 21일 오전 7시", "12월 21일 오전 7시"]}
    assert heads == {"김민수 · 부친상 · 서울OO병원 장례식장 3호실"}
