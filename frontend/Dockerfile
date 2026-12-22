FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm install
COPY . .
RUN npm run build

FROM node:22-alpine
WORKDIR /app
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
ENV PORT=3000 HOSTNAME=0.0.0.0
ENV AGENTFORGE_API_URL=http://backend:8200
EXPOSE 3000
CMD ["node", "server.js"]
