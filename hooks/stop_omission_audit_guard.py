#!/usr/bin/env python3
"""
Stop 훅: 한국 세법 결론을 담은 답변이 누락 감사를 거치지 않았으면 한 번 되돌려 보낸다.

확인하는 것
- 답변: 누락 감사표, 전체 부칙, 특례제한법(국세는 조특법, 지방세는 지특법), 예외 헌터 대조
- 세션 기록: law_addenda_search를 조문번호로 실제 호출했는지, tax-exception-hunter를 실제 실행했는지
"""
import json
import os
import re
import sys

# 한국어 Windows의 기본 인코딩(cp949)에서 한글이 깨지지 않도록 UTF-8로 고정
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")

TAX_SIGNALS = (
    "소득세법", "지방세법", "조세특례제한법", "지방세특례제한법", "종합부동산세",
    "양도소득세", "양도세", "취득세", "종부세", "중과", "비과세",
    "장기보유특별공제", "제104조", "제167조", "부칙", "세율",
)

# 세금 낱말과 판단·금액 표현이 한 문장에 함께 있어야 '세금 결론'으로 본다.
# 법령 이름만 나오는 설명이나 도구 점검 보고까지 막지 않기 위한 조건이다.
TAX_TOPIC_RE = re.compile(
    r"(중과|비과세|세율|공제|감면|양도세|양도소득세|취득세|종부세|종합부동산세|세금|세액|주택\s*수|주택자)"
)
VERDICT_RE = re.compile(
    r"(적용(됩|되|돼|됨|받|합|할|하|함|이|을)|해당(합|하|함|됩|되|돼|됨)|제외(됩|되|돼|됨|합|하|함)|"
    r"배제(됩|되|돼|됨|합|하|함)|대상(입|이|자|임|에)|"
    r"(중과|비과세|과세|세율|감면|공제)(입니|이에|예요|임|됩|되|돼|됨|받|를\s*(받|못|맞|잃)|가\s*(붙|됩|되|맞)|은\s*(붙|없))|"
    r"(붙|맞|받|않|잃|나오|나옵|내야|냅)(습|는|지|을|게|아|어|고|니|다)|"
    r"불가능|가능(합|하|함)|\d[\d,.]*\s*(원|만\s*원|억|%|퍼센트))"
)


def read_transcript(payload: dict):
    """세션 기록을 한 줄씩 돌려준다. 읽을 수 없으면 None."""
    path = payload.get("transcript_path")
    if not path or not os.path.exists(path):
        return None
    entries = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except Exception:
                    continue
                if isinstance(entry, dict):
                    entries.append(entry)
    except Exception:
        return None
    return entries


def message_of(entry: dict) -> dict:
    msg = entry.get("message", entry)
    return msg if isinstance(msg, dict) else {}


def last_assistant_text(payload: dict, entries) -> str:
    direct = payload.get("last_assistant_message")
    if isinstance(direct, str) and direct.strip():
        return direct
    last = ""
    for entry in entries or []:
        msg = message_of(entry)
        if msg.get("role") != "assistant":
            continue
        content = msg.get("content", "")
        if isinstance(content, list):
            content = "\n".join(
                c.get("text", "") for c in content
                if isinstance(c, dict) and c.get("type") == "text"
            )
        if isinstance(content, str) and content.strip():
            last = content
    return last


def tool_calls(entries):
    for entry in entries:
        content = message_of(entry).get("content")
        if not isinstance(content, list):
            continue
        for c in content:
            if isinstance(c, dict) and c.get("type") == "tool_use":
                data = c.get("input")
                yield str(c.get("name", "")), data if isinstance(data, dict) else {}


def addenda_called_by_article(entries) -> bool:
    return any(
        name.endswith("law_addenda_search") and str(data.get("article_no") or "").strip()
        for name, data in tool_calls(entries)
    )


def hunter_called(entries) -> bool:
    # 플러그인으로 설치하면 이름 앞에 '플러그인이름:'이 붙는다
    return any(
        name in ("Agent", "Task")
        and str(data.get("subagent_type") or "").split(":")[-1] == "tax-exception-hunter"
        for name, data in tool_calls(entries)
    )


def is_tax_conclusion(text: str) -> bool:
    if sum(1 for kw in TAX_SIGNALS if kw in text) < 2:
        return False
    return any(
        TAX_TOPIC_RE.search(s) and VERDICT_RE.search(s)
        for s in re.split(r"[.!?。]\s|\n|\|", text)
    )


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    # 이미 한 번 되돌려 보냈으면 통과 (무한 반복 방지)
    if payload.get("stop_hook_active"):
        sys.exit(0)

    entries = read_transcript(payload)
    text = last_assistant_text(payload, entries)
    if not text or not is_tax_conclusion(text):
        sys.exit(0)

    missing = []
    if "누락 감사표" not in text and "Omission Audit" not in text:
        missing.append("`누락 감사표 (Omission Audit)` 첨부")
    if not re.search(r"전체\s*부칙", text):
        missing.append("`조문 연계 전체 부칙` 조회 내역")
    if not re.search(r"(조세특례제한법|조특법|지방세특례제한법|지특법)", text):
        missing.append("특례제한법 검토 내역 (국세는 조세특례제한법, 지방세는 지방세특례제한법)")
    if not re.search(r"(예외\s*헌터|tax-exception-hunter)", text):
        missing.append("`tax-exception-hunter` 대조 결과")
    if any("미조회" in line for line in text.splitlines() if line.lstrip().startswith("|")):
        missing.append("감사표에 `미조회`로 남은 항목의 실제 조회")
    if "law_addenda_search" not in text or (
        entries is not None and not addenda_called_by_article(entries)
    ):
        missing.append("`law_addenda_search`를 조문번호(`article_no`)로 실제 호출")
    if entries is not None and not hunter_called(entries):
        missing.append("`tax-exception-hunter` 서브에이전트 실제 실행")

    if missing:
        reason = (
            "[세법 누락 감사 미통과]\n아래 항목이 빠져 답변을 확정할 수 없습니다:\n- "
            + "\n- ".join(missing)
            + "\n\n빠진 조회를 실제로 마친 뒤 누락 감사표를 붙여 최종 답변을 다시 작성하세요. "
            "세금 결론을 담은 답변이 아니라면 그대로 다시 답하면 됩니다."
        )
        print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
    sys.exit(0)


if __name__ == "__main__":
    main()
