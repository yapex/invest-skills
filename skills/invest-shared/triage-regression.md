# L1 溯源门回归入口

> **极简留壳（零断链）**。样本与词表保留在 `examples/triage_samples-tencent-q3.md` 与 `examples/triage_lexicon-tencent.txt`。

```bash
cd skills/invest-shared
python3 scripts/triage_check.py --selftest --txt q3=<q3.txt> --txt h1=<h1.txt> --txt q1=<q1.txt> --txt transcript=<call.md> --lexicon ./examples/triage_lexicon-tencent.txt
python3 scripts/triage_check.py --samples ./examples/triage_samples-tencent-q3.md --txt ... --lexicon ./examples/triage_lexicon-tencent.txt
python3 scripts/record_audit_metrics.py --report
```
