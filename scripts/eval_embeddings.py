"""Compare embedding models on the Chinese memory-retrieval test set.

Usage (from the project root):
    python scripts/eval_embeddings.py                 # remote API (.env) + local nomic
    python scripts/eval_embeddings.py --json out.json # also save the raw numbers

Only the made-up sentences in scripts/data/embedding_eval.json are sent; no
real memory is read. Prints cosine-similarity distributions, ranking quality
and a threshold sweep for each model.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import config  # noqa: E402
from backend.services.embedding import Embedder, EmbeddingError, EmbeddingSettings, cosine, settings_from_env  # noqa: E402

DATA = ROOT / "scripts" / "data" / "embedding_eval.json"


def candidates() -> list[tuple[str, EmbeddingSettings, str, str]]:
    """(label, settings, query prefix, document prefix) for each model to test."""
    out = []
    try:
        remote = settings_from_env()
        if remote.remote:
            out.append((f"{remote.model}（遠端 API）", remote, "", ""))
    except ValueError as exc:
        print(f"略過遠端 API：{exc}")
    local = EmbeddingSettings(f"{config.OLLAMA_BASE_URL.rstrip('/')}/v1", "ollama", "nomic-embed-text", remote=False)
    out.append(("nomic-embed-text（現在的用法）", local, "", ""))
    # nomic's model card asks for task prefixes; the current code doesn't use them.
    out.append(("nomic-embed-text + 前綴", local, "search_query: ", "search_document: "))
    return out


def evaluate(embedder: Embedder, data: dict, qp: str, dp: str) -> dict:
    mem_ids = list(data["memories"])
    mem_vecs = dict(zip(mem_ids, embedder.embed([dp + data["memories"][m] for m in mem_ids])))
    queries = data["queries"]
    q_vecs = embedder.embed([qp + q["text"] for q in queries])

    rel_sims, irr_sims, top_irr, rows, per_query = [], [], [], [], []
    hits3 = mrr = n_rel_q = 0
    for q, qv in zip(queries, q_vecs):
        sims = {m: cosine(qv, mem_vecs[m]) for m in mem_ids}
        relevant = set(q["relevant"])
        ranked = sorted(mem_ids, key=sims.get, reverse=True)
        rel_sims += [sims[m] for m in relevant]
        irr = [sims[m] for m in mem_ids if m not in relevant]
        irr_sims += irr
        top_irr.append(max(irr))
        if relevant:
            n_rel_q += 1
            hits3 += len(relevant & set(ranked[:3])) / min(3, len(relevant))
            mrr += 1 / (1 + min(ranked.index(m) for m in relevant))
        per_query.append((relevant, sorted(sims.items(), key=lambda kv: kv[1], reverse=True)))
        rows.append({"query": q["text"], "relevant": sorted(relevant), "top3": [(m, round(sims[m], 3)) for m in ranked[:3]]})

    # Threshold sweep: keep memories with similarity >= t.
    sweep = []
    lo, hi = min(irr_sims + rel_sims), max(irr_sims + rel_sims)
    steps = 200
    for i in range(steps + 1):
        t = lo + (hi - lo) * i / steps
        tp = sum(s >= t for s in rel_sims)
        fp = sum(s >= t for s in irr_sims)
        precision = tp / (tp + fp) if tp + fp else 1.0
        recall = tp / len(rel_sims)
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        empty_q = [q for q in queries if not q["relevant"]]
        false_alarm = sum(
            any(cosine(qv, mem_vecs[m]) >= t for m in mem_ids)
            for q, qv in zip(queries, q_vecs)
            if not q["relevant"]
        ) / max(1, len(empty_q))
        sweep.append({"t": t, "precision": precision, "recall": recall, "f1": f1, "false_alarm": false_alarm})

    best = max(sweep, key=lambda r: (r["f1"], r["t"]))
    # Highest recall with precision >= 0.8 (a memory block mostly right).
    precise = [r for r in sweep if r["precision"] >= 0.8]
    safe = max(precise, key=lambda r: (r["recall"], r["t"])) if precise else None
    return {
        "rule": _rule_sweep(per_query, len(rel_sims)),
        "relevant": _dist(rel_sims),
        "irrelevant": _dist(irr_sims),
        "top_irrelevant_per_query": _dist(top_irr),
        "gap": statistics.mean(rel_sims) - statistics.mean(irr_sims),
        "recall@3": hits3 / n_rel_q,
        "mrr": mrr / n_rel_q,
        "best_f1": best,
        "precision80": safe,
        "rows": rows,
    }


def _rule_sweep(per_query, n_relevant: int) -> dict:
    """Combined rule: at most k memories, score >= floor, and within margin of the best."""
    results = []
    for k in (3, 5):
        for floor in [x / 100 for x in range(40, 66)]:
            for margin in (0.04, 0.06, 0.08, 0.10, 1.0):
                tp = fp = alarms = empties = 0
                for relevant, ranked in per_query:
                    top = ranked[0][1]
                    picked = [m for m, sc in ranked[:k] if sc >= floor and sc >= top - margin]
                    tp += sum(m in relevant for m in picked)
                    fp += sum(m not in relevant for m in picked)
                    if not relevant:
                        empties += 1
                        alarms += bool(picked)
                precision = tp / (tp + fp) if tp + fp else 1.0
                recall = tp / n_relevant
                f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
                results.append({"k": k, "floor": floor, "margin": margin, "precision": precision,
                                "recall": recall, "f1": f1, "false_alarm": alarms / max(1, empties)})
    best = max(results, key=lambda r: (r["f1"], r["precision"]))
    precise = [r for r in results if r["precision"] >= 0.8]
    safe = max(precise, key=lambda r: (r["recall"], r["precision"])) if precise else None
    return {"best_f1": best, "precision80": safe}


def _fmt_rule(r: dict | None) -> str:
    if not r:
        return "（沒有）"
    margin = "不限" if r["margin"] >= 1 else f"{r['margin']:.2f}"
    return (f"最多 {r['k']} 條、分數 ≥ {r['floor']:.2f}、與第一名差 ≤ {margin}：精確率 {r['precision']:.0%}、"
            f"召回率 {r['recall']:.0%}、F1 {r['f1']:.2f}、無關問題誤帶 {r['false_alarm']:.0%}")


def _dist(xs: list[float]) -> dict:
    qs = statistics.quantiles(xs, n=10)
    return {"n": len(xs), "mean": statistics.mean(xs), "min": min(xs), "p10": qs[0], "p50": qs[4], "p90": qs[8], "max": max(xs)}


def _fmt_dist(d: dict) -> str:
    return f"平均 {d['mean']:.3f}｜最小 {d['min']:.3f}｜p10 {d['p10']:.3f}｜中位 {d['p50']:.3f}｜p90 {d['p90']:.3f}｜最大 {d['max']:.3f}"


def _fmt_point(r: dict | None) -> str:
    if not r:
        return "（沒有）"
    return (f"門檻 {r['t']:.3f}：精確率 {r['precision']:.0%}、召回率 {r['recall']:.0%}、"
            f"F1 {r['f1']:.2f}、無關問題誤帶 {r['false_alarm']:.0%}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", type=Path, help="save the raw results here")
    ap.add_argument("--rows", action="store_true", help="print each query's top 3")
    args = ap.parse_args()
    # The Windows console defaults to cp950; the report is Chinese plus symbols.
    sys.stdout.reconfigure(encoding="utf-8")
    data = json.loads(DATA.read_text(encoding="utf-8"))
    print(f"測試題：{len(data['memories'])} 條記憶、{len(data['queries'])} 個查詢\n")

    results = {}
    for label, settings, qp, dp in candidates():
        print(f"== {label}")
        try:
            r = evaluate(Embedder(settings), data, qp, dp)
        except EmbeddingError as exc:
            print(f"   失敗：{exc}\n")
            continue
        results[label] = r
        print(f"   相關配對    {_fmt_dist(r['relevant'])}")
        print(f"   不相關配對  {_fmt_dist(r['irrelevant'])}")
        print(f"   每題最像的不相關  {_fmt_dist(r['top_irrelevant_per_query'])}")
        print(f"   平均差距 {r['gap']:.3f}｜前 3 名召回 {r['recall@3']:.0%}｜MRR {r['mrr']:.2f}")
        print(f"   F1 最佳  {_fmt_point(r['best_f1'])}")
        print(f"   精確率≥80% {_fmt_point(r['precision80'])}")
        print(f"   組合規則（F1 最佳）  {_fmt_rule(r['rule']['best_f1'])}")
        print(f"   組合規則（精確率≥80%） {_fmt_rule(r['rule']['precision80'])}")
        if args.rows:
            for row in r["rows"]:
                mark = "" if not row["relevant"] else ("✓" if row["top3"][0][0] in row["relevant"] else "✗")
                print(f"     {mark:1} {row['query']}  應找 {row['relevant']}  前三 {row['top3']}")
        print()

    if args.json:
        args.json.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"結果已存到 {args.json}")
    return 0 if results else 1


if __name__ == "__main__":
    raise SystemExit(main())
