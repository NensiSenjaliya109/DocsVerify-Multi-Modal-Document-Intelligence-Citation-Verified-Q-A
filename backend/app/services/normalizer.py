"""Text normalization and structure-aware chunking with bounding box preservation."""

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


WHITESPACE_RE = re.compile(r"[ \t]+")
MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def normalize_text(text: str) -> str:
    if not text:
        return ""
    cleaned = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "\n".join(WHITESPACE_RE.sub(" ", line).strip() for line in cleaned.splitlines())
    cleaned = MULTI_NEWLINE_RE.sub("\n\n", cleaned).strip()
    return cleaned


def estimate_token_count(text: str) -> int:
    if not text:
        return 0
    return max(1, int(len(text.split()) * 1.3))


def merge_bboxes(bboxes: List[Optional[List[float]]]) -> Optional[List[float]]:
    valid = [b for b in bboxes if b and len(b) == 4]
    if not valid:
        return None
    return [
        round(min(b[0] for b in valid), 2),
        round(min(b[1] for b in valid), 2),
        round(max(b[2] for b in valid), 2),
        round(max(b[3] for b in valid), 2),
    ]


@dataclass
class ChunkCandidate:
    chunk_index: int
    source_type: str  # text | table | figure
    content: str
    normalized_content: str
    bbox: Optional[List[float]]
    extraction_method: str
    confidence_score: Optional[float]
    token_count: int
    metadata_json: Dict[str, Any]


def chunk_page_blocks(
    blocks: List[Dict[str, Any]],
    fallback_text: str,
    extraction_method: str,
    confidence_score: Optional[float],
    max_chars: int = 900,
) -> List[ChunkCandidate]:
    """Group reading-order layout blocks into coherent chunks preserving union bounding boxes."""
    chunks: List[ChunkCandidate] = []
    if not blocks:
        norm = normalize_text(fallback_text)
        if not norm:
            return []
        for idx, start in enumerate(range(0, len(norm), max_chars)):
            piece = norm[start : start + max_chars].strip()
            if piece:
                chunks.append(ChunkCandidate(
                    chunk_index=idx,
                    source_type="text",
                    content=piece,
                    normalized_content=piece.lower(),
                    bbox=None,
                    extraction_method=extraction_method,
                    confidence_score=confidence_score,
                    token_count=estimate_token_count(piece),
                    metadata_json={},
                ))
        return chunks

    buf_texts: List[str] = []
    buf_bboxes: List[Optional[List[float]]] = []
    buf_len = 0

    def flush():
        nonlocal buf_texts, buf_bboxes, buf_len
        if not buf_texts:
            return
        combined = normalize_text("\n\n".join(buf_texts))
        if combined:
            chunks.append(ChunkCandidate(
                chunk_index=len(chunks),
                source_type="text",
                content=combined,
                normalized_content=combined.lower(),
                bbox=merge_bboxes(buf_bboxes),
                extraction_method=extraction_method,
                confidence_score=confidence_score,
                token_count=estimate_token_count(combined),
                metadata_json={"block_count": len(buf_texts)},
            ))
        buf_texts = []
        buf_bboxes = []
        buf_len = 0

    for blk in blocks:
        txt = normalize_text(blk.get("text", ""))
        if not txt:
            continue
        bbox = blk.get("bbox")
        if buf_len + len(txt) > max_chars and buf_texts:
            flush()
        buf_texts.append(txt)
        buf_bboxes.append(bbox)
        buf_len += len(txt)
    flush()
    return chunks


def format_table_as_text(title: Optional[str], headers: List[str], rows: List[List[str]]) -> str:
    """Serialize a structured table into searchable Markdown-like text."""
    lines: List[str] = []
    if title:
        lines.append(f"Table: {title}")
    if headers:
        lines.append(" | ".join(headers))
        lines.append(" | ".join(["---"] * len(headers)))
    for r in rows:
        lines.append(" | ".join(r))
    return "\n".join(lines).strip()
