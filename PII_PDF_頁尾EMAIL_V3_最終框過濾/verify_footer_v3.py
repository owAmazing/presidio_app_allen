"""Compare 7-page original and masked PDFs. Does not save page images or OCR text."""
from __future__ import annotations
import argparse
import hashlib
from pathlib import Path
import fitz
import numpy as np

EXPECTED_SHA='df9362afb18880000ce85290e9055dd798126c16351c5cbd306e4e9f4b160b49'

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--original',type=Path,required=True)
    ap.add_argument('--masked',type=Path,required=True)
    a=ap.parse_args()
    original_hash=hashlib.sha256(a.original.read_bytes()).hexdigest()
    if original_hash!=EXPECTED_SHA:
        raise SystemExit('REFUSED: original source SHA256 is not the known synthetic test PDF')
    with fitz.open(a.original) as doc, fitz.open(a.masked) as out:
        if len(doc)!=7 or len(out)!=7:
            raise SystemExit('REFUSED: expected both PDFs to have exactly seven pages')
        safe_structure=(out.embfile_count()==0 and all(p.get_text().strip()=='' for p in out))
        all_clear=True
        print('Source SHA256: MATCH | pages: 7')
        for i in range(7):
            p=doc[i].get_pixmap(matrix=fitz.Matrix(1,1),alpha=False, colorspace=fitz.csRGB)
            q=out[i].get_pixmap(matrix=fitz.Matrix(1,1),alpha=False, colorspace=fitz.csRGB)
            if (p.width,p.height)!=(q.width,q.height):
                raise SystemExit('REFUSED: different page render dimensions')
            im1=np.frombuffer(p.samples,dtype=np.uint8).reshape(p.height,p.width,3)
            im2=np.frombuffer(q.samples,dtype=np.uint8).reshape(q.height,q.width,3)
            roi1=im1[648:675,687:737]
            roi2=im2[648:675,687:737]
            new_black=int(np.count_nonzero((np.max(roi2,axis=2)<15)&(np.mean(roi1,axis=2)>45)))
            clear=new_black<25
            all_clear &= clear
            print(f'page {i+1}: footer_added_black={new_black} pixels | '+('PASS' if clear else 'FAIL'))
        print('secure PDF structure:', 'PASS' if safe_structure else 'REVIEW')
        print('FOOTER RESULT:', 'PASS' if all_clear else 'FAIL')
        print('NOTE: This does not measure unknown PII recall or face GT coverage.')

if __name__=='__main__': main()
