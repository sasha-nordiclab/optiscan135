# Documentation

Start from what you want to do.

| You want to | Read |
|---|---|
| install the application and scan a strip | the [README of the project](../README.md) |
| learn what every button does | [guide.md](guide.md), written from the page by `tools/guide/guide.py` |
| run it on Linux or Windows | [linux-windows.md](linux-windows.md) |
| know the keys, or work the editor from a pad of keys and knobs | [keypad.md](keypad.md) |
| scan from the command line | [driver.md](driver.md) |
| report a fault, or help with a change | [CONTRIBUTING.md](../CONTRIBUTING.md) |
| try a scanner nobody here has (135i, 8200i, 8300i, another one) | [Scanner Tester](../tools/tester/README.md) |
| **understand the code** | [architecture.md](architecture.md) first: the parts, the folders, the way from Preview to an exported file |
| find the file that does a thing | the README of its folder: [driver](../optiscan/README.md), [Plustek's scanners](../optiscan/plustek/README.md), [editor](../app/README.md), [tests](../tests/README.md), [tools](../tools/README.md), [builds](../packaging/README.md) |
| do something in the code for the first time | [how-to.md](how-to.md): recipes, step by step |
| know what a word means here | [glossary.md](glossary.md) |
| know what a part of the editor does and why | [editor.md](editor.md) |
| know how the scanner works and what it is sent | [protocol.md](protocol.md): the contents of the notes in [protocol/](protocol) |
| know how the Fujifilm Frontier SP-500 works | [sp500.md](sp500.md) |
| see the evidence | [captures/](../captures/README.md), the author's 135; [recordings/](../recordings/README.md), owners' scanners |
| see what comes next | [plan.md](plan.md) |
| see what changed | [CHANGELOG.md](../CHANGELOG.md) |

## Reading the code for the first time

1. [architecture.md](architecture.md), "The parts" and "A strip from Preview to the exported file".
2. Run the editor without a scanner ([how-to.md](how-to.md)) and press through the windows.
3. The README of the folder your question is in, then the first lines of the file: every file says at its top what it is for.
4. For anything about the scanner: [protocol/chip.md](protocol/chip.md), then [protocol/session.md](protocol/session.md).

## Rules for these pages

- A thing is said in one place; the others link to it.
- What a file is for stands at its top and, in one line, in the README of its folder. What the scanner does stands in
  `protocol/`, with where it is known from and whether it has run on a scanner.
- `tests/tooling/test_docs.py` fails when a source file is in no README, a link leads nowhere, or a page or a comment
  names a file or a section of the protocol notes that is not there.
