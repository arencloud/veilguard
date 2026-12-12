set pagination off
set confirm off
set auto-load off
set auto-solib-add off
set sysroot /proc/1/root
set debuginfod enabled off
attach 1
catch exec
python open("/proc/1/root/tmp/vg-profiler-armed", "x").close()
continue
python
import os
if os.readlink("/proc/1/exe") != "/usr/local/bin/envoy":
    raise gdb.GdbError("Unexpected pilot executable")
with open("/proc/1/maps") as mappings:
    segments = [line.split() for line in mappings]
bases = [int(parts[0].split("-")[0], 16) for parts in segments
         if parts[-1] == "/usr/local/bin/envoy" and int(parts[2], 16) == 0]
if len(bases) != 1:
    raise gdb.GdbError("Ambiguous Envoy image base")
gdb.execute("symbol-file -o %#x /v8-launch-symbols" % bases[0])
end
tbreak 'v8::V8::SetFlagsFromString(char const*, unsigned long)'
continue
python
flags = "--perf-basic-prof"
if os.environ.get("VG_CALIBRATION_NO_INLINE") == "1":
    flags += " --no-wasm-inlining"
gdb.execute("call (void)'v8::V8::SetFlagsFromString(char const*, unsigned long)'(\"%s\",%d)" % (flags, len(flags)))
end
detach
