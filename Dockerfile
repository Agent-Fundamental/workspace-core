FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends gh gosu && rm -rf /var/lib/apt/lists/* && useradd -m workspace
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cms.py delivery.py desk.py dispatch.py dot.py gateway.py google_login.py hub.py inventory.py modes.py runner.py ticket.py ./
COPY web/ ./web/
COPY office.py install_office.py ./
RUN python install_office.py
ENV WORKSPACE_DATA=/data PYTHONDONTWRITEBYTECODE=1
CMD ["sh", "-ec", "mkdir -p /data && chown workspace /data && chmod 700 /data && exec gosu workspace python gateway.py"]
