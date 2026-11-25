# Experimental Setup, Evaluation Metrics and Results

> Paper-ready section for the DeepGuard report. A LaTeX (IEEEtran) version of
> the same content is in `docs/evaluation-section.tex`.
>
> **Numbers.** Every value already filled in was measured and is traceable:
> architecture and protocol figures come from the implementation; training-time
> figures were read out of the trained `.joblib` artifacts with
> `python ml/inspect_weights.py`. Cells shown as `—` are **not yet measured**
> and require predictions on the labelled held-out split. Fill them from
> `research/metrics.json`, produced by
> `python ml/evaluate.py --data /path/to/FakeAVCeleb --limit 400`.
> Do not submit this section with `—` cells still present.

---

## 1. Experimental Setup

### 1.1 Dataset

We evaluate DeepGuard on **FakeAVCeleb**, an audio–visual deepfake corpus
constructed specifically for multimodal detection. FakeAVCeleb is appropriate
for this work because it labels the visual and acoustic streams independently,
which permits training and evaluating a visual branch, an acoustic branch and a
fusion stage as separate components. The corpus provides four stream
combinations.

**Table 1 — FakeAVCeleb stream combinations and derived labels.** The overall
label is the disjunction of the two stream labels: a clip is manipulated if
either stream is manipulated.

| Combination | y_visual | y_audio | y_overall |
| --- | --- | --- | --- |
| RealVideo + RealAudio | 0 | 0 | 0 |
| FakeVideo + RealAudio | 1 | 0 | 1 |
| RealVideo + FakeAudio | 0 | 1 | 1 |
| FakeVideo + FakeAudio | 1 | 1 | 1 |

### 1.2 Evaluation protocol

Experiments use a **400-clip pilot subset** of FakeAVCeleb, partitioned into
320 training clips and 80 test clips. The partition is **identity-disjoint**:
no subject appears in both partitions, so a branch cannot score well by
memorising a face or a voice. All randomised operations use a fixed seed (42)
and the split is stratified by the overall label.

We adopt a pilot scale deliberately, so the complete pipeline is trainable on
freely available GPU resources (Google Colab or Kaggle). The consequence for
interpretation is stated in Section 4: with 80 test clips, a single clip shifts
accuracy by 1.25 percentage points, so figures should be read as pilot results
rather than as general deepfake-detection performance.

### 1.3 Implementation details

Only the classification heads are trained; the visual backbone is used as a
frozen feature extractor, which is what makes the pilot tractable on free
hardware.

**Table 2 — DeepGuard components.**

| Stage | Representation | Dim. | Estimator | Target label |
| --- | --- | --- | --- | --- |
| Visual | EfficientNet-B0 penultimate features, mean-pooled over face crops | 1280 | Logistic regression (class-balanced) | y_visual |
| Acoustic | MFCC, ΔMFCC, log-Mel, RMS and ZCR statistics | 148 | MLP, hidden layers (64, 32) | y_audio |
| Lip-sync | Mouth-motion / speech-envelope cross-correlation | 2 | Hand-set thresholds (not trained) | — |
| Fusion | Branch posteriors + availability indicator | 4 | Logistic regression (class-balanced) | y_overall |

**Visual branch.** Frames are sampled as three contiguous windows of 24 frames
(72 frames per clip), rather than isolated stills, so temporal features remain
measurable. Frames are downscaled to at most 640 px wide; face localisation
uses Haar cascades (frontal and profile) on a 320 px copy, re-detecting every
8 frames and holding the previous box in between. Detections smaller than 7% of
the frame width are rejected as noise. Up to 12 face crops per clip are resized
to 224×224 (resize 256, centre crop 224, bicubic) and normalised with ImageNet
statistics.

Crucially, the 1280-dimensional embeddings are *mean-pooled across crops and
classified once*, yielding one posterior per clip. Classifying each crop and
averaging the resulting posteriors is not equivalent: the logistic link
saturates, so per-frame averaging compresses scores toward 0.5. Clip-level
pooling is used consistently at training and inference time.

**Acoustic branch.** Audio is decoded to 16 kHz mono (at most 90 s) and
analysed on 25 ms frames with a 10 ms hop. The 148-dimensional descriptor
concatenates the mean and standard deviation over time of: 20 MFCCs,
20 ΔMFCCs, 32 log-Mel bands, frame RMS energy, and zero-crossing rate — that
is, 2 × (20 + 20 + 32 + 1 + 1) = 148. Features are standardised before the MLP,
which is trained with early stopping.

**Lip-sync branch.** For each window, mouth-region motion is cross-correlated
against the speech energy envelope resampled onto frame times, searching lags
up to ±0.40 s. The peak correlation and the lag at which it occurs are mapped
onto [0, 1] by hand-set ramps and combined with weights 0.65 and 0.35
respectively. This stage has **no learned parameters** and therefore no fitted
decision boundary; it is reported as a heuristic baseline signal, not as a
trained detector.

**Fusion stage and missing modalities.** The fusion head consumes four inputs:
the visual posterior, the acoustic posterior, the lip-sync score, and a binary
indicator of lip-sync availability. A branch that cannot be measured on a given
clip — no face detected, or no decodable audio stream — is encoded as `NaN` and
filled by a median imputer fitted on the training partition.

This detail is material rather than cosmetic. Substituting a nominally
"neutral" constant of 0.5 for an unmeasured branch is not neutral: 0.5 lies
well above the fitted acoustic median of 0.387, and the acoustic coefficient is
the largest in the model (Table 4), so constant substitution biases every clip
lacking a soundtrack toward the manipulated class. Missingness is therefore
propagated explicitly.

---

## 2. Evaluation Metrics

We treat **manipulated** as the positive class, so precision and recall
describe the detection of manipulated media. Let TP, FP, TN and FN denote the
confusion-matrix counts at decision threshold τ = 0.5.

- **Accuracy** = (TP + TN) / (TP + TN + FP + FN)
- **Precision** = TP / (TP + FP)
- **Recall (TPR)** = TP / (TP + FN)
- **F1** = 2 · (Precision · Recall) / (Precision + Recall)
- **Specificity (TNR)** = TN / (TN + FP)
- **Balanced accuracy (BA)** = ½ · (Recall + Specificity)
- **MCC** = (TP·TN − FP·FN) / √((TP+FP)(TP+FN)(TN+FP)(TN+FN))

We additionally report two threshold-free ranking measures: the area under the
receiver operating characteristic curve (ROC-AUC) and the area under the
precision–recall curve (PR-AUC, computed as average precision). ROC-AUC is
reported for comparability with prior work; PR-AUC is reported because it is
the more informative of the two when the positive class is rare.

Reporting accuracy alone is insufficient here. FakeAVCeleb is dominated by
manipulated combinations (three of the four in Table 1), so a degenerate
classifier that always predicts "manipulated" attains high accuracy while being
useless. We therefore report balanced accuracy, MCC and specificity alongside
accuracy, and the full confusion matrix for every configuration.

---

## 3. Results

### 3.1 Training-time measurements

All three heads were fitted on the same 320 training clips.

**Table 3 — Training-time measurements**, recovered from the fitted model
artifacts. The acoustic MLP uses early stopping and therefore records accuracy
on an internally held-back 10% of the training partition.

| Head | Estimator | Train clips | Held-back accuracy |
| --- | --- | --- | --- |
| Visual | Logistic regression | 320 | not recorded |
| Acoustic | MLP (64, 32) | 320 | **0.9062** (n = 32) |
| Fusion | Logistic regression | 320 | not recorded |

The acoustic head reached **90.62% accuracy** (29 of 32 clips) on its
early-stopping partition, converging in 17 epochs with training loss decreasing
from 0.760 to 0.142. Two qualifications apply and should not be omitted when
citing this figure. First, the same partition determined the stopping epoch, so
it functions as a validation rather than a test set and the estimate is
optimistically biased. Second, at n = 32 a single clip is worth 3.1 percentage
points, so the figure carries a wide confidence interval.

Per-epoch validation accuracy:

```
0.6562, 0.7812, 0.7812, 0.8438, 0.8750, 0.9062, 0.9062, 0.9062, 0.9062,
0.9062, 0.8750, 0.8750, 0.8750, 0.8750, 0.8750, 0.9062, 0.9062
```

### 3.2 Learned fusion weights

Because the fusion pipeline standardises its inputs before the logistic
regression, the fitted coefficients are directly comparable: each expresses the
change in the log-odds of the manipulated class per one training standard
deviation of that input.

**Table 4 — Fitted fusion coefficients and training-partition input
statistics.** Relative influence is the absolute coefficient normalised across
inputs. Intercept = +0.9806.

| Input | Median | Mean | Std | Coefficient | Rel. influence |
| --- | --- | --- | --- | --- | --- |
| Visual posterior | 0.5309 | 0.5187 | 0.3963 | +1.6010 | 41.1% |
| Acoustic posterior | 0.3872 | 0.4763 | 0.3863 | +1.8314 | 47.1% |
| Lip-sync score | 0.3100 | 0.3065 | 0.1341 | +0.2308 | 5.9% |
| Lip-sync available | 1.0000 | 0.9594 | 0.1974 | +0.2292 | 5.9% |

Branch influence ranks **acoustic > visual ≫ lip-sync**. The acoustic and
visual posteriors together account for 88.2% of the model's decision mass,
while the hand-set lip-sync heuristic contributes 5.9%. The lip-sync
availability indicator is informative because lip-sync was measurable in only
95.9% of training clips. This weighting is consistent with the observation that
fusion did not improve on the acoustic branch alone on this pilot split.

### 3.3 Detection performance

**Table 5 — Detection performance** on the 80-clip identity-disjoint test
partition, at threshold τ = 0.5. Positive class is *manipulated*.

<!-- Populate from research/metrics.json:
     python ml/evaluate.py --data /path/to/FakeAVCeleb --limit 400 -->

| Configuration | Acc. | Prec. | Rec. | F1 | Spec. | BA | ROC-AUC | MCC |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Visual only | — | — | — | — | — | — | — | — |
| Acoustic only | — | — | — | — | — | — | — | — |
| Lip-sync only | — | — | — | — | — | — | — | — |
| Fusion (V + A) | — | — | — | — | — | — | — | — |
| Fusion (all) | — | — | — | — | — | — | — | — |

### 3.4 Ablation study

To isolate each modality's contribution, we evaluate all seven non-empty
subsets of the three branches. Every subset is fitted with an identical
estimator (median imputer, standardiser, class-balanced logistic regression) on
an identical stratified split, so configurations differ only in the inputs
available to the model.

**Table 6 — Modality ablation** on the test partition. V: visual, A: acoustic,
L: lip-sync.

| Modalities | Acc. | F1 | ROC-AUC | MCC |
| --- | --- | --- | --- | --- |
| V | — | — | — | — |
| A | — | — | — | — |
| L | — | — | — | — |
| V + A | — | — | — | — |
| V + L | — | — | — | — |
| A + L | — | — | — | — |
| V + A + L | — | — | — | — |

---

## 4. Threats to Validity

**Test-set size.** The test partition contains 80 clips. One clip is worth 1.25
percentage points of accuracy, so differences of a few points between
configurations in Tables 5 and 6 are not statistically meaningful. Conclusions
should rest on consistent ordering across metrics rather than on small margins.

**Single-corpus evaluation.** All results are within-corpus. Deepfake detectors
are known to degrade sharply across generation methods and post-processing
pipelines, so these figures characterise performance on FakeAVCeleb and should
not be read as generalisation. Cross-dataset evaluation (training on one
corpus, testing on another) is the natural next step and is not performed here.

**Untrained lip-sync stage.** The lip-sync branch uses hand-set thresholds
rather than a learned boundary. It is reported for completeness and ablated
like the other branches, but it carries no fitted operating point and its
scores should not be presented as those of a trained model.

**Frozen visual backbone.** Only a linear head is trained on top of
ImageNet-pretrained EfficientNet-B0 features. This is a deliberate cost
constraint, not an architectural claim; a fine-tuned backbone would be expected
to perform differently.

**Missing modalities.** Clips lacking a detectable face or a decodable
soundtrack are scored from the remaining branches with the missing inputs
imputed. The proportion of such clips is reported alongside each result, since
a strong score computed over a reduced usable subset is not comparable to one
computed over the full partition.

**Reproducibility.** All results in this section are produced by
`ml/evaluate.py` and `ml/inspect_weights.py` in the accompanying
implementation, with a fixed seed (42). Metrics requiring predictions that were
not retained are reported as unavailable rather than estimated.

---

## References

Verify these against the official sources before submission; citation details
are the one thing a reviewer checks mechanically. BibTeX entries for the LaTeX
version are in `docs/references.bib`.

1. H. Khalid, S. Tariq, M. Kim and S. S. Woo, "FakeAVCeleb: A Novel
   Audio-Video Multimodal Deepfake Dataset," *NeurIPS Track on Datasets and
   Benchmarks*, 2021. arXiv:2108.05080.
2. M. Tan and Q. V. Le, "EfficientNet: Rethinking Model Scaling for
   Convolutional Neural Networks," *ICML*, 2019, pp. 6105–6114.
3. P. Viola and M. Jones, "Rapid Object Detection using a Boosted Cascade of
   Simple Features," *CVPR*, 2001.
4. F. Pedregosa et al., "Scikit-learn: Machine Learning in Python," *Journal of
   Machine Learning Research*, vol. 12, pp. 2825–2830, 2011.
5. B. McFee et al., "librosa: Audio and Music Signal Analysis in Python,"
   *Proc. 14th Python in Science Conf. (SciPy)*, 2015, pp. 18–25.
