import ast
import importlib.util
import os
import pathlib
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('installer', ROOT/'install_demo_footer_email_guard.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

class Tests(unittest.TestCase):
    def test_helper_mocked_candidate(self):
        # Extract only the helper from the source; avoid loading real Presidio/OCR.
        mod = ast.parse(installer.HELPER)
        ns = {'os':os, 're':__import__('re')}
        exec(compile(ast.Module(body=mod.body,type_ignores=[]),'<helper>','exec'),ns)
        f = ns['_demo_footer_email_guard']
        from types import SimpleNamespace
        img=SimpleNamespace(size=(1684,1464))
        words=[{'text':s,'left':x,'top':1300,'height':24} for s,x in [('PERSON',1300),('TW_PHONE',1380),('EMAIL',1410)]]
        invalid=(1378,1300,1470,1347,'PERSON','EMAIL',.8,'en')
        valid=(1378,1300,1470,1347,'EMAIL','person@example.com',.9,'regex')
        with patch.dict(os.environ,{'PII_DEMO_FOOTER_EMAIL_GUARD':'1'}):
            self.assertEqual(f([invalid,valid],words,img),[valid])
        with patch.dict(os.environ,{'PII_DEMO_FOOTER_EMAIL_GUARD':'0'}):
            self.assertEqual(f([invalid],words,img),[invalid])
    def test_context_needed(self):
        mod=ast.parse(installer.HELPER)
        ns={'os':os,'re':__import__('re')}
        exec(compile(ast.Module(body=mod.body,type_ignores=[]),'<helper>','exec'),ns)
        from types import SimpleNamespace
        candidate=(1378,1300,1470,1347,'PERSON','EMAIL',.8,'en')
        with patch.dict(os.environ,{'PII_DEMO_FOOTER_EMAIL_GUARD':'1'}):
            self.assertEqual(ns['_demo_footer_email_guard']([candidate],[{'text':'EMAIL','left':1378,'top':1300,'height':24}],SimpleNamespace(size=(1684,1464))),[candidate])

if __name__=='__main__': unittest.main()
