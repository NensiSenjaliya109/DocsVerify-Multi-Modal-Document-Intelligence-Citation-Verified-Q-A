# Automated Q&A Evaluation Report

**Score:** 10/10 passed (100.0%)

| # | Test Case | Type | Strategy | Latency | Result | Detail |
|---|---|---|---|---|---|---|
| 1 | Revenue for a specific year | numerical | hybrid | 78ms | **PASS** | verified_claims=6, content_match=True |
| 2 | R&D expenses | numerical | hybrid | 46ms | **PASS** | verified_claims=6, content_match=True |
| 3 | Year-over-year numerical comparison | comparison | sql | 31ms | **PASS** | verified_claims=7, content_match=True |
| 4 | Comparison across multiple companies | comparison | sql | 30ms | **PASS** | verified_claims=6, content_match=True |
| 5 | Supply chain risks | semantic | vector | 14ms | **PASS** | verified_claims=4, content_match=True |
| 6 | Cybersecurity risks | semantic | vector | 31ms | **PASS** | verified_claims=4, content_match=True |
| 7 | Operating cost factors | hybrid | hybrid | 30ms | **PASS** | verified_claims=6, content_match=True |
| 8 | Operating margin | numerical | hybrid | 30ms | **PASS** | verified_claims=7, content_match=True |
| 9 | Risk summary | semantic | vector | 32ms | **PASS** | verified_claims=4, content_match=True |
| 10 | Absent / out-of-domain question | unanswerable | none | 1ms | **PASS** | Correctly refused insufficient/out-of-domain question |