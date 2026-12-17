"""Section-aware document chunker with Markdown table header repetition."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.knowledge.protocols import ParsedBlock

_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[A-Za-z0-9._-]+|[^\s]")


@dataclass(frozen=True)
class ChunkCandidate:
    """Chunk payload ready for embedding generation and database insertion."""

    chunk_index: int
    page_start: int | None
    page_end: int | None
    section_path: str
    content: str
    token_count: int


def estimate_tokens(text: str) -> int:
    """Count automotive tokens across Chinese characters, model codes, and punctuation."""
    if not text.strip():
        return 0
    return len(_TOKEN_RE.findall(text))


def _tail_overlap_text(text: str, overlap_tokens: int) -> str:
    if overlap_tokens <= 0 or not text:
        return ""
    tokens = list(_TOKEN_RE.finditer(text))
    if not tokens:
        return ""
    start_idx = max(0, len(tokens) - overlap_tokens)
    return text[tokens[start_idx].start() :].strip()


def _merge_page_bounds(
    p1_start: int | None,
    p1_end: int | None,
    p2_start: int | None,
    p2_end: int | None,
) -> tuple[int | None, int | None]:
    starts = [p for p in (p1_start, p2_start) if p is not None]
    ends = [p for p in (p1_end, p2_end) if p is not None]
    return (min(starts) if starts else None, max(ends) if ends else None)


def _split_prose_segments(text: str, max_tokens: int) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    segments: list[str] = []
    for para in paragraphs:
        if estimate_tokens(para) <= max_tokens:
            segments.append(para)
            continue
        lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
        for ln in lines:
            if estimate_tokens(ln) <= max_tokens:
                segments.append(ln)
                continue
            # Hard character-safe split on very long unpunctuated lines
            step = max(200, max_tokens)
            for pos in range(0, len(ln), step):
                part = ln[pos : pos + step].strip()
                if part:
                    segments.append(part)
    return segments


def _chunk_table_block(
    block: ParsedBlock,
    *,
    max_tokens: int,
    start_index: int,
) -> list[ChunkCandidate]:
    lines = [ln.strip() for ln in block.content.splitlines() if ln.strip()]
    if len(lines) < 3:
        tok = max(1, estimate_tokens(block.content))
        return [
            ChunkCandidate(
                chunk_index=start_index,
                page_start=block.page_start,
                page_end=block.page_end,
                section_path=block.section_path or "",
                content=block.content.strip(),
                token_count=tok,
            )
        ]

    header_block = f"{lines[0]}\n{lines[1]}"
    header_tokens = estimate_tokens(header_block)
    data_rows = lines[2:]
    chunks: list[ChunkCandidate] = []
    current_rows: list[str] = []
    current_tokens = header_tokens

    for row in data_rows:
        row_tokens = estimate_tokens(row)
        if current_rows and (current_tokens + row_tokens > max_tokens):
            content = "\n".join([header_block, *current_rows])
            chunks.append(
                ChunkCandidate(
                    chunk_index=start_index + len(chunks),
                    page_start=block.page_start,
                    page_end=block.page_end,
                    section_path=block.section_path or "",
                    content=content,
                    token_count=max(1, estimate_tokens(content)),
                )
            )
            current_rows = [row]
            current_tokens = header_tokens + row_tokens
        else:
            current_rows.append(row)
            current_tokens += row_tokens

    if current_rows:
        content = "\n".join([header_block, *current_rows])
        chunks.append(
            ChunkCandidate(
                chunk_index=start_index + len(chunks),
                page_start=block.page_start,
                page_end=block.page_end,
                section_path=block.section_path or "",
                content=content,
                token_count=max(1, estimate_tokens(content)),
            )
        )
    return chunks


def chunk_parsed_blocks(
    blocks: Sequence[ParsedBlock],
    *,
    target_tokens: int = 600,
    max_tokens: int = 800,
    overlap_tokens: int = 100,
) -> list[ChunkCandidate]:
    """Chunk prose with 80-120 token overlap and split tables with repeated headers."""
    chunks: list[ChunkCandidate] = []
    buf_parts: list[str] = []
    buf_tokens = 0
    buf_section = ""
    buf_page_start: int | None = None
    buf_page_end: int | None = None

    def _flush_prose() -> None:
        nonlocal buf_parts, buf_tokens, buf_section, buf_page_start, buf_page_end
        if not buf_parts:
            return
        content = "\n\n".join(buf_parts).strip()
        if content:
            chunks.append(
                ChunkCandidate(
                    chunk_index=len(chunks),
                    page_start=buf_page_start,
                    page_end=buf_page_end,
                    section_path=buf_section,
                    content=content,
                    token_count=max(1, estimate_tokens(content)),
                )
            )
        buf_parts = []
        buf_tokens = 0
        buf_page_start = None
        buf_page_end = None

    for block in blocks:
        section = (block.section_path or "").strip()
        if block.is_table:
            _flush_prose()
            table_chunks = _chunk_table_block(
                block,
                max_tokens=max_tokens,
                start_index=len(chunks),
            )
            chunks.extend(table_chunks)
            continue

        segments = _split_prose_segments(block.content, max_tokens=max_tokens)
        for seg in segments:
            seg_tokens = estimate_tokens(seg)
            if buf_parts and buf_section != section:
                _flush_prose()
                buf_section = section
            elif not buf_parts:
                buf_section = section

            if buf_parts and (buf_tokens + seg_tokens > target_tokens):
                prev_text = "\n\n".join(buf_parts)
                _flush_prose()
                overlap = _tail_overlap_text(prev_text, overlap_tokens)
                if overlap and (estimate_tokens(overlap) + seg_tokens <= max_tokens):
                    buf_parts.append(overlap)
                    buf_tokens = estimate_tokens(overlap)
                    buf_section = section
                    buf_page_start, buf_page_end = block.page_start, block.page_end

            buf_parts.append(seg)
            buf_tokens += seg_tokens
            buf_page_start, buf_page_end = _merge_page_bounds(
                buf_page_start, buf_page_end, block.page_start, block.page_end
            )

    _flush_prose()
    return chunks
