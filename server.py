"""경조사 비서 MCP 서버 (Streamable HTTP, 포트 8000, 경로 /mcp).

상태를 저장하지 않는다. 장부는 Agent 가 대화에 들고 있다가 인자로 넘긴다.
"""
import os

from mcp.server.fastmcp import FastMCP

from gyeongjosa import rules

mcp = FastMCP(
    "gyeongjosa",
    instructions="경조사(결혼·부고·돌·개업) 금액·조문 시간·사칭 링크·문구를 규칙으로 계산하는 도구. 판단은 모두 여기서 하고, 모델은 문자에서 칸을 뽑아 넘기기만 한다.",
    host="0.0.0.0",
    port=int(os.environ.get("PORT", "8000")),
    stateless_http=True,
    json_response=True,
)


@mcp.tool()
def make_card(
    event: str,
    target: str,
    relation: str = "",
    attending: bool = True,
    message: str = "",
    ledger: list[dict] | None = None,
    datetime_text: str = "",
    venue: str = "",
    funeral_at: str = "",
    now: str = "",
    travel_min: int = 0,
    detail: str = "",
    event_at: str = "",
) -> dict:
    """청첩장·부고를 받았을 때 '결정 카드'를 만든다. 사용자에게는 반환된 '카드' 글자를 고치지 말고 그대로 보여 준다.

    인자:
    - event: "결혼" | "부고" | "돌" | "개업"
    - target: 금액을 보낼 사람 이름(장부의 이름과 같게. 부고면 상주/알린 사람, 결혼이면 아는 쪽 사람)
    - relation: "지인"(가볍게 아는 사이·동호회) | "직장_일"(일로 엮인 동료·상사·거래처) | "직장_친함"(사적으로 친한 동료) | "친구" | "가족"(친척 포함).
      사용자가 말하지 않았으면 추측하지 말고 "" 로 둔다 — 서버가 관계마다 금액을 계산해 보고, 같으면 묻지 않고 카드를, 다르면 질문(질문=true)을 돌려준다
    - attending: 직접 가면 true, 못 가면 false. 사용자가 말하지 않았으면 true
    - message: 받은 문자 원문 그대로(링크 사칭 확인용)
    - ledger: 이 대화의 장부 목록(각 줄: 이름·날짜·행사·방향·금액). 없으면 빈 목록
    - datetime_text: 문자에 적힌 날짜·시간 그대로(예: "2027년 1월 9일(토) 낮 12시 30분"). 없으면 ""
    - venue: 문자에 적힌 장소 이름 그대로. 없으면 ""
    - funeral_at: 부고일 때 발인 시각 ISO 형식(예: "2026-12-21T07:00"). 연도가 없으면 가장 가까운 앞날로
    - now: 현재 시각 ISO 형식. 비우면 서버의 한국 시각
    - travel_min: 장례식장까지 이동 시간(분). 모르면 0
    - detail: 행사를 더 자세히(예: "부친상"). 없으면 ""
    - event_at: 결혼·돌·개업의 행사 시각 ISO 형식(예: "2027-01-09T12:30"). 연도가 없으면 가장 가까운 앞날로. 모르면 ""
    반환: 카드(보여 줄 글자), 질문(true 면 카드가 관계를 묻는 질문 — 사용자가 번호로 답하면 번호별_관계[번호]를 relation 으로 다시 부른다),
    관계, 금액, 이유, 링크(none/ok/warn), 문구(보낼 메시지 3개), 일정_링크(구글 캘린더에 넣는 링크, 없으면 ""), 계좌(문자에 적힌 계좌 목록)
    """
    return rules.make_card(event, target, relation, attending, message, ledger or [], datetime_text, venue,
                           funeral_at, now, travel_min, detail, event_at)


@mcp.tool()
def add_to_ledger(text: str, date: str, event: str, ledger: list[dict] | None = None, direction: str = "받음") -> dict:
    """받은(또는 보낸) 명단을 장부에 넣는다. 메모·엑셀 붙여 넣기·부의록/방명록 사진에서 읽은 글자를 text 로 그대로 넘긴다.

    한 줄에 '이름 금액'(예: "이모 30", "박서연 20만원", "3. 최우진 50,000원", "이모 30 / 고모 30").
    숫자만 있으면 만 원, 1000 이상이면 원으로 본다.
    - date: 그 행사 날짜 YYYY-MM-DD. 모르면 사용자에게 한 번만 묻는다
    - event: 예 "내 결혼식", "아버지 장례", 보낸 기록이면 "김민수 부친상"
    - ledger: 지금까지의 장부(없으면 빈 목록)
    - direction: "받음" | "보냄"
    반환: 답(사용자에게 고치지 말고 그대로 보여 줄 글자, 마지막 줄이 '장부:' 줄), 장부_줄, 장부(합친 전체 — 다음 호출 때 그대로 넘길 것),
    새로 넣은 줄, 이미 있던 줄, 못 읽은 줄.
    """
    rows, skipped = rules.parse_ledger(text, date, event, direction)
    merged, added, dup = rules.merge_ledger(ledger or [], rows)
    return {"답": rules.ledger_reply(merged, added, dup, skipped), "장부_줄": rules.ledger_line(merged),
            "장부": merged, "새로_넣은_줄": added, "이미_있던_줄": dup, "못_읽은_줄": skipped}


@mcp.tool()
def check_link(message: str) -> dict:
    """문자 속 링크가 사칭일 수 있는지 본다. 결과: none(링크 없음) | ok(알려진 청첩장·부고 서비스) | warn(단축 주소·처음 보는 주소 → 열지 말라고 알림)."""
    kind, line = rules.link_check(message)
    return {"결과": kind, "안내": line}


@mcp.tool()
def thanks_messages(text: str, date: str, event: str, deceased: str = "", ledger: list[dict] | None = None) -> dict:
    """내 경조사(결혼·부고·돌)가 끝난 뒤 받은 명단으로 사람별 감사 문자 초안을 만들고, 같은 명단을 '받음' 장부에 넣는다.
    문구에는 금액을 넣지 않는다. event: "결혼" | "부고" | "돌". 부고면 deceased(예: "아버지")를 넘긴다. date: YYYY-MM-DD.
    반환: 초안, 장부_줄(마지막 줄에 그대로 붙일 '장부:' 줄), 장부, 새로 넣은 줄, 못 읽은 줄."""
    drafts, rows, skipped = rules.thanks_drafts(text, date, event, deceased)
    merged, added, dup = rules.merge_ledger(ledger or [], rows)
    return {"초안": drafts, "장부_줄": rules.ledger_line(merged), "장부": merged, "새로_넣은_줄": added, "못_읽은_줄": skipped}


@mcp.tool()
def show_ledger(ledger: list[dict] | None = None, name: str = "") -> dict:
    """장부를 보기 좋게 정리한다. name 을 주면 그 사람 기록만. 반환된 '표'를 그대로 보여 준다."""
    rows = [r for r in (ledger or []) if not name or r.get("이름") == name]
    rows = sorted(rows, key=lambda r: (r.get("날짜", ""), r.get("이름", "")))
    lines = [f"{r['날짜']} · {r['행사']} · {r['이름']} · {r.get('방향', '받음')} {r['금액']}만 원" for r in rows]
    total = sum(r["금액"] for r in rows if r.get("방향", "받음") == "받음")
    return {"표": "\n".join(lines) or "기록이 없어요", "줄_수": len(rows), "받은_합계_만원": total}


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
