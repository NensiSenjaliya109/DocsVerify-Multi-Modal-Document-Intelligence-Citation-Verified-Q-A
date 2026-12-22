"""Deterministic question classifier routing queries to vector, SQL, or hybrid retrieval."""

import re
from dataclasses import dataclass, field
from typing import List

COMPARISON_TERMS = re.compile(
    r"\b(compare|comparison|versus|vs\.?|difference between|year-over-year|yoy|growth|change from|higher than|lower than|across|between)\b",
    re.IGNORECASE,
)
NUMERICAL_TERMS = re.compile(
    r"\b(revenue|sales|income|profit|margin|expense|expenses|r&d|research and development|cost|costs|operating margin|net income|eps|earnings|total|amount|how much|percentage|ratio|figure|table|capex|cash flow|debt|assets|liabilities|market cap|market capitalization|capitalization|return|returns|cik|sic)\b",
    re.IGNORECASE,
)
SEMANTIC_TERMS = re.compile(
    r"\b(risk|risks|supply chain|cybersecurity|security|strategy|factors|describe|explain|summarize|summary|overview|policy|impact|challenges|why|how does|what are the main)\b",
    re.IGNORECASE,
)
OUT_OF_DOMAIN_TERMS = re.compile(
    r"\b(weather|recipe|bitcoin price today|stock price tomorrow|president of|capital of|who won the|world cup|football|cricket|movie|song|poem|joke|personal phone|phone number|home address|email address|social security|password)\b",
    re.IGNORECASE,
)
YEAR_RE = re.compile(r"\b(20\d{2}|19\d{2})\b")


@dataclass
class ClassifiedQuery:
    question_type: str  # semantic | numerical | comparison | hybrid | unanswerable
    retrieval_strategy: str  # vector | sql | hybrid | none
    years: List[int] = field(default_factory=list)
    metrics: List[str] = field(default_factory=list)
    reason: str = ""


METRIC_KEYWORDS = [
    ("revenue", ["revenue", "total revenue", "net sales", "sales"]),
    ("r&d", ["r&d", "research and development", "research & development"]),
    ("operating_income", ["operating income", "operating profit"]),
    ("operating_margin", ["operating margin"]),
    ("operating_expenses", ["operating expenses", "operating cost", "opex"]),
    ("gross_margin", ["gross margin"]),
    ("gross_profit", ["gross profit"]),
    ("net_income", ["net income", "net profit"]),
    ("cost_of_revenue", ["cost of revenue", "cogs", "cost of sales"]),
    ("cash", ["cash", "cash equivalents"]),
    ("debt", ["total debt", "long-term debt", "debt"]),
    ("market_cap", ["market cap", "market capitalization", "capitalization"]),
    ("return", ["annual return", "252-day return", "60-day return", "20-day return", "post-filing return", "return"]),
    ("cik", ["cik"]),
    ("sic", ["sic"]),
]


def extract_metric_hints(question: str) -> List[str]:
    low = (question or "").lower()
    found: List[str] = []
    for canonical, aliases in METRIC_KEYWORDS:
        if any(a in low for a in aliases):
            found.append(canonical)
    return found


def classify_question(question: str) -> ClassifiedQuery:
    q = (question or "").strip()
    years = sorted({int(y) for y in YEAR_RE.findall(q)})
    metrics = extract_metric_hints(q)

    has_comp = bool(COMPARISON_TERMS.search(q))
    has_num = bool(NUMERICAL_TERMS.search(q)) or len(years) > 0
    has_sem = bool(SEMANTIC_TERMS.search(q))

    if OUT_OF_DOMAIN_TERMS.search(q) and not has_num and not metrics:
        return ClassifiedQuery(
            question_type="unanswerable",
            retrieval_strategy="none",
            years=years,
            metrics=metrics,
            reason="Question appears outside uploaded corporate/technical document domain.",
        )

    if has_comp and (has_num or len(years) >= 2):
        return ClassifiedQuery(
            question_type="comparison",
            retrieval_strategy="hybrid" if has_sem else "sql",
            years=years,
            metrics=metrics,
            reason="Comparative numerical query detected.",
        )
    if has_num and has_sem:
        return ClassifiedQuery(
            question_type="hybrid",
            retrieval_strategy="hybrid",
            years=years,
            metrics=metrics,
            reason="Question requires both structured numerical data and narrative context.",
        )
    if has_num or metrics:
        return ClassifiedQuery(
            question_type="numerical",
            retrieval_strategy="hybrid",  # SQL primary + vector fallback/context for completeness
            years=years,
            metrics=metrics,
            reason="Numerical/financial metric query detected.",
        )
    return ClassifiedQuery(
        question_type="semantic",
        retrieval_strategy="vector",
        years=years,
        metrics=metrics,
        reason="Narrative/semantic question detected.",
    )
