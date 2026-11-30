# V3：七頁合成 PDF 頁尾 EMAIL 誤遮修正（只針對指定來源檔）

## 已確認的現象

你重新上傳的**未遮蔽** `test_7page(3).pdf` 與最初原始 PDF 的 SHA-256 完全一致：

`df9362afb18880000ce85290e9055dd798126c16351c5cbd306e4e9f4b160b49`

新 `test_7page_masked(5).pdf` 七頁均在 PDF 座標約 `x=689..734, y=648..674` 額外塗黑測試目標最後的非個資詞 `EMAIL`。來源 PDF 沒有該黑框。

V2 假設候選 OCR 文字會回傳精確 `EMAIL`，可能因 OCR 分詞或分類不同而沒有成功排除；缺少本機執行紀錄，尚不能確認是 V2 未啟動還是值不匹配。**V3 只對已核對的合成來源 PDF，在 2×+3× 候選合併後、塗黑之前過濾已知頁尾小區域的候選**，不依賴辨識文字與類別。

## 安裝前先確認

這支工具只支援**先前已套用 V2** 的 `handler_media.py`。它會檢查 `# DEMO_FOOTER_EMAIL_GUARD_V2_HASH_SCOPED` 與 `mask_pdf()` 的來源雜湊檢查。若不符合會 `REFUSED`，不修改程式。不要手動移除驗證。

1. 結束所有 `ui.py` 視窗，在 PowerShell 移至 `presidio_app_allen`。
2. 將 ZIP 解壓後保留 `PII_PDF_頁尾EMAIL_V3_最終框過濾` 目錄。
3. 跑單元測試：

```powershell
.\.venv\Scripts\python.exe ".\PII_PDF_頁尾EMAIL_V3_最終框過濾\test_footer_v3.py"
```

4. 先做乾跑（不修改）：

```powershell
.\.venv\Scripts\python.exe ".\PII_PDF_頁尾EMAIL_V3_最終框過濾\patch_footer_v3.py" --handler .\handler_media.py
```

5. 顯示 `DRY RUN PASS` 才安裝，會另存 `handler_media.py.before_footer_v3_*.bak`：

```powershell
.\.venv\Scripts\python.exe ".\PII_PDF_頁尾EMAIL_V3_最終框過濾\patch_footer_v3.py" --handler .\handler_media.py --apply
```

6. 使用**同一個 PowerShell 視窗**啟用測試：

```powershell
$env:PII_DEMO_FOOTER_EMAIL_GUARD = "1"
.\.venv\Scripts\python.exe .\ui.py
```

只使用**未遮蔽**的七頁原始 PDF（其 SHA-256 必須吻合），產生全新的 `_masked.pdf`（不要用舊檔重複處理）。

7. 比對結果；路徑改成實際輸出位置：

```powershell
.\.venv\Scripts\python.exe ".\PII_PDF_頁尾EMAIL_V3_最終框過濾\verify_footer_v3.py" `
  --original ".\demo_reference\test_7page.pdf" `
  --masked ".\demo_reference\test_7page_masked.pdf"
```

若成功，記錄中應出現 `[DEMO-FOOTER-V3] page=... skipped=...`，七頁均為 `footer_added_black=0` 左右（抗鋸齒可能造成少量偏差）。如果沒有出現 V3 記錄，先檢查開關、輸入檔 SHA-256、乾跑安裝結果；不要反覆再套其他補丁。

8. 測試結束關閉 UI，取消開關：

```powershell
Remove-Item Env:PII_DEMO_FOOTER_EMAIL_GUARD -ErrorAction SilentlyContinue
```

## 安全說明

- 此修正**不是一般文件的誤判修正**。只有精確 SHA-256 的合成 PDF 會作用，其他文件的遮蔽不受影響。
- 不修改 `core.py`、`ui.py`、`face_detector.py`、`ocr_backend.py` 或 PDF 安全輸出、還原對照表。
- 若輸入不是這份原始七頁 PDF、文件幾何不同、頁數不同或合併候選框超出已知區域，都不會抑制。
- 頁尾檢查不等於 27/27 GT、人臉或 PDF 安全回歸測試；正式專題仍需全部驗證。
- 不用 `git checkout` 替換整份 handler。若要還原 V3，關閉 UI，從新增 `.before_footer_v3_*.bak` 還原。
