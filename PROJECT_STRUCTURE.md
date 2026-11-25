# DeepGuard file organisation

| Location | Put here | Commit to GitHub? |
|---|---|---|
| `backend/app/` | API, inference and application Python source | Yes |
| `backend/weights/` | visual/audio/fusion `.joblib` model files | No; shared Drive |
| `backend/uploads/` | videos uploaded during local tests | No |
| `backend/outputs/` | generated thumbnails/analysis artefacts | No |
| `frontend/` | Next.js source and package files | Yes |
| `ml/` | training and feature extraction scripts | Yes |
| `docs/` | stable project documentation | Yes |
| `data/` | dataset access/path guidance; actual dataset stored externally | Guidance only |
| `research/` | experiment outputs and generated features stored externally | Guidance only |

Do not copy `.env`, databases, dataset ZIPs, video files, model weights or `.npz` features into the repository.
