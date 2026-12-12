FROM debian:bookworm-slim@sha256:734a72b3d6142a71993b4bc580ca01d8ca687f77a2c422d96a961d3376b179bc
COPY python /opt/python
COPY deps /opt/deps
COPY hermes /opt/hermes
COPY bridge /opt/bridge
WORKDIR /opt/hermes
USER 65532:65532
ENTRYPOINT ["/opt/python/bin/python", "-IB", "/opt/bridge/proposal_bridge.py"]
