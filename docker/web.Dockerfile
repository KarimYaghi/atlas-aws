# ATLAS web image (PHASE7_SPEC Sections 2–3). Builder compiles the Vite
# bundle; runtime is nginx serving the static assets and proxying /api/ to the
# api service with the token injected server-side — the browser never holds it.

FROM node:22-alpine AS builder
WORKDIR /app
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# alpine-slim: same entrypoint + envsubst-on-templates machinery, none of the
# extra modules — keeps the image inside its 60MB budget (spec acceptance 10)
FROM nginx:alpine-slim
# The official entrypoint envsubsts templates/*.template → conf.d/*.conf at
# container start. The filter restricts substitution to ATLAS_API_TOKEN so
# nginx's own $host/$uri survive untouched (spec Section 3).
ENV NGINX_ENVSUBST_FILTER=^ATLAS_API_TOKEN$
COPY docker/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=builder /app/dist /usr/share/nginx/html
EXPOSE 8080
# /healthz proxies to the api, so "healthy" means the whole chain works.
# alpine-slim has no wget symlink (busybox applet instead), and nginx listens
# IPv4-only — probe 127.0.0.1, not localhost, which resolves to ::1 first.
HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=12 \
  CMD busybox wget -qO /dev/null http://127.0.0.1:8080/healthz || exit 1
