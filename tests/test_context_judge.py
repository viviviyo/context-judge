"""context-judge 的标准库单元测试。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

import context_judge as cj  # noqa: E402


def make_candidate(span: str, sentence: str = "") -> dict:
    return {
        "id": "T1",
        "text": span,
        "sentence_text": sentence or span,
        "locator": "第1段第1句",
        "context_before": "",
        "context_after": "",
    }


class JudgeRulesTest(unittest.TestCase):
    def verdict(self, span: str, sentence: str = "") -> dict:
        return cj.judge_candidate(make_candidate(span, sentence))

    def test_definition_kept(self):
        result = self.verdict("本文所称绿地暴露，指住所 500 m 缓冲区的 NDVI 年均值。")
        self.assertEqual(result["verdict"], "应保留")
        self.assertEqual(result["context_function"], "概念界定")

    def test_method_order_kept(self):
        result = self.verdict("调查按以下顺序进行：首先抽样，其次入户问卷，最后采集坐标。")
        self.assertEqual(result["verdict"], "应保留")
        self.assertEqual(result["context_function"], "方法顺序")

    def test_comparison_with_ci_kept(self):
        result = self.verdict("与低暴露组相比，高暴露组得分平均高 3.2 分（95% CI 1.1–5.3）。")
        self.assertEqual(result["verdict"], "应保留")
        self.assertEqual(result["context_function"], "结果比较")

    def test_negative_result_kept(self):
        result = self.verdict("本研究未观察到两组之间的显著差异。")
        self.assertEqual(result["verdict"], "应保留")
        self.assertEqual(result["context_function"], "阴性结果")

    def test_conclusion_boundary_kept(self):
        result = self.verdict("上述关联仅为横断面观察，尚不能推断因果关系。")
        self.assertEqual(result["verdict"], "应保留")
        self.assertEqual(result["context_function"], "结论边界")

    def test_specific_emphasis_kept(self):
        result = self.verdict("值得注意的是，这一差异在 65 岁以上居民中更大。")
        self.assertEqual(result["verdict"], "应保留")
        self.assertEqual(result["context_function"], "具体强调")

    def test_consensus_revised(self):
        result = self.verdict("大量研究表明，绿地暴露能够显著改善心理健康。")
        self.assertEqual(result["verdict"], "应修改")
        self.assertEqual(result["context_function"], "无据共识")

    def test_vague_significance_revised(self):
        result = self.verdict("这一结果具有重要意义。")
        self.assertEqual(result["verdict"], "应修改")
        self.assertEqual(result["context_function"], "空泛意义")

    def test_hedge_revised(self):
        result = self.verdict("由于生物系统极其复杂，结果可能受多种未知因素影响。")
        self.assertEqual(result["verdict"], "应修改")
        self.assertEqual(result["context_function"], "无据退让")

    def test_overgeneralization_revised(self):
        result = self.verdict("因此，增加绿地面积必然能够提升全体居民的心理健康水平。")
        self.assertEqual(result["verdict"], "应修改")
        self.assertEqual(result["context_function"], "过度推广")

    def test_empty_enumeration_revised(self):
        result = self.verdict("第一，提高认识；第二，加强管理；第三，完善机制。")
        self.assertEqual(result["verdict"], "应修改")
        self.assertEqual(result["context_function"], "空泛编号")

    def test_no_signal_kept_undetermined(self):
        result = self.verdict("样本来自三个社区。")
        self.assertEqual(result["verdict"], "应保留")
        self.assertEqual(result["context_function"], "未识别")
        self.assertEqual(result["status"], "undetermined")

    def test_definition_beats_evaluation_tail(self):
        result = self.verdict("本文所称 X 指 A，这一结果具有重要意义。")
        self.assertEqual(result["verdict"], "应保留")
        self.assertEqual(result["context_function"], "概念界定")


class ParseTest(unittest.TestCase):
    def test_open_marker_takes_whole_sentence(self):
        paragraphs, spans = cj.parse_marked_text("甲。[[A]]乙。\n\n丙[[B]]")
        self.assertEqual(len(paragraphs), 2)
        self.assertEqual(spans[0]["id"], "A")
        self.assertEqual(spans[0]["text"], "乙。")
        self.assertEqual(spans[1]["text"], "丙")

    def test_closed_marker_takes_exact_span(self):
        _, spans = cj.parse_marked_text("前[[A]]候选[[/A]]后。")
        self.assertEqual(spans[0]["text"], "候选")

    def test_docx_yellow_highlight(self):
        xml = (
            "<w:document><w:body><w:p>"
            "<w:r><w:t>前句。</w:t></w:r>"
            "<w:r><w:rPr><w:highlight w:val=\"yellow\"/></w:rPr><w:t>候选句。</w:t></w:r>"
            "</w:p></w:body></w:document>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "case.docx")
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("word/document.xml", xml)
            paragraphs, spans = cj.parse_docx(path)
        self.assertEqual(paragraphs, ["前句。候选句。"])
        self.assertEqual(spans[0]["text"], "候选句。")


class CheckTest(unittest.TestCase):
    def run_check(self, workfile: dict, judgments: dict):
        with tempfile.TemporaryDirectory() as tmp:
            wf_path = os.path.join(tmp, "workfile.json")
            jd_path = os.path.join(tmp, "judgments.json")
            out_path = os.path.join(tmp, "check.md")
            with open(wf_path, "w", encoding="utf-8") as fh:
                json.dump(workfile, fh, ensure_ascii=False)
            with open(jd_path, "w", encoding="utf-8") as fh:
                json.dump(judgments, fh, ensure_ascii=False)
            args = type("Args", (), {"workfile": wf_path, "judgments": jd_path, "out": out_path})()
            code = cj.cmd_check(args)
            with open(out_path, encoding="utf-8") as fh:
                report = fh.read()
        return code, report

    def workfile(self) -> dict:
        return {
            "case_id": "C01",
            "source_text": "本文所称 X 指 A。这一结果具有重要意义。",
            "candidates": [
                {"id": "C01-1", "text": "本文所称 X 指 A。"},
                {"id": "C01-2", "text": "这一结果具有重要意义。"},
            ],
        }

    def judgment(self, cid: str, verdict: str, function: str, quote: str, direction: str) -> dict:
        return {
            "id": cid,
            "features": ["测试特征"],
            "verdict": verdict,
            "context_function": function,
            "evidence": {
                "quote": quote,
                "locator": "第1段第1句",
                "anchor_sentence": quote,
            },
            "direction": direction,
            "confidence": "high",
            "status": "judged",
        }

    def test_good_output_passes(self):
        judgments = {
            "judgments": [
                self.judgment("C01-1", "应保留", "概念界定", "本文所称 X 指 A。", "保留原句，不改写。"),
                self.judgment("C01-2", "应修改", "空泛意义", "这一结果具有重要意义。", "保留结果方向；删去空泛评价。"),
            ]
        }
        code, report = self.run_check(self.workfile(), judgments)
        self.assertEqual(code, 0)
        self.assertIn("错误 0", report)

    def test_missing_candidate_fails(self):
        judgments = {
            "judgments": [
                self.judgment("C01-1", "应保留", "概念界定", "本文所称 X 指 A。", "保留原句，不改写。"),
            ]
        }
        code, report = self.run_check(self.workfile(), judgments)
        self.assertEqual(code, 1)
        self.assertIn("缺少候选判断", report)

    def test_non_verbatim_quote_fails(self):
        judgments = {
            "judgments": [
                self.judgment("C01-1", "应保留", "概念界定", "本文所称 X 指 B。", "保留原句，不改写。"),
                self.judgment("C01-2", "应修改", "空泛意义", "这一结果具有重要意义。", "保留结果方向；删去空泛评价。"),
            ]
        }
        code, report = self.run_check(self.workfile(), judgments)
        self.assertEqual(code, 1)
        self.assertIn("不是原文逐字片段", report)

    def test_revise_protected_function_fails(self):
        judgments = {
            "judgments": [
                self.judgment("C01-1", "应修改", "概念界定", "本文所称 X 指 A。", "保留数据；删去定义。"),
                self.judgment("C01-2", "应修改", "空泛意义", "这一结果具有重要意义。", "保留结果方向；删去空泛评价。"),
            ]
        }
        code, report = self.run_check(self.workfile(), judgments)
        self.assertEqual(code, 1)
        self.assertIn("误伤红线", report)

    def test_non_binary_verdict_fails(self):
        judgments = {
            "judgments": [
                self.judgment("C01-1", "建议修改", "概念界定", "本文所称 X 指 A。", "保留原句，不改写。"),
                self.judgment("C01-2", "应修改", "空泛意义", "这一结果具有重要意义。", "保留结果方向；删去空泛评价。"),
            ]
        }
        code, report = self.run_check(self.workfile(), judgments)
        self.assertEqual(code, 1)
        self.assertIn("判断必须是", report)


if __name__ == "__main__":
    unittest.main()
