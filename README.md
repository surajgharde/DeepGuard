# DeepGuard

Multimodal deepfake detection system — a full-stack UI over a visual / audio / lip-sync
analyser with score fusion. Built as an MSc dissertation prototype.

## What the scores actually are

The default pipeline (`heuristic`) **measures the uploaded file**. It decodes real frames
with OpenCV, locates faces, and computes classical forensic signals on them; it decodes the
real soundtrack and measures synthesis fingerprints; it cross-correlates real mouth motion
against the real speech envelope. It is fully deterministic — the same file always produces
the same verdict.

It is **not a trained detector.** There is no neural network and no learned decision
boundary: the thresholds in `app/inference/signals/` are hand-set operating points. The
clean anchors were set by measuring genuine footage so ordinary video scores low; the
suspicious anchors are reasoned from what each artefact looks like, *not* fitted to labelled
deepfakes. Consequences, stated plainly:

- **No accuracy figure can be quoted for this system**, and none should be. Precision,
  recall and AUC require training and evaluating against a labelled corpus
  (FaceForensics++, DFDC, Celeb-DF). See [Training a real model](#training-a-real-model).
- It targets **face swaps**, not full synthesis. The visual features look for a face that
  does not belong in its frame — a blend seam, a resolution mismatch. A clip generated whole,
  internally consistent in every pixel, offers none of those and can score as clean.
- It needs a **visible frontal face and audible speech**. Branches that cannot measure
  anything report "not assessable" and are dropped from fusion rather than defaulting to 0.5.

Every result carries this caveat in its `notes`, on the result page, and in the PDF export.

### Pipelines

| `DEEPGUARD_PIPELINE` | Behaviour |
| --- | --- |
| `heuristic` *(default)* | Measures the file. Deterministic. Described above. |
| `mock` | **Never opens the video.** Verdict is `random() < 0.5` and scores are drawn from a distribution. UI development only; the result page shows a red demo warning. |
| `real` | **Trained ML branches** in `ml/` — EfficientNet-B4 (DeepfakeBench weights), Wav2Vec2+AASIST (DeepFense) and SyncNet, with a fusion head. Needs torch and ~7.5 GB of checkpoints; see [The trained pipeline](#the-trained-pipeline-ml). Reports `real-zeroshot-*` until the branch heads are trained, and the result page says so. |

```
DeepGuard/
├── backend/     FastAPI + SQLAlchemy (SQLite) + BackgroundTasks
└── frontend/    Next.js 14 (App Router) + TypeScript + Tailwind
```

---

## Quick start

Two terminals. Backend first (the frontend expects it on port 8000).

### 1. Backend — http://localhost:8000

```bash
cd backend
python -m venv .venv

# Windows (PowerShell)
.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Interactive API docs: <http://localhost:8000/docs>

On first start it creates `deepguard.db`, the `uploads/` and `outputs/` folders, and seeds
5 completed demo analyses plus 1 failed one so History is not empty.

### 2. Frontend — http://localhost:3000

```bash
cd frontend
npm install
npm run dev
```

`.env.local` is already present with working defaults. Copy `.env.example` if you need to
change the API URL.

> If port 3000 is busy, `next dev` falls back to 3001/3002 — both are already in the
> backend's allowed CORS origins. For any other port, add it to `DEEPGUARD_CORS_ORIGINS`.

---

## Configuration

Both sides are fully env-driven; no URLs are hardcoded.

**`backend/.env`** (see `backend/.env.example`)

| Variable | Default | Purpose |
| --- | --- | --- |
| `DEEPGUARD_PIPELINE` | `heuristic` | `heuristic`, `mock` or `real` (see above) |
| `DEEPGUARD_DATABASE_URL` | `sqlite:///.../deepguard.db` | SQLAlchemy URL |
| `DEEPGUARD_PUBLIC_BASE_URL` | `http://localhost:8000` | Used to build absolute image/video URLs |
| `DEEPGUARD_CORS_ORIGINS` | `http://localhost:3000,127.0.0.1:3000,:3001,:3002` | Comma-separated allowed origins |
| `DEEPGUARD_MAX_UPLOAD_MB` | `100` | Upload size limit |
| `DEEPGUARD_UPLOAD_DIR` / `DEEPGUARD_OUTPUT_DIR` | `uploads` / `outputs` | Storage roots |
| `DEEPGUARD_SEED_ON_STARTUP` | `true` | Insert demo history when the DB is empty |

**`frontend/.env.local`** (see `frontend/.env.example`)

| Variable | Default |
| --- | --- |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` |
| `NEXT_PUBLIC_POLL_INTERVAL_MS` | `2000` |
| `NEXT_PUBLIC_MAX_UPLOAD_MB` | `100` |
| `NEXT_PUBLIC_ALLOWED_EXTENSIONS` | `.mp4,.avi,.mov` |

---

## API

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/analyze` | Multipart video upload (mp4/avi/mov, ≤100 MB). Validates, stores, creates a job, launches background inference. Returns `{ job_id, filename, size_bytes, status }` with `202`. |
| `GET` | `/api/jobs/{job_id}` | Status (`queued`/`processing`/`done`/`failed`), `stage`, `progress` 0-100, and on completion the full `result`. Polled every 2 s by the UI. |
| `DELETE` | `/api/jobs/{job_id}` | Deletes the job row, the upload and all generated artefacts. |
| `GET` | `/api/history?page=1&page_size=12` | Paginated past jobs with thumbnails and verdicts. |
| `GET` | `/health` | Liveness + whether models are loaded + jobs in flight. |
| `GET` | `/static/...` | Generated artefact-map frames and thumbnails. |
| `GET` | `/media/...` | Uploaded videos (so the result page can play the source clip). |

Completed `result` payload:

```jsonc
{
  "verdict": "fake",              // "real" | "fake"
  "confidence": 0.87,             // confidence in the verdict, 0-1
  "modalities": {
    "visual":  { "score": 0.91, "label": "Strong artefacts", "explanation": "..." },
    "audio":   { "score": 0.74, "label": "Questionable",     "explanation": "..." },
    "lipsync": { "score": 0.88, "label": "High mismatch",    "explanation": "..." }
  },
  "gradcam_frames": ["http://localhost:8000/static/<job_id>/artefact_01.jpg", "..."],
  "thumbnail_url": "http://localhost:8000/static/<job_id>/thumb.jpg",
  "frames_analyzed": 101,
  "duration_seconds": 12.1,
  "model_version": "heuristic-1.0.0",
  "processing_time_ms": 4320,
  "notes": "..."
}
```

Per-modality `score` is how strongly that signal points to manipulation, higher meaning more
evidence. It is a measurement mapped onto a hand-set scale, **not a calibrated probability**.
`confidence` is distance from the decision threshold, discounted for thin evidence and capped
at 0.85. A branch that could not be measured reports `score: 0.5` with a "not assessable"
label and is excluded from fusion — check `notes` for which branches contributed.

> `gradcam_frames` keeps its name for API compatibility, but under the `heuristic` pipeline
> it carries measured artefact-map overlays on real frames, not network gradients.

---

## The trained pipeline (`ml/`)

Everything for the trained detector lives in `ml/`, independent of the web app. The backend
consumes exactly one entry point, `ml/inference.py`, and the API response schema is unchanged.

**Current state:** the code is complete and tested end to end, but **no model has been trained
yet** — FakeAVCeleb is distributed by request and had not arrived. Until branch heads exist the
pipeline runs the pretrained backbones zero-shot, reports `model_version: real-zeroshot-*`, and
the result page shows a banner saying so. No accuracy figure exists anywhere in this repository.

### Hardware reality

There is no CUDA GPU on the target machine, so throughput was **measured** rather than assumed
(`ml/outputs/bench_cpu.json`; Intel Core Ultra / Iris Xe, 14 threads, torch 2.8.0+cpu):

| Branch | Configuration | Train (fwd+bwd) | Inference |
|---|---|---|---|
| visual | EfficientNet-B0 @ 224 | 8.99 img/s | 38.5 img/s |
| visual | EfficientNet-B4 @ 380 | 1.12 img/s | 5.9 img/s |
| audio | Wav2Vec2-base, 4 s clip | 0.31 clip/s | 1.35 clip/s |
| preprocess | Haar face detection | — | 24.7 img/s |

B4 end-to-end would need roughly 56 hours per epoch. So the design is **trained heads over
frozen pretrained representations**, with one genuinely fine-tuned branch (B0) as the
comparison. Any write-up must describe it that way — it is not full fine-tuning of three
branches.

```bash
python -m ml.bench.cpu_throughput      # re-measure before trusting these on a new machine
```

### 1. Setup

Install **outside** the OneDrive-synced project folder, or OneDrive will sync gigabytes of
wheels and lock files mid-run:

```powershell
python -m venv C:\Users\<you>\.venvs\deepguard-ml
$py = "C:\Users\<you>\.venvs\deepguard-ml\Scripts\python.exe"
& $py -m pip install -r ml/requirements-cpu.txt --extra-index-url https://download.pytorch.org/whl/cpu
& $py -m pip install "numpy<2.2" deepfense efficientnet_pytorch python_speech_features
```

Then fetch the checkpoints and vendor SyncNet (none of it is committed):

```bash
python -m ml.scripts.download_weights --list    # what it fetches, from where, under which licence
python -m ml.scripts.download_weights           # ~7.5 GB; resumes if the connection drops
python -m ml.scripts.vendor_repos               # clones joonson/syncnet_python (MIT)
```

Point `paths.cache_root` and `paths.weights_root` in `ml/configs/base.yaml` at a **local
drive** — the preprocessing cache runs to tens of GB and must not sit inside OneDrive.

### 2. Data preparation

FakeAVCeleb is request-only: fill in the form linked from the
[dataset page](https://sites.google.com/view/fakeavcelebdash-lab/download). For DFDC, download
**only the public test set** — the ~410 GB training set is never used and would not fit.

Its directory layout and metadata column names are not publicly documented, so the parser
discovers them rather than assuming. Always inspect first:

```bash
python -m ml.data.metadata --root "D:/datasets/FakeAVCeleb_v1.2" --inspect

python -m ml.data.metadata --root "D:/datasets/FakeAVCeleb_v1.2" --out ml/outputs/manifest.csv
python -m ml.data.splits   --manifest ml/outputs/manifest.csv --out-dir ml/outputs/splits --seed 42
python -m ml.data.preprocess --manifest ml/outputs/manifest.csv --dataset fakeavceleb --limit 200
python -m ml.data.preprocess --manifest ml/outputs/manifest.csv --dataset fakeavceleb
```

Splitting is **by identity, never by video** — the same person appearing in two splits lets a
model score well by recognising faces instead of detecting manipulation.
`manifest_provenance.json` records how every field was resolved, and `splits/split_report.json`
the counts per split, per category and per branch label.

Per-branch class balance differs sharply, which is why imbalance handling is configured per
branch rather than globally: visual 1:19, audio roughly balanced, overall 1:39. An
identity-wise test split holds only about 75 genuine videos, so bootstrap confidence intervals
are on by default.

Cross-dataset (never trained on):

```bash
python -m ml.data.dfdc --root "D:/datasets/dfdc_test" --inspect
python -m ml.data.dfdc --root "D:/datasets/dfdc_test" --out ml/outputs/dfdc_manifest.csv
python -m ml.data.preprocess --manifest ml/outputs/dfdc_manifest.csv --dataset dfdc \
    --root "D:/datasets/dfdc_test"
```

### 3. Training

Extract the frozen features once, then train each head (seconds per epoch afterwards):

```bash
python -m ml.train.extract_features --branch visual  --split train val test
python -m ml.train.extract_features --branch audio   --split train val test
python -m ml.train.extract_features --branch lipsync --split train val test

python -m ml.train.train_branch --branch visual  --variant frozen
python -m ml.train.train_branch --branch audio   --variant frozen
python -m ml.train.train_branch --branch lipsync --variant frozen

# the end-to-end fine-tuned comparison run
python -m ml.train.train_branch --branch visual --variant finetune_b0
```

Every run selects on **validation AUC** (not loss) with early stopping, and writes
`<run>_best.pt`, `<run>_history.json` and `<run>_curves.png/.svg` at 300 dpi side by side.
Seeding note: build the model *after* `seed_everything(seed)` — the CLI does; see the docstring
on `ml.train.train_branch.train` for why.

### 4. Evaluation

```bash
python -m ml.eval.evaluate --cross-dataset dfdc
```

Produces `ml/outputs/results.md`, `results.json` and `figures/` (ROC overlay, confusion matrix,
ablation bars; 300 dpi PNG + SVG). The ablation covers each branch alone, each pair and all
three under four fusion rules (single, simple average, logistic regression, MLP) — 15
configurations, each with bootstrap confidence intervals.

**AUC is the headline metric.** Accuracy is reported but never led with: at 1:39 imbalance a
detector that always answers "fake" scores about 0.975 accuracy and is worthless.

### 5. Running the app on it

```powershell
cd backend
$env:DEEPGUARD_PIPELINE = "real"
python run.py
```

`/health` reports which branches actually loaded. A branch whose weights or dependencies are
missing is simply unavailable: it is masked out of fusion and the result explains why, rather
than defaulting to 0.5. Checkpoints load **once**, at startup.

### Tests

```bash
python -m pytest ml/tests -q        # 104 tests, no dataset required
python -m pytest backend/tests -q   # 12 integration tests over the real pipeline
```

The ML tests run against a synthetic release with FakeAVCeleb's exact shape and 1-in-40 genuine
rate, so manifest parsing, identity-leakage, metrics, the training loop and the evaluation
output are all verified without the dataset present. To enable the labelled-sample test, drop
one genuine clip into `backend/tests/fixtures/real/` and one manipulated clip into
`backend/tests/fixtures/fake/`.

See [CREDITS.md](CREDITS.md) for what was reused, what was built here, and under which licence.

---

## Project layout

```
backend/
  app/
    main.py            FastAPI app, CORS, /static + /media mounts, lifespan
    config.py          env-driven Settings (DEEPGUARD_* prefix)
    database.py        engine / SessionLocal / Base
    models.py          Job ORM model
    schemas.py         Pydantic response models + builders
    seed.py            demo history rows
    routers/           analyze.py, jobs.py, history.py, health.py
    services/
      storage.py       upload validation, streaming save, cleanup
      media.py         Pillow thumbnail + heatmap rendering (mock/seed only)
      job_runner.py    background task: pipeline -> DB progress/result
      overlay.py       real frame + measured artefact-map rendering (heuristic)
    inference/
      base.py          InferencePipeline ABC, ResultDict, STAGES
      heuristic.py     HeuristicPipeline (default) - fusion + honest confidence
      signals/         scan.py (decode + face detect), visual.py, audio.py,
                       lipsync.py, scoring.py (all operating points live here)
      mock.py          MockPipeline - random, never opens the video
      real.py          RealPipeline - thin adapter onto ml/inference.py
  uploads/  outputs/   local file storage
  tests/               integration tests for the real pipeline

frontend/src/
  app/
    page.tsx                    Analyze: drag & drop, preview, live progress
    result/[jobId]/page.tsx     Result: verdict, gauge, modalities, artefact map, video, PDF
    history/page.tsx            Paginated grid with delete
    about/page.tsx              Method write-up (edit this text)
  components/                   NavBar, UploadZone, ProgressView, VerdictBanner,
                                ConfidenceGauge, ModalityCard, GradCamStrip, MethodNotice,
                                VerdictBadge, DownloadReportButton, ToastProvider
  hooks/useJobPolling.ts        2 s polling, stops on terminal state
  lib/                          api.ts (typed client), types.ts (mirrors Pydantic),
                                config.ts (env), format.ts, report.ts (jsPDF)
```

```
ml/                    the trained pipeline (independent of the web app)
  configs/base.yaml    every path, hyperparameter and design switch; seed 42
  bench/               measured CPU throughput that the design is sized from
  common/config.py     YAML loading, --set overrides, seeding, git SHA
  data/                metadata.py splits.py faces.py preprocess.py dfdc.py
  branches/            visual.py (B4/B0), audio.py (DeepFense), lipsync.py (SyncNet)
  train/               datasets.py extract_features.py train_branch.py common.py
  fusion/              models.py (average / logistic / MLP), assemble.py
  eval/                metrics.py (AUC, EER, bootstrap CIs), plots.py, evaluate.py
  inference.py         load-once serving entry point used by the backend
  scripts/             download_weights.py, vendor_repos.py
  outputs/             results.md/json, figures, bench_cpu.json (caches git-ignored)
  third_party/         vendored SyncNet (git-ignored)
```

---

## Notes

- **Background jobs** use FastAPI `BackgroundTasks` — the worker runs in the threadpool and
  writes progress straight to the `jobs` table, which the UI polls. No Celery/Redis.
- **Errors** surface as toasts: oversized file, unsupported format, backend unreachable,
  failed job. The nav bar shows a live API/model status pill.
- **Type checking**: `npm run typecheck` (frontend, strict mode). Every API response has a
  Pydantic model on the backend and a matching interface in `lib/types.ts`.
- **Runtime**: the heuristic pipeline takes roughly 3–6 s per clip on a laptop CPU (decode
  dominates; 96 frames are sampled as 3 windows of 32 consecutive frames). The mock pipeline
  sleeps for 12–18 s instead, to exercise the polling and progress UI.
- **Seeded demo history** is generated by the mock pipeline, so those 5 rows carry
  `model_version: mock-0.1.0` and the result page flags them with a red demo warning. Set
  `DEEPGUARD_SEED_ON_STARTUP=false` to skip them.
