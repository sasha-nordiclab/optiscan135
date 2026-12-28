"""The Fujifilm Frontier SP-500 (USB 04cb:6121): a scanner that talks in messages, not in registers.

Being written (docs/sp500.md: what is known, where each fact comes from, the plan); nothing here has run on a scanner.
From the wire up: `usb.py` the endpoints, `link.py` four numbered channels over them, `message.py` the messages of
channel 0 and who they are for, `guard.py` what may be sent at all, `blocks.py` the pictures and files of channels 1 and
2, `requests.py` the bodies of the requests and replies, `client.py` all of it together, `simulated.py` a scanner made
of code for the tests. `python -m optiscan.sp500` reads a scanner's state and sends nothing that moves it.

The protocol was worked out by the authors of sp500-native (https://github.com/Toni-Chan/sp500-native, MIT, Copyright
(c) 2026 SP500 Native Contributors); this is a port of what they found, checked against the exchange of Fujifilm's own
program that they published. The licence text is in packaging/licenses/sp500-native-MIT.txt.
"""
