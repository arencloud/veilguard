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
FROM python:3.13-alpine@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e
RUN apk add --no-cache perf=7.1.5-r0
COPY --from=verify /symbolized /symbols/usr/local/bin/envoy
COPY sample.py /sample.py
ENTRYPOINT ["python", "-u", "/sample.py"]
