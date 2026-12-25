# Using the app (GUI)

[Back to the guide](README.md)

The screenshots on this page were taken on a Mac with version 0.2.12 and the sample files in [`examples/`](../../examples/README.md). The Windows app looks the same inside the window.

- [Start the app](#start-the-app)
- [1. Compare two files](#1-compare-two-files)
- [2. Read the results](#2-read-the-results)
- [3. Change the compare settings](#3-change-the-compare-settings)
- [4. Terminal logs with several commands](#4-terminal-logs-with-several-commands)
- [5. AI analysis](#5-ai-analysis)
- [6. Batch compare](#6-batch-compare)
- [7. Log viewer](#7-log-viewer)
- [8. Save and export](#8-save-and-export)
- [9. Settings](#9-settings)
- [10. Update DriftPilot](#10-update-driftpilot)

## Start the app

- **Windows (zip):** first unblock the zip (right-click → **Properties** → **Unblock**, see [Download](../../README.md#download)), then extract it and open `DriftPilot.exe`. The first time, "Windows protected your PC" may appear: click **More info** → **Run anyway**.
- **Mac:** open `DriftPilot.app` from Applications. The first time, "cannot verify the developer" may appear: open **System Settings → Privacy & Security** and click **Open Anyway**.
- **From source:** `driftpilot gui`.

The app has four kinds of windows: the **compare window** (opens first), the **batch compare** window for whole folders, the **log viewer** for reading one log, and the **settings** window. The large buttons at the top right of the compare window open the batch compare window and the log viewer.

## 1. Compare two files

<img src="../images/gui-compare-en.png" alt="The compare window showing the simple compare of two Cisco configs, with only the differences shown" width="800">

1. Set **Before** and **After** at the top. There are three ways:
   - **Browse…** — choose a file (`.txt`, `.log`, `.cfg`, `.conf` or any other file).
   - **Paste…** — paste a config or a terminal log copied from your terminal.
   - **Drag and drop** — drop files onto the window. Of the text files, the first and the second become the inputs. When you drop two, the older one (or the one named like `before` / `pre` / `old`) becomes **Before**. PDF, image, Word and Excel files, and the third text file onwards, become AI attachments instead of inputs (see [Attachments](#attachments-ask-with-files)).
2. The number of lines and sections of each file appears on the right (`39 lines / 1 section`). **⇅** swaps Before and After.
3. When both files are set, the comparison starts automatically (you can turn this off in **Settings… → Compare and automation**). Click **Compare** to compare again. The files are read again each time, so changes you made outside DriftPilot are included.
4. While comparing, the status line at the bottom shows the progress and the elapsed time. **Cancel** stops it.
5. The result appears in the tabs below, and the status line at the bottom shows the counts, for example `Differences found (Structured: 5 / Simple: 13)`.

**Clear** removes the selected files, the result and the AI conversation, and returns to the start screen.

DriftPilot detects the device type from the content (see [Supported devices](#supported-devices)) and shows it in **Compare settings**, for example `Auto (config, Cisco family / Arista), Both`.

Files are read in UTF-8, UTF-16 or Shift_JIS. Text copied in odd forms is restored before comparing (RTF, HTML `<pre>`, line numbers or the same prefix on every line, a common indent, FortiGate lines wrapped by the terminal), and a note tells you when this happened.

## 2. Read the results

The result has three tabs (four when the files contain several commands).

### Structured compare

<img src="../images/guide-compare-settings-en.png" alt="The structured compare tab with five changes, and the compare settings opened above it" width="800">

Differences by meaning. **Summary | Table** at the top switches the view. The window remembers your choice the next time it opens (the default is Summary).

#### Summary (default)

The change list (one sentence per change) is on the left, and the details of the selected change are on the right. When the window is narrower than 900px, the details appear below the list.

- The list has two groups: **Added, changed, removed**, then **Grouped changes** (the same change on two or more targets). Each entry shows a mark (`+` added, `~` changed, `−` removed), the sentence, and the category and path in small text.
- Click an entry or use the up and down arrow keys to select it. **Previous difference** and **Next difference** also move to the previous and next entry.
- The chips above the list (action, category) and the **Filter by text** box narrow the list, and they work together. Text matches the sentence and the values in the details, ignoring upper and lower case.
- The details show the sentence, the category and path, and an item table (Item | Before | After). A changed entry shows only the items that changed; **Show unchanged items** opens all of them. A grouped change also lists its targets.
- When a Simple compare result exists, **Original lines** shows the original lines with one line before and after, with line numbers. **Open in raw compare** moves to the Simple compare tab with that line selected.
- **Hide the same change** and **Show only the same change** in the details of a grouped change work on all rows of that entry. **Show all** puts them back.
- **Ask about the shown differences** sends only the entries visible in the list to the AI.

#### Table

The table as before, one row per change:

| Column | Meaning |
|---|---|
| **Operation** | `+` added, `−` removed, `~` changed |
| **Category** | `interfaces`, `bgp`, `acls`, `global` (SNMP, NTP, logging …), `vendor_specific` and so on |
| **Target / item** | The interface, ACL or neighbor that changed, and the setting inside it (for example `GigabitEthernet0/0/2`, `LAN-IN › entries > 25`) |
| **Before** / **After** | The value before and after the change. An empty cell means "not set". |

- The chips above the table (**All 5**, **global 2**, **acls 1** …) filter by category.
- **▼** in a column header filters by the values in that column, like a filter in Excel. **Clear filters** puts everything back.
- Click a header to sort. Drag the edge of a header to change the width, or double-click it to fit the content.
- Right-click a row to:
  - **Show the original line in the Simple compare tab**
  - **Hide the same change** / **Show only the same change** — useful when the same change appears on many interfaces. **Show all** puts them back.
  - **Do not compare this column in this window** (when show output is compared as a table)

Filters and hidden rows change only what you see. The result, saved files and exports stay the same.

### Simple compare

The familiar side-by-side, line-by-line diff (see the first screenshot).

- **Show differences only** folds unchanged lines (`… 14 lines omitted`).
- The table draws only the rows you can see, so it stays fast even with more than 100,000 lines. When you select across rows and copy, you get every row in the selection (including rows off screen), with columns separated by tabs and rows by line breaks. Click the table and press ⌘A (Ctrl+A on Windows) to select all its rows.
- **Filter by text** shows only the lines that contain the text (upper and lower case are the same). **▼** in the mark column filters by added, removed, changed and so on.
- **Previous difference** / **Next difference** jump between changes.
- Added lines are marked `+`, removed lines `-`, partly changed lines `~`. Select a row to see both lines in full in the boxes below the table, with the changed characters marked.
- Use this tab to check exact text, such as password lines, which the structured compare shows only as "configured".
- For a terminal log, the command line that starts with the prompt (for example `edge-rtr-01#show running-config`) is shown at the top.

Timestamps and counters that change every time can be turned into rules with a **right-click**:

| Right-click menu | What it does |
|---|---|
| **Remove the selected text with a regular expression…** | Asks the AI to write the expression. The lines are masked, and you confirm before they are sent. |
| **Make the selected text a replacement rule as is** | Replaces the selected text before comparing |
| **Make a replacement rule with the numbers in the selected text as \d+** | Makes places that differ only in numbers equal |
| **Make this line a rule for lines to ignore** | Does not compare lines like this one |
| **Show the rules that apply to this line** | Shows which rules matched |
| **Ask AI about this difference** | Lets you ask a question in the AI area |
| **Hide the same change (N rows)** | Hides every row with the same mark and the same text. You can hide several kinds at once |
| **Show only the same change (N rows)** | Shows only the rows with that change |

The two "same change" items appear only when the same change is on two or more rows. While rows are hidden, the count is shown above the table and **Show all** puts them back. This only changes the view: the result, saved files and exports stay the same (hidden rows are not sent when you ask about the shown differences).

When there are rules, **Active rules** appears above the table. Open it to see how many lines each rule matched and to turn rules on or off.

### Lines not structured

Lines that the structured compare could not read, counted as `(Before 0 / After 0)`. They are still compared in the simple compare, so nothing is dropped silently. If many lines appear here, the device type may be wrong: check **Compare settings**.

### Find text in a table

Press **Ctrl+F** (**⌘F** on a Mac) to open the find row above the table. It searches the rows shown in the current tab and marks the matches. **Enter** goes to the next match, **Shift+Enter** to the previous one, and **Esc** closes it.

## 3. Change the compare settings

Click **Change** next to **Compare settings** (see the screenshot above):

| Setting | Choices |
|---|---|
| **Compare mode** | **Both** (default) / **Structured** / **Simple** |
| **Type** | **Auto** (default) / config / show |
| **Device type** | **Auto** (default) or one of the [supported devices](#supported-devices). For `show` output, type the platform name (for example `cisco_ios`). |
| **show command** | For `show` output, the exact command (for example `show ip interface brief`). With a device type and a show command, the output is compared as a table. |
| **Simple comparison settings for this window only** | Ignore lines that match a regular expression, replace text before comparing, ignore spaces / blank lines / case, detect moved lines, and the diff algorithm. They are discarded when the window closes. **Add to the always-applied settings** keeps them (see [Simple comparison](#simple-comparison)). |

### Supported devices

| Device type | Devices |
|---|---|
| **Cisco family / Arista** | Indented configs: Cisco IOS, IOS-XE, NX-OS, IOS-XR and ASA, Arista EOS, HPE Aruba (AOS-Switch, AOS-CX), Huawei VRP, NEC IX, Allied Telesis AW+ and others |
| **FortiGate** | FortiGate, FortiSwitch |
| **Si-R** | Fujitsu Si-R |
| **Yamaha RTX** | Yamaha RTX |
| **Juniper Junos** | Junos, in the brace form or the `set` form |
| **Palo Alto PAN-OS** | PAN-OS, in the XML, `set` or brace form |
| **Check Point Gaia** | `show configuration` of Gaia |
| **F5 BIG-IP** | tmsh configs of BIG-IP |

How much of a config can be read by meaning depends on the device. Lines that could not be read appear in **Lines not structured** and are compared in the simple compare. Devices that are not in this table can still be compared line by line.

## 4. Terminal logs with several commands

<img src="../images/guide-multi-en.png" alt="Two terminal logs compared: the Command pairs list on the left and the All command results tab in the middle" width="800">

When a file is a terminal log with several commands (for example a saved SSH session with `show ip interface brief` and `show running-config`), DriftPilot finds the device prompt (such as `edge-rtr-01#`) and splits the log into one section per command. The line count shows it: `32 lines / 3 sections`.

- **Command pairs** (left) lists each command that appears on both sides, with its status and number of differences. Commands are paired by name, in order.
- **State changes (6)** shows only the ports, neighbors, and routes whose state changed (down, back up, dropped, gone, or new), in one table (left of **All command results**; when a comparison finishes, this tab opens if it has at least one row). The columns are Type (Port, OSPF, BGP, EIGRP, Route; the middle three are neighbors), Target, Before, After, and Command. The commands it reads are `show interfaces status`, `show ip interface brief`, `show interfaces description`, `show interfaces brief`, `show ip ospf neighbor`, `show ip bgp summary`, `show bgp summary`, `show ip eigrp neighbors`, `show ip route`, and `show route`, plus the FortiGate commands `get system interface physical`, `get router info bgp summary`, `get router info ospf neighbor`, and `get router info routing-table all`. A port that appears in several commands is shown as one row. If none of those command pairs could be read, the tab does not appear; if they could be read but nothing changed, it says "Port, neighbor, and route states have not changed". **This is not every difference.** Differences that are not in the summary (other show commands, and pairs that could not be read) are counted in one line under the table, with their names; check them in the **All command results** tab. Config differences are not in this tab either.

  <img src="../images/guide-state-en.png" alt="The State changes tab: ports that went down, neighbors that dropped, and routes that are gone, one per row" width="800">

- **All command results** shows every difference of every pair in one table, with the command in the first column. Select a pair on the left to see only that pair in the other tabs.
- **Select sections** (top) lets you compare just one section of each file instead (**Auto** compares all pairs).
- **Choose partner…** pairs a command with another section by hand (for example when the same command was typed twice, or `show run | section bgp` against `show run`). **Unpair** separates a pair. Only the changed pair is compared again.
- Sections that are error output from a mistyped command (`% Invalid input detected`, Si-R `<ERROR> … : Unknown command` and so on) are listed as **Error output (not compared)** and are not paired or sent to the AI.
- When the next command was typed before the prompt came back and two commands ended up on one line (`edge-rtr-01#ter len 0 show run`), DriftPilot reads it as the output of `show run` and tells you so. This applies only when a command that sets the terminal output (such as `terminal length`) is followed by a command such as `show`.
- The checkboxes on the left choose which pairs are sent to the AI (the checkbox in the header selects or clears all); the count appears as **Pairs to send: 3 / 3**.
- Right-click a pair and choose **Exclude this section from the comparison** to leave it out.
- When a log has two or more devices, DriftPilot splits it by device first and pairs commands only between devices with the same name. The left list shows each device with its commands under it.
- When either log has two or more devices, commands that printed no output (such as settings typed at the terminal) are collected per device into one section named **(commands with no output)**. `exit`, `end`, `terminal length` and similar commands are left out, unless the device has nothing else to compare. Its body is not sent to the AI.
- A log that contains several devices can be split into one file per device with **Split by device and open in Batch compare…**. You choose the output folder; the batch window opens with the pairs, and the comparison starts when you click **Run**.

## 5. AI analysis

You need an AI profile first ([Settings → AI profiles](#ai-profiles)).

There are two ways to ask:

- **The preset question:** choose an **AI profile** at the top of the AI area on the right, then pick a prompt under **Prepared questions** in the **+** menu at the bottom right of the input box. The body of the prompt is put in the box (nothing is sent; if the box already has text, you are asked before it is replaced). Read it, edit it if you like, then send it with the send button below or Shift+Enter. Sending an empty box analyzes with the prompt in use. A text that contains the diff mark `{{diff}}` is analyzed as the prompt for this one time, and the confirmation appears first. The AI explains the key points and the impact, for example.
- **Your own question:** type it in the box (Shift+Enter to send, Enter for a new line). The send button below the box also sends it (it reads **Review what is sent →** when a confirmation comes first, and **Send →** when it is sent right away). The AI looks only at the differences in the tab shown now. If you show another tab or row in the middle of a conversation and ask, that difference is added to the current conversation and the conversation continues (you can see the added difference in the confirmation). Rows hidden by a filter are not sent. **Question target** shows what you are asking about.

In both cases **Confirm what will be sent to AI** appears first:

<img src="../images/guide-ai-confirm-en.png" alt="The Confirm what will be sent to AI dialog, with the masked differences as cards and the folded instructions, where SNMP community names are shown as secret markers" width="800">

- Your own question is shown at the top. Open **Instructions to AI** to see the prompt; you can change it for this send only, and **Reset** puts it back.
- The differences are exactly what will be sent, shown as one card per change. **Edit as text** lets you change them for this send only (they are then marked **Edited**). In the example, the SNMP community names became `<secret:1>` and `<secret:2>`.
- The first line tells you how many differences are sent (`Sending 5 of 5 differences`).
- Click **Send** or **Don't send**.

The answer appears in the AI area. You can go on asking in the box below it.

What DriftPilot does before sending:

- Values on lines with secret words (passwords, keys, community strings and so on) are replaced with `<secret:N>`. The same value gets the same number, so the AI can still say "the password changed".
- A line where only a password or key value changed also appears in the structured comparison (`secret_values`). On screen you see the original values. The AI gets the masked form, and for lines that cannot be masked safely it is only told that the value changed.
- Lines it cannot mask safely (unknown secret formats, PEM blocks, lines with invisible characters) are not sent at all.
- The body of the **(commands with no output)** section (see [section 4](#4-terminal-logs-with-several-commands)) is never sent, even when secret words are not masked. Settings typed at the terminal have no indentation, so a secret can be missed. It is also left out of the masked HTML and CSV export. You still see it on screen.
- IP addresses, host names, interface names and descriptions are not hidden.
- Questions and prompts you write yourself are sent as written (not masked). Do not put secret values in them.
- You can add your own words to mask in **Settings… → Settings file → Extra masked words**.

Built-in prompts: **Key points and impact** (default), **Incident investigation**, **Check status** (used for `show` output). You can write your own in **Settings… → Prompt**.

### Attachments (ask with files)

With **Attach files…** in the **+** menu of the input box in the AI area, you can hand the AI reference files, such as a diagram or a specification, together with your question. The attachments are listed below the box.

- **Adding files:** choose **+** → **Attach files…** and pick files (you can choose several). In the compare window you can also drop them. PDF, image (PNG, JPEG, GIF, WebP), Word (`.docx`) and Excel (`.xlsx`) files become attachments. Of the text files you drop, the first and the second become **Before** and **After**, and the third onwards become attachments. If you drop only attachments, Before and After stay as they are and no comparison starts. A file that cannot be read or is not an attachable type is not added; its name and the reason are shown in a notice.
- **The list:** each entry shows the file name, its size and its kind. The **×** on the right removes it. **Clear** and closing the window empty the list (nothing is saved). When the AI window is open separately, it shows the same list.
- **Limits:** 20 MB per file, 25 MB in total, 10 files.
- **Which kinds can be sent to which destination:** the kinds that can be passed as files depend on the destination (the API format of the AI profile in use). An attachment that cannot be sent shows **Can't be sent to this destination** and is not sent. The list is redrawn when you switch profiles. Text files can be sent to every destination.

  | Destination | Image | PDF | Word, Excel |
  |---|---|---|---|
  | Anthropic Messages (Claude) | yes | yes | no |
  | Chat Completions (OpenAI compatible) | yes | yes | no |
  | Responses (OpenAI) | yes | yes | yes |
  | Claude Code CLI | yes | yes | no |
  | Codex CLI | yes | no | no |
  | Custom API (custom-http-json) | no | no | no |

- **Sent without masking:** attachments, text files included, are sent to the AI as they are, without masking secret words. Do not attach a file that holds passwords or keys. The differences and full text of the configs you compare are still masked as before (that is separate from attachments).
- **Nothing is held back in a text attachment:** a line that holds an invisible character (such as a control character) and a block of a certificate or key (from `-----BEGIN …-----` to `-----END …-----`) also reach the AI as they are in a text attachment. Do not attach a file that holds a private key or a certificate. Only a name that holds an invisible character is replaced by an omitted-name text.
- **The answer to a send with attachments is not in the export:** the answer, the first request and the follow-up exchange of an analysis sent with attachments are not put in the masked HTML export. A single line, "Not included, because this answer came from a send with attachments that were not masked.", is shown instead (the unmasked HTML export does include them; CSV is unchanged). Saving with **Save result…** includes them as before.
- **Confirmation before sending:** when there are attachments, the confirmation appears even if **Send to the AI automatically after comparing** is on. It starts with the band "Attachments are sent as they are, without masking", then lists the attachments to send (name, size, kind) and the ones not sent (name and reason). If you add or remove an attachment after the confirmation, nothing is sent.
- **Large PDFs (over 100 pages):** the whole file is not sent. Only the pages related to the commands in the differences (up to 30) are picked on your computer, without AI or OCR, and sent. PDFs of 100 pages or fewer are sent whole. A **Pages to send** box appears under the PDF in the list.
  - Leave it empty to pick automatically; the list shows, for example, "Sending original pages 821, 822, 405 (automatic)". If more than 30 pages are picked, only the first 30 are sent and you are told so.
  - To choose the pages yourself, enter them like `800-830, 405`; the list then says "(specified)". If it cannot be read, that PDF is not sent.
  - If the PDF has no text layer (a scan, for example) or no page matches, it says "No pages could be picked. Enter the pages to send" and that PDF is not sent. The question, the differences and the other attachments are still sent.
  - If you change the box after the confirmation, nothing is sent. A PDF that needs a password to open, or that is damaged, cannot be attached.
- **Follow-up questions:** when you keep asking after the first question, the same files (images, PDFs and so on) are attached every time, because the AI does not remember the earlier request. A removed attachment is not sent from the next question on. A file you add during the conversation is confirmed once before it is sent. A text attachment that went into the first question stays in the text sent for the whole conversation (the list says "Included in the prompt for this conversation"). A text attachment added after the first question shows "Will be sent from the next new question" and is not added to follow-up questions.

Other options:

- **Send differences + full text** (under **Send settings** below the input box) also sends both files (masked). More kinds of secret may be involved, so it is off by default.
- **Mask secret words when sending** (also under **Send settings**) is on by default. If you clear it, nothing is held back: password and key values, lines with invisible characters and certificate or key blocks are all sent as they are (the confirmation shows a warning band). It turns back on when you change the input or compare again.
- **Copy the whole prompt to be sent** in the confirmation copies the whole text the AI receives, including the answer-format rules.
- **Send to the AI automatically after comparing** (Settings → Compare and automation) skips the confirmation for the preset question. It is off by default. Your own questions are always confirmed, even when this is on.
- **»** hides the AI area and **↗** opens it in a separate window, so the result can use the whole width.
- If PartsPilot is installed, you can speak instead of typing with the microphone button in the box (see [Voice input](#voice-input)).
- The number of differences sent is limited (100 per pair and 1,000 in total by default; Settings → Compare and automation).
- The length of the text sent is also limited (600,000 characters by default; the full text of **Send differences + full text** can be up to this value minus 50,000 characters; Settings → Compare and automation). If the text is longer, DriftPilot does not send part of it and tells you nothing was sent.

## 6. Batch compare

<img src="../images/gui-batch-en.png" alt="The batch compare window comparing three device pairs: Fujitsu Si-R, Cisco and FortiGate" width="800">

Open it with **Batch compare…** at the top right of the compare window.

1. Choose a **Before folder** and an **After folder** with **Browse…** (or drop folders or files onto the window), or **Open…** a pair file (YAML) that you saved before. Files with exactly the same name are paired.
2. Each pair gets a row with its **Device type**, detected automatically for each file (`Auto: Si-R`, `Auto: Cisco`, `Auto: FortiGate`). You can change it per pair from the drop-down.
3. Files without a partner are listed under **Files in one side only**. Pair them by:
   - selecting two and clicking **Pair the 2 selected**, or dragging one onto the other,
   - **Suggest by hostname** (reads the `hostname` in each file), or
   - **Ask AI for suggestions…** (only file names are sent, after confirmation).
4. Uncheck pairs you do not want to compare. **Pair settings…** / **All pairs settings…** change the compare settings of one pair or of all pairs. **Unpair** separates a pair. **Rebuild pairs** pairs the folders again.
5. Click **Run (3 pairs)**. **Cancel** stops after the current pair.
6. The table shows each pair's **Status** and counts (**Structured differences**, **Simple differences**, **Unparsed lines**). The **Pairs with differences** tab shows only the pairs that changed. The status line shows the totals (`No differences 0 / Differences found 3 / Needs selection 0 / Failed 0`).
7. Double-click a pair (or select it and click **Open in compare window**) to look at it in detail and to ask the AI follow-up questions. If you compare again there, the new result also goes back to the row in the batch window.
8. Right-click a pair for **Compare this pair again** and **Choose the device type and compare again…**.

AI in the batch window:

- Choose the **AI profile** and **Prompt**, then **Review contents…** to see what would be sent for all pairs, or **Analyze with preset question** to send after one confirmation. You can edit the instructions in the confirmation for this send only.
- The answer's key points appear in the **AI key points** column.

## 7. Log viewer

<img src="../images/guide-log-viewer-en.png" alt="The log viewer showing a log of two devices, split into a device list, a command list and the output" width="800">

This window splits one log by device and by command so that you can read it. Open it with **Log viewer…** at the top right of the compare window. Use it when you have only one file, or when you want to look inside a long log.

1. Load a log with **Open…** or **Paste…**, or drop a file onto the window.
2. Choose a device at the top left and a command at the bottom left. The output appears in the middle. Sections from mistyped commands are marked **Error output**.
3. **Find** (**Ctrl+F**, or **⌘F** on a Mac) searches the output. **Copy output** and **Copy with the command line** copy it.
4. **Write one file per device…** splits the log into one file for each device.

Up to this point everything stays on your computer and nothing is sent.

**Ask the AI** on the right answers questions about the log. The checkboxes with the **AI** mark choose which devices and commands are sent (with no checks, the section shown is sent). Secret values are masked with the same rules as in the compare window, and you confirm before every send.

## 8. Save and export

| Button | What it does |
|---|---|
| **Save result…** | Saves the result as JSON. It contains the original config values (including secrets), so treat it like the configs. |
| **Open saved result…** | Shows a saved result (read only). Results saved by the command line (`--save`) open too. |
| **Export HTML/CSV…** | Writes an HTML report or CSV. Secret lines are masked by default. If you clear **Mask secret lines** in the dialog, they are written as they are and the file name ends with `-unmasked` (do not give such a file to people outside your organization or to an AI). |
| **Save these pairs…** (batch) | Saves the pairs as a pair file (YAML) that you can open again or run with `driftpilot batch`. |
| **Save results…** (batch) | Saves the results of all pairs (JSON Lines). |

Files are never overwritten.

## 9. Settings

Open with **Settings…**. The badge at the top right tells you whether AI analysis is ready (for example **No API key** or **AI analysis is available**).

### AI profiles

<img src="../images/guide-settings-ai-en.png" alt="The AI profiles tab of the settings window, with the model, the base URL and where the API key is read from" width="800">

Where AI requests are sent. You can keep several profiles (for example one for a cloud service and one for a local AI) and switch between them.

1. **New** (or select **Default**) and choose a **Type**: OpenAI, Azure OpenAI, Claude, Qwen, DeepSeek, local AI, Codex CLI, Claude Code CLI, custom API and others. The **API format**, **Base URL** and **Authentication** are filled in for the type.
2. Enter the **Model** (for example `gpt-4o-mini`) and change the **Base URL** if needed. A base URL can be `https://` or `http://`. An `http://` address outside this computer (for example an AI server on your LAN) is not encrypted: the masked config and the API key travel over the network as they are. DriftPilot still saves it and shows a note when you save.
3. Click **Save**.
4. Under **API key for this profile**, paste the key and click **Save to key store** (Mac Keychain or Windows Credential Manager). **Sources (higher is preferred)** shows where the key is read from: the environment variable `DRIFTPILOT_LLM_API_KEY` (or `DRIFTPILOT_LLM_API_KEY_` + the name you enter in **Environment variable name**, for this profile only), the key store, or the settings file.
5. **AI connection test** sends one short fixed text to check the connection (a very small charge may apply).
6. **Use this profile** makes it the one in use (marked **In use**).

When you choose Codex CLI or Claude Code CLI, DriftPilot starts it with options that turn off features such as opening files, running commands and searching the web. The AI answers from the text DriftPilot gives it and its own knowledge.

If **CLI location** is empty, DriftPilot looks on PATH. On a Mac it also looks in `~/.local/bin`, `/opt/homebrew/bin` and `/usr/local/bin`. If you see "CLI not found", run this in a terminal (PowerShell on Windows), paste the result into **CLI location** and save (for Codex CLI, replace `claude` with `codex`):

- Mac: `which claude`
- Windows: `where.exe claude` (if it lists several, use the one ending in `.exe` or `.cmd`)

**Export profiles…** / **Import profiles…** move profiles between computers (API keys are not included). **Open folder** opens the settings folder.

### Prompt

<img src="../images/guide-settings-prompt-en.png" alt="The Prompt tab of the settings window, with the three built-in prompts and the text of Key points and impact" width="800">

- The built-in prompts (**Key points and impact**, **Incident investigation**, **Check status**) cannot be edited. Click **Duplicate** to make your own copy, then edit its text.
- Your prompt must contain `{{diff}}` (where the differences go) exactly once. **Available marks** lists the other marks.
- The **premise** text added to every request is also set here. The text in this tab is sent to the AI as it is (not masked), so do not write configs or passwords in it.

### Compare and automation

<img src="../images/guide-settings-auto-en.png" alt="The Compare and automation tab with automatic compare, automatic sending, the character and the limits on what is sent to the AI" width="800">

Automatic compare when both files are set, automatic sending to the AI after comparing (off by default), the character (Mirarin) in the window, the limits on how many differences are sent (per pair and in total), and the limit on the length of the text sent to the AI.

**Maximum characters sent to the AI** is counted in characters. The default is 600,000 (an integer from 100,000 to 2,000,000). The full text of **Send differences + full text** can be up to this value minus 50,000 characters. Longer text costs more and takes longer per request; lower this if the AI refuses because the text is too long. After you click **Save**, the new value applies from the next text sent.

### Simple comparison

<img src="../images/guide-settings-raw-en.png" alt="The Simple comparison tab with the always-applied settings: lines to ignore, replacements, spaces and so on" width="800">

The **always-applied simple comparison settings**: lines to ignore, replacements, spaces, blank lines, case, moved lines and the algorithm. Saving applies them at once to the tab in front in the compare window. Other tabs keep their results and AI conversations, and show a **Compare again** button. They keep the previous settings until you press it and the comparison finishes. The command line does not read them.

- **Add from an example…** has common expressions for times, elapsed times, uptime and so on.
- With **Ask AI for a rule…**, you paste the lines you want to make equal and the AI writes the regular expression. The lines are masked, and you confirm before they are sent. You see the result on your lines before you add it.
- **How to write regular expressions** is a short explanation.
- Replacements also apply to the values when show output is compared as a table.

### Settings file

Extra masked words, creating the settings file (`config.toml`), and diagnostics (where each setting was read from).

### Display

<img src="../images/guide-settings-display-en.png" alt="The Display tab with Screen colors and Language" width="800">

- **Screen colors:** **Match system settings** / **Light mode** / **Dark mode**.
- **Language:** **English** / **日本語** / **Match system setting**. Click **Save** and restart DriftPilot to apply. The language also changes the command line and the AI's answers.

### Voice input

If PartsPilot (another app in the Pilot series) is installed, you can speak into the AI box. Here you choose whether to use it, how the button works, and where PartsPilot is. **Correct with an LLM using the context** (off by default) sends what you said, together with the conversation so far, to the AI you are talking to, and corrects it.

### Update

<img src="../images/guide-settings-update-en.png" alt="The Update tab with the current version, Check for updates, and the automatic update check option" width="800">

See [Update DriftPilot](#10-update-driftpilot).

### Where settings are stored

- **Windows (zip):** the `settings\` folder next to `DriftPilot.exe`. Nothing is written outside the extracted folder (except the API key in Credential Manager).
- **Mac:** `~/Library/Application Support/DriftPilot/`.
- **API keys:** Windows Credential Manager or the Mac Keychain. **Delete…** in the AI profiles tab removes them.

## 10. Update DriftPilot

**Settings… → Update → Check for updates.** If a new version exists, click **Update**: DriftPilot downloads it, checks its signature, closes, replaces itself and opens the new version. Your settings and API keys stay.

- **Open the Releases page** opens the download page on GitHub.
- **Check for a new version at startup** shows a notice when a new version is out. When it is on, DriftPilot connects to GitHub (`api.github.com`) at every startup and sends only its version number.
- If you installed from source, update with `git pull` and `pip install -e ".[gui,llm]"`.
