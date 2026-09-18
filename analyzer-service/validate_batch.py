"""把 batch_engine 与 app.py 的原始逐期逻辑逐字段对比。"""
import time

import app
from batch_engine import BatchRunner, get_store, parse_date

TARGET = "20260917"
SAMPLES = [540, 700, 1000, 1200]
CHASE = 6
TOP_K = 5
MODE = "recent_2m"

store = get_store(parse_date(TARGET), MODE, 540, 1200 + CHASE)
runner = BatchRunner(parse_date(TARGET), seq_start=540, seq_end=1200, lookback_mode=MODE, top_k=TOP_K, chase_count=CHASE)
target_di = (parse_date(TARGET) - store.start).days

all_ok = True
for seq in SAMPLES:
    issue = f"{TARGET}{seq:03d}" if seq < 1000 else f"{TARGET}{seq}"
    t0 = time.time()

    ctx = app.load_strategy_context(issue, MODE, CHASE)
    issue_nos = app.consecutive_issue_nos(ctx["issue_no"], CHASE)
    seqs = [item[8:] for item in issue_nos]
    analyses = [
        app.assemble_position_analysis(
            ctx, ctx["same_seq_counts_map"].get(s, app.empty_counts()), ctx["issue_rows"].get(i), TOP_K
        )
        for i, s in zip(issue_nos, seqs)
    ]
    ref_maps = [app.position_top5_map(a) for a in analyses]
    ref_cross = {
        m: app.rolling_backtest_positions(
            ctx["issue_no"], m, analyses, ctx["backtest_rows"], CHASE,
            ctx["daily_counts"], ctx["daily_seq_counts"], TOP_K,
        )
        for m in app.CROSS_VALIDATION_MODES
    }
    ref_rec, _pool, _detail = app.cross_validate_position(ref_cross, MODE)

    batch_ranked = [store.ranked(target_di, seq + i, MODE, TOP_K) for i in range(CHASE)]
    avg_scores = [
        round(sum(sum(s for s, _ in batch_ranked[i][p][:5]) / 5 for i in range(CHASE)) / CHASE, 2)
        for p in range(10)
    ]
    batch_cross = {m: runner._rank_mode(store, m, seq, avg_scores)["ranking"] for m in app.CROSS_VALIDATION_MODES}
    batch_rec, _o, _d = app.cross_validate_position(batch_cross, MODE)

    problems = []

    # 1) 6 期预测名单
    for i in range(CHASE):
        for p in range(1, 11):
            ref_top = tuple(ref_maps[i][p])
            got_top = tuple(v for _s, v in batch_ranked[i][p - 1][:TOP_K])
            if ref_top != got_top:
                problems.append(f"step{i+1} 名次{p} ref={ref_top} got={got_top}")

    # 2) 三个回看区间的回测排行
    for m in app.CROSS_VALIDATION_MODES:
        ref_rank = ref_cross[m]
        got_rank = batch_cross[m]
        if ref_rank[0]["windows"] != got_rank[0]["windows"]:
            problems.append(f"{m} windows ref={ref_rank[0]['windows']} got={got_rank[0]['windows']}")
        for a, b in zip(ref_rank, got_rank):
            keys = ("position", "windows", "wins", "win_rate", "total_hits", "avg_hits", "avg_first_hit_step", "avg_score")
            if any(a[k] != b[k] for k in keys):
                problems.append(f"{m} 排行不一致 ref={a} got={b}")

    # 3) 推荐名次
    if ref_rec != batch_rec:
        problems.append(f"推荐名次 ref={ref_rec} got={batch_rec}")

    status = "OK" if not problems else "MISMATCH"
    print(f"[{status}] {issue}  推荐名次 ref={ref_rec} got={batch_rec}  耗时 {time.time()-t0:.1f}s")
    for p in problems[:12]:
        print("    -", p)
    all_ok = all_ok and not problems

print("\n全部一致" if all_ok else "\n存在不一致")
