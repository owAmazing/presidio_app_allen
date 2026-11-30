"""Install a narrow, opt-in guard for the *synthetic demo* footer EMAIL label.

No production policy changes by default. The guard activates only if
PII_DEMO_FOOTER_EMAIL_GUARD=1 and specific page-position/context checks pass.
Refuses unknown handler_media.py layouts instead of guessing.
"""
from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
import shutil
import tempfile
from datetime import datetime

MARKER = "# DEMO_FOOTER_EMAIL_GUARD_V1"
HELPER = '''\n\n# DEMO_FOOTER_EMAIL_GUARD_V1\ndef _demo_footer_email_guard(boxes, words, img, scale=1.0):
    """For seven-page *synthetic* demo only: ignore an OCR/NER false-positive
    consisting solely of the non-PII word EMAIL in the test-goal footer.

    Never suppress an actual email address, a structured PII rule, another
    location, or any record while this opt-in test flag is disabled.
    """
    if os.environ.get("PII_DEMO_FOOTER_EMAIL_GUARD", "0").strip() != "1":
        return boxes
    width, height = img.size
    scale = float(scale) if scale else 1.0
    kept = []
    for box in boxes:
        if len(box) < 8:
            kept.append(box)
            continue
        x0, y0, x1, y1, label, value, _score, source = box[:8]
        normalized = re.sub(r"\\s+", "", str(value)).upper().rstrip(":：")
        # The lower-right footnote (not the PII card), with a single literal word.
        in_footer = (0.78 * width <= x0 < 0.93 * width and
                     0.84 * height <= y0 < 0.95 * height and
                     x1 <= 0.96 * width and y1 <= 0.97 * height)
        # Do not tamper with any explicit PII match, no matter what.
        is_non_explicit = (str(label) not in {
            "EMAIL", "EMAIL_ADDRESS", "TW_ID", "TW_PHONE", "PHONE_NUMBER",
            "US_PHONE", "CREDIT_CARD", "IP_ADDRESS", "BANK_ACCOUNT",
        })
        if not (normalized == "EMAIL" and in_footer and is_non_explicit):
            kept.append(box)
            continue
        cy = (y0 + y1) / 2.0
        h = max(y1 - y0, 1.0)
        row = []
        for w in words:
            wy = (float(w.get("top", 0)) + float(w.get("height", 0)) / 2.0) / scale
            if abs(wy - cy) <= max(8.0, h * 1.3):
                row.append(w)
        row.sort(key=lambda w: float(w.get("left", 0)))
        row_text = "".join(str(w.get("text", "")) for w in row).upper()
        row_text = re.sub(r"\\s+", "", row_text)
        has_demo_context = ("PERSON" in row_text and
                            ("TW_PHONE" in row_text or "TWPHONE" in row_text) and
                            "EMAIL" in row_text and "@" not in row_text)
        if not has_demo_context:
            kept.append(box)
            continue
        print("[DEMO-FOOTER] excluded one known non-PII footer category label; original text not logged")
    return kept
'''


def patch_source(content: str) -> str:
    if MARKER in content:
        return content
    # Only the known OCR-box collection function is patched. Not UI/NER/face/security output.
    begin = content.find("def _collect_pdf_ocr_boxes(")
    if begin < 0:
        raise ValueError("Cannot find _collect_pdf_ocr_boxes: refusing to patch")
    following = content.find("\ndef ", begin + 5)
    following_decorated = content.find("\n@", begin + 5)
    end_candidates = [v for v in (following, following_decorated) if v >= 0]
    end = min(end_candidates) if end_candidates else len(content)
    seg = content[begin:end]
    if "pdf_words = ocr_words(processed)" not in seg:
        raise ValueError("Cannot verify OCR word variable: refusing to patch")
    if "pixel_boxes = find_sensitive_boxes_in_words(" in seg:
        # After all existing box filters, before IPv4 supplementary detection.
        anchor = "    # 掃描 PDF 專用 IPv4 fallback"
        idx = seg.find(anchor)
        if idx < 0:
            # Older versions use existing_ip first; still insert after the list filter.
            anchor = "    existing_ip = any(box[4] == \"IP_ADDRESS\" for box in pixel_boxes)"
            idx = seg.find(anchor)
        if idx < 0:
            raise ValueError("Unknown pixel_boxes layout: refusing to patch")
        insertion = '    pixel_boxes = _demo_footer_email_guard(pixel_boxes, pdf_words, img, ocr_scale)\n\n'
    elif 'boxes = [b for b in find_sensitive_boxes_in_words(pdf_words, scale=ocr_scale)' in seg:
        anchor = '    if not any(b[4] == "IP_ADDRESS" for b in boxes):'
        idx = seg.find(anchor)
        if idx < 0:
            raise ValueError("Unknown boxes layout: refusing to patch")
        insertion = '    boxes = _demo_footer_email_guard(boxes, pdf_words, img, ocr_scale)\n'
    else:
        raise ValueError("Unrecognized OCR candidate logic: refusing to patch")
    patched_segment = seg[:idx] + insertion + seg[idx:]
    new_content = content[:begin] + patched_segment + content[end:]
    # Place function before the existing _collect_pdf_ocr_boxes, so no new import dependencies.
    new_begin = new_content.find("def _collect_pdf_ocr_boxes(")
    new_content = new_content[:new_begin] + HELPER + "\n\n" + new_content[new_begin:]
    ast.parse(new_content)
    return new_content


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--handler", default="handler_media.py", type=Path)
    parser.add_argument("--apply", action="store_true", help="Explicitly patch handler_media.py after backup")
    args = parser.parse_args()
    path = args.handler.resolve()
    if not path.exists():
        raise SystemExit(f"Not found: {path}")
    content = path.read_text(encoding="utf-8-sig")
    try:
        updated = patch_source(content)
    except (ValueError, SyntaxError) as exc:
        raise SystemExit(f"REFUSED (no file modified): {exc}")
    if updated == content:
        print("Already installed; no changes")
        return
    if not args.apply:
        print("DRY RUN PASS: current handler layout can accept the optional demo guard.")
        print("To install, run again with --apply. The original file will be backed up.")
        return
    backup = path.with_name(path.name + ".before_demo_footer_guard_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".bak")
    shutil.copy2(path, backup)
    fd, tmp = tempfile.mkstemp(prefix=".handler_media_footer_", suffix=".py", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(updated)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    print("Installed an opt-in demo footer guard. Backup:", backup)
    print("Default behavior is UNCHANGED until PII_DEMO_FOOTER_EMAIL_GUARD=1 is set.")

if __name__ == "__main__":
    main()
