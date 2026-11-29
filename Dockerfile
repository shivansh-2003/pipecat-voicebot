# Lead agent (server_leadagent.py). Secrets are NOT in the image: set them in Render's Environment tab.
FROM python:3.14-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    LOGURU_LEVEL=INFO
# INFO: the default DEBUG console output holds full transcripts, including the PAN

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server_leadagent.py .
COPY src_leadagent src_leadagent
COPY static static
COPY kb kb

# run as a normal user; only logs/ needs to be writable
RUN useradd --create-home app && mkdir logs && chown app logs
USER app

# Render sets PORT; 8001 otherwise
EXPOSE 8001
CMD ["python", "server_leadagent.py"]
