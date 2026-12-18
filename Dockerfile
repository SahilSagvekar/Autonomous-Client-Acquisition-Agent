FROM python:3.12-slim
WORKDIR /app
RUN groupadd --system agentapp && useradd --system --gid agentapp agentapp && mkdir -p /app/data && chown agentapp:agentapp /app/data
COPY requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY acquisition acquisition
COPY web web
ENV PYTHONUNBUFFERED=1 HOST=0.0.0.0 DB_PATH=/app/data/acquisition.sqlite3
USER agentapp
EXPOSE 8080
CMD ["python","-m","acquisition","serve"]
