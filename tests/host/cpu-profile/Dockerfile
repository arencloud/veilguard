FROM envoyproxy/envoy@sha256:50fcca3b4452cb0d40576908fa545fe4583fce3dcf7e8c47bae0a8b768185f0d AS symbols
FROM envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb AS release
FROM python:3.13-alpine@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e AS verify
RUN apk add --no-cache binutils
COPY --from=symbols /usr/local/bin/envoy /debug-envoy
COPY --from=release /usr/local/bin/envoy /release-envoy
# Verify instruction bytes, load address and build ID before using the symbol table.
RUN set -eu; for variant in debug release; do \
      binary="/$variant-envoy"; objcopy --dump-section ".text=/$variant.code" "$binary"; \
      readelf -WS "$binary" | awk '$2==".text" {print $4, $5}' >"/$variant.layout"; \
      readelf -n "$binary" | awk '/Build ID:/ {print $3}' >"/$variant.id"; \
    done; test -s /debug.layout; test -s /debug.id; cmp /debug.code /release.code; \
    cmp /debug.layout /release.layout; cmp /debug.id /release.id; objcopy --strip-debug /debug-envoy /symbolized
FROM python:3.13-alpine@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e AS leaf
RUN apk add --no-cache perf=7.1.5-r0
COPY --from=verify /symbolized /symbols/usr/local/bin/envoy
COPY sample.py /sample.py
ENTRYPOINT ["python", "-u", "/sample.py"]

FROM release AS libc_debug
ADD --checksum=sha256:2044236bcf9efd6a19b62099d349b5680eb3f55cd303c6ffac15f4b45e97d745 https://snapshot.ubuntu.com/ubuntu/20261027T000000Z/pool/main/g/glibc/libc6-dbg_2.35-0ubuntu3.15_arm64.deb /tmp/debug.deb
RUN dpkg-deb -x /tmp/debug.deb /debug

FROM verify AS libc_symbols
RUN apk add --no-cache elfutils
COPY --from=libc_debug /debug/usr/lib/debug/.build-id/ /debug/
COPY --from=release /usr/lib/aarch64-linux-gnu/ /release-libs/
RUN set -eu; dest=/out/usr/lib/aarch64-linux-gnu; mkdir -p "$dest"; \
    for soname in libc.so.6 libm.so.6 ld-linux-aarch64.so.1; do \
      echo "$soname"; file="/release-libs/$soname"; id=$(readelf -n "$file" | awk '/Build ID:/ {print $3}'); test -n "$id"; \
      debug="/debug/$(echo "$id" | cut -c1-2)/$(echo "$id" | cut -c3-).debug"; \
      eu-unstrip -o /tmp/full "$file" "$debug"; objcopy --strip-debug /tmp/full "$dest/$soname"; \
    done; cp /release-libs/libpthread.so.0 /release-libs/libdl.so.2 /release-libs/librt.so.1 "$dest/"; ln -s usr/lib /out/lib; ln -s aarch64-linux-gnu/ld-linux-aarch64.so.1 /out/usr/lib/ld-linux-aarch64.so.1

FROM leaf AS callers
COPY --from=libc_symbols /out/ /symbols/
FROM callers AS guest-symbols
RUN apk add --no-cache gdb binutils
# Keep only the public V8 flag setter for the startup debugger.
RUN objcopy --strip-all --keep-symbol=_ZN2v82V818SetFlagsFromStringEPKcm /symbols/usr/local/bin/envoy /v8-launch-symbols \
    && nm -C /v8-launch-symbols | grep -q 'v8::V8::SetFlagsFromString'
COPY guest-profile.gdb /guest-profile.gdb
FROM leaf AS default
