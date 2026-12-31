# syntax=docker/dockerfile:1
# Multi-stage build: Node compiles the app, nginx serves the static files.

# ---------- Stage 1: build ----------
FROM node:26.15-alpine AS build
WORKDIR /app

# Dependencies first, so this layer stays cached when only source files change.
# `npm ci` installs exactly what package-lock.json says and fails if it is out of sync.
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci

COPY . .
RUN npm run build

# ---------- Stage 2: serve ----------
FROM nginx:1.30-alpine AS runtime
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY security-headers.conf /etc/nginx/security-headers.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
