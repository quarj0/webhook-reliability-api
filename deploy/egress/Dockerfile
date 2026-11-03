# Private outbound-only Squid for Hookstride backend-dev.
# Bake the ACL into the image: Coolify deploys from a temporary checkout and
# cannot reliably bind-mount ./deploy/egress/squid.conf from the host.
FROM ubuntu/squid:6.6-24.04_beta
COPY deploy/egress/squid.conf /etc/squid/squid.conf
