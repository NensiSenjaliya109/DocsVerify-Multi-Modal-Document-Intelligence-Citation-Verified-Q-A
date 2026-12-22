# Automated Q&A Evaluation Report

**Score:** 12/12 passed (100.0%)

| # | Test Case | Type | Strategy | Latency | Result | Detail |
|---|---|---|---|---|---|---|
| 1 | Revenue for a specific year | numerical | hybrid | 65ms | **PASS** | verified_claims=6, content_match=True |
| 2 | R&D expenses | numerical | hybrid | 31ms | **PASS** | verified_claims=6, content_match=True |
| 3 | Year-over-year numerical comparison | comparison | sql | 27ms | **PASS** | verified_claims=7, content_match=True |
| 4 | Comparison across multiple companies | comparison | sql | 27ms | **PASS** | verified_claims=6, content_match=True |
| 5 | Supply chain risks | semantic | vector | 14ms | **PASS** | verified_claims=4, content_match=True |
| 6 | Cybersecurity risks | semantic | vector | 17ms | **PASS** | verified_claims=4, content_match=True |
| 7 | Operating cost factors | hybrid | hybrid | 36ms | **PASS** | verified_claims=6, content_match=True |
| 8 | Operating margin | numerical | hybrid | 32ms | **PASS** | verified_claims=7, content_match=True |
| 9 | Risk summary | semantic | vector | 19ms | **PASS** | verified_claims=4, content_match=True |
| 10 | Absent / out-of-domain question | unanswerable | none | 1ms | **PASS** | Correctly refused insufficient/out-of-domain question |
| 11 | Missing-year trap refusal | numerical | hybrid | 13ms | **PASS** | Correctly refused insufficient/out-of-domain question |
| 12 | Unknown-company trap refusal | numerical | hybrid | 2ms | **PASS** | Correctly refused insufficient/out-of-domain question |