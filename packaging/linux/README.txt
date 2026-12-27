OptiScan 135 for Linux (experimental)
=====================================

This is a free program for scanning 35 mm film with the Plustek
OpticFilm 135 and, as an experiment, the 135i, 8200i and 8300i.

This Linux build is new and has not yet been tried with a scanner on
Linux: the author only has a Mac. It starts, but nobody has scanned
with it yet. If you try it, please tell us how it went (good or bad):
https://github.com/sasha-nordiclab/optiscan135/issues

What you need
-------------
- A 64-bit PC (x86_64).
- A recent desktop Linux with glibc 2.35 or newer, for example
  Ubuntu 22.04 or later, or Fedora 38 or later.

Install
-------
Unpack the archive, open a terminal in the "OptiScan 135" folder, then:

    ./install.sh

It copies the program to ~/.local/opt/optiscan-135, adds it to your
application menu, and asks for your password once (see the next part).
To skip that step, run ./install.sh --no-udev.

Start it from the application menu, or from the folder with:

    ./"OptiScan 135"

Why the password?
-----------------
Linux normally lets only root talk to a USB scanner. The installer adds
a small file (60-optiscan.rules) to /etc/udev/rules.d/ that lets you,
the person sitting at the computer, use the scanner. That is the only
thing that needs administrator rights. After installing, unplug the
scanner and plug it in again.

Where things are
----------------
Scans:     ~/OptiScan
Settings:  ~/.config/optiscan-135
Log:       ~/.local/state/optiscan-135/logs

Uninstall
---------
    ./install.sh --uninstall

Your scans and settings stay where they are. To remove the scanner rule:

    sudo rm /etc/udev/rules.d/60-optiscan.rules
    sudo udevadm control --reload-rules

Licence and support
-------------------
MIT licence. Licences of the parts we use are in THIRD-PARTY-NOTICES.txt.
Help the project: https://ko-fi.com/nordiclab
