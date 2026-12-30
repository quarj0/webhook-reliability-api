# syntax=docker/dockerfile:1

FROM golang:1.27.4-alpine AS build

WORKDIR /src
COPY go.mod go.sum ./
RUN --mount=type=secret,id=go_build_ca \
    if [ -f /run/secrets/go_build_ca ]; then export SSL_CERT_FILE=/run/secrets/go_build_ca; fi; \
    go mod download
COPY . .
RUN --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 go build -trimpath -o /out/hookstride-data-plane .

FROM scratch
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=build /out/hookstride-data-plane /hookstride-data-plane
USER 65532:65532
ENTRYPOINT ["/hookstride-data-plane"]
CMD ["serve"]
