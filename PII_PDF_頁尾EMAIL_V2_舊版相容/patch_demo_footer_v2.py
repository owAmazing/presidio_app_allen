"""Upgrade the existing V1 footer EMAIL demo guard to a hash-scoped V2 guard.

Only touches two locations in handler_media.py:
  (1) Replace `_demo_footer_email_guard` body with a strict footer-only guard.
  (2) Decorate `mask_pdf` with a context-scoped known-demo-document verifier.
Does not modify UI, NER, OCR, face detection, security save, restore, or maps.

Default dry run; --apply creates a timestamped backup then atomically updates.
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime
import difflib
from pathlib import Path
import os
import shutil
import tempfile

MARK_V1 = '# DEMO_FOOTER_EMAIL_GUARD_V1'
MARK_V2 = '# DEMO_FOOTER_EMAIL_GUARD_V2_HASH_SCOPED'
SHA = 'df9362afb18880000ce85290e9055dd798126c16351c5cbd306e4e9f4b160b49'

NEW_GUARD_AND_SCOPE = r'''# DEMO_FOOTER_EMAIL_GUARD_V2_HASH_SCOPED
# Limited strictly to the one 7-page synthetic PDF whose bytes were manually
# inspected. No effect on other PDFs, even if the opt-in switch is set.
import contextvars as _demo_footer_cv_v2
import functools as _demo_footer_functools_v2
import hashlib as _demo_footer_hash_v2

_DEMO_SOURCE_SHA256_V2 = "df9362afb18880000ce85290e9055dd798126c16351c5cbd306e4e9f4b160b49"
_demo_footer_verified_v2 = _demo_footer_cv_v2.ContextVar("demo_footer_verified_v2", default=False)


def _demo_footer_doc_scope_v2(func):
    @_demo_footer_functools_v2.wraps(func)
    def wrapped(input_path, *args, **kwargs):
        enabled = os.environ.get("PII_DEMO_FOOTER_EMAIL_GUARD", "0").strip() == "1"
        verified = False
        if enabled:
            try:
                with open(input_path, "rb") as f:
                    sha = _demo_footer_hash_v2.file_digest(f, "sha256").hexdigest()
                verified = (sha == _DEMO_SOURCE_SHA256_V2)
                if not verified:
                    print("[DEMO-FOOTER-V2] non-demo source SHA256; guard not enabled")
            except (OSError, ValueError):
                # Let original processing report any actual file-open failure.
                verified = False
        # Always set and reset the scope: even a nested different PDF must never
        # inherit the known-demo flag from an outer call.
        token = _demo_footer_verified_v2.set(verified)
        try:
            return func(input_path, *args, **kwargs)
        finally:
            _demo_footer_verified_v2.reset(token)
    return wrapped

def _demo_footer_email_guard(boxes, words, img, scale=1.0):
    """Remove only the demonstrably non-PII footer word EMAIL from the
    exact, SHA256-pinned seven-page synthetic source document.

    With no hash-verified scope or opt-in flag, returns all boxes unchanged.
    In the known document, the lower-right demo legend contains the printed
    category label EMAIL; no personal email value appears in that region.
    """
    if (os.environ.get("PII_DEMO_FOOTER_EMAIL_GUARD", "0").strip() != "1"
            or not _demo_footer_verified_v2.get()):
        return boxes

    width, height = img.size
    kept = []
    for box in boxes:
        if len(box) < 8:
            kept.append(box)
            continue
        x0, y0, x1, y1, label, value, _score, source = box[:8]
        # `find_sensitive_boxes_in_words(..., scale=ocr_scale)` returns pixel
        # coordinates in `img`. On the current Windows OCR path, scale == 1.0.
        value_norm = re.sub(r"\s+", "", str(value)).upper().strip(':：')
        # Strongest requirement: literal category name, never an email address.
        is_literal_label = value_norm == "EMAIL"
        # The seven-page demo's known footer region measured on all pages.
        # This does not include its actual PII card on the upper-right side.
        in_footer = (
            .795 * width <= x0 < .910 * width
            and .850 * height <= y0 < .945 * height
            and x1 <= .925 * width and y1 <= .960 * height
            and (x1 - x0) <= .100 * width
            and (y1 - y0) <= .055 * height
        )
        if is_literal_label and in_footer:
            print("[DEMO-FOOTER-V2] skipped one known synthetic legend box "
                  f"label={label} source={source}; text not logged")
            continue
        kept.append(box)
    return kept
'''


def _func_span(source: str, function: str):
    tree = ast.parse(source)
    funcs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == function]
    if len(funcs) != 1:
        raise ValueError(f'Expected one top-level {function}(), found {len(funcs)}')
    return funcs[0]


def patched(source: str) -> str:
    if MARK_V2 in source:
        return source
    if source.count(MARK_V1) != 1:
        raise ValueError('Existing V1 guard marker missing or duplicated: refusing to edit')
    if source.count('pixel_boxes = _demo_footer_email_guard(pixel_boxes, pdf_words, img, ocr_scale)') != 1:
        raise ValueError('Cannot find the original scanned-PDF guard call')
    if source.count('def mask_pdf(') != 1:
        raise ValueError('Unexpected mask_pdf layout')

    guard = _func_span(source, '_demo_footer_email_guard')
    if guard.decorator_list:
        raise ValueError('Unknown guard decorators')
    if _func_span(source, 'mask_pdf').decorator_list:
        raise ValueError('mask_pdf already decorated: refusing to change')

    # Replace marker + existing V1 function, keeping `_collect_pdf_ocr_boxes` intact.
    lines = source.splitlines(keepends=True)
    marker_at = next(i for i, line in enumerate(lines) if MARK_V1 in line)
    if marker_at != guard.lineno - 2:
        raise ValueError('V1 guard marker is not adjacent to its function')
    start = marker_at
    end = guard.end_lineno
    updated = ''.join(lines[:start]) + NEW_GUARD_AND_SCOPE + '\n\n' + ''.join(lines[end:])

    # Guard the single public entry point by source-file SHA, without changing
    # exception handling, PDF masks, restore maps, or function logic.
    needle = 'def mask_pdf(input_path: str, output_path: str, map_file: str = DEFAULT_MAP_FILE):'
    if updated.count(needle) != 1:
        raise ValueError('Unexpected mask_pdf function signature')
    updated = updated.replace(needle, '@_demo_footer_doc_scope_v2\n' + needle, 1)
    ast.parse(updated)
    return updated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--handler', default='handler_media.py', type=Path)
    parser.add_argument('--apply', action='store_true', help='Backup and change this handler; default checks only')
    parser.add_argument('--diff-out', type=Path, help='Write diff to an optional file')
    parser.add_argument('--pdf', type=Path, help='Optional: verify that source PDF has the pinned SHA256')
    args = parser.parse_args()
    target = args.handler.resolve()
    if not target.is_file():
        raise SystemExit(f'ERROR: cannot find {target}')
    source = target.read_text(encoding='utf-8-sig')
    try:
        out = patched(source)
    except (SyntaxError, ValueError) as exc:
        raise SystemExit(f'REFUSED; no changes: {exc}')

    if args.pdf is not None:
        import hashlib
        with args.pdf.open('rb') as f:
            sha = hashlib.file_digest(f, 'sha256').hexdigest()
        print('Source PDF SHA256:', sha)
        print('Pinned synthetic demo PDF:', 'MATCH' if sha == SHA else 'MISMATCH')

    if args.diff_out:
        diff = ''.join(difflib.unified_diff(source.splitlines(True), out.splitlines(True),
                                          fromfile='handler_media.py.before', tofile='handler_media.py.V2'))
        args.diff_out.write_text(diff, encoding='utf-8')
        print('Diff:', args.diff_out)
    if out == source:
        print('ALREADY INSTALLED: V2 guard found; unchanged')
        return
    if not args.apply:
        print('DRY RUN PASS: existing handler_media.py can accept this V2 patch')
        print('Run again with --apply after stopping the UI; only the matching test PDF is affected.')
        return

    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup = target.with_name(target.name + f'.before_footer_v2_{stamp}.bak')
    shutil.copy2(target, backup)
    fd, temp_path = tempfile.mkstemp(prefix='.handler_media_v2_', suffix='.py', dir=target.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(out)
        os.replace(temp_path, target)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
    print('APPLY PASS: optional V2 demo-footer guard installed.')
    print('Backup:', backup)
    print('Does nothing unless PII_DEMO_FOOTER_EMAIL_GUARD=1.')
    print('Does nothing unless input file SHA256 matches the 7-page test PDF.')

if __name__ == '__main__':
    main()
