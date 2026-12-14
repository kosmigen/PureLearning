"""Check email contents and delivery without contacting Gmail."""
import json
import os
import unittest
from unittest.mock import patch

from scripts.send_quality_email import main, make_message


class QualityEmailTests(unittest.TestCase):
    def setUp(self):
        self.jobs = {
            "audit": {"result": "success", "outputs": {
                "browser": "success", "build": "success", "lighthouse": "success",
                "scores": json.dumps([{"url": "http://localhost:9333/blog/",
                                       "summary": {"performance": 0.96, "accessibility": 1, "seo": 0.87}}]),
                "report": "https://example.org/report",
            }},
            "maintenance": {"result": "skipped", "outputs": {}},
            "indexing": {"result": "skipped", "outputs": {}},
        }
        self.env = {
            "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "owner/repo",
            "GITHUB_RUN_ID": "12", "GITHUB_RUN_NUMBER": "5", "GITHUB_EVENT_NAME": "push",
            "GITHUB_SHA": "abcdef123456", "GMAIL_ADDRESS": "me@example.org",
            "GMAIL_APP_PASSWORD": "fake password", "QUALITY_RESULTS": json.dumps(self.jobs),
        }

    @patch("scripts.send_quality_email.smtplib.SMTP_SSL")
    def test_push_sends_one_report_to_self(self, connect):
        with patch.dict(os.environ, self.env, clear=True), patch("builtins.print"):
            main()
        smtp = connect.return_value.__enter__.return_value
        smtp.login.assert_called_once_with("me@example.org", "fakepassword")
        smtp.send_message.assert_called_once()
        msg = smtp.send_message.call_args.args[0]
        self.assertEqual(smtp.send_message.call_args.kwargs["to_addrs"], ["me@example.org"])
        self.assertIn("检测通过", msg["Subject"])
        body = msg.get_content()
        self.assertIn("博客  96 / 100 / 87", body)
        self.assertIn("https://example.org/report", body)
        self.assertNotIn("维护检查", body)
        self.assertNotIn("fakepassword", body)

    def test_failure_without_reports(self):
        self.jobs["audit"] = {"result": "failure", "outputs": {"build": "failure"}}
        self.jobs["maintenance"] = {"result": "failure", "outputs": {"links": "failure"}}
        self.env.update(QUALITY_RESULTS=json.dumps(self.jobs), GITHUB_EVENT_NAME="schedule")
        msg = make_message(self.env["GMAIL_ADDRESS"], self.env)
        self.assertIn("未通过", msg["Subject"])
        body = msg.get_content()
        self.assertIn("构建与站内链接  失败", body)
        self.assertIn("外链和图源  失败", body)
        self.assertIn("未生成评分", body)
        self.assertIn("https://github.com/owner/repo/actions/runs/12", body)
        self.assertNotIn("下载报告", body)

    @patch("scripts.send_quality_email.smtplib.SMTP_SSL")
    @patch("builtins.print")
    def test_no_credentials_no_delivery(self, output, connect):
        with patch.dict(os.environ, {}, clear=True):
            main()
        connect.assert_not_called()
        output.assert_called_once()
