# syntax=docker/dockerfile:1
# ssal-tamp web: builds the Vite SPA and serves it with an unprivileged nginx (uid 101,
# listens on 8080/8443). The nginx configuration is NOT baked in: deploy/docker-compose.yml
# mounts deploy/nginx/ so dev and prod share this image.

FROM node:24-alpine AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY . .
# Production mode: the in-memory mock API (VITE_MOCK) is tree-shaken out.
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.28-alpine
USER root
RUN rm -f /etc/nginx/conf.d/default.conf
USER 101
COPY --from=build --chown=root:root /src/dist /usr/share/nginx/html
EXPOSE 8080 8443
