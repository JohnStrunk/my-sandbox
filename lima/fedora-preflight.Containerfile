# Fedora 46 container preflight for the shared non-VM provisioning inputs.
# This is a package/tool compatibility check, not a devbox runtime: it does not
# start Lima, systemd, KVM, mounts, or the full VM provisioner.
#
# Pin the Fedora 46 multi-arch index digest. The devbox VM still uses the
# Fedora 44 cloud images in lima/devbox.yaml (Fedora 46 has no GA cloud
# images yet), so the preflight tracks the next Fedora release to catch
# package and tool incompatibilities early.
FROM fedora:46@sha256:78bb31de333664aa76c4bf54306791cd294c0bd4fbcfc4346e2286261de544c4

COPY lima/fedora-packages.sh /opt/devbox/fedora-packages.sh
COPY lima/tool-versions.json /opt/devbox/tool-versions.json
COPY scripts/fedora-preflight-container.sh /opt/devbox/fedora-preflight-container.sh
COPY scripts/fedora-preflight-runtime.sh /opt/devbox/fedora-preflight-runtime.sh

# Cache the expensive package and tool installs. The entry point below always
# refreshes metadata and re-resolves pins, so cached layers cannot hide a
# package that has disappeared from the live repositories.
RUN chmod 0755 \
    /opt/devbox/fedora-preflight-container.sh \
    /opt/devbox/fedora-preflight-runtime.sh \
  && /opt/devbox/fedora-preflight-container.sh

ENTRYPOINT ["/opt/devbox/fedora-preflight-runtime.sh"]
