# syntax=docker/dockerfile:1
# ssal-tamp web for Railway: the Vite SPA + nginx with the configuration baked in (Railway
# has no bind mounts). Built from the repository root (it needs page/ and deploy/nginx/),
# selected by the service variable RAILWAY_DOCKERFILE_PATH=deploy/railway/web.Dockerfile.
# No `--mount=type=cache`: Railway rejects cache mounts without its own id prefix.

FROM node:24-alpine AS build
WORKDIR /src
COPY page/package.json page/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY page/ ./
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.28-alpine
USER root
RUN rm -f /etc/nginx/conf.d/default.conf
COPY deploy/nginx/nginx.conf /etc/nginx/nginx.conf
COPY deploy/nginx/snippets /etc/nginx/snippets
COPY deploy/railway/nginx/site.conf.template /etc/nginx/templates/site.conf.template
COPY --from=build /src/dist /usr/share/nginx/html
RUN chown -R 101:0 /etc/nginx/conf.d && chmod -R g+w /etc/nginx/conf.d
USER 101

# Rendered at start by the image's entrypoint into /etc/nginx/conf.d/site.conf.
#   NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 exports the container's DNS servers
#   (/etc/resolv.conf, i.e. Railway's private DNS) as NGINX_LOCAL_RESOLVERS.
#   PORT is Railway's target port; WAS_HOST / WAS_PORT the backend on the private network.
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 \
    NGINX_ENVSUBST_FILTER="^(PORT|WAS_HOST|WAS_PORT|NGINX_LOCAL_RESOLVERS)$" \
    PORT=8080 \
    WAS_HOST=was.railway.internal \
    WAS_PORT=8000
EXPOSE 8080
