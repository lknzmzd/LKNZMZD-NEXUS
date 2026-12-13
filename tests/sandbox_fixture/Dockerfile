ARG BASE_IMAGE
FROM ${BASE_IMAGE}
WORKDIR /worker
COPY --chown=10001:10001 check.py /worker/check.py
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/python", "-I", "-B", "/worker/check.py"]
