# Citation checking on SciFact claims

- Pairs (claim, cited abstract): 919 train, 339 dev (SUPPORT / CONTRADICT / NEI: 138 / 71 / 130 on dev)
- Started: 2026-12-04T03:03:01.899704+00:00

Dev split; thresholds chosen on train (best balanced accuracy).

| Checker | Supported AUROC | vs lexical [95% interval] | p | Threshold | SUPPORT accepted | CONTRADICT flagged | NEI flagged | Balanced acc. | Contradiction AUROC |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| lexical | 0.753 | - | - | 0.500 | 0.710 | 0.451 | 0.777 | 0.686 | - |
| xsmall-passage | 0.769 | +0.016 [-0.049, +0.083] | 0.608 | 0.014 | 0.681 | 0.690 | 0.731 | 0.699 | 0.748 |
| xsmall-sentences | 0.839 | +0.086 [+0.030, +0.146] | 0.004 | 0.088 | 0.688 | 0.775 | 0.861 | 0.760 | 0.804 |
| minilm-sentences | 0.805 | +0.052 [-0.003, +0.110] | 0.067 | 0.047 | 0.768 | 0.606 | 0.669 | 0.707 | 0.747 |
| small-sentences | 0.842 | +0.089 [+0.037, +0.146] | 0.001 | 0.011 | 0.717 | 0.690 | 0.785 | 0.734 | 0.790 |
| base-sentences | 0.845 | +0.091 [+0.036, +0.146] | <0.001 | 0.010 | 0.659 | 0.789 | 0.831 | 0.738 | 0.858 |
| xsmall-rationale | 0.828 | +0.075 [+0.016, +0.135] | 0.019 | 0.014 | 0.746 | 0.775 | 0.715 | 0.741 | 0.874 |

Supported AUROC: SUPPORT pairs against CONTRADICT and NEI pairs, by the checker's support score (lexical support, or entailment probability). Interval: bootstrap over claims (2,000 resamples); p: two-sided bootstrap. Flagged: share scored below the threshold. Contradiction AUROC: CONTRADICT against SUPPORT pairs by contradiction probability.

Checkers:

- `lexical`: lexical support (share of claim terms)
- `xsmall-passage`: cross-encoder/nli-deberta-v3-xsmall: the abstract, one premise
- `xsmall-sentences`: cross-encoder/nli-deberta-v3-xsmall: the abstract, windows of 2 sentences, best one
- `minilm-sentences`: cross-encoder/nli-MiniLM2-L6-H768: the abstract, windows of 2 sentences, best one
- `small-sentences`: cross-encoder/nli-deberta-v3-small: the abstract, windows of 2 sentences, best one
- `base-sentences`: cross-encoder/nli-deberta-v3-base: the abstract, windows of 2 sentences, best one
- `xsmall-rationale`: cross-encoder/nli-deberta-v3-xsmall: the rationale sentences, one premise
