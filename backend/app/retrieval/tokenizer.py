"""Automotive Chinese tokenizer with code/model-year dual-write protection and stopwords."""

from __future__ import annotations

import re

TOKENIZER_VERSION = "auto_tok_v1"

AUTOMOTIVE_LEXICON: tuple[str, ...] = tuple(
    sorted(
        {
            "机动车登记证书",
            "二手车销售统一发票",
            "购置税完税证明",
            "认证二手车",
            "前驱动电机",
            "三元锂电池",
            "智能域控制器",
            "动力总成",
            "拍卖交割",
            "交割确认函",
            "违约保证金",
            "逾期违约金",
            "过户材料",
            "机动车",
            "行驶证",
            "交强险",
            "商业险",
            "车损险",
            "第三方责任险",
            "新能源",
            "免税标识",
            "驱动电机",
            "电池包",
            "续航里程",
            "质保周期",
            "质保期",
            "延保政策",
            "基础保修",
            "结构件",
            "事故车",
            "涉水车",
            "火烧车",
            "漆膜仪",
            "检测报告",
            "年检期内",
            "营业执照",
            "身份证",
            "授权书",
            "工作日",
            "自然日",
            "违约金",
            "保证金",
            "服务费",
            "过户费",
            "成交价",
            "交割",
            "过户",
            "拍卖",
            "弃拍",
            "调拨",
            "面签",
            "抵押",
            "查封",
            "理赔",
            "退车",
            "质保",
            "保修",
            "保险",
            "检测",
            "维修",
            "零配件",
            "料号",
            "款型",
            "车型",
            "客服",
        },
        key=len,
        reverse=True,
    )
)

CHINESE_STOPWORDS: frozenset[str] = frozenset(
    {
        "的",
        "了",
        "吗",
        "呢",
        "吧",
        "在",
        "是",
        "有",
        "和",
        "与",
        "及",
        "或",
        "按",
        "对",
        "为",
        "由",
        "将",
        "并",
        "被",
        "如果",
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
        "应该",
        "关于",
        "一下",
        "这个",
        "那个",
        "哪个",
        "其中",
        "以及",
        "或者",
    }
)

_MODEL_YEAR_RE = re.compile(r"(?:\d{4}款|[A-Za-z0-9][A-Za-z0-9._-]{1,63})")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_CLEAN_TS_TOKEN_RE = re.compile(r"^[A-Za-z0-9\u4e00-\u9fff._-]+$")


def _segment_cjk_run(run: str) -> list[str]:
    tokens: list[str] = []
    idx = 0
    n = len(run)
    while idx < n:
        matched_word: str | None = None
        for word in AUTOMOTIVE_LEXICON:
            if run.startswith(word, idx):
                matched_word = word
                break
        if matched_word is not None:
            if matched_word not in CHINESE_STOPWORDS:
                tokens.append(matched_word)
                # Also emit 2-char sub-terms for long compound terms
                if len(matched_word) >= 4:
                    for j in range(len(matched_word) - 1):
                        sub = matched_word[j : j + 2]
                        if sub not in CHINESE_STOPWORDS:
                            tokens.append(sub)
            idx += len(matched_word)
            continue

        # Fallback: 2-char sliding bigram when possible, preserving single char if uncovered
        if idx + 2 <= n:
            bg = run[idx : idx + 2]
            if bg not in CHINESE_STOPWORDS:
                tokens.append(bg)
        if run[idx] not in CHINESE_STOPWORDS and len(run) == 1:
            tokens.append(run[idx])
        idx += 1
    return tokens


def tokenize_automotive_text(text: str) -> list[str]:
    """Produce dual-written automotive search tokens preserving codes, model years, and terms."""
    if not text.strip():
        return []
    tokens: list[str] = []

    # 1. Regex dual-write protection for model codes, part numbers, VINs, and model years
    for m in _MODEL_YEAR_RE.finditer(text):
        raw_code = m.group(0).lower()
        tokens.append(raw_code)
        if raw_code.endswith("款") and len(raw_code) > 1:
            tokens.append(raw_code[:-1])
        for part in re.split(r"[-._]", raw_code):
            if len(part) >= 2 and part != raw_code:
                tokens.append(part)

    # 2. Automotive lexicon + bigram segmentation across CJK spans
    for m in _CJK_RUN_RE.finditer(text):
        tokens.extend(_segment_cjk_run(m.group(0)))

    return tokens


def format_search_document(section_path: str, content: str) -> str:
    """Render normalized whitespace-separated search document string for PostgreSQL simple TSV."""
    combined = f"{section_path} {content}".strip()
    tokens = tokenize_automotive_text(combined)
    if not tokens:
        return combined
    return f"{combined} {' '.join(tokens)}"


def build_tsquery_expression(query: str) -> str:
    """Build safe OR-joined PostgreSQL to_tsquery('simple', ...) expression from query text."""
    raw_tokens = tokenize_automotive_text(query)
    safe_unique: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        clean = tok.strip()
        if not clean or clean in CHINESE_STOPWORDS:
            continue
        if not _CLEAN_TS_TOKEN_RE.match(clean):
            continue
        # Escape tsquery metacharacters if any
        safe = clean.replace("'", "")
        if safe and safe not in seen:
            seen.add(safe)
            safe_unique.append(f"'{safe}'")
    if not safe_unique:
        return ""
    return " | ".join(safe_unique[:24])
