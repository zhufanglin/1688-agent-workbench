"""一次性：把某次 listing-browser 运行的完整回执打印出来（服务器侧只读诊断用）。"""
import json
import sqlite3
import sys

DB = "/opt/1688-agent/backend/data/storage/listing-browser/runs.sqlite3"


def main() -> None:
    run_id = sys.argv[1] if len(sys.argv) > 1 else None
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    cur = db.cursor()
    if run_id:
        cur.execute("select * from listing_browser_runs where id=?", (run_id,))
        rows = cur.fetchall()
    else:
        cur.execute("select * from listing_browser_runs order by created_at desc limit 1")
        rows = cur.fetchall()
    if not rows:
        print("没有找到这条运行")
        return
    row = rows[0]
    rec = json.loads(row["receipt"])
    print("run:", row["id"], "| status:", row["status"], "| created:", row["created_at"])
    print("message:", rec.get("message"))
    print()
    plan = rec.get("plan") or {}
    print("===== PLAN（除 steps 外）=====")
    for key, value in plan.items():
        if key == "steps":
            continue
        text = str(value)
        print("  %s: %s" % (key, text[:500]))
    print()
    print("===== PLAN STEPS =====")
    for step in plan.get("steps") or []:
        if isinstance(step, dict):
            print("  [%s] %s" % (step.get("status"), step.get("label")))
            if step.get("detail"):
                print("        " + str(step["detail"])[:300])
        else:
            print("  " + str(step)[:200])
    print()
    print("===== 实际 STEPS =====")
    for step in rec.get("steps") or []:
        if isinstance(step, dict):
            print("  [%s] %s" % (step.get("status"), step.get("label")))
            if step.get("detail"):
                print("        " + str(step["detail"])[:400])
        else:
            print("  " + str(step)[:300])
    print()
    print("===== OTHER =====")
    for key in ("blocked_reasons", "red_lines", "manual_checklist", "publish_note",
                "replaced_main_image_url", "title_readback", "platform_saved",
                "browser_executed", "published", "page_category"):
        if key in rec:
            print("  %s: %s" % (key, str(rec[key])[:400]))


if __name__ == "__main__":
    main()
