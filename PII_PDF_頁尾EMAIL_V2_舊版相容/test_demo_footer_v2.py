"""Offline unit tests: no OCR/NER/YuNet, and no private image/text data."""
from pathlib import Path
import ast
import importlib.util
import os
import re
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('demo_installer', HERE / 'patch_demo_footer_v2.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

class DummyImage:
    size = (2048, 1782)  # 2x rendering of the 7-page source

class GuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = {'os': os, 're': re}
        # Execute only the standalone helper / scope code, not any model imports.
        exec(compile(installer.NEW_GUARD_AND_SCOPE, '<v2_helpers>', 'exec'), cls.ns)
        cls.guard = staticmethod(cls.ns['_demo_footer_email_guard'])
        cls.scope = staticmethod(cls.ns['_demo_footer_doc_scope_v2'])
        cls.ctx = cls.ns['_demo_footer_verified_v2']
        cls.box = (1680., 1590., 1770., 1628., 'EMAIL', 'EMAIL', 0.70, 'regex')

    def setUp(self):
        self.context_token = self.ctx.set(True)
        self.flag = patch.dict(os.environ, {'PII_DEMO_FOOTER_EMAIL_GUARD': '1'})
        self.flag.start()

    def tearDown(self):
        self.flag.stop()
        self.ctx.reset(self.context_token)

    def test_removes_known_footer_word_when_verified(self):
        self.assertEqual(self.guard([self.box], [], DummyImage()), [])

    def test_does_not_remove_actual_email_address(self):
        address = (*self.box[:5], 'sensitive@example.com', None, 'regex')
        self.assertEqual(self.guard([address], [], DummyImage()), [address])

    def test_does_not_remove_card_email(self):
        card = (1700., 710., 1790., 745., 'EMAIL', 'EMAIL', None, 'regex')
        self.assertEqual(self.guard([card], [], DummyImage()), [card])

    def test_no_opt_in_flag(self):
        os.environ['PII_DEMO_FOOTER_EMAIL_GUARD'] = '0'
        self.assertEqual(self.guard([self.box], [], DummyImage()), [self.box])

    def test_no_verified_doc(self):
        tmp = self.ctx.set(False)
        try:
            self.assertEqual(self.guard([self.box], [], DummyImage()), [self.box])
        finally:
            self.ctx.reset(tmp)

    def test_no_label_other_than_email(self):
        box = (*self.box[:5], 'PERSON', None, 'en')
        self.assertEqual(self.guard([box], [], DummyImage()), [box])

    def test_reject_unknown_layout(self):
        with self.assertRaises(ValueError):
            installer.patched('def mask_pdf(x):\n    return x\n')

    def test_idempotent(self):
        src = installer.MARK_V2 + '\n'
        self.assertEqual(installer.patched(src), src)

    def test_wrong_file_hash_never_verifies(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / 'other.pdf'
            path.write_bytes(b'not the known seven page PDF')
            def fake_mask(path):
                return self.ctx.get()
            wrapper = self.scope(fake_mask)
            self.assertFalse(wrapper(path))

if __name__ == '__main__':
    unittest.main(verbosity=2)
