# Bản thử nghiệm áp adapter vào đúng phiên bản có đường index_file/_chunk_docs đã kiểm tra.
FROM ghcr.io/open-webui/open-webui:v0.13.4
COPY openwebui-v0.13.4.patch /tmp/chart-ingestion.patch
RUN cd /app && patch --batch --fuzz=0 -p1 < /tmp/chart-ingestion.patch && rm /tmp/chart-ingestion.patch
