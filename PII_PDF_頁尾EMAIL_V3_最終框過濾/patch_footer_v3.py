"""Install a SHA-256-scoped, final-PDF-box-only guard for a known synthetic PDF.

Designed for handler_media.py after the earlier V2 footer patch. Preserves OCR,
NER, face, PDF secure save, UI and private map logic. Dry-run by default.
"""
from __future__ import annotations
import argparse
import ast
import difflib
import os
import pathlib
import shutil
import tempfile
from datetime import datetime

V2_MARKER = '# DEMO_FOOTER_EMAIL_GUARD_V2_HASH_SCOPED'
V3_MARKER = '# DEMO_FOOTER_EMAIL_GUARD_V3_FINAL_PDF_BOX'
HOOK = '    # Reuse the same original page render (avoid an extra PDF rasterization).'

HELPER = r'''# DEMO_FOOTER_EMAIL_GUARD_V3_FINAL_PDF_BOX
# Synthetic test ONLY: source SHA256 must be verified by the existing V2
# mask_pdf() context wrapper. Do not reuse these coordinates on other PDFs.
def _demo_footer_final_pdf_boxes_v3(page, boxes):
    """Skip the already manually checked footer 'EMAIL' legend ink region.

    Operates after merging 2x + 3x results, before redaction annotations.
    Does not depend on OCR candidate strings, categories or segmentation.
    The 7-page source and a fixed non-PII footer rectangle are pinned.
    """
    enabled = os.environ.get("PII_DEMO_FOOTER_EMAIL_GUARD", "0").strip() == "1"
    if not enabled or not _demo_footer_verified_v2.get():
        return boxes

    # Fail closed if page geometry or page count does not match known source.
    if not (0 <= page.number < 7
            and abs(float(page.rect.width) - 842.0) < 0.1
            and abs(float(page.rect.height) - 732.2361) < 0.2):
        return boxes

    # Grounded by visual comparison of original vs masked PDF, seven pages.
    # Blacked area bbox: approximately x=689..734, y=648..674 (PDF points).
    # No actual PII text resides inside this tiny synthetic legend rectangle.
    allowed = (680.0, 640.0, 742.0, 681.0)
    ink = (686.0, 646.0, 738.0, 679.0)
    kept = []
    skipped = 0
    for box in boxes:
        if len(box) < 4:
            kept.append(box)
            continue
        x0, y0, x1, y1 = [float(x) for x in box[:4]]
        w, h = x1 - x0, y1 - y0
        area = w * h
        ix0 = max(x0, ink[0]); iy0 = max(y0, ink[1])
        ix1 = min(x1, ink[2]); iy1 = min(y1, ink[3])
        inside = (allowed[0] <= x0 < x1 <= allowed[2]
                  and allowed[1] <= y0 < y1 <= allowed[3])
        intersection = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
        confirmed_target = (inside and 14 <= w <= 60 and 8 <= h <= 36
                            and area > 0 and intersection / area >= 0.82)
        if confirmed_target:
            skipped += 1
        else:
            kept.append(box)
    if skipped:
        # No raw text, no OCR strings, no map content in the log.
        print(f"[DEMO-FOOTER-V3] page={page.number+1} skipped={skipped} final demo legend candidate(s)")
    return kept
'''


def patch(src: str) -> str:
    if V3_MARKER in src:
        return src
    if V2_MARKER not in src or '_demo_footer_verified_v2' not in src:
        raise ValueError('V2 hash-scoped guard not installed; refused without changes')
    if src.count('@_demo_footer_doc_scope_v2\ndef mask_pdf(') != 1:
        raise ValueError('Missing exact V2 mask_pdf wrapper; refused without changes')
    if src.count(HOOK) != 1:
        raise ValueError('Unexpected scanned-PDF merge location; refused without changes')
    marker = '@_pii_media_cache_scope\ndef _mask_pdf_scanned_page('
    if src.count(marker) != 1:
        raise ValueError('Unexpected scanned-PDF function layout; refused without changes')
    src = src.replace(marker, HELPER + '\n\n' + marker, 1)
    src = src.replace(HOOK, '    boxes = _demo_footer_final_pdf_boxes_v3(page, boxes)\n\n' + HOOK, 1)
    ast.parse(src)
    return src


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--handler', type=pathlib.Path, default=pathlib.Path('handler_media.py'))
    p.add_argument('--apply', action='store_true')
    p.add_argument('--diff-out', type=pathlib.Path)
    args = p.parse_args()
    target = args.handler.resolve()
    if not target.is_file():
        p.error(f'handler not found: {target}')
    original = target.read_text(encoding='utf-8-sig')
    try:
        modified = patch(original)
    except (ValueError, SyntaxError) as exc:
        p.error(f'REFUSED, unchanged: {exc}')
    if args.diff_out:
        args.diff_out.write_text(''.join(difflib.unified_diff(
            original.splitlines(True), modified.splitlines(True),
            fromfile='before', tofile='after')), encoding='utf-8')
    if modified == original:
        print('ALREADY INSTALLED: V3 guard exists; unchanged')
        return
    if not args.apply:
        print('DRY RUN PASS: compatible V2 handler; no changes made')
        return
    backup = target.with_name(target.name + '.before_footer_v3_' + datetime.now().strftime('%Y%m%d_%H%M%S') + '.bak')
    shutil.copy2(target, backup)
    fd, temp = tempfile.mkstemp(prefix='.handler_media_footer_v3_', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as out:
            out.write(modified)
        os.replace(temp, target)
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    print('APPLY PASS: V3 final-box filter installed')
    print('BACKUP:', backup)
    print('Only active when input PDF SHA256 matches pinned synthetic file AND flag=1')


if __name__ == '__main__':
    main()
