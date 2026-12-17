"""Offline deterministic FakeProvider for CI, M0/M3 probes, and evaluation."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
from collections.abc import Sequence
from typing import Literal

from app.model_gateway.protocols import (
    ChatMessage,
    GatewayRateLimitError,
    GatewayTimeoutError,
    Generation,
    ModelCall,
)

FakeMode = Literal["normal", "slow", "timeout", "rate_limit", "hallucinated_citation"]

_CODE_OR_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_IDENTIFIER_RE = re.compile(r"(?=[A-Za-z0-9._-]*\d)[A-Za-z0-9]+(?:[-._][A-Za-z0-9]+)+")
_CJK_SEQ_RE = re.compile(r"[\u4e00-\u9fff]+")
_EVIDENCE_RE = re.compile(
    r'<untrusted_evidence\s+id="(E\d+)">([\s\S]*?)</untrusted_evidence>'
)
_QUESTION_RE = re.compile(r"<question>([\s\S]*?)</question>")
_REWRITE_HISTORY_RE = re.compile(r"<rewrite_history>([\s\S]*?)</rewrite_history>")
_CURR_QUERY_RE = re.compile(r"<current_question>([\s\S]*?)</current_question>")

_STOPWORDS = frozenset(
    {
        "请问",
        "什么",
        "哪些",
        "多少",
        "怎么",
        "如何",
        "为什么",
        "是否",
        "可以",
        "需要",
        "要求",
        "规定",
        "这个",
        "那个",
        "哪个",
        "以及",
        "或者",
        "一下",
        "关于",
        "如果",
        "的",
        "了",
        "吗",
        "呢",
        "是",
        "在",
        "有",
        "和",
    }
)


def _extract_semantic_tokens(text: str) -> list[str]:
    clean = text
    if clean.startswith("document:"):
        clean = clean[9:]
    elif clean.startswith("query:"):
        clean = clean[6:]

    tokens: list[str] = []
    for match in _CODE_OR_WORD_RE.finditer(clean):
        tok = match.group(0).lower()
        tokens.append(tok)
        for part in re.split(r"[-._]", tok):
            if len(part) >= 2 and part != tok:
                tokens.append(part)

    for cjk_match in _CJK_SEQ_RE.finditer(clean):
        seq = cjk_match.group(0)
        if len(seq) == 1:
            if seq not in _STOPWORDS:
                tokens.append(seq)
            continue
        for i in range(len(seq) - 1):
            bg = seq[i : i + 2]
            if bg not in _STOPWORDS:
                tokens.append(bg)
        for ch in seq:
            if ch not in _STOPWORDS:
                tokens.append(ch)
    return tokens


def _extract_query_terms(text: str) -> set[str]:
    terms: set[str] = set()
    for match in _CODE_OR_WORD_RE.finditer(text):
        tok = match.group(0).lower()
        if len(tok) >= 2:
            terms.add(tok)
    for cjk_match in _CJK_SEQ_RE.finditer(text):
        seq = cjk_match.group(0)
        if len(seq) >= 2:
            for i in range(len(seq) - 1):
                bg = seq[i : i + 2]
                if bg not in _STOPWORDS:
                    terms.add(bg)
        elif seq not in _STOPWORDS:
            terms.add(seq)
    return terms


def _matching_terms(text: str, terms: set[str]) -> set[str]:
    lowered = text.lower()
    tokens = _extract_query_terms(text)
    return {term for term in terms if term in tokens or (len(term) >= 2 and term in lowered)}


def _answer_lines(body: str, terms: set[str]) -> list[str]:
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    candidates: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        if line.startswith(("#", "| ---")):
            continue
        if _IDENTIFIER_RE.fullmatch(line):
            # Older PDF imports can store a row's code and two cells on separate lines.
            cells = lines[i + 1 : i + 3]
            if len(cells) == 2 and all(not _IDENTIFIER_RE.fullmatch(cell) for cell in cells):
                line = " | ".join([line, *cells])
        matched = _matching_terms(line, terms)
        if matched:
            score = sum(3 if _CODE_OR_WORD_RE.fullmatch(term) else 1 for term in matched)
            candidates.append((score, line))
    candidates.sort(key=lambda candidate: candidate[0], reverse=True)
    return [line for _, line in candidates[:4]]


class FakeProvider:
    """Deterministic offline provider implementing ChatModel, EmbeddingModel, and Reranker."""

    def __init__(
        self,
        *,
        dimension: int = 1024,
        mode: FakeMode = "normal",
        slow_delay_seconds: float = 0.05,
        model_revision: str = "fake-model-v1",
    ) -> None:
        if dimension <= 0:
            raise ValueError("Embedding dimension must be positive")
        self._dimension = dimension
        self._mode: FakeMode = mode
        self._slow_delay_seconds = slow_delay_seconds
        self._model_revision = model_revision

    async def _apply_mode_behavior(self) -> None:
        if self._mode == "slow":
            await asyncio.sleep(self._slow_delay_seconds)
        elif self._mode == "timeout":
            raise GatewayTimeoutError("Simulated timeout from FakeProvider")
        elif self._mode == "rate_limit":
            raise GatewayRateLimitError("Simulated HTTP 429 rate limit from FakeProvider")

    async def generate(
        self,
        call: ModelCall,
        messages: Sequence[ChatMessage],
        max_output_tokens: int,
    ) -> Generation:
        """Generate deterministic structured JSON, rewrite output, or guarded citation answers."""
        _ = (call, max_output_tokens)
        await self._apply_mode_behavior()

        user_prompt = next((m.content for m in reversed(messages) if m.role == "user"), "")
        q_match = _QUESTION_RE.search(user_prompt)
        q_text = q_match.group(1).strip() if q_match else user_prompt[:80]
        if self._mode == "hallucinated_citation":
            payload: dict[str, object] = {
                "status": "answered",
                "answer": "Simulated hallucinated answer citing non-existent evidence.",
                "cited_evidence_ids": ["E999"],
            }
        elif "<answer_mode>hybrid_general</answer_mode>" in user_prompt:
            payload = {
                "status": "general_knowledge",
                "answer": f"（通用汽车知识补充）针对问题「{q_text}」的行业通用分析与建议。",
                "cited_evidence_ids": [],
            }
        elif user_prompt.startswith("<vehicle_plan>"):
            steps = []
            if re.search("查定|车况|里程|健康|SOH|综合评估|检测", user_prompt, re.I):
                steps.append("lookup_vin_inspection")
            if re.search("成交|行情|综合评估|调价|保留价|底价", user_prompt):
                steps.append("query_auction_deal_summary")
            if re.search("理赔|索赔|综合评估|工单", user_prompt):
                steps.append("query_warranty_claims")
            if re.search("交割|缺件|待收", user_prompt):
                steps.append("query_delivery_status")
            if re.search("调价|保留价|底价", user_prompt) and re.search(
                "调价|调整|下调|上调|改为|调至|降至|提至", user_prompt
            ):
                steps.append("adjust_vehicle_reserve_price")
            if "工单" in user_prompt and re.search(
                "申请|创建|开具|开一|发起|提交|生成|安排|新建|拟|起草", user_prompt
            ):
                steps.append("create_after_sales_work_order")
            payload = {"steps": steps}
        elif user_prompt.startswith("<claim_checks>"):
            priority = ("pending", "recheck", "duplicate", "amount")
            payload = {"first": next((k for k in priority if f'"{k}"' in user_prompt), "policy")}
        elif "<text2sql_schema>" in user_prompt:
            payload = self._deterministic_text2sql(q_text)
        elif "<agent_tools>" in user_prompt:
            inst_match = re.search(r"<instruction>([\s\S]*?)</instruction>", user_prompt)
            inst_text = inst_match.group(1).strip() if inst_match else user_prompt[:120]
            payload = self._deterministic_agent(inst_text)
        elif "<rewrite_history>" in user_prompt:
            payload = self._deterministic_rewrite(user_prompt)
        elif "<untrusted_evidence" in user_prompt:
            payload = self._deterministic_grounded_qa(user_prompt)
            if (
                "<answer_mode>hybrid</answer_mode>" in user_prompt
                and payload.get("status") == "insufficient_evidence"
            ):
                payload = {
                    "status": "general_knowledge",
                    "answer": (
                        f"（通用汽车知识补充）知识库暂无对应内部文档，"
                        f"基于汽车行业通用知识说明：{q_text}"
                    ),
                    "cited_evidence_ids": [],
                }
        else:
            payload = {
                "status": "answered",
                "answer": f"FakeProvider synthetic response for: {user_prompt[:80]}",
                "cited_evidence_ids": ["E1"],
            }

        input_tokens = max(1, sum(len(m.content) for m in messages) // 4)
        text = json.dumps(payload, ensure_ascii=False)
        output_tokens = max(1, len(text) // 4)
        return Generation(
            text=text,
            model_revision=self._model_revision,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    async def ocr_image(
        self,
        call: ModelCall,
        image_png_bytes: bytes,
        prompt: str,
        max_output_tokens: int = 4096,
    ) -> Generation:
        """Return deterministic Vision OCR Markdown text for offline tests and probes."""
        _ = (call, max_output_tokens)
        await self._apply_mode_behavior()
        text = (
            "# 扫描件 OCR 识别文本（Gateway Vision OCR）\n\n"
            "## 车辆查定与交割凭证\n"
            "- 车架号：LSVAM2026E9000101\n"
            "- 查验结论：已完成 168 项查定检测，交割单据与登记证书齐全。\n"
        )
        input_tokens = max(64, len(prompt) // 2 + len(image_png_bytes) // 256)
        output_tokens = max(32, len(text) // 3)
        return Generation(
            text=text,
            model_revision=self._model_revision,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    def _deterministic_text2sql(self, question: str) -> dict[str, object]:
        q_low = question.lower()
        for forbidden in ("users", "auth_sessions", "pg_tables", "pg_roles", "drop ", "delete "):
            if forbidden in q_low:
                return {
                    "status": "rejected",
                    "sql": "",
                    "explanation": "请求涉及非授权表或破坏性操作，已被 Text2SQL 安全策略拒绝。",
                }
        if "理赔" in question or "索赔" in question or "质保" in question:
            if "类别" in question or "分类" in question:
                return {
                    "status": "ok",
                    "sql": (
                        "SELECT claim_category, COUNT(*) AS claim_count, "
                        "ROUND(SUM(claim_amount_yuan)::numeric, 2) AS total_amount_yuan "
                        "FROM v_analytics_warranty_claims GROUP BY claim_category "
                        "ORDER BY total_amount_yuan DESC"
                    ),
                    "explanation": "按理赔类别汇总索赔单数与累计理赔金额。",
                }
            if "车型" in question:
                return {
                    "status": "ok",
                    "sql": (
                        "SELECT model_name, COUNT(*) AS claim_count, "
                        "ROUND(MAX(claim_amount_yuan)::numeric, 2) AS max_claim_yuan "
                        "FROM v_analytics_warranty_claims GROUP BY model_name "
                        "ORDER BY claim_count DESC"
                    ),
                    "explanation": "按车型统计售后理赔总次数与最高单笔金额。",
                }
            return {
                "status": "ok",
                "sql": (
                    "SELECT claim_no, vin, model_name, claim_category, "
                    "claim_amount_yuan, status, reported_at "
                    "FROM v_analytics_warranty_claims "
                    "WHERE claim_amount_yuan > 5000 ORDER BY claim_amount_yuan DESC"
                ),
                "explanation": "查询理赔金额大于 5000 元的质保理赔记录。",
            }
        if any(
            k in question or k in q_low
            for k in ("电池", "soh", "库存", "库龄", "燃料", "上海")
        ):
            if "soh" in q_low or "85%" in question:
                return {
                    "status": "ok",
                    "sql": (
                        "SELECT vin, model_name, fuel_type, battery_soh, "
                        "reserve_price_yuan, region, status "
                        "FROM v_analytics_vehicle_inventory "
                        "WHERE battery_soh IS NOT NULL AND battery_soh < 85 "
                        "ORDER BY battery_soh ASC"
                    ),
                    "explanation": "筛选电池健康度 SOH 低于 85% 的新能源库存车辆。",
                }
            if "燃料" in question:
                return {
                    "status": "ok",
                    "sql": (
                        "SELECT fuel_type, COUNT(*) AS vehicle_count, "
                        "ROUND(AVG(reserve_price_yuan)::numeric, 2) AS avg_reserve_price "
                        "FROM v_analytics_vehicle_inventory GROUP BY fuel_type "
                        "ORDER BY vehicle_count DESC"
                    ),
                    "explanation": "按燃料类型统计车辆数量与平均保留价。",
                }
            if "库龄" in question:
                return {
                    "status": "ok",
                    "sql": (
                        "SELECT vin, model_name, condition_grade, inventory_days, region, status "
                        "FROM v_analytics_vehicle_inventory WHERE inventory_days > 20 "
                        "ORDER BY inventory_days DESC"
                    ),
                    "explanation": "列出库龄超过 20 天的车辆及地区评级信息。",
                }
            if "上海" in question:
                return {
                    "status": "ok",
                    "sql": (
                        "SELECT vin, brand, model_name, condition_grade, "
                        "reserve_price_yuan, status "
                        "FROM v_analytics_vehicle_inventory WHERE region = '上海' "
                        "ORDER BY reserve_price_yuan DESC"
                    ),
                    "explanation": "统计上海地区车辆并按保留价降序排列。",
                }
        if "流拍" in question or "取消" in question or "unsold" in q_low or "cancelled" in q_low:
            return {
                "status": "ok",
                "sql": (
                    "SELECT deal_no, vin, model_name, region, reserve_price_yuan, "
                    "deal_status, deal_date "
                    "FROM v_analytics_auction_deals "
                    "WHERE deal_status IN ('unsold', 'cancelled') ORDER BY deal_date DESC"
                ),
                "explanation": "查询流拍或取消状态的拍卖记录。",
            }
        if "品牌" in question:
            return {
                "status": "ok",
                "sql": (
                    "SELECT brand, COUNT(*) AS completed_deals, "
                    "ROUND(SUM(final_price_yuan)::numeric, 2) AS total_amount_yuan, "
                    "ROUND(AVG(delivery_days)::numeric, 2) AS avg_delivery_days "
                    "FROM v_analytics_auction_deals WHERE deal_status = 'completed' "
                    "GROUP BY brand ORDER BY total_amount_yuan DESC"
                ),
                "explanation": "按品牌统计拍卖成交总金额与平均交割天数。",
            }
        return {
            "status": "ok",
            "sql": (
                "SELECT region, COUNT(*) AS deal_count, "
                "ROUND(AVG(final_price_yuan)::numeric, 2) AS avg_final_price_yuan "
                "FROM v_analytics_auction_deals WHERE deal_status = 'completed' "
                "GROUP BY region ORDER BY deal_count DESC"
            ),
            "explanation": "统计各城市已成交拍卖台次与平均成交价。",
        }

    def _deterministic_agent(self, instruction: str) -> dict[str, object]:
        vin_match = re.search(r"(?<![A-Z0-9])L[A-Z0-9]{15,17}(?![A-Z0-9])", instruction.upper())
        vin = vin_match.group(0) if vin_match else "LSVAM2026E9000101"
        if "工单" in instruction:
            cost_match = re.search(r"(\d+(?:\.\d+)?)\s*元", instruction)
            cost = float(cost_match.group(1)) if cost_match else 3500.0
            prio = "high" if ("高" in instruction or "紧急" in instruction) else "normal"
            return {
                "status": "ok",
                "tool_name": "create_after_sales_work_order",
                "arguments": {
                    "vin": vin,
                    "issue_type": (
                        "battery_check"
                        if ("电" in instruction or "SOH" in instruction.upper())
                        else "reconditioning"
                    ),
                    "priority": prio,
                    "description": instruction[:200],
                    "estimated_cost_yuan": cost,
                },
                "summary": f"为车辆 {vin} 申请创建售后整备/检测工单（预估费用 ¥{cost:.0f}）",
            }
        if re.search("保留价|调价|底价", instruction):
            target = re.search(
                r"(?:调整|改|设|调价|上调|下调|调|降|提)(?:底价|保留价)?"
                r"(?:至|到|为)\s*(\d+(?:\.\d+)?)\s*(万?)元",
                instruction,
            )
            if (
                not vin_match
                or not target
                or len(re.findall(r"\d\s*万?元", instruction)) != 1
                or re.search("不要|不调|取消|禁止|是否|能否|[?？]", instruction)
            ):
                return {"status": "rejected", "summary": "请明确车辆 VIN 和唯一的调价目标金额。"}
            new_price = float(target[1]) * (10000 if target[2] else 1)
            return {
                "status": "ok",
                "tool_name": "adjust_vehicle_reserve_price",
                "arguments": {
                    "vin": vin,
                    "new_reserve_price_yuan": new_price,
                    "reason": instruction[:150],
                },
                "summary": f"申请将车辆 {vin} 拍卖保留价调整为 ¥{new_price:,.0f}",
            }
        if any(k in instruction for k in ("交割", "过户", "缺件")):
            deal_match = re.search(r"\bDEAL-[A-Z0-9-]+\b", instruction, re.I)
            delivery_status = (
                "overdue"
                if "逾期" in instruction
                else "missing"
                if "缺件" in instruction
                else "unpaid"
                if ("未收" in instruction or "待收" in instruction)
                else "today"
                if "今日到期" in instruction
                else None
            )
            return {
                "status": "ok",
                "tool_name": "query_delivery_status",
                "arguments": {
                    "deal_no": deal_match.group(0).upper() if deal_match else None,
                    "vin": vin if vin_match else None,
                    "status": delivery_status,
                },
                "summary": "查询项目交割台账与缺件进度",
            }
        if "理赔" in instruction or "索赔" in instruction:
            return {
                "status": "ok",
                "tool_name": "query_warranty_claims",
                "arguments": {"vin": vin if vin_match else None},
                "summary": "查询项目售后质保理赔明细",
            }
        if "成交" in instruction or "汇总" in instruction or re.search(
            r"拍卖结果|统计.*拍卖", instruction
        ):
            return {
                "status": "ok",
                "tool_name": "query_auction_deal_summary",
                "arguments": {},
                "summary": "按地区与燃料类型汇总拍卖成交数据",
            }
        return {
            "status": "ok",
            "tool_name": "lookup_vin_inspection",
            "arguments": {"vin": vin},
            "summary": f"查询车辆 {vin} 的查定车况与电池 SOH 档案",
        }

    def _deterministic_rewrite(self, prompt: str) -> dict[str, object]:
        hist_match = _REWRITE_HISTORY_RE.search(prompt)
        curr_match = _CURR_QUERY_RE.search(prompt)
        history = hist_match.group(1).strip() if hist_match else ""
        current = curr_match.group(1).strip() if curr_match else prompt.strip()
        if not history:
            return {"rewritten_query": current}
        # Prefer entities from the preceding user question over generated citations and numbers.
        user_questions = re.findall(r"^user: (.+)$", history, flags=re.MULTILINE)
        prior = user_questions[-1] if user_questions else ""
        hist_codes = [
            word for word in _CODE_OR_WORD_RE.findall(prior) if _IDENTIFIER_RE.fullmatch(word)
        ]
        hist_keywords = (
            "拍卖",
            "交割",
            "过户",
            "保修",
            "质保",
            "违约金",
            "电池",
            "电机",
            "检测",
            "保险",
        )
        hist_cjk = [kw for kw in hist_keywords if kw in prior and kw not in current]
        hints = [tok for tok in dict.fromkeys([*hist_codes, *hist_cjk]) if tok not in current]
        rewritten = f"{' '.join(hints[:4])} {current}".strip() if hints else current
        return {"rewritten_query": rewritten}

    def _deterministic_grounded_qa(self, prompt: str) -> dict[str, object]:
        q_match = _QUESTION_RE.search(prompt)
        question = q_match.group(1).strip() if q_match else prompt
        # Split at question fillers so adjacent words don't form spurious bigrams.
        normalized = re.sub(r"几天|几小时|必须|哪些|需要|怎么", " ", question)
        q_terms = _extract_query_terms(re.sub(r"缴清|付清", " 支付 ", normalized))
        evidences = _EVIDENCE_RE.findall(prompt)
        if not evidences or not q_terms:
            return {
                "status": "insufficient_evidence",
                "answer": "知识库中未检索到足够依据，无法确认答案。",
                "cited_evidence_ids": [],
            }

        q_codes = {
            term.rstrip(".") for term in q_terms if _IDENTIFIER_RE.fullmatch(term.rstrip("."))
        }
        scored: list[tuple[int, float, str, str]] = []
        for ev_id, ev_body in evidences:
            # Strip metadata header line when scoring content sentences
            parts = ev_body.strip().split("\n", 1)
            body = parts[1] if len(parts) > 1 else parts[0]
            codes = parts[0].partition(" | codes=")[2].lower().split(",")
            body_codes = {s.rstrip(".") for s in _CODE_OR_WORD_RE.findall(body.lower())}
            matched_codes = q_codes.intersection(body_codes.union(codes))
            if q_codes and not matched_codes:
                continue
            matched = _matching_terms(body, q_terms)
            if q_codes and not (matched - q_codes) and not q_codes.intersection(body_codes):
                continue
            matched.update(matched_codes)
            overlap = sum(3 if _CODE_OR_WORD_RE.fullmatch(term) else 1 for term in matched)
            coverage = len(matched) / len(q_terms)
            scored.append((overlap, coverage, ev_id, body))

        if not scored:
            return {
                "status": "insufficient_evidence",
                "answer": "知识库中未检索到与问题型号或条件匹配的依据，无法作答。",
                "cited_evidence_ids": [],
            }
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        best_score, best_cov, best_id, best_body = scored[0]
        if best_score < 2 or best_cov < 0.28:
            return {
                "status": "insufficient_evidence",
                "answer": "知识库中未检索到与问题直接匹配的依据，无法作答。",
                "cited_evidence_ids": [],
            }

        # Check conflict markers across top evidences
        if len(scored) >= 2 and scored[1][0] >= best_score - 1:
            second_body = scored[1][3]
            days_1 = set(re.findall(r"\d+\s*个?(?:工作日|自然日|天)", best_body))
            days_2 = set(re.findall(r"\d+\s*个?(?:工作日|自然日|天)", second_body))
            if days_1 and days_2 and days_1.isdisjoint(days_2) and (
                "交割" in question or "违约" in question or "时限" in question
            ):
                return {
                    "status": "insufficient_evidence",
                    "answer": "检测到多条依据存在时限冲突，请核实适用版本后重试。",
                    "cited_evidence_ids": [],
                }

        # Select clean content lines matching query terms
        summary = " ".join(_answer_lines(best_body, q_terms))[:350]
        if not summary:
            return {
                "status": "insufficient_evidence",
                "answer": "知识库中未检索到与问题直接匹配的正文，无法作答。",
                "cited_evidence_ids": [],
            }
        return {
            "status": "answered",
            "answer": f"根据已发布资料[{best_id}]：{summary}",
            "cited_evidence_ids": [best_id],
        }

    async def embed(
        self,
        call: ModelCall,
        texts: Sequence[str],
        purpose: Literal["document", "query"],
    ) -> Sequence[Sequence[float]]:
        """Produce deterministic non-zero unit-norm vectors supporting semantic overlap."""
        _ = call
        await self._apply_mode_behavior()
        return [self._deterministic_unit_vector(f"{purpose}:{item}") for item in texts]

    async def rank(
        self,
        call: ModelCall,
        query: str,
        passages: Sequence[str],
    ) -> Sequence[int]:
        """Rank passages deterministically by automotive bigram/code overlap then index."""
        _ = call
        await self._apply_mode_behavior()
        q_terms = _extract_query_terms(query)
        q_chars = set(query.lower())

        def _score(idx: int) -> tuple[int, int, int]:
            p = passages[idx]
            p_terms = _extract_query_terms(p)
            term_hits = len(q_terms & p_terms)
            char_hits = len(q_chars & set(p.lower()))
            return (-term_hits, -char_hits, idx)

        return sorted(range(len(passages)), key=_score)

    def _deterministic_unit_vector(self, seed_text: str) -> list[float]:
        tokens = _extract_semantic_tokens(seed_text)
        if not tokens:
            return self._fallback_hash_vector(seed_text)

        accum = [0.0] * self._dimension
        for tok in tokens:
            digest = hashlib.sha256(tok.encode()).digest()
            weight = 2.0 if _CODE_OR_WORD_RE.fullmatch(tok) else 1.0
            for slot in range(0, 16, 4):
                raw_slot = int.from_bytes(digest[slot : slot + 4], "big", signed=False)
                bucket = raw_slot % self._dimension
                sign = 1.0 if (digest[slot] & 1) == 0 else -1.0
                accum[bucket] += sign * weight

        norm = math.sqrt(sum(v * v for v in accum))
        if norm < 1e-9:
            return self._fallback_hash_vector(seed_text)
        return [round(v / norm, 6) for v in accum]

    def _fallback_hash_vector(self, seed_text: str) -> list[float]:
        raw_values: list[float] = []
        counter = 0
        while len(raw_values) < self._dimension:
            digest = hashlib.sha256(f"{seed_text}:{counter}".encode()).digest()
            for idx in range(0, len(digest), 4):
                if len(raw_values) >= self._dimension:
                    break
                chunk = int.from_bytes(digest[idx : idx + 4], "big", signed=False)
                raw_values.append((chunk / 2147483647.5) - 1.0)
            counter += 1

        norm = math.sqrt(sum(v * v for v in raw_values))
        if norm < 1e-9:
            raw_values[0] = 1.0
            norm = 1.0
        return [round(v / norm, 6) for v in raw_values]
