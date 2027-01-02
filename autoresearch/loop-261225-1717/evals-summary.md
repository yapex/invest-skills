## Evals Summary — loop (12 iterations + 2 Fork-and-Flush rounds)

### Key Metrics
- Total iterations: 12 (+ 4 fork branches, 2 fork-selects) | Kept: 3 main (Iter 7/9/10) + 2 fork-selects (4f2, 8f2) | Reverted: 9 (4 guard-blocked, 5 metric flat/worse)
- Starting metric: `2.272264` (`d3c1adc`) | Best metric: `2.380798` (`d507e7e`) | Improvement: `+0.108534` (`+4.78%`)
- Blind Holdout (CN+HK 16 stocks, untouched during loop): `2.903801 → 3.038273` (`+0.134472`, `+4.63%`), Verdict: **`KEEP`** (5/5 true)
- Fork wins by kind: Random `2/2` (`4f2` `5e5b96c` + `8f2` `c3267a7`), Guided `0/2` (though Guided R2 `a70bfda` `sell_cooldown_days=126` was orthogonally kept in Iter 9 for `+0.012598`)

### Trend Analysis
- Iter 1–4 (ungated intra-quarter stride 21/10/5/1): raw metric up (`+0.029967`), Guard **FAIL** (C-group `usIBM` falling-knife MDD `-14.4% → -29.5%`).
- Fork Round 1 (`4f2` Random): introduced `intra_quarter_fortress_only=True` + `stride=21` + `sell_cooldown_days=63` → **`2.307838`** (Guard PASS).
- Iter 5–8: `stabilize_close=True` & `max_anchor_age_days=45` hurt (`-0.029798`), while Iter 7 extreme-panic 3rd bullet (`<=0.85×heavy_line`, cd=10d, -8% step) lifted to **`2.323027`** (`+0.015189`, Guard PASS).
- Fork Round 2 (`8f2` Random): introduced 1-year persistent `FORTRESS` streak upgrading to daily `stride=1` + mid-zone `1.5` bullets → **`2.359934`** (`+0.036907`, Guard PASS).
- Iter 9–10: orthogonal `sell_cooldown_days=126` (`+0.012598`) + wider sell ladder `[1.0, 1.20, 1.40, 1.60]` (`+0.008266`) → **`2.380798`** (`d507e7e`, Guard PASS).
- Iter 11–12: `min_buy_cooldown_days=5` tied (`discard`); LOO Occam check verified every active parameter contributes `>=0.010897` on US train (`drop_mid_cap_1.5`: `-0.037793`, `drop_sell_cd_to_0`: `-0.024382`, `drop_sell_cd_to_63`: `-0.019059`, `drop_deep_3rd_bullet`: `-0.015567`, `drop_persist_stride1`: `-0.010897`) and `intra_quarter_fortress_only=True` prevents C-group blowup. Note: `HEAD` was reset to `autoresearch/incumbent` (`d507e7e`) after Iter 12 no-op commit quirk.

### Cross-Market & Cross-Ruler Validation
- US `V2_FCF`: geo `2.45/2.09 → 2.56/2.20`, trimmed-top1 `2.13/1.64 → 2.35/1.73`, B-group `0%` deployed, C-group MDD unchanged (`-14.4%`).
- US `V2_Combs15x`: avg `3.67/3.35 → 3.92/3.73`, geo `1.88/1.84 → 1.98/1.96`, trimmed-top1 `1.36/1.36 → 1.49/1.49`.
- A+H `V2_FCF` (blind): avg `4.47/3.89 → 4.72/4.35`, median `2.38/2.38 → 2.47/2.47`, geo `2.99/2.82 → 3.08/2.99`, trimmed-top1 `2.91/2.69 → 3.01/2.91`.
- A+H `V2_Combs15x` (blind): avg `3.70/2.40 → 4.29/3.11`, median `1.62/1.55 → 2.35/2.32`, geo `2.37/2.04 → 2.83/2.45`, C-group `0%` deployed (`0.0%` MDD).

### Recommendation
- Keep `d507e7e` as candidate patch (`winning_trade_cadence.patch`) awaiting user approval to merge into `main` (and optional promotion into `skills/valuation/`).
