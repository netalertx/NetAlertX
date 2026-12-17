"""Verify SMTP logo embedding without connecting to an SMTP server."""
import ast
from email import policy
from email.parser import BytesParser
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import make_msgid
import os
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
URL = "https://netalertx.com/NetAlertX_logo.png"


def build_message(install_path, body):
    path = ROOT / "server/plugins/_publisher_email/email_smtp.py"
    tree = ast.parse(path.read_text())
    helper = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                  and n.name == "attach_report_body")
    namespace = {
        "os": os, "INSTALL_PATH": str(install_path),
        "MIMEImage": MIMEImage, "MIMEMultipart": MIMEMultipart,
        "MIMEText": MIMEText, "make_msgid": make_msgid,
        "mylog": lambda *args: None,
    }
    exec(compile(ast.Module(body=[helper], type_ignores=[]), str(path), "exec"), namespace)
    msg = MIMEMultipart("alternative")
    namespace["attach_report_body"](msg, body, "Plain text report")
    return BytesParser(policy=policy.default).parsebytes(msg.as_bytes())


class TestSMTPInlineLogo(unittest.TestCase):
    def test_inline_logo(self):
        msg = build_message(ROOT, f'<img src="{URL}">')
        plain, related = list(msg.iter_parts())
        self.assertEqual(plain.get_content_type(), "text/plain")
        self.assertEqual(plain.get_content().strip(), "Plain text report")
        self.assertEqual(related.get_content_type(), "multipart/related")
        html, image = list(related.iter_parts())
        self.assertEqual(html.get_content_type(), "text/html")
        self.assertEqual(image.get_content_type(), "image/png")
        self.assertEqual(image.get_content_disposition(), "inline")
        self.assertEqual(image["Content-Transfer-Encoding"], "base64")
        self.assertIn("cid:" + image["Content-ID"][1:-1], html.get_content())
        self.assertNotIn(URL, html.get_content())
        self.assertEqual(image.get_payload(decode=True),
                         (ROOT / "front/img/NetAlertX_logo.png").read_bytes())

    def test_missing_logo(self):
        with tempfile.TemporaryDirectory() as directory:
            msg = build_message(directory, f'<img src="{URL}">Report')
        plain, html = list(msg.iter_parts())
        self.assertEqual(html.get_content_type(), "text/html")
        self.assertNotIn(URL, html.get_content())
        self.assertIn("Report", html.get_content())

    def test_custom_html_without_logo(self):
        body = "<p>Custom report</p>"
        msg = build_message(ROOT, body)
        plain, html = list(msg.iter_parts())
        self.assertEqual(html.get_content_type(), "text/html")
        self.assertEqual(html.get_content().strip(), body)
