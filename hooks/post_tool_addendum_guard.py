#!/usr/bin/env python3
"""
PostToolUse 훅: 세법·법령 MCP 도구 응답을 보고 부칙 누락으로 이어질 상황이면 바로 경고한다.

- law_article_as_of  : 부칙 자동확인은 일부만 보여 주므로 전체 부칙 조회를 요구, 조문이 잘렸으면 재조회 요구
- law_addenda_search : 공포번호로만 조회했거나 결과가 잘렸으면 조문번호 전체 조회를 요구
- search_articles_in_law: 결과가 상한에서 조용히 끊겼으면 재검색을 요구
- 법제처 MCP 조문 도구: 구법 부칙은 law_addenda_search로 교차 확인하라고 안내
- verify_citations   : 인용 검증은 누락 확인이 아니라고 안내

같은 조문의 전체 부칙을 이 세션에서 이미 조회했으면 부칙 경고를 되풀이하지 않는다.
"""
import json
import os
import re
import sys

# 한국어 Windows의 기본 인코딩(cp949)에서 한글이 깨지지 않도록 UTF-8로 고정
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")

TAX_LAW_RE = re.compile(r"(소득세법|지방세법|조세특례제한법|지방세특례제한법|종합부동산세법)")
ADDENDA_GUIDE_RE = re.compile(
    r"(부칙_확인|자동\s*확인이\s*꺼져\s*있음|특례가\s*없다는\s*뜻이\s*아님|"
    r"전체\s*부칙|조문번호로\s*(확인|조회)|부칙을?\s*(별도|따로)\s*(확인|조회))"
)
ARTICLE_SEARCH_DEFAULT_LIMIT = 20
OPEN_LAW_TOOLS = {
    "get_article",
    "get_law_as_of_date",
    "get_three_tier_comparison",
    "get_law_hierarchy",
    "compare_law_versions",
    "get_law_info",
}


def filled(data: dict, key: str) -> bool:
    return bool(str(data.get(key) or "").strip())


def law_key(value) -> str:
    return re.sub(r"\s+", "", str(value or ""))


def article_key(value) -> str:
    # "제167조의3", "167의3", "167조의3"을 같은 조문으로 본다
    return re.sub(r"[제조\s]", "", str(value or ""))


def own_transcript(payload: dict) -> str:
    """지금 도구를 부른 쪽의 기록 파일. 서브에이전트라면 본 세션이 아니라 그 에이전트의 기록을 가리킨다."""
    path = str(payload.get("transcript_path") or "")
    agent = re.sub(r"[^A-Za-z0-9_-]", "", str(payload.get("agent_id") or ""))
    if not agent:
        return path
    return os.path.join(os.path.splitext(path)[0], "subagents", f"agent-{agent}.jsonl")


def addenda_done(payload: dict) -> set:
    """조문번호로 전체 부칙을 이미 조회한 (법령명, 조문번호) 모음. 기록을 읽을 수 없으면 빈 모음."""
    path = own_transcript(payload)
    done = set()
    if not path or not os.path.exists(path):
        return done
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                if "law_addenda_search" not in line:
                    continue
                try:
                    entry = json.loads(line)
                    content = entry.get("message", entry).get("content")
                except Exception:
                    continue
                for c in content if isinstance(content, list) else []:
                    if not isinstance(c, dict) or c.get("type") != "tool_use":
                        continue
                    data = c.get("input")
                    if (
                        str(c.get("name", "")).endswith("law_addenda_search")
                        and isinstance(data, dict)
                        and filled(data, "article_no")
                        and not filled(data, "promul_no")
                    ):
                        done.add((law_key(data.get("law_name")), article_key(data.get("article_no"))))
    except Exception:
        return done
    return done


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    name = str(payload.get("tool_name", "")).split("__")[-1]
    data = payload.get("tool_input")
    data = data if isinstance(data, dict) else {}
    response = payload.get("tool_response", payload.get("tool_output", ""))
    if not isinstance(response, str):
        response = json.dumps(response, ensure_ascii=False)
    is_tax = bool(TAX_LAW_RE.search(json.dumps(data, ensure_ascii=False) + "\n" + response))

    warnings = []
    if name == "law_article_as_of":
        this_article = (law_key(data.get("law_name")), article_key(data.get("article_no")))
        if (is_tax or ADDENDA_GUIDE_RE.search(response)) and this_article not in addenda_done(payload):
            warnings.append(
                "[전체 부칙 조회 필요] `부칙_확인`은 일부 부칙만 보여 줍니다. 이 항목이 없거나 특례가 보이지 않아도 "
                "특례가 없다는 뜻이 아닙니다. `law_addenda_search`에 이 조문번호(`article_no`)만 넣고 "
                "공포번호(`promul_no`)는 비워 전체 부칙을 조회하세요. 결론을 바꿀 수 없는 계산용 조문이면 생략해도 됩니다."
            )
        if "잘림" in response:
            warnings.append(
                "[조문 잘림] 뒤쪽 항·호가 표시되지 않았습니다. 중과·특례 규정은 뒤쪽 항에 있는 경우가 많으니 "
                "응답이 안내한 길이 이상으로 `max_chars`를 늘려 다시 조회하세요."
            )
    elif name == "law_addenda_search":
        # 조문번호로 먼저 조회한 법령이면 특정 개정의 부칙 전문을 보는 것은 정상적인 보충 조회다
        if (
            filled(data, "promul_no")
            and not filled(data, "article_no")
            and law_key(data.get("law_name")) not in {law for law, _ in addenda_done(payload)}
        ):
            warnings.append(
                "[부칙 일부만 조회] 공포번호로 고른 개정의 부칙만 봤습니다. 공포번호를 비우고 조문번호(`article_no`)로 "
                "전체 부칙을 조회해야 오래된 특례를 놓치지 않습니다."
            )
        if "잘림" in response:
            warnings.append(
                "[부칙 잘림] 최신 부칙만 표시되고 오래된 부칙이 빠졌습니다. `잘림` 표시가 없어질 때까지 "
                "`max_chars`를 늘려 다시 조회하세요. 잘린 결과는 전수 조회로 보지 않습니다."
            )
    elif name == "search_articles_in_law":
        # 이 도구는 상한에서 끊겨도 표시가 없다. 응답이 문자열로 한 번 더 감싸여 오므로 따옴표 앞 역슬래시도 허용한다.
        found = re.search(r'count\\*"\s*:\s*(\d+)', response)
        try:
            limit = int(data.get("limit") or ARTICLE_SEARCH_DEFAULT_LIMIT)
        except (TypeError, ValueError):
            limit = ARTICLE_SEARCH_DEFAULT_LIMIT
        if is_tax and found and int(found.group(1)) >= limit:
            warnings.append(
                f"[조문 검색 끊김 가능] 결과가 상한({limit}건)만큼 나왔습니다. 끊겼다는 표시 없이 뒤쪽 조문이 빠질 수 있으니 "
                "`limit`을 늘려(예: 100) 결과가 상한보다 적게 나올 때까지 다시 검색하세요."
            )
    elif name in OPEN_LAW_TOOLS:
        if is_tax:
            warnings.append(
                f"[구법 부칙 교차 확인] `{name}`만으로는 취득 시기별 옛 부칙 특례를 놓칠 수 있습니다. 세율·중과·감면 조문은 "
                "`law_addenda_search`(조문번호 기준)로도 확인하세요."
            )
    elif name == "verify_citations":
        warnings.append(
            "[인용 검증은 누락 확인이 아님] 이미 쓴 문서번호와 조문이 실제로 있는지만 확인합니다. 빠진 부칙·특례가 없는지는 "
            "`tax-exception-hunter` 대조 결과와 누락 감사표로 점검하세요."
        )
    elif ADDENDA_GUIDE_RE.search(response):
        warnings.append(
            f"[부칙 확인 안내 있음] `{name}` 응답이 부칙을 따로 확인하라고 안내합니다. "
            "`law_addenda_search`로 해당 조문의 전체 부칙을 조회하세요."
        )

    if warnings:
        print(json.dumps(
            {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "\n\n".join(warnings)}},
            ensure_ascii=False,
        ))
    sys.exit(0)


if __name__ == "__main__":
    main()
