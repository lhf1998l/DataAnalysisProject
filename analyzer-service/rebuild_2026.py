"""批量重建 2026 年数据：逐日拉取 → 导入 lottery_record → 重算变动规则分析。

依赖：同目录 daily_fetch.py；curl（容器内已安装）。
默认走现有 HTTP 接口，不直接操作数据库，因此与页面「按日期抓取入库」口径完全一致。

示例：
    # 先在服务器上跑 1 天试跑（只拉数不入库）
    python3 rebuild_2026.py --date-start 2026-12-29 --date-end 2026-12-29 --dry-run

    # 正式重建 2026 全年（后台运行）
    nohup python3 rebuild_2026.py --scope standard > rebuild_2026.log 2>&1 &
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily_fetch  # noqa: E402

DEFAULT_IMPORT_URL = os.getenv("REBUILD_IMPORT_URL", "http://127.0.0.1/api/lottery/import")
DEFAULT_SAVE_ALL_URL = os.getenv("REBUILD_SAVE_ALL_URL", "http://127.0.0.1/api/lottery/dynamic-rules/save-all")
CURL_BIN = os.getenv("DAILY_CURL_BIN") or ("curl.exe" if os.name == "nt" else "curl")


def curl_post(url: str, extra_args: list[str], timeout: int) -> str:
    cmd = [CURL_BIN, "-k", "-sS", "--max-time", str(timeout), "-X", "POST"] + extra_args + [url]
    completed = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 15)
    if completed.returncode != 0:
        raise RuntimeError(f"curl failed ({completed.returncode}): {completed.stderr.strip()[:300]}")
    return completed.stdout.strip()


def import_xls(xls_path: Path, filename: str, import_url: str) -> dict:
    raw = curl_post(
        import_url,
        ["-F", f"file=@{xls_path};filename={filename};type=application/vnd.ms-excel"],
        180,
    )
    try:
        res = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"导入接口返回非 JSON：{raw[:300]}") from exc
    if res.get("code") != 200:
        raise RuntimeError(f"导入接口失败：{raw[:400]}")
    return res.get("data") or {}


def save_all_dynamic(date_str: str, save_all_url: str) -> None:
    raw = curl_post(
        save_all_url,
        ["-H", "Content-Type: application/json", "-d", json.dumps({"queryDate": date_str})],
        300,
    )
    try:
        res = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"save-all 返回非 JSON：{raw[:300]}") from exc
    if res.get("code") != 200:
        raise RuntimeError(f"save-all 失败：{raw[:400]}")


def date_range(start: str, end: str) -> list[str]:
    d0 = datetime.strptime(start, "%Y-%m-%d").date()
    d1 = datetime.strptime(end, "%Y-%m-%d").date()
    out = []
    while d0 <= d1:
        out.append(d0.isoformat())
        d0 += timedelta(days=1)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description="重建 2026 年底表与每日变动规则分析")
    p.add_argument("--date-start", default="2026-01-01")
    p.add_argument("--date-end", default="2026-12-31")
    p.add_argument("--scope", choices=["standard", "full"], default="standard",
                   help="standard=040~1319（1280/天，与历史库一致）；full=0001~1440（1440/天）")
    p.add_argument("--import-url", default=DEFAULT_IMPORT_URL)
    p.add_argument("--save-all-url", default=DEFAULT_SAVE_ALL_URL)
    p.add_argument("--state-file", default="rebuild_2026.done")
    p.add_argument("--failed-file", default="rebuild_2026.failed")
    p.add_argument("--retry", type=int, default=3)
    p.add_argument("--dry-run", action="store_true", help="只拉数并生成 XLS，不调用导入/分析接口")
    p.add_argument("--skip-dynamic", action="store_true", help="只导入底表，不重算变动规则分析")
    args = p.parse_args()

    state_path = Path(args.state_file)
    failed_path = Path(args.failed_file)
    done = set(state_path.read_text(encoding="utf-8").splitlines()) if state_path.exists() else set()
    dates = [d for d in date_range(args.date_start, args.date_end) if d not in done]
    print(f"开始重建：{len(dates)} 天（已完成 {len(done)} 天），口径={args.scope}，dry_run={args.dry_run}", flush=True)
    if not args.dry_run:
        print(f"导入接口：{args.import_url}\n分析接口：{args.save_all_url}", flush=True)

    failures: list[str] = []
    tmp_dir = Path(tempfile.gettempdir()) / "df_rebuild"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    for idx, d in enumerate(dates, 1):
        t0 = time.time()
        try:
            rows = daily_fetch.fetch_day(d, args.scope)
            if not rows:
                raise RuntimeError("未拉取到任何数据行")
            xml = daily_fetch.build_xls_xml(rows)
            xls_path = tmp_dir / f"df_pk10_{d.replace('-', '')}.xls"
            xls_path.write_text(xml, encoding="utf-8")

            imported = {}
            if not args.dry_run:
                imported = import_xls(xls_path, xls_path.name, args.import_url)
                if not args.skip_dynamic:
                    save_all_dynamic(d, args.save_all_url)

            done.add(d)
            with state_path.open("a", encoding="utf-8") as f:
                f.write(d + "\n")
            elapsed = time.time() - t0
            summary = (
                f"[{idx}/{len(dates)}] {d} rows={len(rows)} "
                f"first={rows[0]['issue_no']} last={rows[-1]['issue_no']} "
                f"inserted={imported.get('insertedCount', '-')} updated={imported.get('updatedCount', '-')} "
                f"skipped={imported.get('skippedCount', '-')} elapsed={elapsed:.1f}s"
            )
            print(summary, flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[{idx}/{len(dates)}] {d} FAILED: {exc}", flush=True)
            failures.append(d)
            failed_path.write_text("\n".join(failures) + "\n", encoding="utf-8")

    print(f"\n完成：成功 {len(dates) - len(failures)} 天，失败 {len(failures)} 天", flush=True)
    if failures:
        print(f"失败日期已写入 {failed_path}，重跑本脚本会自动跳过成功日期并重试失败日期。", flush=True)


if __name__ == "__main__":
    main()
