# Only the hosted fixture builder uses this Dockerfile. No registry push.
ARG RUNTIME_BASE
FROM ${RUNTIME_BASE} AS fixture-deps
USER root
ENV UV_PYTHON_INSTALL_DIR=/opt/fixture-python UV_PROJECT_ENVIRONMENT=/opt/fixture-venv UV_NO_CACHE=1
WORKDIR /tmp/fixture-deps
COPY uv /tmp/uv
COPY pyproject.toml uv.lock README.md ./
RUN /tmp/uv python install 3.14.6 \
    && /tmp/uv sync --frozen --only-group braintree-sandbox --python 3.14.6 --no-install-project \
    && /opt/fixture-venv/bin/python -c 'from importlib.metadata import version; assert version("braintree") == "4.48.0"' \
    && cd / && rm -rf /tmp/uv /tmp/fixture-deps

# Start fresh metadata: the upstream Postgres image declares an anonymous
# data VOLUME and entrypoint, neither of which we want to inherit.
FROM scratch
COPY --from=fixture-deps / /
ENV PATH=/opt/fixture-venv/bin:/usr/lib/postgresql/17/bin:/usr/bin:/bin \
    HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/fixture
COPY apps /fixture/apps
COPY braintree_offline_sdk_fixture.py /fixture/dataplane/testdata/
COPY fixture.test rehearse.sh /fixture/
USER postgres
WORKDIR /fixture/dataplane
STOPSIGNAL SIGTERM
ENTRYPOINT ["/bin/sh", "/fixture/rehearse.sh"]
