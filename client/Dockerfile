### BUILD IMAGE SETUP ###
# get image and setup environment
FROM node:22-slim as build
ARG DEPLOYMENT_ID
WORKDIR /client

# install packages
COPY ./package.json ./yarn.lock .
RUN yarn install

# copy code, configure client and build
COPY . .
COPY ./config/${DEPLOYMENT_ID}/ .
RUN rm -rf ./config
RUN yarn build

### RUN IMAGE SETUP ###
# get image and setup environment
FROM nginx:stable-alpine3.21
COPY --from=build /client/dist /usr/share/nginx/html
COPY --from=build /client/nginx.conf /etc/nginx/templates/default.conf.template
RUN mkdir -p /tmp/client_temp /tmp/proxy_temp /tmp/fastcgi_temp /tmp/uwsgi_temp /tmp/scgi_temp \
    && chown -R 10001:10001 /tmp/client_temp /tmp/proxy_temp /tmp/fastcgi_temp /tmp/uwsgi_temp /tmp/scgi_temp /etc/nginx/conf.d
ENV CHAT_SERVICE_HOST=chat-service \
    KNOWLEDGE_SERVICE_HOST=knowledge-service \
    REALTIME_SERVICE_HOST=realtime-service \
    NGINX_ENVSUBST_FILTER=^(CHAT|KNOWLEDGE|REALTIME)_SERVICE_HOST$
USER 10001:10001

# expose port and run
EXPOSE 8080
CMD ["nginx", "-g", "daemon off; pid /tmp/nginx.pid;"]
