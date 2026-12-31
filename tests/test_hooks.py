"""훅 시험. 실행: python tests/test_hooks.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks")
ADDENDA = ("mcp__nts-tax__law_addenda_search", {"law_name": "소득세법", "article_no": "104"})
ADDENDA_LOCAL = ("mcp__nts-tax__law_addenda_search", {"law_name": "지방세법", "article_no": "13의2"})
ADDENDA_BY_PROMUL = ("mcp__nts-tax__law_addenda_search", {"law_name": "소득세법", "promul_no": "21221"})
HUNTER = ("Agent", {"subagent_type": "tax-exception-hunter", "prompt": "x"})
HUNTER_PLUGIN = ("Agent", {"subagent_type": "kr-tax-review:tax-exception-hunter", "prompt": "x"})

CONCLUSIONS = [
    "3주택이라 양도소득세가 중과됩니다. 기본세율에 30%p가 더해집니다.",
    "일시적 2주택이면 비과세가 가능합니다. 양도소득세는 0원입니다.",
    "취득세는 12% 중과세율로 나오는 게 맞습니다.",
    "종부세는 다주택 중과세율 대상입니다. 종합부동산세 세율은 5.0%입니다.",
    "결론: 비과세 대상임. 양도소득세 신고 불필요.",
    "양도세 중과 배제됨. 소득세법 제104조 확인.",
    "이 경우 양도소득세 기본세율이에요. 중과는 없어요.",
    "장기보유특별공제는 받지 못합니다. 양도세 부담이 커집니다.",
    "취득세 중과를 피할 수 있습니다. 2020.7.10 이전 계약이라 종전 세율이 적용됩니다.",
    "- 중과세율: 적용 안 함\n- 양도소득세: 약 1억 240만원",
]
NOT_CONCLUSIONS = [
    "오늘 점심은 김치찌개가 좋겠습니다.",
    "부칙은 법의 시행일과 경과조치를 적어 둔 부분입니다. 세율 특례가 여기 숨어 있기도 합니다.",
    "스킬을 점검했습니다. 소득세법 부칙 조회와 지방세법 부칙 조회가 정상이고, 훅 시험도 통과했습니다.",
    "양도소득세와 취득세 중 어느 쪽을 물으시는 건가요? 취득일과 양도일을 알려 주세요.",
    "양도소득세 파일을 폴더로 옮겼습니다. 취득세 파일은 그대로 두었습니다.",
]


def audited(head="양도소득세 중과 여부: 기본세율이 적용됩니다.", special="조세특례제한법", scope="x"):
    return "\n".join([
        head, "### 누락 감사표 (Omission Audit)", "| 탐색 계층 | 도구 | 범위 | 근거 |", "|---|---|---|---|",
        "| 조문 연계 전체 부칙 | `law_addenda_search` article_no | 전체 | x |",
        f"| {special} | `search_articles_in_law` | {scope} | 배제 |",
        "| 예외 헌터(`tax-exception-hunter`) | 실행 | x | 일치 |",
    ])


def write_transcript(folder, calls):
    path = os.path.join(folder, "t.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        for name, data in calls:
            f.write(json.dumps({"message": {"role": "assistant", "content": [
                {"type": "tool_use", "name": name, "input": data}]}}, ensure_ascii=False) + "\n")
    return path


class HookCase(unittest.TestCase):
    def run_hook(self, name, payload):
        p = subprocess.run([sys.executable, os.path.join(HOOKS, name)],
                           input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                           capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        out = p.stdout.decode("utf-8")
        return json.loads(out) if out.strip() else None


class StopHook(HookCase):
    def stop(self, text, calls=(), **extra):
        with tempfile.TemporaryDirectory() as d:
            return self.run_hook("stop_omission_audit_guard.py",
                                 {"last_assistant_message": text, "transcript_path": write_transcript(d, calls), **extra})

    def test_blocks_conclusions_without_audit(self):
        for text in CONCLUSIONS:
            with self.subTest(text):
                self.assertEqual((self.stop(text, [ADDENDA, HUNTER]) or {}).get("decision"), "block")

    def test_ignores_non_conclusions(self):
        for text in NOT_CONCLUSIONS:
            with self.subTest(text):
                self.assertIsNone(self.stop(text))

    def test_passes_complete_audit(self):
        self.assertIsNone(self.stop(audited(), [ADDENDA, HUNTER]))
        self.assertIsNone(self.stop(audited(), [ADDENDA, HUNTER_PLUGIN]))

    def test_local_tax_uses_its_own_special_act(self):
        text = audited("취득세 중과 여부: 종전 세율이 적용됩니다.", "지방세특례제한법")
        self.assertIsNone(self.stop(text, [ADDENDA_LOCAL, HUNTER]))

    def test_requires_real_calls(self):
        self.assertIn("article_no", self.stop(audited(), [HUNTER])["reason"])
        self.assertIn("article_no", self.stop(audited(), [ADDENDA_BY_PROMUL, HUNTER])["reason"])
        self.assertIn("실제 실행", self.stop(audited(), [ADDENDA])["reason"])

    def test_unchecked_rows(self):
        self.assertIn("미조회", self.stop(audited(scope="미조회"), [ADDENDA, HUNTER])["reason"])
        self.assertIsNone(self.stop(audited() + "\n미조회로 남은 항목은 없습니다.", [ADDENDA, HUNTER]))

    def test_blocks_only_once(self):
        self.assertIsNone(self.stop(CONCLUSIONS[0], stop_hook_active=True))

    def test_missing_transcript_falls_back_to_text(self):
        self.assertIsNone(self.run_hook("stop_omission_audit_guard.py", {"last_assistant_message": audited()}))


class PostToolHook(HookCase):
    def post(self, tool, data, response, calls=(), agent_calls=(), **extra):
        with tempfile.TemporaryDirectory() as d:
            if agent_calls:
                folder = os.path.join(d, "t", "subagents")
                os.makedirs(folder)
                os.replace(write_transcript(folder, agent_calls),
                           os.path.join(folder, f"agent-{extra['agent_id']}.jsonl"))
            out = self.run_hook("post_tool_addendum_guard.py",
                                {"tool_name": tool, "tool_input": data, "tool_response": response,
                                 "transcript_path": write_transcript(d, calls), **extra})
        return out["hookSpecificOutput"]["additionalContext"] if out else ""

    def test_article_always_asks_for_all_addenda(self):
        # 부칙_확인 항목이 아예 없는 응답이어도 경고해야 한다 (지방세법 제13조의2 실제 사례)
        msg = self.post("mcp__nts-tax__law_article_as_of", {"law_name": "지방세법", "article_no": "13의2"}, {"status": "OK"})
        self.assertIn("전체 부칙 조회 필요", msg)

    def test_truncation(self):
        self.assertIn("조문 잘림", self.post("mcp__nts-tax__law_article_as_of", {"law_name": "소득세법", "article_no": "104"}, '{"잘림":"전체 7245자"}'))
        self.assertIn("부칙 잘림", self.post("mcp__nts-tax__law_addenda_search", {"law_name": "소득세법", "article_no": "104"}, [{"type": "text", "text": '{"잘림":"3건까지만"}'}]))

    def test_addenda_by_promul_only(self):
        self.assertIn("부칙 일부만 조회", self.post(*ADDENDA_BY_PROMUL, "{}"))
        self.assertEqual("", self.post(*ADDENDA, "{}"))

    def test_no_repeat_after_full_addenda_lookup(self):
        article = ("mcp__nts-tax__law_article_as_of", {"law_name": "소득세법", "article_no": "제104조"}, "{}")
        self.assertEqual("", self.post(*article, calls=[ADDENDA]))
        self.assertIn("전체 부칙 조회 필요", self.post(*article, calls=[ADDENDA_LOCAL]))
        self.assertIn("전체 부칙 조회 필요", self.post(*article, calls=[ADDENDA_BY_PROMUL]))
        self.assertEqual("", self.post(*ADDENDA_BY_PROMUL, "{}", calls=[ADDENDA]))
        self.assertIn("부칙 일부만 조회", self.post(*ADDENDA_BY_PROMUL, "{}", calls=[ADDENDA_LOCAL]))
        # 서브에이전트는 본 세션이 조회했더라도 스스로 조회해야 하고, 스스로 조회했으면 되풀이하지 않는다
        self.assertIn("전체 부칙 조회 필요", self.post(*article, calls=[ADDENDA], agent_id="a1"))
        self.assertEqual("", self.post(*article, agent_calls=[ADDENDA], agent_id="a1"))
        self.assertEqual("", self.post(*ADDENDA_BY_PROMUL, "{}", agent_calls=[ADDENDA], agent_id="a1"))
        # 이미 조회했더라도 조문이 잘렸다는 경고는 그대로 나와야 한다
        self.assertIn("조문 잘림", self.post(article[0], article[1], '{"잘림":"전체 7245자"}', calls=[ADDENDA]))

    def test_article_search_silent_cap(self):
        def search(count, **extra):
            body = json.dumps({"법령명": "조세특례제한법", "count": count}, ensure_ascii=False, indent=2)
            return self.post("mcp__law-mcp__search_articles_in_law",
                             {"law_name": "조세특례제한법", "query": "양도소득세", **extra},
                             [{"type": "text", "text": body}])
        self.assertIn("조문 검색 끊김", search(20))
        self.assertIn("조문 검색 끊김", search(30, limit=30))
        self.assertEqual("", search(36, limit=100))

    def test_other_tools(self):
        self.assertIn("교차 확인", self.post("mcp__law-mcp__get_article", {"law_name": "소득세법", "no": "104"}, "{}"))
        self.assertEqual("", self.post("mcp__law-mcp__get_article", {"law_name": "도로교통법", "no": "44"}, "{}"))
        self.assertIn("누락 확인이 아님", self.post("mcp__nts-tax__verify_citations", {"text": "x"}, "{}"))
        self.assertEqual("", self.post("mcp__gmail__search_threads", {"q": "hello"}, "{}"))


if __name__ == "__main__":
    unittest.main()
