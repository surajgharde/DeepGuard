from __future__ import annotations
import sys
from pathlib import Path
# Run from anywhere: put the repo root on the path (so `ml.*` resolves) and
# backend/ (so `app.*` resolves, sharing one feature definition with serving).
_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "backend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import argparse
from pathlib import Path
import joblib
import numpy as np
from sklearn.metrics import classification_report, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from ml.dataset import scan_dataset
from ml.metrics import save_metrics
from app.inference.signals.audio import extract_audio
from app.ml.features import audio_feature_vector

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--data",required=True); ap.add_argument("--out",default="backend/weights"); ap.add_argument("--limit",type=int,default=600); args=ap.parse_args()
    out=Path(args.out); out.mkdir(parents=True,exist_ok=True)
    X=[]; y=[]
    for i,s in enumerate(scan_dataset(args.data,args.limit),1):
        # Raw ffmpeg decode, un-normalised. `app.inference.learned` feeds the
        # head the same raw waveform (AudioAnalysis.samples_raw) -- the MFCC,
        # log-mel and RMS inputs all move with amplitude, so peak-normalising
        # on one side only would be a train/inference mismatch.
        try: wav=extract_audio(s.path)
        except Exception: continue
        X.append(audio_feature_vector(wav,16000)); y.append(s.audio)
        if i%25==0: print(f"audio {i}")
    X=np.asarray(X); y=np.asarray(y)
    tr,te=train_test_split(np.arange(len(y)),test_size=.2,random_state=42,stratify=y)
    clf=make_pipeline(StandardScaler(),MLPClassifier(hidden_layer_sizes=(64,32),early_stopping=True,max_iter=80,random_state=42))
    clf.fit(X[tr],y[tr]); p=clf.predict_proba(X[te])[:,1]
    print(classification_report(y[te],(p>=.5).astype(int))); print("AUC",roc_auc_score(y[te],p))
    joblib.dump(clf,out/"audio_head.joblib")
    np.save(out/"audio_test_labels.npy",y[te]); np.save(out/"audio_test_scores.npy",p)
    # Persist the metrics, not just print them.
    save_metrics("audio head", y[te], p, out/"audio_metrics.json")
if __name__=="__main__": main()
