# syntax=docker/dockerfile:1

FROM node:24-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM deps AS dev
COPY index.html vite.config.ts tsconfig.json tsconfig.app.json tsconfig.node.json eslint.config.js ./
COPY src ./src
EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0", "--port", "5173"]

FROM deps AS build
ARG VITE_API_BASE_URL=""
ARG VITE_API_V1_PREFIX="/api/v1"
ARG VITE_WS_URL=""
ARG VITE_ONLINE_THRESHOLD_SECONDS="10"
ARG VITE_STALE_THRESHOLD_SECONDS="30"
ARG VITE_MAX_HISTORY_POINTS="120"

ENV VITE_API_BASE_URL=$VITE_API_BASE_URL \
    VITE_API_V1_PREFIX=$VITE_API_V1_PREFIX \
    VITE_WS_URL=$VITE_WS_URL \
    VITE_ONLINE_THRESHOLD_SECONDS=$VITE_ONLINE_THRESHOLD_SECONDS \
    VITE_STALE_THRESHOLD_SECONDS=$VITE_STALE_THRESHOLD_SECONDS \
    VITE_MAX_HISTORY_POINTS=$VITE_MAX_HISTORY_POINTS

COPY index.html vite.config.ts tsconfig.json tsconfig.app.json tsconfig.node.json eslint.config.js ./
COPY src ./src
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine AS prod
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD wget -qO- http://127.0.0.1:8080/healthz >/dev/null || exit 1
CMD ["nginx", "-g", "daemon off;"]
