"""Verify SMTP logo embedding without connecting to an SMTP server."""
import ast
from email import policy
from email.parser import BytesParser
from email.mime.multipart import MIMEMultipart
import sys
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
    # Use the publisher's actual standard-library imports so a bad import or
    # missing dependency fails here instead of being hidden by injected names.
    imports = [
        n for n in tree.body
        if (isinstance(n, ast.Import)
            and all(a.name.split(".")[0] in sys.stdlib_module_names for a in n.names))
        or (isinstance(n, ast.ImportFrom)
            and n.module and n.module.split(".")[0] in sys.stdlib_module_names)
    ]
    namespace = {
        "INSTALL_PATH": str(install_path),
        "mylog": lambda *args: None,
    }
    exec(compile(ast.Module(body=[*imports, helper], type_ignores=[]), str(path), "exec"), namespace)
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
        self.assertRegex(str(image["Content-ID"]), r"^<[0-9a-f]{32}@netalertx\.invalid>$")
        self.assertIn("cid:" + image["Content-ID"][1:-1], html.get_content())
        self.assertNotIn(URL, html.get_content())
        self.assertEqual(image.get_payload(decode=True),
                         (ROOT / "front/img/NetAlertX_logo.png").read_bytes())

    def test_unique_content_ids(self):
        ids = []
        for _ in range(2):
            msg = build_message(ROOT, f'<img src="{URL}">')
            image = list(list(msg.iter_parts())[1].iter_parts())[1]
            ids.append(str(image["Content-ID"]))
        self.assertNotEqual(*ids)

    def test_missing_logo(self):
        for logo in (
            f'<img src="{URL}" alt="NetAlertX Logo" />',
            f"<IMG alt='NetAlertX Logo' src='{URL}'>",
            f'<img src={URL}>',
        ):
            with self.subTest(logo=logo), tempfile.TemporaryDirectory() as directory:
                other = '<img src="cid:other" alt="Other image">'
                msg = build_message(directory, logo + other + "Report")
                plain, html = list(msg.iter_parts())
                self.assertEqual(plain.get_content_type(), "text/plain")
                self.assertEqual(html.get_content_type(), "text/html")
                self.assertEqual(html.get_content().strip(), other + "Report")

    def test_custom_html_without_logo(self):
        body = "<p>Custom report</p>"
        msg = build_message(ROOT, body)
        plain, html = list(msg.iter_parts())
        self.assertEqual(html.get_content_type(), "text/html")
        self.assertEqual(html.get_content().strip(), body)
