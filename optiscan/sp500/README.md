# The Fujifilm Frontier SP-500

A scanner that talks in messages and not in registers, so nothing of [Plustek's](../plustek/README.md) is used here. What is
known of it, where each fact comes from and what is planned: [docs/sp500.md](../../docs/sp500.md). **Nothing here has run on
a scanner yet.**

```bash
.venv/bin/python -m optiscan.sp500 --help
```

From the wire up: `usb.py`, `link.py`, `message.py`, `guard.py`, `blocks.py`, `requests.py`, `client.py`. The picture is made
from the shots by [`honeycomb.py`](../picture/honeycomb.py). The editor does not know this scanner yet.

## Files

| File | What it is |
|---|---|
| `__main__.py` | The command line, `python -m optiscan.sp500`: `status`, `session`, `record` (whose record a file or folder is), `read` and `compare` of recordings; `--simulate` takes the scanner made of code. |
| `blocks.py` | Blocks: how the SP-500 hands over a picture or a file. |
| `capture.py` | Recordings of an SP-500's USB traffic read back. |
| `client.py` | This side of the exchange: requests and their replies, blocks, and an answer at once to whatever the scanner asks. |
| `guard.py` | What may be sent at all: every request by name, addressee and step. |
| `link.py` | The framing: four channels over two pairs of USB pipes, every message answered. |
| `message.py` | The messages of channel 0: from which object to which, a code, a body. |
| `requests.py` | The bodies of the SP-500's requests, and what its replies and notices say. |
| `session.py` | One session with an SP-500, from the switch to the switch. |
| `simulated.py` | A Frontier SP-500 made of code, for the tests and for trying a command without the scanner. |
| `transcript.py` | Every byte of an exchange with an SP-500, as it goes over the pipes. |
| `watch.py`, `watch.html` | A page that shows a session while it goes on; it only reads the session's folder. |
| `usb.py` | The SP-500's USB pipes through libusb. |

The tests: [tests/sp500](../../tests/README.md#sp500).
