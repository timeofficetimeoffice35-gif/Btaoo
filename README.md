# Btaoo - standalone build (no remote loader)

This turns `lan_messenger.py` into one normal, self-contained `Btaoo.exe`
that runs entirely on the PC it's installed on. Nothing is fetched from
the internet at startup, and nothing about it is hidden - it shows up
as a normal app and a normal Task Scheduler entry, both of which you
(or the PC's user) can see and remove at any time.

## 1. Build the exe (on a Windows PC)

1. Copy these three files into one folder on the Windows PC:
   - `lan_messenger.py`
   - `build_exe.bat`
   - `setup_autostart.bat`
2. Double-click `build_exe.bat`.
   - It installs `pyinstaller` and `pillow` with pip, builds the icon,
     then builds `dist\Btaoo.exe`.
3. Copy `dist\Btaoo.exe` to wherever you want it to live permanently,
   e.g. `C:\Program Files\Btaoo\Btaoo.exe` (create the folder first).
   Keep `setup_autostart.bat` next to it.

## 2. Make it start after login

1. In that same permanent folder, right-click `setup_autostart.bat` ->
   "Run as administrator".
2. This creates a normal Windows Task Scheduler task named **Btaoo**
   that:
   - Starts `Btaoo.exe` as soon as that Windows user logs in.
   - Re-checks every minute and relaunches it if it isn't running
     (e.g. after a crash) - Windows won't start a second copy if it's
     already running.

To check, change, or remove this later: open **Task Scheduler** ->
Task Scheduler Library -> **Btaoo**. Or from a command prompt:
`schtasks /Delete /TN "Btaoo" /F`

## Notes

- The first time it runs, Btaoo will ask its normal install questions
  (admin or user, password, "start automatically?" etc.) exactly as
  before - this build doesn't change any of that.
- If you ever edit `lan_messenger.py` again, just re-run
  `build_exe.bat` to produce a new `Btaoo.exe`.
- This build has no connection to the old `cam_setup43128.exe` /
  GitHub-Pages loader setup - it's a clean, independent app.
