# By tag, not digest: the weekly rebuild picks up the base image's security patches
FROM python:3.15-slim

ARG BASE_DIGEST=unknown
LABEL org.opencontainers.image.source=https://github.com/dpashutskii/audiobookshelf-readwise \
      org.opencontainers.image.description="Send your Audiobookshelf listening to Readwise Books" \
      org.opencontainers.image.licenses=MIT \
      org.opencontainers.image.base.digest=$BASE_DIGEST

WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && rm -rf /src \
    && groupadd --gid 1000 app \
    && useradd --uid 1000 --gid 1000 --no-create-home --shell /usr/sbin/nologin app \
    && mkdir /data \
    && chown app:app /data

ENV DATA_DIR=/data PYTHONUNBUFFERED=1
VOLUME /data
WORKDIR /data
USER app

HEALTHCHECK --interval=5m --start-period=2m CMD ["audiobookshelf-readwise", "health"]
ENTRYPOINT ["audiobookshelf-readwise"]
CMD ["run"]
