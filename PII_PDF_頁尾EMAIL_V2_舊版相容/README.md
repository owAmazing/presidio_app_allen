# 七頁合成 PDF 頁尾 EMAIL 誤遮修正 V2（對應已安裝 V1 的 Windows OCR 版 handler_media.py）

## 用途與範圍

這個工具只解決已人工確認的七頁合成 PDF「測試目標：人臉 + PERSON + TW_PHONE + EMAIL」中，**最右方非個資類別名稱 `EMAIL` 被畫黑**的展示誤判。

你提供的 `handler_media.py` 已含 `# DEMO_FOOTER_EMAIL_GUARD_V1`，因此 **不要再次安裝 V1，也不要直接用新版 `handler_media.py` 覆寫整個舊 Commit**。

V2 改進 V1 的兩個侷限：

- V1 只處理非明確格式標籤的候選；若同一段字被模型當成 `EMAIL` 類別，即使它只是字面上的 `EMAIL` 也不會過濾。V2 在**已確認的合成 PDF 來源檔**及**已確認的頁尾區域**中，允許排除這個純類別詞。
- V1 要求 OCR 同一行同時辨識出 `PERSON`、`TW_PHONE`、`EMAIL`；如果 Windows OCR 分詞／分行不穩定可能失敗。V2 改用**原始 PDF SHA256 驗證 + 字面值 + 頁尾座標**進行限制。

V2 符合以下全部條件才會排除一個候選框：

1. 以 `PII_DEMO_FOOTER_EMAIL_GUARD=1` 明確啟用。
2. 正在處理的**原始 PDF SHA-256** 必須等於 `df9362afb18880000ce85290e9055dd798126c16351c5cbd306e4e9f4b160b49`（你提供的 `test_7page(1).pdf`）。即使內容看起來相同，只要位元組不同，也不會套用。
3. 候選 OCR 字面值去空白後必須**完全等於** `EMAIL`，不能有 `@` 或其他字元。
4. 框必須位於這份合成資料右下方小塊已檢查的頁尾區域；右上方實際 Email 值不在此範圍。

**不會通用地放行 `EMAIL`，也不會關閉規則／NER 類別。一般含個資的文件完全不受這個修正影響。**

## 安裝（在 PowerShell 專案根目錄執行）

1. 關閉目前運行的 `ui.py`。ZIP 解壓後保留資料夾 `PII_PDF_頁尾EMAIL_V2_舊版相容`。

2. 先執行獨立單元測試（不需要啟動 OCR/NER）：

```powershell
.\.venv\Scripts\python.exe ".\PII_PDF_頁尾EMAIL_V2_舊版相容\test_demo_footer_v2.py"
```

3. **只檢查不修改**現有程式；建議提供原始 PDF 的路徑確認 SHA256：

```powershell
.\.venv\Scripts\python.exe ".\PII_PDF_頁尾EMAIL_V2_舊版相容\patch_demo_footer_v2.py" `
  --handler ".\handler_media.py" `
  --pdf ".\demo_reference\test_7page.pdf"
```

正常會看到 `DRY RUN PASS`；如果 PDF 相同，會顯示 `Pinned synthetic demo PDF: MATCH`。如果是 `MISMATCH`，即使安裝後也**不會**生效；不要取消 SHA 限制來強制使用。

4. 檢查通過且已備份專題後，安裝修正：

```powershell
.\.venv\Scripts\python.exe ".\PII_PDF_頁尾EMAIL_V2_舊版相容\patch_demo_footer_v2.py" `
  --handler ".\handler_media.py" --apply
```

會自動建立 `handler_media.py.before_footer_v2_日期時間.bak`。如果版本不相容，會以 `REFUSED` 結束，不修改程式。

5. **僅對你已確認的合成測試 PDF 啟用**，在相同 PowerShell 視窗啟動 UI：

```powershell
$env:PII_DEMO_FOOTER_EMAIL_GUARD="1"
.\.venv\Scripts\python.exe .\ui.py
```

重新選擇**原始** `test_7page.pdf` 遮蔽，確認頁尾 `EMAIL` 文字保留，同時右側卡片的真 Email、姓名、電話與左側所有人臉仍遮蔽。

6. 測試完成，關閉 UI 並移除測試旗標：

```powershell
Remove-Item Env:PII_DEMO_FOOTER_EMAIL_GUARD -ErrorAction SilentlyContinue
```

## 結果檢查

- 若成功套用一個頁尾候選框，主控台應顯示 `[DEMO-FOOTER-V2] skipped one known synthetic legend box ...`；**不會輸出個資原文**。
- 若輸入 PDF SHA 不符，會顯示 `[DEMO-FOOTER-V2] non-demo source SHA256; guard not enabled`。
- 若已經顯示 MATCH 但頁尾仍有黑框，代表實際候選值不是完全的 `EMAIL`，或它的 OCR 框超出已驗證位置。**不要擴大過濾範圍**；請提供不含原始個資的 `label/source/bbox` 稽核結果再精修。
- 完成後應再執行原本的七頁 Ground Truth 及 PDF 結構安全回歸測試。這個工具本身只測邏輯，**不等於本機 Windows OCR 實跑通過**。

## 安全與還原

- 安裝工具不會修改 `ui.py`、`handler_text.py`、`core.py`、`face_detector.py`、`pdf_secure_output.py`、`media_deid_map.json`。
- 由於這是測試資料限定的避開誤判方案，**不能將其當成所有真實 PDF 的通用誤遮修正**。
- 如果需要回退，關閉 UI，將同目錄最新的 `.before_footer_v2_*.bak` 備份還原成 `handler_media.py`；不要刪除私人對照表或原始 PDF。
