# extractAI with its HTTP API on port 8080. The models are not in the image: the page types you name are downloaded into
# the volume /data at the first start.
#
#   docker run -d --name extractai -p 127.0.0.1:8080:8080 -v extractai:/data -e EXTRACTAI_TYPES=product,article \
#     ghcr.io/scrape-do/extractai
#
# For an NVIDIA GPU, build it yourself and add --gpus all when you run it:
#
#   docker build --build-arg DEVICE=cuda -t extractai:cuda .
FROM python:3.13-slim
ARG DEVICE=cpu
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore PYTHONUNBUFFERED=1

# PyTorch and the other packages first: they rarely change, so a new version of extractAI reuses these layers
COPY minimal/requirements.txt minimal/requirements-cpu.txt /tmp/
RUN if [ "$DEVICE" = cuda ]; then \
      pip install --index-url https://download.pytorch.org/whl/cu130 torch==2.14.1+cu130; \
    else \
      pip install --no-deps --require-hashes --index-url https://download.pytorch.org/whl/cpu -r /tmp/requirements-cpu.txt; \
    fi \
 && pip install --no-deps --require-hashes -r /tmp/requirements.txt \
 && rm /tmp/requirements*.txt

COPY . /src
RUN pip install --no-deps /src && rm -rf /src \
 && useradd --system --uid 10001 --home-dir /data extractai && mkdir -p /data && chown extractai /data

USER extractai
ENV EXTRACTAI_HOME=/data EXTRACTAI_HOST=0.0.0.0 EXTRACTAI_TYPES=product
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=15m \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"]
ENTRYPOINT ["extractai"]
CMD ["serve"]
