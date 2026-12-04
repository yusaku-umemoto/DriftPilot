DriftPilot - READ ME FIRST

DriftPilot compares the configs and show outputs of network devices and shows the changes that matter.

* Language
  The screen is in English by default. To change it, open "Settings..." > "Display" > "Language",
  click "Save" and restart DriftPilot.

* Start
  Windows: DriftPilot.exe in the folder. For the command line, use driftpilot-cli.exe
  Mac    : Drag DriftPilot.app to Applications and open it.
           For the command line, use DriftPilot.app/Contents/MacOS/driftpilot-cli
  If Windows 10 says that WebView2 Runtime is not installed, install it from the Microsoft site
  (Windows 11 already has it).
  On Windows, right-click the zip before you extract it, choose "Properties", check "Unblock" and click "OK".
  (If you use "Extract All" on a zip that a browser downloaded, Windows may block the files inside.)
  If "Cannot use the display component" appears on Windows, delete the folder and extract the zip again
  after unblocking it, or with Expand-Archive in PowerShell or 7-Zip.

* Warning at the first start (DriftPilot is not signed with an Apple or Microsoft certificate)
  Windows: When "Windows protected your PC" appears, click "More info" > "Run anyway".
  Mac    : When macOS cannot verify the developer, open System Settings > "Privacy & Security"
           and choose "Open Anyway" for DriftPilot.

* Update
  In the settings window, open the "Update" tab. "Check for updates" looks for a new version
  (only the version number of DriftPilot is sent), and "Update" replaces DriftPilot.
  Your settings and API keys stay.
  To replace it by hand, close DriftPilot first, then replace the folder (DriftPilot.app on a Mac).
  Windows: The settings are in settings\ in the extracted folder. Move settings\ from the old folder
           to the new one. API keys are in Windows Credential Manager and stay.
  Mac    : The settings and API keys stay.

* API key for AI analysis
  Save it with "Save to key store" in the settings window ("Settings..." in the compare window).
  It goes to Windows Credential Manager or the Mac Keychain and is not written to a file.
  On Windows the key stays in Credential Manager even if you delete the DriftPilot folder.
  Use "Delete..." in the settings window to remove it.
  To use a key in an environment variable, set the "Environment variable name" for each profile
  in the settings window (for example, LAB reads DRIFTPILOT_LLM_API_KEY_LAB).
  That variable is used before the key store for that profile. A profile without a name does not read
  environment variables. DRIFTPILOT_LLM_API_KEY is read only when you have no profiles.
  Only the differences are sent to the AI, and you check and approve them before they are sent.

* Where the settings are
  Windows: settings\config.toml in the extracted folder
           (for example C:\tools\DriftPilot\settings\config.toml)
           Other settings and the data of the windows are also in settings\. Nothing is written outside
           the folder. Deleting the folder deletes the settings (for API keys, see above).
           Do not put the folder where it cannot be written, such as under C:\Program Files.
  Mac    : ~/Library/Application Support/DriftPilot/config.toml
  "Open folder" in the settings window opens it.

* License
  The licenses of the bundled components are in THIRD_PARTY_LICENSES.txt.
