# Multi-stage Dockerfile for the Jiaoliu Go/Gin backend API.
FROM golang:1.26-alpine AS builder

WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download

COPY . .
ARG COMMAND=server
RUN CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /out/jiaoliu-backend ./cmd/${COMMAND}

FROM alpine:3.25

RUN apk upgrade --no-cache \
    && apk add --no-cache ca-certificates tzdata \
    && adduser -D -H -u 10001 appuser

ENV TZ=Asia/Shanghai \
    BACKEND_HOST=0.0.0.0 \
    BACKEND_PORT=8080

COPY --from=builder /out/jiaoliu-backend /usr/local/bin/jiaoliu-backend

USER appuser
EXPOSE 8080

ENTRYPOINT ["/usr/local/bin/jiaoliu-backend"]
