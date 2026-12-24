OptiScan 135 for Windows (experimental)
=======================================

This is a free program for scanning 35 mm film with the Plustek
OpticFilm 135.

This Windows build is new (Windows 10 or 11, 64-bit) and has not yet
been tried with a scanner on Windows: the author only has a Mac. If you
try it, please tell us how it went (good or bad):
https://github.com/sasha-nordiclab/optiscan135/issues

The important step: switch the scanner's driver
-----------------------------------------------
Windows hands the scanner to Plustek's own driver. OptiScan talks to it
through libusb, which needs the WinUSB driver instead. A free tool
called Zadig does the switch:

1. Plug in the scanner and switch it on.
2. Download and open Zadig: https://zadig.akeo.ie
3. Choose Options > List All Devices.
4. In the list, pick the device with USB ID 07B3 1422. Its name may be
   "OpticFilm 135" or "Film Scanner". (An OpticFilm 135i is 07B3 1436,
   an 8200i 07B3 1825, an 8300i 07B3 181F: with these only trial builds
   of the program do more than read.)
5. Make sure the driver box on the right says WinUSB.
6. Press Replace Driver and wait until it says it worked.

WARNING: after this, QuickScan Plus and other Plustek software will not
see the scanner. To get them back, open Device Manager, right-click the
device, choose Uninstall device, tick "Delete the driver software for
this device", then unplug and reconnect the scanner (or reinstall
Plustek's software).

Run it
------
Unzip the archive anywhere and double-click "OptiScan 135.exe".

- It needs the Microsoft Edge WebView2 Runtime. Windows 11 and current
  Windows 10 have it already; if not, get it from Microsoft's website.
- Windows SmartScreen may warn because the program is not signed. Click
  More info, then Run anyway.

Where things are
----------------
Scans:     %USERPROFILE%\OptiScan
Settings:  %APPDATA%\OptiScan 135
Log:       %LOCALAPPDATA%\OptiScan 135\Logs

Licence and support
-------------------
MIT licence. Licences of the parts we use are in THIRD-PARTY-NOTICES.txt.
Help the project: https://ko-fi.com/nordiclab
