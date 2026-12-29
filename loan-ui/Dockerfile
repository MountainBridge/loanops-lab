FROM node:22-alpine
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build
EXPOSE 4173
# vite preview serves the built bundle and proxies /api to ORIGINATION_URL.
CMD ["npm", "run", "preview", "--", "--host", "0.0.0.0"]
