# Build with `make embedded.build` (it pulls VASM_FROM first; see the Makefile), not a bare `docker build`.
#
# vasm (vasm6502_oldstyle 2.0e) is COPIED from the last image that built it from source: upstream's download
# (http://sun.hasenbraten.de/vasm/release/vasm.tar.gz) went away on 2026-11-20 and no copy of the source survives.
# The same binaries, with checksums and provenance, are kept in the fleet's internal vasm-binaries repo.
# VASM_FROM is <registry>/codemonkeys/embedded@sha256:07e6c759... : the registry comes from registry.conf (this public
# repo names no host), the digest is pinned in the Makefile (VASM_DIGEST).
ARG VASM_FROM
FROM ${VASM_FROM} AS vasm

FROM codemonkey:latest
LABEL maintainer="Jefferson J. Hunt <jeffersonjhunt@gmail.com>"

# Configure apt and install packages
RUN  apt-get update \
  && apt-get -y install \
        libfmt-dev \
        libboost-dev \
        cc65 \
        cc65-doc

# vasm 2.0e for 6502, oldstyle syntax (dynamically linked against glibc only)
COPY --from=vasm /usr/local/bin/vasm6502_oldstyle /usr/local/bin/vasm6502_oldstyle

# Clean up APT when done.
RUN  apt-get autoclean -y \
  && apt-get autoremove -y \
  && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*

# Fin
