# The image stage and prod run: the game exported for the Web, served by nginx.
# The build runs the tests first, so a merge request with a red test or a broken export fails CI.
FROM debian:bookworm-slim AS build
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl unzip \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /game
# Godot comes first and alone: the layer is rebuilt only when the pinned version changes.
COPY godot.sh .godot-version ./
RUN ./godot.sh --headless --version
COPY . .
RUN ./run_tests.sh
# An export that fails can still exit 0, so check that the game itself is there.
RUN mkdir -p build/web \
    && ./godot.sh --headless --export-release Web build/web/index.html \
    && test -s build/web/index.wasm && test -s build/web/index.pck \
    && gzip -9 --keep build/web/*.wasm build/web/*.pck build/web/*.js

FROM nginx:1.29-alpine
# The platform sets both; the defaults are for `docker run` on your own machine.
ENV PORT=8000 GIT_SHA=dev
COPY deploy/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /game/build/web /usr/share/nginx/html
