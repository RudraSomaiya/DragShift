# Manual test checklist

Source: PRD §11.2. In every PR, tick the items your change affects and paste them into the PR description. For the bug bash (DS-31), run all of them on both machines.

- [ ] 1. Desktop: drag a JPG, press **Shift**, drop on **PNG**. The PNG exists, **and the JPG is still in place (not moved)**.
- [ ] 2. Explorer window: same as item 1. Then repeat with 3 files selected; you should get 3 outputs.
- [ ] 3. **Ctrl** wheel: Compress → **−75 %** preset on a video. The output is at most a quarter of the source size, or the toast shows a best-effort message. Every preset label reads in full.
- [ ] 4. **Alt** wheel: Copy path on a folder. The clipboard holds the path.
- [ ] 5. Swap Shift → Ctrl → Alt during one drag. **Esc** cancels. Dropping on the hub or outside the wheel does nothing.
- [ ] 6. Drag text from a browser and press Shift. You see "Unsupported" (or no wheel).
- [ ] 7. Tap **Shift** on an empty desktop: the Apps wheel opens. Tap **Ctrl** in an empty Explorer window: the Sites wheel opens.
- [ ] 8. Tap Shift with a file selected, while renaming a file, in Notepad, and in a full-screen game. **Nothing happens** in any of these.
- [ ] 9. On a second monitor at 150 % scaling, the wheel is centred on the cursor and stays inside the screen.
- [ ] 10. Switch Windows between light and dark. The wheel and dialogs follow.
- [ ] 11. Undo works from the toast and from tray → History.
- [ ] 12. Turn autostart on and reboot: DragShift is running. `--background` leaves no console window, and Task Manager lists the app as DragShift.
- [ ] 13. Leave it idle for 2 min. Private bytes are ≤ 60 MB (`Get-Process DragShift | Select-Object Id,PM,WS`), and no worker processes are running.
- [ ] 14. Wheel motion: the petals arrive already turning and settle. Hover **Compress**: its ring fans out from the petal. Move to another petal or the hub: the ring folds away. With reduced motion on, all of this is instant.
- [ ] 15. Drag a DOCX, press **Shift**, drop on **PDF**. The PDF looks like the document does in Word, the DOCX is still in place, and Task Manager shows no `WINWORD.EXE` left behind. Cancel a long one from its toast: no PDF and no Word left running.
- [ ] 16. Drag a Markdown file with a heading, a table, a link and a local image, press **Shift**, drop on **PDF**. The PDF shows them formatted (not as Markdown source), the link opens in the browser, and the .md is still in place.
- [ ] 17. Print any web page with **Microsoft Print to PDF**, drag the PDF, press **Shift**, drop on **MD**. With Tesseract installed, the .md has the page's text and the toast says it used OCR. Without Tesseract, the toast says the PDF has no text layer and no empty .md is left.
