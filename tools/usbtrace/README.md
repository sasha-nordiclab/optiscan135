# usbtrace

Records every USB transfer Plustek's QuickScan Plus makes, on macOS, without a
debugger and without changing system settings. It is the macOS substitute for a
USB capture of the Windows driver.

How it works: `usbtrace.c` is an x86_64 dylib loaded with
`DYLD_INSERT_LIBRARIES`. It interposes `IOCreatePlugInInterfaceForService` and
swaps the function tables of the IOUSBLib objects for copies that log each
control and bulk transfer and then call the original. The installed QuickScan
Plus is signed with the hardened runtime, which ignores `DYLD_INSERT_LIBRARIES`,
so the tracer runs against a copy of the app re-signed ad hoc. The installed app
is not modified.

## Set up

```bash
mkdir -p local/build local/vendor-copy
clang -arch x86_64 -dynamiclib -O1 -o local/build/libusbtrace.dylib \
    tools/usbtrace/usbtrace.c -framework IOKit -framework CoreFoundation
cp -R /Applications/Plustek/OpticFilm135 local/vendor-copy/
codesign --force --deep -s - "local/vendor-copy/OpticFilm135/QuickScan Plus.app"
codesign --force -s - local/vendor-copy/OpticFilm135/ScanApi.framework
```

## Record

```bash
tools/usbtrace/run-traced.sh one-frame-3600
```

Scan in the window that opens, then quit with Cmd+Q. Output goes to
`local/captures/` (not in git: bulk data can be large).

## Log format

```
t=<seconds> CTL OUT|IN rt=<bmRequestType> rq=<bRequest> val=<wValue> idx=<wIndex> len=<wLength> ret=<IOReturn> data=<hex>
t=<seconds> BULK OUT|IN pipe=<n> len=<bytes> ret=<IOReturn> off=<offset in .bulk file, or ->
t=<seconds> ASYNC OUT|IN pipe=<n> len=<bytes>
t=<seconds> NOTE <text>
```

`NOTE` lines also record the device and interface calls that carry no data:
`USBDeviceOpen`, `SetConfiguration`, `ResetDevice`, `USBInterfaceOpen`,
`SetAlternateInterface`, `AbortPipe`, `ResetPipe`, `ClearPipeStall` and the
matching close calls, each with its result.

All bulk OUT payloads are kept. Bulk IN payloads are kept until 64 MiB in total
(enough for calibration reads), after that only their lengths are logged. Set
`OPTISCAN_TRACE_KEEP_MB`, e.g. 2048, to keep a whole 3600 dpi pass of 1.1 GB.
(The old names `OF135_TRACE` and `OF135_TRACE_KEEP_MB` are still read.)

`tools/vendor/tracelog.py` turns a log into register writes and reads; what `val` and `idx` mean is in
[docs/protocol/chip.md](../../docs/protocol/chip.md#transport).

## Files

`usbtrace.c` is the tracer library; `run-traced.sh` starts the re-signed copy of QuickScan Plus with it. The scanner tester
(`tools/tester/`) builds and loads the same library.
