"""앞단 분류기를 학습해 prefilter.json을 만든다. 서버에서는 쓰지 않는다.

uv run --with scikit-learn python -m app.prefilter_train 뉴스_정답.csv
CSV 열: 자료, 기사_시각, 제목, 판정(사건, 사건 아님, 애매함). 기사 제목은 공개 저장소에 올리지 않는다.
벡터는 CSV 옆 .npy에 저장해 다시 쓴다. 없으면 RNGD 임베딩을 32개씩 부르고 사용량을 따로 기록하지 않는다.
"""

import argparse
import csv
import json
import re
from pathlib import Path

import numpy as np

from .prefilter import WEIGHTS, Prefilter
from .rngd import RngdClient, RngdSettings


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:  # 엑셀이 수식으로 읽지 않게 붙인 따옴표를 뗀다.
        r["제목"] = re.sub(r"^'(?=[=+\-@])", "", r["제목"])
    return rows


def vectors(path, rows, settings):
    saved = Path(path).with_suffix(".npy")
    if saved.exists():
        found = np.load(saved)
        if found.shape != (len(rows), settings.dimension):
            raise SystemExit("저장된 벡터와 CSV의 개수가 다릅니다. .npy를 지우고 다시 실행하세요.")
        return found
    client, out = RngdClient(settings), []
    for i in range(0, len(rows), 32):
        texts = [r["제목"] + "\n" for r in rows[i : i + 32]]
        data = client._request("embeddings", {"model": settings.embedding_model, "input": texts})["data"]
        out += [d["embedding"] for d in sorted(data, key=lambda d: d["index"])]
    found = np.array(out, "f4")
    np.save(saved, found)
    return found


def main():
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import GroupKFold, cross_val_predict

    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("csv")
    p.add_argument("--test", default="last", help="학습에서 빼고 시험에만 쓸 자료 이름")
    p.add_argument("--keep", type=float, default=0.98, help="교차검증에서 통과시킬 사건 기사 비율")
    p.add_argument("--version", default="news-title-v1")
    p.add_argument("--out", type=Path, default=WEIGHTS)
    a = p.parse_args()
    settings = RngdSettings.load()
    rows = read(a.csv)
    x = vectors(a.csv, rows, settings)
    x = x / np.linalg.norm(x, axis=1, keepdims=True)
    y = np.array([r["판정"] == "사건" for r in rows])
    clear = np.array([r["판정"] != "애매함" for r in rows])
    test = np.array([r["자료"] == a.test for r in rows]) & clear
    keys = [re.sub(r"\W+", "", r["제목"].lower())[:45] for r in rows]
    seen = {k for k, t in zip(keys, test, strict=True) if t}
    train = clear & np.array(
        [r["자료"] != a.test and k not in seen for r, k in zip(rows, keys, strict=True)]
    )
    if not test.any() or not y[train].any():
        raise SystemExit("시험용 또는 학습용 정답이 없습니다.")

    model = LogisticRegression(C=30, class_weight="balanced", max_iter=2000)
    days = [r["기사_시각"][:10] for r, t in zip(rows, train, strict=True) if t]
    # 기준값은 시험 자료를 보지 않고, 같은 날짜가 나뉘지 않는 교차검증으로 정한다.
    held = cross_val_predict(
        model, x[train], y[train], groups=days, cv=GroupKFold(5), method="decision_function"
    )
    threshold = float(np.quantile(held[y[train]], 1 - a.keep))
    model.fit(x[train], y[train])
    data = {
        "version": a.version,
        "embedding_model": settings.embedding_model,
        "dimension": settings.dimension,
        "threshold": round(threshold, 5),
        "bias": round(float(model.intercept_[0]), 5),
        "weights": [round(float(w), 5) for w in model.coef_[0]],
    }
    # 저장할 값 그대로 채점한다.
    drop = np.array([Prefilter(data).score(v.tolist()) < data["threshold"] for v in x[test]])
    event = y[test]
    print(f"학습 {train.sum()}개(사건 {y[train].sum()}), 시험 {test.sum()}개(사건 {event.sum()})")
    print(f"사건 기사를 버림 {(drop & event).sum()}/{event.sum()}")
    print(f"사건 아닌 기사를 버림 {(drop & ~event).sum()}/{(~event).sum()}")
    print(f"Gemma에게 보낼 기사 {(~drop).sum()}/{test.sum()}")
    a.out.write_text(json.dumps(data) + "\n", encoding="utf-8")
    print("저장", a.out)


if __name__ == "__main__":
    main()
