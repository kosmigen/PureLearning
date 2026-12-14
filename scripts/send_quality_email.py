"""Send one Site quality run to the configured Gmail account."""
import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import urlsplit


STATUS = {"success": "通过", "failure": "失败", "skipped": "跳过", "cancelled": "已取消"}
PAGES = {"/": "首页", "/blog/": "博客", "/notes/overview/": "文档", "/about/finance/": "理财"}


def scores(raw):
    if not raw:
        return ["未生成评分，请查看运行日志。"]
    rows = {}
    for item in json.loads(raw):
        path = urlsplit(item["url"]).path
        summary = item["summary"]
        values = [summary.get(key) for key in ("performance", "accessibility", "seo")]
        rows[path] = " / ".join("—" if n is None else f"{n * 100:.0f}" for n in values)
    return [f"{name}  {rows.get(path, '无数据')}" for path, name in PAGES.items()]


def make_message(address, env):
    jobs = json.loads(env["QUALITY_RESULTS"])
    audit = jobs["audit"]["outputs"]
    run = f'{env["GITHUB_SERVER_URL"]}/{env["GITHUB_REPOSITORY"]}/actions/runs/{env["GITHUB_RUN_ID"]}'
    trigger = {"push": "推送", "workflow_dispatch": "手动运行", "schedule": "定期检测"}
    passed = jobs["audit"]["result"] == "success" and all(
        job["result"] in ("success", "skipped") for job in jobs.values()
    )
    msg = EmailMessage()
    msg["From"] = msg["To"] = address
    msg["Subject"] = f'Kosmigen 网站检测{"通过" if passed else "未通过"} · #{env["GITHUB_RUN_NUMBER"]}'
    lines = [f'{trigger.get(env["GITHUB_EVENT_NAME"], "检测")} · main · {env["GITHUB_SHA"][:8]}', ""]
    for key, title, checks in (
        ("audit", "网站检测", {"build": "构建与站内链接", "browser": "浏览器交互与截图", "lighthouse": "Lighthouse"}),
        ("maintenance", "维护检查", {"links": "外链和图源", "npm": "JavaScript 依赖", "python": "Python 依赖"}),
        ("indexing", "Google 收录查询", {}),
    ):
        job = jobs[key]
        if job["result"] == "skipped":
            continue
        lines.append(f'{title} · {STATUS[job["result"]]}')
        for step, name in checks.items():
            lines.append(f'  {name}  {STATUS.get(job["outputs"].get(step), "无结果")}')
        lines.append("")
    lines.append("Lighthouse 代表性结果（性能 / 无障碍 / SEO）")
    lines.extend(scores(audit.get("scores")))
    lines.extend(["", "查看日志与警告", run])
    if audit.get("report"):
        lines.extend(["", "下载报告和截图（保留 14 天）", audit["report"]])
    msg.set_content("\n".join(lines))
    return msg


def main():
    address = os.environ.get("GMAIL_ADDRESS", "").strip()
    password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    if not address or not password:
        print("::warning::未配置 GMAIL_ADDRESS 或 GMAIL_APP_PASSWORD，跳过检测邮件。")
        return
    message = make_message(address, os.environ)
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=30) as smtp:
            smtp.login(address, password)
            smtp.send_message(message, from_addr=address, to_addrs=[address])
    except OSError as exc:
        raise SystemExit(f"::error::检测邮件发送失败（{type(exc).__name__}），请检查 Gmail 授权和网络。") from None
    print("Gmail 已接收检测邮件。")


if __name__ == "__main__":
    main()
