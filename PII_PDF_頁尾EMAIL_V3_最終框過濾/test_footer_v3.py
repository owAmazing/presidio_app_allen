"""Privacy-preserving unit tests; no OCR, NER, YuNet or original text output."""
import ast
import os
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from patch_footer_v3 import HELPER, V3_MARKER, patch

ORIGINAL = pathlib.Path(__file__).parent.parent / '貼上的文字 (1)(20261130-105948).txt'

class Flag:
    def __init__(self, value=True): self.value = value
    def get(self): return self.value

class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = dict(os=os, _demo_footer_verified_v2=Flag(True))
        exec(compile(ast.parse(HELPER), '<v3-helper>', 'exec'), names)
        cls.function = staticmethod(names['_demo_footer_final_pdf_boxes_v3'])
        cls.page = SimpleNamespace(number=0, rect=SimpleNamespace(width=842.0, height=732.2361))

    def run_filter(self, boxes, verified=True, flag='1', page=None):
        self.function.__globals__['_demo_footer_verified_v2'].value = verified
        old = os.environ.get('PII_DEMO_FOOTER_EMAIL_GUARD')
        os.environ['PII_DEMO_FOOTER_EMAIL_GUARD'] = flag
        try:
            return self.function(page or self.page, boxes)
        finally:
            if old is None: os.environ.pop('PII_DEMO_FOOTER_EMAIL_GUARD', None)
            else: os.environ['PII_DEMO_FOOTER_EMAIL_GUARD'] = old

    def test_matches_all_seven_observed_footer_rectangles(self):
        for pageno in range(7):
            pg=SimpleNamespace(number=pageno,rect=self.page.rect)
            self.assertEqual(self.run_filter([(689.,650.,734.,674.,'FOO','not logged',None,'en')],page=pg), [])

    def test_other_pii_in_cards_stays(self):
        b=(590.,298.,780.,334.,'EMAIL','redacted',None,'regex')
        self.assertEqual(self.run_filter([b]),[b])

    def test_footer_other_region_stays(self):
        b=(635.,697.,696.,715.,'DATE_TIME','redacted',None,'regex')
        self.assertEqual(self.run_filter([b]),[b])

    def test_larger_or_crossing_candidate_stays(self):
        b=(665.,641.,748.,679.,'EMAIL','redacted',None,'regex')
        self.assertEqual(self.run_filter([b]),[b])

    def test_disabled_stays(self):
        b=(689.,650.,734.,674.,'EMAIL','redacted',None,'regex')
        self.assertEqual(self.run_filter([b],flag='0'),[b])

    def test_other_sha_scope_stays(self):
        b=(689.,650.,734.,674.,'EMAIL','redacted',None,'regex')
        self.assertEqual(self.run_filter([b],verified=False),[b])

    def test_other_page_geometry_stays(self):
        b=(689.,650.,734.,674.,'EMAIL','redacted',None,'regex')
        pg=SimpleNamespace(number=0,rect=SimpleNamespace(width=900.,height=800.))
        self.assertEqual(self.run_filter([b],page=pg),[b])

    def test_other_page_index_stays(self):
        b=(689.,650.,734.,674.,'EMAIL','redacted',None,'regex')
        pg=SimpleNamespace(number=7,rect=self.page.rect)
        self.assertEqual(self.run_filter([b],page=pg),[b])

    def test_v1_refused(self):
        self.assertRaises(ValueError,patch, "# DEMO_FOOTER_EMAIL_GUARD_V1\n")

    def test_idempotence(self):
        # Marker detection ensures re-running cannot stack duplicate filters.
        self.assertEqual(patch(V3_MARKER),V3_MARKER)

if __name__ == '__main__': unittest.main(verbosity=2)
