# Build with dist/ as the entire context. No source or private lab data is copied.
FROM scratch
# Istio's compatible OCI layout expects the Wasm binary in the single layer.
COPY plugin.wasm LICENSE NOTICE /
