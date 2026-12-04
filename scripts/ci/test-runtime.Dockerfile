# CI resolves the official base tag to an immutable RepoDigest before building.
# The backend receives the resulting local sha256 image ID, never this tag.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ARG BASE_IMAGE
LABEL org.opencontainers.image.title="AetherOS isolated unittest fixture"
LABEL io.aetheros.ci.base-image="${BASE_IMAGE}"
# A public fixture value proves image ENV is cleared before test code starts.
ENV AETHEROS_IMAGE_ENV_SENTINEL=public-ci-fixture
# World-writable permissions let the probe distinguish a read-only mount from
# ordinary non-root DAC permission denial.
RUN ["mkdir", "-m", "0777", "/aetheros-rootfs-probe"]
WORKDIR /workspace
USER 65534:65534
ENTRYPOINT ["/usr/local/bin/python"]
CMD ["--version"]
