FROM mcr.microsoft.com/playwright:v1.64.0-noble
ENV NODE_ENV=production PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 \
    BROWSER_WORKER_PORT=18767 BROWSER_CONTROL_DIR=/control BROWSER_PROFILE_DIR=/profiles
WORKDIR /worker
COPY --chmod=0644 package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts && npm cache clean --force \
    && chown -R 1000:1000 /worker && chmod -R u+rX /worker && chmod 0755 /worker \
    && mkdir -p /control /profiles && chown 1000:1000 /control /profiles
COPY --chown=1000:1000 --chmod=0644 *.mjs ./
# Includes jd-orders.mjs and browser-lifecycle.mjs; both are runtime imports.
USER 1000:1000
EXPOSE 18767
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD node -e "fetch('http://127.0.0.1:18767/healthz').then(r=>{if(!r.ok)process.exit(1)}).catch(()=>process.exit(1))"
CMD ["node", "server.mjs"]
