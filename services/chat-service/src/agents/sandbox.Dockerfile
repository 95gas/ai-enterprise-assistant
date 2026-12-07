FROM python:3.11-slim-bookworm
RUN groupadd --gid 1000 sandbox && useradd --uid 1000 --gid 1000 --home-dir /tmp --shell /usr/sbin/nologin sandbox
RUN pip install --no-cache-dir --timeout 120 --retries 10 \
    'wheel>=0.46.2' \
    jupyter-kernel-gateway==3.0.1 \
    jupyter-client==8.7.0 \
    ipykernel==6.29.5 \
    smolagents==1.26.0 \
    numpy==2.2.6 \
    pillow==10.4.0 \
    pytest==8.3.5
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /tmp
USER 1000:1000
EXPOSE 8888
CMD ["jupyter", "kernelgateway", "--KernelGatewayApp.ip=0.0.0.0", "--KernelGatewayApp.port=8888"]
