OptiScan Scanner Tester for Windows (test version)

Needs Windows 10 or 11, 64-bit.

1. Unzip the whole folder first (right click on the zip, Extract All): the
   program does not start from inside the zip. Then start
   "OptiScan Scanner Tester.exe".
   Windows may warn that the program is not known, because it is not signed:
   press More info, then Run anyway.
2. Follow the steps in the window. It will ask you to install USBPcap,
   a free recorder for USB, and to restart Windows once.
3. At each recording Windows asks whether the tester may make changes:
   answer Yes. The recorder needs it.

You do not have to change the scanner's driver. Keep the one that works with
QuickScan Plus, CyberView X or VueScan. Do not use SilverFast for the test: the test may
upset its licence.

USBPcap listens to every device on the scanner's USB controller, which can
include a keyboard. The tester keeps only what the scanner sent and received
and deletes the rest as soon as a recording has been read, and at its next
start whatever an interrupted recording left. Nothing is sent by itself.

A recording at the highest resolution can take 8 GB and needs as much free
space again while it is read. Keep 20 GB free for it.

This version has not been tried with a real scanner yet. Please tell us how
it went: https://github.com/sasha-nordiclab/optiscan135/issues
