r"""修正 handler_media.py：只過濾頁尾 SAMPLE 編號的 DATE_TIME/regex 假陽性。

在專案根目錄執行：.\.venv\Scripts\python.exe .\fix_footer_datetime.py
不需要新依賴。會備份原檔並做語法檢查，不更動其他模組。
"""
from __future__ import annotations

import ast
from pathlib import Path
import shutil
from datetime import datetime

SRC = Path(__file__).resolve().parent / "handler_media.py"
OLD = '''        # 僅處理英文 NER 結果，不影響 Regex、中文 NER
        if source != "en":
            return False

        normalized = re.sub(r"\\s+", "", value).upper()

        # PII + FACE 被誤判為 ORGANIZATION
'''
NEW = '''        normalized = re.sub(r"\\s+", "", value).upper()

        # 頁尾「SAMPLE 01 / 07」是展示編號，不是 DATE_TIME。
        # 僅排除短編號 + regex + 同行 SAMPLE + 頁尾四個條件都成立的結果；
        # 不全域停用 DATE_TIME，也不影響真的生日、就醫/申請日期。
        if label == "DATE_TIME" and source == "regex" and normalized in {
            "01", "02", "03", "04", "05", "06", "07"
        }:
            x0, y0, x1, y1 = box[:4]  # OCR 像素座標；非 PDF 座標
            image_width, image_height = img.size
            center_y = (y0 + y1) / 2.0
            # 此規則只適用於 PDF 頁面最下方的展示頁碼。
            if y0 >= image_height * 0.88:
                # OCR 可能把 SAMPLE 與編號切成多個詞；只看同一行附近的詞。
                same_line_words = [
                    word for word in pdf_words
                    if abs((word["top"] + word["height"] / 2.0) - center_y)
                       <= max(10.0, (y1 - y0) * 0.85)
                    and word["left"] + word["width"] >= x0 - 180.0 * zoom
                    and word["left"] <= x1 + 30.0 * zoom
                ]
                footer_text = "".join(
                    str(w["text"]) for w in sorted(
                        same_line_words, key=lambda w: w["left"]
                    )
                ).upper()
                if "SAMPLE" in footer_text:
                    return True

        # 原有 Demo NER 過濾保留；其他 regex 類別不受影響。
        if source != "en":
            return False

        # PII + FACE 被誤判為 ORGANIZATION
'''


def main():
    if not SRC.is_file():
        raise SystemExit(f"找不到 {SRC}，請將本腳本放在 handler_media.py 同一層")
    content = SRC.read_text(encoding="utf-8-sig")
    if "# 頁尾「SAMPLE 01 / 07」是展示編號" in content:
        print("已安裝過此修正，不重複修改")
        return
    if content.count(OLD) != 1:
        raise SystemExit("找不到唯一的原始過濾程式區段；未修改檔案，請確認版本")
    changed = content.replace(OLD, NEW, 1)
    ast.parse(changed, filename=str(SRC))  # 寫入前先語法檢查
    backup = SRC.with_name(
        SRC.name + ".before_footer_fix_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".bak"
    )
    shutil.copy2(SRC, backup)
    SRC.write_text(changed, encoding="utf-8")
    print("已修改:", SRC)
    print("原始備份:", backup)
    print("語法檢查: PASS")
    print("請完全關閉 GUI 再重新開啟，並用新檔名產生新的 PDF")


if __name__ == "__main__":
    main()
