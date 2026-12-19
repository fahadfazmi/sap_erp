FROM alpine:latest
RUN apk add --no-cache sqlite
WORKDIR /db
