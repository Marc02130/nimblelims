# Build stage — uses Node 26.15.1 + npm 11.x (must match package-lock.json generation for `npm ci`)
FROM node:26.15.1-alpine3.25 AS build

WORKDIR /app

# Copy package files
COPY package*.json ./

# Install dependencies (lockfile must be in sync; if `npm ci` fails after local `npm install`
# with a different npm major, regenerate: docker run --rm -v "$PWD:/app" -w /app node:26.15.1-alpine3.25 npm install)
RUN npm ci

# Copy source code
COPY . .

# CRA + plotly: default ~2GB heap OOMs. 4GB also OOMs Docker Desktop (~8GB)
# when Bake builds frontend + r-calculator in parallel (terser forks os.cpus()-1).
# Sourcemaps off is the cheap win; sequential bake is the rest (COMPOSE_PARALLEL_LIMIT=1).
ENV NODE_OPTIONS="--max-old-space-size=3072"
ENV GENERATE_SOURCEMAP=false

# Lint is `npm run lint` (ESLint 10). CRA's webpack plugin cannot load that config.
RUN npm run lint && npm run build

# Production stage
FROM nginx:1.31.11-alpine3.24

# Copy built assets from build stage
COPY --from=build /app/build /usr/share/nginx/html

# Copy nginx configuration
COPY nginx.conf /etc/nginx/conf.d/default.conf

# Expose port
EXPOSE 3000

# Health check
HEALTHCHECK --interval=30s --timeout=30s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:3000 || exit 1

# Start nginx
CMD ["nginx", "-g", "daemon off;"]
