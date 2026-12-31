## When something goes wrong

**The holder is stuck inside.** Switch the scanner off, wait 30 seconds, switch it on and press **Eject**. Still
inside? On an OpticFilm 135 do the whole round once more. On a 135i press Eject again: it comes out an inch a press.
On an 8200i or 8300i the holder has no motor: pull it out by hand.

**Connect does not find the scanner.** Quit QuickScan Plus, or any other scanning program: only one program can talk
to the scanner. Then switch the scanner off, wait 30 seconds and switch it on. On Linux and Windows the scanner needs
one step of setup first: [linux-windows.md](../../docs/linux-windows.md).

**"No holder pushed in."** The scanner waited and saw no holder. Press **Connect** again and push the holder in when
the program asks for it.

**The frames of a new strip went into the strip before.** After an Eject the program goes on adding to the same
strip until **New strip** is pressed. Nothing is lost: every scan is a folder of its own, and the earlier strip is
whole in the list of **Open a scan…**, by its date and time.

**A frame is cut in the wrong place, or two frames are one.** In Cut move the edges of the box, or use **Split**,
**Merge with next**. **Without crop** brings the frames back as they were found or scanned; with **This frame** chosen, that
one alone.

**Auto crop trims does nothing.** It trims only frames that **Auto crop** has cropped, and is remembered for the next time:
press **Auto crop**.

**Cut and Edit say "No scan is open".** Press **Scan a film**, or **Open a scan…** and choose one from the list.

**The dust marks of a scan are gone in an older OptiScan.** Up to version 0.3.6 the program does not find them once a newer
one has opened the scan: they now lie in the folder "OptiScan data" of the scan. Nothing is lost; open the scan in the newer
version.

**Dust is left after the repair.** Mark what was missed with the brush in Dust and press **Repair** again; **Check**
shows the repaired pieces, and **Bad** sends a piece back to be marked.

**The disk is filling up.** **Open a scan…** › **Earlier copies…** lists the scans that are only earlier copies of a strip
and can go.

**Anything else.** Help › **Report a Problem…** writes a zip with the program's log, its version and the scanner's
last state (no pictures), shows it in the Finder and opens the form for a new issue. Attach the zip and say what you
did and what happened. The program never sends anything by itself.
