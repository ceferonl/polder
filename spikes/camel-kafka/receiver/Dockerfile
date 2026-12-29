# SPDX-License-Identifier: MPL-2.0
FROM dhi.io/python:3.13-dev@sha256:9dc7b0ec94ae2c1ff7565ba3a483ed50db32e5b7f8b98e3dc6c7b87d2382361d AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff /uv /bin/
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
RUN uv venv /opt/venv && uv pip install --python /opt/venv/bin/python "psycopg[binary]==3.3.10"

FROM dhi.io/python:3.13@sha256:b64a5ab167339b90dbf354078c3cb6dd597816537cd7969fd436f65b851bd982
COPY --from=builder /opt/venv /opt/venv
COPY receiver.py /app/receiver.py
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
ENTRYPOINT ["/opt/venv/bin/python", "/app/receiver.py"]
