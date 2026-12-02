FROM jitesoft/node-yarn:20
WORKDIR /demo/client
COPY client/package.json client/yarn.lock ./
RUN yarn install
COPY client/ /demo/client
EXPOSE 5173