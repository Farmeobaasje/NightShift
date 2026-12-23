# NightShift: REA in Linux, so Ghidra may analyse raw ROMs (Windows Ghidra P0 refuses them).
# Ghidra 12.2 needs Java 25. Ghidra comes from the host library (mounted read-only at /opt/ghidra).
FROM node:22-bookworm-slim AS node
FROM eclipse-temurin:25-jdk-noble
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && npm install -g --omit=optional rea-agents@7.1.0 && npm cache clean --force
ENV GHIDRA_INSTALL_DIR=/opt/ghidra REA_LOG_LEVEL=warn HOME=/work/home
WORKDIR /work
ENTRYPOINT ["rea", "mcp"]
